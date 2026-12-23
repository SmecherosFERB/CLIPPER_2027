"""Smart framing: finds the faces, the speaker and the cuts, then builds a crop plan.

The plan is plain JSON, used identically by the renderer and the browser preview:
  shots: [{s, e, layout, panels: [{dst:[x,y,w,h], path:[[t,x,y,w,h], ...]}]}]
Coordinates are normalised to 0..1; `path` is in the source frame, `dst` in the clip frame. Time is relative to the clip.
"""
from __future__ import annotations

import functools
import itertools
import math
import subprocess
from pathlib import Path

import numpy as np

from .config import ASSETS
from .media import seek_opts
from .models import Frame, Scene
from .safe import Watch, read_json, write_json

ASPECT = {"9:16": 9 / 16, "4:5": 4 / 5, "1:1": 1.0, "16:9": 16 / 9}
DET_W = 640
MODEL = ASSETS / "models" / "face_yunet.onnx"


def output_size(fr: Frame) -> tuple[int, int]:
    a, s = ASPECT[fr.aspect], fr.height
    w, h = (s, s / a) if a <= 1 else (s * a, s)
    return int(round(w / 2) * 2), int(round(h / 2) * 2)


# -- analysis ----------------------------------------------------------------


def analyze(src: Path, start: float, end: float, w: int, h: int, fps: float, cancel=None) -> dict:
    """A single pass at low resolution: frame-accurate cuts + faces about 6 times per second."""
    import cv2
    cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)  # OpenCV 5 warns on every clip, with no consequences
    dw = min(DET_W, w)
    dh = int(round(dw * h / w / 2) * 2)
    dw = dw // 2 * 2
    rate = min(30.0, fps)
    det = cv2.FaceDetectorYN.create(str(MODEL), "", (dw, dh), 0.72, 0.3, 50)
    p = subprocess.Popen(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", *seek_opts(src), "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
                          "-i", str(src), "-map", "0:v:0", "-an", "-vf", f"fps={rate},scale={dw}:{dh}:flags=bilinear,format=bgr24",
                          "-f", "rawvideo", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    step = max(1, round(rate / 6))
    faces, cuts = [], []
    prev_small = prev_hist = None
    pending = None  # faces of the previous frame, for lip movement
    diffs: list[float] = []
    motion = np.zeros((9, 16), np.float32)
    every, seen = max(1, round(rate / 10)), []  # ten small pictures per second, to look back at
    i = 0
    try:
        with Watch(p, cancel=cancel) as guard:
            while True:
                b = p.stdout.read(dw * dh * 3)
                if len(b) < dw * dh * 3:
                    break
                guard.beat()
                f = np.frombuffer(b, np.uint8).reshape(dh, dw, 3)
                t = i / rate
                small = cv2.resize(f, (48, 27), interpolation=cv2.INTER_AREA)
                hist = cv2.calcHist([small], [0, 1, 2], None, [6, 6, 6], [0, 256] * 3)
                cv2.normalize(hist, hist, 1, 0, cv2.NORM_L1)
                is_cut = False
                if prev_small is not None:
                    d = float(np.abs(small.astype(np.int16) - prev_small.astype(np.int16)).mean())
                    hd = 1 - float(np.minimum(hist, prev_hist).sum())
                    base = float(np.median(diffs[-20:])) if len(diffs) >= 3 else 2.0
                    is_cut = (d > 22 and hd > .3 and d > 3 * base + 6) or (d > 12 and hd > .55 and d > 4 * base + 4)
                    if is_cut and (not cuts or t - cuts[-1] > .25) and t > .1:
                        cuts.append(round(t, 4))
                        diffs.clear()
                    else:
                        diffs.append(d)
                        g = cv2.resize(cv2.absdiff(small, prev_small).max(2), (16, 9), interpolation=cv2.INTER_AREA)
                        motion += g
                if pending and not is_cut:
                    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
                    for face, patch in pending:
                        q = _mouth(g, face["m"])
                        if q is not None and patch is not None:
                            face["mv"] = round(float(np.abs((q - q.mean()) - (patch - patch.mean())).mean()), 2)
                pending = None
                if i % step == 0 or is_cut:
                    _, res = det.detect(f)
                    row = []
                    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if res is not None else None
                    for r in res if res is not None else []:
                        x, y, fw, fh = r[:4]
                        m = (float((r[10] + r[12]) / 2), float((r[11] + r[13]) / 2), float(fw))
                        row.append(dict(x=round(float((x + fw / 2) / dw), 4), y=round(float((y + fh / 2) / dh), 4),
                                        w=round(float(fw / dw), 4), h=round(float(fh / dh), 4), mv=0.0, m=m))
                    pending = [(o, _mouth(g, o["m"])) for o in row]
                    faces.append([round(t, 4), row])
                if i % every == 0:
                    seen.append(small)
                prev_small, prev_hist = small, hist
                i += 1
    finally:
        p.kill()
        p.wait()
    for _, row in faces:
        for o in row:
            o.pop("m", None)
    motion /= max(1, i)
    seen, dur, gap = np.array(seen, np.uint8).reshape(-1, 27, 48, 3), end - start, every / rate
    cuts = sorted([*cuts, *(t for t in _dissolves(seen, gap) if all(abs(t - c) > .5 for c in cuts))])
    return dict(duration=round(dur, 3), cuts=cuts, still=_stills(seen, gap, _spans(cuts, dur)), faces=faces, motion=[[round(float(v), 2) for v in r] for r in motion])


def _spans(cuts: list[float], dur: float) -> list[tuple[float, float]]:
    edges = [0.0, *[c for c in cuts if .2 < c < dur - .1], dur]
    return [(a, b) for a, b in zip(edges, edges[1:]) if b - a > .01]


def _dissolves(seen: np.ndarray, gap: float) -> list[float]:
    """Slow transitions: every picture in between is a mix of the one before and the one after. A moving camera is not."""
    import cv2
    v = np.array([cv2.resize(f, (16, 9), interpolation=cv2.INTER_AREA) for f in seen], np.float32).reshape(len(seen), -1)
    found = []
    for n in (6, 12, 20):
        for i in range(len(v) - n):
            a, d = v[i], v[i + n] - v[i]
            size = float(d @ d)
            if size < 20 ** 2 * len(d) or _alike(a, v[i + n]) > .75:  # nearly the same picture, or only the light changed
                continue
            pace = .6 * 3 / n * math.sqrt(size)  # before and after, the picture changes much slower than during the transition
            if max(np.linalg.norm(a - v[max(0, i - 3)]), np.linalg.norm(v[min(len(v) - 1, i + n + 3)] - v[i + n])) > pace:
                continue
            m = v[i:i + n + 1] - a
            k = m @ d / size
            off = float(np.sqrt(((m - k[:, None] * d) ** 2).sum(1).max() / size))
            if off < .22 and ((k > .15) & (k < .85)).sum() >= 2 and np.diff(k).min() > -.06 and k[1] < .15 and k[-2] > .85:
                found.append((off, round((i + float(np.interp(.5, np.maximum.accumulate(k), np.arange(n + 1)))) * gap, 4)))
    out: list[float] = []
    for _, t in sorted(found):
        if all(abs(t - x) > .6 for x in out):
            out.append(t)
    return out


def _alike(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    n = float(np.sqrt((a @ a) * (b @ b)))
    return float(a @ b) / n if n > 1 else 0.0


def _stills(seen: np.ndarray, gap: float, spans) -> list:
    """Shots in which nothing moves, such as a photo: [start, end, the part of the frame without black edges]."""
    out = []
    for a, b in spans:
        cut = min(.7, (b - a) * .3)  # the transition on either side
        part = seen[math.ceil((a + (cut if a else 0)) / gap):int((b - cut) / gap) + 1].astype(np.int16)
        if len(part) < 4 or b - a < .8:
            continue
        mid = np.median(part, 0)
        if float(np.percentile(np.abs(part - mid), 99.5)) > 4:
            continue
        light = mid.max(2) > 24
        if light.mean() < .05:
            continue  # a black screen
        cols, rows = np.flatnonzero(light.mean(0) > .06), np.flatnonzero(light.mean(1) > .06)
        x0, x1, y0, y1 = (cols[0] / 48, (cols[-1] + 1) / 48, rows[0] / 27, (rows[-1] + 1) / 27) if len(cols) and len(rows) else (0, 1, 0, 1)
        if (x1 - x0) * (y1 - y0) > .94:
            x0, x1, y0, y1 = 0, 1, 0, 1
        out.append([round(a, 4), round(b, 4), [round(float(v), 4) for v in (x0, y0, x1 - x0, y1 - y0)]])
    return out


def _mouth(gray, m):
    import cv2
    x, y, fw = m
    r = fw * .28
    a, b, c, d = int(x - r), int(x + r), int(y - r * .7), int(y + r * .9)
    a, c = max(0, a), max(0, c)
    p = gray[c:d, a:b]
    if p.shape[0] < 4 or p.shape[1] < 4:
        return None
    return cv2.resize(p, (24, 18), interpolation=cv2.INTER_AREA).astype(np.float32)


def cached(folder: Path, src: Path, start: float, end: float, w: int, h: int, fps: float, cancel=None) -> dict:
    folder.mkdir(exist_ok=True)
    f = folder / f"faces_{int(start * 1000)}_{int(end * 1000)}.json"
    d = read_json(f)
    if isinstance(d, dict) and {"duration", "cuts", "faces", "motion", "still"} <= d.keys():
        return d
    d = analyze(src, start, end, w, h, fps, cancel)
    write_json(f, d)
    return d


# -- planning ----------------------------------------------------------------


class Track:
    def __init__(self, t, o):
        self.t, self.o = [t], [o]

    def add(self, t, o):
        self.t.append(t)
        self.o.append(o)

    @functools.cached_property
    def a(self):
        return np.array([[o["x"], o["y"], o["w"], o["h"], o["mv"]] for o in self.o], np.float32)

    @property
    def x(self):
        return float(np.median(self.a[:, 0]))

    @property
    def y(self):
        return float(np.median(self.a[:, 1]))

    @property
    def h(self):
        return float(np.median(self.a[:, 3]))

    @property
    def w(self):
        return float(np.median(self.a[:, 2]))


def tracks(faces: list) -> list[Track]:
    out: list[Track] = []
    for t, row in faces:
        free = list(out)
        for o in sorted(row, key=lambda o: -o["w"]):
            best, bd = None, 1e9
            for tr in free:
                q = tr.o[-1]
                d = math.hypot((q["x"] - o["x"]), (q["y"] - o["y"]) * .7) / max(o["w"], q["w"], 1e-3)
                if d < 1.6 and t - tr.t[-1] < 1.6 and .5 < o["w"] / max(q["w"], 1e-3) < 2 and d < bd:
                    best, bd = tr, d
            if best:
                best.add(t, o)
                free.remove(best)
            else:
                out.append(Track(t, o))
    if not out or not faces:
        return []
    n = len(faces)
    keep = [t for t in out if len(t.t) >= max(2 if n > 3 else 1, .3 * n)]
    if not keep:
        return []
    big = max(t.h for t in keep)
    keep = [t for t in keep if t.h >= .38 * big]  # ignore the audience and background faces
    return sorted(keep, key=lambda t: -(t.h * len(t.t) / n))


def build(an: dict, fr: Frame, sw: int, sh: int, genre: str = "talk", beats: list[float] | None = None,
          box: list[float] = (0, 0, 1, 1), scenes: list[tuple[float, float, Scene]] = ()) -> dict:
    """From analysis + settings to the final plan. Computed in the image without bars, then mapped to the full frame."""
    dur = an["duration"]
    bx, by, bw, bh = box if fr.trim_bars else (0, 0, 1, 1)
    if (bw, bh) != (1, 1):
        sw, sh = sw * bw, sh * bh
        mo = np.array(an["motion"])
        rows, cols = mo.shape
        an = an | dict(faces=[[t, [o | dict(x=(o["x"] - bx) / bw, y=(o["y"] - by) / bh, w=o["w"] / bw, h=o["h"] / bh) for o in r]]
                              for t, r in an["faces"]],
                       motion=mo[int(by * rows):max(1, round((by + bh) * rows)), int(bx * cols):max(1, round((bx + bw) * cols))].tolist())
    src_a, out_a = sw / sh, ASPECT[fr.aspect]
    spans = _spans(an["cuts"], dur)
    marks = sorted({x for s in scenes for x in s[:2]})
    spans = [(p, q) for a, b in spans for p, q in itertools.pairwise([a, *(x for x in marks if a + .05 < x < b - .05), b])]
    cam = _facecam(an, spans) if fr.layout in ("auto", "stack") else None
    shots = []
    for a, b in spans:
        rows = [(t, r) for t, r in an["faces"] if a - 1e-3 <= t < b - 1e-3]
        tr = tracks(rows)
        mine = next((x for p, q, x in reversed(scenes) if p <= (a + b) / 2 < q), None)
        if mine:
            own = fr.model_copy(update=dict(layout=mine.layout, focus_x=mine.x, focus_y=mine.y, zoom=mine.zoom) if mine.layout == "manual" else dict(layout=mine.layout))
            shots.append(dict(s=round(a, 4), e=round(b, 4), **_shot(own, tr, a, b, src_a, out_a, None, genre, an)))
            continue
        photo = next((p for s, e, p in an.get("still", []) if s - .02 < a and b < e + .02), None)
        if photo and fr.layout == "auto" and fr.empty == "blur" and genre not in ("gaming", "sport") and not cam:
            shots.append(dict(s=round(a, 4), e=round(b, 4), **_photo(fr, _within(photo, (bx, by, bw, bh)), a, src_a, out_a)))
            continue
        shots.append(dict(s=round(a, 4), e=round(b, 4), **_shot(fr, tr, a, b, src_a, out_a, cam, genre, an)))
    if (bw, bh) != (1, 1):
        for s in shots:
            for p in s["panels"]:
                p["path"] = [[t, round(bx + x * bw, 5), round(by + y * bh, 5), round(w * bw, 5), round(h * bh, 5)] for t, x, y, w, h in p["path"]]
            if "area" in s:
                x, y, w, h = s["area"]
                s["area"] = [round(bx + x * bw, 5), round(by + y * bh, 5), round(w * bw, 5), round(h * bh, 5)]
    zooms = []
    if fr.punch > 0 and beats:
        pts = [0.0, *[x for x in beats if 0 < x < dur], dur]
        zooms = [[round(a, 3), round(b, 3), round(1 + fr.punch, 3)] for k, (a, b) in enumerate(zip(pts, pts[1:])) if k % 2 and b - a > .4]
    return dict(duration=dur, aspect=out_a, box=[bx, by, bw, bh], background=fr.background, background_color=fr.background_color,
                background_color2=fr.background_color2, background_image=fr.background_image, radius=fr.radius, divider=fr.divider,
                divider_color=fr.divider_color, drift=fr.drift, smooth=fr.punch_style == "smooth", shots=shots, zooms=zooms, beats=[])


def moments(pl: dict, beats: list[float], keep: list, every: float) -> list[float]:
    """Where a transition fits: at every change of zoom or shot and, in between, where a new sentence starts."""
    dur = pl["duration"]
    hard = sorted({round(x, 3) for x in [s["s"] for s in pl["shots"][1:]] + [z[k] for z in pl["zooms"] for k in (0, 1)] if .3 < x < dur - .3})
    out: list[float] = []
    for t in [*hard, *beats]:
        t = next((max(t, a) for a, b in keep if t < b - .05), None)  # what falls in a removed pause moves to where the clip continues
        if t is not None and t > .5 and all(abs(t - x) >= every for x in out):
            out.append(round(t, 3))
    return sorted(out)


SNAP = .35  # seconds for a smooth change of zoom


def zoom_at(pl: dict, t: float, shot: dict) -> float:
    """How close the picture is at time t: zoom between sentences + slow push in."""
    z = 1.0
    for a, b, k in pl["zooms"]:
        if a <= t < b + (SNAP if pl["smooth"] else 0):
            if not pl["smooth"]:
                z = k
            else:
                p = min(1, (t - a) / SNAP) if t < b else 1 - min(1, (t - b) / SNAP)
                z = 1 + (k - 1) * p * p * (3 - 2 * p)
            break
    if pl["drift"]:
        z *= 1 + pl["drift"] * min(1, max(0, (t - shot["s"]) / max(3, min(12, shot["e"] - shot["s"]))))
    return z


def _facecam(an: dict, spans) -> tuple | None:
    """A small, still face stuck to an edge for the whole clip = a streamer's camera."""
    det = [o for _, row in an["faces"] for o in row]
    n = len(an["faces"])
    if n < 4:
        return None
    bins: dict = {}
    for o in det:
        bins.setdefault((round(o["x"] * 8), round(o["y"] * 6)), []).append(o)
    best = max(bins.values(), key=len, default=[])
    if len(best) < .5 * n:
        return None
    x, y, w, h = (float(np.median([o[k] for o in best])) for k in "xywh")
    if h > .24 or h < .035 or (.33 < x < .67) or (.35 < y < .6 and .2 < x < .8):
        return None
    others = [o for o in det if o["h"] > 1.3 * h and abs(o["x"] - x) > .15]
    if len(others) > .25 * n:
        return None
    return x, y, w, h


def _rect(cx: float, cy: float, w: float, h: float) -> list[float]:
    """Centered rectangle, pushed back inside the frame."""
    w, h = min(1.0, w), min(1.0, h)
    return [round(min(max(0, cx - w / 2), 1 - w), 5), round(min(max(0, cy - h / 2), 1 - h), 5), round(w, 5), round(h, 5)]


def _crop(src_a: float, a: float, zoom: float = 1.0) -> tuple[float, float]:
    """The largest crop with ratio `a` that fits in the source (in normalised units)."""
    w, h = (a / src_a, 1.0) if a < src_a else (1.0, src_a / a)
    return w / zoom, h / zoom


def _still(rect, a):
    return [[round(a, 4), *rect]]


def _shot(fr: Frame, tr: list[Track], a: float, b: float, src_a: float, out_a: float, cam, genre: str, an: dict) -> dict:
    mode = fr.layout
    full = [0, 0, 1, 1]
    cw, ch = _crop(src_a, out_a, fr.zoom)

    def center(cx=.5, cy=.5):
        return dict(layout="fill", panels=[dict(dst=full, path=_still(_rect(cx, cy, cw, ch), a))])

    if mode == "manual":
        return center(fr.focus_x, fr.focus_y)
    if mode == "center":
        return center()
    if mode == "fit" or (mode == "auto" and src_a / out_a < 1.02 and src_a / out_a > .98):
        return _fit(fr, a, src_a, out_a)
    if cam and (mode == "stack" or genre == "gaming" or cam[3] < .2):
        return _stack(fr, cam, a, src_a, out_a, an)
    if mode == "stack":
        if tr:
            t = tr[0]
            return _stack(fr, (t.x, t.y, t.w, t.h), a, src_a, out_a, an)
        mode = "auto"
    if not tr:
        if fr.empty == "blur" and genre not in ("gaming", "sport"):
            return _fit(fr, a, src_a, out_a)
        return center(_busy_x(an, cw))
    if mode in ("left", "right"):
        tr = [(min if mode == "left" else max)(tr[:3], key=lambda t: t.x)]
    # do all the important people fit in the same crop?
    if mode in ("auto", "follow"):
        x0 = min(t.x - t.w * .9 for t in tr[:3])
        x1 = max(t.x + t.w * .9 for t in tr[:3])
        if len(tr) > 1 and x1 - x0 <= cw:
            y = float(np.mean([t.y for t in tr[:3]]))
            return center((x0 + x1) / 2, y + ch * .08)
    if len(tr) >= 2 and mode in ("auto", "split") and out_a < 1.3:
        left, right = sorted(tr[:2], key=lambda t: t.x)
        if mode == "split" or min(left.h, right.h) / max(left.h, right.h) > .5:
            panels = []
            for k, t in enumerate((left, right)):
                pw, ph = _crop(src_a, out_a * 2)
                # move in until faces have a good size, without cutting off heads
                z = min(2.2, max(1.0, .30 / max(t.h, .02) * ph)) if t.h < .30 * ph else 1.0
                pw, ph = pw / z, ph / z
                gap_x = abs(left.x - right.x)
                if pw > gap_x * 1.6:  # the neighbour should not appear in both halves
                    k2 = max(gap_x * 1.6 / pw, .45)
                    pw, ph = pw * k2, ph * k2
                other = right if k == 0 else left
                x, wall = (t.x, other.x - .8 * other.w) if k == 0 else (1 - t.x, 1 - other.x - .8 * other.w)  # measured from this person's side
                room = min(wall, 2 * (wall - x))  # how wide the crop can be before its edge cuts the neighbour's face
                if room < pw and room > max(.6 * pw, 1.6 * t.w) and ph * room / pw > 1.25 * t.h:
                    pw, ph = room, ph * room / pw
                path = _path(t, a, b, pw, ph, .06)
                panels.append(dict(dst=[0, k / 2, 1, .5], path=path))
            return dict(layout="split", panels=panels)
    main = tr[0]
    if len(tr) > 1:
        return dict(layout="follow", panels=[dict(dst=full, path=_speaker_path(tr, a, b, cw, ch))])
    return dict(layout="follow", panels=[dict(dst=full, path=_path(main, a, b, cw, ch, .08))])


def _fit(fr: Frame, a: float, src_a: float, out_a: float) -> dict:
    z = fr.zoom
    if src_a >= out_a:  # bars at the top and bottom
        h = min(1.0, out_a / src_a * z)
        w_src = min(1.0, 1 / z) if h < 1 else out_a / src_a
        rect = _rect(.5, .5, w_src, 1.0)
        dst = [0, round((1 - h) / 2, 5), 1, round(h, 5)]
    else:
        w = min(1.0, src_a / out_a * z)
        h_src = min(1.0, 1 / z) if w < 1 else src_a / out_a
        rect = _rect(.5, .5, 1.0, h_src)
        dst = [round((1 - w) / 2, 5), 0, round(w, 5), 1]
    if fr.inset:  # a card with air around it
        k = 1 - 2 * fr.inset
        dst = [round(.5 + (v - .5) * k, 5) for v in dst[:2]] + [round(v * k, 5) for v in dst[2:]]
    return dict(layout="fit", panels=[dict(dst=dst, path=_still(rect, a))])


def _within(r, box) -> tuple[float, float, float, float]:
    """A rectangle of the full frame, in the coordinates of a part of it."""
    bx, by, bw, bh = box
    x0, y0 = max(0, (r[0] - bx) / bw), max(0, (r[1] - by) / bh)
    x1, y1 = min(1, (r[0] + r[2] - bx) / bw), min(1, (r[1] + r[3] - by) / bh)
    return (x0, y0, x1 - x0, y1 - y0) if x1 - x0 > .1 and y1 - y0 > .1 else (0, 0, 1, 1)


def _photo(fr: Frame, area, a: float, src_a: float, out_a: float) -> dict:
    """A still picture is shown whole, without its own black edges."""
    x, y, w, h = area
    out = _fit(fr, a, src_a * w / h, out_a)
    p = out["panels"][0]
    p["path"] = [[t, round(x + px * w, 5), round(y + py * h, 5), round(pw * w, 5), round(ph * h, 5)] for t, px, py, pw, ph in p["path"]]
    return out | dict(area=[round(v, 5) for v in area])


def _stack(fr: Frame, cam: tuple, a: float, src_a: float, out_a: float, an: dict) -> dict:
    x, y, _, h = cam
    k = fr.cam_share
    # camera: crop around the face, with the ratio of the top panel
    pa = out_a / k
    ph = min(1.0, h * 2.3)
    pw = ph * pa / src_a
    if pw > .5:
        pw, ph = .5, .5 * src_a / pa
    top = _rect(x, y + h * .1, pw, ph)
    ga = out_a / (1 - k)
    gw, gh = _crop(src_a, ga, fr.zoom)
    # game: center of the screen, kept clear of the camera area
    gx = .5
    if fr.layout == "stack" and abs(fr.focus_x - .5) > .01:
        gx = fr.focus_x
    return dict(layout="stack", panels=[dict(dst=[0, 0, 1, round(k, 4)], path=_still(top, a)),
                                        dict(dst=[0, round(k, 4), 1, round(1 - k, 4)], path=_still(_rect(gx, .5, gw, gh), a))])


def _busy_x(an: dict, cw: float) -> float:
    """No faces: crop where the movement is."""
    m = np.array(an["motion"], np.float32).sum(0)
    if m.sum() < 1:
        return .5
    n = len(m)
    k = max(1, round(cw * n))
    sums = np.convolve(m, np.ones(k), "valid")
    i = int(sums.argmax())
    mid = (n - k) // 2
    if sums[i] < 1.25 * sums[mid]:
        return .5
    return (i + k / 2) / n


STEP = .1


def _grid(a: float, b: float) -> np.ndarray:
    return np.arange(a, max(b, a + STEP) + STEP / 2, STEP)


def _soft(x: np.ndarray, sigma: float) -> np.ndarray:
    r = int(3 * sigma / STEP)
    if r < 1 or len(x) < 3:
        return x
    k = np.exp(-.5 * (np.arange(-r, r + 1) * STEP / sigma) ** 2)
    return np.convolve(np.pad(x, r, mode="edge"), k / k.sum(), "valid")


def _camera(x: np.ndarray, dead: float, sigma: float = .55) -> np.ndarray:
    """Like a good camera operator: stays put until the subject leaves the free zone, then follows smoothly."""
    if float(np.ptp(x)) <= 2 * dead:
        return np.full_like(x, (float(x.max()) + float(x.min())) / 2)
    y = np.empty_like(x)
    c = float(np.median(x[:10]))
    for i, v in enumerate(x):
        if v > c + dead:
            c = v - dead
        elif v < c - dead:
            c = v + dead
        y[i] = c
    return _soft(y, sigma)


def _simplify(ts, xs, ys, w, h) -> list:
    out = []
    n = len(ts)
    for i in range(n):
        r = _rect(float(xs[i]), float(ys[i]), w, h)
        if 0 < i < n - 1 and out and r == out[-1][1:]:
            nx = _rect(float(xs[i + 1]), float(ys[i + 1]), w, h)
            if nx == r:
                continue
        out.append([round(float(ts[i]), 3), *r])
    return out if any(o[1:] != out[0][1:] for o in out) else out[:1]


def _path(t: Track, a: float, b: float, w: float, h: float, lift: float) -> list:
    g = _grid(a, b)
    tt = np.array(t.t)
    x = _camera(_soft(np.interp(g, tt, t.a[:, 0]), .25), .10 * w)
    y = _camera(_soft(np.interp(g, tt, t.a[:, 1]), .25), .12 * h) + h * lift  # eyes in the top third
    return _simplify(g, x, y, w, h)


def _speaker_path(tr: list[Track], a: float, b: float, w: float, h: float) -> list:
    """Several people: cut to whoever is speaking (lip movement), at least 1.6 s on each."""
    g = _grid(a, b)
    act = []
    for t in tr:
        v = np.interp(g, t.t, t.a[:, 4])
        seen = np.interp(g, t.t, np.ones(len(t.t)), left=0, right=0)
        act.append(_soft(v * seen, .5) * (1 + .15 * (t is tr[0])))
    act = np.array(act)
    cur, since, who = int(act[:, :8].sum(1).argmax()), 0.0, []
    for i in range(len(g)):
        best = int(act[:, i].argmax())
        if best != cur and act[best, i] > 1.35 * act[cur, i] + .4 and g[i] - since >= 1.6:
            cur, since = best, g[i]
        who.append(cur)
    out = []
    i = 0
    while i < len(g):
        j = i
        while j < len(g) and who[j] == who[i]:
            j += 1
        seg = _path(tr[who[i]], float(g[i]), float(g[j - 1]), w, h, .08)
        end = float(g[j - 1])
        if len(seg) == 1 and j < len(g):
            seg.append([round(end, 3), *seg[0][1:]])
        if out:
            seg[0][0] = round(out[-1][0] + .001, 3)  # jump, not pan
        out += seg
        i = j
    return out


def at(path: list, t: float) -> tuple[float, float, float, float]:
    """The rectangle at time t (linear interpolation)."""
    if len(path) == 1 or t <= path[0][0]:
        return tuple(path[0][1:])
    if t >= path[-1][0]:
        return tuple(path[-1][1:])
    lo, hi = 0, len(path) - 1
    while hi - lo > 1:
        m = (lo + hi) // 2
        if path[m][0] <= t:
            lo = m
        else:
            hi = m
    p, q = path[lo], path[hi]
    k = (t - p[0]) / max(1e-6, q[0] - p[0])
    return tuple(p[i] + (q[i] - p[i]) * k for i in range(1, 5))
