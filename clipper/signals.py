"""Per-second signals: volume, laughter/applause/shouting, movement, frame cuts, "most replayed"."""
from __future__ import annotations

import csv
import functools
import logging
import subprocess
import threading
import wave
from pathlib import Path

import numpy as np

from .config import ASSETS, MODELS, swap
from .media import Cancelled
from .safe import Watch

log = logging.getLogger("clipper")
HOP = 0.5  # signal resolution, in seconds
_YAMNET = "https://huggingface.co/zeropointnine/yamnet-onnx/resolve/main/yamnet.onnx"
_REACT = {  # AudioSet classes -> how much they say about a strong reaction
    "Laughter": 1.0, "Belly laugh": 1.0, "Giggle": .8, "Chuckle, chortle": .8, "Snicker": .7, "Baby laughter": .8,
    "Applause": .8, "Clapping": .6, "Cheering": 1.0, "Crowd": .4, "Shout": .8, "Yell": .8, "Screaming": .9,
    "Children shouting": .6, "Gasp": .8, "Whoop": .9, "Explosion": .6, "Gunshot, gunfire": .5,
}


def grid(duration: float) -> int:
    return max(1, int(np.ceil(duration / HOP)))


def loudness(wav: Path, duration: float) -> np.ndarray:
    """RMS in dB for each step, read in chunks."""
    n = grid(duration)
    out = np.full(n, -80.0, np.float32)
    with wave.open(str(wav)) as w:
        step = int(w.getframerate() * HOP)
        for i in range(0, n, 1200):
            x = np.frombuffer(w.readframes(step * 1200), np.int16).astype(np.float32) / 32768
            k = len(x) // step
            if not k:
                break
            rms = np.sqrt((x[:k * step].reshape(k, step) ** 2).mean(1) + 1e-9)
            out[i:i + k] = (20 * np.log10(rms))[:max(0, n - i)]
    return np.round(out, 1)  # inaudible differences between ffmpeg versions do not change the ranking


def quiet_point(wav: Path, t: float, lo: float, hi: float) -> float:
    """The quietest moment in [lo, hi], preferring those close to t. Transcript times are approximate;
    this shows where speech really ends."""
    if hi - lo < .04:
        return t
    with wave.open(str(wav)) as w:
        sr = w.getframerate()
        a = max(0, int((lo - .03) * sr))
        w.setpos(min(a, w.getnframes()))
        x = np.frombuffer(w.readframes(int((hi - lo + .06) * sr)), np.int16).astype(np.float32) / 32768
    hop = sr // 100
    n = len(x) // hop
    if n < 6:
        return t
    p = np.convolve((x[:n * hop].reshape(n, hop) ** 2).mean(1), np.ones(3) / 3, "same")
    at = a / sr + (np.arange(n) + .5) / 100
    db = np.maximum(10 * np.log10(p + 1e-9), -60)
    ok = (at >= lo) & (at <= hi)
    ok[[0, -1]] = False  # the edges of the average are false minima
    if not ok.any():
        return t
    cost = np.where(ok, db + 16 * np.abs(at - t), np.inf)
    k = int(cost.argmin())
    now = int(np.abs(at - t).argmin())
    return round(float(at[k]), 3) if db[k] < db[now] - 3 else t  # below 3 dB the difference is inaudible


@functools.lru_cache(maxsize=256)
def voice(wav: Path, start: float, end: float) -> tuple[tuple[float, float], ...]:
    """Where someone speaks between start and end (time relative to start), from the sound, not from the transcript."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        with wave.open(str(wav)) as w:
            sr = w.getframerate()
            w.setpos(min(int(start * sr), w.getnframes()))
            x = np.frombuffer(w.readframes(int((end - start) * sr)), np.int16).astype(np.float32) / 32768
        if sr != 16000 or len(x) < 1024:
            return ()
        found = get_speech_timestamps(x, VadOptions(min_silence_duration_ms=100, speech_pad_ms=30, min_speech_duration_ms=100))
        return tuple((v["start"] / sr, v["end"] / sr) for v in found)
    except Exception as e:  # without the detector we cut from the transcript only
        log.warning("voice detector: %s", e)
        return ()


@functools.lru_cache(maxsize=1)
def _yamnet():
    """16 MB model, downloaded once. Without it we carry on with volume only."""
    import httpx
    import onnxruntime as ort
    f = MODELS / "yamnet.onnx"
    so = ort.SessionOptions()
    so.intra_op_num_threads = 2
    for again in (True, False):
        if not f.exists():
            tmp = f.with_suffix(".part")
            with httpx.stream("GET", _YAMNET, follow_redirects=True, timeout=60) as r, tmp.open("wb") as o:
                r.raise_for_status()
                for b in r.iter_bytes():
                    o.write(b)
            swap(tmp, f)
        try:
            s = ort.InferenceSession(str(f), so, providers=["CPUExecutionProvider"])
            break
        except Exception:
            f.unlink(missing_ok=True)  # damaged download: start over, once
            if not again:
                raise
    names = [r["display_name"] for r in csv.DictReader((ASSETS / "models" / "yamnet_class_map.csv").open(encoding="utf-8"))]
    w = np.array([_REACT.get(x, 0) for x in names], np.float32)
    return s, w


def reactions(wav: Path, duration: float, progress, cancel) -> np.ndarray:
    sess, weight = _yamnet()
    name = sess.get_inputs()[0].name
    n = grid(duration)
    out = np.zeros(n, np.float32)
    chunk = 60
    with wave.open(str(wav)) as w:
        for t in range(0, int(np.ceil(duration)), chunk):
            if cancel.is_set():
                raise Cancelled()
            x = np.frombuffer(w.readframes(chunk * 16000), np.int16).astype(np.float32) / 32768
            if len(x) < 16000:
                break
            scores = next(o for o in sess.run(None, {name: x}) if o.ndim == 2 and o.shape[1] == len(weight))
            r = (scores * weight).max(1)
            at = np.minimum(n - 1, ((t + np.arange(len(r)) * 0.48 + 0.48) / HOP).astype(int))
            np.maximum.at(out, at, r)
            progress(min(1, (t + chunk) / duration))
    return out


def visual(src: Path, duration: float, progress, cancel: threading.Event) -> tuple[np.ndarray, list[float]]:
    """Movement per step + the times of the cuts. For long videos we read keyframes only (about 20x faster)."""
    w, h = 64, 36
    fast = duration > 15 * 60
    fps = 1 / HOP if fast else 4
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error"]
    if fast:
        cmd += ["-skip_frame", "nokey"]
    cmd += ["-i", str(src), "-map", "0:v:0", "-an", "-sn", "-vf", f"fps={fps},scale={w}:{h}:flags=area,format=gray",
            "-f", "rawvideo", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = grid(duration)
    motion = np.zeros(n, np.float32)
    cuts: list[float] = []
    prev = None
    i = 0
    try:
        with Watch(p, cancel=cancel) as guard:
            while True:
                b = p.stdout.read(w * h)
                if len(b) < w * h:
                    break
                guard.beat()
                f = np.frombuffer(b, np.uint8).astype(np.float32)
                if prev is not None:
                    d = float(np.abs(f - prev).mean())
                    t = i / fps
                    k = min(n - 1, int(t / HOP))
                    motion[k] = max(motion[k], min(d, 40))
                    if d > 28:
                        cuts.append(round(t, 2))
                prev = f
                i += 1
                if i % 200 == 0:
                    progress(min(1, i / fps / max(1, duration)))
    finally:
        p.kill()
        p.wait()
    return motion, cuts


def heat(points: list, duration: float) -> np.ndarray | None:
    if not points:
        return None
    n = grid(duration)
    t = (np.arange(n) + 0.5) * HOP
    mid = [(a + b) / 2 for a, b, _ in points]
    v = np.interp(t, mid, [p[2] for p in points]).astype(np.float32)
    # the first seconds are always the "most viewed" because everyone starts there: not a real signal
    lead = t < max(points[0][1], duration * 0.015)
    if (~lead).any():
        v[lead] = np.minimum(v[lead], np.median(v[~lead]))
    return v


def smooth(x: np.ndarray, seconds: float) -> np.ndarray:
    k = max(1, int(round(seconds / HOP)))
    if k == 1 or len(x) < 2:
        return x
    pad = np.pad(x, (k // 2, k - 1 - k // 2), mode="edge")
    return np.convolve(pad, np.ones(k) / k, "valid")


def rank01(x: np.ndarray) -> np.ndarray:
    """The percentile of each value within its video: we compare moments with each other, not with other videos."""
    if len(x) < 2 or float(np.ptp(x)) < 1e-6:
        return np.full(len(x), 0.5, np.float32)
    s = np.sort(x)
    return ((np.searchsorted(s, x, "left") + np.searchsorted(s, x, "right")) / 2 / len(x)).astype(np.float32)


def _marked(x: np.ndarray, full: float) -> np.ndarray:
    """Percentiles, but flattened towards 0.5 when the signal barely varies: otherwise noise would look like a strong moment."""
    trust = min(1.0, float(x.max() - np.median(x)) / full) if len(x) else 0
    return .5 + (rank01(x) - .5) * trust


def energy(db: np.ndarray, react: np.ndarray | None, motion: np.ndarray, talk: bool) -> np.ndarray:
    """Energy curve 0..1: how much a moment stands out from the normal pace of the video."""
    speech = np.maximum(db, -50)
    burst = speech - smooth(speech, 90)  # relative to the local average, not to the whole video
    a = _marked(smooth(burst, 2), 4)  # dB
    mv = smooth(motion, 2)
    m = _marked(mv, 1 + .5 * float(np.median(mv)) if len(mv) else 1)
    e = 0.7 * a + 0.3 * m if talk else 0.5 * a + 0.5 * m
    if react is not None:
        r = np.clip(smooth(react, 1.5) / 0.35, 0, 1)
        e = np.maximum(e * 0.8, 0.0) + 0.2 * e * r + 0.45 * r
    return np.clip(e, 0, 1).astype(np.float32)
