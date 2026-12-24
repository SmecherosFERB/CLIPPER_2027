"""Subtitles in another language than the video.

A sentence is translated once and kept on disk; its words are then spread over the time in which the original was said.
The work is done by the AI set in Settings if there is one, otherwise by free models that run on this computer: Opus-MT for the
pairs of languages it is good at, M2M100 for the rest.
"""
from __future__ import annotations

import functools
import logging
import re
import shutil
import threading
from pathlib import Path

from . import brain, llm, marian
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
_END = re.compile(r"[.?!…][\"'”’)»]*$")
_one = threading.Lock()


def target(r: Recipe, language: str) -> str:
    """The language to translate into, or "" if there is nothing to do."""
    to = r.captions.translate
    return "" if to not in LANGUAGES or to == (language or "")[:2].lower() else to


def sentences(words: list[dict]) -> list[list[dict]]:
    out, cur = [], []
    for i, w in enumerate(words):
        if cur and w["sp"] != cur[-1]["sp"] and min(w["sp"], cur[-1]["sp"]) >= 0 and (
                _END.search(cur[-1]["t"]) or (len({x["sp"] for x in words[i:i + 3]}) == 1 and len(words) - i > 2)):  # a word or two in the middle of a sentence is the same person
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


@functools.lru_cache(maxsize=1)
def _expert(name: str):
    import os

    import ctranslate2
    import sentencepiece
    folder = brain.MODELS / f"opus-{name}"
    try:
        return (ctranslate2.Translator(str(folder / "ready"), device="cpu", compute_type="int8", inter_threads=1, intra_threads=min(4, os.cpu_count() or 4)),
                sentencepiece.SentencePieceProcessor(str(folder / "source.spm")))
    except (RuntimeError, OSError) as e:
        shutil.rmtree(folder, ignore_errors=True)  # damaged: a new copy next time
        raise brain.Unavailable(f"{name}: {e}") from e


def _prepare(name: str, stop=None) -> str:
    """Downloads the model for a pair of languages and converts it, once."""
    folder = brain.MODELS / f"opus-{name}"
    if not (folder / "ready" / "model.bin").exists():
        if tight(2.2):
            raise brain.Unavailable("not enough free memory to prepare the translation model")
        for f in marian.FILES:
            brain.fetch(f"opus-{name}/{f}", stop)
        part = folder / "part"
        shutil.rmtree(part, ignore_errors=True)
        try:
            with brain.turn():
                marian.convert(folder, part)
            shutil.rmtree(folder / "ready", ignore_errors=True)
            part.replace(folder / "ready")
        except (OSError, KeyError, ValueError, RuntimeError, ImportError) as e:
            raise brain.Unavailable(f"{name}: {e}") from e
        finally:
            shutil.rmtree(part, ignore_errors=True)
        for f in ("model.safetensors", "vocab.json"):
            try:
                (folder / f).unlink(missing_ok=True)
            except OSError:  # Windows, while the file is still mapped: only takes up space
                pass
    brain.fetch(f"opus-{name}/source.spm", stop)
    return name


def _by_pair(texts: list[str], name: str, tag: str, stop=None) -> list[str]:
    model, pieces = _expert(_prepare(name, stop))
    start = [f">>{tag}<<"] if tag else []
    return _run(texts, lambda part: model.translate_batch([[*start, *pieces.encode(x, out_type=str)[:220], "</s>"] for x in part], beam_size=6, no_repeat_ngram_size=4,
                                                          max_decoding_length=256, disable_unk=True, num_hypotheses=6), marian.best, stop)


def _run(texts: list[str], translate, decode, stop=None) -> list[str]:
    """In batches of similar length, the longest first."""
    order = sorted(range(len(texts)), key=lambda k: -len(texts[k]))
    out = [""] * len(texts)
    for k in range(0, len(order), 8):
        if stop and stop():
            raise Cancelled()
        part = order[k:k + 8]
        with brain.turn():
            got = translate([texts[i] for i in part])
        for i, x in zip(part, got):
            out[i] = decode(x.hypotheses)
    return out


def _get(name: str, stop=None) -> str:
    for f in brain.EXTRA:
        if f.startswith(name + "/"):
            brain.fetch(f, stop)
    return name


def _pick() -> str:
    """The large model translates clearly better; the small one is for computers with little memory."""
    return "translate-small" if tight(2.4) and not _model.cache_info().currsize else "translate"


def _local(texts: list[str], language: str, to: str, stop=None) -> list[str]:
    """Sentence by sentence, with the model made for this pair of languages or, if there is none, with the general one."""
    src = (language or "en")[:2].lower()
    if src not in LANGUAGES and src not in _OTHER:
        src = "en"
    done = None
    if pair := marian.choose(src, to):
        try:
            done = _by_pair(texts, *pair, stop)
        except (brain.Unavailable, RuntimeError, ValueError, ImportError) as e:
            log.warning("translation with %s: %s", pair[0], e)
    try:
        if done is None:
            model, pieces = _model(_get(_pick(), stop))
            done = _run(texts, lambda part: model.translate_batch([[f"__{src}__", *pieces.encode(x, out_type=str)[:220], "</s>"] for x in part], target_prefix=[[f"__{to}__"]] * len(part),
                                                                  beam_size=4, no_repeat_ngram_size=4, repetition_penalty=1.1, max_decoding_length=256),
                        lambda x: pieces.decode(x[0][1:]), stop)
        return [tidy(a, b, to) for a, b in zip(texts, done)]
    except brain.Unavailable as e:
        log.warning("translation: %s", e)
        raise MediaError("The translation model could not be downloaded. Check the internet connection and the free disk space (2 GB), then try again.") from None
    except (RuntimeError, ValueError, ImportError) as e:
        log.warning("translation: %s", e)
        raise MediaError("The subtitles could not be translated. Try again, or turn the translation off.") from None


_RO = str.maketrans("şţŞŢ", "șțȘȚ")  # old cedilla -> correct comma below
_BARE = {"si": "și", "asa": "așa", "isi": "își", "iti": "îți", "imi": "îmi", "in": "în", "intre": "între", "fara": "fără", "daca": "dacă", "cand": "când", "cat": "cât"}


def _accents(m: re.Match) -> str:
    """The model sometimes writes Romanian as people type it, without accents. Only words that cannot mean anything else."""
    w, low = m[0], m[0].lower()
    new = _BARE.get(low) or (low[:-4] + "ești" if low.endswith("esti") and low != "povesti" else low)
    return w if new == low else new.capitalize() if w[0].isupper() else new


def tidy(source: str, text: str, to: str = "") -> str:
    """Punctuation as in the original. A result far too long means the model got stuck: better the original."""
    text = re.sub(r"\s+([,.!?;:…])", r"\1", re.sub(r"<unk>|\s+", " ", text)).strip()
    if to == "ro":
        text = re.sub(r"\b[a-zA-ZăâîșțĂÂÎȘȚ]+\b", _accents, text.translate(_RO))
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
    _expert.cache_clear()
