"""Proba instalării: pornește fiecare bibliotecă grea și randează un clip mic, cap-coadă, fără internet."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from . import config


def run(part: str) -> int:
    """Fiecare probă în procesul ei: o bibliotecă care se blochează pe acest procesor nu le ascunde pe celelalte."""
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
            code, out, err = 124, "", "nu răspunde de 3 minute"
        if code == 0:
            print(f"  bine    {what}: {out} ({time.time() - t:.1f} s)", flush=True)
            continue
        core += needed
        print(f"  EROARE  {what}: {'s-a blocat, semnal ' + str(-code) if code < 0 else 'nu merge'}\n{err[-1500:]}", flush=True)
    print("Aplicația nu poate rula pe acest sistem." if core else "Aplicația poate rula.", flush=True)
    return 1 if core else 0


def _sample() -> Path:
    from . import media
    f = config.TMP / "proba.mp4"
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
        raise RuntimeError("niciun cadru analizat")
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
        raise RuntimeError("lipsește deno, cerut de yt-dlp pentru YouTube")
    v = subprocess.run([deno, "--version"], capture_output=True, text=True, timeout=60, check=True).stdout.split("\n")[0]
    return f"{y.version.__version__}, {v}"


def _server() -> str:
    from .server import app
    return f"{len(app.openapi()['paths'])} adrese"


def _render() -> str:
    from .models import Clip, Recipe, Source, Word
    from .render import render
    f = _sample()
    d = config.TMP
    c = Clip(start=.5, end=3.5, title="Probă", words=[Word(s=1, e=1.5, t="Totul"), Word(s=1.6, e=2.4, t="merge.")])
    s = Source(kind="file", file=f.name, duration=4, width=640, height=360, fps=30)
    r = Recipe()
    r.frame.height = 720
    x = render(d, s, c, r, "talk", lambda p: None, threading.Event())
    return f"{x['size'] // 1024} KB în {x['took']} s"


# nume: (proba, fără ea aplicația nu are rost, ce scriem)
PARTS = {
    "ffmpeg": (_ffmpeg, True, "ffmpeg"), "server": (_server, True, "server"), "randare": (_render, True, "randare"),
    "fete": (_faces, False, "OpenCV, urmărirea feței"), "voce": (_voice, False, "ONNX Runtime, detectorul de voce"),
    "transcriere": (_speech, False, "CTranslate2, transcrierea"), "youtube": (_download, False, "yt-dlp și deno"),
}
