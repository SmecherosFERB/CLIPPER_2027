"""What we know about each word besides its text: who says it and which emoji illustrates it."""
from __future__ import annotations

import functools
import json
import logging
import re
import wave
from pathlib import Path

import numpy as np

from . import brain
from . import lexicon as lx
from .config import ASSETS
from .media import Cancelled
from .models import Word
from .safe import read_json, write_json

log = logging.getLogger("clipper")
EMOJI = ASSETS / "emoji"
GAP = 2.6  # seconds between two emoji


@functools.lru_cache(maxsize=1)
def catalog() -> dict[str, tuple[str, list[str]]]:
    """emoji -> (picture, what it stands for)"""
    return {e: (f, names.split("|")) for e, f, names in json.loads((EMOJI / "index.json").read_text("utf-8"))}


@functools.lru_cache(maxsize=1)
def _known() -> tuple[list[str], np.ndarray, np.ndarray]:
    """Emoji, the vector of each of their names, and how similar a name must be before it counts:
    some names look a bit like everything, including plain words such as "this" or "very"."""
    names = [(e, n) for e, (_, ns) in catalog().items() for n in ns]
    v = brain.meaning([n for _, n in names] + sorted(lx.STOP))
    near = np.sort(v[:len(names)] @ v[len(names):].T, 1)[:, -3:].mean(1)
    return [e for e, _ in names], v[:len(names)], np.maximum(.78, near + .1)


def emoji(words: list[Word], stop=None) -> None:
    """Marks the new words worth an emoji. The match is by meaning, so it works in every language of the model."""
    spots = [(i, re.sub(r"^\W+|\W+$", "", w.t)) for i, w in enumerate(words) if w.sp < 0]
    spots = [(i, t) for i, t in spots if len(t) >= 3 and t.lower() not in lx.STOP and not lx.is_profane(t) and not t.isdigit()]
    if not spots:
        return
    icons, vec, least = _known()
    texts = list(dict.fromkeys(t.lower() for _, t in spots))
    around = [" ".join(w.t for w in words[max(0, i - 4):i + 5]) for i, _ in spots]
    v = brain.meaning(texts + around, stop=stop)
    one = {t: v[k] for k, t in enumerate(texts)}
    found = []
    for n, (i, t) in enumerate(spots):
        sim = vec @ one[t.lower()]
        k = int((sim - least).argmax())
        name = t[:1].isupper() and i and words[i - 1].t[-1:] not in ".?!…"  # probably a proper name: "Apple", "Bill"
        ctx = float(vec[k] @ v[len(texts) + n])
        if sim[k] >= least[k] + (.13 if name else 0) and ctx >= .25:
            found.append((float(sim[k]) + .5 * ctx, i, icons[k]))
    taken = [(w.s, w.em) for w in words if w.em]
    for _, i, e in sorted(found, reverse=True):
        t = words[i].s
        if all(abs(t - u) >= GAP and (e != x or abs(t - u) > 20) for u, x in taken):
            taken.append((t, e))
            words[i].em = e


def _pieces(words: list[Word]) -> list[tuple[int, int]]:
    """Runs of words said in one breath, at most ~2.5 s: short enough to hold a single voice."""
    out, a = [], 0
    for i in range(1, len(words) + 1):
        if (i == len(words) or words[i].s - words[i - 1].e > .35 or words[i - 1].t[-1:] in ".?!…" or words[i].e - words[a].s > 2.5):
            out.append((a, i))
            a = i
    return out


def speakers(folder: Path, clips: list[list[Word]], stop=None) -> int:
    """Numbers the voices. The voices found stay in voices.json, so a clip added later gives the same person the same number.
    Returns how many people were heard."""
    file = folder / "voices.json"
    saved = read_json(file)
    saved = saved if isinstance(saved, dict) and isinstance(saved.get("who"), list) and isinstance(saved.get("prints"), list) else dict(who=[], prints=[])
    who, prints = saved["who"], np.array(saved["prints"], np.float32).reshape(-1, 512)
    spans, chunks = [], []
    with wave.open(str(folder / "audio.wav")) as w:
        sr, n = w.getframerate(), w.getnframes()
        for words in clips:
            for a, b in _pieces(words):
                s, e = words[a].s, words[b - 1].e
                if any(x[0] <= (s + e) / 2 <= x[1] for x in who):
                    continue
                spans.append((s, e))
                more = max(.05, (.8 - e + s) / 2)  # too short for a voice print: borrow from the sides
                s, e = max(0, s - more), e + more
                w.setpos(min(int(s * sr), n))
                chunks.append(np.frombuffer(w.readframes(int((e - s) * sr)), np.int16).astype(np.float32) / 32768)
    if chunks:
        parts = []
        for k in range(0, len(chunks), 16):
            if stop and stop():
                raise Cancelled()
            parts.append(brain.voices(chunks[k:k + 16]))
        v = np.concatenate(parts)
        if len(prints):
            sim = v @ prints.T
            label = sim.argmax(1)
        else:
            label = brain.cluster(v)
            prints = np.array([v[label == k].mean(0) for k in range(label.max() + 1)])
            prints /= np.maximum(np.linalg.norm(prints, axis=1, keepdims=True), 1e-9)
        who = sorted(who + [[round(s, 2), round(e, 2), int(k)] for (s, e), k in zip(spans, label)])
        write_json(file, dict(who=who, prints=[[round(float(x), 4) for x in p] for p in prints]))
    if who:
        mid = np.array([(a + b) / 2 for a, b, _ in who])
        for words in clips:
            for x in words:
                t = (x.s + x.e) / 2
                x.sp = next((k for a, b, k in who if a <= t <= b), who[int(np.abs(mid - t).argmin())][2])
            settle(words)
    return len(prints)


def settle(words: list[Word]) -> None:
    """A word or two in another voice in the middle of a sentence is a mistake of the model: nobody else spoke."""
    starts = [i for i in range(len(words)) if i == 0 or words[i].sp != words[i - 1].sp]
    for a, b in zip(starts, [*starts[1:], len(words)]):
        if words[b - 1].e - words[a].s >= .9:
            continue
        glued = [abs(words[i].s - words[i - 1].e) < .4 and words[i - 1].t.rstrip("\"'”’)")[-1:] not in ".?!…" if 0 < i < len(words) else False for i in (a, b)]
        if glued[0] or glued[1]:
            sp = words[a - 1].sp if glued[0] else words[b].sp
            for w in words[a:b]:
                w.sp = sp


def annotate(folder: Path, words: list[Word], stop=None) -> None:
    """Everything above for one clip, as much as the models allow. A failure only means plainer subtitles."""
    new = [w for w in words if w.sp < 0]
    if not new:
        return
    for what, go in (("emoji", lambda: emoji(words, stop)), ("speaker recognition", lambda: speakers(folder, [new], stop))):
        try:
            go()
        except Cancelled:
            raise
        except Exception as e:
            log.warning("%s: not available: %s", what, e)
