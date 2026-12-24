"""Everything said in a video: as sentences, as files to download, and searched by meaning."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

import numpy as np

from .captions import build_srt
from .config import swap
from .finder import sentences
from .safe import read_json

log = logging.getLogger("clipper")
SURE, BEST = .32, 20  # how close in meaning a passage must be; how many are shown
_one = threading.Lock()


def words(folder: Path) -> list[list]:
    d = read_json(folder / "words.json")
    try:
        return [[float(a), float(b), str(t)] for a, b, t in d["words"]]
    except (TypeError, KeyError, ValueError):
        return []


def rows(ws: list[list]) -> list[tuple[float, float, str]]:
    return [(round(x.s, 2), round(x.e, 2), x.text) for x in sentences(ws)]


def srt(ws: list[list]) -> str:
    return build_srt([dict(s=a, e=b, t=t) for a, b, t in ws])


def text(ws: list[list]) -> str:
    """Paragraphs with the time in front, a new one after every longer pause."""
    out: list[str] = []
    last, room = -99.0, 0
    for a, b, t in rows(ws):
        if a - last > 1.5 or room <= 0:
            out.append(f"[{int(a) // 3600}:{int(a) // 60 % 60:02d}:{int(a) % 60:02d}] {t}")
            room = 500
        else:
            out[-1] += " " + t
        room -= len(t)
        last = b
    return "\n\n".join(out) + "\n"


def _passages(said: list[tuple[float, float, str]]) -> list[str]:
    """Every sentence; the short ones together with what follows, because "Yes, I did." means nothing alone."""
    out = []
    for i, x in enumerate(said):
        t, k = x[2], i + 1
        while len(t.split()) < 12 and k < len(said) and said[k][0] - said[k - 1][1] < 2 and k - i < 4:
            t += " " + said[k][2]
            k += 1
        out.append(t)
    return out


def _vectors(folder: Path, said: list[tuple[float, float, str]]) -> np.ndarray:
    from .brain import meaning
    source, file = folder / "words.json", folder / "cache" / "meaning.npy"
    try:
        v = np.load(file)
        if v.shape == (len(said), 384) and file.stat().st_mtime >= source.stat().st_mtime:
            return v.astype(np.float32)
    except (OSError, ValueError, EOFError):
        pass
    v = meaning(_passages(said))
    try:
        file.parent.mkdir(exist_ok=True)
        part = file.with_name("meaning.part.npy")
        np.save(part, v.astype(np.float16))
        swap(part, file)
    except OSError as e:
        log.warning("the search index was not saved: %s", e)
    return v


def similar(folder: Path, query: str) -> list[int]:
    """The sentences closest in meaning to the question, the closest first; only one of several neighbours."""
    from .brain import meaning
    said = rows(words(folder))
    if not said:
        return []
    with _one:  # the first search in a long video takes a while; the next ones wait for its result
        v = _vectors(folder, said)
    near = v @ meaning([query])[0]
    out: list[int] = []
    for i in np.argsort(-near):
        if near[i] < SURE or len(out) >= BEST:
            break
        if all(abs(int(i) - k) > 1 for k in out):
            out.append(int(i))
    return out
