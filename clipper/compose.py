"""Composes a frame from the plan: panels, background, transitions, emoji, logo and progress bar."""
from __future__ import annotations

import bisect
import math

import numpy as np

from .annotate import EMOJI
from .config import LIBRARY
from .framing import at, zoom_at
from .models import Recipe
from .soundwave import BARS, bars

LENGTH = {"flash": .22, "zoom": .28, "shake": .32, "blur": .26, "dip": .24}  # seconds; the preview uses the same numbers


def planes(buf: np.ndarray, w: int, h: int) -> list[np.ndarray]:
    n, q = w * h, w * h // 4
    return [buf[:n].reshape(h, w), buf[n:n + q].reshape(h // 2, w // 2), buf[n + q:n + 2 * q].reshape(h // 2, w // 2)]


def yuv(c: str) -> tuple[int, int, int]:
    return tuple(round(float(x)) for x in _yuv(*(np.float32(int(c[i:i + 2], 16)) for i in (1, 3, 5))))


def _yuv(r, g, b):
    y = .2126 * r + .7152 * g + .0722 * b
    return 16 + y * 219 / 255, 128 + (b - y) / 1.8556 * 224 / 255, 128 + (r - y) / 1.5748 * 224 / 255


def picture(name: str) -> np.ndarray | None:
    """An image from the library, 8 bits, BGR or BGRA."""
    import cv2
    f = next((x for x in LIBRARY.glob(f"{name}.*") if x.suffix != ".json"), None) if name else None
    im = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_UNCHANGED) if f else None
    if im is None:
        return None
    if im.ndim == 3 and im.shape[2] == 3:  # photos from a phone say in a note which side is up; only this mode reads it
        im = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_COLOR)
    if im.dtype != np.uint8:
        im = (im / 257).astype(np.uint8)
    return cv2.cvtColor(im, cv2.COLOR_GRAY2BGR) if im.ndim == 2 else im


class Compositor:
    """Works directly in YUV 4:2:0 (separate planes): source colors stay untouched and we move half the data."""

    def __init__(self, pl: dict, W: int, H: int, r: Recipe, beats: list[float] = (), stickers: list[dict] = (), layers: list = ()):
        import cv2
        self.cv2, self.pl, self.W, self.H, self.r = cv2, pl, W, H, r
        self.i = 0
        self.buf = np.empty(W * H * 3 // 2, np.uint8)
        self.out = planes(self.buf, W, H)
        self.still = self._still_background()
        self.beats, self.fx = list(beats), r.cuts.transition
        self.stickers = [s | dict(im=None) for s in stickers]
        self.layers = list(layers)
        self.logo = self._logo(r)
        self.bar = yuv(r.brand.progress_color) if r.brand.progress else None
        self.wave = yuv(r.brand.wave_color) if r.brand.wave and pl.get("wave") else None
        self.line = yuv(pl["divider_color"]) if pl.get("divider") else None
        self.dark = self._vignette(r.look.vignette) if r.look.vignette else None
        self.round = self._corners(max(2, int(pl.get("radius", 0) * W) // 2 * 2)) if pl.get("radius") else None

    # -- prepared once ----------------------------------------------------------

    def _sprite(self, im: np.ndarray, w: int, h: int, alpha: float = 1.0) -> list[tuple[np.ndarray, np.ndarray]]:
        """The picture at the given size, ready to be laid over the frame: for each plane, (color x opacity, what is left of the frame)."""
        cv2 = self.cv2
        im = cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA if w < im.shape[1] else cv2.INTER_CUBIC).astype(np.float32)
        al = (im[..., 3] / 255 if im.shape[2] == 4 else np.ones((h, w), np.float32)) * alpha
        out = []
        for k, p in enumerate(_yuv(im[..., 2], im[..., 1], im[..., 0])):
            if k:
                out.append((cv2.resize(p * al, (w // 2, h // 2), interpolation=cv2.INTER_AREA), 1 - cv2.resize(al, (w // 2, h // 2), interpolation=cv2.INTER_AREA)))
            else:
                out.append((p * al, 1 - al))
        return out

    def _logo(self, r: Recipe):
        b, W, H = r.brand, self.W, self.H
        im = picture(b.logo)
        if im is None:
            return None
        w = max(8, int(W * b.logo_size))
        h = max(8, int(im.shape[0] * w / im.shape[1]))
        if h > H * .4:
            w, h = int(w * H * .4 / h), int(H * .4)
        w, h = max(2, w // 2 * 2), max(2, h // 2 * 2)
        m = int(W * .045)
        if b.logo_pos == "free":
            x, y = int(b.logo_x * W - w / 2), int(b.logo_y * H - h / 2)
        else:
            y = m if b.logo_pos[0] == "t" else H - h - m
            x = m if b.logo_pos[1] == "l" else W - w - m
        return min(max(0, x), W - w) // 2 * 2, min(max(0, y), H - h) // 2 * 2, self._sprite(im, w, h, b.logo_opacity)

    def _still_background(self):
        """A background that does not change from frame to frame."""
        kind, W, H = self.pl["background"], self.W, self.H
        cv2 = self.cv2
        if kind == "image":
            im = picture(self.pl.get("background_image", ""))
            if im is None:
                kind = "color"
            else:
                h, w = im.shape[:2]
                cw, ch = min(w, round(h * W / H)), min(h, round(w * H / W))
                x, y = (w - cw) // 2, (h - ch) // 2
                im = cv2.resize(im[y:y + ch, x:x + cw, :3], (W, H), interpolation=cv2.INTER_AREA).astype(np.float32)
                ps = _yuv(im[..., 2], im[..., 1], im[..., 0])
        if kind == "gradient":
            a, b = (np.array([int(self.pl[k][i:i + 2], 16) for i in (1, 3, 5)], np.float32) for k in ("background_color", "background_color2"))
            t = np.linspace(0, 1, H, dtype=np.float32)[:, None]
            noise = np.random.default_rng(1).random((H, W), np.float32) - .5  # hides the steps of a slow gradient
            ps = _yuv(*(np.repeat(a[i] + (b[i] - a[i]) * t, W, 1) + noise for i in range(3)))
        if kind in ("image", "gradient"):
            return [np.clip(cv2.resize(p, (W // 2, H // 2), interpolation=cv2.INTER_AREA) if k else p, 0, 255).round().astype(np.uint8) for k, p in enumerate(ps)]
        return yuv(self.pl["background_color"]) if kind == "color" else None

    def _vignette(self, amount: float):
        x, y = np.linspace(-1, 1, self.W, dtype=np.float32)[None], np.linspace(-1, 1, self.H, dtype=np.float32)[:, None]
        d = np.clip((np.sqrt((x * x + y * y) / 2) - .4) / .6, 0, 1)
        m = 1 - .78 * amount * d * d * (3 - 2 * d)
        out = []
        for k in range(3):
            q = self.cv2.resize(m, (self.W // 2, self.H // 2), interpolation=self.cv2.INTER_AREA) if k else m
            out.append(((q * 255).round().astype(np.uint8), ((1 - q) * (128 if k else 16)).round().astype(np.uint8)))
        return out

    def _corners(self, r: int):
        """The top left corner of a rounded rectangle, 0..1, for each plane."""
        c = (np.arange(r) + .5)[None]
        m = np.clip(r + .5 - np.hypot(r - c, r - c.T), 0, 1).astype(np.float32)
        return r, [m, self.cv2.resize(m, (r // 2, r // 2), interpolation=self.cv2.INTER_AREA)]

    # -- for every frame ----------------------------------------------------------

    def _moment(self, out_t: float) -> tuple[str, float, float]:
        """The transition playing now: which, how strong it still is (1 at the start, 0 at the end) and since when."""
        k = bisect.bisect_right(self.beats, out_t + 1e-6) - 1
        if self.fx == "none" or k < 0:
            return "none", 0, 0
        dt = out_t - self.beats[k]
        return (self.fx, 1 - dt / LENGTH[self.fx], dt) if dt < LENGTH[self.fx] else ("none", 0, 0)

    def frame(self, src: list[np.ndarray], t: float, out_t: float, done: float, bare: bool = False) -> np.ndarray:
        """t = moment in the source, out_t = moment in the finished clip. bare: without emoji, transitions and progress bar (for the cover)."""
        cv2, shots, W, H = self.cv2, self.pl["shots"], self.W, self.H
        while self.i + 1 < len(shots) and t >= shots[self.i]["e"] - 1e-3:
            self.i += 1
        while self.i and t < shots[self.i]["s"] - 1e-3:
            self.i -= 1
        sh = shots[self.i]
        z, dx = zoom_at(self.pl, t, sh), 0.0
        fx, p, dt = ("none", 0, 0) if bare else self._moment(out_t)
        if fx == "zoom":
            z *= 1 + .22 * p * p
        elif fx == "shake":
            z *= 1 + .06 * p
            dx = .022 * p * math.sin(dt * 75)
        fit = sh["layout"] == "fit"
        if fit or sh.get("open"):
            self._background(src, sh.get("area") or self.pl["box"])
        for q in sh["panels"]:
            x, y, w, h = q["dst"]
            x0, y0, x1, y1 = (round(v / 2) * 2 for v in (x * W, y * H, (x + w) * W, (y + h) * H))
            rect = at(q["path"], t)
            for k, (f, o) in enumerate(zip(src, self.out)):
                d = 2 if k else 1
                part = o[y0 // d:y1 // d, x0 // d:x1 // d]
                if fit and self.round:
                    r, m = self.round[0] // d, self.round[1][min(k, 1)]
                    spots = [(part[s1, s2], m[f1, f2]) for s1, f1 in ((slice(r), slice(None)), (slice(-r, None), slice(None, None, -1)))
                             for s2, f2 in ((slice(r), slice(None)), (slice(-r, None), slice(None, None, -1)))] if min(part.shape) > 2 * r else []
                    under = [s.copy() for s, _ in spots]
                self._cut(f, rect, part, z, dx)
                if fit and self.round:
                    for (s, a), u in zip(spots, under):
                        s[:] = (s * a + u * (1 - a) + .5).astype(np.uint8)
        if self.line and len(sh["panels"]) == 2:
            y, hh = sh.get("seam", sh["panels"][1]["dst"][1]) * H, max(2, self.pl["divider"] * H)
            for k, o in enumerate(self.out):
                d = 2 if k else 1
                o[round((y - hh / 2) / 2) * 2 // d:round((y + hh / 2) / 2) * 2 // d] = self.line[k]
        for x in () if bare else self.layers:
            if x.x["a"] <= out_t < x.x["b"]:
                x.draw(self.out, out_t, self._cut)
        if self.dark:
            for o, (m, add) in zip(self.out, self.dark):
                cv2.multiply(o, m, dst=o, scale=1 / 255)
                cv2.add(o, add, dst=o)
        if fx in ("flash", "dip"):
            a = .8 * p * p if fx == "flash" else p
            for k, o in enumerate(self.out):
                cv2.addWeighted(o, 1 - a, o, 0, a * (128 if k else 235 if fx == "flash" else 16), dst=o)
        elif fx == "blur":
            n = int(W * .035 * p)
            for k, o in enumerate(self.out):
                m = (n // 2 if k else n) | 1
                if m > 1:
                    o[:] = cv2.blur(cv2.blur(o, (m, m)), (m, m))
        if self.logo:
            self._lay(*self.logo)
        if bare:
            return self.buf
        for s in self.stickers:
            if s["a"] <= out_t < s["b"]:
                self._sticker(s, out_t - s["a"])
        if self.wave:
            self._wave(out_t)
        if self.bar:
            hh = max(2, round(H * self.r.brand.progress_height / 200) * 2)
            ww = int(W * done) // 2 * 2
            top = self.r.brand.progress_pos == "top"
            for k, o in enumerate(self.out):
                d = 2 if k else 1
                o[slice(hh // d) if top else slice((H - hh) // d, None), :ww // d] = self.bar[k]
        return self.buf

    def _wave(self, t: float) -> None:
        b, W, H = self.r.brand, self.W, self.H
        step = b.wave_width * W / BARS
        thick = max(2, round(step * .56 / 2) * 2)
        for i, v in enumerate(bars(self.pl["wave"], t)):
            x = round((W * (1 - b.wave_width) / 2 + step * (i + .22)) / 2) * 2
            half = max(1, round(v * b.wave_height * H / 4)) * 2
            y = round(b.wave_y * H / 2) * 2
            for k, o in enumerate(self.out):
                d = 2 if k else 1
                o[max(0, y - half) // d:(y + half) // d, x // d:(x + thick) // d] = self.wave[k]

    def _sticker(self, s: dict, dt: float) -> None:
        if s["im"] is None:
            s["im"], s["sizes"] = self.cv2.imdecode(np.fromfile(str(EMOJI / s["file"]), np.uint8), self.cv2.IMREAD_UNCHANGED), {}
        p = min(1, dt / .24)  # comes in slightly larger, then settles
        size = max(4, round(s["size"] * self.W * (1 + 2.2 * (p - 1) ** 3 + 1.2 * (p - 1) ** 2) / 2) * 2)
        if size not in s["sizes"]:
            s["sizes"][size] = self._sprite(s["im"], size, size)
        self._lay(round((s["x"] * self.W - size / 2) / 2) * 2, round((s["y"] * self.H - size / 2) / 2) * 2, s["sizes"][size])

    def _lay(self, x: int, y: int, sprite) -> None:
        """Puts a prepared picture over the frame; what falls outside is cut."""
        for k, (o, (pm, inv)) in enumerate(zip(self.out, sprite)):
            xx, yy = (x // 2, y // 2) if k else (x, y)
            h, w = pm.shape
            a, b, c, d = max(0, -yy), min(h, o.shape[0] - yy), max(0, -xx), min(w, o.shape[1] - xx)
            if b > a and d > c:
                roi = o[yy + a:yy + b, xx + c:xx + d]
                roi[:] = np.clip(roi * inv[a:b, c:d] + pm[a:b, c:d] + .5, 0, 255).astype(np.uint8)

    def _cut(self, f, rect, dst, z, dx=0.0):
        x, y, rw, rh = rect
        h, w = dst.shape
        fh, fw = f.shape
        if z != 1.0:
            x, y, rw, rh = x + rw * (1 - 1 / z) / 2, y + rh * (1 - 1 / z) * .42, rw / z, rh / z
        x += dx * rw
        sx, sy = rw * fw / w, rh * fh / h
        cv2 = self.cv2
        if sx > 1.6:  # large downscale: average first, otherwise edges turn jagged
            f = cv2.resize(f, None, fx=1 / sx, fy=1 / sy, interpolation=cv2.INTER_AREA)
            fh, fw = f.shape
            sx, sy = rw * fw / w, rh * fh / h
        # inverse matrix: sub-pixel crop, so panning does not jitter
        M = np.array([[sx, 0, x * fw + sx / 2 - .5], [0, sy, y * fh + sy / 2 - .5]], np.float32)
        dst[:] = cv2.warpAffine(f, M, (w, h), flags=(cv2.INTER_CUBIC if sx < .95 else cv2.INTER_LINEAR) | cv2.WARP_INVERSE_MAP,
                                borderMode=cv2.BORDER_REPLICATE)

    def _background(self, src, box):
        cv2, W, H = self.cv2, self.W, self.H
        if self.still is not None:
            for o, c in zip(self.out, self.still):
                o[:] = c
            return
        a = W / H
        bx, by, bw, bh = box
        for k, (f, o) in enumerate(zip(src, self.out)):
            f = f[int(by * f.shape[0]):round((by + bh) * f.shape[0]), int(bx * f.shape[1]):round((bx + bw) * f.shape[1])]
            fh, fw = f.shape
            sw, sh = min(fw, int(fh * a)), min(fh, int(fw / a))
            x, y = (fw - sw) // 2, (fh - sh) // 2
            s = cv2.resize(f[y:y + sh, x:x + sw], (max(16, W // 16), max(16, H // 16)), interpolation=cv2.INTER_AREA)
            s = cv2.GaussianBlur(s, (0, 0), 3.2).astype(np.float32)
            base = 128 if k else 16
            o[:] = cv2.resize((base + (s - base) * (.75 if k else .58)).astype(np.uint8), (o.shape[1], o.shape[0]), interpolation=cv2.INTER_LINEAR)
