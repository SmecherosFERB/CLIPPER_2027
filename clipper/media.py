"""Thin wrappers around ffmpeg/ffprobe."""
from __future__ import annotations

import functools
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import numpy as np

from .config import TMP, swap
from .safe import FULL, Watch, explain, explain_exit, free_disk

log = logging.getLogger("clipper")


class MediaError(RuntimeError):
    pass


class Cancelled(Exception):
    pass


# Homebrew keeps the full build separate, outside PATH; the plain one lacks the subtitle library
_FULL_FFMPEG = ("/opt/homebrew/opt/ffmpeg-full/bin", "/usr/local/opt/ffmpeg-full/bin", "/home/linuxbrew/.linuxbrew/opt/ffmpeg-full/bin")


def require_ffmpeg() -> None:
    """An ffmpeg that can actually render. Otherwise the error would only show up at the first clip, impossible to understand."""
    lacks = _lacks()
    if lacks:
        before = os.environ.get("PATH", "")
        for d in _FULL_FFMPEG:
            if Path(d, "ffmpeg").exists():
                os.environ["PATH"] = d + os.pathsep + before
                if not _lacks():
                    return
                os.environ["PATH"] = before
        how = ("brew install ffmpeg-full" if sys.platform == "darwin" else "winget install Gyan.FFmpeg" if sys.platform == "win32"
               else "sudo apt install ffmpeg (on Fedora: the RPM Fusion build)")
        raise MediaError(f"{lacks} Install it: {how}, then start the app again.")


def _lacks() -> str:
    missing = [x for x in ("ffmpeg", "ffprobe") if not shutil.which(x)]
    if missing:
        return f"{' and '.join(missing)} not found."
    try:
        has = lambda kind, name: re.search(rb"^\s*\S+\s+" + name + rb"\s", quick(["ffmpeg", "-hide_banner", f"-{kind}"]).stdout, re.M)
        parts = [what for kind, name, what in (("filters", b"ass", "subtitles (libass)"), ("encoders", b"libx264", "H.264 video (libx264)")) if not has(kind, name)]
    except (OSError, MediaError) as e:
        return f"ffmpeg does not start: {e}."
    return f"The installed ffmpeg build lacks {' and '.join(parts)}." if parts else ""


@functools.lru_cache(maxsize=1)
def ffmpeg_version() -> str:
    out = quick(["ffmpeg", "-version"]).stdout.decode("utf-8", "replace")
    return (out.split() + ["", "", "?"])[2]


def run(args: list[str], cancel: threading.Event | None = None, idle: float = 300) -> None:
    """ffmpeg to a file. Stops on request or if the file has not grown for `idle` seconds."""
    out = Path(args[-1])
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-y", *map(str, args)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    err, size = b"", -1
    try:
        with Watch(p, cancel=cancel, idle=idle) as guard:
            while True:
                try:
                    _, err = p.communicate(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    now = out.stat().st_size if out.exists() else -1
                    if now != size:
                        size = now
                        guard.beat()
                        if free_disk(out.parent) < 100 * 2**20:  # the rest of the app needs a little room to record what happened
                            raise MediaError(FULL) from None
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()
    if p.returncode:
        raise MediaError(explain_exit(p.returncode, last_line(err)))


def quick(args: list[str], seconds: float = 60) -> subprocess.CompletedProcess:
    """A short command with a time limit: a damaged file does not block the app."""
    try:
        return subprocess.run(args, capture_output=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        log.warning("too slow, giving up: %s", " ".join(map(str, args))[:300])
        return subprocess.CompletedProcess(args, 124, b"", b"")


def last_line(err: bytes) -> str:
    lines = [x for x in err.decode("utf-8", "replace").strip().splitlines() if x.strip()]
    return " / ".join(lines[-2:])[-400:] or "ffmpeg stopped without a message."


def _ratio(v: str) -> float:
    a, _, b = (v or "0").partition("/")
    try:
        return float(a) / float(b or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def steady_fps(avg: float, base: float) -> float:
    """Variable frame rate (phones, screen recordings): the average is below the real rate, and the clip would stutter."""
    if avg and base and avg < .9 * base and abs(avg - base / 2) > .02 * base:  # exactly half = interlaced, the average is right
        return base if base <= 60 else max(avg, 30.0)
    return avg or base or 30.0


def rate(fps: float) -> str:
    """The frame rate as ffmpeg wants it: 29.97 is exactly 30000/1001. Written as a decimal, every file gets another clock and they cannot be joined."""
    f = min((Fraction(n * 1000, 1001) for n in (24, 30, 48, 60, 120)), key=lambda f: abs(f - fps))
    if abs(f - fps) > .004:
        f = Fraction(fps).limit_denominator(1001)
    return f"{f.numerator}/{f.denominator}"


def probe(path: Path, sound: bool = False) -> dict:
    """What the file holds. sound: a recording without a picture is fine too (width 0)."""
    r = quick(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 120)
    if r.returncode:
        log.info("ffprobe: %s", last_line(r.stderr))
        raise MediaError("The file cannot be read as video. It may be incomplete or damaged.")
    try:
        d = json.loads(r.stdout)
        return _read_probe(d, sound)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        log.warning("unexpected ffprobe answer for %s: %r", path.name, e)
        raise MediaError("The file cannot be read as video. It may be incomplete or damaged.") from None


def _read_probe(d: dict, sound: bool = False) -> dict:
    vid = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"
                and not s.get("disposition", {}).get("attached_pic")), None)
    aud = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not vid and aud and sound:
        dur = float(d.get("format", {}).get("duration") or aud.get("duration") or 0)
        if not 0 < dur < 1e6:
            raise MediaError("Cannot determine the length of the recording.")
        return dict(width=0, height=0, fps=25.0, duration=dur, vcodec="", pix="", acodec=aud.get("codec_name", ""), has_audio=True, hdr=False)
    if not vid:
        raise MediaError("The file contains neither picture nor sound." if sound else "The file contains no video picture.")
    w, h = int(vid["width"]), int(vid["height"])
    if w < 2 or h < 2:
        raise MediaError("The file contains no video picture.")
    sar = _ratio((vid.get("sample_aspect_ratio") or "1:1").replace(":", "/")) or 1.0
    rot = next((abs(int(float(x.get("rotation", 0)))) for x in vid.get("side_data_list", []) if "rotation" in x), 0)
    w = int(round(w * sar / 2) * 2)
    if rot % 180 == 90:
        w, h = h, w
    fps = steady_fps(_ratio(vid.get("avg_frame_rate", "")), _ratio(vid.get("r_frame_rate", "")))
    dur = float(d.get("format", {}).get("duration") or vid.get("duration") or 0)
    if not 0 < dur < 1e6:
        raise MediaError("Cannot determine the length of the video.")
    return dict(width=w, height=h, fps=min(fps, 120.0), duration=dur, vcodec=vid.get("codec_name", ""),
                pix=vid.get("pix_fmt", ""), acodec=aud.get("codec_name", "") if aud else "", has_audio=bool(aud),
                hdr=vid.get("color_transfer") in ("smpte2084", "arib-std-b67") and has_filter("zscale"))


@functools.cache
def has_filter(name: str) -> bool:
    return f" {name} ".encode() in quick(["ffmpeg", "-hide_banner", "-filters"]).stdout


def browser_ok(info: dict, path: Path) -> bool:
    return (path.suffix.lower() in (".mp4", ".m4v", ".webm")
            and info["vcodec"] in ("h264", "vp9", "vp8", "av1")
            and info["pix"] in ("yuv420p", "yuvj420p")
            and info["acodec"] in ("", "aac", "mp3", "opus", "vorbis"))


def make_preview(src: Path, dst: Path, cancel=None) -> None:
    tmp = dst.with_name(f"preview.{os.getpid()}.part.mp4")  # an ffmpeg left from a sudden stop must not write over ours
    run(["-i", src, "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=-2:'trunc(min(540,ih)/2)*2'", "-c:v", "libx264",
         "-preset", "ultrafast", "-crf", "27", "-g", "48", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
         "-ac", "2", "-movflags", "+faststart", tmp], cancel)
    swap(tmp, dst)


PIECE = 20 * 60  # s; a long video gives its sound in pieces of this length, several at once
EVEN = "aresample=async=1:first_pts=0"  # holes in a recording become silence, so that nothing after them slides


def extract_wav(src: Path, dst: Path, cancel=None) -> None:
    """The sound at the times it has in the video, 16 kHz mono."""
    tmp = dst.with_name(f"{dst.stem}.{os.getpid()}.part.wav")
    try:
        long = probe(src)["duration"]
    except MediaError:
        long = 0
    if long > 2 * PIECE and (os.cpu_count() or 1) > 1:
        try:
            _wav_in_pieces(src, tmp, long, cancel)
            return swap(tmp, dst)
        except MediaError as e:
            tmp.unlink(missing_ok=True)
            if explain(e) == FULL or str(e) == FULL:
                raise
            log.info("the sound of %s does not come in pieces: %s", src.name, e)
    run(["-i", src, "-map", "0:a:0", "-vn", "-af", EVEN, "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", tmp], cancel)
    swap(tmp, dst)


def _wav_in_pieces(src: Path, dst: Path, long: float, cancel) -> None:
    import wave
    n = int(long // PIECE)  # the last one also has the rest
    names = [dst.with_name(f"{dst.stem}.{k}.part.raw") for k in range(n)]
    broken = threading.Event()

    class Either:
        def is_set(self):
            return broken.is_set() or bool(cancel and cancel.is_set())

    def one(k: int) -> None:
        size, end = PIECE * 16000, [] if k == n - 1 else ["-t", str(PIECE)]
        fill = "" if k == n - 1 else f",aresample=16000,apad=whole_len={size},atrim=end_sample={size}"
        try:
            run(["-ss", str(k * PIECE), *end, "-i", src, "-map", "0:a:0", "-vn", "-af", EVEN + fill, "-ac", "1", "-ar", "16000", "-f", "s16le", names[k]], Either())
        except BaseException:
            broken.set()
            raise
        if k < n - 1 and names[k].stat().st_size != 2 * size:
            raise MediaError("a piece of the sound has another length")
    try:
        with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as ex:
            jobs = [ex.submit(one, k) for k in range(n)]
        if cancel and cancel.is_set():
            raise Cancelled()
        if errors := sorted((e for j in jobs if (e := j.exception())), key=lambda e: isinstance(e, Cancelled)):
            raise errors[0]  # the others only stopped because of it
        with wave.open(str(dst), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            for f in names:
                with f.open("rb") as x:
                    while b := x.read(1 << 22):
                        w.writeframesraw(b)
                f.unlink()
    finally:
        for f in names:
            f.unlink(missing_ok=True)


def wav_ok(path: Path) -> bool:
    """It exists, opens and has something in it."""
    import wave
    try:
        with wave.open(str(path)) as w:
            return w.getframerate() == 16000 and w.getnframes() > 0 and path.stat().st_size >= w.getnframes() * 2
    except (OSError, EOFError, wave.Error):
        return False


def read_wav(path: Path, start: float = 0, end: float | None = None) -> np.ndarray:
    """PCM 16k mono straight from the file, without loading hours of audio into memory."""
    import wave
    with wave.open(str(path)) as w:
        sr, n = w.getframerate(), w.getnframes()
        a = min(n, max(0, int(start * sr)))
        b = n if end is None else min(n, int(end * sr))
        w.setpos(a)
        return np.frombuffer(w.readframes(max(0, b - a)), np.int16).astype(np.float32) / 32768


def filter_path(p: Path) -> str:
    """The path inside an ffmpeg filter argument (including "C:" on Windows)."""
    return "'" + str(p).replace("\\", "/").replace("'", "'\\\\\\''").replace(":", "\\:") + "'"


@functools.cache
def draws_sd_colors() -> bool:
    """ffmpeg 6 and older mix the text colors with the matrix of SD video, so red comes out orange. Checked by drawing something red."""
    f = TMP / f"red_{uuid.uuid4().hex}.ass"
    f.write_text("[Script Info]\nScriptType: v4.00+\nPlayResX: 64\nPlayResY: 64\nYCbCr Matrix: TV.709\n[V4+ Styles]\nFormat: Name, PrimaryColour, BorderStyle, Outline, Alignment\n"
                 "Style: A,&H000000FF,1,0,7\n[Events]\nFormat: Layer, Start, End, Style, Text\n"
                 "Dialogue: 0,0:00:00.00,0:00:09.00,A,{\\pos(0,0)\\p1}m 0 0 l 64 0 64 64 0 64\n", "utf-8")
    try:
        y = quick(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x64:d=1,format=yuv420p", "-vf", f"setparams=colorspace=bt709:range=tv,ass={filter_path(f)}",
                   "-frames:v", "1", "-pix_fmt", "yuv420p", "-f", "rawvideo", "-"]).stdout
        return len(y) > 2080 and y[2080] > 72  # red is 63 for HD and 81 for SD
    except (OSError, MediaError, subprocess.SubprocessError):
        return False
    finally:
        f.unlink(missing_ok=True)


def thumbnail(src: Path, t: float, dst: Path, width: int = 480) -> None:
    run([*seek_opts(Path(src)), "-ss", f"{max(0, t):.3f}", "-i", src, "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", dst], idle=60)
    if not Path(dst).exists():  # past the last frame ffmpeg finishes "successfully", but without a picture
        raise MediaError("There is no picture at this moment.")


@functools.lru_cache(maxsize=256)
def seek_opts(src: Path) -> tuple[str, ...]:
    """Options placed before -ss. H.264 4:4:4 made with an old x264 decodes wrongly after a seek if
    ffmpeg does not see the encoder version, written only once, at the start of the file."""
    r = quick(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,pix_fmt", "-of", "csv=p=0", str(src)])
    if not r.stdout.startswith(b"h264,yuv444"):
        return ()
    with open(src, "rb") as f:
        m = re.search(rb"x264 - core (\d+)", f.read(4_000_000))
    return ("-x264_build", m[1].decode()) if m else ()


def picture_box(src: Path, duration: float) -> list[float]:
    """Where the picture is, if the source has black bars: [x, y, width, height] as fractions of the frame."""
    import cv2
    peak = None
    for k in range(12):
        r = quick(["ffmpeg", "-v", "error", "-nostdin", *seek_opts(src), "-ss", f"{duration * (k + .5) / 12:.2f}", "-i", str(src), "-frames:v", "1",
                            "-vf", "scale=640:-2,format=gray", "-f", "image2pipe", "-c:v", "png", "-"], 30)
        im = cv2.imdecode(np.frombuffer(r.stdout, np.uint8), cv2.IMREAD_GRAYSCALE) if r.stdout else None
        if im is not None and (peak is None or im.shape == peak.shape):
            peak = im if peak is None else np.maximum(peak, im)
    full = [0, 0, 1, 1]
    if peak is None:
        return full
    out = []
    for axis in (1, 0):
        lit = np.flatnonzero(np.percentile(peak, 98, axis=axis) > 32)
        n = peak.shape[1 - axis]
        if not len(lit):
            return full
        a, b = int(lit[0]), n - 1 - int(lit[-1])
        # real bars are symmetrical; otherwise it is just a scene with a dark edge
        if min(a, b) < .012 * n or abs(a - b) > .03 * n or a + b > .7 * n:
            out.append((0.0, 1.0))
        else:
            out.append(((a + 1) / n, (n - a - b - 2) / n))
    (y, h), (x, w) = out
    return [round(v, 4) for v in (x, y, w, h)]


# quality (small, balanced, large) on each encoder's own scale
_SOFT = {
    "h264": (["-c:v", "libx264", "-preset", "veryfast"], "-crf", (25, 20, 16)),
    "hevc": (["-c:v", "libx265", "-preset", "veryfast", "-x265-params", "log-level=error", "-tag:v", "hvc1"], "-crf", (28, 23, 19)),
    "av1": (["-c:v", "libsvtav1", "-preset", "9"], "-crf", (40, 32, 25)),
}


def _enc(name: str, codec: str = "h264", quality: str = "balanced") -> list[str]:
    q = ("small", "balanced", "high").index(quality)
    tag = ["-tag:v", "hvc1"] if codec == "hevc" else []  # without it the iPhone does not recognise the file
    if name == "nvenc":
        return ["-c:v", f"{codec}_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", str((27, 21, 17)[q] + (8 if codec == "av1" else 0)), "-b:v", "0", *tag]
    if name == "videotoolbox":
        return ["-c:v", f"{codec}_videotoolbox", "-q:v", str((50, 62, 75)[q]), *tag]
    if name == "qsv":
        return ["-c:v", f"{codec}_qsv", "-global_quality", str((27, 21, 17)[q]), *tag]
    base, flag, scale = _SOFT[codec]
    return [*base, flag, str(scale[q])]


@functools.cache
def encoder_works(name: str, codec: str = "h264") -> bool:
    try:
        r = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=640x360:d=0.2", *_enc(name, codec),
                            "-pix_fmt", "yuv420p", "-f", "null", "-"], capture_output=True, timeout=20)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def encoder_args(choice: str = "auto", codec: str = "h264", quality: str = "balanced") -> tuple[str, list[str]]:
    order = ["nvenc", "videotoolbox", "qsv", "x264"] if choice == "auto" else [choice, "x264"]
    for name in order:
        if name == "x264":
            break
        if encoder_works(name, codec):
            return name, _enc(name, codec, quality)
    if codec != "h264" and not encoder_works("x264", codec):
        raise MediaError(f"Your ffmpeg version cannot write {codec.upper()}. Choose H.264 under Export.")
    return "x264", _enc("x264", codec, quality)
