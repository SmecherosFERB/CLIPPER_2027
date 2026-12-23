from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
import threading
import time
import webbrowser


def update_ytdlp() -> None:
    """Site-urile video se schimbă des: la 3 zile luăm ultima versiune yt-dlp. Doar în mediul creat de start.sh / start.bat."""
    if not os.environ.get("CLIPPER_AUTO_UPDATE") or sys.prefix == sys.base_prefix:
        return
    from .config import DATA
    mark = DATA / ".yt-dlp"
    if mark.exists() and time.time() - mark.stat().st_mtime < 3 * 86400:
        return
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "-U", "yt-dlp[default]"],
                           timeout=90, capture_output=True)
        if r.returncode == 0:
            mark.touch()
    except (OSError, subprocess.TimeoutExpired):
        pass  # fără internet mergem mai departe cu ce avem


def main() -> None:
    for f in (sys.stdout, sys.stderr):  # ieșire redirecționată pe Windows: fără eroare la „ă”
        if hasattr(f, "reconfigure"):
            f.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(prog="clipper", description="Clipper 2027: taie videouri lungi în clipuri.")
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 pentru acces din rețea (setează și CLIPPER_PASSWORD)")
    ap.add_argument("--port", type=int, default=8027)
    ap.add_argument("--no-browser", action="store_true", help="nu deschide browserul la pornire")
    ap.add_argument("--fetch-models", action="store_true", help="descarcă modelele acum și ieși")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    for n in ("httpx", "httpx2", "faster_whisper", "huggingface_hub"):
        logging.getLogger(n).setLevel(logging.ERROR)
    from . import media
    try:
        media.require_ffmpeg()
    except media.MediaError as e:
        sys.exit(str(e))
    if a.fetch_models:
        from . import signals, transcribe
        signals._yamnet()
        for n in dict.fromkeys(("base", *transcribe.model_names("en"), *transcribe.model_names("ro"))):
            transcribe._get(n)
        print("Modelele sunt pregătite.")
        return
    update_ytdlp()
    import uvicorn
    from .server import PASSWORD, app
    url = f"http://{'localhost' if a.host in ('127.0.0.1', '0.0.0.0') else a.host}:{a.port}"
    if a.host not in ("127.0.0.1", "localhost", "::1") and not PASSWORD:
        logging.warning("Aplicația este deschisă în rețea fără parolă. Setează CLIPPER_PASSWORD.")
    print(f"\n  Clipper 2027 rulează la {url}\n")
    if not a.no_browser:
        threading.Timer(1.2, webbrowser.open, (url,)).start()
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning", timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
