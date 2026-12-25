"""Streams: the camera over the screen is found by its border, shown apart, and nothing covers the face."""
import numpy as np
import pytest

from clipper import framing
from clipper.captions import title_height
from clipper.models import Captions, Frame, HookTitle

BOX = (0, .56, .225, .4)  # x, y, w, h


def stream(box=BOX, seed=1, frames=24, camera=True):
    """Edges and faces of a made-up stream: a changing game and, over it, a room that stays the same with somebody moving in it."""
    rng = np.random.default_rng(seed)
    W, H = 640, 360
    x, y, w, h = (int(round(v)) for v in (box[0] * W, box[1] * H, box[2] * W, box[3] * H))
    room = np.kron(rng.integers(90, 200, (6, 6, 3)), np.ones((40, 40, 1))).astype(np.uint8)[:h, :w]
    e, faces = framing.Edges(W, H), []
    for i in range(frames):
        f = np.roll(np.kron(rng.integers(0, 90, (9, 16, 3)), np.ones((40, 40, 1))).astype(np.uint8), rng.integers(0, 40, 2), (0, 1))
        cx, cy = x + w * .5 + rng.integers(-4, 5), y + h * .45
        if camera:
            f[y:y + h, x:x + w] = room
            f[int(cy - 18):int(cy + 18), int(cx - 13):int(cx + 13)] = rng.integers(120, 255, 3)
        e.add(f)
        faces.append([i / 2, [dict(x=cx / W, y=cy / H, w=.04, h=.1, mv=1.0)] if camera or i % 5 == 0 else []])
    return e, faces


@pytest.mark.parametrize("box", [BOX, (.75, .39, .24, .25), (0, 0, .2266, .32), (.775, .6, .225, .4)])
def test_camera_is_found_by_its_border(box):
    e, faces = stream(box)
    cam = framing.webcam(faces, e)
    assert cam and np.allclose(cam["box"], box, atol=.012)


def test_no_camera_no_box():
    e, faces = stream(camera=False)
    assert framing.webcam(faces, e) is None
    e, faces = stream()
    assert framing.webcam([[t, []] for t, _ in faces], e) is None
    e, faces = stream()
    e.life[:] = 0  # a photo with a frame around it
    assert framing.webcam(faces, e) is None


def analysis(**more):
    e, faces = stream()
    return dict(duration=12.0, cuts=[], still=[], faces=faces, motion=[[1.0] * 16] * 9, cam=framing.webcam(faces, e)) | more


def test_camera_and_screen_do_not_repeat():
    for place in ("top", "bottom"):
        pl = framing.build(analysis(), Frame(cam_place=place), 1920, 1080)
        s = pl["shots"][0]
        assert s["layout"] == "stack" and s["seam"] == (.36 if place == "top" else .64)
        cam, screen = s["panels"] if place == "top" else s["panels"][::-1]
        x, y, w, h = cam["path"][0][1:]
        assert x >= BOX[0] and y >= BOX[1] - .01 and x + w <= BOX[0] + BOX[2] + .01 and y + h <= BOX[1] + BOX[3] + .01  # nothing around the camera
        assert abs(w * 1920 / (h * 1080) - 1 / .36 * 9 / 16) < .02
        assert screen["path"][0][1] >= BOX[2] - .01  # the camera is not shown twice


def test_whole_screen_next_to_the_camera():
    s = framing.build(analysis(), Frame(screen="whole"), 1920, 1080)["shots"][0]
    assert s["open"] and s["panels"][1]["path"][0][1:] == [0, 0, 1, 1]
    _, y, w, h = s["panels"][1]["dst"]
    assert abs(w * 9 / 16 / h - 16 / 9) < .01 and y >= .36 and y + h <= 1


def test_marked_by_hand_wins():
    pl = framing.build(analysis(), Frame(cam_box=(.7, .1, .25, .3)), 1920, 1080)
    x, y, w, h = pl["shots"][0]["panels"][0]["path"][0][1:]
    assert x >= .7 and x + w <= .951 and y >= .1 and y + h <= .401
    assert Frame(cam_box=(.5, .5, .01, .3)).cam_box is None and Frame(cam_box=(.9, .9, .5, .5)).cam_box == pytest.approx((.9, .9, .1, .1))


def test_known_camera_helps_where_its_border_is_not_seen():
    a = analysis()
    assert framing._known_camera([a["cam"]], a["faces"])["box"] == pytest.approx(BOX, abs=.012)
    assert framing._known_camera([a["cam"]], [[t, []] for t, _ in a["faces"]]) is None


def test_clips_agree_about_the_camera():
    good, face = analysis()["cam"], [.11, .74, .04, .1]
    small = dict(box=[0, .68, .225, .28], face=face, held=.9)
    assert framing._agreed(small, [good, good, good])["box"] == good["box"]
    assert framing._agreed(small, [good]) == small  # one against one
    assert framing._agreed(good, [small]) == good
    other = dict(box=[.7, .1, .25, .3], face=[.8, .2, .04, .1], held=.9)
    assert framing._agreed(other, [good] * 4) == other  # it was moved to another corner


def test_camera_without_a_face_is_still_there(tmp_path, monkeypatch):
    import cv2
    e, _ = stream()
    good = analysis()["cam"]
    assert len(framing._held(e, good["box"])) == 3 and min(framing._held(e, good["box"])) > .8  # the left side is on the edge of the frame
    away, _ = stream(camera=False)
    assert np.mean(framing._held(away, good["box"])) < .4
    v = cv2.VideoWriter(str(tmp_path / "v.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 10, (640, 360))
    room = np.full((144, 144, 3), (40, 160, 200), np.uint8)
    for k in range(60):
        f = np.full((360, 640, 3), (k * 4 % 90, 30, 20), np.uint8)
        f[202:346, :144] = room
        v.write(f)
    v.release()
    assert framing._still_there(tmp_path / "v.mp4", 0, 6, 640, 360, [good])["box"] == good["box"]
    assert framing._still_there(tmp_path / "v.mp4", 0, 6, 640, 360, [good | dict(box=[.7, .1, .25, .3])]) is None


def test_person_found_in_pieces_is_followed():
    rows = [[k / 6, [dict(x=.3 if k < 20 else .7, y=.4, w=.1, h=.2, mv=0)]] for k in range(40)]
    assert len(framing.tracks(rows)) == 1
    both = [[k / 6, [dict(x=x, y=.4, w=.1, h=.2, mv=0) for x in (.3, .7)]] for k in range(40)]
    assert len(framing.tracks(both)) == 2


def test_title_keeps_off_faces_and_subtitles():
    t, st = HookTitle(), Captions()
    face = [[(.3, .08, .7, .3)]] * 5
    y = title_height(t, "What nobody tells you", st, face, [.36], 1080, 1920)
    assert y > .42
    assert title_height(t, "What nobody tells you", st, [[(.3, .5, .7, .8)]] * 5, [.36], 1080, 1920) == t.y  # nothing in the way
    assert title_height(HookTitle(smart=False), "What nobody tells you", st, face, [.36], 1080, 1920) == t.y
    assert title_height(t, "What nobody tells you", st, [], [], 1080, 1920) == t.y
