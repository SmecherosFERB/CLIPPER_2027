"""The app end to end on a synthetic video: upload, analysis, render, editing, download."""
import csv
import io
import json
import re
import subprocess
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from clipper import config, llm, media
from clipper.server import app

ASS = {"captions": {"animation": "box"}, "find": {"min_len": 4, "max_len": 8, "count_mode": "fixed", "count": 2, "genre": "gaming"},
       "frame": {"height": 720, "layout": "fit"}}


@pytest.fixture(scope="module")
def client():
    with TestClient(app, base_url="http://localhost") as c:
        yield c


@pytest.fixture(scope="module")
def video(tmp_path_factory):
    """20 s: a weak tone with a strong moment at second 12. No speech, so no transcription models."""
    f = tmp_path_factory.mktemp("v") / "source_video.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=20", "-f", "lavfi", "-i",
                    "aevalsrc='(0.02+0.6*between(t,12,14))*sin(2*PI*300*t)':d=20:s=48000", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(f)], check=True)
    return f


@pytest.fixture(scope="module")
def project(client, video):
    import numpy as np

    from clipper import signals, transcribe
    mp = pytest.MonkeyPatch()  # the tests do not download models
    mp.setattr(transcribe, "full", lambda *a: ("ro", []))
    mp.setattr(signals, "reactions", lambda wav, dur, *a: np.zeros(signals.grid(dur), np.float32))
    with video.open("rb") as f:
        r = client.post("/api/uploads", data={"recipe": json.dumps(ASS)}, files={"file": ("Meciul meu.mp4", f, "video/mp4")})
    assert r.status_code == 200, r.text
    yield wait(client, r.json()["id"])
    mp.undo()


def wait(client, pid, seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        p = client.get(f"/api/projects/{pid}").json()
        if p["status"] in ("error", "cancelled") or (p["status"] == "ready" and all(c["render"]["status"] in ("done", "error", "none") for c in p["clips"])):
            return p
        time.sleep(.1)
    raise AssertionError(f"took too long: {p['status']} {p['stage']}")


def test_upload_to_rendered_clips(client, project):
    assert project["status"] == "ready", project["error"]
    assert project["source"]["title"] == "Meciul meu" and len(project["clips"]) == 2
    best = max(project["clips"], key=lambda c: c["score"])
    assert best["start"] < 13 < best["end"]
    for c in project["clips"]:
        assert c["render"]["status"] == "done", c["render"]["error"]
        f = config.PROJECTS / project["id"] / "clips" / c["render"]["file"]
        i = media.probe(f)
        assert (i["width"], i["height"]) == (720, 1280) and i["has_audio"]
        assert abs(i["duration"] - (c["end"] - c["start"])) < .15


def test_black_bar_detection(tmp_path):
    f = tmp_path / "bars.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:d=3,pad=640:480:0:60", "-pix_fmt", "yuv420p", str(f)], check=True)
    assert media.picture_box(f, 3) == pytest.approx([0, .125, 1, .75], abs=.01)


def test_edit_marks_dirty_and_rerenders(client, project):
    pid, c = project["id"], project["clips"][1]
    u = f"/api/projects/{pid}/clips/{c['id']}"
    r = client.patch(u, json={"title": "Titlu nou țâșnit", "overrides": {"cuts": {"speed": 2}, "brand": {"disclosure": "#ad"}}}).json()
    assert r["dirty"] and r["title"] == "Titlu nou țâșnit"
    assert client.patch(u, json={"overrides": {"cuts": {"speed": 50}}}).status_code == 422
    assert client.patch(u, json={"start": 5, "end": 5.2}).status_code == 400
    plan = client.get(u + "/plan").json()
    assert plan["length"] == pytest.approx((c["end"] - c["start"]) / 2, abs=.1)
    assert client.post(f"/api/projects/{pid}/render", json={}).json()["ids"] == [c["id"]]
    p = wait(client, pid)
    d = next(x for x in p["clips"] if x["id"] == c["id"])
    assert not d["dirty"] and d["render"]["duration"] == pytest.approx(plan["length"], abs=.1)


def test_inserts_are_saved_in_order(client, project):
    pid, c = project["id"], project["clips"][0]
    u = f"/api/projects/{pid}/clips/{c['id']}"
    one = dict(asset="0123456789", s=c["start"] + 2, e=c["start"] + 3)
    got = client.patch(u, json={"inserts": [one, one | dict(s=c["start"], e=c["start"] + 1, style="card")]}).json()
    assert [x["style"] for x in got["inserts"]] == ["card", "full"] and got["dirty"]
    assert client.patch(u, json={"inserts": [one | dict(asset="../../etc")]}).status_code == 422
    assert client.patch(u, json={"inserts": []}).json()["inserts"] == []
    note = dict(text="Alpha", s=c["start"] + 1, e=c["start"] + 2)
    assert [x["text"] for x in client.patch(u, json={"notes": [note, note | dict(text="First", s=c["start"])]}).json()["notes"]] == ["First", "Alpha"]
    assert client.patch(u, json={"notes": [note | dict(color="red")]}).status_code == 422
    client.patch(u, json={"notes": []})
    got = client.patch(u, json={"scenes": [dict(s=c["start"], e=c["start"] + 2, layout="right")]}).json()
    assert got["scenes"][0]["layout"] == "right" and client.get(u + "/plan").json()["shots"][0]["e"] == pytest.approx(2, abs=.02)
    client.patch(u, json={"scenes": []})


def test_a_clip_can_be_copied(client, project, monkeypatch):
    from clipper import jobs, store
    from clipper.models import Word
    asked = []
    monkeypatch.setattr(jobs, "refine_later", lambda *a: asked.append(a))
    pid, c = project["id"], project["clips"][0]
    base = f"/api/projects/{pid}/clips/"
    client.patch(base + c["id"], json={"title": "First", "overrides": {"captions": {"color": "#112233"}}})
    new = client.post(base + c["id"] + "/copy").json()
    assert new["id"] != c["id"] and new["title"] == "First" and new["overrides"]["captions"]["color"] == "#112233" and new["render"]["status"] == "none"
    client.patch(base + new["id"], json={"title": "Second"})
    with store.edit(pid) as p:
        x = next(x for x in p.clips if x.id == new["id"])
        x.refined, x.words = False, [Word(s=x.start, e=x.start + .5, t="a")]
    more = client.post(base + new["id"] + "/copy").json()["id"]
    assert [a[1] for a in asked] == [more]  # the precise transcription, still to come, comes for the copy too
    client.delete(base + more)
    clips = client.get(f"/api/projects/{pid}").json()["clips"]
    assert [x["title"] for x in clips[:2]] == ["First", "Second"]
    assert client.delete(base + new["id"]).status_code == 200
    assert client.post(base + "missing0/copy").status_code == 404


def test_clips_joined_into_one(client, project):
    from clipper import media, store
    pid = project["id"]
    clips = client.get(f"/api/projects/{pid}").json()["clips"]
    a = next(c for c in clips if c["render"]["file"])
    assert client.post(f"/api/projects/{pid}/join", json={"ids": [a["id"]]}).status_code == 422
    r = client.post(f"/api/projects/{pid}/join", json={"ids": [a["id"], a["id"]]})
    assert r.status_code == 200, r.text
    f = client.get(r.json()["url"])
    assert f.status_code == 200 and "_joined.mp4" in f.headers["content-disposition"]
    got, one = media.probe(store.folder(pid) / "joined.mp4"), media.probe(store.folder(pid) / "clips" / a["render"]["file"])
    assert got["duration"] == pytest.approx(2 * one["duration"], abs=.2) and got["width"] == one["width"]
    b = client.post(f"/api/projects/{pid}/clips/{a['id']}/copy").json()
    assert client.post(f"/api/projects/{pid}/join", json={"ids": [a["id"], b["id"]]}).status_code == 409  # not rendered yet
    client.delete(f"/api/projects/{pid}/clips/{b['id']}")


def test_other_titles(client, project, monkeypatch):
    from clipper import brain
    monkeypatch.setattr(brain, "ready", lambda: dict(meaning=False))
    pid, c = project["id"], project["clips"][0]
    got = client.get(f"/api/projects/{pid}/clips/{c['id']}/titles")
    assert got.status_code == 200 and isinstance(got.json(), list)


def test_cut_list(client, project):
    from clipper.edl import edl
    pid, c = project["id"], project["clips"][0]
    got = client.get(f"/api/projects/{pid}/clips/{c['id']}/edl")
    assert got.status_code == 200 and got.text.startswith("TITLE: ") and "  V     C        " in got.text and ".edl" in got.headers["content-disposition"]
    assert "attachment" in client.get(f"/api/projects/{pid}/source?download=true").headers["content-disposition"]
    x = edl("One\nTwo", "a.mp4", [(0, 2), (3, 4.5)], 60, 1, 30000 / 1001).split("\r\n")
    assert x[0] == "TITLE: One Two"
    assert x[3] == "001  AX       V     C        00:00:59:28 00:01:01:28 00:00:00:00 00:00:02:00"
    assert x[8].startswith("002  AX       V     C        00:01:02:") and x[8].endswith("00:00:02:00 00:00:03:15")
    fast = edl("t", "a.mp4", [(0, 3)], 0, 1.5, 24, sound=False).split("\r\n")
    assert fast[3:5] == ["001  AX       V     C        00:00:00:00 00:00:03:00 00:00:00:00 00:00:02:00", "M2   AX       036.0                00:00:00:00"]


def test_look_of_one_clip_for_all(client, project):
    pid, (a, b) = project["id"], project["clips"][:2]
    u = f"/api/projects/{pid}/clips/"
    find = client.get(f"/api/projects/{pid}").json()["recipe"]["find"]
    client.patch(u + a["id"], json={"overrides": {"captions": {"color": "#112233"}, "find": {"count": 1}}})
    client.patch(u + b["id"], json={"overrides": {"captions": {"size": 9}}})
    p = client.post(u + a["id"] + "/share").json()
    x, y = (next(c for c in p["clips"] if c["id"] == k["id"]) for k in (a, b))
    assert p["recipe"]["captions"]["color"] == "#112233" and p["recipe"]["find"] == find
    assert x["overrides"] == {} and y["overrides"] == {"captions": {"size": 9}} and y["dirty"]


def test_rejected_edit_leaves_nothing_behind(client, project):
    pid, cid = project["id"], project["clips"][0]["id"]
    u = f"/api/projects/{pid}/clips/{cid}"

    def now():
        return next(c for c in client.get(f"/api/projects/{pid}").json()["clips"] if c["id"] == cid)
    before = now()
    assert client.patch(u, json={"title": "Alt titlu", "overrides": {"cuts": {"speed": 50}}}).status_code == 422
    assert now() == before


def test_impossible_words_are_dropped(client, project):
    pid, c = project["id"], project["clips"][0]
    u = f"/api/projects/{pid}/clips/{c['id']}"
    a = c["start"]
    r = client.patch(u, json={"words": [{"s": a + 2, "e": a + 1, "t": "invers"}, {"s": a + 1, "e": a + 1.5, "t": "bun"},
                                        {"s": a + 9000, "e": a + 9001, "t": "departe"}, {"s": a + 2, "e": a + 3, "t": "  "}]}).json()
    assert [w["t"] for w in r["words"]] == ["bun"]
    client.patch(u, json={"words": []})


def test_preview_survives_cancelling_renders(client, project, video, tmp_path):
    f = tmp_path / "a.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-c", "copy", str(f)], check=True)
    pid = client.post("/api/uploads", data={"recipe": json.dumps(ASS)}, files={"file": ("a.mkv", f.open("rb"))}).json()["id"]
    client.post(f"/api/projects/{pid}/cancel")
    end = time.time() + 20
    while not client.get(f"/api/projects/{pid}").json()["source"]["preview"] and time.time() < end:
        if client.get(f"/api/projects/{pid}").json()["status"] in ("cancelled", "error"):
            client.post(f"/api/projects/{pid}/start", json={})
        time.sleep(.2)
    assert client.get(f"/api/projects/{pid}").json()["source"]["preview"] == "preview.mp4"
    client.delete(f"/api/projects/{pid}")


def test_render_request_while_analysis_stops(client, project, video, monkeypatch):
    """A render requested exactly when the analysis stops must not leave the project "in progress" forever."""
    import threading

    from clipper import jobs, media
    inside, go = threading.Event(), threading.Event()

    def slow(pid, ev):
        inside.set()
        go.wait(10)
        if ev.is_set():
            raise media.Cancelled()
    monkeypatch.setattr(jobs, "analyze", slow)
    pid = project["id"]
    client.post(f"/api/projects/{pid}/start", json={})
    assert inside.wait(10)
    client.post(f"/api/projects/{pid}/cancel")
    client.post(f"/api/projects/{pid}/render", json={"ids": [project["clips"][0]["id"]]})
    go.set()
    assert wait(client, pid, 20)["status"] == "cancelled"
    monkeypatch.undo()
    end = time.time() + 30
    while client.post(f"/api/projects/{pid}/start", json={}).status_code == 409 and time.time() < end:  # the requested render is still working
        time.sleep(.2)
    p = wait(client, pid)
    assert p["status"] == "ready"
    project.update(p)


def test_manual_clip_zip_and_delete(client, project):
    pid = project["id"]
    c = client.post(f"/api/projects/{pid}/clips", json={"start": 1, "end": 4}).json()
    assert c["manual"]
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/projects/{pid}/zip").content))
    names = z.namelist()
    assert sum(n.endswith(".mp4") for n in names) == 2 and "clips.csv" in names and z.testzip() is None
    rows = list(csv.DictReader(io.StringIO(z.read("clips.csv").decode("utf-8-sig"))))
    assert len(rows) == 2 and all(x["title"] != "'" and x["description"] != "'" for x in rows)  # an empty field stays empty
    assert client.delete(f"/api/projects/{pid}/clips/{c['id']}").status_code == 200
    r = client.get(f"/api/projects/{pid}/clips/{project['clips'][0]['id']}/video", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100


def test_find_again_replaces_clips(client, project):
    pid = project["id"]
    rec = json.loads(json.dumps(ASS))
    rec["find"].update(count=1)
    rec["auto_render"] = False
    assert client.post(f"/api/projects/{pid}/start", json={"recipe": rec}).status_code == 200
    p = wait(client, pid)
    assert len(p["clips"]) == 1 and p["clips"][0]["render"]["status"] == "none"


def test_bad_input(client):
    assert client.post("/api/projects", json={"urls": ["nu e link"]}).status_code == 400
    assert client.post("/api/uploads", files={"file": ("x.exe", b"MZ")}).status_code == 400
    assert client.post("/api/uploads", files={"file": ("x.mp4", b"nu sunt video")}).status_code == 400
    for path in ("0000000000", "..%2f..%2fetc", "zzz"):
        assert client.get(f"/api/projects/{path}").status_code == 404
    assert client.get("/api/library/..%2Fsettings").status_code == 404


def test_other_sites_cannot_drive_the_app(client):
    assert client.post("/api/projects", json={"urls": []}, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert client.get("/api/boot", headers={"host": "rau.example.com"}).status_code == 403
    assert client.get("/api/boot", headers={"host": "192.168.1.4:8027"}).status_code == 200


def test_settings_never_leak_or_move_the_key(client):
    put = lambda **v: client.put("/api/settings", json={"values": v}).json()
    s = put(llm_provider="anthropic", llm_api_key="sk-secret")
    assert s["has_key"] and "sk-secret" not in client.get("/api/boot").text
    assert put(download_height=720)["has_key"]
    assert not put(llm_provider="openai", llm_base_url="http://rau/v1")["has_key"]
    put(llm_provider="none", download_height=1080)


def test_presets(client):
    from clipper.models import Recipe
    r = client.post("/api/presets", json={"name": "A mea", "recipe": Recipe().model_dump()}).json()
    assert any(p["name"] == "A mea" for p in r["presets"])
    assert not any(p["name"] == "A mea" for p in client.delete(f"/api/presets/{r['id']}").json()["presets"])


def test_llm_proposals_are_clamped(monkeypatch):
    from test_finder import DULL, GOOD, finder
    f = finder([DULL, GOOD, DULL], min_len=10, max_len=20)
    n = len(f.sents)
    picks = llm.Picks(clips=[dict(first=4, last=n + 50, hook=95, flow=300, value=80, interest=90),
                             dict(first=900, last=901, hook=1, flow=1, value=1, interest=1)])
    monkeypatch.setattr(llm, "ask", lambda *a: picks)
    got = f.score(llm.propose(f, "Test", 3))
    assert len(got) == 1 and got[0].end - got[0].start <= 21
    llm.blend(got[0])
    assert got[0].reasons[0] == "ai" and 0 <= got[0].score <= 1


@pytest.fixture
def ai_server():
    """Imitates the Claude API and an OpenAI-compatible one; keeps the requests it receives."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class H(BaseHTTPRequestHandler):
        reply = {"clips": [{"id": 0, "title": "Titlu", "description": "Descriere?", "hashtags": ["bani"]}]}
        stop = "end_turn"

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append((self.path, dict(self.headers), body))
            text = json.dumps(H.reply)
            if "messages" in self.path:
                out = {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "stop_reason": H.stop, "stop_sequence": None,
                       "content": [{"type": "text", "text": text}] if H.stop == "end_turn" else [], "usage": {"input_tokens": 1, "output_tokens": 1}}
            else:
                out = {"choices": [{"message": {"content": "```json\n" + text + "\n```"}}]}
            raw = json.dumps(out).encode()
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_port}", seen, H
    s.shutdown()


def test_claude_request_and_refusal(ai_server, monkeypatch):
    url, seen, H = ai_server
    monkeypatch.setenv("ANTHROPIC_BASE_URL", url)
    s = config.Settings(llm_provider="anthropic", llm_api_key="k")
    assert llm.ask("s", "u", llm.Copies, s).clips[0].title == "Titlu"
    body = seen[0][2]
    assert body["output_config"]["format"]["type"] == "json_schema" and body["fallbacks"] == "default"
    H.stop = "refusal"
    with pytest.raises(llm.LLMError):
        llm.ask("s", "u", llm.Copies, s)


def test_openai_compatible_request(ai_server):
    url, seen, H = ai_server
    s = config.Settings(llm_provider="openai", llm_base_url=url + "/v1", llm_model="qwen")
    assert llm.ask("s", "u", llm.Copies, s).clips[0].hashtags == ["bani"]
    assert seen[0][0] == "/v1/chat/completions" and "Authorization" not in seen[0][1]
    H.reply = {"altceva": 1}
    with pytest.raises(llm.LLMError):
        llm.ask("s", "u", llm.Copies, s)
    with pytest.raises(llm.LLMError):
        llm.ask("s", "u", llm.Copies, config.Settings(llm_provider="openai", llm_base_url="http://127.0.0.1:9/v1", llm_model="x"))


def test_startup_removes_interrupted_exports(client, project):
    from clipper import store
    f = store.folder(project["id"]) / "export_abc123.zip"
    f.write_bytes(b"x")
    store.load_all()
    assert not f.exists() and (store.folder(project["id"]) / "project.json").exists()


def test_file_names_follow_the_template(client, project):
    pid = project["id"]
    client.post(f"/api/projects/{pid}/render", json={})  # earlier tests have changed the clips
    p = wait(client, pid)
    done = [c for c in p["clips"] if c["render"]["file"]]
    recipe, c, nr = p["recipe"], done[0], f"{p['clips'].index(done[0]) + 1:02d}"
    try:
        for tpl, want in (("{source}-{nr}", f"Meciul_meu-{nr}.mp4"), ("{score}/../{nr}", f"{c['score']}_{nr}.mp4"), ("{sursa}-{scor}", f"Meciul_meu-{c['score']}.mp4"), ("???", f"clip_{c['id']}.mp4")):
            r = client.put(f"/api/projects/{pid}/recipe", json=recipe | {"export": recipe["export"] | {"name": tpl}})
            assert r.status_code == 200, r.text
            assert f'"{want}"' in client.get(f"/api/projects/{pid}/clips/{c['id']}/video?download=true").headers["content-disposition"]
        client.put(f"/api/projects/{pid}/recipe", json=recipe | {"export": recipe["export"] | {"name": "acelasi", "txt": False, "srt": False}})
        names = zipfile.ZipFile(io.BytesIO(client.get(f"/api/projects/{pid}/zip").content)).namelist()
        assert sorted(names) == sorted(["clips.csv", *(f"acelasi{n}.{x}" for n in ["", *(f"_{k}" for k in range(2, len(done) + 1))] for x in ("jpg", "mp4"))])
    finally:
        client.put(f"/api/projects/{pid}/recipe", json=recipe)


def test_system_and_storage(client, project):
    s = client.get("/api/system").json()
    assert {"ffmpeg", "Python", "Clipper"} <= set(s["versions"]) and "h264" in s["codecs"] and s["threads"] >= 1
    d = client.get("/api/storage").json()
    assert next(p for p in d["projects"] if p["id"] == project["id"])["bytes"] > 1000 and d["free"] > 0


def test_new_versions_are_not_hidden_by_the_browser_cache(client):
    page = client.get("/")
    assert page.headers["cache-control"] == "no-cache"
    asset = re.search(r"/assets/[^\"]+\.js", page.text)[0]
    assert "immutable" in client.get(asset).headers["cache-control"]
    assert client.get("/", headers={"If-None-Match": page.headers["etag"]}).status_code == 304


def test_rename_project(client, project):
    u = f"/api/projects/{project['id']}"
    before = client.get(u).json()["source"]["title"]
    assert client.patch(u, json={"title": "  My   interview "}).json()["title"] == "My interview"
    assert client.patch(u, json={"title": "   "}).status_code == 400
    assert client.patch(u, json={"title": "x" * 201}).status_code == 422
    assert client.patch("/api/projects/none", json={"title": "x"}).status_code == 404
    assert client.get(u).json()["source"]["title"] == "My interview"
    client.patch(u, json={"title": before})


def test_old_file_name_placeholders():
    """Recipes saved before version 1.2 keep producing the same file names."""
    from clipper.models import Export
    assert Export(name="{nr}_{titlu}_{scor}-{sursa} {data} {altceva}").name == "{nr}_{title}_{score}-{source} {date} {altceva}"
