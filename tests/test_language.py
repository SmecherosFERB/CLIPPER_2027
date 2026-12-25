"""The spoken language: English unless something else is chosen, and never the language of a dubbed voice."""
import json
import threading
from pathlib import Path

import numpy as np
import pytest

from clipper import captions, config, download, jobs, signals, transcribe
from clipper.models import Project, Recipe, Source


class Site:
    def __init__(self):
        self.asked = []

    def urlopen(self, url):
        self.asked.append(url)
        self.data = json.dumps({"events": [{"tStartMs": k * 1000, "segs": [{"utf8": f"word{k}"}]} for k in range(30)]}).encode()
        return self

    def read(self):
        return self.data


def tracks(*codes):
    return {k: [{"ext": "json3", "url": k}] for k in codes}


def sound(lang, best=-1):
    return dict(acodec="mp4a", language=lang, language_preference=best)


def test_captions_of_a_dubbed_voice_are_not_taken(tmp_path):
    y = Site()
    info = dict(language="en-US", formats=[sound("ar"), sound("en-US", 10), sound("de-DE"), dict(acodec="none")],
                automatic_captions=tracks("ar-orig", "de-orig", "en-orig", "ar", "en"))
    assert download._captions(y, info, tmp_path) and y.asked == ["en-orig"]
    got = json.loads((tmp_path / "captions.json").read_text())
    assert got["lang"] == "en" and got["sure"] and download._meta(info)["language"] == "en"


def test_captions_are_skipped_when_the_real_voice_is_unknown(tmp_path):
    y = Site()
    assert not download._captions(y, dict(automatic_captions=tracks("ar-orig", "en-orig")), tmp_path)
    assert not download._captions(y, dict(formats=[sound("en", 10), sound("ar")], automatic_captions=tracks("ar-orig")), tmp_path)
    assert not y.asked
    assert download._captions(y, dict(automatic_captions=tracks("ro-orig", "en")), tmp_path) and y.asked == ["ro-orig"]
    assert not json.loads((tmp_path / "captions.json").read_text())["sure"]


def test_english_is_the_default_and_older_recipes_get_it():
    old = {"find": {"language": "auto", "count": 5}}
    assert Recipe().find.language == "en"
    assert config.mend(old).find.language == Recipe(**old).find.language == "en" and config.mend(old).find.count == 5
    p = Project.model_validate(dict(source=Source(kind="file").model_dump(), recipe=old))  # already in the list: any language
    assert p.recipe.find.language == "detect" and p.recipe.find.count == 5 and old["find"]["language"] == "auto"
    with pytest.raises(ValueError):
        Recipe(find=dict(language="??"))


@pytest.fixture
def listen(monkeypatch, tmp_path):
    monkeypatch.setattr(signals, "reactions", lambda *a: [0.0])
    monkeypatch.setattr(signals, "visual", lambda *a: ([0.0], []))
    monkeypatch.setattr(signals, "loudness", lambda *a: np.zeros(4, np.float32))
    monkeypatch.setattr(jobs.store, "edit", lambda pid: _Edit())
    asked = []

    def full(wav, dur, lang, *a):
        asked.append(lang)
        return ("en" if lang == "detect" else lang), [[0, 1, "hello"]]
    monkeypatch.setattr(transcribe, "full", full)

    def go(want, heard="en", sure=.99, captions=None):
        for f in tmp_path.glob("*.json"):
            f.unlink()
        asked.clear()
        monkeypatch.setattr(transcribe, "hear", lambda *a: (heard, sure))
        if captions:
            (tmp_path / "captions.json").write_text(json.dumps(captions | dict(words=[[0, 1, "caption"]])))
        p = Project(source=Source(kind="file"), recipe=Recipe(find=dict(language=want)))
        words, lang, *_ = jobs._listen("x", p, tmp_path, tmp_path / "v", tmp_path / "a", dict(duration=60, has_audio=True), lambda *a: None, threading.Event())
        return lang, words[0][2], list(asked), json.loads((tmp_path / "words.json").read_text()).get("other", "")
    return go


class _Edit:
    def __enter__(self):
        return Project(source=Source(kind="file"))

    def __exit__(self, *a):
        return False


def test_which_language_is_transcribed(listen):
    assert listen("en") == ("en", "hello", ["en"], "")
    assert listen("en", captions=dict(lang="en", sure=True)) == ("en", "caption", [], "")
    assert listen("en", captions=dict(lang="ar")) == ("en", "hello", ["en"], "")
    assert listen("detect", captions=dict(lang="ar")) == ("en", "hello", ["detect"], "")  # videos added before 1.4.1
    assert listen("detect", heard="ar", captions=dict(lang="ar")) == ("ar", "caption", [], "")
    assert listen("en", heard="ro") == ("en", "hello", ["en"], "ro")  # done as asked, but the user is told
    assert listen("en", heard="cy", sure=.4) == ("en", "hello", ["en"], "")


def test_more_of_the_video_is_heard_when_the_language_is_unclear(monkeypatch, tmp_path):
    monkeypatch.setattr(transcribe, "read_wav", lambda *a: np.zeros(transcribe.SR * 30, np.float32))

    def model(*answers):
        it, n = iter(answers), []

        class M:
            def detect_language(self, audio, vad_filter):
                n.append(1)
                return *next(it), []
        monkeypatch.setattr(transcribe, "_get", lambda name: M())
        return n
    n = model(("ro", .9), ("ro", .95), ("en", .4))
    assert transcribe.hear(tmp_path, 600)[0] == "ro" and len(n) == 3
    n = model(("cy", .3), ("nn", .2), ("en", .4), ("en", .9), ("en", .9), ("en", .9), ("en", .9))
    assert transcribe.detect(tmp_path, 600) == "en" and len(n) == 7
    model(*[("cy", .1), ("nn", .2), ("la", .1)] * 3)
    assert transcribe.detect(tmp_path, 600) == "en"  # nothing clear: the default



def test_right_to_left_text_gets_its_font_and_direction():
    words = [dict(s=k * .3, e=k * .3 + .3, t=t, sp=0, em="", hi=False) for k, t in enumerate("Anthropic جمعت 81 مليار".split())]
    r = Recipe(captions=dict(font="Anton", spacing=4))
    ass = captions.build_ass(words, 2, 1080, 1920, r.captions, r.hook, "في نوفمبر Anthropic", r.brand, False)
    said = [x for x in ass.splitlines() if x.startswith("Dialogue") and ("Cap" in x or "Hook" in x)]
    assert said and all("\\fe-1}\u200f" in x and x.count("\\N") == x.count("\\N\u200f") for x in said)
    styles = [x for x in ass.splitlines() if x.startswith(("Style: Cap", "Style: Hook"))]
    assert len(styles) == 2 and all("Rubik" in x for x in styles)
    plain = captions.build_ass([w | dict(t="hello") for w in words], 2, 1080, 1920, r.captions, r.hook, "Hello", r.brand, False)
    assert "Anton" in plain and "Rubik" not in plain and "\u200f" not in plain
    page = (Path(__file__).parents[1] / "web/src/preview.tsx").read_text("utf-8")
    assert r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]" in page and captions.RTL_FONT in page  # the same rule


def test_punctuation_alone_is_not_a_word():
    class W:
        def __init__(self, s, w): self.start, self.end, self.word = s, s + .2, w

    class Seg:
        words = [W(0, " أعني"), W(.3, " ،"), W(.6, " لأن"), W(.9, " &")]
    assert [w[2] for w in transcribe._words(Seg, 0, "ar")] == ["أعني،", "لأن", "&"]
def test_a_number_is_one_word():
    from types import SimpleNamespace as N
    seg = N(words=[N(start=k, end=k + .5, word=w) for k, w in enumerate([" reviews", " 4", " .9", " at", " 10", ":30", " costs", " .5"])])
    assert [w[2] for w in transcribe._words(seg, 0, "en")] == ["reviews", "4.9", "at", "10:30", "costs", ".5"]
