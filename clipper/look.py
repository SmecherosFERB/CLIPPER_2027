"""Color: automatic correction, manual sliders and LUT files. The browser preview applies exactly the same numbers."""
from __future__ import annotations

import functools
import re
from pathlib import Path

import numpy as np

from .config import LIBRARY
from .media import quick, seek_opts
from .models import Look

Grade = tuple[float, float, float, float, float]
NEUTRAL: Grade = (1.0, 0.0, 1.0, 0.0, 0.0)


def hdr_to_sdr() -> str:
    """HLG/PQ footage (iPhone, HDR): without this the picture looks washed out."""
    return ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


@functools.lru_cache(maxsize=128)
def measure(source: Path, start: float, end: float, hdr: bool = False) -> Grade:
    """What the footage of a clip needs: exposure, contrast and white balance, gently."""
    n = 12
    vf = f"fps={n / max(1, end - start):.5f},scale=96:54:flags=area:out_color_matrix=bt709:out_range=tv," + (hdr_to_sdr() + "," if hdr else "") + "format=yuv444p"
    raw = quick(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", *seek_opts(source), "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
                 "-i", str(source), "-map", "0:v:0", "-an", "-vf", vf, "-f", "rawvideo", "-"], 120).stdout
    k = 96 * 54
    f = np.frombuffer(raw[:len(raw) // (3 * k) * 3 * k], np.uint8).reshape(-1, 3, k).astype(np.float32)
    if not len(f):
        return NEUTRAL
    y, u, v = f[:, 0].ravel(), f[:, 1].ravel() - 128, f[:, 2].ravel() - 128
    seen = y > 20  # black bars say nothing about the footage
    if seen.mean() < .2:
        return NEUTRAL
    y, u, v = y[seen], u[seen], v[seen]
    lo, mid, hi = np.percentile(y, (1.5, 50, 98.5))
    a = float(np.clip((226 - 24) / max(60, hi - lo), 1, 1.28))
    top = (lo + hi) / 2
    b = float(np.clip(((125 - top) * .35 + (112 - mid) * .3) / 219, -.08, .1))
    b += .5 - .5 * a  # contrast turns around the middle gray
    gray = (np.abs(u) < 16) & (np.abs(v) < 16) & (y > 50) & (y < 215)
    du = dv = 0.0
    if gray.mean() > .08:
        du, dv = (float(np.clip(-.65 * x[gray].mean(), -6, 6)) for x in (u, v))
    s = float(np.clip(1 + (13 - np.hypot(u, v).mean()) * .02, 1, 1.18))
    return round(a, 4), round(b, 4), round(s, 4), round(du, 2), round(dv, 2)


def grade(k: Look, first: Grade = NEUTRAL) -> Grade:
    """(a, b, s, du, dv): luma = a*luma + b (0..1), chroma = s*chroma + d (8-bit units). `first` is applied before the sliders."""
    up = .16 * k.fade
    a, b = (1 - up) * k.contrast, (1 - up) * (.5 - .5 * k.contrast + k.brightness) + up
    s, du, dv = k.saturation, -14 * k.warmth + 9 * k.tint, 14 * k.warmth + 9 * k.tint
    a0, b0, s0, u0, v0 = first
    return tuple(round(x, 5) for x in (a * a0, a * b0 + b, s * s0, s * u0 + du, s * v0 + dv))


def look_filter(k: Look, first: Grade = NEUTRAL) -> str:
    """The color, as a per-channel table (same formula as the preview matrix)."""
    out = []
    a, b, s, du, dv = grade(k, first)
    if (a, b, s, du, dv) != NEUTRAL:
        out.append(f"lutyuv=y=clip((val-16)*{a:.4f}+{16 + 219 * b:.2f}\\,16\\,235)"
                   f":u=clip((val-128)*{s:.4f}+{128 + du:.2f}\\,16\\,240):v=clip((val-128)*{s:.4f}+{128 + dv:.2f}\\,16\\,240)")
    if k.sharpen:
        out.append(f"unsharp=5:5:{1.2 * k.sharpen:.2f}:5:5:0")
    return "".join("," + x for x in out)


# -- LUT ----------------------------------------------------------------------


class BadLut(ValueError):
    pass


def read_cube(path: Path) -> np.ndarray:
    """A .cube file as an N x N x N x 3 table, indexed by blue, green, red."""
    n, rows = 0, []
    lo, hi = np.zeros(3), np.ones(3)
    for line in path.read_text("utf-8", "replace").splitlines():
        line = line.strip()
        if not line or line[0] == "#":
            continue
        if m := re.match(r"LUT_3D_SIZE\s+(\d+)", line):
            n = int(m[1])
        elif line.startswith("DOMAIN_M"):
            v = np.array([float(x) for x in line.split()[1:4]])
            lo, hi = (v, hi) if line.startswith("DOMAIN_MIN") else (lo, v)
        elif line[0] in "0123456789-+.":
            rows.append(line.split()[:3])
    try:
        t = np.array(rows, np.float32)
    except ValueError as e:
        raise BadLut("The LUT file is damaged.") from e
    if not 2 <= n <= 65 or t.shape != (n ** 3, 3) or not np.isfinite(t).all():
        raise BadLut("Only 3D LUT files in .cube format, up to 65 points, can be used.")
    if lo.any() or (hi != 1).any():
        raise BadLut("This LUT expects a different value range than video uses.")
    return np.clip(t, 0, 1).reshape(n, n, n, 3)


def lut_file(k: Look, cache: Path) -> Path | None:
    """The chosen LUT, already mixed with the untouched picture at the requested strength."""
    f = LIBRARY / f"{k.lut}.cube"
    if not k.lut or not k.lut_strength or not f.is_file():
        return None
    out = cache / f"lut_{k.lut}_{round(100 * k.lut_strength)}.cube"
    if not out.exists():
        t = read_cube(f)
        n = len(t)
        x = np.linspace(0, 1, n, dtype=np.float32)
        same = np.stack([*np.meshgrid(x, x, x, indexing="ij")][::-1], -1)
        t = same + (t - same) * k.lut_strength
        cache.mkdir(exist_ok=True)
        with out.open("w") as o:
            o.write(f"LUT_3D_SIZE {n}\n")
            np.savetxt(o, t.reshape(-1, 3), "%.6f")
    return out


def lut_filter(path: Path | None) -> str:
    from .media import filter_path
    return "" if path is None else (f",scale=in_color_matrix=bt709:in_range=tv,format=gbrp,lut3d=file={filter_path(path)}:interp=tetrahedral,"
                                    "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p")
