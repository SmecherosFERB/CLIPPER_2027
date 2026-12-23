"""Învelișuri subțiri peste ffmpeg/ffprobe."""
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
from pathlib import Path

import numpy as np

from .config import swap
from .safe import Watch, explain_exit

log = logging.getLogger("clipper")


class MediaError(RuntimeError):
    pass


class Cancelled(Exception):
    pass


# Homebrew ține varianta completă separat, fără să o pună în PATH; cea simplă nu are biblioteca de subtitrări
_FULL_FFMPEG = ("/opt/homebrew/opt/ffmpeg-full/bin", "/usr/local/opt/ffmpeg-full/bin", "/home/linuxbrew/.linuxbrew/opt/ffmpeg-full/bin")


def require_ffmpeg() -> None:
    """Un ffmpeg care chiar poate randa. Altfel eroarea ar apărea abia la primul clip, de neînțeles."""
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
               else "sudo apt install ffmpeg (pe Fedora: varianta din RPM Fusion)")
        raise MediaError(f"{lacks} Instalează: {how}, apoi pornește din nou aplicația.")


def _lacks() -> str:
    missing = [x for x in ("ffmpeg", "ffprobe") if not shutil.which(x)]
    if missing:
        return f"Lipsește {' și '.join(missing)}."
    try:
        has = lambda kind, name: re.search(rb"^\s*\S+\s+" + name + rb"\s", quick(["ffmpeg", "-hide_banner", f"-{kind}"]).stdout, re.M)
        parts = [what for kind, name, what in (("filters", b"ass", "subtitrări (libass)"), ("encoders", b"libx264", "video H.264 (libx264)")) if not has(kind, name)]
    except (OSError, MediaError) as e:
        return f"ffmpeg nu pornește: {e}."
    return f"Varianta de ffmpeg instalată nu are {' și '.join(parts)}." if parts else ""


@functools.lru_cache(maxsize=1)
def ffmpeg_version() -> str:
    out = quick(["ffmpeg", "-version"]).stdout.decode("utf-8", "replace")
    return (out.split() + ["", "", "?"])[2]


def run(args: list[str], cancel: threading.Event | None = None, idle: float = 300) -> None:
    """ffmpeg spre un fișier. Se oprește la cerere sau dacă fișierul nu mai crește `idle` secunde."""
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
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()
    if p.returncode:
        raise MediaError(explain_exit(p.returncode, last_line(err)))


def quick(args: list[str], seconds: float = 60) -> subprocess.CompletedProcess:
    """O comandă scurtă, cu limită de timp: un fișier stricat nu blochează aplicația."""
    try:
        return subprocess.run(args, capture_output=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        log.warning("prea lent, renunț: %s", " ".join(map(str, args))[:300])
        return subprocess.CompletedProcess(args, 124, b"", b"")


def last_line(err: bytes) -> str:
    lines = [x for x in err.decode("utf-8", "replace").strip().splitlines() if x.strip()]
    return " / ".join(lines[-2:])[-400:] or "ffmpeg s-a oprit fără mesaj."


def _ratio(v: str) -> float:
    a, _, b = (v or "0").partition("/")
    try:
        return float(a) / float(b or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def steady_fps(avg: float, base: float) -> float:
    """Cadre variabile (telefoane, capturi de ecran): media e mai mică decât ritmul real, iar clipul ar sacada."""
    if avg and base and avg < .9 * base and abs(avg - base / 2) > .02 * base:  # exact jumătate = întrețesut, media e bună
        return base if base <= 60 else max(avg, 30.0)
    return avg or base or 30.0


def probe(path: Path) -> dict:
    r = quick(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 120)
    if r.returncode:
        log.info("ffprobe: %s", last_line(r.stderr))
        raise MediaError("Fișierul nu poate fi citit ca video. Poate fi incomplet sau deteriorat.")
    try:
        d = json.loads(r.stdout)
        return _read_probe(d)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        log.warning("ffprobe a răspuns neașteptat pentru %s: %r", path.name, e)
        raise MediaError("Fișierul nu poate fi citit ca video. Poate fi incomplet sau deteriorat.") from None


def _read_probe(d: dict) -> dict:
    vid = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"
                and not s.get("disposition", {}).get("attached_pic")), None)
    aud = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not vid:
        raise MediaError("Fișierul nu conține imagine video.")
    w, h = int(vid["width"]), int(vid["height"])
    if w < 2 or h < 2:
        raise MediaError("Fișierul nu conține imagine video.")
    sar = _ratio((vid.get("sample_aspect_ratio") or "1:1").replace(":", "/")) or 1.0
    rot = next((abs(int(float(x.get("rotation", 0)))) for x in vid.get("side_data_list", []) if "rotation" in x), 0)
    w = int(round(w * sar / 2) * 2)
    if rot % 180 == 90:
        w, h = h, w
    fps = steady_fps(_ratio(vid.get("avg_frame_rate", "")), _ratio(vid.get("r_frame_rate", "")))
    dur = float(d.get("format", {}).get("duration") or vid.get("duration") or 0)
    if not 0 < dur < 1e6:
        raise MediaError("Nu pot afla durata videoului.")
    return dict(width=w, height=h, fps=min(fps, 120.0), duration=dur, vcodec=vid.get("codec_name", ""),
                pix=vid.get("pix_fmt", ""), acodec=aud.get("codec_name", "") if aud else "", has_audio=bool(aud),
                hdr=vid.get("color_transfer") in ("smpte2084", "arib-std-b67") and has_filter("zscale"))


@functools.lru_cache(maxsize=None)
def has_filter(name: str) -> bool:
    return f" {name} ".encode() in quick(["ffmpeg", "-hide_banner", "-filters"]).stdout


def browser_ok(info: dict, path: Path) -> bool:
    return (path.suffix.lower() in (".mp4", ".m4v", ".webm")
            and info["vcodec"] in ("h264", "vp9", "vp8", "av1")
            and info["pix"] in ("yuv420p", "yuvj420p")
            and info["acodec"] in ("", "aac", "mp3", "opus", "vorbis"))


def make_preview(src: Path, dst: Path, cancel=None) -> None:
    tmp = dst.with_name(f"preview.{os.getpid()}.part.mp4")  # un ffmpeg rămas de la o oprire bruscă nu scrie peste al nostru
    run(["-i", src, "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=-2:'trunc(min(540,ih)/2)*2'", "-c:v", "libx264",
         "-preset", "ultrafast", "-crf", "27", "-g", "48", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
         "-ac", "2", "-movflags", "+faststart", tmp], cancel)
    swap(tmp, dst)


def extract_wav(src: Path, dst: Path, cancel=None) -> None:
    tmp = dst.with_name(f"audio.{os.getpid()}.part.wav")
    run(["-i", src, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", tmp], cancel)
    swap(tmp, dst)


def wav_ok(path: Path) -> bool:
    """Există, se deschide și are ceva în el."""
    import wave
    try:
        with wave.open(str(path)) as w:
            return w.getframerate() == 16000 and w.getnframes() > 0 and path.stat().st_size >= w.getnframes() * 2
    except (OSError, EOFError, wave.Error):
        return False


def read_wav(path: Path, start: float = 0, end: float | None = None) -> np.ndarray:
    """PCM 16k mono direct din fișier, fără să încărcăm ore întregi în memorie."""
    import wave
    with wave.open(str(path)) as w:
        sr, n = w.getframerate(), w.getnframes()
        a = min(n, max(0, int(start * sr)))
        b = n if end is None else min(n, int(end * sr))
        w.setpos(a)
        return np.frombuffer(w.readframes(max(0, b - a)), np.int16).astype(np.float32) / 32768


def thumbnail(src: Path, t: float, dst: Path, width: int = 480) -> None:
    run([*seek_opts(Path(src)), "-ss", f"{max(0, t):.3f}", "-i", src, "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", dst], idle=60)
    if not Path(dst).exists():  # după ultimul cadru ffmpeg termină „cu bine”, dar fără imagine
        raise MediaError("Nu există imagine la acest moment.")


@functools.lru_cache(maxsize=256)
def seek_opts(src: Path) -> tuple[str, ...]:
    """Opțiuni puse înainte de -ss. H.264 4:4:4 făcut cu x264 vechi se decodează greșit după un salt dacă
    ffmpeg nu vede versiunea codorului, scrisă o singură dată, la începutul fișierului."""
    r = quick(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,pix_fmt", "-of", "csv=p=0", str(src)])
    if not r.stdout.startswith(b"h264,yuv444"):
        return ()
    with open(src, "rb") as f:
        m = re.search(rb"x264 - core (\d+)", f.read(4_000_000))
    return ("-x264_build", m[1].decode()) if m else ()


def picture_box(src: Path, duration: float) -> list[float]:
    """Unde e imaginea, dacă sursa are benzi negre: [x, y, lățime, înălțime] ca fracții din cadru."""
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
        # benzile reale sunt simetrice; altfel e doar o scenă întunecată la margine
        if min(a, b) < .012 * n or abs(a - b) > .03 * n or a + b > .7 * n:
            out.append((0.0, 1.0))
        else:
            out.append(((a + 1) / n, (n - a - b - 2) / n))
    (y, h), (x, w) = out
    return [round(v, 4) for v in (x, y, w, h)]


# calitatea (mică, echilibrată, mare) pe scara fiecărui encoder
_SOFT = {
    "h264": (["-c:v", "libx264", "-preset", "veryfast"], "-crf", (25, 20, 16)),
    "hevc": (["-c:v", "libx265", "-preset", "veryfast", "-x265-params", "log-level=error", "-tag:v", "hvc1"], "-crf", (28, 23, 19)),
    "av1": (["-c:v", "libsvtav1", "-preset", "9"], "-crf", (40, 32, 25)),
}


def _enc(name: str, codec: str = "h264", quality: str = "balanced") -> list[str]:
    q = ("small", "balanced", "high").index(quality)
    tag = ["-tag:v", "hvc1"] if codec == "hevc" else []  # fără el, iPhone nu recunoaște fișierul
    if name == "nvenc":
        return ["-c:v", f"{codec}_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", str((27, 21, 17)[q] + (8 if codec == "av1" else 0)), "-b:v", "0", *tag]
    if name == "videotoolbox":
        return ["-c:v", f"{codec}_videotoolbox", "-q:v", str((50, 62, 75)[q]), *tag]
    if name == "qsv":
        return ["-c:v", f"{codec}_qsv", "-global_quality", str((27, 21, 17)[q]), *tag]
    base, flag, scale = _SOFT[codec]
    return [*base, flag, str(scale[q])]


@functools.lru_cache(maxsize=None)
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
        raise MediaError(f"Versiunea ta de ffmpeg nu știe să scrie {codec.upper()}. Alege H.264 la Export.")
    return "x264", _enc("x264", codec, quality)
