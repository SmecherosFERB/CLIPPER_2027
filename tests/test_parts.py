"""Very long streams: a small copy of everything, and only the chosen moments in full quality."""
import subprocess
import threading

import numpy as np
import pytest

from clipper import download, media, parts, render
from clipper.models import Clip, Recipe, Source, Word
from clipper.safe import read_json


@pytest.fixture(scope="module")
def stream(tmp_path_factory):
    """Two copies of the same 3-minute "stream": 160x90 and 640x360, with a sound that never repeats and a picture that gets brighter."""
    d = tmp_path_factory.mktemp("stream")
    noise = np.random.default_rng(3).normal(0, 1, 16000 * 180)
    noise *= np.repeat(np.random.default_rng(4).uniform(200, 6000, 720), 4000)
    pcm = d / "n.raw"
    pcm.write_bytes(np.clip(noise, -32000, 32000).astype("<i2").tobytes())
    out = {}
    for name, w, h in (("small", 160, 90), ("full", 640, 360)):
        out[name] = d / f"{name}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=black:s={w}x{h}:r=10:d=180,geq=lum='16+T':cb=128:cr=128", "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", str(pcm),
                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-g", "20", "-c:a", "aac", "-shortest", str(out[name])], check=True)
    return out


@pytest.fixture
def project(tmp_path, stream, monkeypatch):
    (tmp_path / "source.mp4").write_bytes(stream["small"].read_bytes())
    media.extract_wav(tmp_path / "source.mp4", tmp_path / "audio.wav")
    asked = []

    def site(url, dest, a, b, cancel):
        """Cuts at a key picture before the moment asked for, like a real site, and does not say where."""
        asked.append((a, b))
        s = max(0, a - 1.4)
        f = dest / f"part_{int(a * 10)}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(s), "-i", str(stream["full"]), "-t", str(b - s + 1), "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(f)], check=True)
        return f
    monkeypatch.setattr(download, "fetch_part", site)
    src = Source(kind="url", url="https://www.twitch.tv/videos/1", file="source.mp4", duration=180, width=640, height=360, fps=10, light=True)
    return tmp_path, src, asked


def test_part_is_placed_by_its_sound(project):
    d, src, asked = project
    assert parts.bring(d, src, 90, 100, threading.Event())
    assert asked == [(50, 140)]
    got = parts.pick(d, src, 90, 100)
    assert not got.light and got.height == 360 and abs(got.shift - 48.6) < .02
    assert not parts.bring(d, src, 95, 120, threading.Event()) and len(asked) == 1  # made longer: already there
    assert parts.pick(d, src, 10, 20) is src
    assert "shift" not in src.model_dump_json()


def test_clip_comes_from_the_part(project):
    d, src, _ = project
    clip = Clip(start=90, end=94, words=[Word(s=90.5, e=91, t="hello"), Word(s=91.2, e=93.5, t="there.")])
    r = Recipe.model_validate(dict(frame=dict(aspect="16:9", layout="center"), captions=dict(enabled=False), hook=dict(enabled=False), audio=dict(clean=0, normalize=False), look=dict(auto=False), export=dict(cover=False)))

    def light():
        res = render.render(d, src, clip, r, "talk", lambda x: None, threading.Event())
        f = d / "clips" / res["file"]
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "1", "-i", str(f), "-frames:v", "1", "-vf", "scale=16:9,format=gray", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        return float(np.frombuffer(raw, np.uint8).mean())
    before = light()
    parts.bring(d, src, clip.start, clip.end, threading.Event())
    assert abs(light() - before) <= 1.6  # the same moment: the picture gets brighter by about 1.2 every second


def test_wrong_piece_is_not_used(project, monkeypatch, stream):
    d, src, _ = project

    def site(url, dest, a, b, cancel):
        f = dest / "part_x.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "0", "-i", str(stream["full"]), "-t", "5", "-c", "copy", str(f)], check=True)
        return f
    monkeypatch.setattr(download, "fetch_part", site)
    with pytest.raises(media.MediaError):
        parts.bring(d, src, 90, 100, threading.Event())
    assert not list(d.glob("part_*")) and not read_json(d / "parts.json", [])
    assert parts.pick(d, src, 90, 100) is src


def test_which_videos_come_in_parts(monkeypatch):
    from clipper import config
    formats = [dict(height=360), dict(height=1080)]
    info = dict(extractor_key="TwitchVod", duration=4 * 3600, height=1080, formats=formats)
    s = config.Settings()
    monkeypatch.setattr(download, "load_settings", lambda: s)
    assert download._in_parts(info)
    for other in (dict(duration=1800), dict(extractor_key="Youtube"), dict(height=360), dict(formats=[dict(height=1080)]), dict(duration=None), dict(formats=None)):
        assert not download._in_parts(info | other)
    s.whole_streams = True
    assert not download._in_parts(info)


def test_sound_in_pieces_is_the_same(tmp_path, stream, monkeypatch):
    media.extract_wav(stream["small"], tmp_path / "a.wav")
    monkeypatch.setattr(media, "PIECE", 40)
    media.extract_wav(stream["small"], tmp_path / "b.wav")
    a, b = media.read_wav(tmp_path / "a.wav"), media.read_wav(tmp_path / "b.wav")
    assert abs(len(a) - len(b)) <= 1600
    n = min(len(a), len(b))
    assert float(np.corrcoef(a[:n], b[:n])[0, 1]) > .99
    assert sorted(x.name for x in tmp_path.iterdir()) == ["a.wav", "b.wav"]
    stop = threading.Event()
    stop.set()
    with pytest.raises(media.Cancelled):
        media.extract_wav(stream["small"], tmp_path / "c.wav", stop)
    assert not (tmp_path / "c.wav").exists()


def test_parts_come_ahead_and_leave_when_unused(project):
    d, src, asked = project
    with parts.Ahead(d, src, [(50, 55), (130, 135)], threading.Event()) as x:
        x._t.join(60)
    assert len(asked) == 2 and not parts.pick(d, src, 130, 135).light
    assert not parts.bring(d, src, 50, 55, threading.Event())
    assert x.wait(0)  # a download that waits to try again stops when nobody needs it
    parts.prune(d, [(52, 60)])
    left = read_json(d / "parts.json")
    assert len(left) == 1 and sorted(f.name for f in d.glob("part_*")) == [left[0]["file"]]
    stop = threading.Event()
    stop.set()
    with parts.Ahead(d, src, [(130, 135)], stop) as x:
        x._t.join(10)
    assert len(asked) == 2
    with parts.Ahead(d, src.model_copy(update=dict(light=False)), [(130, 135)], threading.Event()) as x:
        assert not x._t.is_alive()  # an ordinary video has nothing to bring
