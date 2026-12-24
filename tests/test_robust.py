"""What can go wrong: damaged files, full disk, low memory, stuck ffmpeg, restarts, network down."""
import errno
import hashlib
import json
import os
import subprocess
import sys
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from clipper import config, download, jobs, media, safe, server, signals, store, transcribe
from clipper.models import Clip, Project, Recipe, Source

GB = 2**30


@pytest.fixture
def client():
    with TestClient(server.app, base_url="http://localhost", raise_server_exceptions=False) as c:
        yield c


@pytest.fixture
def fake_ffmpeg(tmp_path, monkeypatch):
    """A sample ffmpeg written in Python, so it works the same on Linux, macOS and Windows."""
    real, fakes = subprocess.Popen, {}

    def popen(args, *a, **k):
        return real([sys.executable, fakes[args[0]], *map(str, args[1:])] if args[0] in fakes else args, *a, **k)

    def make(script, name="ffmpeg"):
        f = tmp_path / f"{name}.py"
        f.write_text("import os, sys, time\n" + script, "utf-8")
        fakes[name] = str(f)
    monkeypatch.setattr(subprocess, "Popen", popen)
    return make


def died(signal, windows):
    """A sudden end, as each system sees it."""
    return f"import ctypes; ctypes.windll.kernel32.ExitProcess({windows})" if sys.platform == "win32" else f"os.kill(os.getpid(), {signal})"


def put(status="ready", clips=(), **kw):
    p = Project(source=Source(kind="file", file="source.mp4", title="t", duration=60, width=640, height=360, fps=30), status=status, clips=list(clips), **kw)
    store.add(p)
    return p.id


def restart():
    store._cache.clear()
    store._brief.clear()
    return store.load_all()


def test_only_the_projects_in_use_stay_in_memory(monkeypatch):
    monkeypatch.setattr(store, "HOT", 2)
    words = [dict(t="hello", s=0, e=.4)]
    ids = [put(clips=[Clip(start=0, end=5, title=f"c{i}", words=words)]) for i in range(5)]
    try:
        with store.edit(ids[0], save=False) as p:  # not on disk yet: must not be forgotten
            p.progress = .5
        for pid in ids[1:]:
            store.get(pid)
        assert set(store._cache) >= {ids[0], *ids[-2:]} and ids[1] not in store._cache
        assert store.get(ids[0]).progress == .5 and store.get(ids[1]).clips[0].words[0].t == "hello"
        brief = {p.id: p for p in store.all_projects()}
        assert set(ids) <= set(brief) and brief[ids[1]].clips[0].title == "c1" and not brief[ids[1]].clips[0].words
        with store.edit(ids[2]) as p:
            p.clips[0].title = "new"
        assert next(p for p in store.all_projects() if p.id == ids[2]).clips[0].title == "new"
        store.get(ids[3])
        store.get(ids[4])
        (store.folder(ids[1]) / "project.json").write_text("{", "utf-8")  # damaged while the app runs
        store._cache.pop(ids[1], None)
        assert store.get(ids[1]).id == ids[1]
    finally:
        for pid in ids:
            store.delete(pid)


# -- settings and projects on disk ---------------------------------------------


@pytest.mark.parametrize("raw", ["", "{", "[]", "null", '{"render_workers": 99, "vocabulary": "Cluj"}', '{"encoder": 5, "device": null, "vocabulary": "Cluj"}'])
def test_bad_settings_fall_back(raw):
    config._FILE.write_text(raw)
    try:
        s = config.load_settings()
        assert 1 <= s.render_workers <= 8 and s.encoder == "auto"
        assert s.vocabulary == ("Cluj" if "Cluj" in raw else "")
    finally:
        config._FILE.unlink()


@pytest.mark.parametrize("raw", ["{}", "null", "[1, 2]", '[{"name": 5}, {"id": "x"}, 7]', "\x00\x00"])
def test_bad_presets_do_not_break_the_app(client, raw):
    from clipper import presets
    presets._FILE.write_text(raw)
    try:
        assert client.get("/api/boot").status_code == 200
        assert client.post("/api/presets", json={"name": "a mea", "recipe": {}}).status_code == 200
    finally:
        presets._FILE.unlink()


def test_damaged_project_is_recovered():
    pid = put(clips=[Clip(start=1, end=9, title="bun"), Clip(start=10, end=20)])
    f = store.folder(pid) / "project.json"
    d = json.loads(f.read_text())
    d["recipe"]["captions"]["size"] = "uriaș"
    d["recipe"]["audio"]["loudness"] = -16
    d["clips"][1]["start"] = "x"
    f.write_text(json.dumps(d))
    restart()
    p = store.get(pid)
    assert p.status == "ready" and [c.title for c in p.clips] == ["bun"] and "damaged" in p.notes[0]
    assert p.recipe.audio.loudness == -16 and p.recipe.captions == Recipe().captions  # a wrong size goes back to the default
    assert (f.parent / "project.damaged.json").exists()


def test_old_recipe_keeps_what_is_still_valid(client):
    raw = {"captions": {"size": 5, "animation": "nu mai există"}, "find": {"min_len": 50, "max_len": 10}, "frame": 7, "ceva": 1, "auto_render": False}
    r = client.post("/api/recipe", json=raw).json()
    d = Recipe().model_dump()
    assert r["captions"] == d["captions"] | {"size": 5} and r["frame"] == d["frame"] and r["auto_render"] is False
    Recipe.model_validate(r)


@pytest.mark.parametrize("raw", ["", '{"id": "abc', "null", "[]"])
def test_truncated_project_with_video_can_be_resumed(raw):
    pid = put()
    d = store.folder(pid)
    (d / "source.mp4").write_bytes(b"video")
    (d / "project.json").write_text(raw)
    restart()
    p = store.get(pid)
    assert p.status == "error" and "Resume" in p.error and p.source.file == "source.mp4"


def test_interrupted_work_continues_but_never_loops():
    a, b = put("running"), put("ready", [Clip(start=1, end=9)])
    with store.edit(b) as p:
        p.clips[0].render.status = "running"
    cid = store.get(b).clips[0].id
    for _ in range(2):
        todo, renders = restart()
        assert a in todo and (b, [cid]) in renders
        for x in (a, b):  # the program crashes again in the same place
            with store.edit(x) as p:
                p.status = "running" if x == a else "ready"
                for c in p.clips:
                    c.render.status = "running"
    todo, renders = restart()
    assert a not in todo and not any(x == b for x, _ in renders)
    assert "several times" in store.get(a).error and "several times" in store.get(b).notes[-1]
    store.delete(a), store.delete(b)


def test_clean_stop_leaves_work_queued(monkeypatch):
    pid = put("ready", [Clip(start=1, end=9)])
    cid = store.get(pid).clips[0].id
    began = threading.Event()

    def slow(folder, src, clip, r, genre, progress, cancel, plain=False):
        began.set()
        cancel.wait(20)
        raise media.Cancelled()
    monkeypatch.setattr(jobs, "render", slow)
    monkeypatch.setattr(jobs, "_closing", False)
    jobs.queue_render(pid, [cid])
    assert began.wait(5)
    jobs.shutdown()
    time.sleep(.5)
    _, renders = restart()
    assert (pid, [cid]) in renders
    store.delete(pid)


# -- disk and memory -------------------------------------------------------------


def full(*a, **k):
    raise OSError(errno.ENOSPC, "No space left on device")


def test_full_disk_is_explained(client, monkeypatch):
    pid = put()
    monkeypatch.setattr(store, "write_text", full)
    r = client.patch(f"/api/projects/{pid}/clips/nu", json={})
    assert r.status_code == 404
    r = client.put(f"/api/projects/{pid}/recipe", json=Recipe().model_dump())
    assert r.status_code == 507 and r.json()["detail"] == safe.FULL
    jobs._finish(pid, "error", safe.FULL)  # the state reaches the user even if it cannot be saved
    assert store.get(pid).error == safe.FULL
    assert client.delete(f"/api/projects/{pid}").status_code == 200  # deleting works with a full disk too


def test_app_starts_with_unfinished_work_and_a_full_disk(monkeypatch):
    pid = put("running")
    write = store.write_text
    monkeypatch.setattr(store, "write_text", full)
    with TestClient(server.app, base_url="http://localhost") as c:
        assert c.get(f"/api/projects/{pid}").json()["error"] == safe.FULL
    monkeypatch.setattr(store, "write_text", write)
    store.delete(pid)


def test_big_upload_refused_before_it_starts(client, monkeypatch):
    monkeypatch.setattr(safe, "free_disk", lambda p: GB)
    r = client.post("/api/uploads", files={"file": ("a.mp4", b"0" * 2 * 2**20)})
    assert r.status_code != 507
    monkeypatch.setattr(safe, "free_disk", lambda p: 10 * 2**20)
    r = client.post("/api/uploads", files={"file": ("a.mp4", b"0" * 2 * 2**20)})
    assert r.status_code == 507 and "Not enough disk space" in r.json()["detail"]


def test_atomic_write_keeps_the_old_file(tmp_path, monkeypatch):
    f = tmp_path / "a.json"
    safe.write_json(f, [1])
    monkeypatch.setattr(os, "fsync", full)
    with pytest.raises(OSError):
        safe.write_json(f, [2])
    assert safe.read_json(f) == [1] and list(tmp_path.iterdir()) == [f]


@pytest.mark.parametrize("free, model", [(8, "large-v3-turbo"), (2, "small"), (.9, "base"), (.6, "base")])
def test_model_fits_in_memory(monkeypatch, free, model):
    monkeypatch.setattr(transcribe, "memory", lambda: (int(free * GB), 16 * GB))
    monkeypatch.setattr(transcribe, "_loaded", set())
    transcribe.fresh()
    assert transcribe._fits("large-v3-turbo") == model and transcribe.lowered == (model != "large-v3-turbo")


def test_renders_wait_for_memory(monkeypatch):
    left = [int(.2 * GB)]
    monkeypatch.setattr(jobs, "memory", lambda: (left[0], 4 * GB))
    ev, order = threading.Event(), []

    def one(name, hold):
        with jobs._room(ev):
            order.append(name)
            hold.wait(5)
    a, b = threading.Event(), threading.Event()
    b.set()
    x = threading.Thread(target=one, args=("a", a))
    x.start()
    time.sleep(.1)
    y = threading.Thread(target=one, args=("b", b))
    y.start()
    time.sleep(.3)
    assert order == ["a"]  # the first starts anyway, the second waits
    a.set()
    x.join()
    y.join(5)
    assert order == ["a", "b"] and jobs._going == 0


# -- ffmpeg ------------------------------------------------------------------------


def test_stuck_ffmpeg_is_stopped(fake_ffmpeg, tmp_path):
    fake_ffmpeg("time.sleep(60)")
    t = time.time()
    with pytest.raises(media.MediaError, match="stopped making progress"):
        media.run(["-i", "x", tmp_path / "y.mp4"], idle=1)
    assert time.time() - t < 6


def test_stuck_ffmpeg_can_be_cancelled(fake_ffmpeg, tmp_path):
    fake_ffmpeg("time.sleep(60)")
    ev = threading.Event()
    threading.Timer(.3, ev.set).start()
    t = time.time()
    with pytest.raises(media.Cancelled):  # we are reading from it, so only the watcher can stop it
        signals.visual(tmp_path / "x.mp4", 30, lambda x: None, ev)
    assert time.time() - t < 6


@pytest.mark.parametrize("script, text", [
    (died(9, 0xC0000017), "memory"),
    (died(11, 0xC0000005), "0xc0000005" if sys.platform == "win32" else "signal 11"),
    ("print('av: No space left on device', file=sys.stderr); sys.exit(1)", "disk is full"),
], ids=["memory", "blocked", "disk"])
def test_killed_ffmpeg_is_explained(fake_ffmpeg, tmp_path, script, text):
    fake_ffmpeg(script)
    with pytest.raises(media.MediaError, match=text):
        media.run(["-i", "x", tmp_path / "y.mp4"])


@pytest.mark.parametrize("out", ["", "{}", "[]", '{"streams": [{"codec_type": "video"}]}', '{"streams": [{"codec_type": "video", "width": 0, "height": 0}]}', "nu e json"])
def test_strange_ffprobe_answers(fake_ffmpeg, tmp_path, out):
    fake_ffmpeg(f"print({out!r})", "ffprobe")
    with pytest.raises(media.MediaError):
        media.probe(tmp_path / "x.mp4")


def test_broken_audio_track_does_not_stop_the_video(tmp_path):
    f = tmp_path / "a.wav"
    assert not media.wav_ok(f)
    f.write_bytes(b"RIFF\x00\x00")
    assert not media.wav_ok(f)
    import wave
    with wave.open(str(f), "w") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(b"\0\0" * 16000)
    assert media.wav_ok(f)
    f.write_bytes(f.read_bytes()[:9000])  # half written
    assert not media.wav_ok(f)


def test_failed_render_is_retried_on_cpu(monkeypatch):
    pid = put("ready", [Clip(start=1, end=9)])
    cid = store.get(pid).clips[0].id
    tries = []

    def flaky(folder, src, clip, r, genre, progress, cancel, plain=False):
        tries.append(plain)
        if not plain:
            raise media.MediaError("nvenc: out of memory")
        return dict(file="x.mp4", size=1, duration=8, took=1, at=1)
    monkeypatch.setattr(jobs, "render", flaky)
    monkeypatch.setattr(jobs, "_closing", False)
    jobs.queue_render(pid, [cid])
    end = time.time() + 10
    while time.time() < end and store.get(pid).clips[0].render.status != "done":
        time.sleep(.05)
    assert tries == [False, True] and store.get(pid).clips[0].render.status == "done"
    store.delete(pid)


# -- models ------------------------------------------------------------------------


@pytest.fixture
def models(monkeypatch, tmp_path):
    monkeypatch.setattr(transcribe, "MODELS", tmp_path)
    monkeypatch.setattr(transcribe, "memory", lambda: (16 * GB, 16 * GB))
    monkeypatch.setattr(transcribe, "_loaded", set())
    monkeypatch.setattr(transcribe, "_no_cuda", False)

    def have(name, whole=True):
        d = tmp_path / "whisper" / f"models--Systran--faster-whisper-{name}" / "snapshots" / "a"
        d.mkdir(parents=True)
        good = hashlib.sha256(b"x").hexdigest()
        (d / good).write_bytes(b"x" if whole else b"y")
        (d / "model.bin").symlink_to(good)
        return d
    return have


def test_corrupt_model_is_downloaded_again(models, monkeypatch):
    d = models("small", whole=False)

    def load(name, dev):
        if (d / "model.bin").exists():
            raise RuntimeError("Unable to open file 'model.bin'")
        return "model"
    monkeypatch.setattr(transcribe, "_model", load)
    monkeypatch.setattr(transcribe, "device", lambda: "cpu")
    assert transcribe._get("small") == "model"


@pytest.mark.parametrize("links", [True, False])
def test_only_damaged_model_files_are_deleted(tmp_path, monkeypatch, links):
    """As on disk: the name in blobs/ is the hash, but the big file lives in another store under another name. Windows has no symlinks."""
    monkeypatch.setattr(transcribe, "MODELS", tmp_path)
    root = tmp_path / "whisper" / "models--Systran--faster-whisper-small"
    snap, store_ = root / "snapshots" / "abc", tmp_path / "whisper" / "blobs"
    for d in (snap, root / "blobs", root / "trees", store_):
        d.mkdir(parents=True)
    big, small = b"model" * 99, b"{}"
    h_big, h_small = hashlib.sha256(big).hexdigest(), hashlib.sha1(b"blob 2\0{}").hexdigest()
    safe.write_json(root / "trees" / "abc.json", {"files": {"model.bin": {"blob_id": "1" * 40, "lfs_sha256": h_big}, "config.json": {"blob_id": h_small}}})
    if links:
        (store_ / "alt-nume").write_bytes(big)
        (root / "blobs" / h_big).symlink_to(store_ / "alt-nume")
        (root / "blobs" / h_small).write_bytes(small)
        (snap / "model.bin").symlink_to(os.path.join("..", "..", "blobs", h_big))
        (snap / "config.json").symlink_to(os.path.join("..", "..", "blobs", h_small))
    else:
        (snap / "model.bin").write_bytes(big)
        (snap / "config.json").write_bytes(small)
    (snap / "necunoscut.txt").write_bytes(b"?")
    assert not transcribe._drop_damaged("small") and (snap / "model.bin").read_bytes() == big
    (snap / "model.bin").write_bytes(b"taiat")
    assert transcribe._drop_damaged("small")
    assert sorted(x.name for x in snap.iterdir()) == ["config.json", "necunoscut.txt"]


def test_good_model_is_not_deleted_when_memory_runs_out(models, monkeypatch):
    d = models("small")

    def load(name, dev):
        raise RuntimeError("std::bad_alloc")
    monkeypatch.setattr(transcribe, "_model", load)
    monkeypatch.setattr(transcribe, "device", lambda: "cpu")
    with pytest.raises(media.MediaError, match="memory"):
        transcribe._get("small")
    assert (d / "model.bin").read_bytes() == b"x" and not transcribe._drop_damaged("small")


def test_offline_uses_a_model_already_there(models, monkeypatch):
    models("base")

    def load(name, dev):
        if name != "base":
            raise ConnectionError("offline")
        return "base"
    monkeypatch.setattr(transcribe, "_model", load)
    monkeypatch.setattr(transcribe, "device", lambda: "cpu")
    assert transcribe._get("large-v3-turbo") == "base"


def test_offline_without_models_says_what_to_do(models, monkeypatch):
    def load(name, dev):
        raise ConnectionError("offline")
    monkeypatch.setattr(transcribe, "_model", load)
    monkeypatch.setattr(transcribe, "device", lambda: "cpu")
    with pytest.raises(media.MediaError, match="internet"):
        transcribe._get("small")


def test_broken_gpu_falls_back_to_cpu(models, monkeypatch):
    def load(name, dev):
        if dev == "cuda":
            raise RuntimeError("Library libcublas.so.12 is not found")
        return dev
    monkeypatch.setattr(transcribe, "_model", load)
    monkeypatch.setattr(transcribe, "_has_cuda", lambda: True)
    assert transcribe._get("small") == "cpu" and transcribe.device() == "cpu"


def test_long_transcription_resumes(tmp_path, monkeypatch):
    import wave
    wav, part = tmp_path / "a.wav", tmp_path / "p.json"
    with wave.open(str(wav), "w") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(np.zeros(16000 * 1000, np.int16).tobytes())
    monkeypatch.setattr(transcribe, "BLOCK", 300.0)
    seen, crash = [], [True]

    class W:
        def __init__(self, a): self.start, self.end, self.word = a, a + .4, " cuvânt"

    class Seg:
        end = 5
        words = [W(1), W(2)]

    def run(name, audio, lang):
        seen.append(round(len(audio) / 16000))
        if len(seen) == 3 and crash.pop():
            raise RuntimeError("cade")
        return [Seg()]
    monkeypatch.setattr(transcribe, "_run", run)
    go = lambda: transcribe.full(wav, 1000, "ro", lambda x: None, threading.Event(), part)
    with pytest.raises(RuntimeError):
        go()
    lang, words = go()
    assert lang == "ro" and seen == [300, 300, 400, 400] and [w[0] for w in words] == [1, 2, 301, 302, 601, 602]


# -- download ----------------------------------------------------------------------


@pytest.fixture
def site(monkeypatch, tmp_path):
    import yt_dlp
    monkeypatch.setattr(download, "can_update", lambda: False)
    calls = []

    def play(*steps):
        it = iter(steps)

        def one(y, url, dest, progress, cancel):
            calls.append(1)
            x = next(it)
            if isinstance(x, Exception):
                raise x
            return x
        monkeypatch.setattr(download, "_fetch", one)

        class Fast(threading.Event):
            def wait(self, t=None): return False
        return lambda: download.fetch("https://youtu.be/x", tmp_path, lambda x: None, Fast())
    play.calls, play.err = calls, yt_dlp.utils.DownloadError
    return play


def test_network_trouble_is_retried(site):
    go = site(site.err("Read timed out."), site.err("HTTP Error 503"), {"file": "source.mp4"})
    assert go()["file"] == "source.mp4" and len(site.calls) == 3


def test_youtube_refusing_for_a_moment_is_retried(site):
    no = site.err("ERROR: [youtube] x: Requested format is not available")
    assert site(no, no, {"file": "source.mp4"})()["file"] == "source.mp4"
    with pytest.raises(media.MediaError, match="few minutes"):
        site(no, no, no)()
    with pytest.raises(media.MediaError, match="no downloadable video"):  # on other sites there is no point in insisting
        site(site.err("ERROR: [Instagram] x: Requested format is not available"))()


def test_network_down_is_explained(site):
    with pytest.raises(media.MediaError, match="internet"):
        site(*[site.err("Failed to resolve: Temporary failure in name resolution")] * 4)()


@pytest.mark.parametrize("e", [KeyError("formats"), TypeError("NoneType"), OSError(errno.ENOSPC, "No space left on device"), PermissionError(13, "denied", "/x")])
def test_any_other_download_error_is_a_sentence(site, e):
    with pytest.raises(media.MediaError) as x:
        site(e)()
    assert len(str(x.value)) > 20
    assert not download._busy.locked()


def test_changed_site_updates_ytdlp_once(site, monkeypatch):
    done = []
    monkeypatch.setattr(download, "can_update", lambda: True)
    monkeypatch.setattr(download, "_age", lambda: 7200)
    monkeypatch.setattr(download, "_update", lambda: done.append(1) or True)
    assert site(site.err("HTTP Error 403: Forbidden"), {"file": "a"})()["file"] == "a" and done == [1]
    with pytest.raises(media.MediaError, match="403"):
        site(*[site.err("HTTP Error 403: Forbidden")] * 2)()


def test_interrupted_update_is_repaired(monkeypatch):
    state, calls = ["2026.12.1"], []

    def pip(*a):
        calls.append(a)
        state[0] = "" if len(calls) == 1 else "2026.12.1"
        return len(calls) > 1
    monkeypatch.setattr(download, "_installed", lambda: state[0])
    monkeypatch.setattr(download, "_pip", pip)
    assert download._update() is False and state[0] and calls[1][0] == "--force-reinstall" and "2026.12.1" in calls[1][1]


# -- server ------------------------------------------------------------------------


def test_unknown_error_is_a_sentence(client, monkeypatch):
    monkeypatch.setattr(server, "library", lambda: 1 / 0)
    r = client.get("/api/boot")
    assert r.status_code == 500 and "Diagnostic" in r.json()["detail"]


def test_report_has_no_secrets(client):
    client.put("/api/settings", json={"values": {"llm_provider": "openai", "llm_api_key": "sk-SECRET", "llm_base_url": "http://om:parola@local/v1"}})
    put()
    t = client.get("/api/report").text
    assert "ffmpeg" in t and "Memory" in t and "Log:" in t and "SECRET" not in t and "parola" not in t
    config._FILE.unlink()


def test_dead_process_leaves_a_trace(tmp_path):
    env = os.environ | {"CLIPPER_DATA": str(tmp_path)}
    run = lambda code: subprocess.run([sys.executable, "-c", "from clipper import report; report.begin(); " + code], env=env, capture_output=True, text=True)
    assert run("import faulthandler; faulthandler._sigsegv()").returncode
    r = run("print(report.last_crash)")
    assert "Segmentation fault" in r.stdout or "access violation" in r.stdout


@pytest.mark.skipif(not hasattr(os, "getuid") or os.getuid() == 0, reason="root poate scrie oriunde")
def test_readonly_data_folder_is_explained(tmp_path):
    tmp_path.chmod(0o500)
    r = subprocess.run([sys.executable, "-m", "clipper", "--no-browser", "--port", "8999"], env=os.environ | {"CLIPPER_DATA": str(tmp_path / "x")}, capture_output=True, text=True, timeout=60)
    assert r.returncode and "Traceback" not in r.stderr and "folder" in r.stderr.lower()


# -- AI and intermediate files -------------------------------------------------------


@pytest.mark.parametrize("body", [b"", b"null", b"[]", b'{"choices": []}', b'{"choices": [{"message": null}]}', b'{"choices": [{"message": {"content": 5}}]}',
                                  b'{"choices": [{"message": {"content": ["x"]}}]}', b'{"choices": [{"message": {"content": "{\\"clips\\": 7}"}}]}', b"<html>502</html>"])
def test_ai_server_nonsense_is_an_llm_error(monkeypatch, body):
    import httpx

    from clipper import llm
    monkeypatch.setattr(httpx, "post", lambda url, **k: httpx.Response(200, content=body, request=httpx.Request("POST", url)))
    with pytest.raises(llm.LLMError):
        llm.ask("s", "u", llm.Picks, config.Settings(llm_provider="openai", llm_model="m", llm_base_url="http://x/v1"))


def test_busy_ai_server_is_asked_again(monkeypatch):
    import httpx

    from clipper import llm
    codes = [503, 429, 200]
    body = b'{"choices": [{"message": {"content": [{"type": "text", "text": "{\\"clips\\": []}"}]}}]}'
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(httpx, "post", lambda url, **k: httpx.Response(codes.pop(0), content=body, request=httpx.Request("POST", url)))
    assert llm.ask("s", "u", llm.Picks, config.Settings(llm_provider="openai", llm_model="m", llm_base_url="http://x/v1")).clips == [] and not codes


@pytest.mark.parametrize("d", [None, [], {}, {"lang": "ro"}, {"lang": None, "words": []}, {"lang": "ro", "words": [[1, 2]]}, {"lang": "ro", "words": [["a", 2, "x"]]}, {"lang": "ro", "words": [{"s": 1}]}])
def test_strange_transcripts_are_ignored(d):
    assert not jobs._good(d) and jobs._good({"lang": "ro", "words": [[0, 1.5, "da"]]})
    pid = put()
    safe.write_json(store.folder(pid) / "words.json", d)
    assert jobs.clip_words(pid, 0, 5) == ([], False)


def test_damaged_stage_is_computed_again(tmp_path):
    f = tmp_path / "x.json"
    for raw in ("", "[]", '{"m": [1]}', "7"):
        f.write_text(raw)
        assert jobs._cached(f, lambda: {"m": [1], "c": []}, keys={"m", "c"}) == {"m": [1], "c": []} == safe.read_json(f)


@pytest.mark.parametrize("err", [KeyError("x"), IndexError("x"), ValueError("x")])
def test_no_error_leaves_a_video_working_forever(monkeypatch, err):
    def broken(*a, **k):
        raise err
    pid = put("queued", [Clip(start=1, end=9)])
    cid = store.get(pid).clips[0].id
    monkeypatch.setattr(jobs, "analyze", broken)
    monkeypatch.setattr(jobs, "render", broken)
    jobs._run(pid, threading.Event())
    jobs._render(pid, cid, threading.Event())
    p = store.get(pid)
    assert p.status == "error" and p.error and p.clips[0].render.status == "error" and p.clips[0].render.error


def test_deleted_while_working_is_not_an_error(monkeypatch, caplog):
    pid = put("queued", [Clip(start=1, end=9)])
    cid = store.get(pid).clips[0].id

    def vanish(*a, **k):
        if pid in [p.id for p in store.all_projects()]:
            store.delete(pid)
        raise FileNotFoundError(2, "No such file", "audio.wav")
    monkeypatch.setattr(jobs, "analyze", vanish)
    jobs._run(pid, threading.Event())
    jobs._render(pid, cid, threading.Event())
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


@pytest.mark.parametrize("part, err", [("full", media.MediaError("Transcription needs memory")), ("full", RuntimeError("ceva")), ("visual", media.MediaError("The image does not work"))])
def test_error_in_one_stage_reaches_the_user(monkeypatch, part, err):
    """A stage that fails stops the others; that must not look like a cancellation."""
    pid = put("queued")
    d = store.folder(pid)
    (d / "source.mp4").write_bytes(b"x")

    def broken(*a, **k):
        raise err

    def slow(result):
        def go(*a, **k):
            for _ in range(100):
                if any(isinstance(x, threading.Event) and x.is_set() for x in [*a, *k.values()]):
                    raise media.Cancelled()
                time.sleep(.02)
            return result
        return go
    info = {"duration": 60.0, "width": 640, "height": 360, "fps": 30.0, "has_audio": True, "hdr": False}
    monkeypatch.setattr(media, "probe", lambda *a, **k: info)
    monkeypatch.setattr(media, "extract_wav", lambda src, dst, ev: dst.write_bytes(b"x"))
    monkeypatch.setattr(media, "wav_ok", lambda f: True)
    monkeypatch.setattr(signals, "reactions", slow({}))
    monkeypatch.setattr(signals, "visual", slow(([], [])))
    monkeypatch.setattr(transcribe, "full", slow(([], "ro")))
    monkeypatch.setattr(transcribe if part == "full" else signals, part, broken)
    ev = threading.Event()
    jobs._run(pid, ev)
    p = store.get(pid)
    assert p.status == "error" and p.error == (str(err) if isinstance(err, media.MediaError) else safe.explain(err)), (p.status, p.error)


def test_ffmpeg_without_subtitles_is_explained_at_start(fake_ffmpeg, monkeypatch):
    monkeypatch.setattr(media, "_FULL_FFMPEG", ())
    fake_ffmpeg("print(' V....D libx264   H.264') if '-encoders' in sys.argv else print(' ... scale   V->V')")
    with pytest.raises(media.MediaError, match="libass"):
        media.require_ffmpeg()
    fake_ffmpeg("print(' V....D mpeg4   MPEG-4') if '-encoders' in sys.argv else print(' ... ass   V->V')")
    with pytest.raises(media.MediaError, match="libx264"):
        media.require_ffmpeg()


def test_full_ffmpeg_is_found_outside_path(tmp_path, monkeypatch):
    (tmp_path / "ffmpeg").write_text("")
    monkeypatch.setenv("PATH", "ceva")
    monkeypatch.setattr(media, "_FULL_FFMPEG", (str(tmp_path / "nu"), str(tmp_path)))
    monkeypatch.setattr(media, "_lacks", lambda: "" if str(tmp_path) in os.environ["PATH"] else "Missing.")
    media.require_ffmpeg()
    assert os.environ["PATH"] == f"{tmp_path}{os.pathsep}ceva"


def test_one_app_per_data_folder(tmp_path):
    code = "import sys, time; from pathlib import Path; from clipper import safe; print(safe.only_one(Path(sys.argv[1]), float(sys.argv[2])), flush=True); time.sleep(float(sys.argv[3]))"
    run = lambda wait, stay: subprocess.Popen([sys.executable, "-c", code, str(tmp_path), str(wait), str(stay)], stdout=subprocess.PIPE, text=True)
    a = run(0, 60)
    assert a.stdout.readline().strip() == "True"
    assert run(0, 0).communicate(timeout=30)[0].strip() == "False"
    b = run(20, 0)  # waits until the first one closes, even if killed
    time.sleep(1)
    a.kill()
    a.wait()
    assert b.communicate(timeout=30)[0].strip() == "True"


def test_strange_site_data_is_cleaned():
    odd = [None, [], {}, "x", 5, -1, True, float("nan"), [None], [{}], [{"start_time": None, "end_time": 1, "value": 2}], [{"start_time": 1, "end_time": 2, "value": .5}], ["a"], {"a": 1}]
    for k in ("title", "channel", "uploader", "duration", "language", "heatmap", "chapters", "tags"):
        for v in odd:
            m = download._meta({k: v})
            assert isinstance(m["title"] + m["channel"] + m["language"], str) and all(len(x) == 3 for x in m["heatmap"] + m["chapters"])
            signals.heat(m["heatmap"], 60)
            safe.json.dumps(m, allow_nan=False)


def test_stop_works_while_the_ai_is_thinking():
    ev = threading.Event()
    threading.Timer(.2, ev.set).start()
    t = time.time()
    with pytest.raises(media.Cancelled):
        jobs._wait_for(ev, time.sleep, 20)
    assert time.time() - t < 3
    assert jobs._wait_for(threading.Event(), lambda a: a + 1, 1) == 2
    with pytest.raises(ZeroDivisionError):
        jobs._wait_for(threading.Event(), lambda: 1 / 0)


def test_claude_answer_in_the_wrong_shape_is_asked_again(monkeypatch):
    from types import SimpleNamespace as N

    import anthropic

    from clipper import llm
    good = llm.Picks(clips=[])

    def client(answers):
        def parse(**k):
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        monkeypatch.setattr(anthropic, "Anthropic", lambda **k: N(beta=N(messages=N(parse=parse))))
    st = config.Settings(llm_provider="anthropic", llm_api_key="x")
    for first in (N(stop_reason="schema_enforcement_failed", parsed_output=None), json.JSONDecodeError("x", "y", 0)):
        client([first, N(stop_reason="end_turn", parsed_output=good)])
        assert llm.ask("s", "u", llm.Picks, st) is good
        client([first, first])
        with pytest.raises(llm.LLMError):
            llm.ask("s", "u", llm.Picks, st)
    client([N(stop_reason="refusal", parsed_output=None)])
    with pytest.raises(llm.LLMError, match="refused"):
        llm.ask("s", "u", llm.Picks, st)


@pytest.mark.parametrize("url", ["http://[::1", "http://a:port/x", "http://a:99999/x", "https://ex ample.com/a", "https://" + "a" * 5000 + ".com", "https://a.com/\x00", "https://", "//a.com/x", "a\nb", "ytsearch:x"])
def test_strange_links_are_refused_clearly(client, url):
    r = client.post("/api/projects", json={"urls": [url], "recipe": {}})
    assert r.status_code == 400 and "valid link" in r.json()["detail"]
    assert download.check_url(" youtu.be/abc ") == "https://youtu.be/abc" and download.check_url("https://ro.wikipedia.org/wiki/Ștefan?x=ă b".replace(" ", ""))


@pytest.mark.parametrize("err, text", [
    ("[youtube:truncated_id] abc: Incomplete YouTube ID abc. URL looks truncated.", "incomplete"),
    ("[youtube] x: Sign in to confirm your age. This video may be inappropriate for some users.", "age-restricted"),
    ("[youtube] x: Sign in to confirm you\u2019re not a bot. Use --cookies", "robot"),
    ("[youtube] x: Join this channel to get access to members-only content like this video", "members"),
    ("[youtube] x: Premieres in 3 hours", "not started"),
    ("[youtube] x: The uploader has not made this video available in your country", "country"),
    ("[youtube] x: This video is DRM protected", "DRM"),
    ("[youtube] x: Video unavailable. This video has been removed by the uploader", "no longer a video"),
    ("[generic] File: Unable to download webpage: HTTP Error 429: Too Many Requests", "too many requests"),
    ("[youtube] x: HTTP Error 429: Too Many Requests", "robot"),
    ("[youtube] aB403cD_xYz: Requested format is not available", "limiting"),
    ("[Instagram] x: Requested format is not available", "no downloadable video"),
    ("[vimeo] 1: The web client only works when logged-in. Use --cookies", "signed in"),
    ("[Instagram] x: Requested content is not available, rate-limit reached or login required", "signed in"),
    ("unable to download video data: HTTP Error 403: Forbidden", "403"),
    ("Unable to connect to proxy', OSError('Tunnel connection failed: 502 Bad Gateway')", "internet"),
])
def test_site_errors_are_translated(err, text):
    assert text in download._explain(Exception("ERROR: " + err))


def test_password_is_checked_before_the_upload(monkeypatch):
    """Without a password the request body must not be read at all."""
    import asyncio
    monkeypatch.setattr(server, "PASSWORD", "secret")
    read, sent = [], []

    async def receive():
        read.append(1)
        return {"type": "http.request", "body": b"x", "more_body": True}

    async def send(m):
        sent.append(m)
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "path": "/api/uploads", "raw_path": b"/api/uploads", "query_string": b"", "root_path": "",
             "scheme": "http", "server": ("localhost", 80), "client": ("10.0.0.9", 1), "headers": [(b"host", b"localhost"), (b"content-type", b"multipart/form-data; boundary=z"), (b"content-length", b"500")]}
    asyncio.run(server.app(scope, receive, send))
    assert sent[0]["status"] == 401 and not read and any(k == b"www-authenticate" for k, _ in sent[0]["headers"])


def test_password_still_works(client, monkeypatch):
    monkeypatch.setattr(server, "PASSWORD", "secret")
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/projects", auth=("x", "gresit")).status_code == 401
    assert client.get("/api/projects", headers={"Authorization": "Basic ###"}).status_code == 401
    assert client.get("/api/projects", auth=("oricine", "secret")).status_code == 200
    assert client.get("/api/health", headers={"Host": "rau.com"}, auth=("x", "secret")).status_code == 200


def test_our_own_mistake_is_not_reported_as_deleted(client, monkeypatch, caplog):
    assert client.get("/api/projects/0000000000").status_code == 404

    def broken(*a):
        raise KeyError("camp")
    monkeypatch.setattr(store, "get", broken)
    r = client.get("/api/projects/0000000000")
    assert r.status_code == 500 and any(x.levelname == "ERROR" for x in caplog.records)


def _slow_text(monkeypatch, seconds):
    """Fake precise transcription: the same words, in capitals."""
    calls = []

    def refine(d, start, end, lang, notes):
        calls.append((start, end))
        time.sleep(seconds)
        return [[a, b, t.upper()] for a, b, t in safe.read_json(d / "words.json")["words"] if start <= (a + b) / 2 <= end]
    monkeypatch.setattr(jobs, "_refine", refine)
    monkeypatch.setattr(jobs, "WAIT", .3)
    return calls


def _until(what, seconds=8):
    t = time.time()
    while not what() and time.time() - t < seconds:
        time.sleep(.05)
    assert what()


def _spoken(clips=()):
    pid = put("ready", clips)
    safe.write_json(store.folder(pid) / "words.json", {"lang": "ro", "words": [[float(i), i + .5, f"w{i}"] for i in range(60)]})
    return pid


def test_trimming_answers_fast_and_text_improves_later(client, monkeypatch):
    words = [{"s": i, "e": i + (.5 if i < 29 else 1.1), "t": f"corectat{i}"} for i in range(20, 30)]  # the last one reaches a little past the edge
    pid = _spoken([Clip(start=20, end=29.5, words=words)])
    cid = store.get(pid).clips[0].id
    _slow_text(monkeypatch, 1)
    t = time.time()
    r = client.patch(f"/api/projects/{pid}/clips/{cid}", json={"start": 15, "end": 35})
    assert r.status_code == 200 and time.time() - t < 1
    assert [w["t"] for w in r.json()["words"]] == [f"w{i}" for i in range(15, 20)] + [f"corectat{i}" for i in range(20, 30)] + [f"w{i}" for i in range(30, 35)]
    want = [f"W{i}" for i in range(15, 20)] + [f"corectat{i}" for i in range(20, 30)] + [f"W{i}" for i in range(30, 35)]
    _until(lambda: [w.t for w in store.get(pid).clips[0].words] == want)
    assert store.get(pid).clips[0].rev  # an open editor learns that something changed
    _until(lambda: not jobs._later)


def test_late_text_never_overwrites_corrections(client, monkeypatch):
    pid = _spoken()
    calls = _slow_text(monkeypatch, 1)
    r = client.post(f"/api/projects/{pid}/clips", json={"start": 2, "end": 9})
    cid = r.json()["id"]
    assert r.json()["words"][0]["t"] == "w2" and not r.json()["refined"]
    mine = [dict(w, t="al meu") for w in r.json()["words"]]
    assert client.patch(f"/api/projects/{pid}/clips/{cid}", json={"words": mine}).status_code == 200
    _until(lambda: not jobs._later)
    assert {w.t for w in store.get(pid).clips[0].words} == {"al meu"} and calls
    assert store.get(pid).clips[0].rev == 0


def test_many_trims_do_not_pile_up(client, monkeypatch):
    pid = _spoken([Clip(start=20, end=30, words=[{"s": 21, "e": 21.5, "t": "w21"}])])
    cid = store.get(pid).clips[0].id
    _slow_text(monkeypatch, .8)
    t = time.time()
    ts = [threading.Thread(target=client.patch, args=(f"/api/projects/{pid}/clips/{cid}",), kwargs={"json": {"start": 19 - k, "end": 31 + k}}) for k in range(8)]
    [x.start() for x in ts]
    [x.join() for x in ts]
    assert time.time() - t < 3
    client.delete(f"/api/projects/{pid}/clips/{cid}")
    _until(lambda: not jobs._later, 20)


def test_a_full_disk_stops_ffmpeg_early_with_a_clear_message(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "free_disk", lambda p: 2**20)
    with pytest.raises(media.MediaError, match="disk is full"):
        media.run(["-re", "-f", "lavfi", "-i", "testsrc=d=30", "-f", "matroska", "-flush_packets", "1", tmp_path / "x.mkv"])
