"""Very long streams: the whole recording comes as a small copy, enough to listen, choose and edit. The moments that become clips then come
in full quality, each as its own file. A ten-hour stream takes a few GB instead of thirty or more, and most of the waiting disappears."""
from __future__ import annotations

import contextlib
import logging
import threading
from pathlib import Path

import numpy as np

from . import download, media
from .models import Source
from .safe import read_json, write_json

log = logging.getLogger("clipper")
AROUND = 40.0  # s kept on both sides of a clip, so that it can still be made longer
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def _rows(folder: Path) -> list[dict]:
    d = read_json(folder / "parts.json", [])
    return [x for x in d if isinstance(x, dict) and {"file", "start", "end", "width", "height", "fps"} <= x.keys() and (folder / x["file"]).is_file()] if isinstance(d, list) else []


def pick(folder: Path, src: Source, start: float, end: float) -> Source:
    """The file in which this stretch is in full quality, with `shift` = where that file begins in the whole recording."""
    if src.light:
        for x in _rows(folder):
            if x["start"] <= start + .02 and end <= x["end"] + .02:
                return src.model_copy(update=dict(file=x["file"], shift=min(x["start"], start), width=x["width"], height=x["height"], fps=x["fps"], light=False))
    return src


def bring(folder: Path, src: Source, start: float, end: float, stop: threading.Event) -> bool:
    """Makes sure this stretch exists in full quality. True if it had to be downloaded."""
    with _guard:
        lock = _locks.setdefault(folder.name, threading.Lock())
    with lock:
        if not src.light or not pick(folder, src, start, end).light:
            return False
        a, b = max(0.0, start - AROUND), min(src.duration or end + AROUND, end + AROUND)
        f = download.fetch_part(src.url, folder, a, b, stop)
        try:
            info = media.probe(f)
            at = _where(f, folder / "audio.wav", a, stop)
            row = dict(file=f.name, start=round(at, 3), end=round(at + info["duration"], 3), width=info["width"], height=info["height"], fps=info["fps"])
            if row["start"] > start + .02 or row["end"] < end - .3:
                raise media.MediaError("The site sent another part of the video than the one asked for.")
            row["end"] = max(row["end"], end)
        except BaseException:
            f.unlink(missing_ok=True)
            raise
        write_json(folder / "parts.json", [*_rows(folder), row])
        for x in (folder / "cache").glob("faces_*.json"):  # seen in the small copy: the edges of a camera are clearer now
            s, e = (int(v) / 1000 for v in x.stem.split("_")[1:3])
            if row["start"] <= s and e <= row["end"]:
                x.unlink(missing_ok=True)
        return True


class Ahead:
    """Brings the stretches one after another in the background, while the first ones are already being worked on."""

    def __init__(self, folder: Path, src: Source, ranges: list[tuple[float, float]], stop: threading.Event):
        self._stop, self._over = stop, False
        self._t = threading.Thread(target=self._go, args=(folder, src, ranges), name="parts", daemon=True)
        if src.light:
            self._t.start()

    def is_set(self) -> bool:
        return self._over or self._stop.is_set()

    def wait(self, seconds: float) -> bool:
        return self._stop.wait(seconds) or self._over

    def _go(self, folder, src, ranges) -> None:
        for a, b in ranges:
            if self.is_set():
                return
            try:
                bring(folder, src, a, b, self)
            except Exception as e:  # it is tried again when the clip needs it, and the reason is told then
                log.info("ahead of time: %s", e)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._over = True
        if self._t.is_alive():
            self._t.join(10)


def prune(folder: Path, clips: list[tuple[float, float]]) -> None:
    """Deletes what no clip uses any more: about 100 MB each."""
    with _guard:
        lock = _locks.setdefault(folder.name, threading.Lock())
    with lock:
        rows = _rows(folder)
        keep = [x for x in rows if any(x["start"] <= a + .02 and b <= x["end"] + .02 for a, b in clips)]
        if len(keep) < len(rows):
            write_json(folder / "parts.json", keep)
            for x in rows:
                if x not in keep:
                    with contextlib.suppress(OSError):  # Windows does not delete a file in use
                        (folder / x["file"]).unlink(missing_ok=True)


def _where(f: Path, whole: Path, guess: float, stop) -> float:
    """Where the file really begins: a site cuts at the nearest key picture. The sound of both tells, to a thousandth of a second."""
    if not whole.exists():
        return guess
    tmp = f.with_suffix(".wav")
    try:
        media.extract_wav(f, tmp, stop)
        x, y = media.read_wav(tmp, 0, 60), media.read_wav(whole, max(0, guess - 15), guess + 75)
        if len(x) < 16000 * 5 or len(y) <= len(x) or float(np.abs(x).max()) < .003:
            return guess
        n = 1 << int(np.ceil(np.log2(len(x) + len(y))))
        near = np.fft.irfft(np.fft.rfft(y, n) * np.conj(np.fft.rfft(x, n)), n)[:len(y) - len(x)]
        k = int(np.argmax(near))
        alike = float(near[k]) / max(1e-9, float(np.linalg.norm(x) * np.linalg.norm(y[k:k + len(x)])))
        if alike > .5:
            return max(0, guess - 15) + k / 16000
        log.info("the beginning of %s is not certain (%.2f)", f.name, alike)
    except media.MediaError as e:
        log.info("no sound in %s: %s", f.name, e)
    finally:
        tmp.unlink(missing_ok=True)
    return guess
