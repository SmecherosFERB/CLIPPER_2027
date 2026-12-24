"""Recordings without a picture, and the sound wave."""
import re
import subprocess
import time
import wave
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from clipper import compose, media, signals, soundwave, store, transcribe
from clipper.models import Recipe
from clipper.render import Timeline
from clipper.server import app

ROOT = Path(__file__).parent.parent


def tone(f: Path, seconds=12) -> Path:
    """Loud in the first half, almost silent in the second."""
    t = np.arange(16000 * seconds) / 16000
    x = np.sin(2 * np.pi * 300 * t) * np.where(t < seconds / 2, .5, .01)
    with wave.open(str(f), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return f


def ff(*a):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, a)], check=True)


def test_the_wave_follows_the_finished_clip(tmp_path):
    wav = tone(tmp_path / "a.wav")
    v = soundwave.levels(wav, 0, 12, Timeline([(0, 12)], 1, 30))
    assert len(v) >= 240 and min(v[10:110]) > 90 and max(v[130:230]) < 15
    cut = soundwave.levels(wav, 0, 12, Timeline([(4, 8)], 2, 30))  # the silence now starts after one second
    assert len(cut) < 50 and cut[10] > 90 and cut[30] < 15
    assert soundwave.levels(tmp_path / "none.wav", 0, 5, Timeline([(0, 5)], 1, 30)) == []
    b = soundwave.bars(v, 3)
    assert len(b) == soundwave.BARS and b.argmax() == soundwave.BARS // 2 and np.allclose(b, b[::-1]) and b[0] < .4 < .9 < b.max()
    assert set(soundwave.bars([], 1)) == {.07}


def test_the_preview_draws_the_same_wave():
    ts = (ROOT / "web/src/preview.tsx").read_text("utf-8")
    assert re.search(r"BARS = (\d+), TICK = (\d+)", ts).groups() == (str(soundwave.BARS), str(soundwave.TICK))
    py = (ROOT / "clipper/soundwave.py").read_text("utf-8")
    for x in (".8", ".75", ".07"):
        assert x in py and "0" + x in ts


def test_the_wave_is_drawn():
    W, H = 180, 320
    pl = dict(duration=10, background="color", background_color="#000000", background_color2="#FFFFFF", background_image="", radius=0, divider=0, divider_color="#FFFFFF", drift=0, smooth=False,
              box=(0, 0, 1, 1), shots=[dict(s=0, e=10, layout="fill", panels=[dict(dst=(0, 0, 1, 1), path=[(0, 0, 0, 1, 1)])])], zooms=[], beats=[], wave=[100] * 200)
    src = [np.full((90, 160), 60, np.uint8), np.full((45, 80), 128, np.uint8), np.full((45, 80), 128, np.uint8)]
    y = lambda **b: compose.Compositor(pl, W, H, Recipe(brand=b)).frame(src, 1, 1, 0)[:W * H].reshape(H, W).copy()
    on, off = y(wave=True, wave_y=.5, wave_height=.2), y()
    rows = np.flatnonzero((on > 200).any(1))
    assert not (off > 200).any() and 150 < rows.mean() < 170 and 50 < len(rows) < 70 and (on[160] > 200).sum() > 40


@pytest.mark.parametrize(("cover", "aspect"), [(True, "9:16"), (False, "1:1")])
def test_a_recording_becomes_clips(tmp_path, monkeypatch, cover, aspect):
    monkeypatch.setattr(transcribe, "full", lambda *a: ("en", []))
    monkeypatch.setattr(signals, "reactions", lambda wav, dur, *a: np.zeros(signals.grid(dur), np.float32))
    wav, f = tone(tmp_path / "a.wav", 20), tmp_path / "Talk.mp3"
    if cover:
        ff("-f", "lavfi", "-i", "color=red:s=300x300", "-frames:v", 1, tmp_path / "c.png")
        ff("-i", wav, "-i", tmp_path / "c.png", "-map", "0:a", "-map", "1:v", "-c:v", "png", "-disposition:v", "attached_pic", f)
    else:
        ff("-i", wav, f)
    with pytest.raises(media.MediaError):
        media.probe(f)  # elsewhere a picture is still needed
    r = Recipe(find=dict(count_mode="fixed", count=1, min_len=5, max_len=10), frame=dict(aspect=aspect, height=720))
    with TestClient(app) as c:
        got = c.post("/api/uploads", data=dict(recipe=r.model_dump_json()), files=dict(file=("Talk.mp3", f.read_bytes(), "audio/mpeg")))
        assert got.status_code == 200, got.text
        pid = got.json()["id"]
        try:
            for _ in range(600):
                p = store.get(pid)
                if p.status == "error" or (p.status == "ready" and not store.working(p)):
                    break
                time.sleep(.1)
            assert p.status == "ready" and p.source.recording and p.recipe.brand.wave and abs(p.source.duration - 20) < .3, p.error
            assert (p.source.width, p.source.height) == soundwave.SIZES[aspect] and not list(store.folder(pid).glob("*part*")) and not list(store.folder(pid).glob("source.*"))
            assert p.clips and p.clips[0].render.status == "done", p.clips
            pl = c.get(f"/api/projects/{pid}/clips/{p.clips[0].id}/plan").json()
            assert pl["wave"] and {s["layout"] for s in pl["shots"]} == {"fit"}
        finally:
            store.delete(pid)


def test_podcast_feeds():
    from clipper import channels, download
    for u in ("https://feeds.example.com/show", "https://example.com/show/feed", "https://example.com/podcast.xml?x=1", "http://example.com/a.rss"):
        assert channels.page(u) == u
    for u in ("https://example.com/watch/feedback", "https://example.com/", "https://example.com/video.mp4", "https://feeds.example.com/"):
        assert channels.page(u) == ""
    got = download._entry(dict(url="https://x.y/1.mp3#__youtubedl_smuggle=%7B%7D", id="https://x.y/1.mp3#__youtubedl_smuggle=%7B%7D", title="One", duration=60))
    assert got["url"] == got["id"] == "https://x.y/1.mp3"
