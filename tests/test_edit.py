"""Cuts, timeline, subtitles, framing."""
import re
import subprocess
import threading

import numpy as np
import pytest

from clipper import lexicon as lx
from clipper import render
from clipper.captions import build_ass, build_srt, esc, groups, max_chars, shown
from clipper.download import check_url, parse_json3
from clipper.framing import at, build, output_size
from clipper.media import MediaError
from clipper.models import Brand, Captions, Clip, Frame, HookTitle, Recipe, Source, Word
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


def test_the_neighbour_is_not_cut_by_the_edge_of_a_half():
    left, right = (.2, .4, .16, .42, 1.), (.65, .55, .13, .31, 1.)
    for a, b in ((left, right), (tuple(1 - v if k == 0 else v for k, v in enumerate(right)), tuple(1 - v if k == 0 else v for k, v in enumerate(left)))):
        top, bottom = (at(p["path"], 3) for p in build(analysis([a, b]), Frame(), 1920, 1080)["shots"][0]["panels"])
        for (x, _, w, h), me, other in ((top, a, b), (bottom, b, a)):
            assert x <= me[0] - me[2] / 2 and me[0] + me[2] / 2 <= x + w and h > 1.2 * me[3] and w * 1920 / (h * 1080) == pytest.approx(9 / 8, rel=.01)
            assert x + w <= other[0] - other[2] / 2 or x >= other[0] + other[2] / 2


def test_the_framing_can_be_chosen_for_a_part():
    from clipper.models import Scene
    faces = [(.2, .4, .16, .3, 1.), (.8, .4, .16, .3, 3.)]

    def pick(**k):
        return Scene(s=0, e=1, **k)
    pl = build(analysis(faces, cuts=[3.0]), Frame(), 1920, 1080, scenes=[(1, 2, pick(layout="right")), (2.5, 4, pick(layout="left")), (4, 5, pick(layout="manual", x=.3, y=.5, zoom=2)), (5, 9, pick(layout="fit"))])
    assert [(s["s"], s["e"], s["layout"]) for s in pl["shots"]] == [(0, 1, "split"), (1, 2, "follow"), (2, 2.5, "split"), (2.5, 3, "follow"), (3, 4, "follow"), (4, 5, "fill"), (5, 6, "fit")]
    middle = [(r := at(s["panels"][0]["path"], s["s"]))[0] + r[2] / 2 for s in pl["shots"]]
    assert middle[1] == pytest.approx(.8, abs=.05) and middle[3] == middle[4] == pytest.approx(.2, abs=.05) and middle[5] == pytest.approx(.3, abs=.01)
    assert at(pl["shots"][5]["panels"][0]["path"], 4)[3] == pytest.approx(.5)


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
            for _, _, y, _, h in p["path"]:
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



def _tone(tmp_path, level):
    f = tmp_path / "s.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x806040:s=320x180:r=30:d=4", "-f", "lavfi", "-i",
                    f"aevalsrc='{level}*sin(2*PI*300*t)*(0.6+0.4*sin(2*PI*3*t))':d=4:s=48000", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt",
                    "yuv420p", "-c:a", "aac", str(f)], check=True)
    return f


def _lufs(f):
    e = subprocess.run(["ffmpeg", "-nostats", "-i", str(f), "-af", "ebur128=framelog=quiet", "-f", "null", "-"], capture_output=True, text=True).stderr
    return float(re.findall(r"I:\s+(-?[\d.]+) LUFS", e)[-1])


@pytest.mark.parametrize("target,over", [(-14, {}), (-20, dict(clean=.5, clarity=1))])
def test_loudness_hits_the_target(tmp_path, target, over):
    f = _tone(tmp_path, .03)
    c = clip(start=0, end=4)
    r = Recipe(audio=dict(loudness=target, **over), cuts=dict(fade_out=.5), export=dict(quality="small"), captions=dict(enabled=False), hook=dict(enabled=False),
               look=dict(saturation=0, brightness=.1, sharpen=.5), frame=dict(layout="center", height=720))
    src = Source(kind="file", file=f.name, width=320, height=180, fps=30, duration=4)
    out = render.render(tmp_path, src, c, r, "talk", lambda v: None, threading.Event())
    assert abs(_lufs(tmp_path / "clips" / out["file"]) - target) < 1.6
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1", "-i", str(tmp_path / "clips" / out["file"]), "-frames:v", "1", "-vf", "scale=8:8", "-pix_fmt", "rgb24",
                          "-f", "rawvideo", "-"], capture_output=True).stdout
    px = np.frombuffer(raw, np.uint8)[:3].astype(int)
    assert px.max() - px.min() <= 4  # black and white
    assert abs(px.mean() - (.2126 * 128 + .7152 * 96 + .0722 * 64 + 25.5)) < 6  # same formula as in the preview


def test_silence_is_not_amplified(tmp_path):
    f = _tone(tmp_path, 0)
    c = clip(start=0, end=4)
    assert render.measure_gain(f, Timeline([(0, 4)], 1, 30), c, Recipe()) == 0


def test_censor_words_from_settings():
    lx.use_extra("Banană, cartof")
    assert lx.is_profane("banană,") and lx.is_profane("Cartof!") and not lx.is_profane("măr")
    lx.use_extra("")
    assert not lx.is_profane("banană")


def test_one_line_captions_are_shorter():
    from clipper.models import Captions
    assert max_chars(Captions(lines=1), 1080, 1920) < max_chars(Captions(lines=2), 1080, 1920)


def test_peaky_voice_still_reaches_the_target(tmp_path):
    """Short clicks over a weak voice: the limiter lowers perceived loudness, the measurement must compensate."""
    f = tmp_path / "p.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "aevalsrc='0.05*sin(2*PI*220*t)+0.7*sin(2*PI*900*t)*lt(mod(t,0.7),0.03)':d=8:s=48000", str(f)], check=True)
    r, want = Recipe(), -14
    r.cuts.remove_silence = False
    c, tl = Clip(id="c", start=0, end=8), Timeline([(0, 8)], 1, 30)
    gain = render.measure_gain(f, tl, c, r)
    g, out = render.audio_graph(tl, c, r, True, False, gain)
    o = tmp_path / "o.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=d=0.1", "-i", str(f), "-filter_complex", g, "-map", f"[{out}]", str(o)], check=True)
    assert abs(_lufs(o) - want) < 1.2


def test_pauses_with_untranscribed_speech_are_kept():
    ws = [Word(s=0, e=1, t="Unu"), Word(s=4, e=5, t="doi"), Word(s=5, e=6, t="trei")]
    c = Clip(id="v", start=0, end=6, words=ws)
    r = Recipe()
    r.cuts.remove_silence, r.cuts.max_pause, r.cuts.breath, r.cuts.remove_fillers = True, .5, .1, True
    gone = lambda k, t: not any(a <= t < b for a, b in k)
    assert gone(keep_segments(c, r), 2.5)
    k = keep_segments(c, r, [(2, 3)])  # someone is speaking, but the transcript missed it
    assert not gone(k, 2.5) and gone(k, 1.5) and gone(k, 3.5)
    k = keep_segments(c, r, [(0, 1.3), (3.8, 6)])  # words last longer than the transcript says
    assert not gone(k, 1.25) and not gone(k, 3.85) and gone(k, 2.5)
    assert gone(keep_segments(c, r, [(2.3, 2.7)]), 2.5)  # a short "um" goes together with the filler words
    r.cuts.remove_fillers = False
    assert not gone(keep_segments(c, r, [(2.3, 2.7)]), 2.5)
    ws[0].cut = True  # the tail of a cut word is not left behind
    assert gone(keep_segments(c, r, [(0, 1.3)]), 1.2)
