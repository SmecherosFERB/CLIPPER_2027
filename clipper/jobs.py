"""Cozile de lucru: o analiză pe rând, mai multe randări în paralel. Fiecare etapă e salvată și refolosită."""
from __future__ import annotations

import logging
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from . import download, llm, media, signals, store, transcribe
from .config import load_settings
from .finder import Cand, Finder, calibrate, make_tags, make_title
from .models import Clip, Project, Word
from .render import render
from .safe import FULL, GB, explain, give_back, memory, need_disk, read_json, tight, write_json

log = logging.getLogger("clipper")
_analysis = ThreadPoolExecutor(1, "analysis")
_renders = ThreadPoolExecutor(load_settings().render_workers, "render")
_cancel: dict[str, threading.Event] = {}
_runs: dict[str, threading.Event] = {}  # ultima analiză pornită / ultima randare cerută: doar ea are voie să scrie „oprit”
_guard = threading.Lock()
_alone = threading.Lock()  # a doua încercare a unei randări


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


def _submit(pid: str, cid: str, ev: threading.Event) -> None:
    for _ in range(3):
        try:
            _renders.submit(_render, pid, cid, ev).add_done_callback(lambda _: _cool())
            return
        except RuntimeError:  # coada tocmai a fost schimbată din Setări
            time.sleep(.05)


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


_closing = False


def shutdown() -> None:
    """Oprire cerută (actualizare, repornire): ce e în lucru rămâne notat „la rând” și continuă la pornire."""
    global _closing
    _closing = True
    if _rest:
        _rest.cancel()
    for p in store.all_projects():
        if p.tries:
            try:
                with store.edit(p.id) as q:
                    q.tries = 0  # nu a căzut nimic
            except (KeyError, OSError):
                pass
        cancel(p.id)
        cancel_preview(p.id)


def resume(todo: list[str], renders: list[tuple[str, list[str]]]) -> None:
    """După o repornire (actualizare, curent, memorie) lucrul continuă de unde a rămas, fără să apese nimeni nimic."""
    global _closing
    _closing = False
    for pid, ids in [*((x, None) for x in todo), *renders]:
        try:
            log.info("reiau %s din %s", f"{len(ids)} randări" if ids else "analiza", pid)
            if ids:
                queue_render(pid, ids)
            else:
                start(pid, again=True)
        except (OSError, KeyError) as e:  # disc plin: aplicația tot trebuie să pornească, ca omul să poată face loc
            log.warning("nu pot relua %s: %s", pid, e)
            if ids is None:
                _finish(pid, "error", explain(e))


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


def start(pid: str, again: bool = False) -> None:
    ev = _runs[pid] = _event(pid, fresh=True)
    with store.edit(pid) as p:
        p.status, p.stage, p.progress, p.error, p.notes = "queued", "queued", 0, "", []
        if not again:
            p.tries = 0
    _analysis.submit(_run, pid, ev).add_done_callback(lambda _: _cool())


def _run(pid: str, ev: threading.Event) -> None:
    try:
        if ev.is_set():
            raise media.Cancelled()
        with store.edit(pid) as p:
            p.status = "running"
        t = time.time()
        transcribe.fresh()
        analyze(pid, ev)
        log.info("analiză %s gata în %.1fs", pid, time.time() - t)
    except media.Cancelled:
        if _runs.get(pid) is ev:  # altfel a fost deja repornit
            _finish(pid, "cancelled")
    except Exception as e:
        if not _exists(pid):
            return  # șters în timpul lucrului: orice eroare vine de la folderul dispărut
        if ev.is_set():
            if _runs.get(pid) is ev:
                _finish(pid, "cancelled")
            return
        if isinstance(e, media.MediaError):
            return _finish(pid, "error", str(e))
        log.error("analiză %s: %s", pid, e, exc_info=explain(e) != FULL)
        _finish(pid, "error", explain(e))


def _exists(pid: str, cid: str = "") -> bool:
    try:
        p = store.get(pid)
        return not cid or any(c.id == cid for c in p.clips)
    except KeyError:
        return False


def _finish(pid: str, status: str, error: str = "") -> None:
    if _closing and status == "cancelled":
        return
    for save in (True, False):  # cu discul plin nu putem scrie, dar omul trebuie să vadă ce s-a întâmplat
        try:
            with store.edit(pid, save=save) as p:
                p.status, p.error = status, error
            return
        except KeyError:
            return
        except OSError as e:
            log.warning("nu pot salva starea proiectului %s: %s", pid, e)


def _cached(path: Path, make, kind: type = dict, keys: set[str] = frozenset()):
    """Rezultatul salvat, dacă e întreg; altfel îl calculează din nou."""
    d = read_json(path)
    if type(d) is kind and d and (kind is not dict or keys <= d.keys()):
        return d
    d = make()
    write_json(path, d)
    return d


def _good(d) -> bool:
    """O transcriere salvată care chiar arată a transcriere."""
    return (isinstance(d, dict) and isinstance(d.get("lang"), str) and isinstance(d.get("words"), list)
            and all(isinstance(w, list) and len(w) == 3 and isinstance(w[2], str) and all(isinstance(x, (int, float)) for x in w[:2]) for w in d["words"]))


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
    if info["has_audio"] and not media.wav_ok(wav):
        need_disk(d, int(info["duration"] * 32000) + 50 * 2**20, "sunetul videoului")
        try:
            media.extract_wav(src, wav, ev)
        except media.MediaError as e:
            if explain(e) == FULL or str(e) == FULL:
                raise
            log.warning("sunetul din %s nu poate fi citit: %s", pid, e)
        if not media.wav_ok(wav):  # pistă de sunet goală sau stricată: videoul merge mai departe ca unul fără sunet
            wav.unlink(missing_ok=True)
            info["has_audio"] = False
            with store.edit(pid) as q:
                q.source.has_audio = False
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
        while tight(1.2) and any(p.status == "running" for p in store.all_projects()):  # analiza are întâietate la memorie
            if ev.wait(2):
                raise media.Cancelled()
        media.make_preview(src, d / "preview.mp4", ev)
        with store.edit(pid) as q:
            q.source.preview = "preview.mp4"
    except KeyError:
        pass  # șters între timp
    except Exception as e:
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
        c = read_json(cap)
        if _good(c) and c["words"]:
            if want in ("auto", c["lang"]):
                part("words")(1)
                return dict(lang=c["lang"], words=c["words"], kind="captions")

        def make():
            lang, w = transcribe.full(wav, dur, want, part("words"), ev, d / "words.part.json")
            return dict(lang=lang, words=w, kind="whisper")
        r = _cached(d / f"words_{want}_{st.speech_quality}{vocab}.json", make, keys={"lang", "words", "kind"})
        if not _good(r):  # fișier salvat, dar cu alt conținut decât ne așteptăm
            r = make()
        part("words")(1)
        return r

    def react():
        if not info["has_audio"]:
            return None
        try:
            r = _cached(d / "react.json", lambda: [round(float(x), 3) for x in signals.reactions(wav, dur, part("react"), ev)], list)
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
        r = _cached(d / "visual.json", make, keys={"m", "c"})
        part("visual")(1)
        return np.array(r["m"], np.float32), r["c"]

    # cu memorie puțină, pe rând: transcrierea la urmă, când celelalte au terminat
    ours = False
    try:
        with ThreadPoolExecutor(1 if tight(2) else 3) as ex:
            fv, fr, fw = ex.submit(visual), ex.submit(react), ex.submit(words)
            try:
                w, r, (m, c) = fw.result(), fr.result(), fv.result()
            except BaseException:
                ours = not ev.is_set()
                ev.set()  # oprim și celelalte etape
                raise
    except BaseException:
        if ours:
            ev.clear()  # s-au oprit toate; nu omul a anulat, deci eroarea trebuie să ajungă la el
        raise
    db = signals.loudness(wav, dur) if info["has_audio"] else np.full(signals.grid(dur), -60, np.float32)
    with store.edit(pid) as q:
        q.source.transcript = w["kind"] if w["words"] else "none"
        q.source.language = w["lang"] or q.source.language
    write_json(d / "words.json", w)
    (d / "words.part.json").unlink(missing_ok=True)
    return w["words"], w["lang"], r, db, m, c


def _wait_for(ev: threading.Event, fn, *args):
    """O cerere pe internet poate dura minute întregi; butonul Oprește nu are de ce să o aștepte."""
    box: dict = {}

    def go():
        try:
            box["ok"] = fn(*args)
        except BaseException as e:
            box["err"] = e
    t = threading.Thread(target=go, name="ai", daemon=True)
    t.start()
    while t.is_alive():
        if ev.is_set():
            raise media.Cancelled()
        t.join(.3)
    if "err" in box:
        raise box["err"]
    return box["ok"]


def find_clips(pid, d: Path, info, words, lang, react, db, motion, cuts, prog, ev) -> None:
    prog("find", 0)
    p = store.get(pid)
    r = p.recipe
    dur = info["duration"]
    meta = read_json(d / "meta.json", {})
    meta = meta if isinstance(meta, dict) else {}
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
            ai = f.score(_wait_for(ev, llm.propose, f, p.source.title, want))
            for c in ai:
                llm.blend(c)
            if ai:
                for c in cands:
                    c.score *= .88  # restul rămân ca rezervă dacă AI-ul propune prea puține
                cands += ai
        except media.Cancelled:
            raise
        except Exception as e:
            if not isinstance(e, llm.LLMError):
                log.exception("propunerile AI")
                e = "Propunerile AI nu au putut fi folosite."
            notes.append(f"{e} Am folosit doar algoritmul local.")
    if ev.is_set():
        raise media.Cancelled()
    chosen = f.select(cands)
    curve = f.curve(cands)
    write_json(d / "curve.json", dict(
        curve=curve, energy=_down(en, len(curve)), heat=_down(f.heat, len(curve)) if f.heat is not None else None))
    prog("find", 1)

    # 4. texte, transcriere fină și randare, clip cu clip: cel mai bun e gata primul
    copy = {}
    if chosen and use_ai and not notes:
        try:
            copy = _wait_for(ev, llm.write_copy, [(i, " ".join(w[2] for w in words if c.start - .05 <= (w[0] + w[1]) / 2 <= c.end + .05))
                                   for i, c in enumerate(chosen)], p.source.title)
        except media.Cancelled:
            raise
        except Exception as e:
            if not isinstance(e, llm.LLMError):
                log.exception("titlurile AI")
                e = "Titlurile AI nu au putut fi folosite."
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
    if transcribe.lowered:
        notes.append("Memoria liberă nu a ajuns pentru modelul de transcriere ales, așa că am folosit unul mai mic. Subtitrările pot avea mai multe greșeli.")
    with store.edit(pid) as q:
        q.notes, q.status, q.stage, q.progress = notes, "ready", "ready", 1
        q.tries = 0


def _down(x: np.ndarray, n: int) -> list[float]:
    idx = np.linspace(0, len(x), n + 1).astype(int)
    v = [float(x[a:max(a + 1, b)].max()) for a, b in zip(idx, idx[1:])]
    return [round(z, 3) for z in v]


def _refine(d: Path, start: float, end: float, lang: str, notes: list[str]) -> list[list] | None:
    _cool()
    try:
        return transcribe.refine(d / "audio.wav", start, end, lang, stop=lambda: _closing)
    except media.Cancelled:
        return None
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


WAIT = 4.0  # cât stă pagina după transcrierea precisă a unei bucăți noi; apoi primește textul rapid
_texts = ThreadPoolExecutor(1, "text")
_later: dict[tuple[str, str], list[tuple[float, float]]] = {}


def _mid(w: Word) -> float:
    return (w.s + w.e) / 2


def _rough(d: Path, start: float, end: float) -> tuple[list[Word], str] | None:
    data = read_json(d / "words.json")
    if not _good(data) or not data["words"]:
        return None
    return [Word(s=a, e=b, t=t) for a, b, t in data["words"] if start <= (a + b) / 2 <= end], data["lang"]


def clip_words(pid: str, start: float, end: float, wait: bool = True) -> tuple[list[Word], bool]:
    """Cuvintele pentru un interval nou (clip manual sau capete mutate). Dacă nu sunt cele precise, le aduce refine_later."""
    d = store.folder(pid)
    got = _rough(d, start, end)
    if not got:
        return [], False
    task = _texts.submit(_refine, d, start, end, got[1], [])
    try:
        better = task.result(timeout=WAIT if wait and end - start <= 60 else 0)
    except TimeoutError:
        task.cancel()
        better = None
    if better is not None:
        return [Word(s=a, e=b, t=t) for a, b, t in better], True
    return got[0], False


def refine_later(pid: str, cid: str, start: float, end: float) -> None:
    """Transcrierea precisă a unei bucăți dintr-un clip, în fundal. Ce a corectat omul între timp rămâne al lui."""
    with _guard:
        waiting = _later.setdefault((pid, cid), [])
        waiting.append((start, end))
        if len(waiting) > 1:
            return  # e deja la rând
    _texts.submit(_do_later, pid, cid).add_done_callback(lambda _: _cool())


def _do_later(pid: str, cid: str) -> None:
    while True:
        with _guard:
            parts = _later.get((pid, cid)) or []
            if not parts or _closing:
                _later.pop((pid, cid), None)
                return
            start, end = parts[-1]  # cea mai nouă întâi
        try:
            _precise(pid, cid, start, end)
        except (KeyError, StopIteration):
            pass  # șters între timp
        except Exception:
            log.exception("transcrierea precisă a clipului %s", cid)
        with _guard:
            parts.remove((start, end))


def _precise(pid: str, cid: str, start: float, end: float) -> None:
    c = next(x for x in store.get(pid).clips if x.id == cid)
    a, b = max(start, c.start), min(end, c.end)  # capetele s-au putut muta din nou
    got = _rough(store.folder(pid), start, end)
    if b - a < .15 or not got:
        return
    old = [w for w in c.words if w in got[0] and a <= _mid(w) <= b]
    # un cuvânt străin înăuntru = corectat de om sau deja precis; la margini poate fi cel dinainte, care trece puțin peste
    theirs = lambda q: [w for w in q.words if w not in old and a + .3 < _mid(w) < b - .3]
    if not old or theirs(c):
        return
    better = _refine(store.folder(pid), a, b, got[1], [])
    if not better or len(better) < .5 * len(old):
        return
    with store.edit(pid) as p:
        q = next(x for x in p.clips if x.id == cid)
        if any(w not in q.words for w in old) or theirs(q) or q.start > a + .01 or q.end < b - .01:
            return
        rest = [w for w in q.words if w not in old]
        new = [w for w in (Word(s=x, e=y, t=t) for x, y, t in better) if a <= _mid(w) <= b and not any(k.s < _mid(w) < k.e for k in rest)]
        q.words = sorted(rest + new, key=lambda w: w.s)
        q.refined = q.refined or not rest
        q.rev += 1
        q.dirty = q.dirty or q.render.status != "none"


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
        _submit(pid, cid, ev)


def _set(pid: str, cid: str, save=True, **kw) -> None:
    for keep in dict.fromkeys((save, False)):
        try:
            with store.edit(pid, save=keep, kind="clip") as p:
                for c in p.clips:
                    if c.id == cid:
                        for k, v in kw.items():
                            setattr(c.render, k, v)
                if save and p.tries and p.status == "ready" and not any(c.render.status in ("queued", "running") for c in p.clips):
                    p.tries = 0
            return
        except KeyError:
            return
        except OSError as e:
            log.warning("nu pot salva starea clipului %s: %s", cid, e)


_going = 0
_rest: threading.Timer | None = None


def _cool() -> None:
    """După fiecare treabă dăm înapoi memoria rămasă liberă; la zece minute după ultima, și modelele (până la câțiva GB)."""
    global _rest
    give_back()

    def go():
        if any(p.status in ("queued", "running") or any(c.render.status in ("queued", "running") for c in p.clips) for p in store.all_projects()):
            return  # se cheamă din nou la sfârșitul lucrului de acum
        transcribe.release()
        signals._yamnet.cache_clear()
        give_back()
    with _guard:
        if _rest:
            _rest.cancel()
        _rest = threading.Timer(600, go)
        _rest.daemon = True
        _rest.start()


def _make_room(need: float) -> None:
    """Randarea nu folosește modelele de transcriere: cu memorie puțină le scoatem și se încarcă din nou la nevoie."""
    if tight(need):
        transcribe.release()
        signals._yamnet.cache_clear()
        give_back()



@contextmanager
def _room(ev: threading.Event):
    """Pornește o randare abia când are memorie. Dacă nu mai rulează alta, pornește oricum: mai mult nu se eliberează."""
    global _going
    while True:
        with _guard:
            m = memory()
            if not _going or not m or m[0] > .8 * GB:
                _going += 1
                break
        if ev.wait(1):
            raise media.Cancelled()
    try:
        yield
    finally:
        with _guard:
            _going -= 1


def _render(pid: str, cid: str, ev: threading.Event) -> None:
    try:
        _make_room(1)
        with _room(ev):
            _render_one(pid, cid, ev)
    except media.Cancelled:
        if _runs.get(cid) is ev and not _closing:
            _set(pid, cid, status="none", progress=0)


def _render_one(pid: str, cid: str, ev: threading.Event) -> None:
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
        try:
            res = render(store.folder(pid), p.source, c, c.recipe(p.recipe), genre_of(p), progress, ev)
        except media.Cancelled:
            raise
        except Exception as e:
            if explain(e) == FULL or str(e) == FULL or ev.is_set() or not _exists(pid, cid):
                raise
            # multe eșecuri sunt trecătoare (memorie, placă video ocupată): încă o dată, singură și doar pe procesor
            log.warning("randare %s/%s, reîncerc: %s", pid, cid, e, exc_info=not isinstance(e, media.MediaError))
            with _alone:
                if ev.is_set():
                    raise media.Cancelled()
                _make_room(2)
                res = render(store.folder(pid), p.source, c, c.recipe(p.recipe), genre_of(p), progress, ev, plain=True)
        try:
            media.thumbnail(store.folder(pid) / "clips" / res["file"], min(1.2, res["duration"] / 3),
                            store.folder(pid) / f"thumb_{cid}.jpg")
        except media.MediaError:
            pass
        _set(pid, cid, status="done", progress=1, error="", **res)
    except media.Cancelled:
        if _runs.get(cid) is ev and not _closing:
            _set(pid, cid, status="none", progress=0)
    except Exception as e:
        if not _exists(pid, cid):
            return  # șters în timpul lucrului
        if ev.is_set():
            if _runs.get(cid) is ev and not _closing:
                _set(pid, cid, status="none", progress=0)
            return
        if isinstance(e, media.MediaError):
            return _set(pid, cid, status="error", error=str(e))
        log.error("randare %s/%s: %s", pid, cid, e, exc_info=explain(e) != FULL)
        _set(pid, cid, status="error", error=explain(e))
