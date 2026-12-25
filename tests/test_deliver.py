"""Finished clips: copied to a folder, announced with a message."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from clipper import config, deliver, store
from clipper.media import MediaError
from clipper.models import Clip, Project, Recipe, Source


@pytest.fixture
def post():
    """A small service that accepts messages."""
    got, codes = [], []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(codes.pop(0) if codes else 200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}/hook", got, codes
    s.shutdown()


@pytest.fixture
def project(monkeypatch, tmp_path):
    store.on_change(deliver.heard)
    monkeypatch.setattr(deliver.time, "sleep", lambda s: None)
    r = Recipe(auto_render=True)
    r.export.name = "{title}"
    p = Project(source=Source(kind="file", file="source.mp4", title="Two people: a talk", duration=100), recipe=r, status="ready",
                clips=[Clip(start=0, end=30, title="Same", score=90, words=[]), Clip(start=40, end=65, title="Same", score=80, words=[])])
    store.add(p)
    d = store.folder(p.id) / "clips"
    d.mkdir()
    for c in p.clips:
        (d / f"{c.id}.mp4").write_bytes(c.id.encode())
        (d / f"{c.id}.srt").write_text("1", "utf-8")
    yield p
    store.delete(p.id)
    config.save_settings(config.Settings())


def finish(p, *ids):
    for state in ("queued", "running", "done"):
        for i in ids:
            with store.edit(p.id) as q:
                c = next(c for c in q.clips if c.id == i)
                c.render.status, c.render.file, c.render.duration = state, f"{i}.mp4", 30
    deliver._work.submit(lambda: 0).result(20)


def test_copied_and_announced_once(project, post, tmp_path):
    url, got, _ = post
    out = tmp_path / "clips"
    out.mkdir()
    config.save_settings(config.Settings(out_folder=str(out), webhook=url))
    a, b = (c.id for c in project.clips)
    with store.edit(project.id) as q:  # both are waiting before the first is done
        for c in q.clips:
            c.render.status = "queued"
    finish(project, a)
    assert not got
    finish(project, b)
    assert len(got) == 1 and (m := json.loads(got[0][1]))["title"] == "2 clips ready: Two people: a talk" and [c["score"] for c in m["clips"]] == [90, 80] and "0:30" in m["text"]
    d = out / "Two_people_a_talk"
    assert {f.name for f in d.glob("*.mp4")} == {"Same.mp4", f"Same_{b}.mp4"} and (d / "Same.mp4").read_bytes() == a.encode() and not list(d.glob(".*"))
    with store.edit(project.id) as q:
        q.clips[0].title = "Better"
    finish(project, a)  # rendered again under another name: the old copy goes away, the one of the other clip stays
    assert {f.name for f in d.glob("*.mp4")} == {"Better.mp4", f"Same_{b}.mp4"} and not (d / "Same.srt").exists() and json.loads(got[1][1])["title"].startswith("1 clip ready")


def test_other_moments(project, post):
    url, got, codes = post
    config.save_settings(config.Settings(webhook=url))
    def go(status, error="", auto=True):
        with store.edit(project.id) as q:
            q.status, q.recipe.auto_render = "running", auto
        with store.edit(project.id) as q:
            q.status, q.error = status, error
        deliver._work.submit(lambda: 0).result(20)
    go("cancelled")
    go("ready")  # the renders come next: the message waits for them
    assert not got
    go("ready", auto=False)
    go("error", "The video is private.")
    assert [json.loads(b)["event"] for _, b in got] == ["found", "error"] and "private" in json.loads(got[1][1])["text"]
    codes[:] = [500, 200]
    go("error", "x")
    assert len(got) == 4  # a momentary refusal is tried again
    codes[:] = [404]
    go("ready", auto=False)
    assert len(got) == 5 and "refused with error 404" in store.get(project.id).notes[-1]


def test_folder_gone(project, tmp_path):
    config.save_settings(config.Settings(out_folder=str(tmp_path / "gone")))
    finish(project, project.clips[0].id)
    assert "does not exist" in store.get(project.id).notes[-1]
    finish(project, project.clips[0].id)
    assert len(store.get(project.id).notes) == 1


def test_each_service_gets_its_own_form():
    f = lambda u: deliver.request(u, "Title", "text", dict(clips=[1]))
    assert f("https://discord.com/api/webhooks/1/x")["json"]["content"] == "Title\ntext"
    t = f("https://api.telegram.org/bot1:a/sendMessage?chat_id=-5")
    assert t["url"] == "https://api.telegram.org/bot1:a/sendMessage" and t["json"] == dict(chat_id="-5", text="Title\ntext")
    assert f("https://ntfy.sh/me")["content"] == b"Title\ntext" and f("http://nas.local/x")["json"] == dict(text="Title\ntext", title="Title", clips=[1])
    for bad in ("ftp://x", "discord", "https://api.telegram.org/bot1:a/sendMessage"):
        with pytest.raises(MediaError):
            deliver.check_address(bad)


def test_settings_are_checked(tmp_path):
    from fastapi.testclient import TestClient

    from clipper import report
    from clipper.server import app
    with TestClient(app) as c:
        put = lambda **v: c.put("/api/settings", json=dict(values=v))
        try:
            assert put(out_folder="clips").status_code == 400 and put(out_folder=str(tmp_path / "no")).status_code == 400 and put(webhook="x").status_code == 400
            assert put(out_folder=f" {tmp_path} ", webhook="https://ntfy.sh/secret-topic").json()["out_folder"] == str(tmp_path)
            assert "secret-topic" not in report.text({}, "cpu") and put(out_folder="").json()["webhook"]
        finally:
            config.save_settings(config.Settings())
    time.sleep(0)


def test_credit_to_the_channel():
    from clipper import render
    from clipper.captions import build_ass
    from clipper.models import Recipe, Source, credited, fill
    src = Source(kind="url", url="https://www.twitch.tv/videos/1", title="A long night", channel="nasa")
    assert fill("From {channel}: {video}\n{link}\n{other}", src) == "From nasa: A long night\nhttps://www.twitch.tv/videos/1\n{other}"
    file = Source(kind="file", title="mine.mp4")
    assert fill("Credit: {channel}\nThanks", file) == "Thanks"  # nobody to credit
    r = Recipe.model_validate(dict(brand=dict(handle="Credit: {channel}"), end=dict(enabled=True, text="Follow {channel}")))
    done = credited(r, src)
    assert (done.brand.handle, done.end.text) == ("Credit: nasa", "Follow nasa") and r.brand.handle == "Credit: {channel}"
    assert credited(r, file).brand.handle == "" and credited(Recipe(), src) == Recipe()
    text = build_ass([], 5, 1080, 1920, done.captions, done.hook, "", done.brand, False, end=done.end)
    assert "Credit: nasa" in text and "Follow nasa" in text and render.credited is credited
    p = Project(source=src, recipe=Recipe.model_validate(dict(export=dict(footer="{channel}\n{link}"))), clips=[Clip(start=0, end=5, title="T", description="D", hashtags=["a"])])
    assert deliver.caption_text(p, p.clips[0]) == "T\n\nD\n\nnasa\nhttps://www.twitch.tv/videos/1\n\n#a"
    page = (Path(__file__).parents[1] / "web/src/credit.ts").read_text("utf-8")
    assert "channel|video|link" in page and "r.brand.disclosure.trim(), title, description, fill(r.export.footer, src).trim(), tags.trim()" in page  # the same rule and order
