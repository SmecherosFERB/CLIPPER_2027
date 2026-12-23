"""Sound effects, made on the spot: nothing to download and no license to worry about."""
from __future__ import annotations

import functools
import wave
from pathlib import Path

import numpy as np

SR = 48000


def _noise(n: int) -> np.ndarray:
    return np.random.default_rng(7).normal(size=n)


@functools.lru_cache(maxsize=8)
def sound(kind: str) -> tuple[np.ndarray, float]:
    """The samples (peak 1) and how many seconds before the moment it must start, so that its peak falls on the cut."""
    def t(sec):
        return np.arange(int(sec * SR)) / SR
    if kind == "whoosh":  # noise through a band that rises and falls
        x = t(.42)
        n = _noise(len(x))
        spec, f = np.fft.rfft(n), np.fft.rfftfreq(len(n), 1 / SR)
        out = np.zeros(len(x))
        for c, at in ((350, .10), (800, .15), (1700, .19), (3200, .22), (1500, .28), (600, .33)):
            band = np.fft.irfft(spec * np.exp(-.5 * (np.log2(np.maximum(f, 1) / c) / .45) ** 2), len(n))
            out += band / np.abs(band).max() * np.exp(-.5 * ((x - at) / .055) ** 2)
        y, lead = out, .2
    elif kind == "pop":
        x = t(.12)
        y, lead = np.sin(2 * np.pi * (180 * x + 520 / 38 * (1 - np.exp(-38 * x)))) * np.exp(-34 * x) * np.minimum(1, x / .002), 0
    elif kind == "click":
        x = t(.05)
        y, lead = (np.sin(2 * np.pi * 2400 * x) * .6 + _noise(len(x)) * .25) * np.exp(-160 * x), 0
    else:  # ding
        x = t(1.1)
        y = sum(a * np.sin(2 * np.pi * f * x) * np.exp(-d * x) for f, a, d in ((1318.5, 1, 4.5), (2637, .45, 7), (3955, .2, 11)))
        y, lead = y * np.minimum(1, x / .003), 0
    fade = np.minimum(1, (len(y) - np.arange(len(y))) / (.004 * SR))
    y = y * fade
    return (y / np.abs(y).max()).astype(np.float32), lead


def track(kind: str, moments: list[float], length: float, volume: float, path: Path) -> Path | None:
    """A sound track as long as the clip, with the effect at each moment."""
    if kind == "none" or not moments:
        return None
    y, lead = sound(kind)
    out = np.zeros(int(length * SR) + 1, np.float32)
    for m in moments:
        a = int((m - lead) * SR)
        s, e = max(0, a), min(len(out), a + len(y))
        if e > s:
            out[s:e] += y[s - a:e - a]
    path.parent.mkdir(exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(out * volume, -1, 1) * 32767).astype("<i2").tobytes())
    return path
