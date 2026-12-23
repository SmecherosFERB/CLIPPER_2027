"""Rendering a clip: ffmpeg decodes, OpenCV composes the frame from the plan, ffmpeg encodes with subtitles and sound."""
from __future__ import annotations

import logging
import math
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

from . import lexicon as lx
from .captions import build_ass, build_srt
from .config import FONTS, LIBRARY, load_settings, swap
from .framing import at, build, cached, output_size
from .media import Cancelled, MediaError, encoder_args, last_line, probe, quick, seek_opts
from .models import Clip, Look, Recipe, Source
from .safe import Watch, explain_exit, need_disk
from .signals import voice


# -- clip timeline ------------------------------------------------------------

log = logging.getLogger("clipper")


def _spoken(a: float, b: float, speech, fillers: bool, gone: tuple[bool, bool]) -> list[tuple[float, float]]:
    """What is still audibly spoken inside a transcript pause: the tail of a word, the start of the next one or missed speech.
    gone: the word before or after is itself cut, so its edges are not kept."""
    out = []
    for s, e in speech:
        s, e = max(a, s), min(b, e)
        if e - s < .05:
            continue
        if e - s >= .7:
            out.append((s, e))
        elif s < a + .1:
            if not gone[0]:
                out.append((a, min(e, a + .4)))
        elif e > b - .1:
            if not gone[1]:
                out.append((max(s, b - .3), b))
        elif not fillers:  # an isolated, untranscribed "um" goes together with the filler words
            out.append((s, e))
    return out


def keep_segments(clip: Clip, r: Recipe, speech=()) -> list[tuple[float, float]]:
    """What we keep from the clip (time relative to the clip): no long pauses, filler words or manually cut words."""
    dur = clip.end - clip.start
    words = [(w.s - clip.start, w.e - clip.start, w.t, w.cut) for w in clip.words]
    gone = [cut or (r.cuts.remove_fillers and lx.is_filler(t)) for _, _, t, cut in words]
    drop: list[tuple[float, float]] = []
    for i, (s, e, t, cut) in enumerate(words):
        if gone[i]:
            p = words[i - 1][1] if i else 0.0
            n = words[i + 1][0] if i + 1 < len(words) else dur
            drop.append((max(p, s - .03), min(n, e + .04)))
    if r.cuts.remove_silence and words:
        pad = min(r.cuts.breath, r.cuts.max_pause / 2)
        marks = [0.0] + [x for s, e, _, _ in words for x in (s, e)] + [dur]
        for k in range(0, len(marks), 2):
            x = marks[k]
            quiet = []
            near = (k > 0 and gone[k // 2 - 1], k // 2 < len(gone) and gone[k // 2])
            for s, e in _spoken(x, marks[k + 1], speech, r.cuts.remove_fillers, near):
                quiet.append((x, s))
                x = e
            quiet.append((x, marks[k + 1]))
            for n, (a, b) in enumerate(quiet):
                if b - a <= r.cuts.max_pause:
                    continue
                a2, b2 = a + (pad if k or n else 0), b - pad
                if k + 2 >= len(marks) and n + 1 == len(quiet):
                    a2, b2 = a + .35, b  # leave a little breathing room at the end
                    if b - a < 1.7:  # probably laughter or applause kept on purpose
                        continue
                if b2 - a2 > .08:
                    drop.append((a2, b2))
    drop.sort()
    keep, t = [], 0.0
    for a, b in drop:
        a, b = max(0.0, a), min(dur, b)
        if a - t > .06:
            keep.append((t, a))
        t = max(t, b)
    if dur - t > .06:
        keep.append((t, dur))
    return keep or [(0.0, dur)]


def heard(folder: Path, clip: Clip, r: Recipe) -> tuple[tuple[float, float], ...]:
    """Speech in the clip audio, when we need to know which pauses are real pauses."""
    wav = folder / "audio.wav"
    return voice(wav, clip.start, clip.end) if r.cuts.remove_silence and clip.words and wav.exists() else ()


class Timeline:
    """Maps final clip time to source time (after cuts and speed)."""

    def __init__(self, keep: list[tuple[float, float]], speed: float, grid: float):
        self.keep = []
        for a, b in keep:  # aligned to frames: sound and picture stay in sync for any number of cuts
            a, b = round(a * grid) / grid, round(b * grid) / grid
            if b - a >= 1 / grid:
                self.keep.append((a, b))
        self.speed = speed
        self.out = [0.0]
        for a, b in self.keep:
            self.out.append(self.out[-1] + (b - a) / speed)
        self.duration = self.out[-1]

    def to_out(self, t: float) -> float | None:
        for (a, b), o in zip(self.keep, self.out):
            if t < a:
                return o
            if t <= b:
                return o + (t - a) / self.speed
        return self.duration

    def to_src(self, frames: np.ndarray, fps: float) -> np.ndarray:
        t = frames / fps
        i = np.clip(np.searchsorted(self.out, t, "right") - 1, 0, len(self.keep) - 1)
        a = np.array([k[0] for k in self.keep])
        b = np.array([k[1] for k in self.keep])
        return np.minimum(a[i] + (t - np.array(self.out)[i]) * self.speed, b[i] - 1e-4)

    def words(self, clip: Clip, fillers: bool) -> list[dict]:
        out = []
        for w in clip.words:
            if w.cut or (fillers and lx.is_filler(w.t)):
                continue
            s, e = self.to_out(w.s - clip.start), self.to_out(w.e - clip.start)
            if s is not None and e is not None and e - s > .01:
                out.append(dict(s=round(s, 3), e=round(e, 3), t=w.t))
        return out


def seams(pl: dict, tl: Timeline) -> list[tuple[float, float, float]]:
    """The intervals (in final clip time) with two panels and the line between them: the subtitle goes there, not over faces."""
    out = []
    for sh in pl["shots"]:
        if sh["layout"] in ("split", "stack"):
            a, b = tl.to_out(sh["s"]), tl.to_out(sh["e"])
            if b - a > .05:
                out.append((a, b, sh["panels"][1]["dst"][1]))
    return out


def sentence_beats(clip: Clip) -> list[float]:
    out = []
    for a, b in zip(clip.words, clip.words[1:]):
        if a.t[-1:] in ".?!…" or b.s - a.e > .5:
            t = b.s - clip.start - .04
            if not out or t - out[-1] > 1.8:
                out.append(round(t, 3))
    return out


def plan(folder: Path, src: Source, clip: Clip, r: Recipe, genre: str, cancel=None) -> dict:
    needs_faces = r.frame.layout in ("auto", "follow", "split", "stack")
    if needs_faces:
        an = cached(folder / "cache", folder / src.file, clip.start, clip.end, src.width, src.height, src.fps, cancel)
    else:
        an = dict(duration=clip.end - clip.start, cuts=[], faces=[], motion=[[0] * 16] * 9)
    return build(an, r.frame, src.width, src.height, genre, sentence_beats(clip), src.box)


def preview(folder: Path, src: Source, clip: Clip, r: Recipe, genre: str) -> dict:
    """Everything the browser needs to show the clip exactly as it will be rendered, without rendering it."""
    from .captions import groups, keyword, max_chars, shown
    pl = plan(folder, src, clip, r, genre)
    tl = Timeline(keep_segments(clip, r, heard(folder, clip, r)), r.cuts.speed, min(60.0, src.fps))
    W, H = output_size(r.frame)
    st, censor = r.captions, r.audio.censor != "off"
    gs = groups(tl.words(clip, r.cuts.remove_fillers), 1 if st.animation == "word" else st.max_words, max_chars(st, W, H))
    sm = seams(pl, tl) if st.smart else []
    return pl | dict(keep=tl.keep, length=round(tl.duration, 3), width=W, height=H, groups=[
        dict(y=next((v for a, b, v in sm if a <= g[0]["s"] + .05 < b), None),
             words=[dict(s=w["s"], e=w["e"], t=shown(w["t"], st, censor), key=keyword(w["t"])) for w in g]) for g in gs])


# -- composition --------------------------------------------------------------


class Compositor:
    """Composes the frame directly in YUV 4:2:0 (separate planes): source colors stay untouched and we move half the data."""

    def __init__(self, pl: dict, W: int, H: int, dw: int, dh: int, r: Recipe):
        import cv2
        self.cv2, self.pl, self.W, self.H, self.dw, self.dh, self.r = cv2, pl, W, H, dw, dh, r
        self.i = 0
        self.zooms = pl.get("zooms") or []
        self.buf = np.empty(W * H * 3 // 2, np.uint8)
        self.out = planes(self.buf, W, H)
        self.color = _yuv(pl["background_color"])
        self.logo = self._logo(r)
        self.bar = _yuv(r.brand.progress_color) if r.brand.progress else None

    def _logo(self, r: Recipe):
        f = next(LIBRARY.glob(f"{r.brand.logo}.*"), None) if r.brand.logo else None
        if not f:
            return None
        cv2 = self.cv2
        im = cv2.imdecode(np.fromfile(str(f), np.uint8), cv2.IMREAD_UNCHANGED)
        if im is None:
            return None
        if im.dtype != np.uint8:
            im = (im / 257).astype(np.uint8)
        if im.ndim == 2:
            im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
        w = max(8, int(self.W * r.brand.logo_size))
        h = max(8, int(im.shape[0] * w / im.shape[1]))
        if h > self.H * .4:
            w, h = int(w * self.H * .4 / h), int(self.H * .4)
        w, h = w // 2 * 2, h // 2 * 2
        im = cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA).astype(np.float32)
        al = (im[..., 3] / 255 if im.shape[2] == 4 else np.ones((h, w), np.float32)) * r.brand.logo_opacity
        B, G, R = im[..., 0], im[..., 1], im[..., 2]
        Y = .2126 * R + .7152 * G + .0722 * B
        ps = [16 + Y * 219 / 255, 128 + (B - Y) / 1.8556 * 224 / 255, 128 + (R - Y) / 1.5748 * 224 / 255]
        m = int(self.W * .045)
        y = (m if r.brand.logo_pos[0] == "t" else self.H - h - m) // 2 * 2
        x = (m if r.brand.logo_pos[1] == "l" else self.W - w - m) // 2 * 2
        out = []
        for k, p in enumerate(ps):
            q, a2 = p, al
            if k:
                pm = cv2.resize(p * al, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
                a2 = cv2.resize(al, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
                out.append((x // 2, y // 2, pm, 1 - a2))
            else:
                out.append((x, y, q * a2, 1 - a2))
        return out

    def frame(self, src: list[np.ndarray], t: float, done: float) -> np.ndarray:
        shots = self.pl["shots"]
        while self.i + 1 < len(shots) and t >= shots[self.i]["e"] - 1e-3:
            self.i += 1
        while self.i and t < shots[self.i]["s"] - 1e-3:
            self.i -= 1
        sh = shots[self.i]
        z = next((k for a, b, k in self.zooms if a <= t < b), 1.0)
        W, H = self.W, self.H
        if sh["layout"] == "fit":
            self._background(src)
        for p in sh["panels"]:
            x, y, w, h = p["dst"]
            x0, y0, x1, y1 = (round(v / 2) * 2 for v in (x * W, y * H, (x + w) * W, (y + h) * H))
            rect = at(p["path"], t)
            for k, (f, o) in enumerate(zip(src, self.out)):
                d = 2 if k else 1
                self._cut(f, rect, o[y0 // d:y1 // d, x0 // d:x1 // d], z)
        if self.logo:
            for o, (x, y, pm, inv) in zip(self.out, self.logo):
                h, w = pm.shape
                roi = o[y:y + h, x:x + w]
                roi[:] = (roi * inv + pm + .5).astype(np.uint8)
        if self.bar:
            hh = max(4, H // 160) // 2 * 2
            ww = int(W * done) // 2 * 2
            for k, o in enumerate(self.out):
                d = 2 if k else 1
                o[(H - hh) // d:, :ww // d] = self.bar[k]
        return self.buf

    def _cut(self, f, rect, dst, z):
        x, y, rw, rh = rect
        h, w = dst.shape
        fh, fw = f.shape
        if z != 1.0:
            x, y, rw, rh = x + rw * (1 - 1 / z) / 2, y + rh * (1 - 1 / z) * .42, rw / z, rh / z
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

    def _background(self, src):
        cv2, W, H = self.cv2, self.W, self.H
        if self.pl["background"] == "color":
            for o, c in zip(self.out, self.color):
                o[:] = c
            return
        a = W / H
        bx, by, bw, bh = self.pl["box"]
        for k, (f, o) in enumerate(zip(src, self.out)):
            f = f[int(by * f.shape[0]):round((by + bh) * f.shape[0]), int(bx * f.shape[1]):round((bx + bw) * f.shape[1])]
            fh, fw = f.shape
            sw, sh = min(fw, int(fh * a)), min(fh, int(fw / a))
            x, y = (fw - sw) // 2, (fh - sh) // 2
            s = cv2.resize(f[y:y + sh, x:x + sw], (max(16, W // 16), max(16, H // 16)), interpolation=cv2.INTER_AREA)
            s = cv2.GaussianBlur(s, (0, 0), 3.2).astype(np.float32)
            base = 128 if k else 16
            o[:] = cv2.resize((base + (s - base) * (.75 if k else .58)).astype(np.uint8), (o.shape[1], o.shape[0]), interpolation=cv2.INTER_LINEAR)


def planes(buf: np.ndarray, w: int, h: int) -> list[np.ndarray]:
    n, q = w * h, w * h // 4
    return [buf[:n].reshape(h, w), buf[n:n + q].reshape(h // 2, w // 2), buf[n + q:n + 2 * q].reshape(h // 2, w // 2)]


def _yuv(c: str) -> tuple[int, int, int]:
    r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
    y = .2126 * r + .7152 * g + .0722 * b
    return (round(16 + y * 219 / 255), round(128 + (b - y) / 1.8556 * 224 / 255), round(128 + (r - y) / 1.5748 * 224 / 255))


def _decode_filter(grid: float, dw: int, dh: int, hdr: bool) -> str:
    f = f"fps={grid:.6f},scale={dw}:{dh}:flags=bicubic"
    if hdr:  # HLG/PQ footage (iPhone, HDR): without this the picture looks washed out
        return f + (",zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
                    "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
    return f + ":out_color_matrix=bt709:out_range=tv,format=yuv420p"


# -- sound --------------------------------------------------------------------


STEREO = "aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
LIMIT_DB = -2.0  # headroom for the re-encoding done by platforms
PEAK = f"alimiter=limit={10 ** (LIMIT_DB / 20):.3f}:attack=5:release=60:level=disabled"


def voice_graph(tl: Timeline, clip: Clip, r: Recipe) -> tuple[list[str], str]:
    """The voice after cuts, speed, cleaning and censoring, before volume. Input 1 = the source."""
    n = len(tl.keep)
    g = [f"[1:a:0]{STEREO}" + (f",asplit={n}" if n > 1 else "") + "".join(f"[s{i}]" for i in range(n))]
    for i, (a, b) in enumerate(tl.keep):
        d = b - a
        fade = min(.012, d / 4)  # no clicks at the joins
        fin = f"afade=t=in:d={fade:.4f}," if i or a > 0 else ""
        g.append(f"[s{i}]atrim={a:.5f}:{b:.5f},asetpts=PTS-STARTPTS,apad=whole_dur={d:.5f},{fin}afade=t=out:st={d - fade:.4f}:d={fade:.4f}[k{i}]")
    fx = [f"atempo={r.cuts.speed:.4f}"] if r.cuts.speed != 1 else []
    if r.audio.clean:
        fx += ["highpass=f=80", f"afftdn=nr={6 + 18 * r.audio.clean:.1f}:nf=-{50 - 15 * r.audio.clean:.0f}:tn=1"]
    if r.audio.clarity:
        k = r.audio.clarity
        fx += [f"acompressor=threshold=0.09:ratio={1.5 + 2.5 * k:.2f}:attack=8:release=140:knee=4", f"equalizer=f=250:t=q:w=1:g={-2.5 * k:.2f}",
               f"equalizer=f=3600:t=q:w=0.9:g={4 * k:.2f}"]
    g.append("".join(f"[k{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1" + "".join("," + f for f in fx) + "[voice0]")
    cur = "voice0"
    if r.audio.censor != "off":
        bad = [(max(0, tl.to_out(w.s - clip.start)), tl.to_out(w.e - clip.start)) for w in clip.words if not w.cut and lx.is_profane(w.t)]
        if bad:
            cond = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in bad[:80])
            g.append(f"[{cur}]volume=0:enable='{cond}'[cen]")
            cur = "cen"
            if r.audio.censor == "beep":
                g.append(f"sine=frequency=1000:sample_rate=48000:duration={tl.duration:.3f},{STEREO},volume='if({cond},0.18,0)':eval=frame[bp]")
                g.append(f"[{cur}][bp]amix=inputs=2:duration=first:normalize=0[cen2]")
                cur = "cen2"
    return g, cur


def audio_graph(tl: Timeline, clip: Clip, r: Recipe, has_audio: bool, music: bool, gain: float = 0) -> tuple[str, str]:
    """Returns (filter_complex, final label). Input 1 = the source, 2 = the music. `gain` = the measured correction, in dB."""
    D = tl.duration
    if has_audio:
        g, cur = voice_graph(tl, clip, r)
        if r.audio.normalize:
            g.append(f"[{cur}]volume={gain:.2f}dB,{PEAK}[nrm]")
            cur = "nrm"
    else:
        g, cur = [f"anullsrc=r=48000:cl=stereo:d={D:.3f}[voice0]"], "voice0"
    if music:
        g.append(f"[2:a:0]{STEREO},atrim=0:{D:.3f},"
                 f"volume={r.audio.music_volume:.3f},afade=t=out:st={max(0, D - 1.2):.3f}:d=1.2[mus]")
        if has_audio and r.audio.duck:
            g.append(f"[{cur}]asplit=2[v1][v2]")
            g.append("[mus][v2]sidechaincompress=threshold=0.03:ratio=6:attack=40:release=450[md]")
            g.append(f"[v1][md]amix=inputs=2:duration=first:normalize=0,{PEAK}[aout]")
        else:
            g.append(f"[{cur}][mus]amix=inputs=2:duration=first:normalize=0,{PEAK}[aout]")
        cur = "aout"
    if r.cuts.fade_out:
        f = min(r.cuts.fade_out, D / 2)
        g.append(f"[{cur}]afade=t=out:st={D - f:.3f}:d={f:.3f}[afin]")
        cur = "afin"
    return ";".join(g), cur


def measure_gain(source: Path, tl: Timeline, clip: Clip, r: Recipe) -> float:
    """How much to raise or lower the voice to reach the requested level. One correction for the whole clip: no "breathing" volume."""
    g, cur = voice_graph(tl, clip, r)

    def measure(tail: str, outs: list[str]) -> bytes:
        maps = [x for o in outs for x in ("-map", f"[{o}]", "-f", "null", "-")]
        return quick(["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-f", "lavfi", "-i", "anullsrc=d=0.1", "-ss", f"{clip.start:.3f}",
                               "-t", f"{clip.end - clip.start + .2:.3f}", "-vn", "-i", str(source), "-filter_complex",
                               ";".join(g) + f";[{cur}]{tail}", *maps], 600).stderr

    out = measure("ebur128=framelog=quiet:peak=sample[o]", ["o"])
    m, top = re.findall(rb"I:\s+(-?[\d.]+) LUFS", out), re.findall(rb"Peak:\s+(-?[\d.]+) dBFS", out)
    level = float(m[-1]) if m else -70
    if level < -60:
        return 0.0  # silence: do not amplify the noise
    want = r.audio.loudness
    gain = max(-24.0, min(30.0, want - level))
    if not top or float(top[-1]) + gain <= LIMIT_DB:
        return gain
    # peaks hit the limiter, which also lowers perceived loudness: try a few steps and choose between them
    steps = [0, 1.5, 3, 4.5]
    out = measure(f"asplit={len(steps)}" + "".join(f"[a{k}]" for k in range(len(steps))) + ";" + ";".join(
        f"[a{k}]volume={gain + d:.2f}dB,{PEAK},ebur128@t{k}=framelog=quiet[o{k}]" for k, d in enumerate(steps)), [f"o{k}" for k in range(len(steps))])
    got = sorted((int(k), float(v)) for k, v in re.findall(rb"ebur128@t(\d)[^\[]*?I:\s+(-?[\d.]+) LUFS", out))
    if len(got) != len(steps):
        return gain
    return round(gain + float(np.interp(want, [v for _, v in got], steps)), 2)


def look_filter(k: Look) -> str:
    """The color, as a per-channel table (same formula as the preview matrix)."""
    out = []
    if (k.brightness, k.contrast, k.saturation, k.warmth) != (0, 1, 1, 0):
        w = 14 * k.warmth
        out.append(f"lutyuv=y=clip((val-125.5)*{k.contrast:.3f}+125.5+{219 * k.brightness:.2f}\\,16\\,235)"
                   f":u=clip((val-128)*{k.saturation:.3f}+128-{w:.2f}\\,16\\,240):v=clip((val-128)*{k.saturation:.3f}+128+{w:.2f}\\,16\\,240)")
    if k.sharpen:
        out.append(f"unsharp=5:5:{1.2 * k.sharpen:.2f}:5:5:0")
    return "".join("," + x for x in out)


def _ffpath(p: Path) -> str:
    """The path inside an ffmpeg filter argument (including "C:" on Windows)."""
    return "'" + str(p).replace("\\", "/").replace("'", "'\\\\\\''").replace(":", "\\:") + "'"


class _Feed:
    """Sends frames to the encoder on another thread, so decoding and composing do not wait for it."""

    def __init__(self, pipe):
        self.pipe, self.err, self.q = pipe, None, queue.Queue(4)
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _run(self):
        while (b := self.q.get()) is not None:
            data = memoryview(b)
            try:
                while data and not self.err:
                    data = data[self.pipe.write(data):]
            except (OSError, ValueError) as x:
                self.err = x  # keep draining the queue so nobody stays blocked

    def put(self, img: np.ndarray) -> None:
        if self.err:
            raise BrokenPipeError()
        self.q.put(img.copy())

    def close(self) -> None:
        self.stop()
        if self.err:
            raise BrokenPipeError()

    def stop(self) -> None:
        if self.th.is_alive():
            self.q.put(None)
            self.th.join()


def render(folder: Path, src: Source, clip: Clip, r: Recipe, genre: str, progress, cancel: threading.Event, plain: bool = False) -> dict:
    """plain: second attempt after an error, with the processor encoder only."""
    t_start = time.time()
    source = folder / src.file
    out_dir = folder / "clips"
    out_dir.mkdir(exist_ok=True)
    if not source.is_file():
        raise MediaError("The source video is missing from the disk. Press Resume to download it again or add the file once more.")
    need_disk(out_dir, int((clip.end - clip.start) * 3e6) + 100 * 2**20, "the render")
    W, H = output_size(r.frame)
    grid = min(60.0, src.fps)  # the rate at which we read the source
    fps = float(r.frame.fps or grid)
    keep = keep_segments(clip, r, heard(folder, clip, r))
    tl = Timeline(keep, r.cuts.speed, grid)
    if tl.duration < .3:
        raise MediaError("The clip would be empty: you cut all of its text.")
    pl = plan(folder, src, clip, r, genre, cancel)
    progress(.1)

    # do not decode more pixels than the clip shows
    need = max((max(p["dst"][3] * H / min(o[4] for o in p["path"]), p["dst"][2] * W / min(o[3] for o in p["path"]) * src.height / src.width)
                for s in pl["shots"] for p in s["panels"]), default=H)
    dh = min(src.height, int(math.ceil(need * 1.0 / 2) * 2))
    dh = max(2, dh // 2 * 2)
    dw = max(2, int(round(src.width * dh / src.height / 2) * 2))

    words = tl.words(clip, r.cuts.remove_fillers)
    ass = folder / "cache" / f"{clip.id}.ass"
    ass.parent.mkdir(exist_ok=True)
    ass.write_text(build_ass(words, tl.duration, W, H, r.captions, r.hook, clip.title, r.brand, r.audio.censor != "off",
                             seams(pl, tl) if r.captions.smart else []), "utf-8")
    (out_dir / f"{clip.id}.srt").write_text(build_srt(words), "utf-8")

    n_out = max(1, int(round(tl.duration * fps)))
    idx = np.minimum((tl.to_src(np.arange(n_out) + .0, fps) * grid + 1e-3).astype(int), int((clip.end - clip.start) * grid))
    music = next(LIBRARY.glob(f"{r.audio.music}.*"), None) if r.audio.music else None
    st = load_settings()
    gain = measure_gain(source, tl, clip, r) if src.has_audio and r.audio.normalize else 0
    if cancel.is_set():
        raise Cancelled()
    graph, label = audio_graph(tl, clip, r, src.has_audio, bool(music), gain)
    _, enc = encoder_args("x264" if plain else st.encoder, r.export.codec, r.export.quality)
    tmp = out_dir / f"{clip.id}.{os.getpid()}.part.mp4"
    dec = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", *seek_opts(source), "-ss", f"{clip.start:.3f}", "-t", f"{clip.end - clip.start + .2:.3f}",
           "-i", str(source), "-map", "0:v:0", "-an", "-vf", _decode_filter(grid, dw, dh, src.hdr) + look_filter(r.look), "-f", "rawvideo", "-"]
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{W}x{H}",
           "-r", f"{fps:.6f}", "-i", "-", "-ss", f"{clip.start:.3f}", "-t", f"{clip.end - clip.start + .2:.3f}", "-vn", "-i", str(source)]
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music)]
    f_out = min(r.cuts.fade_out, tl.duration / 2)
    dim = f",fade=t=out:st={tl.duration - f_out:.3f}:d={f_out:.3f}" if f_out else ""
    vf = f"[0:v]setparams=colorspace=bt709:range=tv,ass={_ffpath(ass)}:fontsdir={_ffpath(FONTS)}{dim},setsar=1[v]"
    cmd += ["-filter_complex", f"{vf};{graph}", "-map", "[v]", "-map", f"[{label}]", *enc, "-pix_fmt", "yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-g", str(int(fps * 2)),
            "-c:a", "aac", "-b:a", f"{r.export.audio_kbps}k", "-ar", "48000", "-t", f"{n_out / fps:.4f}", "-movflags", "+faststart", str(tmp)]
    comp = Compositor(pl, W, H, dw, dh, r)  # before the processes: if it fails, nothing stays running
    d = subprocess.Popen(dec, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
    e = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
    err: list[bytes] = []
    th = threading.Thread(target=lambda: err.append(e.stderr.read()), daemon=True)
    th.start()
    feed = _Feed(e.stdin)
    size = dw * dh * 3 // 2
    buf = np.empty(size, np.uint8)
    view = memoryview(buf)
    source_planes = planes(buf, dw, dh)
    cur, frame = -1, None
    try:
        with Watch(e, d, cancel=cancel) as guard:
            for k in range(n_out):
                want = int(idx[k])
                while cur < want:
                    got = 0
                    while got < size:
                        n = d.stdout.readinto(view[got:])
                        if not n:
                            break
                        got += n
                    if got < size:
                        if want - cur > grid:
                            log.warning("clip %s: the source picture ends %.1f s early", clip.id, (want - cur) / grid)
                        cur = 1 << 60  # the source ended slightly early: repeat the last frame
                        break
                    cur += 1
                    frame = source_planes
                if frame is None:
                    raise MediaError("Could not read the picture from the source in this range.")
                img = comp.frame(frame, want / grid, k / n_out)
                feed.put(img)
                guard.beat()
                if k % 15 == 0:
                    progress(.1 + .88 * k / n_out)
            guard.patience(900)  # the encoder is draining its queue, with no signs of life
            feed.close()
            e.stdin.close()
            e.wait()
    except (BrokenPipeError, OSError) as x:
        if not isinstance(x, BrokenPipeError):
            e.kill()
        e.wait()
        if e.returncode == 0:
            e.returncode = 1
    except BaseException:
        e.kill()
        raise
    finally:
        feed.stop()
        d.kill()
        d.wait()
        if e.poll() is None:
            e.wait()
        th.join(5)
        if e.returncode:
            tmp.unlink(missing_ok=True)
    if e.returncode:
        text = last_line(b"".join(err))
        why = explain_exit(e.returncode, text)
        raise MediaError(why if why != text else "Rendering failed: " + text)
    try:
        got = probe(tmp)["duration"]
    except MediaError:
        got = 0
    if abs(got - n_out / fps) > max(1, .05 * n_out / fps):
        tmp.unlink(missing_ok=True)
        raise MediaError("The render came out incomplete.")
    final = out_dir / f"{clip.id}.mp4"
    swap(tmp, final)
    return dict(file=final.name, size=final.stat().st_size, duration=round(n_out / fps, 2), took=round(time.time() - t_start, 1), at=time.time())
