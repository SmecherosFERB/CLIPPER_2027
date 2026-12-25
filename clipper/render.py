"""Rendering a clip: ffmpeg decodes, compose.py builds each frame from the plan, ffmpeg encodes with subtitles and sound."""
from __future__ import annotations

import logging
import math
import os
import queue
import re
import subprocess
import threading
import time
import wave
import zlib
from pathlib import Path

import numpy as np

from . import brain, bumper, effects, fonts, inserts, parts, soundwave, translate
from . import lexicon as lx
from .captions import build_ass, build_srt, for_sd, ink, keyword, layout, level, shown, split, stickers, suited, title_height
from .compose import Compositor, planes
from .config import LIBRARY, load_settings, swap
from .framing import build, cached, heads, moments, output_size
from .look import NEUTRAL, BadLut, hdr_to_sdr, look_filter, lut_file, lut_filter, measure
from .media import Cancelled, MediaError, draws_sd_colors, encoder_args, filter_path, last_line, probe, quick, rate, seek_opts
from .models import Clip, HookTitle, Recipe, Source, credited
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
    for i, (s, e, _, _) in enumerate(words):
        if gone[i]:
            p = words[i - 1][1] if i else 0.0
            n = words[i + 1][0] if i + 1 < len(words) else dur
            drop.append((max(p, s - .03), min(n, e + .04)))
    if r.cuts.remove_silence and words:
        still: list[tuple[float, float]] = []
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
                    still.append((a2, b2))
        # viewers clipped it although hardly anybody speaks: what they liked is in the silence, such as a long wait for an answer
        seen = any(x.startswith("clipped:") for x in clip.reasons) and "remove_silence" not in clip.overrides.get("cuts", {})
        if not (seen and sum(b - a for a, b in still) > .4 * dur):
            drop += still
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
                out.append(dict(s=round(s, 3), e=round(e, 3), t=w.t, sp=w.sp, em=w.em, hi=w.hi))
        return out


def timeline(folder: Path, src: Source, clip: Clip, r: Recipe) -> Timeline:
    src = parts.pick(folder, src, clip.start, clip.end)
    return Timeline(keep_segments(clip, r, heard(folder, clip, r)), r.cuts.speed, min(60.0, src.fps))


def seams(pl: dict, tl: Timeline) -> list[tuple[float, float, float]]:
    """The intervals (in final clip time) with two panels and the line between them: the subtitle goes there, not over faces."""
    out = []
    for sh in pl["shots"]:
        if sh["layout"] in ("split", "stack"):
            a, b = tl.to_out(sh["s"]), tl.to_out(sh["e"])
            if b - a > .05:
                out.append((a, b, sh.get("seam", sh["panels"][1]["dst"][1])))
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
    if src.recording and not clip.scenes:  # our own picture: always whole
        r = r.model_copy(update=dict(frame=r.frame.model_copy(update=dict(layout="fit", inset=0, radius=0))))
    src = parts.pick(folder, src, clip.start, clip.end)
    needs_faces = r.frame.layout in ("auto", "follow", "split", "stack") or any(x.layout in ("left", "right", "split") for x in clip.scenes)
    if needs_faces:
        an = cached(folder / "cache", folder / src.file, clip.start, clip.end, src.width, src.height, src.fps, cancel, src.shift)
    else:
        an = dict(duration=clip.end - clip.start, cuts=[], faces=[], motion=[[0] * 16] * 9)
    pl = build(an, r.frame, src.width, src.height, genre, sentence_beats(clip), src.box,
               [(x.s - clip.start, x.e - clip.start, x) for x in clip.scenes])
    return pl | dict(an=an)


def place_title(pl: dict, tl: Timeline, clip: Clip, r: Recipe, words: list[dict], title: str, sm: list) -> float:
    """The height of the title in this clip."""
    W, H = output_size(r.frame)
    an, dur = pl.pop("an"), tl.duration
    if not (r.hook.enabled and r.hook.smart):
        return r.hook.y
    until = min(dur, r.hook.seconds or dur)
    times = tl.to_src(np.linspace(.1, max(.1, until - .1), 10 if r.hook.seconds else 30), 1)
    st = r.captions
    levels = sorted({level(w["s"], st, sm) for w in words if w["s"] < until}) if st.enabled else []
    return round(title_height(r.hook, title, st, heads(an, pl, times), levels, W, H), 4)


def waves(folder: Path, clip: Clip, r: Recipe, tl: Timeline) -> list[int]:
    return soundwave.levels(folder / "audio.wav", clip.start, clip.end, tl) if r.brand.wave else []


def accents(pl: dict, tl: Timeline, clip: Clip, r: Recipe) -> None:
    """Adds to the plan the moments (in source time) that get a transition or a sound."""
    if r.cuts.transition != "none" or r.audio.sfx != "none":
        pl["beats"] = moments(pl, sentence_beats(clip), tl.keep, r.cuts.transition_gap)


def auto_look(folder: Path, src: Source, clip: Clip, r: Recipe) -> tuple:
    src = parts.pick(folder, src, clip.start, clip.end)
    return measure(folder / src.file, clip.start - src.shift, clip.end - src.shift, src.hdr) if r.look.auto else NEUTRAL


def preview(folder: Path, src: Source, clip: Clip, r: Recipe, genre: str) -> dict:
    """Everything the browser needs to show the clip exactly as it will be rendered, without rendering it."""
    r = credited(r, src)
    pl = plan(folder, src, clip, r, genre)
    tl = timeline(folder, src, clip, r)
    accents(pl, tl, clip, r)
    W, H = output_size(r.frame)
    st, censor = r.captions, r.audio.censor != "off"
    words, title, tr = tl.words(clip, r.cuts.remove_fillers), clip.title, None
    if to := translate.target(r, src.language):
        table = translate.known(folder, clip, to)
        rows = translate.lines(clip, words)
        spoken = {translate.said(g) for g in translate.sentences(words)}
        tr = dict(to=to, lines=[dict(text=x, out=table.get(x, ""), mine=f"{to}:{x}" in clip.lines, of="title" if x == title.strip() else "" if x in spoken else "post") for x in rows], left=sum(x not in table for x in rows))
        words, title = translate.apply(words, table), translate.posted(folder, clip, r, src.language).title
    st = suited(st, " ".join(w["t"] for w in words))
    gs = split(words, st, W, H)
    sm = seams(pl, tl) if st.smart else []
    high = place_title(pl, tl, clip, r, words, title, sm)
    return pl | dict(title_y=high) | dict(wave=waves(folder, clip, r, tl), keep=tl.keep, length=round(tl.duration, 3), width=W, height=H, title=title, translation=tr, inserts=inserts.timeline(clip, tl), notes=[dict(k=x["k"], a=x["a"], b=x["b"]) for x in inserts.notes(clip, tl)], auto=auto_look(folder, src, clip, r),
                     stickers=stickers(gs, tl.duration, W, H, st, sm, r.end, censor), groups=[
        dict(y=level(g[0]["s"], st, sm) if sm else None, color=ink(st, g[0]["sp"]), rows=(at := layout(texts := [shown(w["t"], st, censor) for w in g], st, W, H))[0], fit=round(at[1], 4),
             words=[dict(s=w["s"], e=w["e"], t=t, key=keyword(w["t"]), hi=w["hi"]) for w, t in zip(g, texts)]) for g in gs])


# -- picture ------------------------------------------------------------------


def _decode_filter(grid: float, dw: int, dh: int, hdr: bool) -> str:
    f = f"fps={rate(grid)},scale={dw}:{dh}:flags=bicubic"
    return f + "," + hdr_to_sdr() if hdr else f + ":out_color_matrix=bt709:out_range=tv,format=yuv420p"


# -- sound --------------------------------------------------------------------


STEREO = "aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
LIMIT_DB = -2.0  # headroom for the re-encoding done by platforms
PEAK = f"alimiter=limit={10 ** (LIMIT_DB / 20):.3f}:attack=5:release=60:level=disabled"


def studio_voice(folder: Path, source: Path, clip: Clip, r: Recipe, cancel=None, shift: float = 0) -> Path | None:
    """The sound of the clip cleaned by the neural model, kept for the next render. None = use the simple filters."""
    if not r.audio.clean or r.audio.cleaner != "studio":
        return None
    key = zlib.crc32(f"{clip.start}/{clip.end}/{r.audio.clean}".encode())
    out = folder / "cache" / f"{clip.id}.{key:08x}.voice.wav"
    if out.exists():
        return out
    try:
        raw = quick(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{clip.start - shift:.3f}", "-t", f"{clip.end - clip.start + .2:.3f}", "-vn",
                     "-i", str(source), "-map", "0:a:0", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"], 600).stdout
        x = np.frombuffer(raw[:len(raw) // 4 * 4], "<f4")
        if len(x) < 4800:
            return None
        y = brain.studio(x, r.audio.clean, cancel.is_set if cancel else None)
        if float(np.square(y).mean()) < .01 * float(np.square(x).mean()):
            log.info("clip %s has almost no voice: the studio model would leave only silence", clip.id)
            return None
        for old in out.parent.glob(f"{clip.id}.*.voice.wav"):
            old.unlink(missing_ok=True)
        out.parent.mkdir(exist_ok=True)
        tmp = out.with_suffix(".part")
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(48000)
            w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())
        swap(tmp, out)
        return out
    except Cancelled:
        raise
    except Exception as e:
        log.warning("studio voice is not available, using the simple filter: %s", e)
        return None


def _voice_input(source: Path, clip: Clip, voice: Path | None, shift: float = 0) -> list[str]:
    return ["-i", str(voice)] if voice else ["-ss", f"{clip.start - shift:.3f}", "-t", f"{clip.end - clip.start + .2:.3f}", "-vn", "-i", str(source)]


def voice_graph(tl: Timeline, clip: Clip, r: Recipe, cleaned: bool = False) -> tuple[list[str], str]:
    """The voice after cuts, speed, cleaning and censoring, before volume. Input 1 = the source or its cleaned voice."""
    n = len(tl.keep)
    g = [f"[1:a:0]{STEREO}" + (f",asplit={n}" if n > 1 else "") + "".join(f"[s{i}]" for i in range(n))]
    for i, (a, b) in enumerate(tl.keep):
        d = b - a
        fade = min(.012, d / 4)  # no clicks at the joins
        fin = f"afade=t=in:d={fade:.4f}," if i or a > 0 else ""
        g.append(f"[s{i}]atrim={a:.5f}:{b:.5f},asetpts=PTS-STARTPTS,apad=whole_dur={d:.5f},{fin}afade=t=out:st={d - fade:.4f}:d={fade:.4f}[k{i}]")
    fx = [f"atempo={r.cuts.speed:.4f}"] if r.cuts.speed != 1 else []
    if r.audio.clean and not cleaned:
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


def audio_graph(tl: Timeline, clip: Clip, r: Recipe, has_audio: bool, music: bool, gain: float = 0, sfx: bool = False,
                cleaned: bool = False) -> tuple[str, str]:
    """Returns (filter_complex, final label). Input 1 = the source, then the music, then the effects. `gain` = the measured correction, in dB."""
    D = tl.duration
    if has_audio:
        g, cur = voice_graph(tl, clip, r, cleaned)
        if r.audio.normalize:
            g.append(f"[{cur}]volume={gain:.2f}dB,{PEAK}[nrm]")
            cur = "nrm"
    else:
        g, cur = [f"anullsrc=r=48000:cl=stereo:d={D:.3f}[voice0]"], "voice0"
    if sfx:
        g.append(f"[{3 if music else 2}:a:0]{STEREO}[sfx]")
        g.append(f"[{cur}][sfx]amix=inputs=2:duration=first:normalize=0,{PEAK}[withfx]")
        cur = "withfx"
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
    if r.cuts.fade_in:
        g.append(f"[{cur}]afade=t=in:d={min(r.cuts.fade_in, D / 2):.3f}[ain]")
        cur = "ain"
    if r.cuts.fade_out:
        f = min(r.cuts.fade_out, D / 2)
        g.append(f"[{cur}]afade=t=out:st={D - f:.3f}:d={f:.3f}[afin]")
        cur = "afin"
    return ";".join(g), cur


def measure_gain(source: Path, tl: Timeline, clip: Clip, r: Recipe, voice: Path | None = None, shift: float = 0) -> float:
    """How much to raise or lower the voice to reach the requested level. One correction for the whole clip: no "breathing" volume."""
    g, cur = voice_graph(tl, clip, r, voice is not None)

    def hear(tail: str, outs: list[str]) -> bytes:
        maps = [x for o in outs for x in ("-map", f"[{o}]", "-f", "null", "-")]
        return quick(["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-f", "lavfi", "-i", "anullsrc=d=0.1", *_voice_input(source, clip, voice, shift), "-filter_complex",
                               ";".join(g) + f";[{cur}]{tail}", *maps], 600).stderr

    out = hear("ebur128=framelog=quiet:peak=sample[o]", ["o"])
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
    out = hear(f"asplit={len(steps)}" + "".join(f"[a{k}]" for k in range(len(steps))) + ";" + ";".join(
        f"[a{k}]volume={gain + d:.2f}dB,{PEAK},ebur128@t{k}=framelog=quiet[o{k}]" for k, d in enumerate(steps)), [f"o{k}" for k in range(len(steps))])
    got = sorted((int(k), float(v)) for k, v in re.findall(rb"ebur128@t(\d)[^\[]*?I:\s+(-?[\d.]+) LUFS", out))
    if len(got) != len(steps):
        return gain
    return round(gain + float(np.interp(want, [v for _, v in got], steps)), 2)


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


def _worth(img: np.ndarray, W: int, H: int) -> float:
    """How good a frame is for the cover: sharp and well lit."""
    import cv2
    y = cv2.resize(img[:W * H].reshape(H, W), (W // 4, H // 4), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(y, cv2.CV_32F).var()) ** .5 * max(.2, 1 - abs(float(y.mean()) - 115) / 130)


def _write_ass(f: Path, text: str) -> None:
    f.write_text(for_sd(text) if draws_sd_colors() else text, "utf-8")


def _cover(img: np.ndarray, W: int, H: int, clip: Clip, r: Recipe, where: Path, ass: Path, out: Path, y: float) -> None:
    """The cover picture: the chosen frame + the title, larger and in the part that no app hides."""
    big = r.hook.model_copy(update=dict(enabled=True, seconds=0, entrance="none", size=min(7, r.hook.size * 1.35), y=y))
    _write_ass(ass, build_ass([], 1, W, H, r.captions.model_copy(update=dict(enabled=False)), HookTitle.model_validate(big.model_dump()), clip.title,
                             r.brand.model_copy(update=dict(disclosure="")), False))
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{W}x{H}", "-i", "-",
                        "-vf", f"setparams=colorspace=bt709:range=tv,ass={filter_path(ass)}:fontsdir={filter_path(where)},"
                               "scale=in_color_matrix=bt709:in_range=tv:out_color_matrix=bt601:out_range=pc,format=yuvj420p",
                        "-frames:v", "1", "-q:v", "2", "-f", "image2", "-update", "1", str(out)], input=img.tobytes(), capture_output=True, timeout=60)
    if p.returncode:
        log.warning("cover of clip %s: %s", clip.id, last_line(p.stderr))
        out.unlink(missing_ok=True)


def render(folder: Path, src: Source, clip: Clip, r: Recipe, genre: str, progress, cancel: threading.Event, plain: bool = False,
           aspect: str = "") -> dict:
    """plain: second attempt after an error, with the processor encoder only. aspect: an extra copy in another format."""
    t_start = time.time()
    r = credited(r, src)
    src = parts.pick(folder, src, clip.start, clip.end)
    source = folder / src.file
    out_dir = folder / "clips"
    out_dir.mkdir(exist_ok=True)
    if not source.is_file():
        raise MediaError("The source video is missing from the disk. Press Resume to download it again or add the file once more.")
    need_disk(out_dir, int((clip.end - clip.start) * 3e6) + 100 * 2**20, "the render")
    stem = clip.id
    if aspect:
        r = r.model_copy(deep=True)
        r.frame.aspect = aspect
        stem += "_" + aspect.replace(":", "x")
    W, H = output_size(r.frame)
    grid = min(60.0, src.fps)  # the rate at which we read the source
    fps = float(r.frame.fps or grid)
    keep = keep_segments(clip, r, heard(folder, clip, r))
    tl = Timeline(keep, r.cuts.speed, grid)
    if tl.duration < .3:
        raise MediaError("The clip would be empty: you cut all of its text.")
    pl = plan(folder, src, clip, r, genre, cancel)
    accents(pl, tl, clip, r)
    beats = [tl.to_out(b) for b in pl["beats"]]
    progress(.1)

    # do not decode more pixels than the clip shows
    need = max((max(p["dst"][3] * H / min(o[4] for o in p["path"]), p["dst"][2] * W / min(o[3] for o in p["path"]) * src.height / src.width)
                for s in pl["shots"] for p in s["panels"]), default=H)
    dh = min(src.height, int(math.ceil(need * 1.0 / 2) * 2))
    dh = max(2, dh // 2 * 2)
    dw = max(2, int(round(src.width * dh / src.height / 2) * 2))

    words = tl.words(clip, r.cuts.remove_fillers)
    if to := translate.target(r, src.language):
        table = translate.ensure(folder, clip, words, to, src.language, cancel.is_set)
        words = translate.apply(words, table)
        clip = clip.model_copy(update=dict(title=table.get(clip.title.strip(), clip.title)))
    ass = folder / "cache" / f"{stem}.ass"
    ass.parent.mkdir(exist_ok=True)
    sm = seams(pl, tl) if r.captions.smart else []
    high = place_title(pl, tl, clip, r, words, clip.title, sm)
    _write_ass(ass, build_ass(words, tl.duration, W, H, r.captions, r.hook, clip.title, r.brand, r.audio.censor != "off", sm, r.end, inserts.notes(clip, tl), high))
    look = look_filter(r.look, auto_look(folder, src, clip, r))
    try:
        look = lut_filter(lut_file(r.look, folder / "cache")) + look
    except (BadLut, OSError) as x:
        log.warning("the LUT cannot be used: %s", x)

    n_out = max(1, int(round(tl.duration * fps)))
    idx = np.minimum((tl.to_src(np.arange(n_out) + .0, fps) * grid + 1e-3).astype(int), int((clip.end - clip.start) * grid))
    music = next((f for f in LIBRARY.glob(f"{r.audio.music}.*") if f.suffix != ".json"), None) if r.audio.music else None
    sfx = effects.track(r.audio.sfx, beats, tl.duration, r.audio.sfx_volume, folder / "cache" / f"{stem}.sfx.wav")
    st = load_settings()
    voice = studio_voice(folder, source, clip, r, cancel, src.shift) if src.has_audio else None
    gain = measure_gain(source, tl, clip, r, voice, src.shift) if src.has_audio and r.audio.normalize else 0
    if cancel.is_set():
        raise Cancelled()
    graph, label = audio_graph(tl, clip, r, src.has_audio, bool(music), gain, bool(sfx), voice is not None)
    _, enc = encoder_args("x264" if plain else st.encoder, r.export.codec, r.export.quality)
    lufs = r.audio.loudness if r.audio.normalize else None
    before, after = ([bumper.convert(f, W, H, fps, enc, r.export.audio_kbps, lufs, cancel)] if (f := inserts.asset(x)) else [] for x in (r.brand.intro, r.brand.outro))
    late = sum(probe(x)["duration"] for x in before)
    if not aspect:
        (out_dir / f"{clip.id}.srt").write_text(build_srt([w | dict(s=w["s"] + late, e=w["e"] + late) for w in words]), "utf-8")
    tmp = out_dir / f"{stem}.{os.getpid()}.part.mp4"
    dec = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", *seek_opts(source), "-ss", f"{clip.start - src.shift:.3f}", "-t", f"{clip.end - clip.start + .2:.3f}",
           "-i", str(source), "-map", "0:v:0", "-an", "-vf", _decode_filter(grid, dw, dh, src.hdr) + look, "-f", "rawvideo", "-"]
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{W}x{H}",
           "-r", rate(fps), "-i", "-", *_voice_input(source, clip, voice, src.shift)]
    if music:
        cmd += ["-stream_loop", "-1", *(["-ss", f"{r.audio.music_start:.2f}"] if r.audio.music_start else []), "-i", str(music)]
    if sfx:
        cmd += ["-i", str(sfx)]
    where = fonts.folder({r.captions.font, r.hook.font, r.end.font, *(x.font for x in clip.notes)})
    f_in = min(r.cuts.fade_in, tl.duration / 2)
    f_out = min(r.cuts.fade_out, tl.duration / 2)
    dim = f",fade=t=out:st={tl.duration - f_out:.3f}:d={f_out:.3f}" if f_out else ""
    dim = (f",fade=t=in:d={f_in:.3f}" if f_in else "") + dim
    grain = f"noise=c0s={round(2 + 11 * r.look.grain)}:c0f=t+u," if r.look.grain else ""
    vf = f"[0:v]setparams=colorspace=bt709:range=tv,{grain}ass={filter_path(ass)}:fontsdir={filter_path(where)}{dim},setsar=1[v]"
    cmd += ["-filter_complex", f"{vf};{graph}", "-map", "[v]", "-map", f"[{label}]", *enc, "-pix_fmt", "yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-g", str(int(fps * 2)),
            "-c:a", "aac", "-b:a", f"{r.export.audio_kbps}k", "-ar", "48000", "-t", f"{n_out / fps:.4f}", "-movflags", "+faststart", str(tmp)]
    icons = stickers(split(words, r.captions, W, H), tl.duration, W, H, r.captions, sm, r.end, r.audio.censor != "off")
    layers = [inserts.Layer(x, W, H, fps) for x in inserts.timeline(clip, tl)]
    comp = Compositor(pl | dict(wave=waves(folder, clip, r, tl)), W, H, r, beats, icons, layers)  # before the processes: if it fails, nothing stays running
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
    best: tuple = (0, None, 0.0)  # the frame for the cover: how good, its planes, its time
    look_at = set(range(int(n_out * .04), int(n_out * .9), max(1, n_out // 30))) if r.export.cover and not aspect else ()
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
                img = comp.frame(frame, want / grid, k / fps, k / n_out)
                if k in look_at and not any(0 <= k / fps - b < .4 for b in beats) and (v := _worth(img, W, H)) > best[0]:
                    best = v, buf.copy(), want / grid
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
        for x in layers:
            x.close()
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
    if before or after:
        try:
            bumper.join([*before, tmp, *after], tmp, fps, enc, r.export.audio_kbps, cancel)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    final = out_dir / f"{stem}.mp4"
    swap(tmp, final)
    if aspect:
        return dict(file=final.name)
    cover = out_dir / f"{clip.id}.jpg"
    cover.unlink(missing_ok=True)
    if best[1] is not None:
        try:
            _cover(comp.frame(planes(best[1], dw, dh), best[2], 0, 0, bare=True), W, H, clip, r, where, ass.with_name(f"{stem}.cover.ass"), cover,
                   next((v for u, w, v in seams(pl, Timeline([(0, clip.end - clip.start)], 1, grid)) if u <= best[2] <= w), .74))  # not over a face
        except (OSError, subprocess.SubprocessError) as x:  # the clip itself is fine
            log.warning("cover of clip %s: %s", clip.id, x)
    return dict(starts=round(late, 2), cover=cover.exists(), file=final.name, size=final.stat().st_size, duration=round(n_out / fps + late + sum(probe(x)["duration"] for x in after), 2), took=round(time.time() - t_start, 1), at=time.time())
