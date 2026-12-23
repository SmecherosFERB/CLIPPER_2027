"""Tăieturi, cronologie, subtitrări, încadrare."""
import re

import numpy as np
import pytest

from clipper.captions import build_ass, build_srt, esc, groups, shown
from clipper.download import check_url, parse_json3
from clipper.framing import at, build, output_size
from clipper.media import MediaError
from clipper.models import Brand, Captions, Clip, Frame, HookTitle, Recipe, Word
from clipper.render import Timeline, audio_graph, keep_segments


def clip(*words, start=10.0, end=20.0):
    return Clip(start=start, end=end, words=[Word(s=start + a, e=start + b, t=t) for a, b, t in words])


C = clip((0, .5, "Unu"), (.6, 1, "ăăă"), (1.1, 1.6, "doi."), (5, 5.5, "Trei"), (5.6, 6, "patru."), end=16.3)


def total(k):
    return sum(b - a for a, b in k)


def test_silence_is_cut_but_words_stay():
    r = Recipe()
    keep = keep_segments(C, r)
    assert total(keep) < 4
    for w in C.words:
        assert any(a <= w.s - 10 + 1e-6 and w.e - 10 <= b + 1e-6 for a, b in keep)
    r.cuts.remove_silence = False
    assert keep_segments(C, r) == [(0.0, pytest.approx(6.3))]


def test_fillers_and_manual_cuts():
    r = Recipe(cuts=dict(remove_silence=False, remove_fillers=True))
    k = keep_segments(C, r)
    assert not any(a < .8 < b for a, b in k)
    c = C.model_copy(deep=True)
    c.words[3].cut = True
    assert not any(a < 5.25 < b for a, b in keep_segments(c, r))
    assert "Trei" not in [w["t"] for w in Timeline(keep_segments(c, r), 1, 30).words(c, True)]


@pytest.mark.parametrize("speed", [.5, 1, 1.25, 2])
def test_timeline_roundtrip(speed):
    tl = Timeline([(0, 2), (3, 4.5), (6, 9)], speed, 30)
    assert tl.duration == pytest.approx(6.5 / speed)
    src = tl.to_src(np.arange(int(tl.duration * 30)), 30)
    assert (np.diff(src) > 0).all()
    for t in src[::7]:
        assert abs(tl.to_src(np.array([tl.to_out(t) * 30]), 30)[0] - t) < .01


def test_word_groups_and_text():
    ws = [dict(s=i * .3, e=i * .3 + .25, t=t) for i, t in enumerate("unu doi trei patru cinci. șase".split())]
    g = groups(ws, 3, 40)
    assert all(len(x) <= 4 for x in g) and sum(map(len, g)) == 6 and g[-1][0]["t"] == "șase"
    st = Captions()
    assert shown("țară,", st, False) == "ȚARĂ"
    assert shown("shit!", Captions(uppercase=False), True) == "s**t!"


@pytest.mark.parametrize("anim", ["highlight", "box", "word", "reveal", "plain"])
def test_ass_is_well_formed_and_safe(anim):
    ws = [dict(s=.2, e=.5, t="{\\an8}rău"), dict(s=.6, e=1, t="bine")]
    a = build_ass(ws, 2, 1080, 1920, Captions(animation=anim), HookTitle(), "Titlu {\\b1}", Brand(handle="@eu"), False)
    ev = [ln for ln in a.splitlines() if ln.startswith("Dialogue")]
    assert ev and "\\an8" not in a and "{\\b1}" not in a
    for ln in ev:
        x, y = ln.split(",")[1:3]
        assert x < y and ln.count("{") == ln.count("}")
    assert esc("a\nb") == "a b"


def test_srt():
    s = build_srt([dict(s=0, e=1.5, t="Salut"), dict(s=1.6, e=2, t="lume.")])
    assert re.match(r"1\n00:00:00,000 --> 00:00:0\d,\d{3}\n", s) and "Salut" in s


def analysis(faces, dur=6.0, cuts=()):
    return dict(duration=dur, cuts=list(cuts), motion=[[0] * 16] * 9,
                faces=[[round(t, 2), [dict(zip(("x", "y", "w", "h", "mv"), f)) for f in faces]] for t in np.arange(0, dur, .2)])


@pytest.mark.parametrize("aspect", ["9:16", "4:5", "1:1", "16:9"])
@pytest.mark.parametrize("layout", ["auto", "follow", "split", "stack", "fit", "center", "manual"])
@pytest.mark.parametrize("n", [0, 1, 2])
def test_every_layout_stays_inside_the_frame(aspect, layout, n):
    faces = [(.2, .4, .1, .18, 1.), (.8, .4, .1, .18, 3.)][:n]
    fr = Frame(aspect=aspect, layout=layout)
    pl = build(analysis(faces, cuts=[3.0]), fr, 1920, 1080, "talk", [2, 4])
    assert pl["shots"][0]["s"] == 0 and pl["shots"][-1]["e"] == pytest.approx(6)
    for sh in pl["shots"]:
        assert sh["panels"]
        for p in sh["panels"]:
            for t in np.linspace(sh["s"], sh["e"], 7):
                x, y, w, h = at(p["path"], t)
                assert w > 0 and h > 0 and x >= -1e-3 and y >= -1e-3 and x + w <= 1.001 and y + h <= 1.001
    W, H = output_size(fr)
    assert W % 2 == H % 2 == 0


def test_follow_centers_the_face():
    pl = build(analysis([(.75, .4, .1, .18, 1.)]), Frame(layout="follow"), 1920, 1080)
    x, _, w, _ = at(pl["shots"][0]["panels"][0]["path"], 3)
    assert abs(x + w / 2 - .75) < .06


def test_audio_graph_variants():
    tl = Timeline([(0, 2), (3, 5)], 1.25, 30)
    c = clip((0, .5, "shit"), (3, 3.5, "ok"), end=15)
    r = Recipe(audio=dict(censor="beep", music="x"), cuts=dict(speed=1.25))
    g, out = audio_graph(tl, c, r, True, True)
    assert out == "aout" and "sidechaincompress" in g and "sine=" in g and "atempo=1.2500" in g
    g, out = audio_graph(tl, c, r, False, False)
    assert "anullsrc" in g and out == "voice0"


def test_urls_and_youtube_captions():
    assert check_url("youtube.com/watch?v=abc") == "https://youtube.com/watch?v=abc"
    for bad in ("file:///etc/passwd", "ceva", "ftp://x/y"):
        with pytest.raises(MediaError):
            check_url(bad)
    w = parse_json3({"events": [{"tStartMs": 1000, "segs": [{"utf8": "salut"}, {"utf8": " lume", "tOffsetMs": 400}]},
                                {"tStartMs": 3000, "segs": [{"utf8": "[Muzică]"}, {"utf8": "\n"}]}]})
    assert [x[2] for x in w] == ["salut", "lume"] and w[0][1] <= w[1][0]


def test_recipe_rejects_bad_values_and_overrides_merge():
    with pytest.raises(ValueError):
        Recipe(captions=dict(size=99))
    c = Clip(start=0, end=5, overrides={"captions": {"size": 6}, "nimic": {"a": 1}})
    r = c.recipe(Recipe(captions=dict(uppercase=False)))
    assert r.captions.size == 6 and not r.captions.uppercase


@pytest.mark.parametrize("layout", ["auto", "fit", "center"])
def test_black_bars_are_left_out(layout):
    box = [0, .125, 1, .75]
    pl = build(analysis([(.5, .45, .15, .25, 1.)]), Frame(layout=layout), 640, 480, box=box)
    for sh in pl["shots"]:
        for p in sh["panels"]:
            for _, x, y, w, h in p["path"]:
                assert y >= .1249 and y + h <= .8751
    kept = build(analysis([]), Frame(layout="center", trim_bars=False), 640, 480, box=box)
    assert kept["shots"][0]["panels"][0]["path"][0][4] == 1


@pytest.mark.parametrize("avg,base,want", [(29.97, 29.97, 29.97), (10.8, 30, 30), (48, 60, 60), (25, 50, 25), (28, 90000, 30), (0, 24, 24), (10, 10, 10), (0, 0, 30)])
def test_variable_frame_rate(avg, base, want):
    from clipper.media import steady_fps
    assert steady_fps(avg, base) == want


def test_swap_waits_for_a_busy_file(tmp_path, monkeypatch):
    from pathlib import Path

    from clipper import config
    a, b, tries, real = tmp_path / "a", tmp_path / "b", [], Path.replace
    a.write_text("nou")
    b.write_text("vechi")

    def busy(self, dst):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError
        return real(self, dst)
    monkeypatch.setattr(Path, "replace", busy)
    monkeypatch.setattr(config.time, "sleep", lambda s: None)
    config.swap(a, b)
    assert b.read_text() == "nou" and len(tries) == 3


def test_loudnorm_output_layout_is_explicit():
    """ffmpeg 5 (imaginea Docker) nu deduce canalele după loudnorm: fără ele, randarea fără muzică pică."""
    c = clip()
    r = Recipe()
    for music in (False, True):
        g, _ = audio_graph(Timeline(keep_segments(c, r), 1, 30), c, r, True, music)
        after = g.split("loudnorm", 1)[1].split("[nrm]")[0]
        assert "channel_layouts=stereo" in after and "sample_rates=48000" in after
