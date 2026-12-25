"""Channels and playlists: telling them apart, choosing, following."""
import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from clipper import channels, download, jobs, store
from clipper.media import MediaError
from clipper.models import Recipe
from clipper.server import app


@pytest.mark.parametrize("url, page", [
    ("https://www.youtube.com/@TED", "https://www.youtube.com/@TED/videos"), ("https://m.youtube.com/@TED/featured?x=1", "https://www.youtube.com/@TED/videos"),
    ("https://youtube.com/channel/UC123/streams", "https://www.youtube.com/channel/UC123/streams"), ("https://www.youtube.com/c/TED", "https://www.youtube.com/c/TED/videos"),
    ("https://www.youtube.com/playlist?list=PL1&si=x", "https://www.youtube.com/playlist?list=PL1"), ("https://www.youtube.com/playlist", ""), ("https://www.youtube.com/channel", ""),
    ("https://www.youtube.com/watch?v=abc&list=PL1", ""), ("https://youtu.be/abc?list=PL1", ""), ("https://www.youtube.com/shorts/abc", ""), ("https://www.youtube.com/live/abc", ""), ("https://www.youtube.com/", ""),
    ("https://www.twitch.tv/nasa", "https://www.twitch.tv/nasa/videos"), ("https://www.twitch.tv/nasa/videos?filter=all", "https://www.twitch.tv/nasa/videos"),
    ("https://www.twitch.tv/nasa/clips", "https://www.twitch.tv/nasa/clips?filter=clips&range=7d"), ("https://twitch.tv/nasa/clips?filter=clips&range=30d&x=1", "https://www.twitch.tv/nasa/clips?filter=clips&range=30d"),
    ("https://www.twitch.tv/videos/123", ""), ("https://www.twitch.tv/nasa/clip/Abc", ""), ("https://vimeo.com/123", ""), ("https://vimeo.com/channels/staffpicks", "https://vimeo.com/channels/staffpicks"),
    ("https://vimeo.com/channels/staffpicks/123", ""), ("https://www.tiktok.com/@a", "https://www.tiktok.com/@a"), ("https://www.tiktok.com/@a/video/1", ""), ("https://example.com/@a", "")])
def test_which_links_are_lists(url, page):
    assert channels.page(url) == page
    assert not page or channels.page(page) == page


def test_shelves_of_a_channel():
    a = channels.shelves(channels.page("https://www.youtube.com/@TED"))
    assert [x["name"] for x in a] == ["Videos", "Past streams", "Shorts"] and a[1]["url"] == "https://www.youtube.com/@TED/streams"
    b = channels.shelves("https://www.twitch.tv/nasa/videos")
    assert len(b) == 5 and all(channels.page(x["url"]) == x["url"] and channels.shelves(x["url"]) == b for x in b)
    assert channels.shelves("https://www.youtube.com/playlist?list=PL1") == channels.shelves("https://vimeo.com/channels/x") == []


def test_entries():
    e = download._entry
    yt = dict(ie_key="Youtube", id="a", url="https://www.youtube.com/watch?v=a", title="T")
    assert e(yt | dict(duration=61))["duration"] == 61 and not e(yt | dict(duration=61))["live"]
    assert e(yt)["live"] and e(yt | dict(live_status="is_upcoming", duration=3))["live"]  # without a length yet, it is still being streamed
    assert not e(yt | dict(url="https://www.youtube.com/shorts/a"))["live"] and not e(dict(id=1, url="https://vimeo.com/1"))["live"]
    assert e(yt | dict(title="[Private video]")) is None and e(dict(id="x")) is None and e(yt | dict(_type="playlist")) is None
    assert e(yt | dict(duration=float("nan"), thumbnails=[None, dict(url="javascript:x"), dict(url="https://p/1.jpg")])) == dict(
        id="a", url=yt["url"], title="T", duration=0, live=True, picture="https://p/1.jpg", views=0)


def vid(n, **v):
    return dict(id=f"v{n}", url=f"https://www.youtube.com/watch?v=v{n}", title=f"Video {n}", duration=600.0, live=False, picture="") | v


@pytest.fixture
def client(monkeypatch):
    shown, started = [vid(1), vid(2)], []

    def listing(url, most=0, empty=False):
        if not shown:
            raise MediaError("Cannot reach the site")
        return dict(title="Chan", url=url, videos=[dict(v) for v in shown])
    monkeypatch.setattr(download, "listing", listing)
    monkeypatch.setattr(jobs, "start", lambda pid, again=False: started.append(store.get(pid).source.url))
    channels._save([])
    with TestClient(app) as c:
        c.shown, c.started = shown, started
        yield c
    for p in store.all_projects():
        if p.source.url.startswith("https://www.youtube.com/watch?v=v"):
            store.delete(p.id)
    channels._save([])


def test_choose_and_follow(client):
    r = client.post("/api/links", json=dict(urls=["https://youtu.be/x", "youtube.com/@a", "https://www.youtube.com/@a/videos"])).json()
    assert r == dict(videos=["https://youtu.be/x"], lists=["https://www.youtube.com/@a/videos"])
    client.post("/api/projects", json=dict(urls=[vid(1)["url"]], titles={vid(1)["url"]: "Video 1"}))
    got = client.post("/api/listing", json=dict(url="https://www.youtube.com/@a")).json()
    assert [bool(v["project"]) for v in got["videos"]] == [True, False] and got["follow"] == "" and store.get(got["videos"][0]["project"]).source.title == "Video 1"

    f = client.post("/api/follows", json=dict(url="https://www.youtube.com/@a", words="video, clip", recipe=dict(frame=dict(aspect="1:1")))).json()
    assert f["title"] == "Chan" and "seen" not in f
    assert client.post("/api/follows", json=dict(url="https://www.youtube.com/@a/videos")).status_code == 400  # only once
    assert client.post("/api/listing", json=dict(url="https://www.youtube.com/@a")).json()["follow"] == f["id"]

    check = lambda: client.post(f"/api/follows/{f['id']}/check").json()
    client.started.clear()
    assert check()["new"] == 0  # what was there before is not taken
    client.shown[:0] = [vid(9, live=True, duration=0), vid(8), vid(7), vid(6), vid(5, duration=40), vid(4, title="Trailer")]
    assert check()["new"] == 2 and client.started == [vid(8)["url"], vid(7)["url"]]
    assert next(p for p in store.all_projects() if p.source.url == vid(8)["url"]).recipe.frame.aspect == "1:1"
    client.shown[0] = vid(9)  # the stream ended
    r = check()
    assert r["new"] == 2 and client.started[2:] == [vid(9)["url"], vid(6)["url"]] and r["follow"]["made"] == 4  # the rest from last time comes now
    assert client.patch(f"/api/follows/{f['id']}", json=dict(min_minutes=0, words="")).json()["min_minutes"] == 0
    assert check()["new"] == 0  # skipped once, skipped for good

    client.shown.clear()
    assert client.post(f"/api/follows/{f['id']}/check").status_code == 400
    assert "reach" in client.get("/api/follows").json()[0]["error"]
    assert client.patch(f"/api/follows/{f['id']}", json=dict(every=0)).status_code == 422
    assert client.delete(f"/api/follows/{f['id']}").json() == [] and client.post(f"/api/follows/{f['id']}/check").status_code == 404


def test_when_to_check(client):
    f = channels.add("https://www.youtube.com/@b", Recipe(), every=6)
    now = time.time()
    assert channels.due(now) == [] and channels.due(now + 6.1 * 3600) == [f.id]
    channels.edit(f.id, error="x")
    assert channels.due(now + 1.1 * 3600) == [f.id]  # after an error, sooner
    channels.edit(f.id, paused=True)
    assert channels.due(now + 1e6) == []


def test_damaged_list(client):
    f = channels.add("https://www.youtube.com/@b", Recipe())
    items = json.loads(channels._FILE.read_text("utf-8"))
    items[0] |= dict(every="often", recipe=dict(frame=dict(aspect="7:1")))
    channels._FILE.write_text(json.dumps([items[0], 3, dict(id=1), None]), "utf-8")
    got = channels.every()
    assert [(x.id, x.every, x.title, x.recipe.frame.aspect) for x in got] == [(f.id, 6, "Chan", "9:16")]
    channels._FILE.write_text("{oops", "utf-8")
    assert channels.every() == []


def test_listing_during_a_download(monkeypatch):
    """The download holds yt-dlp; a list must not wait for it to end, and an update must wait for both."""
    with download._using(lambda: False):
        done = threading.Event()

        def other():
            with download._using(lambda: False):
                monkeypatch.setattr(download, "_update", lambda: True)
                assert download._update_alone() is False
            done.set()
        threading.Thread(target=other, daemon=True).start()
        assert done.wait(5) and download._busy.locked() and download._update_alone() is True
    assert not download._busy.locked()


def test_listing_errors(monkeypatch):
    class Bad:
        def __init__(self, o): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def extract_info(self, *a, **k): raise RuntimeError("ERROR: [youtube:tab] x: HTTP Error 404: Not Found")
    y = download._ytdlp()
    monkeypatch.setattr(y, "YoutubeDL", Bad)
    with pytest.raises(MediaError, match="no channel or playlist"):
        download.listing("https://www.youtube.com/@x/videos")
    Bad.extract_info = lambda *a, **k: dict(title="x", entries=iter([None, dict(id="q")]))
    with pytest.raises(MediaError, match="No videos"):
        download.listing("https://www.youtube.com/@x/videos")


def test_old_videos(client):
    from clipper import config
    p = channels.begin(vid(20)["url"], "old", Recipe())
    later = time.time() + 8 * 86400
    with store.edit(p.id) as q:
        q.status = "ready"
    assert jobs.tidy(later) == []  # off unless chosen
    client.put("/api/settings", json=dict(values=dict(keep_days=7)))
    try:
        assert p.id not in jobs.tidy(time.time())
        with store.edit(p.id) as q:
            q.status = "running"
        assert p.id not in jobs.tidy(later)
        with store.edit(p.id) as q:
            q.status = "error"
        with pytest.MonkeyPatch.context() as m:  # only this one: other tests keep theirs
            m.setattr(store, "all_projects", lambda: [store.get(p.id)])
            assert jobs.tidy(later) == [p.id]
        assert not store.folder(p.id).exists()
    finally:
        config.save_settings(config.Settings())


def test_only_the_top_clips_are_followed(client):
    url = "https://www.twitch.tv/nasa/clips?filter=clips&range=24hr"
    clips = [vid(n, views=v) for n, v in enumerate([900, 500, 300, 2, 2, 2, 1, 1])]
    assert [v["views"] for v in channels._top(url, clips, 5)] == [900, 500, 300]
    assert channels._top("https://www.twitch.tv/nasa/videos", clips, 5) == clips and channels._top(url, [], 5) == []
    assert len(channels._top(url, [vid(n, views=1) for n in range(60)], 2)) == 10
    client.shown[:] = clips
    f = channels.add(url, Recipe(), min_minutes=0, most=5)
    client.shown[3:] = client.shown[:2:-1]  # the same ones that nobody watched, in another order
    assert channels.check(f.id) == 0
    client.shown[4]["views"] = 700  # one of them climbed
    assert channels.check(f.id) == 1
