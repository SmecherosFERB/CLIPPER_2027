"""Cozile de lucru: o analiză pe rând, mai multe randări în paralel. Fiecare etapă e salvată și refolosită."""
from __future__ import annotations

import json
import logging
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import download, llm, media, signals, store, transcribe
from .config import load_settings, swap
from .finder import Cand, Finder, calibrate, make_tags, make_title
from .models import Clip, Project, Word
from .render import render

log = logging.getLogger("clipper")
_analysis = ThreadPoolExecutor(1, "analysis")
_renders = ThreadPoolExecutor(load_settings().render_workers, "render")
_cancel: dict[str, threading.Event] = {}
_runs: dict[str, threading.Event] = {}  # ultima analiză pornită / ultima randare cerută: doar ea are voie să scrie „oprit”
_guard = threading.Lock()


def _event(pid: str, fresh: bool = False) -> threading.Event:
    with _guard:
        if fresh or pid not in _cancel:
            _cancel[pid] = threading.Event()
        return _cancel[pid]


def resize(n: int) -> None:
    """Schimbă câte randări merg în paralel; ce e deja la rând se termină în coada veche."""
    global _renders
    if n != _renders._max_workers:
        old, _renders = _renders, ThreadPoolExecutor(n, "render")
        old.shutdown(wait=False)


def cancel(pid: str) -> None:
    _event(pid).set()


# Copia pentru browser are coada și oprirea ei: a opri randările nu trebuie să lase editorul fără imagine.
_previews = ThreadPoolExecutor(1, "preview")
_preview_stop: dict[str, threading.Event] = {}


def ensure_preview(pid: str) -> None:
    with _guard:
        if pid in _preview_stop:
            return
        ev = _preview_stop[pid] = threading.Event()
    _previews.submit(_preview, pid, ev)


def cancel_preview(pid: str) -> None:
    with _guard:
        ev = _preview_stop.get(pid)
    if ev:
        ev.set()


def shutdown() -> None:
    for p in store.all_projects():
        cancel(p.id)
        cancel_preview(p.id)


def resume_previews() -> None:
    for p in store.all_projects():
        if p.source.file and p.source.duration and not p.source.preview:
            ensure_preview(p.id)


# -- analiză -----------------------------------------------------------------

STAGES = {"download": (0, .30), "prepare": (.30, .36), "listen": (.36, .80), "find": (.80, .90), "polish": (.90, 1.0)}


class Progress:
    """Traduce progresul etapelor în 0..1 și limitează numărul de mesaje."""

    def __init__(self, pid: str):
        self.pid, self.last, self.stage = pid, 0.0, ""

    def __call__(self, stage: str, x: float) -> None:
        now = time.time()
        if stage == self.stage and now - self.last < .3 and x < 1:
            return
        a, b = STAGES[stage]
        self.stage, self.last = stage, now
        with store.edit(self.pid, save=False) as p:
            p.stage, p.progress = stage, round(max(p.progress, a + (b - a) * min(1, max(0, x))), 3)


def start(pid: str) -> None:
    ev = _runs[pid] = _event(pid, fresh=True)
    with store.edit(pid) as p:
        p.status, p.stage, p.progress, p.error, p.notes = "queued", "queued", 0, "", []
    _analysis.submit(_run, pid, ev)


def _run(pid: str, ev: threading.Event) -> None:
    try:
        if ev.is_set():
            raise media.Cancelled()
        with store.edit(pid) as p:
            p.status = "running"
        t = time.time()
        analyze(pid, ev)
        log.info("analiză %s gata în %.1fs", pid, time.time() - t)
    except media.Cancelled:
        if _runs.get(pid) is ev:  # altfel a fost deja repornit
            _finish(pid, "cancelled")
    except KeyError:
        pass  # proiect șters în timpul lucrului
    except media.MediaError as e:
        _finish(pid, "error", str(e))
    except Exception as e:
        log.exception("analiză %s", pid)
        _finish(pid, "error", f"Eroare neașteptată: {type(e).__name__}: {str(e)[:200]}")


def _finish(pid: str, status: str, error: str = "") -> None:
    try:
        with store.edit(pid) as p:
            p.status, p.error = status, error
    except KeyError:
        pass


def _cached(path: Path, make):
    if path.exists():
        try:
            return json.loads(path.read_text("utf-8"))
        except ValueError:
            pass
    d = make()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), "utf-8")
    swap(tmp, path)
    return d


def analyze(pid: str, ev: threading.Event) -> None:
    prog = Progress(pid)
    d = store.folder(pid)
    p = store.get(pid)

    # 1. sursa
    if not p.source.file or not (d / p.source.file).exists():
        prog("download", 0)
        meta = download.fetch(p.source.url, d, lambda x: prog("download", x), ev)
        with store.edit(pid) as q:
            q.source.file = meta["file"]
            q.source.title = meta["title"] or q.source.title
            q.source.channel, q.source.language = meta["channel"], meta["language"]
            q.source.heatmap = bool(meta["heatmap"])
    prog("prepare", 0)
    p = store.get(pid)
    src = d / p.source.file
    info = media.probe(src)
    with store.edit(pid) as q:
        for k in ("duration", "width", "height", "fps", "has_audio", "hdr"):
            setattr(q.source, k, info[k])
    if not (d / "poster.jpg").exists():
        try:
            media.thumbnail(src, min(info["duration"] * .15, 60), d / "poster.jpg")
        except media.MediaError:
            pass
        box = media.picture_box(src, info["duration"])
        with store.edit(pid) as q:
            q.source.box = box
    wav = d / "audio.wav"
    if info["has_audio"] and not wav.exists():
        media.extract_wav(src, wav, ev)
    if not p.source.preview:
        ensure_preview(pid)
    prog("prepare", 1)

    # 2. semnale: transcriere, sunet și imagine, în paralel
    words, lang, react, db, motion, cuts = _listen(pid, p, d, src, wav, info, prog, ev)
    if ev.is_set():
        raise media.Cancelled()

    # 3. alegerea clipurilor
    find_clips(pid, d, info, words, lang, react, db, motion, cuts, prog, ev)


def _preview(pid: str, ev: threading.Event) -> None:
    try:
        d = store.folder(pid)
        src = d / store.get(pid).source.file
        if media.browser_ok(media.probe(src), src):
            return
        media.make_preview(src, d / "preview.mp4", ev)
        with store.edit(pid) as q:
            q.source.preview = "preview.mp4"
    except (media.MediaError, media.Cancelled, KeyError, OSError) as e:
        log.info("fără copie de previzualizare pentru %s: %s", pid, e)
    finally:
        with _guard:
            _preview_stop.pop(pid, None)


def _listen(pid, p: Project, d: Path, src: Path, wav: Path, info: dict, prog, ev):
    dur = info["duration"]
    share = {"words": 0.0, "react": 0.0, "visual": 0.0}

    def part(k):
        def f(x):
            share[k] = x
            prog("listen", .7 * share["words"] + .15 * share["react"] + .15 * share["visual"])
        return f

    st = load_settings()
    vocab = f"_{zlib.crc32(st.vocabulary.strip().encode()):08x}" if st.vocabulary.strip() else ""

    def words():
        if not info["has_audio"]:
            part("words")(1)
            return dict(lang="", words=[], kind="none")
        want = p.recipe.find.language
        cap = d / "captions.json"
        if cap.exists():
            c = json.loads(cap.read_text("utf-8"))
            if want in ("auto", c["lang"]):
                part("words")(1)
                return dict(lang=c["lang"], words=c["words"], kind="captions")

        def make():
            lang, w = transcribe.full(wav, dur, want, part("words"), ev)
            return dict(lang=lang, words=w, kind="whisper")
        r = _cached(d / f"words_{want}_{st.speech_quality}{vocab}.json", make)
        part("words")(1)
        return r

    def react():
        if not info["has_audio"]:
            return None
        try:
            r = _cached(d / "react.json", lambda: [round(float(x), 3) for x in signals.reactions(wav, dur, part("react"), ev)])
            return np.array(r, np.float32)
        except media.Cancelled:
            raise
        except Exception as e:  # model indisponibil (fără internet): continuăm fără el
            log.warning("detecția reacțiilor nu e disponibilă: %s", e)
            return None
        finally:
            part("react")(1)

    def visual():
        def make():
            m, c = signals.visual(src, dur, part("visual"), ev)
            return dict(m=[round(float(x), 2) for x in m], c=c)
        r = _cached(d / "visual.json", make)
        part("visual")(1)
        return np.array(r["m"], np.float32), r["c"]

    with ThreadPoolExecutor(3) as ex:
        fw, fr, fv = ex.submit(words), ex.submit(react), ex.submit(visual)
        try:
            w, r, (m, c) = fw.result(), fr.result(), fv.result()
        except BaseException:
            ev.set()  # oprim și celelalte etape
            raise
    db = signals.loudness(wav, dur) if info["has_audio"] else np.full(signals.grid(dur), -60, np.float32)
    with store.edit(pid) as q:
        q.source.transcript = w["kind"] if w["words"] else "none"
        q.source.language = w["lang"] or q.source.language
    (d / "words.json").write_text(json.dumps(w), "utf-8")
    return w["words"], w["lang"], r, db, m, c


def find_clips(pid, d: Path, info, words, lang, react, db, motion, cuts, prog, ev) -> None:
    prog("find", 0)
    p = store.get(pid)
    r = p.recipe
    dur = info["duration"]
    meta = json.loads((d / "meta.json").read_text("utf-8")) if (d / "meta.json").exists() else {}
    notes: list[str] = []
    talk = sum(w[1] - w[0] for w in words) > .18 * dur
    en = signals.energy(db, react, motion, talk)
    f = Finder(words, dur, en, react, signals.heat(meta.get("heatmap") or [], dur), cuts, r.find, meta.get("chapters"))
    cands = f.score(f.candidates())
    prog("find", .3)
    use_ai = r.find.use_llm and llm.enabled() and f.talk
    want = r.find.count if r.find.count_mode == "fixed" else max(4, min(20, round((f.hi - f.lo) / 90)))
    if use_ai:
        try:
            ai = f.score(llm.propose(f, p.source.title, want))
            for c in ai:
                llm.blend(c)
            if ai:
                for c in cands:
                    c.score *= .88  # restul rămân ca rezervă dacă AI-ul propune prea puține
                cands += ai
        except llm.LLMError as e:
            notes.append(f"{e} Am folosit doar algoritmul local.")
    if ev.is_set():
        raise media.Cancelled()
    chosen = f.select(cands)
    curve = f.curve(cands)
    (d / "curve.json").write_text(json.dumps(dict(
        curve=curve, energy=_down(en, len(curve)), heat=_down(f.heat, len(curve)) if f.heat is not None else None)))
    prog("find", 1)

    # 4. texte, transcriere fină și randare, clip cu clip: cel mai bun e gata primul
    copy = {}
    if chosen and use_ai and not notes:
        try:
            copy = llm.write_copy([(i, " ".join(w[2] for w in words if c.start - .05 <= (w[0] + w[1]) / 2 <= c.end + .05))
                                   for i, c in enumerate(chosen)], p.source.title)
        except llm.LLMError as e:
            notes.append(f"{e} Titlurile sunt generate local.")
    if not chosen:
        notes.append("Niciun moment nu trece de filtrele alese. Scade scorul minim sau lungimea minimă, ori lărgește intervalul."
                     if dur > r.find.min_len else "Videoul este mai scurt decât lungimea minimă aleasă pentru clipuri.")
    elif r.find.count_mode == "fixed" and len(chosen) < r.find.count:
        notes.append(f"Am găsit {len(chosen)} din {r.find.count} clipuri: în video nu încap mai multe fără să se suprapună.")
    with store.edit(pid) as q:
        old = [c.id for c in q.clips if not c.manual]
        q.clips = [c for c in q.clips if c.manual]
    for cid in old:
        for x in (d / "clips" / f"{cid}.mp4", d / "clips" / f"{cid}.srt", d / f"thumb_{cid}.jpg"):
            x.unlink(missing_ok=True)
    exact = store.get(pid).source.transcript == "whisper" and len(set(transcribe.model_names(lang))) == 1
    for n, cand in enumerate(chosen):
        if ev.is_set():
            raise media.Cancelled()
        prog("polish", n / len(chosen))
        c = _clip(f, cand, d, lang, words, exact, notes)
        if x := copy.get(n):
            c.title, c.description = x.title.strip()[:120], x.description.strip()
            c.hashtags = [h.lstrip("#").replace(" ", "") for h in x.hashtags][:10]
        try:
            media.thumbnail(d / p.source.file, c.start + min(1.5, (c.end - c.start) / 3), d / f"thumb_{c.id}.jpg")
        except media.MediaError:
            pass
        if ev.is_set():
            raise media.Cancelled()
        with store.edit(pid) as q:
            q.clips.append(c)
        if r.auto_render:
            queue_render(pid, [c.id])
    with store.edit(pid) as q:
        q.notes, q.status, q.stage, q.progress = notes, "ready", "ready", 1


def _down(x: np.ndarray, n: int) -> list[float]:
    idx = np.linspace(0, len(x), n + 1).astype(int)
    v = [float(x[a:max(a + 1, b)].max()) for a, b in zip(idx, idx[1:])]
    return [round(z, 3) for z in v]


def _refine(d: Path, start: float, end: float, lang: str, notes: list[str]) -> list[list] | None:
    try:
        return transcribe.refine(d / "audio.wav", start, end, lang)
    except Exception as e:
        log.warning("transcriere fină: %s", e)
        msg = "Modelul de transcriere precisă nu a putut fi încărcat, așa că subtitrările folosesc varianta rapidă."
        if msg not in notes:
            notes.append(msg)
        return None


def _clip(f: Finder, c: Cand, d: Path, lang: str, words, exact: bool, notes) -> Clip:
    s, e = f.pad(c.start, c.end)
    w = [x for x in words if s - .05 <= (x[0] + x[1]) / 2 <= e + .05]
    refined = exact
    if w and not exact:
        better = _refine(d, s, e, lang, notes)
        if better and len(better) >= .5 * len(w):
            w, refined = better, True
            s, e = round(max(0, min(s, w[0][0] - .1)), 3), round(min(f.duration, max(e, w[-1][1] + .15)), 3)
    s, e = f.settle(d / "audio.wav", s, e, w)
    ai = bool(c.ai)
    return Clip(start=s, end=e, score=int(c.score), parts={k: calibrate(v) for k, v in c.parts.items()}, reasons=c.reasons,
                title=make_title(w), hashtags=make_tags(w, f.genre) if w else [],
                words=[Word(s=a, e=b, t=t) for a, b, t in w], refined=refined, ai=ai)


def clip_words(pid: str, start: float, end: float) -> tuple[list[Word], bool]:
    """Cuvintele pentru un interval nou (clip manual sau capete mutate)."""
    d = store.folder(pid)
    f = d / "words.json"
    if not f.exists():
        return [], False
    data = json.loads(f.read_text("utf-8"))
    if not data["words"]:
        return [], False
    better = _refine(d, start, end, data["lang"], [])
    if better is not None:
        return [Word(s=a, e=b, t=t) for a, b, t in better], True
    return [Word(s=a, e=b, t=t) for a, b, t in data["words"] if start <= (a + b) / 2 <= end], False


# -- randare -----------------------------------------------------------------


def genre_of(p: Project) -> str:
    g = p.recipe.find.genre
    return g if g != "auto" else ("talk" if p.source.transcript in ("captions", "whisper") else "gaming")


def queue_render(pid: str, ids: list[str]) -> None:
    ev = _event(pid)
    if ev.is_set():
        ev = _event(pid, fresh=True)
    todo = []
    with store.edit(pid) as p:
        for c in p.clips:
            if c.id in ids and c.render.status not in ("queued", "running"):
                c.render.status, c.render.progress, c.render.error = "queued", 0, ""
                todo.append(c.id)
                _runs[c.id] = ev
    for cid in todo:
        _renders.submit(_render, pid, cid, ev)


def _set(pid: str, cid: str, save=True, **kw) -> None:
    try:
        with store.edit(pid, save=save, kind="clip") as p:
            for c in p.clips:
                if c.id == cid:
                    for k, v in kw.items():
                        setattr(c.render, k, v)
    except KeyError:
        pass


def _render(pid: str, cid: str, ev: threading.Event) -> None:
    try:
        if ev.is_set():
            raise media.Cancelled()
        with store.edit(pid, kind="clip") as p:
            c = next((x for x in p.clips if x.id == cid), None)
            if not c:
                return
            c.dirty = False  # ce se modifică de acum înainte cere o nouă randare
            c.render.status = "running"
            p, c = p.model_copy(deep=True), c.model_copy(deep=True)
        last = [0.0]

        def progress(x):
            if time.time() - last[0] > .4:
                last[0] = time.time()
                _set(pid, cid, save=False, progress=round(x, 3))
        res = render(store.folder(pid), p.source, c, c.recipe(p.recipe), genre_of(p), progress, ev)
        try:
            media.thumbnail(store.folder(pid) / "clips" / res["file"], min(1.2, res["duration"] / 3),
                            store.folder(pid) / f"thumb_{cid}.jpg")
        except media.MediaError:
            pass
        _set(pid, cid, status="done", progress=1, error="", **res)
    except media.Cancelled:
        if _runs.get(cid) is ev:
            _set(pid, cid, status="none", progress=0)
    except KeyError:
        pass
    except media.MediaError as e:
        _set(pid, cid, status="error", error=str(e))
    except Exception as e:
        log.exception("randare %s/%s", pid, cid)
        _set(pid, cid, status="error", error=f"Eroare neașteptată: {type(e).__name__}: {str(e)[:200]}")
