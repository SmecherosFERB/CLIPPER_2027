import numpy as np
import pytest

from clipper.finder import Finder, hook_score, make_title, overlap, sentences
from clipper.models import Find
from clipper.signals import HOP

GOOD = ("Nimeni nu îți spune asta despre bani. Am pierdut un milion de lei într-o zi. "
        "Trebuie să ai mereu o rezervă, pentru că altfel pierzi tot. De aceea asta este lecția.")
DULL = "Și atunci am mers acolo puțin. Era o zi obișnuită la birou. Am stat și am vorbit cu ei despre program. Apoi am plecat."


def speak(blocks, pause=1.2, wps=2.6):
    """Transcriere sintetică: cuvinte la ritm constant, pauză după fiecare propoziție."""
    t, out = 0.5, []
    for b in blocks:
        for w in b.split():
            out.append([round(t, 3), round(t + .9 / wps, 3), w])
            t += 1 / wps
            if w[-1] in ".?!":
                t += .35
        t += pause
    return out, t


def different(n):
    """Blocuri cu texte diferite între ele, ca într-un video adevărat."""
    a = "bani timp casă școală muzică sport munte mare câine carte film drum pâine vin soare ploaie".split()
    b = "simplu greu rapid scump ieftin vechi nou ciudat frumos periculos".split()
    return [f"De ce {a[k % 16]} pare atât de {b[k % 10]} pentru toți? Eu cred că {a[(k + 5) % 16]} schimbă {k + 3} lucruri importante. "
            f"Un prieten a găsit {a[(k + 9) % 16]} lângă {a[(k + 2) % 16]} și nimeni nu a crezut povestea {b[(k + 3) % 10]}." for k in range(n)]


def finder(blocks, heat=None, **kw):
    words, dur = speak(blocks)
    n = int(np.ceil(dur / HOP))
    e = np.full(n, .5, np.float32)
    return Finder(words, dur, e, None, heat(n) if heat else None, [], Find(**{"min_len": 10, "max_len": 30, **kw}))


def run(f):
    return f.select(f.score(f.candidates()))


def test_strong_moment_beats_dull_ones():
    f = finder([DULL, DULL, GOOD, DULL, DULL])
    best = run(f)[0]
    text = " ".join(w[2] for w in f.words if best.start - .01 <= w[0] < best.end)
    assert text.startswith("Nimeni nu îți spune")
    assert "secret" in best.reasons


@pytest.mark.parametrize("lo,hi", [(8, 15), (10, 30), (20, 40)])
def test_limits_and_no_overlap(lo, hi):
    f = finder([DULL, GOOD] * 6, min_len=lo, max_len=hi, count_mode="fixed", count=12)
    got = run(f)
    assert got
    assert all(lo <= c.end - c.start <= hi for c in got)
    assert all(overlap(a, b) <= .08 for i, a in enumerate(got) for b in got[:i])


def test_clips_start_and_end_on_sentences():
    f = finder([DULL, GOOD] * 4)
    starts, ends = {s.s for s in f.sents}, {s.e for s in f.sents}
    assert all(c.start in starts and c.end in ends for c in run(f))


def test_fixed_count_and_range():
    assert len(run(finder(different(16), count_mode="fixed", count=3))) == 3
    got = run(finder(different(16), range_start=40, range_end=120, count_mode="fixed", count=9))
    assert got and all(c.start >= 40 and c.end <= 120 for c in got)


def test_heatmap_moves_the_choice():
    blocks = [DULL] * 8
    f = finder(blocks, heat=lambda n: np.where(np.arange(n) > n * .75, 1., .1).astype(np.float32), count_mode="fixed", count=1)
    c = run(f)[0]
    assert c.start > f.duration * .6 and "replayed" in c.reasons


def test_query_prefers_topic():
    other = "Pisica mea doarme pe canapea toată ziua. Îi plac jucăriile și soarele. Mănâncă pește proaspăt dimineața. Se joacă mult seara."
    f = finder([GOOD, DULL, other, DULL, GOOD], query="pisică", count_mode="fixed", count=1)
    c = run(f)[0]
    assert "Pisica" in " ".join(w[2] for w in f.words if c.start - .01 <= w[0] < c.end)


def test_weight_zero_removes_signal():
    f = finder([DULL, GOOD] * 3, weights={"hook": 0})
    assert all("hook" not in c.parts for c in run(f))


def test_silent_video_uses_energy_peaks():
    n = 600
    e = np.full(n, .2, np.float32)
    e[300:308] = 1
    f = Finder([], n * HOP, e, None, None, [], Find(min_len=15, max_len=40, count_mode="fixed", count=1))
    c = run(f)[0]
    assert f.genre == "gaming" and c.start < 300 * HOP < c.end


def test_empty_and_very_short():
    assert run(Finder([], 3.0, np.zeros(6, np.float32), None, None, [], Find())) is not None
    assert sentences([]) == [] and make_title([]) == ""


def test_hook_scores_rank_sensibly():
    s = lambda t: hook_score(t)[0]
    assert s("Nimeni nu îți spune adevărul despre bani") > s("Mergem acolo cu mașina") > s("Da, ăăă, bine, deci")
    assert s("Why do 90% of startups fail?") > s("We went there with a car")


def test_repeated_passage_is_picked_once():
    f = finder([GOOD, *different(6), GOOD, *different(9)[6:]], count_mode="fixed", count=8)
    texts = [" ".join(w[2] for w in f.words if c.start - .01 <= w[0] < c.end) for c in run(f)]
    assert len(texts) > 1 and len(set(texts)) == len(texts)
    assert sum("milion" in t for t in texts) == 1


def test_title_continues_a_broken_sentence():
    words, _ = speak(["Informațiile mele", "despre bani sunt sigure."], pause=1.5)
    assert make_title(words) == "Informațiile mele despre bani sunt sigure"
