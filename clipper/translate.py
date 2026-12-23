"""Subtitles in another language than the video.

A sentence is translated once and kept on disk; its words are then spread over the time in which the original was said.
The work is done by the AI set in Settings if there is one, otherwise by M2M100, a free model that runs on this computer.
"""
from __future__ import annotations

import functools
import logging
import re
import threading
from pathlib import Path

from . import brain, llm
from .media import Cancelled, MediaError
from .models import Clip, Recipe
from .safe import read_json, tight, write_json

log = logging.getLogger("clipper")
LANGUAGES = {
    "en": "English", "es": "Spanish", "pt": "Portuguese", "fr": "French", "de": "German", "it": "Italian", "ro": "Romanian", "nl": "Dutch", "pl": "Polish",
    "tr": "Turkish", "id": "Indonesian", "cs": "Czech", "sk": "Slovak", "hu": "Hungarian", "hr": "Croatian", "sl": "Slovenian", "sq": "Albanian",
    "sv": "Swedish", "da": "Danish", "no": "Norwegian", "fi": "Finnish", "et": "Estonian", "lv": "Latvian", "lt": "Lithuanian", "ca": "Catalan"}
_OTHER = "ar az be bg bn bs el fa he hi hy ja ka kk ko mk ml mn mr ms my ne pa ru sr sw ta th tl uk ur uz vi zh cy eu ga gl is lb mt af".split()  # spoken only
LONG = 28  # words in a sentence without punctuation, before it is cut anyway
_one = threading.Lock()


def target(r: Recipe, language: str) -> str:
    """The language to translate into, or "" if there is nothing to do."""
    to = r.captions.translate
    return "" if to not in LANGUAGES or to == (language or "")[:2].lower() else to


def sentences(words: list[dict]) -> list[list[dict]]:
    out, cur = [], []
    for w in words:
        if cur and w["sp"] != cur[-1]["sp"] and min(w["sp"], cur[-1]["sp"]) >= 0:
            out.append(cur)
            cur = []
        cur.append(w)
        end = w["t"].rstrip("\"'”’)»")[-1:]
        if end and (end in ".?!…" or (len(cur) >= LONG * .6 and end in ",;:")):
            out.append(cur)
            cur = []
        elif len(cur) >= LONG:  # no punctuation at all: at the longest pause of the second half
            k = max(range(len(cur) // 2, len(cur)), key=lambda k: (cur[k]["s"] - cur[k - 1]["e"], -k))
            out.append(cur[:k])
            cur = cur[k:]
    return [*out, cur] if cur else out


def said(group: list[dict]) -> str:
    return " ".join(w["t"].strip() for w in group)


def _store(folder: Path, to: str) -> Path:
    return folder / "cache" / f"translated_{to}.json"


def known(folder: Path, clip: Clip, to: str) -> dict[str, str]:
    """original -> translation; what was corrected by hand wins."""
    mine = {k[len(to) + 1:]: v for k, v in clip.lines.items() if k.startswith(f"{to}:")}
    return (read_json(_store(folder, to)) or {}) | mine


def lines(clip: Clip, words: list[dict]) -> list[str]:
    """Everything to translate: the sentences, the title and the description."""
    return [x for x in dict.fromkeys([*(said(g) for g in sentences(words)), clip.title.strip(), *(x.strip() for x in clip.description.splitlines())]) if x]


def posted(folder: Path, clip: Clip, r: Recipe, language: str) -> Clip:
    """The clip with the title and the description as they are published: in the language of its subtitles."""
    to = target(r, language)
    if not to:
        return clip
    table = known(folder, clip, to)
    return clip.model_copy(update=dict(title=table.get(clip.title.strip(), clip.title), description="\n".join(table.get(x.strip(), x) for x in clip.description.splitlines())))


def apply(words: list[dict], table: dict[str, str]) -> list[dict]:
    """The translated words, each at the moment when that part of the sentence is being said."""
    out: list[dict] = []
    for g in sentences(words):
        new = table.get(said(g), "").split()
        if not new:
            out += g
            continue
        marks = [0.0]  # speech time gone by before each original word, without the pauses
        for w in g:
            marks.append(marks[-1] + w["e"] - w["s"])
        size = [len(x) + 1 for x in new]
        total, at, made = sum(size), 0, []
        for t, n in zip(new, size):
            a, b = at / total * marks[-1], (at + n) / total * marks[-1]
            i = max(k for k in range(len(g)) if marks[k] <= a + 1e-6)
            j = min(k for k in range(len(g)) if marks[k + 1] >= b - 1e-6)
            made.append(dict(s=round(g[i]["s"] + a - marks[i], 3), e=round(g[j]["e"] - (marks[j + 1] - b), 3), t=t, sp=g[0]["sp"], em="", hi=False))
            at += n
        for k, w in enumerate(g):
            if w["em"] or w.get("hi"):
                mid = (marks[k] + marks[k + 1]) / 2 / marks[-1] * total
                n = next((n for n in range(len(new)) if sum(size[:n + 1]) >= mid), len(new) - 1)
                made[n]["em"] = made[n]["em"] or w["em"]
                made[n]["hi"] = made[n]["hi"] or w.get("hi", False)
        out += made
    return out


def ensure(folder: Path, clip: Clip, words: list[dict], to: str, language: str, stop=None) -> dict[str, str]:
    """The table with everything the clip needs, translating what is missing."""
    with _one:
        have = known(folder, clip, to)
        todo = [x for x in lines(clip, words) if x not in have]
        if not todo:
            return have
        new = None
        if llm.enabled():
            try:
                new = llm.translate(todo, LANGUAGES[to])
            except llm.LLMError as e:
                log.warning("the AI did not translate, the local model does: %s", e)
        if new is None or len(new) < len(todo):
            left = [x for x in todo if x not in (new or {})]
            new = (new or {}) | dict(zip(left, _local(left, language, to, stop)))
        f = _store(folder, to)
        f.parent.mkdir(exist_ok=True)
        write_json(f, (read_json(f) or {}) | new)
        return known(folder, clip, to)


@functools.lru_cache(maxsize=1)
def _model(name: str):
    """Opened from the disk, where `_get` has put it."""
    import os

    import ctranslate2
    import sentencepiece
    folder = brain.MODELS / name
    return (ctranslate2.Translator(str(folder), device="cpu", compute_type="int8", inter_threads=1, intra_threads=min(4, os.cpu_count() or 4)),
            sentencepiece.SentencePieceProcessor(str(folder / "sentencepiece.bpe.model")))


def _get(name: str, stop=None) -> str:
    for f in brain.EXTRA:
        if f.startswith(name + "/"):
            brain.fetch(f, stop)
    return name


def _pick() -> str:
    """The large model translates clearly better; the small one is for computers with little memory."""
    return "translate-small" if tight(2.4) and not _model.cache_info().currsize else "translate"


def _local(texts: list[str], language: str, to: str, stop=None) -> list[str]:
    """M2M100, sentence by sentence. The longest go first, so that a batch holds sentences of similar length."""
    src = (language or "en")[:2].lower()
    if src not in LANGUAGES and src not in _OTHER:
        src = "en"
    try:
        model, pieces = _model(_get(_pick(), stop))
        order = sorted(range(len(texts)), key=lambda k: -len(texts[k]))
        out = [""] * len(texts)
        for k in range(0, len(order), 8):
            if stop and stop():
                raise Cancelled()
            part = order[k:k + 8]
            with brain.turn():
                got = model.translate_batch([[f"__{src}__", *pieces.encode(texts[i], out_type=str)[:220], "</s>"] for i in part], target_prefix=[[f"__{to}__"]] * len(part),
                                            beam_size=4, no_repeat_ngram_size=4, repetition_penalty=1.1, max_decoding_length=256)
            for i, x in zip(part, got):
                out[i] = tidy(texts[i], pieces.decode(x.hypotheses[0][1:]), to)
        return out
    except brain.Unavailable as e:
        log.warning("translation: %s", e)
        raise MediaError("The translation model could not be downloaded. Check the internet connection and the free disk space (1.3 GB), then try again.") from None
    except (RuntimeError, ValueError, ImportError) as e:
        log.warning("translation: %s", e)
        raise MediaError("The subtitles could not be translated. Try again, or turn the translation off.") from None


_RO = str.maketrans("şţŞŢ", "șțȘȚ")  # old cedilla -> correct comma below


def tidy(source: str, text: str, to: str = "") -> str:
    """Punctuation as in the original. A result far too long means the model got stuck: better the original."""
    text = re.sub(r"\s+([,.!?;:…])", r"\1", re.sub(r"<unk>|\s+", " ", text)).strip()
    if to == "ro":
        text = text.translate(_RO)
    if not text or len(text) > 40 + 3 * len(source):
        return source
    mark = re.search(r"[.?!…]+$", source)
    text = re.sub(r"[.?!…]+$", "", text) + (mark[0] if mark else "")
    if source[0].isupper():
        return text[0].upper() + text[1:]
    if source[0].islower() and to != "de" and text[1:2].islower():  # the second half of a sentence; in German it may be a noun
        return text[0].lower() + text[1:]
    return text


def release() -> None:
    _model.cache_clear()
