"""Transcriere locală cu faster-whisper, în două trepte.

Treapta 1 (tot videoul): subtitrările YouTube dacă există, altfel un model mic și rapid.
Treapta 2 (doar clipurile alese): un model mai bun, pentru subtitrări corecte pe ecran.
"""
from __future__ import annotations

import functools
import gc
import hashlib
import logging
import os
import re
import threading
from pathlib import Path

import numpy as np

from .config import MODELS, load_settings
from .media import Cancelled, MediaError, read_wav
from .safe import GB, MEMORY, explain, memory, need_disk, read_json, write_json
from .signals import quiet_point

log = logging.getLogger("clipper")

SR = 16000
_load_lock = threading.Lock()
_clip_lock = threading.Lock()  # editarea unui clip nu așteaptă după transcrierea altui video

TURBO = "large-v3-turbo"
PLAN = {  # calitate: ((engleză, altă limbă) pe procesor, la fel pe placă video); fiecare = (treapta 1, treapta 2)
    "fast": ((("base", "base"), ("small", "small")), (("small", "small"), (TURBO, TURBO))),
    "balanced": ((("base", "small"), ("small", TURBO)), ((TURBO, TURBO), (TURBO, TURBO))),
    "max": (((TURBO, TURBO), (TURBO, TURBO)), (("large-v3", "large-v3"), ("large-v3", "large-v3"))),
}
# fără un exemplu scris corect, modelele omit des diacriticele românești
PROMPT = {"ro": "Bună ziua! Astăzi vorbim despre viață, bani și oameni. Ce părere aveți? Și eu cred că da, însă n-am știut."}


_no_cuda = False  # placa video există, dar nu poate fi folosită (drivere lipsă, memorie plină)


@functools.lru_cache(maxsize=1)
def _has_cuda() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def device() -> str:
    d = load_settings().device
    if d == "cpu" or _no_cuda:
        return "cpu"
    return "cuda" if d == "cuda" or _has_cuda() else "cpu"


def model_names(lang: str = "en") -> tuple[str, str]:
    """Engleza iese bine și cu modele mici; pentru celelalte limbi e nevoie de unul mai mare."""
    return PLAN[load_settings().speech_quality][device() == "cuda"][lang != "en"]


@functools.lru_cache(maxsize=3)
def _model(name: str, dev: str):
    from faster_whisper import WhisperModel
    return WhisperModel(name, device=dev, compute_type="float16" if dev == "cuda" else "int8",
                        cpu_threads=os.cpu_count() or 4, download_root=str(MODELS / "whisper"),
                        local_files_only=_on_disk(name))  # odată descărcat, nu mai depinde de internet


# vârful de memorie pe procesor, măsurat, în GB
SIZES = {"base": .7, "small": 1.2, TURBO: 2.6, "large-v3": 4.6}
_loaded: set[tuple[str, str]] = set()
_instead: dict[str, str] = {}
lowered = False  # un model mai mic decât cel ales, din lipsă de memorie
BLOCK = 1800.0  # videourile lungi se transcriu pe bucăți de o jumătate de oră: memorie constantă și reluare de unde a rămas


def _fits(name: str) -> str:
    """Cel mai bun model care încape în memoria liberă. Altfel sistemul ar opri toată aplicația, fără explicații."""
    global lowered
    if (name, "cpu") in _loaded:
        return name
    if (_instead.get(name), "cpu") in _loaded:  # hotărât deja la acest video
        return _instead[name]
    m = memory()
    if not m:
        return name
    smaller = [x for x, _ in _loaded if SIZES[x] < SIZES[name]]
    if smaller and m[0] / GB + sum(SIZES[x] / 2 for x, _ in _loaded) < SIZES[name]:
        best = max(smaller, key=SIZES.get)  # nici golind memoria nu ar încăpea: rămânem la cel deja pornit
        lowered, _instead[name] = True, best
        return best
    if m[0] < SIZES[name] * GB and _loaded:
        _model.cache_clear()  # întâi eliberăm modelele folosite mai devreme
        _loaded.clear()
        gc.collect()
        m = memory() or m
    best = next((x for x in sorted(SIZES, key=SIZES.get, reverse=True) if SIZES[x] <= SIZES[name] and SIZES[x] * GB <= m[0]), "base")
    if m[0] < .55 * GB:
        raise MediaError(f"Transcrierea are nevoie de cel puțin 0,6 GB de memorie liberă, iar acum sunt {m[0] // 2**20} MB. Închide alte programe sau dă-i mai multă memorie containerului, apoi apasă Reia.")
    if best != name:
        lowered = True
        _instead[name] = best
        log.warning("memorie liberă %.1f GB: folosesc modelul %s în loc de %s", m[0] / GB, best, name)
    return best


def fresh() -> None:
    """La fiecare video nou se judecă din nou ce model încape."""
    global lowered
    lowered = False
    _instead.clear()


def release() -> None:
    """Scoate modelele din memorie; se încarcă din nou când e nevoie."""
    with _load_lock:
        _model.cache_clear()
        _loaded.clear()


def _on_disk(name: str) -> bool:
    return any((MODELS / "whisper").glob(f"models--*faster-*whisper-{name}/snapshots/*/model.bin"))


def _drop_damaged(name: str) -> bool:
    """Șterge fișierele modelului descărcate greșit. Amprenta bună este numele din blobs/; ce nu are amprentă nu se atinge."""
    bad = False
    for link in (MODELS / "whisper").glob(f"models--*faster-*whisper-{name}/snapshots/*/*"):
        want = Path(os.readlink(link)).name if link.is_symlink() else _published(link)
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", want):
            continue  # nu știm cum ar trebui să arate
        f = link.resolve()
        try:
            h = hashlib.sha256() if len(want) == 64 else hashlib.sha1(b"blob %d\0" % f.stat().st_size)
            with f.open("rb") as o:
                while b := o.read(2**22):
                    h.update(b)
            whole = h.hexdigest() == want
        except FileNotFoundError:
            whole = False
        except OSError as e:  # nu se poate citi acum: asta nu înseamnă că e stricat
            log.warning("nu pot verifica %s: %s", link, e)
            continue
        if not whole:
            log.warning("fișier stricat în modelul %s: %s", name, link.name)
            f.unlink(missing_ok=True)
            (link.parents[2] / "blobs" / want).unlink(missing_ok=True)
            link.unlink(missing_ok=True)
            bad = True
    return bad


def _published(f: Path) -> str:
    """Amprenta unui fișier acolo unde nu există legături (Windows), din lista păstrată la descărcare."""
    try:
        x = read_json(f.parents[2] / "trees" / f"{f.parent.name}.json")["files"][f.name]
        return str(x.get("lfs_sha256") or x["blob_id"])
    except (KeyError, TypeError, AttributeError):
        return ""


def _get(name: str):
    """Modelul cerut, sau cel mai apropiat care poate fi folosit acum. Eroarea finală spune ce e de făcut."""
    global _no_cuda
    with _load_lock:
        dev = device()
        if dev == "cpu":
            name = _fits(name)
        try:
            return _load(name, dev)
        except Exception as e:
            failed = e
            log.warning("modelul %s (%s): %s", name, dev, str(e)[:300])
        if dev == "cuda":
            _no_cuda, dev = True, "cpu"
            name = _fits(name)
            try:
                return _load(name, dev)
            except Exception as e:
                failed = e
                log.warning("modelul %s (cpu): %s", name, str(e)[:300])
        if explain(failed) == MEMORY:
            raise MediaError(MEMORY)
        if _on_disk(name) and _drop_damaged(name):
            need_disk(MODELS, int(SIZES[name] * GB), "modelul de transcriere")
            try:
                return _load(name, dev)
            except Exception as e:
                log.warning("modelul %s, a doua oară: %s", name, str(e)[:300])
        for other in sorted(SIZES, key=lambda x: abs(SIZES[x] - SIZES[name])):  # fără internet: ce avem deja
            if other != name and SIZES[other] <= SIZES[name] and _on_disk(other):
                try:
                    m = _load(other, dev)
                    log.warning("folosesc modelul %s, deja descărcat", other)
                    return m
                except Exception as e:
                    log.warning("modelul %s: %s", other, str(e)[:300])
        need_disk(MODELS, int(SIZES[name] * GB), "modelul de transcriere")
        raise MediaError("Modelul de transcriere nu a putut fi descărcat. Verifică internetul (site-ul huggingface.co trebuie să fie accesibil), apoi apasă Reia.")


def _load(name: str, dev: str):
    m = _model(name, dev)
    if dev == "cpu":
        _loaded.add((name, dev))
    return m


def _gpu_failed(e: Exception) -> bool:
    """Placa video a cedat la lucru: trecem pe procesor și o luăm de la capăt."""
    global _no_cuda
    if device() != "cuda" or isinstance(e, (Cancelled, MediaError)):
        return False
    log.warning("placa video nu poate transcrie, trec pe procesor: %s", str(e)[:300])
    _no_cuda = True
    _model.cache_clear()
    return True


def detect(wav: Path, duration: float) -> str:
    """Limba, din trei fragmente de 30 s: începutul e des muzică sau un salut în altă limbă."""
    model = _get("base")
    votes: dict[str, float] = {}
    for k in ((.2, .5, .8) if duration > 120 else (0,)):
        audio = read_wav(wav, duration * k, min(duration, duration * k + 30))
        if len(audio) < SR:
            continue
        lang, p, _ = model.detect_language(audio, vad_filter=False)
        votes[lang] = votes.get(lang, 0) + p
    return max(votes, key=votes.get) if votes else "en"


def _run(name: str, audio: np.ndarray, language: str):
    from faster_whisper import BatchedInferencePipeline
    segs, _ = BatchedInferencePipeline(_get(name)).transcribe(
        audio, language=language, word_timestamps=True, vad_filter=True, beam_size=1, initial_prompt=PROMPT.get(language),
        hotwords=load_settings().vocabulary.strip() or None,
        batch_size=16 if device() == "cuda" else 8, condition_on_previous_text=False)
    return segs


def full(wav: Path, duration: float, language: str, progress, cancel, part: Path | None = None) -> tuple[str, list[list]]:
    try:
        return _full(wav, duration, language, progress, cancel, part)
    except Exception as e:
        if not _gpu_failed(e):
            raise
        return _full(wav, duration, language, progress, cancel, part)


def _full(wav: Path, duration: float, language: str, progress, cancel, part: Path | None) -> tuple[str, list[list]]:
    key = [language, load_settings().speech_quality, load_settings().vocabulary]
    old = read_json(part) if part else None
    if isinstance(old, dict) and old.get("key") == key and old.keys() >= {"lang", "t", "words"}:
        lang, t, words = old["lang"], old["t"], old["words"]
        log.info("transcrierea continuă de la minutul %d", t // 60)
    else:
        lang, t, words = detect(wav, duration) if language == "auto" else language, 0.0, []
    name = model_names(lang)[0]
    while t < duration:
        if cancel.is_set():
            raise Cancelled()
        end = t + BLOCK
        # tăiem într-o pauză; o coadă scurtă rămâne la ultima bucată
        end = quiet_point(wav, end, end - 15, end + 15) if end < duration - 300 else duration
        audio = read_wav(wav, t, end)
        if len(audio) < SR // 2:
            break
        for s in _run(name, audio, lang):
            if cancel.is_set():
                raise Cancelled()
            words += _words(s, t, lang)
            progress(min(1.0, (t + s.end) / max(1, duration)))
        t = end
        if part and t < duration:
            write_json(part, dict(key=key, lang=lang, t=t, words=words))
    return lang, tidy(words)


def refine(wav: Path, start: float, end: float, language: str, stop=lambda: False) -> list[list]:
    """Transcrie din nou un singur interval, cu modelul bun. Timpii întorși sunt în timpul sursei."""
    a = max(0.0, start - 0.6)
    audio = read_wav(wav, a, end + 0.6)
    if len(audio) < SR // 2 or float(np.abs(audio).max()) < 1e-3:
        return []
    language = language or detect(wav, end)
    name = model_names(language)[1]
    _get(name)

    def go(model):
        out = []
        for s in _run(model, audio, language):
            if stop():
                raise Cancelled()
            out += _words(s, a, language)
        return out
    with _clip_lock:
        try:
            out = go(name)
        except Exception as e:
            if isinstance(e, Cancelled) or not _gpu_failed(e):
                raise
            out = go(model_names(language)[1])
    # păstrăm doar cuvintele care încap în clip (centrul lor e înăuntru)
    return [w for w in tidy(out) if start - 0.15 <= (w[0] + w[1]) / 2 <= end + 0.15]


def _words(seg, shift: float, lang: str) -> list[list]:
    out = []
    for w in seg.words or []:
        t = w.word.strip()
        if not t:
            continue
        if lang == "ro":
            t = t.translate(_RO)
        if out and t[0] in "-'’" and len(t) > 1 and not w.word.startswith(" "):  # „n” + „-am” sunt un singur cuvânt
            out[-1][1], out[-1][2] = round(shift + w.end, 3), out[-1][2] + t
        else:
            out.append([round(shift + w.start, 3), round(shift + w.end, 3), t])
    return out


_RO = str.maketrans("şţŞŢ", "șțȘȚ")  # sedila veche -> virgula corectă


def tidy(words: list[list]) -> list[list]:
    """Timpi monotoni, fără suprapuneri, fără cuvinte „lungi” peste pauze."""
    out: list[list] = []
    for s, e, t in sorted(words, key=lambda w: w[0]):
        if out and s < out[-1][1]:
            out[-1][1] = max(out[-1][0] + 0.02, s)
        e = max(e, s + 0.04)
        e = min(e, s + 0.5 + 0.11 * len(t))
        out.append([round(s, 3), round(e, 3), t])
    return out
