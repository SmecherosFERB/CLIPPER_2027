"""Fonts, subtitle styles, color, transitions, sound effects, covers and the optional models."""
import io
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np
import pytest

from clipper import annotate, brain, bumper, captions, compose, effects, fonts, look, render, translate
from clipper.captions import build_ass, split, stickers
from clipper.config import LIBRARY
from clipper.framing import moments, zoom_at
from clipper.media import MediaError, run
from clipper.models import Brand, Captions, Clip, End, HookTitle, Look, Recipe, Source, Word

ROOT = Path(__file__).parent.parent
WS = [dict(s=.2, e=.5, t="Banii", sp=0, em="💰"), dict(s=.6, e=1, t="contează.", sp=0, em=""), dict(s=1.4, e=1.8, t="Sigur", sp=1, em="🔥"), dict(s=1.9, e=2.4, t="da!", sp=1, em="")]


# -- fonts --------------------------------------------------------------------


def _letters(file: Path) -> set[int]:
    import struct
    b = file.read_bytes()
    n = struct.unpack(">H", b[4:6])[0]
    tab = {t.decode(): o for t, _, o, _ in (struct.unpack(">4sIII", b[12 + 16 * k:28 + 16 * k]) for k in range(n))}
    o = tab["cmap"]
    got = set()
    for k in range(struct.unpack(">H", b[o + 2:o + 4])[0]):
        s = o + struct.unpack(">HHI", b[o + 4 + 8 * k:o + 12 + 8 * k])[2]
        if struct.unpack(">H", b[s:s + 2])[0] == 4:
            m = struct.unpack(">H", b[s + 6:s + 8])[0] // 2
            end, start = (struct.unpack(f">{m}H", b[s + x:s + x + 2 * m]) for x in (14, 16 + 2 * m))
            got |= {c for a, z in zip(start, end) for c in range(a, z + 1)}
    return got


def test_every_font_can_write_romanian():
    every = fonts.builtin()
    assert len(every) >= 16
    for name, f in every.items():
        assert .9 < f["line"] < 2.4 and .3 < f["wide"] < 1.1, name
        assert {ord(c) for c in "ăâîșțĂÂÎȘȚ"} <= _letters(fonts.path(name)), name


def _own_font(tmp: Path) -> bytes:
    f = fonts.path("Anton").read_bytes()
    return f.replace("Anton".encode("utf-16-be"), "Antom".encode("utf-16-be")).replace(b"Anton", b"Antom")


def test_uploaded_font_is_used_and_removed(client, tmp_path):
    r = client.post("/api/fonts", files={"file": ("mine.ttf", _own_font(tmp_path))})
    assert r.status_code == 200, r.text
    f = next(x for x in r.json()["fonts"] if x["mine"])
    assert f["name"] == r.json()["name"] and "Antom" in f["name"]
    assert (fonts.folder({f["name"]}) / f["file"]).exists() and fonts.folder({"Anton"}) != fonts.folder({f["name"]})
    assert client.get(f"/api/fonts/{f['file']}").status_code == 200
    assert client.delete(f"/api/fonts/{f['file']}").status_code == 200
    assert client.delete(f"/api/fonts/{f['file']}").status_code == 404
    assert fonts.info(f["name"])["name"] == "Montserrat ExtraBold"  # a recipe that still names it keeps working
    for name, body in (("x.ttf", b"nothing"), ("x.woff2", b"wOF2"), ("x.ttf", fonts.path("Anton").read_bytes()[:3000]), ("x.ttf", fonts.path("Montserrat ExtraBold").read_bytes())):
        assert client.post("/api/fonts", files={"file": (name, body)}).status_code == 400


# -- subtitles ------------------------------------------------------------------


@pytest.mark.parametrize("anim", ["highlight", "box", "word", "reveal", "plain", "karaoke", "glow", "underline"])
@pytest.mark.parametrize("entrance", ["pop", "fade", "rise", "drop", "blur"])
def test_every_style_is_valid_ass(anim, entrance):
    st = Captions(animation=anim, entrance=entrance, plate=True, by_speaker=True, dim=.5, angle=5, align="left", keywords=True)
    a = build_ass(WS, 3, 1080, 1920, st, HookTitle(style="outline", entrance="slide"), "Titlu", Brand(), False, (), End(enabled=True, text="Urmărește {\\b1}"))
    ev = [x.split(",", 9) for x in a.splitlines() if x.startswith("Dialogue")]
    styles = {x.split(":")[1].split(",")[0].strip() for x in a.splitlines() if x.startswith("Style")}
    assert ev and {e[3] for e in ev} <= styles and "End" in {e[3] for e in ev} and "{\\b1}" not in a
    for e in ev:
        assert e[9].count("{") == e[9].count("}") and e[1] < e[2]
        assert not re.search(r"[{\\](nan|inf)", e[9])
    assert "\\c&H00FFE77F" in a or "\\2c&H00FFE77F" in a  # the second speaker has their own color


def _draw(st: Captions, t: float) -> np.ndarray:
    import tempfile
    f = Path(tempfile.mkdtemp()) / "a.ass"
    f.write_text(build_ass(WS, 3, 540, 960, st, HookTitle(enabled=False), "", Brand(), False), "utf-8")
    from clipper.media import filter_path
    raw = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=540x960:r=20:d=3", "-vf", f"ass={filter_path(f)}:fontsdir={filter_path(fonts.BUNDLED)}",
                          "-ss", str(t), "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(960, 540, 3)


def test_styles_look_different_on_screen():
    base = dict(pop=False, outline_width=0, shadow=0, accent="#00FF00")
    plain = _draw(Captions(animation="plain", **base), .8)
    assert plain.any() and not (plain[..., 1].astype(int) - plain[..., 0] > 60).any()
    kar = [int((x[..., 1].astype(int) - x[..., 0] > 60).sum()) for x in (_draw(Captions(animation="karaoke", **base), t) for t in (.3, .75, .95))]
    assert 0 < kar[0] < kar[1] < kar[2]  # the color advances
    plate = _draw(Captions(animation="plain", plate=True, plate_color="#0000FF", plate_opacity=1, **base), .8)
    assert (plate[..., 2] > 200).sum() > 2 * (plain[..., 2] > 200).sum()
    glow = _draw(Captions(animation="glow", **base), .8)
    assert (glow[..., 1].astype(int) - glow[..., 0] > 60).sum() > 200


def test_stickers_stay_inside_and_apart():
    for align in ("left", "center", "right"):
        for y in (.05, .5, .95):
            st = Captions(emoji=True, emoji_size=4, align=align, y=y, by_speaker=True)
            out = stickers(split(WS, st, 1080, 1920), 3, 1080, 1920, st)
            assert [x["em"] for x in out] == ["💰", "🔥"] and out[0]["b"] <= out[1]["a"]
            for x in out:
                half = x["size"] / 2
                assert half - 1e-3 <= x["x"] <= 1 - half + 1e-3 and half * 9 / 16 - 1e-3 <= x["y"] <= 1 - half * 9 / 16 + 1e-3
                assert (annotate.EMOJI / x["file"]).exists()
    assert stickers(split(WS, Captions(), 1080, 1920), 3, 1080, 1920, Captions()) == []


def test_closing_text_never_covers_the_subtitles():
    st, seams = Captions(emoji=True), [(0, 99, .5)]
    for y in (.1, .4, .5, .55, .8):
        a = build_ass(WS, 3, 1080, 1920, st, HookTitle(), "", Brand(), False, seams, End(enabled=True, text="Follow for more", y=y, entrance="none"))
        got = int(re.search(r",End,.*?\\pos\(540,(\d+)\)", a)[1]) / 1920
        assert abs(got - .5) > .06 and (got == pytest.approx(y, abs=.001) or abs(y - .5) < .12)
    assert [x["em"] for x in stickers(split(WS, st, 1080, 1920), 3, 1080, 1920, st, seams, End(enabled=True, seconds=2))] == ["💰"]


def test_speakers_are_not_mixed_in_a_group():
    ws = [dict(s=i * .3, e=i * .3 + .25, t="cuvânt", sp=i // 2) for i in range(6)]
    assert all(len({w["sp"] for w in g}) == 1 for g in split(ws, Captions(by_speaker=True, max_words=6), 1080, 1920))


# -- color ----------------------------------------------------------------------


def test_grades_add_up():
    first, k = (1.2, -.05, 1.1, 2.0, -3.0), Look(contrast=1.1, brightness=.05, saturation=.8, warmth=.3, tint=-.2, fade=.4)
    a, b, s, du, _ = look.grade(k, first)
    a1, b1, s1, u1, _ = look.grade(k)
    y, u = .3, 12
    assert a * y + b == pytest.approx(a1 * (first[0] * y + first[1]) + b1, abs=1e-3)
    assert s * u + du == pytest.approx(s1 * (first[2] * u + first[3]) + u1, abs=1e-2)
    assert look.grade(Look()) == look.NEUTRAL and look.look_filter(Look()) == ""


def _ramp(f: Path, a: tuple, b: tuple) -> Path:
    """From one color to the other, left to right. The gradients filter does not draw the same thing on every system."""
    t = np.linspace(0, 1, 320)[None, :, None]
    row = np.array(a) * (1 - t) + np.array(b) * t
    raw = np.broadcast_to(row.round().astype(np.uint8), (180, 320, 3)).tobytes() * 50
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "320x180", "-r", "25", "-i", "-", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(f)], input=raw, check=True)
    return f


def _video(f: Path, src: str) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(f)], check=True)
    return f


def test_automatic_correction_helps_bad_footage_and_leaves_good_alone(tmp_path):
    good = look.measure(_ramp(tmp_path / "good.mp4", (5, 5, 5), (245, 245, 245)), 0, 2)
    assert abs(good[0] - 1) < .12 and abs(good[3]) < 1 and abs(good[4]) < 1
    bad = look.measure(_ramp(tmp_path / "bad.mp4", (24, 28, 40), (80, 88, 106)), 0, 2)
    assert bad[0] > 1.15 and bad[3] < -1 and bad[1] > -.1  # more contrast, less blue
    assert look.measure(_video(tmp_path / "black.mp4", "color=black:s=320x180:d=2"), 0, 2) == look.NEUTRAL


def _cube(n=5, f=lambda r, g, b: (b, g, r)) -> str:
    x = [k / (n - 1) for k in range(n)]
    return f"TITLE \"t\"\n# note\nLUT_3D_SIZE {n}\n" + "\n".join(" ".join(f"{v:.5f}" for v in f(r, g, b)) for b in x for g in x for r in x)


def test_lut_is_checked_and_mixed(client, tmp_path):
    for bad in ("", "LUT_3D_SIZE 5\n0 0 0\n", "LUT_1D_SIZE 4\n0 0 0\n", _cube().replace("0.25000", "abc"), "DOMAIN_MAX 4 4 4\n" + _cube()):
        assert client.post("/api/library", files={"file": ("x.cube", bad.encode())}).status_code == 400
    r = client.post("/api/library", files={"file": ("swap.cube", _cube().encode())}).json()
    assert next(a for a in r["library"] if a["id"] == r["id"])["kind"] == "lut"
    half = look.read_cube(look.lut_file(Look(lut=r["id"], lut_strength=.5), tmp_path))
    assert half[0, 0, 4] == pytest.approx([.5, 0, .5], abs=1e-3)  # red, half exchanged with blue
    assert look.lut_file(Look(lut=r["id"], lut_strength=0), tmp_path) is None and look.lut_file(Look(lut="missing"), tmp_path) is None
    out = tmp_path / "o.rgb"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=64x64:d=0.1,format=yuv420p", "-frames:v", "1", "-vf",
                    "null" + look.lut_filter(look.lut_file(Look(lut=r["id"]), tmp_path)), "-pix_fmt", "rgb24", "-f", "rawvideo", str(out)], check=True)
    px = np.frombuffer(out.read_bytes(), np.uint8)[:3]
    assert px[2] > 150 and px[0] < 90  # red became blue
    client.delete(f"/api/library/{r['id']}")


# -- transitions, layout -----------------------------------------------------------


def _plan(layout="follow", **kw) -> dict:
    panels = [dict(dst=(0, 0, 1, 1), path=[(0, 0, 0, 1, 1)])]
    if layout == "fit":
        panels = [dict(dst=(.05, .35, .9, .3), path=[(0, 0, 0, 1, 1)])]
    if layout == "split":
        panels = [dict(dst=(0, k / 2, 1, .5), path=[(0, 0, 0, 1, 1)]) for k in (0, 1)]
    return dict(duration=10, background="color", background_color="#000000", background_color2="#FFFFFF", background_image="", radius=0, divider=0, divider_color="#FFFFFF",
                drift=0, smooth=False, box=(0, 0, 1, 1), shots=[dict(s=0, e=10, layout=layout, panels=panels)], zooms=[], beats=[]) | kw


W, H = 180, 320


def _source(level=120):
    y = np.full((90, 160), level, np.uint8)
    y[:, ::8] = 200
    return [y, np.full((45, 80), 128, np.uint8), np.full((45, 80), 128, np.uint8)]


def test_the_preview_uses_the_same_lengths():
    ts = (ROOT / "web/src/effects.ts").read_text("utf-8")
    got = dict(re.findall(r"(\w+): ([\d.]+)", re.search(r"LENGTH[^=]*= \{(.*?)\}", ts)[1]))
    assert {k: float(v) for k, v in got.items()} == compose.LENGTH


@pytest.mark.parametrize("fx", ["flash", "zoom", "shake", "blur", "dip"])
def test_transitions_come_and_go(fx):
    c = compose.Compositor(_plan(), W, H, Recipe(cuts=dict(transition=fx)), [2.0])
    src = _source()
    still = c.frame(src, 1, 1, 0).copy()
    assert (c.frame(src, 2.05, 2.05, 0) != still).mean() > .02
    assert (c.frame(src, 2.05, 2.05, 0, bare=True) == still).all()  # the cover has no effects
    assert (c.frame(src, 2.6, 2.6, 0) == still).all()


def test_card_with_round_corners_gradient_and_line():
    p = _plan("fit", radius=.1, background="gradient")
    y = compose.Compositor(p, W, H, Recipe()).frame(_source(), 1, 1, 0)[:W * H].reshape(H, W)
    assert y[2, 90] < 40 and y[-3, 90] > 215  # black to white
    top, left = round(.35 * H / 2) * 2, round(.05 * W / 2) * 2
    flat = compose.Compositor(p | dict(radius=0), W, H, Recipe()).frame(_source(), 1, 1, 0)[:W * H].reshape(H, W)
    assert y[top, left] != flat[top, left] and y[top + 30, left + 30] == flat[top + 30, left + 30]
    y = compose.Compositor(_plan("split", divider=.02), W, H, Recipe()).frame(_source(), 1, 1, 0)[:W * H].reshape(H, W)
    assert (y[H // 2 - 1] == 235).all() and not (y[H // 2 - 12] == 235).any()


def test_logo_anywhere_even_at_the_edge():
    import cv2
    LIBRARY.mkdir(exist_ok=True)
    cv2.imwrite(str(LIBRARY / "testlogo01.png"), np.full((40, 40, 3), 255, np.uint8))
    try:
        for x, y in ((0, 0), (1, 1), (.5, .25)):
            r = Recipe(brand=dict(logo="testlogo01", logo_pos="free", logo_x=x, logo_y=y, logo_size=.3, logo_opacity=1, progress=True, progress_pos="top", progress_height=3))
            f = compose.Compositor(_plan(), W, H, r, (), [dict(a=0, b=5, em="🔥", file="1f525.webp", x=0, y=1, size=.5)]).frame(_source(60), 1, 1, .5)[:W * H].reshape(H, W)
            assert (f >= 234).sum() > 1500
    finally:
        (LIBRARY / "testlogo01.png").unlink()


def test_moments_keep_their_distance_and_avoid_what_was_cut():
    p = _plan(shots=[dict(s=0, e=4), dict(s=4, e=10)], zooms=[(2, 6, 1.1)])
    m = moments(p, [1.0, 3.1, 5.0, 7.5, 9.9], [(0, 4.5), (7.9, 10)], 1.5)
    assert 4 in m and all(b - a >= 1.5 for a, b in zip(m, m[1:]))
    assert all(any(a <= t <= b for a, b in ((0, 4.5), (7.9, 10))) for t in m)


def test_smooth_zoom_has_no_jump():
    p = _plan(zooms=[(2, 4, 1.2), (6, 8, 1.2)], smooth=True, drift=.2)
    z = [zoom_at(p, t, p["shots"][0]) for t in np.arange(0, 10, 1 / 30)]
    assert max(abs(np.diff(z))) < .035 and max(z) > 1.25


# -- sound -------------------------------------------------------------------------


def test_effects_peak_on_the_cut(tmp_path):
    import wave
    for kind in ("whoosh", "pop", "click", "ding"):
        f = effects.track(kind, [.05, 2.0, 3.98], 4, .5, tmp_path / f"{kind}.wav")
        with wave.open(str(f)) as w:
            x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float) / 32767
        assert abs(len(x) / effects.SR - 4) < .01 and .3 < np.abs(x).max() <= .51
        mid = x[int(1.5 * effects.SR):int(2.6 * effects.SR)]
        assert abs(1.5 + np.abs(mid).argmax() / effects.SR - 2) < .08, kind
    assert effects.track("none", [1], 4, .5, tmp_path / "x.wav") is None and effects.track("pop", [], 4, .5, tmp_path / "x.wav") is None


@pytest.fixture
def movie(tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=6", "-f", "lavfi", "-i", "sine=300:d=6:r=48000", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(tmp_path / "s.mp4")], check=True)
    return tmp_path, Source(kind="file", file="s.mp4", width=640, height=360, fps=25, duration=6)


CLIP = dict(start=.5, end=5.5, title="Un titlu", words=[Word(s=.6 + k * .45, e=.95 + k * .45, t=f"cuvânt{'.' if k % 3 == 2 else ''}", sp=k // 5, em="🔥" if k == 2 else "") for k in range(10)])


def test_render_with_everything_on(movie):
    d, src = movie
    c = Clip(**CLIP)
    r = Recipe(frame=dict(height=720, layout="fit", inset=.05, radius=.05, background="gradient", drift=.1, punch=.1, punch_style="smooth"),
               look=dict(auto=True, vignette=.5, grain=.5, fade=.3), captions=dict(animation="glow", plate=True, emoji=True, by_speaker=True), end=dict(enabled=True),
               cuts=dict(transition="zoom", transition_gap=1, fade_in=.3, fade_out=.3, speed=1.1), audio=dict(clean=.6, sfx="whoosh"), brand=dict(progress=True, handle="@eu"))
    out = render.render(d, src, c, r, "talk", lambda v: None, threading.Event())
    assert out["cover"] and (d / "clips" / f"{c.id}.jpg").stat().st_size > 5000
    from clipper.media import probe
    i = probe(d / "clips" / out["file"])
    assert (i["width"], i["height"]) == (720, 1280) and abs(i["duration"] - out["duration"]) < .15
    extra = render.render(d, src, c, r, "talk", lambda v: None, threading.Event(), aspect="1:1")
    i = probe(d / "clips" / extra["file"])
    assert extra == dict(file=f"{c.id}_1x1.mp4") and i["width"] == i["height"] == 720 and r.frame.aspect == "9:16"
    p = render.preview(d, src, c, r, "talk")
    assert p["beats"] and p["stickers"] and len({g["color"] for g in p["groups"]}) == 2
    json.dumps(p, allow_nan=False)


def test_text_has_the_exact_color(movie):
    """Whatever the ffmpeg version, the picked color is the one on screen."""
    d, src = movie
    c, r = Clip(**CLIP), Recipe(captions=dict(enabled=False), frame=dict(height=720), hook=dict(style="box", box="#E5484D", color="#E5484D", seconds=0, entrance="none", size=6, y=.5))
    out = render.render(d, src, c, r, "talk", lambda v: None, threading.Event())
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "2", "-i", str(d / "clips" / out["file"]), "-frames:v", "1", "-vf", "scale=in_color_matrix=bt709:in_range=tv,format=rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
    px = np.frombuffer(raw, np.uint8).reshape(1280, 720, 3)[630:650, 340:380].reshape(-1, 3).mean(0)
    assert np.abs(px - [0xE5, 0x48, 0x4D]).max() < 9, px


def test_pictures_and_videos_over_the_clip(client, movie):
    """Whole frame, upper half and card, at the right moment; the sound and the length stay those of the clip."""
    import cv2
    d, src = movie
    photo = np.zeros((200, 400, 3), np.uint8)
    photo[:, :200, 0] = photo[:, 200:, 2] = 255  # blue on the left; the note in the file says it must be turned, so blue is at the top
    jpg = cv2.imencode(".jpg", photo)[1].tobytes()
    note = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01\0\x06\0\0\0\0\0\0"
    (d / "p.jpg").write_bytes(jpg[:2] + b"\xff\xe1" + (len(note) + 2).to_bytes(2, "big") + note + jpg[2:])
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=0x00ff00:s=320x240:r=10:d=1", "-pix_fmt", "yuv420p", str(d / "v.avi")], check=True)
    img, vid = (client.post("/api/library", files={"file": (n, (d / n).read_bytes())}).json()["id"] for n in ("p.jpg", "v.avi"))
    assert client.get(f"/api/library/{vid}/view").content[4:8] == b"ftyp"  # AVI: the browser gets a copy it can play
    s = CLIP["start"]
    c = Clip(**CLIP, inserts=[dict(asset=img, s=s, e=s + 1), dict(asset=vid, s=s + 1.5, e=s + 4, style="top"), dict(asset=img, s=s + 3, e=s + 4, style="card", size=.4, y=.8), dict(asset="0123456789", s=s, e=s + 5)])
    r = Recipe(frame=dict(height=720), captions=dict(enabled=False), hook=dict(enabled=False), cuts=dict(remove_silence=False))
    plan = render.preview(d, src, c, r, "talk")["inserts"]
    assert [(x["k"], x["kind"], x["a"], x["b"]) for x in plan] == [(0, "image", 0, 1), (1, "video", 1.5, 2.5), (2, "image", 3, 4)]  # the video lasts one second; the deleted one is skipped
    assert plan[0]["ratio"] == .5
    out = render.render(d, src, c, r, "talk", lambda v: None, threading.Event())

    def frame(t):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(d / "clips" / out["file"]), "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        return np.frombuffer(raw, np.uint8).reshape(1280, 720, 3).astype(int)
    a, b, e, z = frame(.5), frame(2), frame(3.5), frame(2.7)
    assert a[200, 360, 2] > 200 > 60 > a[200, 360, 0] and a[1100, 360, 0] > 200 > 60 > a[1100, 360, 2]
    assert b[300, 360, 1] > 200 > 60 > b[300, 360, 0] and abs(b[1100] - z[1100]).mean() < 40  # the lower half is still the clip
    assert not (z[300, 360, 1] > 200 > 60 > z[300, 360, 0])
    assert e[900, 360, 2] > 200 > 60 > e[900, 360, 0] and e[1150, 360, 0] > 200 and not (e[300, 360, 2] > 200 > 60 > e[300, 360, 0])
    for x in (img, vid):
        assert client.delete(f"/api/library/{x}").status_code == 200
    assert not list(bumper.READY.glob(f"*{vid}*"))


def test_own_intro_and_ending(client, movie):
    d, src = movie
    from clipper.media import probe
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=320x240:r=30:d=1.5", "-pix_fmt", "yuv420p", str(d / "in.mp4")], check=True)  # another shape, rate and no sound
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=360x640:r=24:d=1", "-f", "lavfi", "-i", "sine=500:d=1", "-pix_fmt", "yuv420p", str(d / "out.mov")], check=True)
    ids = [client.post("/api/library", files={"file": (n, (d / n).read_bytes())}).json()["id"] for n in ("in.mp4", "out.mov")]
    assert client.post("/api/library", files={"file": ("x.mp4", b"nothing")}).status_code == 400
    c, r = Clip(**CLIP), Recipe(frame=dict(height=720), brand=dict(intro=ids[0], outro=ids[1]), cuts=dict(remove_silence=False))
    out = render.render(d, src, c, r, "talk", lambda v: None, threading.Event())
    i = probe(d / "clips" / out["file"])
    assert i["duration"] == pytest.approx(7.5, abs=.15) and out["duration"] == pytest.approx(7.5, abs=.15) and i["has_audio"]
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(d / "clips" / out["file"]), "-vf", "fps=2,scale=4:4", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True)
    px = np.frombuffer(raw.stdout, np.uint8).reshape(-1, 16, 3).mean(1)
    assert not raw.stderr and px[1][0] > 150 > 60 > px[1][2] and px[-1][2] > 150 > 60 > px[-1][0]
    assert (d / "clips" / f"{c.id}.srt").read_text().split("\n")[1].startswith("00:00:01,6")
    for x in ids:
        assert client.delete(f"/api/library/{x}").status_code == 200
    assert not list(bumper.READY.glob("*.mp4"))
    assert render.render(d, src, c, r, "talk", lambda v: None, threading.Event())["duration"] < 5.5  # deleted from the library: the clip renders without them


@pytest.mark.parametrize("fps", [24000 / 1001, 25, 29.97, 60000 / 1001])
def test_intro_joins_at_every_frame_rate(tmp_path, fps, monkeypatch):
    from clipper.media import encoder_args, probe, rate
    enc = encoder_args("x264")[1]
    src, clip, out = tmp_path / "in.mp4", tmp_path / "clip.mp4", tmp_path / "out.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=320x240:r=30:d=1.3", "-pix_fmt", "yuv420p", str(src)], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=2", "-f", "lavfi", "-i", "sine=d=2:r=48000", "-r", rate(fps), *enc, "-pix_fmt", "yuv420p", "-colorspace", "bt709",
                    "-color_primaries", "bt709", "-color_trc", "bt709", "-g", str(int(fps * 2)), "-c:a", "aac", "-ac", "2", str(clip)], check=True)
    parts = [bumper.convert(src, 180, 320, fps, enc, 128, None), clip]
    ran = []
    monkeypatch.setattr(bumper, "run", lambda a, *k: (ran.append(a), run(a, *k)))
    bumper.join(parts, out, fps, enc, 128)
    assert len(ran) == 1 and probe(out)["fps"] == pytest.approx(fps, rel=.01)  # not encoded a second time
    monkeypatch.setattr(bumper, "_plays", lambda *_: False)
    bumper.join(parts, out, fps, enc, 128)
    assert len(ran) == 3 and probe(out)["fps"] == pytest.approx(fps, rel=.001) and probe(out)["duration"] == pytest.approx(3.3, abs=.12)
    parts[0].unlink()


def test_studio_voice_is_used_kept_and_never_silences_a_clip(movie, monkeypatch):
    d, _ = movie
    c, r, calls = Clip(**CLIP), Recipe(audio=dict(clean=.7)), []

    def studio(x, amount, stop=None):
        calls.append(amount)
        return x * gain
    monkeypatch.setattr(brain, "studio", studio)
    gain = .9
    f = render.studio_voice(d, d / "s.mp4", c, r)
    assert f and f == render.studio_voice(d, d / "s.mp4", c, r) and calls == [.7]  # the second render takes the finished file
    gain = 1e-4
    r.audio.clean = .8
    assert render.studio_voice(d, d / "s.mp4", c, r) is None  # no voice in the clip: better the simple filter than silence
    r.audio.cleaner = "light"
    assert render.studio_voice(d, d / "s.mp4", c, r) is None and len(calls) == 2


# -- optional models -----------------------------------------------------------------


def test_everything_works_without_the_models(movie):
    d, _ = movie
    assert brain.ready() == dict(translate=False, meaning=False, speakers=False, studio=False)
    ws = [Word(s=.5, e=1, t="bani")]
    annotate.annotate(d, ws)
    assert ws[0].sp == -1 and ws[0].em == ""


def test_a_damaged_download_is_refused(tmp_path, monkeypatch):
    import contextlib
    monkeypatch.setattr(brain, "MODELS", tmp_path)
    monkeypatch.setattr(brain, "_failed", {})

    @contextlib.contextmanager
    def stream(*a, **k):
        class R:
            def raise_for_status(self): pass
            def iter_bytes(self, *_): yield b"not the model"
        yield R()
    monkeypatch.setattr(brain.httpx if hasattr(brain, "httpx") else __import__("httpx"), "stream", stream)
    with pytest.raises(brain.Unavailable):
        brain.fetch.real("studio.bin")
    assert not list(tmp_path.glob("studio.bin")) and "studio.bin" in brain._failed


def test_clusters_find_the_people():
    rng = np.random.default_rng(3)
    a, b = rng.normal(size=(2, 512))
    v = np.array([(a if k % 3 else b) + rng.normal(size=512) * .5 for k in range(30)], np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    lab = brain.cluster(v)
    assert set(lab) == {0, 1} and (lab == [0 if k % 3 else 1 for k in range(30)]).all()  # 0 = who is heard most


def test_one_word_in_another_voice_is_a_mistake():
    ws = [Word(s=k * .4, e=k * .4 + .35, t=t, sp=sp) for k, (t, sp) in enumerate([("we", 0), ("can", 0), ("keep", 0), ("rerunning", 1), ("it.", 0), ("Yes.", 1), ("Good", 0), ("idea", 0), ("then.", 0)])]
    annotate.settle(ws)
    assert [w.sp for w in ws] == [0, 0, 0, 0, 0, 1, 0, 0, 0]  # a whole short answer stays with whoever gave it


# -- translation -----------------------------------------------------------------------


def _said(text, sp=0, start=0.0):
    return [dict(s=start + k * .5, e=start + k * .5 + .4, t=t, sp=sp, em="🔥" if t == "money" else "") for k, t in enumerate(text.split())]


def test_rows_are_decided_once():
    st = Captions(font="Montserrat ExtraBold", size=3.9, uppercase=True, lines=2, animation="highlight", pop=True)
    cuts, fit = captions.layout(["BUT", "WE", "CAN", "KEEP", "RE-RUNNING"], st, 1080, 1920)
    assert (cuts, fit) == ([3], 1.0)  # KEEP RE-RUNNING is narrower than BUT WE CAN KEEP
    assert captions.layout(["YES"], st, 1080, 1920) == ([], 1.0)
    cuts, fit = captions.layout(["DONAUDAMPFSCHIFFFAHRTSGESELLSCHAFT"], st.model_copy(update=dict(size=6)), 1080, 1920)
    assert not cuts and .2 < fit < .7  # one word wider than the frame: smaller letters
    a = build_ass(_said("But we can keep re-running"), 4, 1080, 1920, st, HookTitle(enabled=False), "", Brand(), False)
    lines = [x for x in a.splitlines() if x.startswith("Dialogue")]
    assert len(lines) == 5 and all(x.count("\\N") == 1 and "\\q2" in x for x in lines)
    assert fonts.width("Inter", "iiii") < fonts.width("Inter", "WWWW") / 2 and fonts.width("Inter", "ș") > .3


def test_translated_words_follow_the_speech():
    ws = _said("Nobody talks about money here.") + _said("Really?", 1, 4)
    assert [translate.said(g) for g in translate.sentences(ws)] == ["Nobody talks about money here.", "Really?"]
    new = translate.apply(ws, {"Nobody talks about money here.": "Nimeni nu vorbește despre bani pe aici."})
    assert " ".join(w["t"] for w in new) == "Nimeni nu vorbește despre bani pe aici. Really?"
    assert new[0]["s"] == ws[0]["s"] and new[6]["e"] == pytest.approx(ws[4]["e"]) and all(w["e"] > w["s"] for w in new)
    assert all(a["e"] <= b["s"] + 1e-6 for a, b in zip(new, new[1:])) and [w["sp"] for w in new] == [0] * 7 + [1]
    assert [w["t"] for w in new if w["em"]] == ["bani"]
    long = _said(" ".join(["cuvânt"] * 70))
    long[20]["s"] = 10.2
    assert max(map(len, translate.sentences(long))) < translate.LONG and [w for g in translate.sentences(long) for w in g] == long


def test_translation_is_kept_and_corrections_win(movie, monkeypatch):
    d, src = movie
    calls = []
    monkeypatch.setattr(translate, "_local", lambda texts, a, b, stop=None: calls.append(texts) or [f"{b} {x}" for x in texts])
    c, r = Clip(**CLIP), Recipe(captions=dict(translate="es"), frame=dict(height=720))
    p = render.preview(d, src, c, r, "talk")
    assert p["translation"]["left"] == len(p["translation"]["lines"]) and p["title"] == "Un titlu"  # not translated yet: as spoken
    render.render(d, src, c, r, "talk", lambda v: None, threading.Event())
    assert len(calls) == 1 and "es cuvânt" in (d / "clips" / f"{c.id}.srt").read_text("utf-8")
    c.description = "Prima linie.\nA doua."
    assert translate.lines(c, [])[1:] == ["Prima linie.", "A doua."]
    c.lines = {"es:Un titlu": "Un título", "es:A doua.": "La segunda.", "fr:Un titlu": "non"}
    post = translate.posted(d, c, r, src.language)
    assert (post.title, post.description) == ("Un título", "Prima linie.\nLa segunda.") and c.title == "Un titlu"
    c.description = ""
    p = render.preview(d, src, c, r, "talk")
    assert p["translation"]["left"] == 0 and p["title"] == "Un título" and len(calls) == 1
    assert next(x for x in p["translation"]["lines"] if x["text"] == "Un titlu") == dict(text="Un titlu", out="Un título", mine=True, of="title")
    src.language = "es"  # already in that language
    assert render.preview(d, src, c, r, "talk")["translation"] is None


def test_without_the_model_the_reason_is_told(movie):
    d, src = movie
    with pytest.raises(MediaError, match="translation model could not be downloaded"):
        render.render(d, src, Clip(**CLIP), Recipe(captions=dict(translate="de")), "talk", lambda v: None, threading.Event())


def test_translated_text_is_tidied():
    assert translate.tidy("Yes, sir!", "da , domnule") == "Da, domnule!"
    assert translate.tidy("and then", "Și apoi.", "ro") == "și apoi" and translate.tidy("and trees", "Bäume", "de") == "Bäume"
    assert translate.tidy("Hello.", "la " * 90) == "Hello." and translate.tidy("Hello.", "<unk>") == "Hello."


def test_emoji_files_match_the_list():
    listed = {f for f, _ in annotate.catalog().values()}
    assert len(listed) > 150 and listed == {f.name for f in annotate.EMOJI.glob("*.webp")}


@pytest.fixture(scope="module")
def client():
    from fastapi.testclient import TestClient

    from clipper.server import app
    with TestClient(app) as c:
        yield c


def test_a_clip_in_several_formats_through_the_app(client, movie, monkeypatch):
    import time

    from clipper import signals, transcribe
    monkeypatch.setattr(transcribe, "full", lambda *a: ("ro", []))
    monkeypatch.setattr(signals, "reactions", lambda wav, dur, *a: np.zeros(signals.grid(dur), np.float32))
    d, _ = movie
    recipe = client.get("/api/boot").json()["defaults"]
    recipe["frame"]["height"], recipe["auto_render"], recipe["find"]["min_len"] = 720, False, 5
    pid = client.post("/api/uploads", data={"recipe": json.dumps(recipe)}, files={"file": ("s.mp4", (d / "s.mp4").read_bytes())}).json()["id"]
    try:
        for _ in range(200):
            p = client.get(f"/api/projects/{pid}").json()
            if p["status"] in ("ready", "error"):
                break
            time.sleep(.2)
        assert p["status"] == "ready", p["error"]
        c = client.post(f"/api/projects/{pid}/clips", json=dict(start=1, end=4)).json()
        u = f"/api/projects/{pid}/clips/{c['id']}"
        assert client.get(f"{u}/cover").status_code == 404
        r = client.patch(u, json=dict(overrides=dict(export=dict(also=["1:1", "9:16"]))))
        assert r.status_code == 200, r.text
        client.post(f"/api/projects/{pid}/render", json={"ids": [c["id"]]})
        for _ in range(300):
            x = next(y for y in client.get(f"/api/projects/{pid}").json()["clips"] if y["id"] == c["id"])["render"]
            if x["status"] in ("done", "error"):
                break
            time.sleep(.2)
        assert (x["status"], x["also"], x["cover"]) == ("done", ["1:1"], True), x
        assert client.get(f"{u}/cover").headers["content-type"] == "image/jpeg"
        assert client.get(f"{u}/video?download=true&aspect=1:1").status_code == 200
        assert client.get(f"{u}/video?aspect=4:5").status_code == 404
        import zipfile
        names = zipfile.ZipFile(io.BytesIO(client.get(f"/api/projects/{pid}/zip?ids={c['id']}").content)).namelist()
        assert any(n.endswith("_1x1.mp4") for n in names) and any(n.endswith(".jpg") for n in names)
        rev = client.get(f"/api/projects/{pid}").json()["clips"]
        client.patch(u, json=dict(words=[dict(s=1.2, e=1.6, t="foc"), dict(s=1.7, e=2, t="bani")], overrides=dict(captions=dict(emoji=True))))
        for _ in range(3):  # without the models there is nothing new to say: the page must not be sent in circles
            assert client.get(f"{u}/plan").status_code == 200
            time.sleep(.3)
        now = client.get(f"/api/projects/{pid}").json()["clips"]
        assert [y["rev"] for y in now] == [y["rev"] for y in rev]
        client.delete(u)  # nothing of the clip is left behind
        from clipper import store
        folder = store.folder(pid)
        assert not list((folder / "clips").glob(f"{c['id']}*"))
    finally:
        client.delete(f"/api/projects/{pid}")


def test_file_types_do_not_depend_on_the_system(client):
    import mimetypes
    assert [mimetypes.guess_type(f"x{e}")[0] for e in (".js", ".webp", ".css", ".mp4")] == ["text/javascript", "image/webp", "text/css", "video/mp4"]


def test_emoji_and_presets_are_served(client):
    assert client.get("/emoji/1f525.webp").headers["content-type"] == "image/webp"
    b = client.get("/api/boot").json()
    known = {f["name"] for f in b["fonts"]}
    for p in b["presets"]:
        assert {p["recipe"][s]["font"] for s in ("captions", "hook", "end")} <= known, p["name"]
    used = set(re.findall(r'font: "([^"]+)"', (ROOT / "web/src/recipe.tsx").read_text("utf-8")))
    assert used <= known, used - known


if shutil.which("ffmpeg") is None:
    pytest.skip("ffmpeg is missing", allow_module_level=True)


# -- slow transitions and photos -------------------------------------------------


def _scene(seed: int, w: int = 480, h: int = 270) -> np.ndarray:
    import cv2
    return cv2.resize(np.random.default_rng(seed).integers(0, 255, (5, 9, 3), np.uint8), (w, h), interpolation=cv2.INTER_CUBIC)


def _film(f: Path, frames: list[np.ndarray]) -> Path:
    h, w = frames[0].shape[:2]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", "25", "-i", "-", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", str(f)],
                   input=b"".join(x.astype(np.uint8).tobytes() for x in frames), check=True)
    return f


def test_a_photo_that_fades_in_is_shown_whole(tmp_path):
    from clipper import framing
    wide = _scene(1, 960)
    live = [wide[:, (x := min(k, 60) * 4):x + 480] for k in range(75)]  # the camera moves, then rests
    photo = np.zeros((270, 480, 3), np.uint8)
    photo[:, 120:360] = _scene(7, 240)
    mix = [live[-1] * (1 - k / 20) + photo * (k / 20) for k in range(1, 20)]
    f = _film(tmp_path / "a.mp4", live + mix + [photo] * 60)
    an = framing.analyze(f, 0, 154 / 25, 480, 270, 25)
    assert len(an["cuts"]) == 1 and an["cuts"][0] == pytest.approx(3.4, abs=.15)  # in the middle of the fade, none while the camera moves
    a, _, box = an["still"][0]
    assert len(an["still"]) == 1 and a == an["cuts"][0] and box == pytest.approx([.25, 0, .5, 1], abs=.03)
    first, last = framing.build(an, Recipe().frame, 480, 270)["shots"]
    assert last["layout"] == "fit" and "area" not in first
    (w, h), (px, _, pw, ph) = last["panels"][0]["dst"][2:], last["panels"][0]["path"][0][1:]
    assert w == 1 and (px, pw) == pytest.approx((.25, .5), abs=.03) and (pw * 480) / (ph * 270) == pytest.approx(w * 9 / (h * 16), rel=.02)  # nothing is stretched
    part = framing.build(an, Recipe().frame, 480, 270, box=[.1, 0, .8, 1])["shots"][-1]
    assert part["area"] == pytest.approx(last["area"], abs=.001)
    assert "area" not in framing.build(an, Recipe(frame=dict(layout="follow")).frame, 480, 270)["shots"][-1]


def test_light_that_changes_is_not_a_cut(tmp_path):
    from clipper import framing
    s = _scene(3)
    f = _film(tmp_path / "a.mp4", [s * (.35 + .65 * min(1, max(0, (k - 40) / 20))) for k in range(100)])
    assert framing.analyze(f, 0, 4, 480, 270, 25)["cuts"] == []


# -- your own texts ---------------------------------------------------------------


def test_titles_break_like_in_the_browser():
    from clipper.captions import balance
    from clipper.fonts import width
    text = "You were born in Los Angeles and never told anyone about it"
    for room in (6, 9, 14, 40):
        rows = balance(text, "Inter", room)
        assert " ".join(rows) == text and all(width("Inter", r) <= room + 1e-3 for r in rows)
    assert len(balance(text, "Inter", 40)) == 1
    a, b = (width("Inter", r) for r in balance("one two three four five six", "Inter", 10))
    assert abs(a - b) < 3
    assert balance("Supercalifragilistic word", "Inter", 3) == ["Supercalifragilistic", "word"]


def test_own_texts_use_an_uploaded_font(client, movie, tmp_path, monkeypatch):
    from clipper.models import Note
    d, src = movie
    f = client.post("/api/fonts", files={"file": ("mine.ttf", _own_font(tmp_path))}).json()
    asked = []
    monkeypatch.setattr(render.fonts, "folder", lambda names, real=fonts.folder: asked.append(names) or real(names))
    c = Clip(**CLIP)
    c.notes = [Note(text="Alpha", s=c.start, e=c.start + 1, font=f["name"])]
    render.render(d, src, c, Recipe(frame=dict(height=720), captions=dict(enabled=False)), "talk", lambda v: None, threading.Event())
    assert f["name"] in asked[0]
    client.delete(f"/api/fonts/{next(x for x in f['fonts'] if x['mine'])['file']}")


def test_own_texts_follow_the_cuts(client, movie):
    from clipper.models import Note
    d, src = movie
    c = Clip(**CLIP)
    c.words = [Word(s=c.start + .2, e=c.start + 1, t="one"), Word(s=c.start + 1.1, e=c.start + 2, t="two", cut=True), Word(s=c.start + 2.1, e=c.start + 3, t="three")]
    c.notes = [Note(text="{\\b1}Alpha", s=c.start + 2.2, e=c.start + 3, x=.25, y=.4), Note(text=" ", s=c.start, e=c.start + 1), Note(text="gone", s=c.end + 1, e=c.end + 2)]
    r = Recipe(frame=dict(height=720), hook=dict(enabled=False), captions=dict(enabled=False), cuts=dict(remove_silence=False))
    got = render.preview(d, src, c, r, "talk")["notes"]
    assert len(got) == 1 and got[0]["k"] == 0 and .8 < got[0]["a"] < 1.6 and got[0]["b"] - got[0]["a"] == pytest.approx(.8, abs=.02)  # earlier, by what was cut
    render.render(d, src, c, r, "talk", lambda v: None, threading.Event())
    ass = (d / "cache" / f"{c.id}.ass").read_text()
    assert ass.count("Dialogue") == 1 and "\\pos(180,512)" in ass and "{\\b1}" not in ass and "gone" not in ass


def test_highlighted_words(client, movie):
    from clipper import translate
    from clipper.captions import build_ass
    from clipper.models import Captions
    d, src = movie
    c = Clip(**CLIP)
    c.words = [Word(s=c.start + .2, e=c.start + .6, t="one", hi=True), Word(s=c.start + .7, e=c.start + 1, t="two")]
    r = Recipe(hook=dict(enabled=False), cuts=dict(remove_silence=False))
    got = render.preview(d, src, c, r, "talk")["groups"][0]["words"]
    assert [w["hi"] for w in got] == [True, False]
    words = [dict(s=.2, e=.6, t="one", sp=0, em="", hi=True), dict(s=.7, e=1, t="two", sp=0, em="", hi=False)]
    red = "&H000000FF"
    for a, times in (("plain", 1), ("word", 1), ("reveal", 2), ("highlight", 3), ("box", 1)):  # in a box, the word being said keeps its own color
        text = build_ass(words, 2, 1080, 1920, Captions(animation=a, accent="#FF0000", keywords=False, pop=False), HookTitle(enabled=False), "", Brand(), False)
        assert text.split("[Events]")[1].count("\\c" + red) == times, a
    text = build_ass(words, 2, 1080, 1920, Captions(animation="karaoke", accent="#FF0000"), HookTitle(enabled=False), "", Brand(), False).split("[Events]")[1]
    assert "\\2c" + red + "\\kf40}ONE{\\2c" in text and "\\kf30}TWO" in text
    assert [w["hi"] for w in translate.apply(words, {"one two": "unu doi"})] == [True, False]


def test_every_option_that_can_be_searched_exists():
    rows = re.findall(r'^  \["(\w+)", "([^"]+)", "([^"]*)"\]', (ROOT / "web/src/options.ts").read_text("utf-8"), re.M)
    page = (ROOT / "web/src/recipe.tsx").read_text("utf-8")
    tabs = set(re.findall(r'\{ id: "(\w+)", name: "[^"]+", icon', page))
    shown = set(re.findall(r'(?:label|title|name|t)[=:] ?"([^"]+)"', page))
    assert len(rows) > 70 and {r[0] for r in rows} == tabs and not [r[1] for r in rows if r[1] not in shown]
    for _, name, words in rows:
        assert words.isascii() and words == words.lower(), name  # compared without accents
