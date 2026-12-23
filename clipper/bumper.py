"""Your own intro and ending, added to every clip.

Each is converted once to the exact format of the clip and kept; then the parts are joined without encoding the clip a second time.
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
import zlib
from pathlib import Path

from . import inserts
from .config import LIBRARY, TMP, swap
from .media import MediaError, browser_ok, probe, quick, rate, run

log = logging.getLogger("clipper")
LONGEST = 60  # seconds
READY = LIBRARY / "ready"
_one = threading.Lock()


def convert(src: Path, W: int, H: int, fps: float, enc: list[str], kbps: int, lufs: int | None, stop=None) -> Path:
    """The same picture size, rate, codec and loudness as the clip. A different shape gets its own blurred picture as background."""
    st = src.stat()
    key = zlib.crc32(json.dumps([2, src.name, st.st_size, st.st_mtime, W, H, fps, enc, kbps, lufs]).encode())
    out = READY / f"bumper_{src.stem}_{key:08x}.mp4"
    if out.exists():
        return out
    READY.mkdir(exist_ok=True)
    i = probe(src)
    length = min(LONGEST, i["duration"])
    if i["hdr"]:
        from .look import hdr_to_sdr
        tone = hdr_to_sdr() + ","
    else:
        tone = ""
    same = abs(i["width"] / i["height"] - W / H) < .02
    fit = f"scale={W}:{H}:flags=lanczos" if same else (
        f"split[a][b];[a]scale={W // 8 * 2}:{H // 8 * 2}:force_original_aspect_ratio=increase,crop={W // 8 * 2}:{H // 8 * 2},gblur=sigma=12,scale={W}:{H},eq=brightness=-0.12[a];"
        f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos[b];[a][b]overlay=(W-w)/2:(H-h)/2")
    picture = f"[0:v:0]{tone}fps={rate(fps)},{fit},scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,setsar=1,trim=duration={length:.3f}[v]"
    sound = ("[0:a:0]" if i["has_audio"] else "[1:a]") + "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo," + (
        f"loudnorm=I={lufs}:TP=-2:LRA=11,aresample=48000," if lufs and i["has_audio"] else "") + f"apad,atrim=duration={length:.3f}[a]"
    tmp = TMP / f"bumper_{uuid.uuid4().hex}.mp4"
    try:
        run(["-i", str(src), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-filter_complex", f"{picture};{sound}",
             "-map", "[v]", "-map", "[a]", *enc, "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-g", str(int(fps * 2)),
             "-c:a", "aac", "-b:a", f"{kbps}k", "-ar", "48000", "-t", f"{length:.3f}", str(tmp)], stop)
        swap(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


def join(parts: list[Path], out: Path, fps: float, enc: list[str], kbps: int, stop=None) -> None:
    """One after another. The result is checked at the joints; if a player could stumble there, everything is encoded again."""
    length = [probe(p)["duration"] for p in parts]
    names = TMP / f"join_{uuid.uuid4().hex}.txt"
    tmp = out.with_name(f"{out.stem}.{uuid.uuid4().hex[:6]}.part.mp4")
    try:
        names.write_text("".join("file '{}'\n".format(str(p.resolve()).replace("\\", "/").replace("'", "'\\''")) for p in parts), "utf-8")
        try:
            run(["-f", "concat", "-safe", "0", "-i", str(names), "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-movflags", "+faststart", str(tmp)], stop)
            good = abs(probe(tmp)["duration"] - sum(length)) < .1 + .05 * len(parts) and all(_plays(tmp, sum(length[:k])) for k in range(1, len(parts)))
        except MediaError:
            good = False
        if not good:
            log.info("the intro or the ending does not fit the clip as it is, encoding everything again")
            inputs = [x for p in parts for x in ("-i", str(p))]
            chain = "".join(f"[{k}:v:0]fps={rate(fps)}[v{k}];" for k in range(len(parts))) + "".join(f"[v{k}][{k}:a:0]" for k in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=1[v][a]"
            run([*inputs, "-filter_complex", chain, "-map", "[v]", "-map", "[a]", "-r", rate(fps), *enc, "-pix_fmt", "yuv420p", "-colorspace", "bt709",
                 "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "aac", "-b:a", f"{kbps}k", "-ar", "48000", "-movflags", "+faststart", str(tmp)], stop)
        swap(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)
        names.unlink(missing_ok=True)


def _plays(f: Path, at: float) -> bool:
    p = quick(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{max(0, at - .5):.3f}", "-i", str(f), "-t", "1.5", "-f", "null", "-"])
    return p.returncode == 0 and not p.stderr.strip()


def viewable(f: Path) -> Path:
    """A video the browser cannot play gets a small copy it can."""
    if f.suffix not in inserts.VIDEO or browser_ok(probe(f), f):
        return f
    out = READY / f"view_{f.stem}.mp4"
    with _one:
        if not out.exists():
            READY.mkdir(exist_ok=True)
            tmp = TMP / f"view_{uuid.uuid4().hex}.mp4"
            try:
                run(["-i", str(f), "-map", "0:v:0", "-an", "-vf", "scale=-2:'trunc(min(720,ih)/2)*2'", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-g", "30", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)])
                swap(tmp, out)
            finally:
                tmp.unlink(missing_ok=True)
    return out


def forget(aid: str) -> None:
    for f in [*READY.glob(f"bumper_{aid}_*.mp4"), READY / f"view_{aid}.mp4"]:
        f.unlink(missing_ok=True)
