"""The selection algorithm.

1. Splits the transcript into sentences and generates every window that starts and ends at a sentence.
2. Scores each window on 5 criteria: hook, coherence, value, energy, audience.
3. Picks the best ones without overlaps, penalising clips that say the same thing.
Without speech (gaming, sports), windows are built around energy peaks.

With the meaning model (`embed`), sentences are also compared by what they say, in any language: where the topic changes,
which clips repeat an idea, how much an opening sounds like a hook, what matches the search. Without it, by shared words.
"""
from __future__ import annotations

import functools
import logging
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from . import lexicon as lx
from .models import Find
from .signals import HOP, rank01

log = logging.getLogger("clipper")
PARTS = ("hook", "flow", "value", "energy", "audience")
GENRES = {  # base weights per content type
    "talk": dict(hook=.30, flow=.22, value=.22, energy=.14, audience=.22),
    "tutorial": dict(hook=.24, flow=.26, value=.34, energy=.06, audience=.20),
    "comedy": dict(hook=.18, flow=.18, value=.06, energy=.40, audience=.28),
    "stream": dict(hook=.15, flow=.17, value=.08, energy=.30, audience=.60),  # people already reacted live: measured against their clips
    "story": dict(hook=.28, flow=.32, value=.16, energy=.16, audience=.20),
    "gaming": dict(hook=.10, flow=.08, value=.04, energy=.52, audience=.36),
    "sport": dict(hook=.06, flow=.06, value=.02, energy=.58, audience=.38),
}


@dataclass
class Sentence:
    a: int  # first word
    b: int  # after the last word
    s: float
    e: float
    text: str
    closed: bool  # ends with punctuation or a clear pause


@dataclass
class Cand:
    start: float
    end: float
    parts: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)
    score: float = 0.0
    vec: Counter = field(default_factory=Counter)
    i: int = -1
    j: int = -1
    title: str = ""
    ai: dict | None = None
    mean: np.ndarray | None = None  # the direction of its meaning


def _fresh(words: list[list], k: int) -> bool:
    """A sentence begins at word k although nothing ends the one before: "in his pocket What are you doing"."""
    if not 0 < k < len(words) - 1:
        return False
    w, last, after = words[k][2], words[k - 1][2], words[k + 1][2]
    return (w[:1].isupper() and not w[1:2].isupper() and last[-1:].isalnum() and w.lower().replace("’", "'").strip(",") in lx.FRESH
            and (not after[:1].isupper() or after.split("'")[0] == "I") and not last[:1].isupper())  # not in a name: "The Last of Us"


def sentences(words: list[list]) -> list[Sentence]:
    if not words:
        return []
    punct = sum(w[2][-1:] in ".?!…" for w in words) / len(words)
    gap_end = 0.8 if punct > 0.03 else 0.45  # without punctuation (automatic captions) we rely on pauses
    out: list[Sentence] = []

    def emit(a, b, closed):
        if b - a > 34 and words[b - 1][1] - words[a][0] > 14:  # too long: break at the largest pause in the middle
            lo, hi = a + (b - a) // 4, b - (b - a) // 4
            k = max(range(lo, hi), key=lambda x: words[x][0] - words[x - 1][1] + (0.25 if words[x - 1][2][-1:] in ",;:" else 0))
            gap = words[k][0] - words[k - 1][1]
            emit(a, k, gap > 0.3)
            emit(k, b, closed)
            return
        out.append(Sentence(a, b, words[a][0], words[b - 1][1], " ".join(w[2] for w in words[a:b]), closed))

    a = 0
    for i, w in enumerate(words):
        nxt = words[i + 1][0] if i + 1 < len(words) else math.inf
        stop = w[2].rstrip("\"'”’)")[-1:] in (".", "?", "!", "…") and not re.fullmatch(r"(?:\w\.)+|\d+\.|(?:mr|dr|ms|mrs|st|nr|dl|dna)\.", w[2], re.I)
        if stop or nxt - w[1] >= gap_end or _fresh(words, i + 1):
            emit(a, i + 1, True)
            a = i + 1
    if a < len(words):
        emit(a, len(words), True)
    return out


def hook_score(text: str) -> tuple[float, list[str]]:
    """How fast the opening grabs attention. `text` = the first ~4-5 seconds."""
    found = [(w, r) for rx, w, r in lx.HOOKS.values() if rx.search(text)]
    if lx.QUESTION.search(text):
        found.append((.8 if len(set(lx.tokens(text))) >= 3 else .5, "question"))  # "How are you?" is not a hook
    if lx.NUMBER.search(text):
        found.append((.45, "number"))
    found.sort(reverse=True)
    miss = 1.0
    for k, (w, _) in enumerate(found[:4]):
        miss *= 1 - w * (0.75 if k == 0 else 0.4)
    s = 0.22 + 0.78 * (1 - miss)
    if lx.WEAK.match(text):
        s -= .22
    elif lx.DANGLING.match(text):
        s -= .10
    fill = sum(lx.is_filler(w) for w in text.split())
    s -= .08 * fill
    return min(1, max(0, s)), [r for w, r in found if w >= .45][:2]


HOOKED = ("Nobody tells you the truth about this", "This is the biggest mistake people make", "I lost everything in one day", "Here is why you will never get rich",
          "The secret that changed my life", "You have been doing this wrong your whole life", "I was about to die", "What happened next shocked everyone",
          "Would you do this for a million dollars?", "This is the most dangerous thing in the world", "Stop doing this right now", "I have never told anyone this before",
          "Most people do not understand how this works", "The craziest thing that ever happened to me")
FLAT = ("Yes, okay, I agree with that", "So as I was saying before", "And then we went there and that was it", "Thank you for having me on the show", "Let me see what else we have here",
        "Okay, moving on to the next point", "That is what they said about it", "It was nice, we talked for a while", "Welcome back to the channel", "Um, I do not know, maybe")


def _idf(sents: list[Sentence]) -> tuple[list[Counter], dict]:
    bags = [Counter(lx.tokens(s.text)) for s in sents]
    df = Counter(t for b in bags for t in b)
    n = max(1, len(bags))
    return bags, {t: math.log(1 + n / c) for t, c in df.items()}


def _cos(a: Counter, b: Counter, idf: dict) -> float:
    if not a or not b:
        return 0.0
    num = sum(a[t] * b[t] * idf.get(t, 1) ** 2 for t in a.keys() & b.keys())
    if not num:
        return 0.0
    na = math.sqrt(sum((v * idf.get(t, 1)) ** 2 for t, v in a.items()))
    nb = math.sqrt(sum((v * idf.get(t, 1)) ** 2 for t, v in b.items()))
    return num / (na * nb)


@functools.lru_cache(maxsize=50_000)
def _stem(w: str) -> str:
    """Approximate stem, without diacritics: a typed "masina" finds "mașinile" in the transcript."""
    w = "".join(ch for ch in unicodedata.normalize("NFD", w) if not unicodedata.combining(ch))
    return w if len(w) < 5 else w[:max(4, len(w) - 2)]


def _win(cum: np.ndarray, s: float, e: float) -> float:
    a = min(len(cum) - 2, max(0, int(s / HOP)))
    b = min(len(cum) - 1, max(a + 1, int(math.ceil(e / HOP))))
    return float((cum[b] - cum[a]) / (b - a))


class Finder:
    def __init__(self, words: list[list], duration: float, energy: np.ndarray, react: np.ndarray | None,
                 heat: np.ndarray | None, cuts: list[float], find: Find, chapters: list | None = None, embed=None, fans: list | None = None, loved: str = "replayed", live: bool = False):
        self._grams = None
        self.words, self.duration, self.find = words, duration, find
        self.energy, self.react, self.heat, self.cuts = energy, react, heat, cuts
        self.chapters = [c[0] for c in chapters or [] if c[0] > 0]
        self.fans = sorted(x for x in fans or [] if x[1] > x[0])  # the clips made by viewers: start, end, views, title
        self.fans_top = max((x[2] for x in self.fans), default=0)
        self.proven = min(1.0, math.log10(1 + self.fans_top) / 3) if len(self.fans) >= 3 else 0.0  # how much their views can be trusted
        self.loved = loved  # what makes a moment stand out in `heat`
        self.sents = sentences(words)
        spoken = sum(w[1] - w[0] for w in words)
        self.talk = spoken > 0.18 * duration and len(self.sents) >= 4
        self.genre = find.genre if find.genre != "auto" else ("gaming" if not self.talk else "stream" if live else "talk")
        self.lo = max(0.0, find.range_start)
        self.hi = min(duration, find.range_end) if find.range_end > find.range_start else duration
        lo, hi = max(self.lo, find.skip_start), min(self.hi, duration - find.skip_end)
        if hi - lo >= max(find.min_len, .3 * (self.hi - self.lo)):  # on a short video we do not skip all of the content
            self.lo, self.hi = lo, hi
        self.vec = None
        if embed and self.talk:
            self._understand(embed)

    def _understand(self, embed) -> None:
        """What every sentence means, and what follows from it."""
        from .media import Cancelled
        wish = [[x.strip() for x in t.split(",") if x.strip()] for t in (self.find.query, self.find.avoid)]
        try:
            v = embed([s.text for s in self.sents] + list(HOOKED + FLAT) + wish[0] + wish[1])
        except Cancelled:
            raise
        except Exception as e:
            log.warning("the meaning model is not available, comparing words instead: %s", e)
            return
        n, h, f = len(self.sents), len(HOOKED), len(FLAT)
        self.vec, rest = v[:n], v[n:]
        near = np.sort(self.vec @ rest[:h].T, 1)[:, -3:].mean(1) - np.sort(self.vec @ rest[h:h + f].T, 1)[:, -3:].mean(1)
        self.pull = np.clip(.4 + 1.6 * near, 0, 1)  # how much each sentence sounds like an opening that stops the scroll
        rest = rest[h + f:]
        self._sem = [np.clip((self.vec @ q.T).max(1) / .55 - .45, 0, 1) if len(q) else None for q in (rest[:len(wish[0])], rest[len(wish[0]):])]
        took = np.array([max(.3, s.e - s.s) for s in self.sents], np.float32)
        self._cv = np.concatenate([np.zeros((1, v.shape[1]), np.float32), np.cumsum(self.vec * took[:, None], 0)])
        depth = np.array([0 if k in (0, n) else 1 - float(self._about(max(0, k - 4), k - 1) @ self._about(k, min(n, k + 4) - 1)) for k in range(n + 1)], np.float32)
        self.edge = rank01(depth)  # how clearly the topic changes before each sentence
        self.edge[[0, n]] = 1

    def _about(self, i: int, j: int) -> np.ndarray:
        m = self._cv[j + 1] - self._cv[i]
        return m / max(1e-9, float(np.linalg.norm(m)))

    # -- generation -------------------------------------------------------------

    def candidates(self) -> list[Cand]:
        c = self._speech() if self.talk else []
        if not self.talk or self.genre in ("gaming", "sport"):
            c += self._peaks()
        if not c:
            c = self._fallback()
        return c + self._fan_windows()

    def _fan_windows(self) -> list[Cand]:
        """The most watched clips of the viewers, moved to where sentences begin and end. Their moments can be short of words or have long pauses, which the other ways avoid."""
        import bisect
        f, S, out, seen = self.find, self.sents, [], []
        starts, ends = [x.s for x in S], [x.e for x in S]
        for a, b, *_ in sorted(self.fans, key=lambda x: -x[2]):
            if len(seen) >= 60:
                break
            if any(min(b, y) - max(a, x) > .5 * (b - a) for x, y in seen):
                continue
            seen.append((a, b))
            i, j = bisect.bisect_right(starts, a + 1) - 1, bisect.bisect_left(ends, b - 1)
            for s in {max(0, i - 1), max(0, i), i + 1}:
                for e in {j - 1, j, j + 1}:
                    if s <= e < len(S) and self.lo <= S[s].s and S[e].e <= self.hi and f.min_len <= S[e].e - S[s].s <= f.max_len and S[s].s < b and S[e].e > a:
                        out.append(Cand(S[s].s, S[e].e, i=s, j=e))
            if not any(min(b, c.end) - max(a, c.start) > .7 * (b - a) for c in out[-9:]):
                long = min(f.max_len, max(f.min_len, b - a))
                s, e = self._snap(max(self.lo, b - long), min(self.hi, max(b, self.lo + long)), (a + b) / 2)
                if self.lo <= s and e <= self.hi and e - s >= min(f.min_len, self.hi - self.lo) - .5:
                    out.append(Cand(s, e))
        return out

    def _speech(self) -> list[Cand]:
        S, f = self.sents, self.find
        out = []
        for i, s in enumerate(S):
            if s.s < self.lo or (s.b - s.a) < 2:
                continue
            for j in range(i, len(S)):
                d = S[j].e - s.s
                if d > f.max_len or S[j].e > self.hi:
                    break
                if j > i and S[j].s - S[j - 1].e > 12:  # a long pause means another sequence
                    break
                if d >= f.min_len:
                    out.append(Cand(s.s, S[j].e, i=i, j=j))
        return out

    def _peaks(self) -> list[Cand]:
        f = self.find
        sig = self.energy.copy()
        if self.heat is not None:
            sig = 0.6 * sig + 0.4 * rank01(self.heat)
        target = f.min_len + 0.35 * (f.max_len - f.min_len)
        out = []
        order = np.argsort(-sig)
        used = np.zeros(len(sig), bool)
        for k in order[: max(200, len(sig) // 4)]:
            t = (k + .5) * HOP
            if used[k] or not self.lo <= t <= self.hi:
                continue
            used[max(0, k - int(4 / HOP)): k + int(4 / HOP)] = True
            for frac in (.45, .62):  # the peak falls after the middle: context is needed before it
                s = min(max(self.lo, t - target * frac), max(self.lo, self.hi - target))
                e = min(self.hi, s + target)
                s, e = self._snap(s, e, t)
                if e - s >= min(f.min_len, self.hi - self.lo) - .5:
                    out.append(Cand(s, e))
        return out

    def _snap(self, s: float, e: float, peak: float) -> tuple[float, float]:
        """Moves the edges to a nearby frame cut, without leaving the limits or cutting a word."""
        for c in self.cuts:
            if abs(c - s) < 2 and c < peak - 1 and self.find.min_len <= e - c <= self.find.max_len:
                s = c + .04
                break
        for c in self.cuts:
            if abs(c - e) < 2 and c > peak + 1 and self.find.min_len <= c - s <= self.find.max_len:
                e = c - .04
                break
        for w in self.words:
            if w[0] < s < w[1]:
                s = max(0, w[0] - .05)
            if w[0] < e < w[1]:
                e = min(self.duration, w[1] + .1)
        return s, e

    def _fallback(self) -> list[Cand]:
        f, out, t = self.find, [], self.lo
        size = min(max(f.min_len, (f.min_len + f.max_len) / 2), self.hi - self.lo)
        while t + size <= self.hi + .01 and size > 1:
            out.append(Cand(t, t + size))
            t += max(1, size / 2)
        return out

    # -- scoring ------------------------------------------------------------------

    def _interest(self, idf: dict) -> np.ndarray:
        """How well each sentence holds attention: what it says, how fast and with how much energy. Percentiles within its video."""
        S = self.sents
        cum = np.concatenate([[0], np.cumsum(self.energy)])
        dur = np.array([max(.3, s.e - s.s) for s in S])
        pace = np.array([s.b - s.a for s in S]) / dur
        info = np.array([sum(idf[t] for t in set(lx.tokens(s.text))) for s in S]) / np.sqrt(dur + 2)
        loud = np.array([_win(cum, s.s, s.e) for s in S])
        hook = np.array([hook_score(s.text)[0] for s in S])
        return .35 * rank01(info) + .25 * rank01(loud) + .2 * rank01(pace) + .2 * rank01(hook)

    def _hold(self, c: Cand, cum_i: np.ndarray, cum_t: np.ndarray) -> float:
        """The weakest quarter of the clip: that is where people leave, however good the rest is. Long pauses count as weakness."""
        S, cuts = self.sents, [c.start + (c.end - c.start) * k / 4 for k in range(5)]
        worst = 1.0
        a = c.i
        for q in range(4):
            b = a
            while b < c.j and S[b].e < cuts[q + 1]:
                b += 1
            spoken = cum_t[b + 1] - cum_t[a]
            span = max(.5, S[b].e - S[a].s)
            worst = min(worst, float((cum_i[b + 1] - cum_i[a]) / max(.1, spoken)) * min(1, .4 + .75 * spoken / span))
            a = b
        return worst

    def score(self, cands: list[Cand]) -> list[Cand]:
        if not cands:
            return []
        bags, idf = _idf(self.sents)
        cum_e = np.concatenate([[0], np.cumsum(self.energy)])
        hr = rank01(self.heat) if self.heat is not None else None
        cum_h = np.concatenate([[0], np.cumsum(hr)]) if hr is not None else None
        S = self.sents
        openers = {}
        cw = {k: getattr(self.find.weights, k) for k in PARTS}
        base = GENRES[self.genre]
        w = {k: base[k] * cw[k] for k in PARTS}
        if cum_h is None:
            w["audience"] = 0.0
        w["audience"] *= 1 + 3.5 * self.proven  # people already chose: more than any guess of ours
        if not self.talk:
            w["value"] = 0.0
        total = sum(w.values()) or 1.0
        if sum(w.values()) == 0:
            w = {k: 1.0 for k in PARTS}
            total = len(PARTS)
        q = {_stem(t) for t in lx.tokens(self.find.query)}

        # information density, as percentiles between windows
        dens = np.zeros(len(cands), np.float32)
        for n, c in enumerate(cands):
            if c.i < 0:
                continue
            c.vec = sum_bags(bags, c.i, c.j)
            rare = sum(sorted((idf[t] for t in c.vec), reverse=True)[:40])
            dens[n] = rare / math.sqrt(max(5, c.end - c.start))
        dr = rank01(dens)
        hold = np.full(len(cands), .5, np.float32)
        if any(c.i >= 0 for c in cands):
            inter = self._interest(idf)
            took = np.array([s.e - s.s for s in S])
            cum_i, cum_t = (np.concatenate([[0], np.cumsum(x)]) for x in (inter * took, took))
            for n, c in enumerate(cands):
                if c.i >= 0:
                    hold[n] = self._hold(c, cum_i, cum_t)
            hold = rank01(hold)
        avoid = {_stem(t) for t in lx.tokens(self.find.avoid)}

        for n, c in enumerate(cands):
            c.reasons = []
            p = {}
            dur = c.end - c.start
            if c.i >= 0:
                if c.i not in openers:
                    h, why = hook_score(self._opening(c.start))
                    if self.vec is not None:
                        pull = max(self.pull[c.i], .8 * self.pull[c.i + 1] if c.i < c.j else 0)
                        h = min(1, max(0, h + .4 * (float(pull) - .4)))
                        if pull > .75 and not why:
                            why = ["intrigue"]
                    openers[c.i] = h, why
                h, why = openers[c.i]
                c.reasons += why
                e3 = _win(cum_e, c.start, c.start + 3)
                p["hook"] = .8 * h + .2 * e3
                p["flow"], r = self._flow(c, bags, idf)
                c.reasons += r
                text = " ".join(S[k].text for k in range(c.i, c.j + 1))
                per_min = 60 / dur
                adv = min(1, len(lx.ADVICE.findall(text)) * per_min / 8)
                emo = min(1, len(lx.EMOTION.findall(text)) * per_min / 5)
                num = min(1, len(lx.NUMBER.findall(text)) * per_min / 6)
                p["value"] = min(1, .5 * float(dr[n]) + .22 * adv + .2 * emo + .12 * num)
                if p["value"] > .72:
                    c.reasons.append("dense")
                if emo > .6:
                    c.reasons.append("emotion")
            else:
                p["hook"] = _win(cum_e, c.start, c.start + 3)
                p["flow"] = .6
                p["value"] = .5
            a, b = int(c.start / HOP), max(int(c.start / HOP) + 1, int(math.ceil(c.end / HOP)))
            seg = self.energy[a:b]
            peak = float(np.sort(seg)[-max(1, len(seg) // 6):].mean()) if len(seg) else 0
            p["energy"] = .45 * _win(cum_e, c.start, c.end) + .55 * peak
            if self.react is not None and len(self.react[a:b]) and float(self.react[a:b].max()) > .3:
                c.reasons.append("reaction")
            elif p["energy"] > .78:
                c.reasons.append("energy")
            if cum_h is not None:
                hh = hr[a:b]
                p["audience"] = .5 * _win(cum_h, c.start, c.end) + .5 * (float(hh.max()) if len(hh) else 0)
                seen = 0.0
                if self.proven:
                    seen = self._watched(c)
                    p["audience"] = (1 - .6 * self.proven) * p["audience"] + .6 * self.proven * seen
                if p["audience"] > .85 or seen > .6:
                    by = len(self.clipped(c))
                    c.reasons.insert(0, f"clipped:{by}" if by else self.loved)
            raw = sum(w[k] * p.get(k, 0) for k in PARTS) / total
            raw *= self._length_fit(dur)
            raw *= .92 + .16 * float(hold[n])  # no dead stretches in the middle
            if hold[n] > .85:
                c.reasons.append("steady")
            promo = len(lx.PROMO.findall(text)) if c.i >= 0 else 0
            if promo:
                raw *= .84 if promo == 1 else .7
            if avoid and c.i >= 0 and (self._query(c, avoid, idf) or self._means(c, 1) > .75):
                raw *= .35
            if q:
                hit = max(self._query(c, q, idf), self._means(c, 0))
                raw = raw * (.55 + .2 * min(1, hit)) + .35 * min(1, hit)
                if hit > .4:
                    c.reasons.insert(0, "topic")
            c.parts = {k: p[k] for k in PARTS if k in p and w[k] > 0}
            c.score = raw
            c.reasons = list(dict.fromkeys(c.reasons))[:4]
        return cands

    def _watched(self, c: Cand) -> float:
        """The most watched clip of a viewer that is inside this one, against the most watched of all."""
        most = max((x[2] for x in self._near(c) if min(x[1], c.end) - max(x[0], c.start) > .7 * min(x[1] - x[0], 40)), default=0)
        return math.log1p(most) / math.log1p(self.fans_top)

    def _near(self, c: Cand) -> list:
        """The clips of viewers that start around this one."""
        import bisect
        a, b = bisect.bisect_left(self.fans, c.start - 90, key=lambda x: x[0]), bisect.bisect_right(self.fans, c.end, key=lambda x: x[0])
        return self.fans[a:b]

    def clipped(self, c: Cand) -> list:
        """The clips made by viewers of which this one holds most, the most watched first."""
        return sorted((x for x in self._near(c) if min(x[1], c.end) - max(x[0], c.start) > .6 * min(x[1] - x[0], c.end - c.start)), key=lambda x: -x[2])

    def _opening(self, start: float, seconds: float = 4.5) -> str:
        import bisect
        k = bisect.bisect_left(self._starts, start - .01)
        out = []
        while k < len(self.words) and self.words[k][0] < start + seconds:
            out.append(self.words[k][2])
            k += 1
        return " ".join(out)

    @property
    def _starts(self):
        if not hasattr(self, "_st"):
            self._st = [w[0] for w in self.words]
        return self._st

    def _flow(self, c: Cand, bags, idf) -> tuple[float, list[str]]:
        S = self.sents
        first, last = S[c.i], S[c.j]
        prev_gap = first.s - S[c.i - 1].e if c.i else 3
        next_gap = S[c.j + 1].s - last.e if c.j + 1 < len(S) else 3
        s, why = .42, []
        prev_closed = S[c.i - 1].closed if c.i else True
        s += .1 if prev_closed else -.18
        s += .08 * min(1, prev_gap / .8)
        s += .1 if last.closed else -.22
        s += .12 * min(1, next_gap / .9)
        if lx.DANGLING.match(first.text):
            s -= .16
        if lx.PAYOFF.search(last.text) or (c.j > c.i and lx.PAYOFF.search(S[c.j - 1].text)):
            s += .12
            why.append("payoff")
        if last.text.rstrip().endswith("?"):
            s -= .12  # ends with an unanswered question
        if self.react is not None:
            k = int(last.e / HOP)
            if len(self.react[k:k + 5]) and float(self.react[k:k + 5].max()) > .25:
                s += .1
                why.append("punchline")
        # a change of topic is good at the edges, bad inside
        n = c.j - c.i + 1
        if n >= 4 and self.vec is not None:
            mid = c.i + n // 2
            s += .16 * min(1, max(0, 1.6 * float(self._about(c.i, mid - 1) @ self._about(mid, c.j)) - .2))
        elif n >= 4:
            mid = c.i + n // 2
            s += .16 * min(1, 3 * _cos(sum_bags(bags, c.i, mid - 1), sum_bags(bags, mid, c.j), idf))
        if self.vec is not None:
            s += .08 * (float(self.edge[c.i]) - .5) + .08 * (float(self.edge[c.j + 1]) - .5)
        if any(c.start + 3 < ch < c.end - 3 for ch in self.chapters):
            s -= .18
        elif any(abs(ch - c.start) < 3 for ch in self.chapters):
            s += .06
        if s > .8:
            why.append("complete")
        return min(1, max(0, s)), why

    def _length_fit(self, d: float) -> float:
        """Mild preference for 25-50 s (the median of viral clips), within the limits chosen by the user."""
        a, b = self.find.min_len, self.find.max_len
        if self.find.prefer != "auto" and b > a:
            x = min(1, max(0, (d - a) / (b - a)))
            return 1 - .18 * (x if self.find.prefer == "short" else 1 - x)
        lo, hi = max(self.find.min_len, 22), min(self.find.max_len, 50)
        if lo > hi:
            return 1.0
        if lo <= d <= hi:
            return 1.0
        off = (lo - d) / lo if d < lo else (d - hi) / hi
        return 1 - .10 * min(1, off)

    def _means(self, c: Cand, which: int) -> float:
        """How close the clip is in meaning to the topic wanted (0) or unwanted (1): its best third counts."""
        if self.vec is None or c.i < 0 or self._sem[which] is None:
            return 0.0
        x = np.sort(self._sem[which][c.i:c.j + 1])
        return float(x[-max(1, len(x) // 3):].mean())

    def _query(self, c: Cand, q: set, idf: dict) -> float:
        if c.i < 0:
            return 0.0
        have = Counter()
        for t, n in c.vec.items():
            have[_stem(t)] += n
        cov = sum(1 for t in q if t in have or (len(t) >= 4 and any(len(h) >= 4 and (h.startswith(t) or t.startswith(h)) for h in have))) / len(q)
        return cov

    # -- selection -----------------------------------------------------------------

    def select(self, cands: list[Cand]) -> list[Cand]:
        f = self.find
        if not cands:
            return []
        _, idf = _idf(self.sents)
        span = self.hi - self.lo
        limit = f.count if f.count_mode == "fixed" else int(min(20, max(3, round(span / 60 / 1.6))))
        pool = sorted(cands, key=lambda c: -c.score)[:1500]
        chosen: list[Cand] = []
        best = pool[0].score
        while pool and len(chosen) < limit:
            top = max(pool, key=lambda c: c.score - self._dup(c, chosen, idf))
            if f.count_mode == "auto" and len(chosen) >= 1 and top.score < best * .72:
                break
            chosen.append(top)
            repeats = self._repeats(top)
            pool = [c for c in pool if overlap(c, top) <= .08 and not repeats(c)]
        if f.count_mode == "fixed" and len(chosen) < limit:
            chosen = self._fill(chosen, sorted(cands, key=lambda c: -c.score)[:1500], limit)
        for c in chosen:
            c.score = calibrate(c.score)
        chosen = [c for c in chosen if c.score >= f.min_score]
        return sorted(chosen, key=lambda c: -c.score)

    def _fill(self, chosen: list[Cand], pool: list[Cand], limit: int) -> list[Cand]:
        """A fixed number was requested and not reached: one clip in the middle can block two. Swap it if more fit that way."""
        def grow(kept: list[Cand]) -> list[Cand]:
            out = list(kept)
            for c in pool:
                if len(out) >= limit:
                    break
                if all(overlap(c, o) <= .08 for o in out) and not any(self._repeats(o)(c) for o in out):
                    out.append(c)
            return out
        for _ in range(4):
            tries = [grow([o for o in chosen if o is not c]) for c in chosen]
            best = max(tries, key=lambda t: (len(t), sum(c.score for c in t)), default=chosen)
            if len(best) <= len(chosen) or len(chosen) >= limit:
                break
            chosen = best
        return chosen

    def _repeats(self, top: Cand):
        """Tells whether a candidate repeats much of `top` word for word (teaser at the start, repeats)."""
        import bisect
        if self._grams is None:
            w = [re.sub(r"\W", "", x[2].lower()) for x in self.words]
            self._grams = list(zip(w, w[1:], w[2:], w[3:]))
        g = self._grams

        def span(c):
            return bisect.bisect_left(self._starts, c.start - .01), min(len(g), bisect.bisect_left(self._starts, c.end - .01) - 3)
        a, b = span(top)
        own = set(g[a:max(a, b)])
        hits = np.concatenate([[0], np.cumsum([x in own for x in g])]) if len(own) >= 8 else None

        def check(c):
            if hits is None:
                return False
            i, j = span(c)
            return j - i > 0 and hits[j] - hits[i] > .4 * min(j - i, b - a)
        return check

    def _dup(self, c: Cand, chosen: list[Cand], idf: dict) -> float:
        if not chosen or not self.find.spread:
            return 0.0
        if self.vec is not None and c.i >= 0:
            if c.mean is None:
                c.mean = self._about(c.i, c.j)
            sim = max(max(0.0, 1.8 * float(c.mean @ (o.mean if o.mean is not None else self._about(o.i, o.j))) - .8) if o.i >= 0 else 0.0 for o in chosen)
        else:
            sim = max(_cos(c.vec, o.vec, idf) for o in chosen) if c.vec else 0.0
        near = max(math.exp(-gap(c, o) / 30) for o in chosen)
        return self.find.spread * (.22 * sim + .05 * near)

    def pad(self, start: float, end: float) -> tuple[float, float]:
        """A little air at the edges without catching neighbouring words; keeps the laughter/applause at the end."""
        import bisect
        W = self.words
        a = bisect.bisect_left(self._starts, start - .01)
        prev_e = W[a - 1][1] if 0 < a <= len(W) else 0
        b = bisect.bisect_left(self._starts, end - .001)
        next_s = W[b][0] if b < len(W) else self.duration
        s = max(start - .15, min(start, prev_e + .02), 0)
        tail = .35
        if self.react is not None:
            k = int(end / HOP)
            r = self.react[k:k + 5]
            if len(r) and float(r.max()) > .25:
                tail = 1.6
        e = min(end + tail, max(end, next_s - .04), self.duration)
        return round(s, 3), round(e, 3)

    def settle(self, wav, s: float, e: float, words) -> tuple[float, float]:
        """Places the edges in the real pause between words, at most up to the middle of the neighbouring words."""
        import bisect

        from .signals import quiet_point
        if not words:
            return s, e
        mid = [(w[0] + w[1]) / 2 for w in self.words]
        first, last = (words[0][0] + words[0][1]) / 2, (words[-1][0] + words[-1][1]) / 2
        k, n = bisect.bisect_left(mid, first - .05) - 1, bisect.bisect_right(mid, last + .05)
        before, after = mid[k] if k >= 0 else 0, mid[n] if n < len(mid) else self.duration
        s = quiet_point(wav, s, max(before, s - .3), min(words[0][0] + .06, s + .3)) if s > 0 else s
        e = quiet_point(wav, e, max(words[-1][1] - .06, e - .3), min(after, e + .3)) if e < self.duration else e
        return s, e

    def curve(self, cands: list[Cand], points: int = 400) -> list[float]:
        """Potential curve for the interface: how good is the best clip passing through each moment."""
        n = min(points, max(20, int(self.duration)))
        y = np.zeros(n)
        step = self.duration / n
        for c in cands:
            a, b = int(c.start / step), min(n, int(math.ceil(c.end / step)))
            np.maximum(y[a:b], c.score, out=y[a:b])
        idx = np.minimum(len(self.energy) - 1, ((np.arange(n) + .5) * step / HOP).astype(int))
        local = self.energy[idx]
        if self.heat is not None:
            local = .5 * local + .5 * rank01(self.heat)[idx]
        if y.max() > y.min():
            y = (y - y.min()) / (y.max() - y.min())
        z = .6 * y + .4 * local
        return [round(float(v), 3) for v in z]


def calibrate(raw: float) -> int:
    """0..1 -> 0..99. The average of videos falls around 55-65, the peaks around 85-95."""
    return int(round(99 / (1 + math.exp(-7.0 * (raw - .52)))))


def sum_bags(bags: list[Counter], i: int, j: int) -> Counter:
    c = Counter()
    for k in range(i, j + 1):
        c.update(bags[k])
    return c


def overlap(a: Cand, b: Cand) -> float:
    inter = min(a.end, b.end) - max(a.start, b.start)
    return max(0.0, inter) / min(a.end - a.start, b.end - b.start)


def gap(a: Cand, b: Cand) -> float:
    return max(0.0, max(a.start, b.start) - min(a.end, b.end))


# -- publishing texts, without AI ----------------------------------------------


def make_title(words: list[list], limit: int = 9, embed=None) -> str:
    return (make_titles(words, limit, embed, 1) or [""])[0]


def make_titles(words: list[list], limit: int = 9, embed=None, most: int = 4) -> list[str]:
    """The best titles, strongest first: the strongest hook among the first 3 sentences, shortened to the length of a title.
    With the meaning model, any sentence of the clip that says what the clip is about can win."""
    whole = re.compile(r"[.?!][\"'”’)]*$")
    texts: list[str] = []
    for x in sentences(words)[:16 if embed else 4]:
        if texts and not whole.search(texts[-1]) and len(texts[-1].split()) < 6:
            texts[-1] += " " + x.text  # sentence broken by a pause
        else:
            texts.append(x.text)
    if not texts:
        return []
    def rate(x):
        ws = [w.lower().strip(",.?!") for w in x.split()]
        stutter = len(ws) - 1 - len(set(zip(ws, ws[1:])))  # "I didn't, I didn't": the same two words again
        return hook_score(x)[0] - .25 * min(2, stutter) + (.1 if 4 <= len(x.split()) <= 12 else 0) + (.12 if whole.search(x) else 0)
    best = [rate(x) for x in texts]
    if embed and len(texts) > 1:
        try:
            v = embed(texts + list(HOOKED))
            t, h = v[:len(texts)], v[len(texts):]
            mid = t.mean(0)
            for k, x in enumerate(texts):
                fits = 4 <= len(x.split()) <= limit + 3 and whole.search(x) and not lx.DANGLING.match(x)
                best[k] += .5 * float(t[k] @ mid) + .5 * float(np.sort(t[k] @ h.T)[-3:].mean()) - (.05 * min(k, 6) if fits else .6 if k > 2 else 0)
        except Exception as e:
            log.info("title without the meaning model: %s", e)
            texts, best = texts[:3], best[:3]
    if most == 1 and not embed:
        texts, best = texts[:3], best[:3]
    order = sorted(range(len(texts)), key=lambda k: -best[k])
    out: list[str] = []
    for k in order:
        t = _shorten(texts[k], limit)
        said = set(t.lower().split())
        if not t or (most > 1 and len(said) < 3) or any(len(said & (o := set(x.lower().split()))) > .6 * len(said | o) for x in out):
            continue  # nothing, too little or almost the same words again
        out.append(t)
        if len(out) == most:
            break
    return out


def _shorten(text: str, limit: int) -> str:
    t = re.sub(r"^(?:and|so|but|well|yeah|și|si|deci|dar|păi|pai|y|pero|bueno)[, ]+", "", text, flags=re.I)
    ws = [w for w in t.split() if not lx.is_filler(w)]
    if len(ws) > limit:
        cut = next((k + 1 for k in range(limit - 1, 3, -1) if ws[k][-1:] in ",;:"), limit)
        while cut > 3 and (ws[cut - 1].lower().strip(",;:") in lx.STOP or (ws[cut - 1][-1:].isalnum() and ws[cut - 1].istitle() and ws[cut].istitle())):
            cut -= 1  # not after "in", nor in the middle of a name: "New…"
        ws = ws[:cut]
        ws[-1] = ws[-1].rstrip(",;:.") + "…"
    t = " ".join(ws).rstrip(".,;:")
    return t[:1].upper() + t[1:]


def make_tags(words: list[list], genre: str) -> list[str]:
    c = Counter(lx.tokens(" ".join(w[2] for w in words)))
    top = [t for t, _ in sorted(c.items(), key=lambda x: (-x[1] * min(len(x[0]), 9), x[0])) if len(t) > 3][:5]
    base = {"gaming": ["gaming", "gameplay"], "sport": ["sport", "highlights"], "comedy": ["funny", "comedy"],
            "tutorial": ["howto", "tips"], "stream": ["streamer", "livestream"], "story": ["storytime"], "talk": ["podcast"]}.get(genre, [])
    return list(dict.fromkeys(top + base + ["fyp", "viral"]))[:9]
