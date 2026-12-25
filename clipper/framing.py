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
    edges = Edges(dw, dh)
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
                if i % max(1, round(rate / 2)) == 0:
                    edges.add(f)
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
    return dict(duration=round(dur, 3), cuts=cuts, cam=webcam(faces, edges), still=_stills(seen, gap, _spans(cuts, dur)), faces=faces, motion=[[round(float(v), 2) for v in r] for r in motion])


class Edges:
    """Which lines of the picture stay in place: the border of a streamer's camera does, whatever happens on the screen behind it."""

    def __init__(self, w: int, h: int):
        self.w, self.h, self.n = w, h, 0
        self.x, self.y = np.zeros((h, w - 1), np.float32), np.zeros((h - 1, w), np.float32)
        self.last, self.life = None, np.zeros((h, w), np.float32)

    def add(self, f: np.ndarray) -> None:
        import cv2
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        self.x += cv2.absdiff(g[:, 1:], g[:, :-1]) > 8
        self.y += cv2.absdiff(g[1:], g[:-1]) > 8
        if self.last is not None:
            self.life += cv2.absdiff(g, self.last)
        self.last, self.n = g, self.n + 1


def _peaks(line: np.ndarray, first: int, n: int = 12) -> list[int]:
    """The strongest separate lines; `first` is the position of line[0]."""
    out: list[int] = []
    for i in np.argsort(-line, kind="stable"):
        if len(out) == n or line[i] < .2:
            break
        if all(abs(i + first - x) > 2 for x in out):
            out.append(int(i) + first)
    return out


def _border(e: Edges, x: float, y: float, w: float, h: float) -> tuple[float, float, list[float]] | None:
    """The rectangle around a face (all in 0..1) whose four sides stay in place the best: score, how much of the time they are there, rectangle."""
    W, H = e.w, e.h
    x, y, w, h = x * W, y * H, w * W, h * H
    px, py = e.x / e.n, e.y / e.n
    near = py[:, int(max(0, x - w * .8)):int(min(W, x + w * .8)) + 1].mean(1), px[int(max(0, y - h * .5)):int(min(H, y + h * .9)) + 1].mean(0)
    # a line between pixels c-1 and c has the number c; 0 and W are the edges of the frame
    a, b, c, d = int(max(1, x - 5 * h)), int(x - w * .5), int(x + w * .5) + 1, int(min(W - 1, x + 5 * h))
    x0 = _peaks(near[1][a - 1:b], a) + ([0] if x < 5 * h else [])
    x1 = _peaks(near[1][c - 1:d], c) + ([W] if W - x < 5 * h else [])
    a, b, c, d = int(max(1, y - 2.6 * h)), int(y - h * .35), int(y + h * .45) + 1, int(min(H - 1, y + 4 * h))
    y0 = _peaks(near[0][a - 1:b], a) + ([0] if y < 2.6 * h else [])
    y1 = _peaks(near[0][c - 1:d], c) + ([H] if H - y < 4 * h else [])
    if not (x0 and x1 and y0 and y1):
        return None
    cx, cy = np.pad(px.cumsum(0), ((1, 0), (0, 0))), np.pad(py.cumsum(1), ((0, 0), (1, 0)))
    le, r, t, u = (v.ravel() for v in np.meshgrid(x0, x1, y0, y1, indexing="ij"))
    bw, bh = r - le, u - t
    ok = (bh >= 1.8 * h) & (bw >= 1.9 * h) & (bw / bh > .7) & (bw / bh < 2.4) & (bw * bh < .2 * W * H)
    ok &= np.minimum(np.minimum(le, W - r) / W, np.minimum(t, H - u) / H) < .045  # it lies by an edge of the frame
    le, r, t, u, bw, bh = (v[ok] for v in (le, r, t, u, bw, bh))
    if not len(le):
        return None
    sides = np.stack([np.where((le > 1) & (le < W - 1), cx[u, np.clip(le - 1, 0, W - 2)] - cx[t, np.clip(le - 1, 0, W - 2)], np.nan) / bh,
                      np.where((r > 1) & (r < W - 1), cx[u, np.clip(r - 1, 0, W - 2)] - cx[t, np.clip(r - 1, 0, W - 2)], np.nan) / bh,
                      np.where((t > 1) & (t < H - 1), cy[np.clip(t - 1, 0, H - 2), r] - cy[np.clip(t - 1, 0, H - 2), le], np.nan) / bw,
                      np.where((u > 1) & (u < H - 1), cy[np.clip(u - 1, 0, H - 2), r] - cy[np.clip(u - 1, 0, H - 2), le], np.nan) / bw])
    seen = np.isfinite(sides)
    n = seen.sum(0)
    v = np.where(seen, sides, 0)
    worst = np.where(seen, sides, 9).min(0)
    held = v.sum(0) / np.maximum(1, n)
    mean = (v.sum(0) + .8 * (4 - n)) / 4  # a side on the edge of the frame cannot be seen, and is a usual place
    q = np.where((n >= 2) & (worst > .4), worst / 2 + mean / 2 + .05 * np.sqrt(bw * bh) / h, 0)
    k = int(q.argmax())
    return (float(q[k]), float(held[k]), [le[k] / W, t[k] / H, bw[k] / W, bh[k] / H]) if q[k] > .68 else None


def webcam(faces: list, e: Edges) -> dict | None:
    """The camera of a streamer: a small picture with a face, over the screen. {box, face}, both x, y, w, h (the face by its center)."""
    if e.n < 4 or len(faces) < 4:
        return None
    bins: dict = {}
    for _, row in faces:
        for o in row:
            if .03 < o["h"] < .22:
                bins.setdefault((round(o["x"] * 12), round(o["y"] * 8)), []).append(o)
    best = None
    for b in sorted(bins.values(), key=len, reverse=True)[:6]:
        if len(b) < .1 * len(faces):
            break
        face = [float(np.median([o[k] for o in b])) for k in "xywh"]
        found = _border(e, *face)
        if not found:
            continue
        q, held, (x, y, w, h) = found
        x0, y0, x1, y1 = int(x * e.w), int(y * e.h), int((x + w) * e.w), int((y + h) * e.h)
        if float((e.life[y0:y1, x0:x1] / max(1, e.n - 1)).mean()) < .6:
            continue  # a picture, not a camera
        crowd = sum(len(o) > .4 * len(faces) for o in bins.values() if not (x < float(np.median([p["x"] for p in o])) < x + w and y < float(np.median([p["y"] for p in o])) < y + h))
        if q < .9 and crowd > 1:
            continue  # people next to each other in front of something with straight lines
        q += .1 * len(b) / len(faces)
        if best is None or q > best[0]:
            best = q, [x, y, w, h], held
    if best is None:
        return None
    x, y, w, h = best[1]
    mine = [o for _, row in faces for o in row if x < o["x"] < x + w and y < o["y"] < y + h]
    return dict(box=[round(float(v), 4) for v in best[1]], face=[round(float(np.median([o[k] for o in mine])), 4) for k in "xywh"], held=round(best[2], 2))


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


def cached(folder: Path, src: Path, start: float, end: float, w: int, h: int, fps: float, cancel=None, shift: float = 0) -> dict:
    """`shift` = where the file begins in the video, if it is only a part of it."""
    folder.mkdir(exist_ok=True)
    f = folder / f"faces_{int(start * 1000)}_{int(end * 1000)}.json"
    d = read_json(f)
    if not (isinstance(d, dict) and {"duration", "cuts", "faces", "motion", "still", "cam"} <= d.keys()):
        d = analyze(src, start - shift, end - shift, w, h, fps, cancel)
        write_json(f, d)
    others = [c for o in sorted(folder.glob("faces_*.json")) if o != f and isinstance(x := read_json(o), dict) and (c := x.get("cam"))]
    if d["cam"]:
        d["cam"] = _agreed(d["cam"], others)
    else:
        d["cam"] = _known_camera(others, d["faces"])
        if others and not d["cam"]:
            if len(others) != d.get("asked"):  # another camera was found in the meantime
                write_json(f, d | dict(asked=len(others), seen=_still_there(src, start - shift, end - shift, w, h, others)))
                d = read_json(f)
            d["cam"] = d.get("seen")
    return d


def _same(a: list, b: list, by: float = .012) -> bool:
    return all(abs(p - q) < by for p, q in zip(a, b))


def _agreed(cam: dict, others: list[dict]) -> dict:
    """The camera of a streamer stays in its place: if most other clips found it a little larger or smaller around the same face, they are right."""
    votes = [sum(_same(c["box"], o["box"]) for o in others) for c in others]
    if not votes or (n := max(votes)) < 2 or n <= sum(_same(cam["box"], o["box"]) for o in others) + 1:
        return cam
    x, y, w, h = box = others[votes.index(n)]["box"]
    a, b, c, d = cam["box"]
    both = max(0, min(a + c, x + w) - max(a, x)) * max(0, min(b + d, y + h) - max(b, y))
    fits = x < cam["face"][0] < x + w and y < cam["face"][1] < y + h
    return cam | dict(box=box) if fits and both > .8 * min(c * d, w * h) else cam


def _still_there(src: Path, start: float, end: float, w: int, h: int, others: list[dict]) -> dict | None:
    """A camera known from other clips whose border is seen here too, although the person in it stood up or turned away."""
    dw = min(DET_W, w) // 2 * 2
    dh = int(round(dw * h / w / 2) * 2)
    e = Edges(dw, dh)
    for k in range(6):
        p = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", *seek_opts(src), "-ss", f"{start + (k + .5) * (end - start) / 6:.3f}", "-i", str(src), "-map", "0:v:0", "-an",
                            "-frames:v", "1", "-vf", f"scale={dw}:{dh}:flags=bilinear,format=bgr24", "-f", "rawvideo", "-"], capture_output=True, timeout=60)
        if len(p.stdout) == dw * dh * 3:
            e.add(np.frombuffer(p.stdout, np.uint8).reshape(dh, dw, 3))
    if e.n < 4:
        return None
    sure = {k: sum(v) / len(v) for k, c in enumerate(others) if len(v := _held(e, c["box"])) >= 2 and min(v) > .2}
    best = max(sure, key=sure.get, default=None)
    return dict(box=others[best]["box"], face=others[best]["face"], held=0) if best is not None and sure[best] > .5 else None


def _held(e: Edges, box: list) -> list[float]:
    """How much of each side of a rectangle can be seen, of the time and of the length. Not for the sides on the edge of the frame."""
    x0, y0, x1, y1 = round(box[0] * e.w), round(box[1] * e.h), round((box[0] + box[2]) * e.w), round((box[1] + box[3]) * e.h)
    cols, rows = e.x[y0:y1].mean(0) / e.n, e.y[:, x0:x1].mean(1) / e.n
    return [float(m[c - 2:c + 1].max()) for m, c, n in ((cols, x0, e.w), (cols, x1, e.w), (rows, y0, e.h), (rows, y1, e.h)) if 2 < c < n - 2]


def _known_camera(others: list[dict], faces: list) -> dict | None:
    """The border cannot be seen in this clip (a dark game, say), but the camera was found in another part of the video and somebody is there now too."""
    for cam in others:
        (x, y, w, h), size = cam["box"], cam["face"][3]
        mine = [o for _, row in faces for o in row if x < o["x"] < x + w and y < o["y"] < y + h and .6 < o["h"] / size < 1.6]
        if len(mine) >= max(3, .1 * len(faces)):
            return dict(box=cam["box"], face=[round(float(np.median([o[k] for o in mine])), 4) for k in "xywh"], held=0)
    return None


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


def _joined(out: list[Track], n: int) -> list[Track] | None:
    """One person who moves fast or turns away is found in pieces. If no two pieces are ever seen together, they are the same person."""
    out = [t for t in out if len(t.t) > 1 and t.h >= .6 * max(x.h for x in out)]
    if len(out) < 2 or sum(len(t.t) for t in out) < .3 * n:
        return None
    ts = sorted(x for t in out for x in t.t)
    if len(set(ts)) < .95 * len(ts):
        return None
    one = Track(0, {})
    one.t, one.o = map(list, zip(*sorted(((x, o) for t in out for x, o in zip(t.t, t.o)), key=lambda p: p[0])))
    return [one]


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
    if len(out) > 1:
        keep = _joined(out, n) or keep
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
        if fr.cam_box:
            x, y, w, h = fr.cam_box
            fr = fr.model_copy(update=dict(cam_box=((x - bx) / bw, (y - by) / bh, w / bw, h / bh)))
        rows, cols = mo.shape
        an = an | dict(faces=[[t, [o | dict(x=(o["x"] - bx) / bw, y=(o["y"] - by) / bh, w=o["w"] / bw, h=o["h"] / bh) for o in r]]
                              for t, r in an["faces"]],
                       cam=an.get("cam") and an["cam"] | dict(box=[(an["cam"]["box"][0] - bx) / bw, (an["cam"]["box"][1] - by) / bh, an["cam"]["box"][2] / bw, an["cam"]["box"][3] / bh],
                                                  face=[(an["cam"]["face"][0] - bx) / bw, (an["cam"]["face"][1] - by) / bh, an["cam"]["face"][2] / bw, an["cam"]["face"][3] / bh]),
                       motion=mo[int(by * rows):max(1, round((by + bh) * rows)), int(bx * cols):max(1, round((bx + bw) * cols))].tolist())
    src_a, out_a = sw / sh, ASPECT[fr.aspect]
    spans = _spans(an["cuts"], dur)
    marks = sorted({x for s in scenes for x in s[:2]})
    spans = [(p, q) for a, b in spans for p, q in itertools.pairwise([a, *(x for x in marks if a + .05 < x < b - .05), b])]
    cam = _camera_of(an, fr) if fr.layout in ("auto", "stack") else None
    always = bool(cam and not fr.cam_box and an.get("cam") and an["cam"]["held"] > .6)  # its border is there all the time, also when the face cannot be seen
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
        shots.append(dict(s=round(a, 4), e=round(b, 4), **_shot(fr, tr, a, b, src_a, out_a, None if cam and not always and _away(cam, rows) else cam, genre, an)))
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


def heads(an: dict, pl: dict, times) -> list[list[tuple[float, float, float, float]]]:
    """Where the heads are in the finished frame at these moments: left, top, right, bottom, in 0..1."""
    out, rows, k = [], an["faces"], 0
    if not rows:
        return []
    ts = [r[0] for r in rows]
    for t in times:
        k = min(range(len(ts)), key=lambda i: abs(ts[i] - t))
        shot = next((s for s in pl["shots"] if t < s["e"]), pl["shots"][-1])
        here = []
        for p in shot["panels"] if abs(ts[k] - t) < .5 else ():
            (x, y, w, h), (dx, dy, dw, dh) = at(p["path"], t), p["dst"]
            for o in rows[k][1]:
                a, b = (o["x"] - o["w"] / 2 - x) / w, (o["x"] + o["w"] / 2 - x) / w
                c, d = (o["y"] - o["h"] * .62 - y) / h, (o["y"] + o["h"] / 2 - y) / h  # the hair is above what is found as a face
                seen = max(0, min(1, b) - max(0, a)) * max(0, min(1, d) - max(0, c))
                if seen > .4 * (b - a) * (d - c) and (d - c) * dh > .05:
                    here.append(tuple(round(v, 4) for v in (dx + max(0, a) * dw, dy + max(0, c) * dh, dx + min(1, b) * dw, dy + min(1, d) * dh)))
        out.append(here)
    return out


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


def _camera_of(an: dict, fr: Frame) -> tuple | None:
    """The camera of a streamer: its face (x, y, w, h) and, if known, its rectangle. Marked by the user, found by its border or by a face that stays in a corner."""
    cam = an.get("cam")
    if fr.cam_box:
        x, y, w, h = fr.cam_box
        inside = [o for _, row in an["faces"] for o in row if x < o["x"] < x + w and y < o["y"] < y + h]
        face = tuple(float(np.median([o[k] for o in inside])) for k in "xywh") if len(inside) > .1 * len(an["faces"]) else (x + w / 2, y + h * .42, w * .2, h * .33)
        return face, tuple(fr.cam_box)
    if cam:
        return tuple(cam["face"]), tuple(cam["box"])
    face = _facecam(an)
    return (face, None) if face else None


def _away(cam: tuple, rows: list) -> bool:
    """In this shot the camera is not on the screen: somebody fills it, and nobody is in the camera's place."""
    (fx, fy, fw, fh), box = cam
    x, y, w, h = box or (fx - 2 * fw, fy - fh, 4 * fw, 3 * fh)
    n = len(rows)
    here = sum(any(x < o["x"] < x + w and y < o["y"] < y + h and o["h"] < 1.8 * fh for o in r) for _, r in rows)
    big = sum(any(o["h"] > 1.8 * fh for o in r) for _, r in rows)
    return n > 1 and here < .1 * n and big > .6 * n


def _facecam(an: dict) -> tuple | None:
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
    if cam and (mode == "stack" or genre in ("gaming", "stream") or cam[1] or cam[0][3] < .2):
        return _stack(fr, cam, tr, a, b, src_a, out_a, an)
    if mode == "stack":
        if tr:
            t = min(tr, key=lambda t: min(t.x, 1 - t.x))  # nobody else is as close to the side as a camera
            return _stack(fr, ((t.x, t.y, t.w, t.h), None), tr, a, b, src_a, out_a, an)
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


def _stack(fr: Frame, cam: tuple, tr: list[Track], a: float, b: float, src_a: float, out_a: float, an: dict) -> dict:
    (x, y, _, h), box = cam
    k = fr.cam_share
    pa = out_a / k
    if box:  # the whole camera, without its border, or closer if the face is small in it
        edge = .004
        le, t, w0, h0 = box[0] + edge, box[1] + edge, box[2] - 2 * edge, box[3] - 2 * edge
        ph = min(h0, w0 * src_a / pa)
        ph /= min(1.7, max(1, .3 * ph / max(h, 1e-3)))
        pw = ph * pa / src_a
        top = [round(min(max(le, x - pw / 2), le + w0 - pw), 5), round(min(max(t, y + h * .15 - ph / 2), t + h0 - ph), 5), round(pw, 5), round(ph, 5)]
    else:
        ph = min(1.0, h * 2.3)
        pw = ph * pa / src_a
        if pw > .5:
            pw, ph = .5, .5 * src_a / pa
        top = _rect(x, y + h * .1, pw, ph)
        box = (x - 2 * h / src_a, y - h, 4 * h / src_a, 3 * h)
    first, room = (0, 1 - k) if fr.cam_place == "bottom" else (k, 0)  # where the screen starts, where the camera starts
    if fr.screen == "whole":
        hh = min(1 - k, out_a / src_a)
        ww = hh * src_a / out_a
        path = _still([0, 0, 1, 1], a)
        dst = [round((1 - ww) / 2, 5), round(first + (1 - k - hh) / 2, 5), round(ww, 5), round(hh, 5)]
        return dict(layout="stack", open=True, seam=round(max(first, room), 4), panels=_in_order(dict(dst=[0, round(room, 4), 1, round(k, 4)], path=_still(top, a)), dict(dst=dst, path=path)))
    gw, gh = _crop(src_a, out_a / (1 - k), fr.zoom)
    path = _screen(fr, box, tr, a, b, gw, gh, an)
    return dict(layout="stack", seam=round(max(first, room), 4), panels=_in_order(dict(dst=[0, round(room, 4), 1, round(k, 4)], path=_still(top, a)),
                                                    dict(dst=[0, round(first, 4), 1, round(1 - k, 4)], path=path)))


def _in_order(*panels: dict) -> list[dict]:
    return sorted(panels, key=lambda p: p["dst"][1])


def _screen(fr: Frame, box, tr: list[Track], a: float, b: float, w: float, h: float, an: dict) -> list:
    """What to show of the screen next to the camera: not the camera again, and where something happens."""
    if fr.layout == "stack" and abs(fr.focus_x - .5) > .01:
        return _still(_rect(fr.focus_x, .5, w, h), a)
    bx, by, bw, bh = box
    m = np.sqrt(np.array(an["motion"], np.float32))
    rows, cols = m.shape
    gx, gy = np.meshgrid((np.arange(cols) + .5) / cols, (np.arange(rows) + .5) / rows)
    m[(gx > bx - .5 / cols) & (gx < bx + bw + .5 / cols) & (gy > by - .5 / rows) & (gy < by + bh + .5 / rows)] = 0
    share = m.sum(0) / max(1e-6, float(m.sum())) if m.sum() > 1 else np.zeros(cols)
    people = [t for t in tr if not (bx < t.x < bx + bw and by < t.y < by + bh)]
    size = max((t.h for t in people), default=0)
    best = (-9.0, .5)
    for c in np.linspace(w / 2, 1 - w / 2, 41):
        le, r = c - w / 2, c + w / 2
        inside = np.clip((np.minimum(r, (np.arange(cols) + 1) / cols) - np.maximum(le, np.arange(cols) / cols)) * cols, 0, 1)
        hidden = max(0, min(r, bx + bw) - max(le, bx)) / w * min(1, bh / h)
        q = float((share * inside).sum()) - 3 * hidden - .5 * abs(c - .5)
        if size > .1:  # somebody on the screen, large enough to matter
            q += .6 * max(min(1, t.h / size) * (le + t.w * .6 < t.x < r - t.w * .6) for t in people)
        if q > best[0] + 1e-6:
            best = q, float(c)
    return _still(_rect(best[1], .5, w, h), a)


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
