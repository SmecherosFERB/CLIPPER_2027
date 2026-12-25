"""What the viewers of a stream did: the clips they made and the laughs in the chat."""
import json
import re

import numpy as np

from clipper import crowd, download
from clipper.signals import HOP


class Twitch:
    """Answers like Twitch does: the clips in pages, the chat around the moment asked for."""

    def __init__(self, seconds=1200, funny=(600, 660), mute=()):
        self.seconds, self.funny, self.mute, self.asked = seconds, funny, set(mute), 0

    def __call__(self, q):
        return [self.one(x["query"]) for x in q] if isinstance(q, list) else self.one(q["query"])

    def one(self, q):
        self.asked += 1
        if "clips(" in q:
            second = 'after:"p2"' in q
            rows = [(610, 30, 900, "that jump"), (615, 28, 3, None)] if not second else [(100, 20, 0, "x"), (5000, 20, 1, "after the end")]
            return {"data": {"video": {"clips": {"edges": [{"cursor": "p2", "node": dict(videoOffsetSeconds=s, durationSeconds=d, viewCount=v, title=t)} for s, d, v, t in rows],
                                                 "pageInfo": {"hasNextPage": not second}}}}}
        t = int(re.search(r"contentOffsetSeconds:(\d+)", q)[1])
        if t in self.mute:
            self.mute.discard(t)
            return {"data": {"video": {"comments": {"edges": []}}}}
        fun = self.funny[0] <= t < self.funny[1]
        rows = [dict(contentOffsetSeconds=t + k // 4, message=dict(fragments=[dict(text="LOL " if fun and k % 2 else "hello "), dict(text="there")])) for k in range(20)]
        return {"data": {"video": {"comments": {"edges": [{"node": x} for x in rows]}}}}


def test_clips_and_chat_of_a_recording(monkeypatch):
    monkeypatch.setattr(crowd.time, "sleep", lambda s: None)
    site, kept = Twitch(mute=(15, 300)), []
    crowd.twitch(site, "1", 1200, lambda: False, lambda d: kept.append(json.loads(json.dumps(d))))
    got = kept[-1]
    assert [c[:3] for c in got["clips"]] == [[580, 610, 900], [587, 615, 3], [80, 100, 0]] and got["clips"][1][3] == ""
    assert len(got["chat"]) == 80  # moments that were not answered are asked for again
    assert kept[0]["clips"] and not kept[0]["chat"]  # what is known is kept at once
    y = crowd.liked(got, 1200)
    assert abs(int(np.argmax(y)) * HOP - 600) < 20 and y.min() >= 0 and y.max() <= 1


def test_silent_site_does_not_hold_us(monkeypatch):
    monkeypatch.setattr(crowd.time, "sleep", lambda s: None)
    asked = []
    crowd.twitch(lambda q: asked.append(q) or ([{}] * len(q) if isinstance(q, list) else {"errors": ["no"]}), "1", 36000, lambda: False, lambda d: None)
    assert len(asked) <= 8
    assert crowd.liked({}, 100) is None and crowd.liked(dict(clips=[[1, 2, 3, ""]], chat=[[5, 1, .5]]), 100) is None


def test_laughs_are_recognised():
    for x in ("LOL", "lmaooo", "KEKW KEKW", "OMEGALUL", "hahaha", "jajajaja", "xD", "😂😂", "WTF", "ㅋㅋㅋ", "poggers", "that was insane omg", "wwww", "LOL that guy", "WHAT??"):
        assert crowd.LAUGH.search(x), x
    for x in ("hello there", "lollipop shop", "what's the song called", "the clippers won", "pogo stick", "good morning"):
        assert not crowd.LAUGH.search(x), x


def test_youtube_chat_file(tmp_path):
    def line(ms, text):
        return json.dumps({"replayChatItemAction": {"videoOffsetTimeMsec": str(ms), "actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {"message": {"runs": [{"text": text}]}}}}}]}})
    f = tmp_path / "chat.json"
    f.write_text("\n".join([line(-5000, "early"), "broken {", line(500, "hi"), json.dumps({"replayChatItemAction": {"videoOffsetTimeMsec": "700", "actions": [{"x": 1}]}}),
                            *[line(40_000 + k * 100, "LOL" if k % 2 else "ok") for k in range(10)]]))
    (t, rate, fun), = crowd.youtube_chat(f)
    assert 40 <= t <= 55 and rate > .5 and fun == .5


def test_only_known_sites_are_asked(tmp_path):
    for info in ({}, {"extractor_key": "Vimeo", "id": "1"}, {"extractor_key": "Youtube", "id": "x", "subtitles": {}}, {"extractor_key": "Youtube", "subtitles": None}):
        w = crowd.Watch(info, tmp_path, {}, None, lambda: False)
        w.start()
        w.finish(5)
        assert not w.is_alive() and not list(tmp_path.iterdir())


def test_second_yt_dlp_does_not_touch_the_cookies(tmp_path, monkeypatch):
    f = tmp_path / "cookies.txt"
    f.write_text("# Netscape HTTP Cookie File\n")
    monkeypatch.setattr(download, "COOKIES", f)
    o = download._apart({"cookiefile": str(f), "progress_hooks": [1], "quiet": True, "format": "x"})
    assert o["cookiefile"].read().startswith("# Netscape") and o["quiet"] and not {"progress_hooks", "format"} & o.keys()


def test_names_given_by_viewers(tmp_path):
    (tmp_path / "crowd.json").write_text(json.dumps(dict(clips=[[10, 30, 500, "window massacre"], [11, 31, 9000, "gg"], [12, 30, 40, "Look at https://x.y that #jump"], [12, 30, 30, "The stream"],
                                                                [100, 120, 1, "The stream"], [200, 220, 1, "The stream"], [300, 320, 99, "somewhere else"]])))
    assert crowd.names(tmp_path, 8, 32) == ["Window massacre", "Look at that"]
    assert crowd.names(tmp_path / "none", 8, 32) == []


def test_silence_that_viewers_liked_stays():
    from clipper.models import Clip, Recipe, Word
    from clipper.render import keep_segments
    words = [Word(s=0, e=.5, t="Hello?"), Word(s=20, e=20.5, t="Hi."), Word(s=21, e=30, t="So.")]
    clip = Clip(start=0, end=30, words=words, reasons=["clipped:22"])
    long = lambda c: sum(b - a for a, b in keep_segments(c, c.recipe(Recipe())))
    assert long(clip) == 30
    assert long(clip.model_copy(update=dict(reasons=["question"]))) < 12  # nobody else chose it
    assert long(clip.model_copy(update=dict(overrides=dict(cuts=dict(remove_silence=True))))) < 12  # asked for by hand
    short = clip.model_copy(update=dict(words=[Word(s=k, e=k + .9, t="word") for k in (*range(20), *range(23, 30))]))
    assert 26 < long(short) < 29  # an ordinary pause goes away as before
