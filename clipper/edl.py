"""The cuts of a clip as an edit decision list (CMX 3600), which DaVinci Resolve, Premiere Pro and Avid can open."""
from __future__ import annotations

import re


def code(frame: int, rate: int) -> str:
    s, f = divmod(max(0, frame), rate)
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{f:02d}"


def edl(title: str, file: str, keep: list[tuple[float, float]], start: float, speed: float, fps: float, sound: bool = True) -> str:
    """`keep` = the parts of the source that stay, in seconds from `start`. Frames are counted at the real rate and written at the whole one (29.97 -> 30, non-drop)."""
    fps = fps if fps > 1 else 30.0
    rate = max(1, round(fps))

    def line(t: str) -> str:  # one row, whatever the title holds
        return re.sub(r"\s+", " ", t).strip()[:120]
    out, at, done = [f"TITLE: {line(title) or 'Clip'}", "FCM: NON-DROP FRAME", ""], 0.0, 0
    nr = 0
    for a, b in keep:
        at += (b - a) / speed
        end = round(at * fps)
        if end <= done:
            continue
        s = round((start + a) * fps)
        e = s + max(1, round((end - done) * speed))
        nr += 1
        for track in ("V", "A") if sound else ("V",):
            out.append(f"{nr:03d}  AX       {track}     C        {code(s, rate)} {code(e, rate)} {code(done, rate)} {code(end, rate)}")
            if abs(speed - 1) > 1e-3:
                out.append(f"M2   AX       {fps * speed:05.1f}                {code(s, rate)}")
            out.append(f"* FROM CLIP NAME: {line(file)}")
        out.append("")
        done = end
    return "\r\n".join(out) + "\r\n"
