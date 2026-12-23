"""Transcriere locală cu faster-whisper, în două trepte.

Treapta 1 (tot videoul): subtitrările YouTube dacă există, altfel un model mic și rapid.
Treapta 2 (doar clipurile alese): un model mai bun, pentru subtitrări corecte pe ecran.
"""
from __future__ import annotations

import functools
import os
import threading
from pathlib import Path

import numpy as np

from .config import MODELS, load_settings
from .media import Cancelled, read_wav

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


@functools.lru_cache(maxsize=1)
def _cuda() -> bool:
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


def device() -> str:
    d = load_settings().device
    return ("cuda" if _cuda() else "cpu") if d == "auto" else d


def model_names(lang: str = "en") -> tuple[str, str]:
    """Engleza iese bine și cu modele mici; pentru celelalte limbi e nevoie de unul mai mare."""
    return PLAN[load_settings().speech_quality][device() == "cuda"][lang != "en"]


@functools.lru_cache(maxsize=3)
def _model(name: str, dev: str):
    from faster_whisper import WhisperModel
    return WhisperModel(name, device=dev, compute_type="float16" if dev == "cuda" else "int8",
                        cpu_threads=os.cpu_count() or 4, download_root=str(MODELS / "whisper"))


def _get(name: str):
    with _load_lock:
        return _model(name, device())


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


def full(wav: Path, duration: float, language: str, progress, cancel) -> tuple[str, list[list]]:
    lang = detect(wav, duration) if language == "auto" else language
    audio = read_wav(wav)
    name = model_names(lang)[0]
    _get(name)
    words: list[list] = []
    for s in _run(name, audio, lang):
        if cancel.is_set():
            raise Cancelled()
        words += _words(s, 0, lang)
        progress(min(1.0, s.end / max(1, duration)))
    return lang, tidy(words)


def refine(wav: Path, start: float, end: float, language: str) -> list[list]:
    """Transcrie din nou un singur interval, cu modelul bun. Timpii întorși sunt în timpul sursei."""
    a = max(0.0, start - 0.6)
    audio = read_wav(wav, a, end + 0.6)
    if len(audio) < SR // 2 or float(np.abs(audio).max()) < 1e-3:
        return []
    language = language or detect(wav, end)
    name = model_names(language)[1]
    _get(name)
    with _clip_lock:
        out = [w for s in _run(name, audio, language) for w in _words(s, a, language)]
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
