"""Work queues: one analysis at a time, several renders in parallel. Every stage is saved and reused."""
from __future__ import annotations

import functools
import logging
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from . import annotate, brain, crowd, download, llm, media, parts, signals, soundwave, store, transcribe, translate
from .config import load_settings
from .finder import Cand, Finder, calibrate, make_tags, make_title
from .models import Clip, Project, Word
from .render import render, timeline
from .safe import FULL, GB, explain, give_back, memory, need_disk, read_json, tight, write_json

log = logging.getLogger("clipper")
_analysis = ThreadPoolExecutor(1, "analysis")
_renders = ThreadPoolExecutor(load_settings().render_workers, "render")
_cancel: dict[str, threading.Event] = {}
_runs: dict[str, threading.Event] = {}  # last analysis started / last render requested: only that one may write "stopped"
_guard = threading.Lock()
_alone = threading.Lock()  # second attempt of a render


def _event(pid: str, fresh: bool = False) -> threading.Event:
    with _guard:
        if fresh or pid not in _cancel:
            _cancel[pid] = threading.Event()
        return _cancel[pid]


def resize(n: int) -> None:
    """Changes how many renders run in parallel; whatever is already queued finishes in the old queue."""
    global _renders
    if n != _renders._max_workers:
        old, _renders = _renders, ThreadPoolExecutor(n, "render")
        old.shutdown(wait=False)


def _submit(pid: str, cid: str, ev: threading.Event) -> None:
    for _ in range(3):
        try:
            _renders.submit(_render, pid, cid, ev).add_done_callback(lambda _: cool())
            return
        except RuntimeError:  # the queue was just changed from Settings
            time.sleep(.05)


def cancel(pid: str) -> None:
    _event(pid).set()


# The browser copy has its own queue and stop: stopping renders must not leave the editor without a picture.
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
    """Requested stop (update, restart): work in progress stays marked "queued" and continues at startup."""
    global _closing
    _closing = True
    if _rest:
        _rest.cancel()
    for p in store.all_projects():
        if p.tries:
            try:
                with store.edit(p.id) as q:
                    q.tries = 0  # nothing crashed
            except (KeyError, OSError):
                pass
        cancel(p.id)
        cancel_preview(p.id)


def resume(todo: list[str], renders: list[tuple[str, list[str]]]) -> None:
    """After a restart (update, power cut, memory) work continues where it left off, without anyone pressing anything."""
    global _closing
    _closing = False
    for pid, ids in [*((x, None) for x in todo), *renders]:
        try:
            log.info("resuming %s of %s", f"{len(ids)} renders" if ids else "the analysis", pid)
            if ids:
                queue_render(pid, ids)
            else:
                start(pid, again=True)
        except (OSError, KeyError) as e:  # disk full: the app must still start, so that space can be freed
            log.warning("cannot resume %s: %s", pid, e)
            if ids is None:
                _finish(pid, "error", explain(e))


def tidy(now: float) -> list[str]:
    """Deletes the videos nobody touched for the number of days chosen in Settings."""
    days = load_settings().keep_days
    gone = []
    for p in store.all_projects() if days else []:
        if store.working(p):
            continue
        try:
            last = max(p.created, (store.folder(p.id) / "project.json").stat().st_mtime)
        except OSError:
            continue
        if now - last > days * 86400:
            log.info("deleting %s, untouched for %s days", p.id, days)
            cancel(p.id)
            cancel_preview(p.id)
            store.delete(p.id)
            gone.append(p.id)
    return gone


def resume_previews() -> None:
    for p in store.all_projects():
        if p.source.file and p.source.duration and not p.source.preview:
            ensure_preview(p.id)


# -- analysis ----------------------------------------------------------------

STAGES = {"download": (0, .30), "prepare": (.30, .36), "listen": (.36, .80), "find": (.80, .90), "polish": (.90, 1.0)}


class Progress:
    """Maps stage progress to 0..1 and limits the number of messages."""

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
    _analysis.submit(_run, pid, ev).add_done_callback(lambda _: cool())


def _run(pid: str, ev: threading.Event) -> None:
    try:
        if ev.is_set():
            raise media.Cancelled()
        with store.edit(pid) as p:
            p.status = "running"
        t = time.time()
        transcribe.fresh()
        analyze(pid, ev)
        log.info("analysis %s done in %.1fs", pid, time.time() - t)
    except media.Cancelled:
        if _runs.get(pid) is ev:  # otherwise it has already been restarted
            _finish(pid, "cancelled")
    except Exception as e:
        if not _exists(pid):
            return  # deleted while working: any error comes from the missing folder
        if ev.is_set():
            if _runs.get(pid) is ev:
                _finish(pid, "cancelled")
            return
        if isinstance(e, media.MediaError):
            return _finish(pid, "error", str(e))
        log.error("analysis %s: %s", pid, e, exc_info=explain(e) != FULL)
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
    for save in (True, False):  # with a full disk we cannot write, but the user must see what happened
        try:
            with store.edit(pid, save=save) as p:
                p.status, p.error = status, error
            return
        except KeyError:
            return
        except OSError as e:
            log.warning("cannot save the state of project %s: %s", pid, e)


def _cached(path: Path, make, kind: type = dict, keys: set[str] = frozenset()):
    """The saved result if it is intact; otherwise computes it again."""
    d = read_json(path)
    if type(d) is kind and d and (kind is not dict or keys <= d.keys()):
        return d
    d = make()
    write_json(path, d)
    return d


def _good(d) -> bool:
    """A saved transcript that really looks like a transcript."""
    return (isinstance(d, dict) and isinstance(d.get("lang"), str) and isinstance(d.get("words"), list)
            and all(isinstance(w, list) and len(w) == 3 and isinstance(w[2], str) and all(isinstance(x, (int, float)) for x in w[:2]) for w in d["words"]))


def analyze(pid: str, ev: threading.Event) -> None:
    prog = Progress(pid)
    d = store.folder(pid)
    p = store.get(pid)

    # 1. source
    if not p.source.file or not (d / p.source.file).exists():
        prog("download", 0)
        meta = download.fetch(p.source.url, d, lambda x: prog("download", x), ev)
        with store.edit(pid) as q:
            q.source.file = meta["file"]
            if q.source.title in ("", q.source.url):  # a name chosen by the user stays
                q.source.title = meta["title"] or q.source.title
            q.source.channel, q.source.language = meta["channel"], meta["language"]
            q.source.heatmap = bool(meta["heatmap"])
            q.source.light = bool(meta["full"])
    prog("prepare", 0)
    p = store.get(pid)
    src = d / p.source.file
    info = media.probe(src, sound=True)
    if not info["width"]:
        src, info = _dress(pid, d, src, info, ev)
    with store.edit(pid) as q:
        for k in ("duration", "width", "height", "fps", "has_audio", "hdr"):
            setattr(q.source, k, info[k])
        if q.source.light and len(full := (read_json(d / "meta.json", {}) or {}).get("full") or []) == 3:
            q.source.width, q.source.height, q.source.fps = full  # what the clips will have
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
        need_disk(d, int(info["duration"] * 32000) + 50 * 2**20, "the audio of the video")
        try:
            media.extract_wav(src, wav, ev)
        except media.MediaError as e:
            if explain(e) == FULL or str(e) == FULL:
                raise
            log.warning("the audio of %s cannot be read: %s", pid, e)
        if not media.wav_ok(wav):  # empty or damaged audio track: the video carries on as one without sound
            wav.unlink(missing_ok=True)
            info["has_audio"] = False
            with store.edit(pid) as q:
                q.source.has_audio = False
    if not p.source.preview:
        ensure_preview(pid)
    prog("prepare", 1)

    # 2. signals: transcript, audio and image, in parallel
    words, lang, react, db, motion, cuts = _listen(pid, p, d, src, wav, info, prog, ev)
    if ev.is_set():
        raise media.Cancelled()

    # 3. choosing the clips
    find_clips(pid, d, info, words, lang, react, db, motion, cuts, prog, ev)


def _dress(pid: str, d: Path, src: Path, info: dict, ev: threading.Event) -> tuple[Path, dict]:
    """A recording without a picture gets one, and its clips a sound wave."""
    p = store.get(pid)
    need_disk(d, int(info["duration"] * 80000) + 50 * 2**20, "the picture for this recording")
    dst = d / "recording.mp4"
    soundwave.dress(src, dst, p.source.title, p.recipe.frame.aspect, info["acodec"], info["duration"], ev)
    got = media.probe(dst)
    with store.edit(pid) as q:
        q.source.file, q.source.recording = dst.name, True
        q.recipe.brand.wave = True
    src.unlink(missing_ok=True)
    return dst, got


def _preview(pid: str, ev: threading.Event) -> None:
    try:
        d = store.folder(pid)
        src = d / store.get(pid).source.file
        if media.browser_ok(media.probe(src), src):
            return
        while tight(1.2) and any(p.status == "running" for p in store.all_projects()):  # the analysis has priority on memory
            if ev.wait(2):
                raise media.Cancelled()
        media.make_preview(src, d / "preview.mp4", ev)
        with store.edit(pid) as q:
            q.source.preview = "preview.mp4"
    except KeyError:
        pass  # deleted in the meantime
    except Exception as e:
        log.info("no preview copy for %s: %s", pid, e)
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
        use = _good(c) and c["words"] and want in ("detect", c["lang"])
        if use and want == "detect" and not c.get("sure"):  # captions can be of a dubbed voice, not of the one in the video
            heard = transcribe.detect(wav, dur)
            if use := heard == c["lang"]:
                write_json(cap, c | {"sure": True})
            else:
                log.info("captions in %s for a video in %s: not used", c["lang"], heard)
        if use:
            part("words")(1)
            return dict(lang=c["lang"], words=c["words"], kind="captions")

        def make():
            lang, w = transcribe.full(wav, dur, want, part("words"), ev, d / "words.part.json")
            other = ""
            if want != "detect" and w and not ev.is_set():
                try:
                    heard, sure = transcribe.hear(wav, dur)
                    other = heard if heard != want and sure > .8 else ""
                except Exception as e:  # only a hint for the user
                    log.info("the language could not be checked: %s", e)
            return dict(lang=lang, words=w, kind="whisper", other=other)
        name = "auto" if want == "detect" else want  # as the files were called before 1.4.1
        r = _cached(d / f"words_{name}_{st.speech_quality}{vocab}.json", make, keys={"lang", "words", "kind"})
        if not _good(r):  # saved file, but with different content than expected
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
        except Exception as e:  # model unavailable (no internet): continue without it
            log.warning("reaction detection is not available: %s", e)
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

    # with little memory, one at a time: transcription last, once the others are done
    ours = False
    try:
        with ThreadPoolExecutor(1 if tight(2) else 3) as ex:
            fv, fr, fw = ex.submit(visual), ex.submit(react), ex.submit(words)
            try:
                w, r, (m, c) = fw.result(), fr.result(), fv.result()
            except BaseException:
                ours = not ev.is_set()
                ev.set()  # stop the other stages too
                raise
    except BaseException:
        if ours:
            ev.clear()  # all have stopped; the user did not cancel, so the error must reach them
        raise
    db = signals.loudness(wav, dur) if info["has_audio"] else np.full(signals.grid(dur), -60, np.float32)
    with store.edit(pid) as q:
        q.source.transcript = w["kind"] if w["words"] else "none"
        q.source.language = w["lang"] or q.source.language
    write_json(d / "words.json", w)
    (d / "words.part.json").unlink(missing_ok=True)
    return w["words"], w["lang"], r, db, m, c


def _wait_for(ev: threading.Event, fn, *args):
    """An internet request can take minutes; the Stop button has no reason to wait for it."""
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


def _language(code: str) -> str:
    return translate.LANGUAGES.get(code) or {"ar": "Arabic", "ru": "Russian", "uk": "Ukrainian", "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "hi": "Hindi", "el": "Greek", "bg": "Bulgarian"}.get(code, f"like another language ({code})")


def find_clips(pid, d: Path, info, words, lang, react, db, motion, cuts, prog, ev) -> None:
    prog("find", 0)
    p = store.get(pid)
    r = p.recipe
    dur = info["duration"]
    meta = read_json(d / "meta.json", {})
    meta = meta if isinstance(meta, dict) else {}
    notes: list[str] = []
    if other := (read_json(d / "words.json", {}) or {}).get("other"):
        notes.append(f"This video sounds {_language(other)}, but it was transcribed as {_language(lang)}. If that is wrong, press Search again and in Algorithm set Spoken language to Detect automatically.")
    talk = sum(w[1] - w[0] for w in words) > .18 * dur
    fans = crowd.settle(d)
    heat = crowd.together(signals.heat(meta.get("heatmap") or [], dur), crowd.liked(fans, dur))
    kind = "" if heat is None else "clips" if len(fans.get("clips") or []) >= 3 else "chat" if fans.get("chat") else ""
    live = r.find.genre == "stream" or (r.find.genre == "auto" and (bool(meta.get("live")) or bool(kind)))
    en = signals.excite(db, react) if live and talk else signals.energy(db, react, motion, talk)
    with store.edit(pid) as q:
        q.source.crowd, q.source.live = kind, live
    f = Finder(words, dur, en, react, heat, cuts, r.find, meta.get("chapters"), fans=fans.get("clips"), loved="chat" if kind else "replayed", live=live,
               embed=functools.partial(brain.meaning, progress=lambda x: prog("find", .25 * x), stop=ev.is_set))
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
                    c.score *= .88  # the rest stay in reserve in case the AI proposes too few
                cands += ai
        except media.Cancelled:
            raise
        except Exception as e:
            if not isinstance(e, llm.LLMError):
                log.exception("AI proposals")
                e = "The AI suggestions could not be used."
            notes.append(f"{e} Only the local algorithm was used.")
    if ev.is_set():
        raise media.Cancelled()
    chosen = f.select(cands)
    curve = f.curve(cands)
    write_json(d / "curve.json", dict(
        curve=curve, energy=_down(en, len(curve)), heat=_down(f.heat, len(curve)) if f.heat is not None else None))
    prog("find", 1)

    # 4. texts, fine transcription and rendering, clip by clip: the best one is ready first
    copy = {}
    if chosen and use_ai and not notes:
        try:
            copy = _wait_for(ev, llm.write_copy, [(i, " ".join(w[2] for w in words if c.start - .05 <= (w[0] + w[1]) / 2 <= c.end + .05))
                                   for i, c in enumerate(chosen)], p.source.title)
        except media.Cancelled:
            raise
        except Exception as e:
            if not isinstance(e, llm.LLMError):
                log.exception("AI titles")
                e = "The AI titles could not be used."
            notes.append(f"{e} Titles were generated locally.")
    if not chosen:
        notes.append("No moment passes the chosen filters. Lower the minimum score or the minimum length, or widen the range."
                     if dur > r.find.min_len else "The video is shorter than the minimum clip length you chose.")
    elif r.find.count_mode == "fixed" and len(chosen) < r.find.count:
        notes.append(f"Found {len(chosen)} of {r.find.count} clips: no more fit in the video without overlapping.")
    with store.edit(pid) as q:
        old = [c.id for c in q.clips if not c.manual]
        q.clips = [c for c in q.clips if c.manual]
    for cid in old:
        drop_files(d, cid)
    prog("polish", 0)
    try:  # who speaks, in all clips together: the same person gets the same number everywhere
        if words and (d / "audio.wav").exists():
            annotate.speakers(d, [[Word(s=a, e=b, t=t) for a, b, t in words if c.start - .2 <= (a + b) / 2 <= c.end + .2] for c in chosen], ev.is_set)
    except media.Cancelled:
        raise
    except Exception as e:
        log.warning("speaker recognition: not available: %s", e)
    exact = store.get(pid).source.transcript == "whisper" and len(set(transcribe.model_names(lang))) == 1
    with parts.Ahead(d, p.source, [(c.start, c.end) for c in chosen], ev):
        for n, cand in enumerate(chosen):
            if ev.is_set():
                raise media.Cancelled()
            prog("polish", n / len(chosen))
            c = _clip(f, cand, d, lang, words, exact, notes)
            annotate.annotate(d, c.words, ev.is_set)
            if x := copy.get(n):
                c.title, c.description = x.title.strip()[:120], x.description.strip()
                c.hashtags = [h.lstrip("#").replace(" ", "") for h in x.hashtags][:10]
            if note := _full_quality(d, p.source, c, ev):
                notes += [note] if note not in notes else []
            thumb(d, p.source, c)
            if ev.is_set():
                raise media.Cancelled()
            with store.edit(pid) as q:
                q.clips.append(c)
            if r.auto_render:
                queue_render(pid, [c.id])
    parts.prune(d, [(c.start, c.end) for c in store.get(pid).clips])
    if transcribe.lowered:
        notes.append("There was not enough free memory for the chosen transcription model, so a smaller one was used. Subtitles may contain more mistakes.")
    with store.edit(pid) as q:
        q.notes, q.status, q.stage, q.progress = notes, "ready", "ready", 1
        q.tries = 0


def thumb(d: Path, src, c: Clip) -> None:
    src = parts.pick(d, src, c.start, c.end)
    try:
        media.thumbnail(d / src.file, c.start - src.shift + min(1.5, (c.end - c.start) / 3), d / f"thumb_{c.id}.jpg")
    except media.MediaError:
        pass


def _full_quality(d: Path, src, c: Clip, ev: threading.Event) -> str:
    """Brings the clip in full quality, if the video came as a small copy. Returns what to tell the user if it cannot."""
    try:
        parts.bring(d, src, c.start, c.end, ev)
    except media.Cancelled:
        raise
    except Exception as e:
        log.warning("clip %s stays in low quality: %s", c.id, e)
        if explain(e) == FULL or str(e) == FULL:
            raise
        return "Some clips could not be downloaded in full quality, so they use the small copy of the video. Render them again later to retry."
    return ""


def _down(x: np.ndarray, n: int) -> list[float]:
    idx = np.linspace(0, len(x), n + 1).astype(int)
    v = [float(x[a:max(a + 1, b)].max()) for a, b in zip(idx, idx[1:])]
    return [round(z, 3) for z in v]


def _refine(d: Path, start: float, end: float, lang: str, notes: list[str]) -> list[list] | None:
    cool()
    try:
        return transcribe.refine(d / "audio.wav", start, end, lang, stop=lambda: _closing)
    except media.Cancelled:
        return None
    except Exception as e:
        log.warning("fine transcription: %s", e)
        msg = "The accurate transcription model could not be loaded, so the subtitles use the fast version."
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
    title = make_title(w, embed=brain.meaning if f.vec is not None else None)
    if len(title.split()) < 2:  # hardly a word is said: what viewers called it is better than nothing
        title = next(iter(crowd.names(d, s, e, 1)), title)
    return Clip(start=s, end=e, score=int(c.score), parts={k: calibrate(v) for k, v in c.parts.items()}, reasons=c.reasons,
                title=title, hashtags=make_tags(w, f.genre) if w or title else [],
                words=[Word(s=a, e=b, t=t) for a, b, t in w], refined=refined, ai=ai)


WAIT = 4.0  # how long the page waits for the precise transcription of a new piece; then it gets the fast text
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
    """Words for a new range (manual clip or moved edges). If they are not the precise ones, refine_later brings those."""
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
    """Precise transcription of a piece of a clip, in the background. Whatever the user corrected meanwhile stays theirs."""
    with _guard:
        waiting = _later.setdefault((pid, cid), [])
        waiting.append((start, end))
        if len(waiting) > 1:
            return  # already queued
    _texts.submit(_do_later, pid, cid).add_done_callback(lambda _: cool())


def _do_later(pid: str, cid: str) -> None:
    while True:
        with _guard:
            parts = _later.get((pid, cid)) or []
            if not parts or _closing:
                _later.pop((pid, cid), None)
                return
            start, end = parts[-1]  # newest first
        try:
            _precise(pid, cid, start, end)
        except (KeyError, StopIteration):
            pass  # deleted in the meantime
        except Exception:
            log.exception("precise transcription of clip %s", cid)
        with _guard:
            parts.remove((start, end))


def _precise(pid: str, cid: str, start: float, end: float) -> None:
    c = next(x for x in store.get(pid).clips if x.id == cid)
    a, b = max(start, c.start), min(end, c.end)  # the edges may have moved again
    got = _rough(store.folder(pid), start, end)
    if b - a < .15 or not got:
        return
    old = [w for w in c.words if w in got[0] and a <= _mid(w) <= b]
    # a foreign word inside = corrected by the user or already precise; at the edges it may be the previous one reaching over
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


def drop_files(d: Path, cid: str) -> None:
    """Everything made for a clip."""
    for f in [*(d / "clips").glob(f"{cid}*"), *(d / "cache").glob(f"{cid}*"), d / f"thumb_{cid}.jpg"]:
        f.unlink(missing_ok=True)


def wants_marks(r) -> bool:
    return r.captions.enabled and (r.captions.emoji or r.captions.by_speaker)


def mark(pid: str, cid: str) -> None:
    """Finds the speakers and the emoji for the words that do not have them yet (new text, projects from older versions)."""
    try:
        c = next(x for x in store.get(pid).clips if x.id == cid)
        words = [w.model_copy() for w in c.words]
        if all(w.sp >= 0 for w in words):
            return
        annotate.annotate(store.folder(pid), words, lambda: _closing)
        new = False
        with store.edit(pid) as p:
            q = next(x for x in p.clips if x.id == cid)
            for w in q.words:
                if w.sp < 0 and (x := next((x for x in words if x == w), None)) and (x.sp, x.em) != (w.sp, w.em):
                    w.sp, w.em = x.sp, w.em or x.em
                    new = True
            if new:  # otherwise the page would ask again, for nothing
                q.rev += 1
    except (KeyError, StopIteration, media.Cancelled):
        pass  # deleted in the meantime or closing


_marking: set[str] = set()


def mark_later(pid: str, cid: str) -> None:
    """The same, in the background; an open editor asks for the clip again when it is ready."""
    with _guard:
        if cid in _marking:
            return
        _marking.add(cid)

    def go():
        try:
            mark(pid, cid)
        finally:
            _marking.discard(cid)
    _texts.submit(go).add_done_callback(lambda _: cool())


_translating: set[str] = set()
_untranslated: dict[str, str] = {}  # clip -> why it did not work


def forgive(cid: str) -> None:
    """The settings changed: the next look at the clip tries the translation again."""
    _untranslated.pop(cid, None)


def translate_later(pid: str, cid: str, again: bool = False) -> tuple[bool, str]:
    """Translates what an open editor is missing, in the background. Returns: is it working, the last error."""
    with _guard:
        if cid in _translating:
            return True, ""
        if again:
            brain.retry()
            _untranslated.pop(cid, None)
        if cid in _untranslated:
            return False, _untranslated[cid]
        _translating.add(cid)

    def go():
        try:
            p = store.get(pid)
            c = next(x for x in p.clips if x.id == cid).model_copy(deep=True)
            r, d = c.recipe(p.recipe), store.folder(pid)
            if to := translate.target(r, p.source.language):
                tl = timeline(d, p.source, c, r)
                translate.ensure(d, c, tl.words(c, r.cuts.remove_fillers), to, p.source.language, lambda: _closing)
        except (KeyError, StopIteration, media.Cancelled):
            pass  # deleted in the meantime or closing
        except Exception as e:
            log.warning("translation of %s/%s: %s", pid, cid, e, exc_info=not isinstance(e, media.MediaError))
            _untranslated[cid] = str(e) if isinstance(e, media.MediaError) else "The subtitles could not be translated. The details are in Settings, Diagnostics."
        finally:
            _translating.discard(cid)
    _texts.submit(go).add_done_callback(lambda _: cool())
    return True, ""


# -- rendering ---------------------------------------------------------------


def genre_of(p: Project) -> str:
    g = p.recipe.find.genre
    return g if g != "auto" else "gaming" if p.source.transcript not in ("captions", "whisper") else "stream" if p.source.live else "talk"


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
            log.warning("cannot save the state of clip %s: %s", cid, e)


_going = 0
_rest: threading.Timer | None = None


def cool() -> None:
    """After every job, return the freed memory; ten minutes after the last one, the models too (up to a few GB)."""
    global _rest
    give_back()

    def go():
        if any(store.working(p) for p in store.all_projects()):
            return  # called again when the current work ends
        transcribe.release()
        signals._yamnet.cache_clear()
        brain.release()
        give_back()
    with _guard:
        if _rest:
            _rest.cancel()
        _rest = threading.Timer(600, go)
        _rest.daemon = True
        _rest.start()


def _make_room(need: float) -> None:
    """Rendering does not use the transcription models: with little memory we unload them and load them again when needed."""
    if tight(need):
        transcribe.release()
        signals._yamnet.cache_clear()
        brain.release()
        give_back()



@contextmanager
def _room(ev: threading.Event):
    """Starts a render only once it has memory. If no other is running, starts anyway: no more will be freed."""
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
        p = store.get(pid)
        c = next((x for x in p.clips if x.id == cid), None)
        if c and wants_marks(c.recipe(p.recipe)):
            mark(pid, cid)
        with store.edit(pid, kind="clip") as p:
            c = next((x for x in p.clips if x.id == cid), None)
            if not c:
                return
            c.dirty = False  # whatever changes from here on needs a new render
            c.render.status = "running"
            p, c = p.model_copy(deep=True), c.model_copy(deep=True)
        last = [0.0]

        if note := _full_quality(store.folder(pid), p.source, c, ev):
            with store.edit(pid) as q:
                q.notes += [note] if note not in q.notes else []
        r = c.recipe(p.recipe)
        more = [a for a in dict.fromkeys(r.export.also) if a != r.frame.aspect]
        part = [0]  # which of the formats is being made

        def progress(x):
            if time.time() - last[0] > .4:
                last[0] = time.time()
                _set(pid, cid, save=False, progress=round((part[0] + x) / (1 + len(more)), 3))
        try:
            res = render(store.folder(pid), p.source, c, r, genre_of(p), progress, ev)
        except media.Cancelled:
            raise
        except Exception as e:
            if explain(e) == FULL or str(e) == FULL or ev.is_set() or not _exists(pid, cid):
                raise
            # many failures are temporary (memory, busy video card): once more, alone and on the processor only
            log.warning("render %s/%s, retrying: %s", pid, cid, e, exc_info=not isinstance(e, media.MediaError))
            with _alone:
                if ev.is_set():
                    raise media.Cancelled() from None
                _make_room(2)
                res = render(store.folder(pid), p.source, c, r, genre_of(p), progress, ev, plain=True)
        starts = res.pop("starts", 0)  # after your own intro
        try:
            media.thumbnail(store.folder(pid) / "clips" / res["file"], starts + min(1.2, (res["duration"] - starts) / 3),
                            store.folder(pid) / f"thumb_{cid}.jpg")
        except media.MediaError:
            pass
        also = []
        for a in more:
            part[0] += 1
            try:
                render(store.folder(pid), p.source, c, r, genre_of(p), progress, ev, aspect=a)
                also.append(a)
            except media.MediaError as e:  # the main clip is ready: do not lose it
                log.warning("render %s/%s in %s: %s", pid, cid, a, e)
        for f in (store.folder(pid) / "clips").glob(f"{cid}_*.mp4"):
            if f.stem.split("_")[-1].replace("x", ":") not in also:
                f.unlink(missing_ok=True)
        _set(pid, cid, status="done", progress=1, error="", also=also, **res)
    except media.Cancelled:
        if _runs.get(cid) is ev and not _closing:
            _set(pid, cid, status="none", progress=0)
    except Exception as e:
        if not _exists(pid, cid):
            return  # deleted while working
        if ev.is_set():
            if _runs.get(cid) is ev and not _closing:
                _set(pid, cid, status="none", progress=0)
            return
        if isinstance(e, media.MediaError):
            return _set(pid, cid, status="error", error=str(e))
        log.error("render %s/%s: %s", pid, cid, e, exc_info=explain(e) != FULL)
        _set(pid, cid, status="error", error=explain(e))
