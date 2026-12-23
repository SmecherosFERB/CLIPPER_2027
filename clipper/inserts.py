"""Your own pictures and videos over a part of the clip: the whole frame, its upper half or a card. The sound stays that of the clip."""
from __future__ import annotations

import functools
import logging
import subprocess
from pathlib import Path

import numpy as np

from .config import LIBRARY
from .look import hdr_to_sdr
from .media import MediaError, probe, rate
from .models import Clip

log = logging.getLogger("clipper")
VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ts", ".flv", ".wmv", ".mpg", ".mpeg", ".mts", ".3gp"}
GROW = .08  # how much a picture grows while it is shown; the preview uses the same number
FADE = .16  # seconds, for cards


def asset(aid: str) -> Path | None:
    return next((f for f in LIBRARY.glob(f"{aid}.*") if f.suffix != ".json"), None) if aid.isalnum() else None


@functools.lru_cache(maxsize=128)
def _facts(f: Path, stamp: float) -> dict | None:
    if f.suffix in VIDEO:
        try:
            i = probe(f)
        except MediaError:
            return None
        return dict(kind="video", w=i["width"], h=i["height"], d=i["duration"], hdr=i["hdr"])
    from .compose import picture
    im = picture(f.stem)
    return None if im is None else dict(kind="image", w=im.shape[1], h=im.shape[0], d=0, hdr=False)


def timeline(clip: Clip, tl) -> list[dict]:
    """What is shown when, in the time of the finished clip. A video shorter than its place ends earlier."""
    out = []
    for k, x in enumerate(clip.inserts):
        f = asset(x.asset)
        i = f and _facts(f, f.stat().st_mtime)
        if not i or x.e <= clip.start or x.s >= clip.end:
            continue
        a, b = (tl.to_out(min(max(t, clip.start), clip.end) - clip.start) for t in (x.s, x.e))
        if i["kind"] == "video":
            b = min(b, a + i["d"] - x.skip)
        if b - a >= .1:
            out.append(x.model_dump(exclude={"s", "e"}) | dict(k=k, a=round(a, 3), b=round(b, 3), kind=i["kind"], ratio=round(i["w"] / i["h"], 4), hdr=i["hdr"]))
    return out


def notes(clip: Clip, tl) -> list[dict]:
    """The texts of your own, in the time of the finished clip."""
    out = []
    for k, x in enumerate(clip.notes):
        if x.text.strip() and x.e > clip.start and x.s < clip.end:
            a, b = (tl.to_out(min(max(t, clip.start), clip.end) - clip.start) for t in (x.s, x.e))
            if b - a >= .1:
                out.append(dict(k=k, a=round(a, 3), b=round(b, 3), note=x))
    return out


def box(x: dict, W: int, H: int) -> tuple[int, int, int, int]:
    """Left, top, width, height in pixels. The preview has the same rule."""
    if x["style"] == "full":
        return 0, 0, W, H
    if x["style"] == "top":
        return 0, 0, W, round(H / 4) * 2
    w = min(x["size"] * W, .7 * H * x["ratio"])
    h = w / x["ratio"]
    top = min(max(0.0, x["y"] * H - h / 2), H - h)
    return round((W - w) / 4) * 2, round(top / 2) * 2, max(4, int(w / 2) * 2), max(4, int(h / 2) * 2)


class Layer:
    """One picture or video, drawn into the frames between a and b."""

    def __init__(self, x: dict, W: int, H: int, fps: float):
        self.x, self.fps, self.at, self.p, self.got = x, fps, box(x, W, H), None, -1
        self.ps = self.mask = None
        self.r = max(2, int(.03 * W))

    def open(self) -> None:
        import cv2

        from .compose import _yuv, picture, planes
        x, (_, _, w, h) = self.x, self.at
        a = np.ones((h, w), np.float32)
        if x["kind"] == "video":
            fit = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,crop={w}:{h}" if x["style"] != "card" else f"scale={w}:{h}:flags=bicubic"
            self.p = subprocess.Popen(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", *(["-ss", f"{x['skip']:.3f}"] if x["skip"] else []), "-i", str(asset(x["asset"])), "-map", "0:v:0", "-an",
                                       "-t", f"{x['b'] - x['a'] + .5:.3f}", "-vf", f"{hdr_to_sdr() + ',' if x['hdr'] else ''}fps={rate(self.fps)},{fit},scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                                       "-f", "rawvideo", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            self.buf = np.full(w * h * 3 // 2, 128, np.uint8)
            self.buf[:w * h] = 16
            self.ps = planes(self.buf, w, h)
        else:
            im = picture(x["asset"])
            if im is None:
                return
            if x["style"] != "card":  # filled, with a little more detail than needed, for the slow movement
                ih, iw = im.shape[:2]
                cw, ch = min(iw, max(1, round(ih * w / h))), min(ih, max(1, round(iw * h / w)))
                im = im[(ih - ch) // 2:(ih - ch) // 2 + ch, (iw - cw) // 2:(iw - cw) // 2 + cw]
                w, h = (int(v * (1 + GROW) / 2) * 2 for v in (w, h))
            im = cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA if w < im.shape[1] else cv2.INTER_CUBIC).astype(np.float32)
            if im.shape[2] == 4:
                if x["style"] == "card":
                    a = im[..., 3] / 255
                else:
                    im = im[..., :3] * im[..., 3:] / 255
            self.ps = [np.clip(cv2.resize(p, (w // 2, h // 2), interpolation=cv2.INTER_AREA) if k else p, 0, 255).round().astype(np.uint8)
                       for k, p in enumerate(_yuv(im[..., 2], im[..., 1], im[..., 0]))]
        if x["style"] == "card":
            r = min(self.r, w // 2, h // 2)
            c = (np.arange(r) + .5)[None]
            m = np.clip(r + .5 - np.hypot(r - c, r - c.T), 0, 1).astype(np.float32)
            for rows, cols, corner in ((slice(r), slice(r), m), (slice(r), slice(-r, None), m[:, ::-1]), (slice(-r, None), slice(r), m[::-1]), (slice(-r, None), slice(-r, None), m[::-1, ::-1])):
                a[rows, cols] *= corner
            self.mask = [a, cv2.resize(a, (w // 2, h // 2), interpolation=cv2.INTER_AREA)]

    def _forward(self, k: int) -> None:
        """Reads the video up to frame k. If it ends early, its last frame stays."""
        view = memoryview(self.buf)
        while self.p and self.got < k:
            n = 0
            while n < len(view) and (m := self.p.stdout.readinto(view[n:])):
                n += m
            if n < len(view):
                self.close()
            self.got += 1

    def draw(self, out: list[np.ndarray], t: float, cut) -> None:
        x = self.x
        if self.ps is None and self.got < 0:
            self.got = 0 if x["kind"] == "image" else -1
            self.open()
        if self.ps is None:
            return
        if x["kind"] == "video":
            self._forward(int((t - x["a"]) * self.fps + .5))
        left, top, w, h = self.at
        see = min(1.0, (t - x["a"] + 1 / self.fps) / FADE, (x["b"] - t) / FADE)
        for k, (o, p) in enumerate(zip(out, self.ps)):
            d = 2 if k else 1
            part = o[top // d:(top + h) // d, left // d:(left + w) // d]
            if self.mask:
                m = self.mask[min(k, 1)] * see
                part[:] = (p * m + part * (1 - m) + .5).astype(np.uint8)
            elif x["kind"] == "video":
                part[:] = p
            else:
                cut(p, (0, 0, 1, 1), part, 1 + GROW * (t - x["a"]) / (x["b"] - x["a"]) if x["move"] else 1.0)

    def close(self) -> None:
        if self.p:
            self.p.kill()
            self.p.stdout.close()
            self.p.wait()
            self.p = None
