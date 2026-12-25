"""Local transcription with faster-whisper, in two steps.

Step 1 (whole video): YouTube captions if available, otherwise a small, fast model.
Step 2 (chosen clips only): a better model, for correct on-screen subtitles.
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
_clip_lock = threading.Lock()  # editing a clip does not wait for another video's transcription

TURBO = "large-v3-turbo"
PLAN = {  # quality: ((English, other language) on the processor, same on a video card); each = (step 1, step 2)
    "fast": ((("base", "base"), ("small", "small")), (("small", "small"), (TURBO, TURBO))),
    "balanced": ((("base", "small"), ("small", TURBO)), ((TURBO, TURBO), (TURBO, TURBO))),
    "max": (((TURBO, TURBO), (TURBO, TURBO)), (("large-v3", "large-v3"), ("large-v3", "large-v3"))),
}
# without a correctly written example the models drop Romanian diacritics
PROMPT = {"ro": "Bună ziua! Astăzi vorbim despre viață, bani și oameni. Ce părere aveți? Și eu cred că da, însă n-am știut."}


_no_cuda = False  # the video card exists but cannot be used (missing drivers, memory full)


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
    """English works well even with small models; other languages need a larger one."""
    return PLAN[load_settings().speech_quality][device() == "cuda"][lang != "en"]


@functools.lru_cache(maxsize=3)
def _model(name: str, dev: str):
    from faster_whisper import WhisperModel
    return WhisperModel(name, device=dev, compute_type="float16" if dev == "cuda" else "int8",
                        cpu_threads=os.cpu_count() or 4, download_root=str(MODELS / "whisper"),
                        local_files_only=_on_disk(name))  # once downloaded, it no longer depends on the internet


# measured memory peak on the processor, in GB
SIZES = {"base": .7, "small": 1.2, TURBO: 2.6, "large-v3": 4.6}
_loaded: set[tuple[str, str]] = set()
_instead: dict[str, str] = {}
lowered = False  # a smaller model than the chosen one, for lack of memory
BLOCK = 1800.0  # long videos are transcribed in half-hour pieces: constant memory, and resuming from where it left off


def _fits(name: str) -> str:
    """The best model that fits in free memory. Otherwise the system would stop the whole app without explanation."""
    global lowered
    if (name, "cpu") in _loaded:
        return name
    if (_instead.get(name), "cpu") in _loaded:  # already decided for this video
        return _instead[name]
    m = memory()
    if not m:
        return name
    smaller = [x for x, _ in _loaded if SIZES[x] < SIZES[name]]
    if smaller and m[0] / GB + sum(SIZES[x] / 2 for x, _ in _loaded) < SIZES[name]:
        best = max(smaller, key=SIZES.get)  # it would not fit even after freeing memory: stay with the loaded one
        lowered, _instead[name] = True, best
        return best
    if m[0] < SIZES[name] * GB and _loaded:
        _model.cache_clear()  # first release the models used earlier
        _loaded.clear()
        gc.collect()
        m = memory() or m
    best = next((x for x in sorted(SIZES, key=SIZES.get, reverse=True) if SIZES[x] <= SIZES[name] and SIZES[x] * GB <= m[0]), "base")
    if m[0] < .55 * GB:
        raise MediaError(f"Transcription needs at least 0.6 GB of free memory, and only {m[0] // 2**20} MB are free. Close other programs or give the container more memory, then press Resume.")
    if best != name:
        lowered = True
        _instead[name] = best
        log.warning("%.1f GB of memory free: using the model %s instead of %s", m[0] / GB, best, name)
    return best


def fresh() -> None:
    """Every new video decides again which model fits."""
    global lowered
    lowered = False
    _instead.clear()


def release() -> None:
    """Unloads the models from memory; they load again when needed."""
    with _load_lock:
        _model.cache_clear()
        _loaded.clear()


def _on_disk(name: str) -> bool:
    return any((MODELS / "whisper").glob(f"models--*faster-*whisper-{name}/snapshots/*/model.bin"))


def _drop_damaged(name: str) -> bool:
    """Deletes wrongly downloaded model files. The right hash is the name in blobs/; whatever has no hash is left alone."""
    bad = False
    for link in (MODELS / "whisper").glob(f"models--*faster-*whisper-{name}/snapshots/*/*"):
        want = Path(os.readlink(link)).name if link.is_symlink() else _published(link)
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", want):
            continue  # we do not know what it should look like
        f = link.resolve()
        try:
            h = hashlib.sha256() if len(want) == 64 else hashlib.sha1(b"blob %d\0" % f.stat().st_size)
            with f.open("rb") as o:
                while b := o.read(2**22):
                    h.update(b)
            whole = h.hexdigest() == want
        except FileNotFoundError:
            whole = False
        except OSError as e:  # cannot be read now: that does not mean it is damaged
            log.warning("cannot check %s: %s", link, e)
            continue
        if not whole:
            log.warning("damaged file in model %s: %s", name, link.name)
            f.unlink(missing_ok=True)
            (link.parents[2] / "blobs" / want).unlink(missing_ok=True)
            link.unlink(missing_ok=True)
            bad = True
    return bad


def _published(f: Path) -> str:
    """The hash of a file where there are no symlinks (Windows), from the list kept at download."""
    try:
        x = read_json(f.parents[2] / "trees" / f"{f.parent.name}.json")["files"][f.name]
        return str(x.get("lfs_sha256") or x["blob_id"])
    except (KeyError, TypeError, AttributeError):
        return ""


def _get(name: str):
    """The requested model, or the closest one usable now. The final error says what to do."""
    global _no_cuda
    with _load_lock:
        dev = device()
        if dev == "cpu":
            name = _fits(name)
        try:
            return _load(name, dev)
        except Exception as e:
            failed = e
            log.warning("model %s (%s): %s", name, dev, str(e)[:300])
        if dev == "cuda":
            _no_cuda, dev = True, "cpu"
            name = _fits(name)
            try:
                return _load(name, dev)
            except Exception as e:
                failed = e
                log.warning("model %s (cpu): %s", name, str(e)[:300])
        if explain(failed) == MEMORY:
            raise MediaError(MEMORY)
        if _on_disk(name) and _drop_damaged(name):
            need_disk(MODELS, int(SIZES[name] * GB), "the transcription model")
            try:
                return _load(name, dev)
            except Exception as e:
                log.warning("model %s, second attempt: %s", name, str(e)[:300])
        for other in sorted(SIZES, key=lambda x: abs(SIZES[x] - SIZES[name])):  # no internet: whatever we already have
            if other != name and SIZES[other] <= SIZES[name] and _on_disk(other):
                try:
                    m = _load(other, dev)
                    log.warning("using the model %s, already downloaded", other)
                    return m
                except Exception as e:
                    log.warning("model %s: %s", other, str(e)[:300])
        need_disk(MODELS, int(SIZES[name] * GB), "the transcription model")
        raise MediaError("The transcription model could not be downloaded. Check your internet connection (huggingface.co must be reachable), then press Resume.")


def _load(name: str, dev: str):
    m = _model(name, dev)
    if dev == "cpu":
        _loaded.add((name, dev))
    return m


def _gpu_failed(e: Exception) -> bool:
    """The video card failed while working: switch to the processor and start over."""
    global _no_cuda
    if device() != "cuda" or isinstance(e, (Cancelled, MediaError)):
        return False
    log.warning("the video card cannot transcribe, switching to the processor: %s", str(e)[:300])
    _no_cuda = True
    _model.cache_clear()
    return True


def hear(wav: Path, duration: float) -> tuple[str, float]:
    """The language and how sure it is (0-1), from 30 s samples: the start is often music or a greeting in another language."""
    model = _get("base")
    votes: dict[str, float] = {}
    n = 0
    for k in ((.2, .5, .8, .35, .65, .1, .9) if duration > 120 else (0,)):
        if n >= 3 and max(votes.values()) / n > .6:
            break  # clear; otherwise (music, games, shouting) it listens to more of the video
        audio = read_wav(wav, duration * k, min(duration, duration * k + 30))
        if len(audio) < SR:
            continue
        lang, p, _ = model.detect_language(audio, vad_filter=False)
        votes[lang] = votes.get(lang, 0) + p
        n += 1
    if not votes:
        return "en", 0.0
    best = max(votes, key=votes.get)
    return best, votes[best] / n


def detect(wav: Path, duration: float) -> str:
    lang, sure = hear(wav, duration)
    return lang if sure > .3 else "en"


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
        log.info("transcription continues from minute %d", t // 60)
    else:
        lang, t, words = detect(wav, duration) if language == "detect" else language, 0.0, []
    name = model_names(lang)[0]
    while t < duration:
        if cancel.is_set():
            raise Cancelled()
        end = t + BLOCK
        # cut inside a pause; a short tail stays with the last piece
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
    """Transcribes a single range again with the good model. Returned times are in source time."""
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
    # keep only the words that fit in the clip (their center is inside)
    return [w for w in tidy(out) if start - 0.15 <= (w[0] + w[1]) / 2 <= end + 0.15]


def _words(seg, shift: float, lang: str) -> list[list]:
    out = []
    for w in seg.words or []:
        t = w.word.strip()
        if not t:
            continue
        if lang == "ro":
            t = t.translate(_RO)
        if out and re.fullmatch(r"[.,!?;:…،؛؟]+", t):  # punctuation is not a word
            out[-1][2] += t
        elif out and re.match(r"[.,:]\d", t) and out[-1][2][-1:].isdigit():  # "4" + ".9"
            out[-1][1:] = [max(out[-1][1], round(shift + w.end, 3)), out[-1][2] + t]
        elif out and t[0] in "-'’" and len(t) > 1 and not w.word.startswith(" "):  # "n" + "-am" are a single word
            out[-1][1], out[-1][2] = round(shift + w.end, 3), out[-1][2] + t
        else:
            out.append([round(shift + w.start, 3), round(shift + w.end, 3), t])
    return out


_RO = str.maketrans("şţŞŢ", "șțȘȚ")  # old cedilla -> correct comma below


def tidy(words: list[list]) -> list[list]:
    """Monotonic times, no overlaps, no "long" words stretched over pauses."""
    out: list[list] = []
    for s, e, t in sorted(words, key=lambda w: w[0]):
        if out and s < out[-1][1]:
            out[-1][1] = max(out[-1][0] + 0.02, s)
        e = max(e, s + 0.04)
        e = min(e, s + 0.5 + 0.11 * len(t))
        out.append([round(s, 3), round(e, 3), t])
    return out
