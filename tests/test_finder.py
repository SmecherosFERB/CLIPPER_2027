import numpy as np
import pytest

from clipper import lexicon as lx
from clipper.finder import Cand, Finder, hook_score, make_title, overlap, sentences
from clipper.models import Find
from clipper.signals import HOP

GOOD = ("Nimeni nu îți spune asta despre bani. Am pierdut un milion de lei într-o zi. "
        "Trebuie să ai mereu o rezervă, pentru că altfel pierzi tot. De aceea asta este lecția.")
DULL = "Și atunci am mers acolo puțin. Era o zi obișnuită la birou. Am stat și am vorbit cu ei despre program. Apoi am plecat."


def speak(blocks, pause=1.2, wps=2.6):
    """Synthetic transcript: words at a steady pace, a pause after every sentence."""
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
    """Blocks with different texts, as in a real video."""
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


def _finder(blocks, **find):
    words, dur = speak(blocks)
    n = int(np.ceil(dur / HOP)) + 1
    return Finder(words, dur, np.full(n, .5, np.float32), None, None, [], Find(genre="talk", **find)), words, dur


def test_avoid_pushes_a_topic_away():
    blocks = [DULL, GOOD, DULL, GOOD.replace("bani", "politică").replace("lei", "voturi")]
    f, words, _ = _finder(blocks, min_len=8, max_len=20, count_mode="fixed", count=1, avoid="politica, politică")
    top = f.select(f.score(f.candidates()))[0]
    assert "politică" not in " ".join(w[2] for w in words if top.start <= w[0] < top.end)


def test_intro_and_outro_are_skipped():
    f, _, dur = _finder([GOOD] + different(12) + [GOOD], min_len=8, max_len=20, count_mode="fixed", count=6, skip_start=25, skip_end=25)
    got = f.select(f.score(f.candidates()))
    assert got and all(c.start >= 25 and c.end <= dur - 25 for c in got)
    f, _, _ = _finder([GOOD, DULL], min_len=8, max_len=20, skip_start=600)
    assert f.candidates()  # on a video shorter than the intro we are not left with nothing


def test_preferred_length():
    size = {}
    for p in ("short", "long"):
        f, _, _ = _finder(different(16), min_len=10, max_len=60, count_mode="fixed", count=4, prefer=p)
        size[p] = np.mean([c.end - c.start for c in f.select(f.score(f.candidates()))])
    assert size["short"] < size["long"]


def test_dead_middle_holds_worse():
    d = different(8)
    f, _, _ = _finder([d[0] + d[1] + "Și da. Mda. Păi da. Ei bine. Așa. Da da. Mda așa. Păi așa. " + d[2] + d[3], d[4] + d[5] + d[6] + d[7]], min_len=8, max_len=200)
    idf = {t: 1.0 for s in f.sents for t in lx.tokens(s.text)}
    inter, took = f._interest(idf), np.array([s.e - s.s for s in f.sents])
    cum_i, cum_t = (np.concatenate([[0], np.cumsum(v)]) for v in (inter * took, took))
    gap = next(k for k in range(1, len(f.sents)) if f.sents[k].s - f.sents[k - 1].e > 1.4)
    flat, lively = Cand(f.sents[0].s, f.sents[gap - 1].e, i=0, j=gap - 1), Cand(f.sents[gap].s, f.sents[-1].e, i=gap, j=len(f.sents) - 1)
    assert f._hold(flat, cum_i, cum_t) < f._hold(lively, cum_i, cum_t)


@pytest.mark.parametrize("text", ["Don't forget to subscribe!", "Nu uitați să vă abonați.", "Dați un like dacă vă place", "How can we find this on iTunes?", "Link în descriere"])
def test_promo_is_recognised(text):
    assert lx.PROMO.search(text)


@pytest.mark.parametrize("text", ["I like you", "Am un abonament la sală", "The code was broken", "He is on the bell tower"])
def test_normal_talk_is_not_promo(text):
    assert not lx.PROMO.search(text)


def test_topics_match_without_diacritics():
    blocks = [DULL, "Mașinile electrice costă enorm. Eu am dat 40 de mii pe una și m-am păcălit singur. Bateria a murit în doi ani.", DULL, GOOD]
    for q in ("masina", "MAȘINĂ"):
        f, words, _ = _finder(blocks, min_len=6, max_len=20, count_mode="fixed", count=1, query=q)
        top = f.select(f.score(f.candidates()))[0]
        assert "Mașinile" in " ".join(w[2] for w in words if top.start - .1 <= w[0] < top.end), q


def test_clip_edges_move_into_the_real_pause(tmp_path):
    import wave

    from clipper.signals import quiet_point
    sr = 16000
    t = np.arange(4 * sr) / sr
    x = .3 * np.sin(2 * np.pi * 220 * t)
    x[(t > 2.0) & (t < 2.12)] *= .001  # the real pause; the transcript would say 1.85
    f = tmp_path / "a.wav"
    with wave.open(str(f), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
        w.writeframes((x * 32767).astype(np.int16).tobytes())
    assert 2.0 < quiet_point(f, 1.85, 1.6, 2.15) < 2.12
    assert quiet_point(f, 3.0, 2.8, 3.2) == 3.0  # no pause, stays where it was
    assert quiet_point(f, 3.99, 3.9, 4.5) == 3.99
    assert quiet_point(f, 9, 8.9, 9.2) == 9


def test_voice_detector_ignores_tones_and_bad_files(tmp_path):
    import wave

    from clipper.signals import voice
    f = tmp_path / "ton.wav"
    x = .3 * np.sin(2 * np.pi * 440 * np.arange(3 * 16000) / 16000)
    with wave.open(str(f), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes((x * 32767).astype(np.int16).tobytes())
    assert sum(b - a for a, b in voice(f, 0, 3)) < .5
    assert voice(f, 10, 12) == ()
    (tmp_path / "stricat.wav").write_bytes(b"nu e sunet")
    assert voice(tmp_path / "stricat.wav", 0, 3) == ()


def test_titles_do_not_cut_a_name_in_half():
    from clipper.finder import _shorten
    assert _shorten("Came out of my experience actually working in New Orleans for a while", 9) == "Came out of my experience actually working…"
    assert _shorten("THIS IS HOW WE BUILT THE WHOLE THING IN ONE DAY", 9).count(" ") >= 6
    assert _shorten("We went to New York with friends and stayed there", 9) == "We went to New York with friends and stayed…"


def test_more_titles_to_choose_from():
    from clipper.finder import make_titles
    words, t = [], 0.0
    for x in "Why do most people never save money? The truth is that nobody taught them. Um. I lost everything in one single night. And then I started again from zero.".split():
        words.append([t, t + .3, x])
        t += .35 + (.5 if x[-1] in ".?" else 0)
    got = make_titles(words)
    assert 2 <= len(got) <= 4 and len(set(got)) == len(got) and got[0] == "Why do most people never save money?" and "Um" not in got
    assert make_title(words) == got[0] and make_titles([]) == []


def test_what_viewers_clipped_comes_first():
    f = finder(different(16), count_mode="fixed", count=2)
    s = f.sents[24]
    fans = [[s.s + .4, s.s + 9, 5000, "the moment"], [40, 50, 2, ""], [60, 70, 1, ""]]
    g = finder(different(16), count_mode="fixed", count=2, heat=lambda n: np.linspace(0, 1, n, dtype=np.float32))
    g = Finder(g.words, g.duration, g.energy, None, g.heat, [], g.find, fans=fans)
    best = run(g)[0]
    assert best.start <= s.s + .5 and best.end >= s.s + 8 and any(r.startswith("clipped:") for r in best.reasons)
    assert overlap(best, run(f)[0]) < 1 and g.proven == 1


def test_moment_of_viewers_without_words_is_kept():
    words, dur = speak(different(8))
    words = [w for w in words if not 60 < w[0] < 95]  # a long silent stretch, where something was seen
    n = int(np.ceil(dur / HOP))
    fans = [[66, 90, 9000, "that jump"], [5, 15, 3, ""], [20, 30, 2, ""]]
    f = Finder(words, dur, np.full(n, .5, np.float32), None, np.full(n, .5, np.float32), [], Find(min_len=10, max_len=30, count_mode="fixed", count=2), fans=fans)
    assert any(min(c.end, 90) - max(c.start, 66) > 20 for c in run(f))


def test_forgotten_full_stops():
    text = "it was in his pocket What are you doing there I play The Last of Us and Then we go home on Monday He is late".split()
    words = [[k * .3, k * .3 + .25, w] for k, w in enumerate(text)]
    starts = [s.text.split()[0] for s in sentences(words + [[60, 61, "End."]])]
    assert "What" in starts and "Then" in starts and "The" not in starts and "Monday" not in starts


def test_title_without_stutter():
    said = "Bag I didn't I didn't I want that bag right there. The money was never in the safe at all."
    words = [[k * .3, k * .3 + .25, w] for k, w in enumerate(said.split())]
    assert make_title(words).startswith("The money was never")
