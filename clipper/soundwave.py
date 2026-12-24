"""Recordings without a picture (podcasts, voice notes) and the sound wave that can be shown on any clip."""
from __future__ import annotations

import logging
import wave as wavefile
import zlib
from pathlib import Path

import numpy as np

from .config import swap
from .media import MediaError, quick, run

log = logging.getLogger("clipper")
BARS, TICK = 31, 20  # bars in the wave; measurements per second. The same in preview.tsx
SIZES = {"9:16": (1080, 1920), "4:5": (1080, 1350), "1:1": (1080, 1080), "16:9": (1920, 1080)}


def levels(wav: Path, start: float, end: float, tl) -> list[int]:
    """How loud the finished clip is, 20 times a second, from 0 to 100."""
    try:
        with wavefile.open(str(wav)) as w:
            sr = w.getframerate()
            w.setpos(min(int(start * sr), w.getnframes()))
            x = np.frombuffer(w.readframes(int((end - start) * sr) + sr // 4), np.int16).astype(np.float32) / 32768
    except (OSError, EOFError, wavefile.Error):
        return []
    n = sr // TICK
    if len(x) < n:
        return []
    loud = np.sqrt(np.square(x[:len(x) // n * n].reshape(-1, n)).mean(1))
    top = float(np.percentile(loud, 95))
    if top < 1e-4:
        return []
    at = tl.to_src(np.arange(int(tl.duration * TICK) + 2) + .0, TICK) * TICK
    v = np.interp(at - .5, np.arange(len(loud)), loud) / top
    return [round(100 * min(1.0, float(k)) ** .7) for k in v]


def bars(v: list[int], t: float) -> np.ndarray:
    """The height of every bar, 0..1: the sound of this moment in the middle, moving outwards. Same rule in preview.tsx."""
    d = np.abs(np.arange(BARS) - BARS // 2)
    now = np.interp(t * TICK - d * .8, np.arange(len(v)), v) / 100 if v else np.zeros(BARS)
    return np.maximum(.07, now * (1 - .75 * (d / (BARS // 2 + 1)) ** 2))


# -- a picture for a recording ---------------------------------------------------


def _art(src: Path, extra: Path) -> np.ndarray | None:
    """The cover inside the file, or the one that came with the download."""
    import cv2
    raw = extra.read_bytes() if extra.is_file() else quick(["ffmpeg", "-v", "error", "-nostdin", "-i", str(src), "-map", "0:v:0", "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"], 60).stdout
    im = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR) if raw else None
    if im is None or min(im.shape[:2]) < 32:
        return None
    h, w = im.shape[:2]
    m = min(h, w)
    return im[(h - m) // 2:(h + m) // 2, (w - m) // 2:(w + m) // 2]


def picture(art: np.ndarray | None, title: str, W: int, H: int) -> np.ndarray:
    """The cover on its own blurred colors; without one, a soft gradient whose color depends on the title."""
    import cv2
    if art is None:
        hue = zlib.crc32(title.encode()) % 180
        a, b = (cv2.cvtColor(np.uint8([[[h % 180, s, v]]]), cv2.COLOR_HSV2BGR)[0, 0].astype(np.float32) for h, s, v in ((hue, 150, 120), (hue + 22, 190, 32)))
        k = (np.linspace(0, .75, H)[:, None] + np.linspace(0, .25, W)[None])[..., None]
        noise = np.random.default_rng(1).normal(0, .8, (H, W, 1))  # otherwise dark gradients show bands
        return np.clip(a * (1 - k) + b * k + noise, 0, 255).astype(np.uint8)
    m = max(W, H)
    back = cv2.resize(cv2.GaussianBlur(cv2.resize(art, (64, 64), interpolation=cv2.INTER_AREA), (0, 0), 5), (m, m), interpolation=cv2.INTER_CUBIC)
    out = (back[(m - H) // 2:(m - H) // 2 + H, (m - W) // 2:(m - W) // 2 + W] * .5).astype(np.float32)
    side = int(min(W * .64, H * .38))
    x, y, r = (W - side) // 2, int(H * .34 - side / 2), side // 18
    mask = np.zeros((side, side), np.uint8)
    cv2.rectangle(mask, (r, 0), (side - r, side), 255, -1)
    cv2.rectangle(mask, (0, r), (side, side - r), 255, -1)
    for cx in (r, side - r - 1):
        for cy in (r, side - r - 1):
            cv2.circle(mask, (cx, cy), r, 255, -1, cv2.LINE_AA)
    k = (mask / 255.0)[..., None]
    out[y:y + side, x:x + side] = cv2.resize(art, (side, side), interpolation=cv2.INTER_AREA if art.shape[0] > side else cv2.INTER_CUBIC) * k + out[y:y + side, x:x + side] * (1 - k)
    return out.astype(np.uint8)


def dress(src: Path, dst: Path, title: str, aspect: str, codec: str, duration: float, cancel=None) -> None:
    """Makes a video out of a recording. The picture stands still, so ten seconds are encoded and then repeated."""
    import cv2
    W, H = SIZES[aspect]
    still, loop, tmp = (dst.with_name(f"dress.part.{x}") for x in ("png", "loop.mp4", "mp4"))
    try:
        still.write_bytes(cv2.imencode(".png", picture(_art(src, src.with_name("cover.art")), title, W, H))[1].tobytes())
        run(["-loop", "1", "-framerate", "25", "-t", "10", "-i", still, "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "medium", "-crf", "19",
             "-g", "250", "-bf", "0", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", loop], cancel)
        run(["-stream_loop", "-1", "-i", loop, "-i", src, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-t", f"{duration:.3f}",  # -shortest does not stop a loop that is only copied
             *(["-c:a", "copy"] if codec == "aac" else ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]), "-movflags", "+faststart", tmp], cancel)
        swap(tmp, dst)
    except cv2.error as e:
        raise MediaError(f"A picture for this recording could not be made: {e}") from None
    finally:
        for f in (still, loop, tmp):
            f.unlink(missing_ok=True)
