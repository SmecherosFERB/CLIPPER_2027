"""Installation check: starts every heavy library and renders a small clip end to end, without internet."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from . import config


def run(part: str) -> int:
    """Every check runs in its own process: a library that crashes on this processor does not hide the others."""
    if part != "tot":
        try:
            print(PARTS[part][0](), flush=True)
            return 0
        except Exception:
            traceback.print_exc()
            return 1
    core = 0
    for name, (_, needed, what) in PARTS.items():
        t = time.time()
        try:
            r = subprocess.run([sys.executable, "-m", "clipper", "--check", name], capture_output=True, text=True, errors="replace", timeout=180)
            code, out, err = r.returncode, r.stdout.strip(), r.stderr.strip()
        except subprocess.TimeoutExpired:
            code, out, err = 124, "", "no answer for 3 minutes"
        if code == 0:
            print(f"  ok      {what}: {out} ({time.time() - t:.1f} s)", flush=True)
            continue
        core += needed
        print(f"  ERROR   {what}: {'crashed, signal ' + str(-code) if code < 0 else 'does not work'}\n{err[-1500:]}", flush=True)
    print("The app cannot run on this system." if core else "The app can run.", flush=True)
    return 1 if core else 0


def _sample() -> Path:
    from . import media
    f = config.TMP / "sample.mp4"
    if not f.exists():
        media.run(["-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4", "-f", "lavfi", "-i", "sine=d=4:r=48000", "-c:v", "libx264",
                   "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", f])
    return f


def _ffmpeg() -> str:
    from . import media
    i = media.probe(_sample())
    if (i["width"], i["height"], i["has_audio"]) != (640, 360, True):
        raise RuntimeError(i)
    return media.ffmpeg_version()


def _faces() -> str:
    import cv2

    from . import framing
    n = len(framing.analyze(_sample(), 0, 2, 640, 360, 30)["faces"])
    if not n:
        raise RuntimeError("no frame was analysed")
    return cv2.__version__


def _voice() -> str:
    import numpy as np
    import onnxruntime
    from faster_whisper.vad import get_speech_timestamps
    get_speech_timestamps(np.zeros(16000, np.float32))
    return onnxruntime.__version__


def _speech() -> str:
    import ctranslate2
    import numpy as np
    import tokenizers  # noqa: F401 - used by the meaning model
    from faster_whisper.feature_extractor import FeatureExtractor
    FeatureExtractor()(np.zeros(16000, np.float32))
    ctranslate2.StorageView.from_array(np.zeros((2, 2), np.float32))
    return f"{ctranslate2.__version__}, {', '.join(sorted(ctranslate2.get_supported_compute_types('cpu')))}"


def _download() -> str:
    import shutil

    from . import download
    y = download._ytdlp()
    y.YoutubeDL({"quiet": True}).close()
    deno = shutil.which("deno")
    if not deno:
        raise RuntimeError("deno is missing, yt-dlp needs it for YouTube")
    v = subprocess.run([deno, "--version"], capture_output=True, text=True, timeout=60, check=True).stdout.split("\n")[0]
    return f"{y.version.__version__}, {v}"


def _server() -> str:
    from .server import app
    return f"{len(app.openapi()['paths'])} routes"


def _render() -> str:
    from .models import Clip, Recipe, Source, Word
    from .render import render
    f = _sample()
    d = config.TMP
    c = Clip(start=.5, end=3.5, title="Check", words=[Word(s=1, e=1.5, t="All", sp=0, em="🔥"), Word(s=1.6, e=2.4, t="good.")])
    s = Source(kind="file", file=f.name, duration=4, width=640, height=360, fps=30)
    r = Recipe()
    r.frame.height = 720
    r.look.auto, r.look.vignette, r.look.grain = True, .4, .2
    r.captions.emoji, r.captions.plate, r.captions.animation = True, True, "karaoke"
    r.cuts.transition, r.cuts.transition_gap, r.audio.sfx = "flash", 1, "whoosh"
    x = render(d, s, c, r, "talk", lambda p: None, threading.Event())
    return f"{x['size'] // 1024} KB in {x['took']} s"


# name: (check, whether the app is pointless without it, label)
PARTS = {
    "ffmpeg": (_ffmpeg, True, "ffmpeg"), "server": (_server, True, "server"), "render": (_render, True, "rendering"),
    "faces": (_faces, False, "OpenCV, face tracking"), "voice": (_voice, False, "ONNX Runtime, voice detector"),
    "speech": (_speech, False, "CTranslate2, transcription"), "youtube": (_download, False, "yt-dlp and deno"),
}
