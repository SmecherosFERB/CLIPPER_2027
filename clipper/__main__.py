from __future__ import annotations

import argparse
import errno
import logging
import os
import socket
import sys
import threading
import webbrowser


def main() -> None:
    for f in (sys.stdout, sys.stderr):  # output redirected on Windows: no error on "ă"
        if hasattr(f, "reconfigure"):
            f.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(prog="clipper", description="Clipper 2027: cuts long videos into clips.")
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 for access from the network (also set CLIPPER_PASSWORD)")
    ap.add_argument("--port", type=int, default=8027)
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser at startup")
    ap.add_argument("--fetch-models", action="store_true", help="download the models now and exit")
    ap.add_argument("--check", nargs="?", const="tot", default="", help="check the installation and exit")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it writes whole addresses, and some of them are secrets
    for n in ("httpx", "httpx2", "faster_whisper", "huggingface_hub"):
        logging.getLogger(n).setLevel(logging.ERROR)
    try:
        from . import config, download, media, report, safe
    except OSError as e:
        sys.exit(f"The data folder {os.environ.get('CLIPPER_DATA', 'data')} cannot be used: {e.strerror}. The app needs to write to it.\n"
                 f"In Docker, for a folder mounted from outside: sudo chown -R {getattr(os, 'getuid', lambda: 1000)()} <folder>")
    probe = config.DATA / ".write-probe"
    try:
        probe.write_text("ok")
        probe.unlink()
    except OSError as e:
        if e.errno not in (errno.EACCES, errno.EPERM, errno.EROFS):  # disk full: start anyway, so that videos can be deleted
            logging.warning("write probe: %s", e)
        else:
            sys.exit(f"Cannot write to {config.DATA}: {e.strerror}. Check the folder permissions and the free space.")
    try:
        media.require_ffmpeg()
    except media.MediaError as e:
        sys.exit(str(e))
    if a.check:
        from . import check
        sys.exit(check.run(a.check))
    if a.fetch_models:
        from . import brain, transcribe
        for n in brain.FILES:
            brain.fetch(n)
        for n in dict.fromkeys(("base", *transcribe.model_names("en"), *transcribe.model_names("ro"))):
            transcribe._get(n)
        print("The models are ready.")
        return
    where = "127.0.0.1" if a.host in ("0.0.0.0", "::") else a.host
    try:
        socket.create_connection((where, a.port), 1).close()
        sys.exit(f"Port {a.port} is already in use: Clipper may already be running (http://localhost:{a.port}). Close it or start with --port {a.port + 1}.")
    except OSError:
        pass
    if not safe.only_one(config.DATA, 35):  # during an update the old one has a few seconds to close
        sys.exit(f"Another Clipper is already using the folder {config.DATA}. Close that one or give this one a different folder (CLIPPER_DATA).")
    report.begin()  # after the lock: the log belongs to the running app, not to a check started next to it
    download.keep_fresh()
    import uvicorn

    from .server import PASSWORD, app
    url = f"http://{'localhost' if a.host in ('127.0.0.1', '0.0.0.0') else a.host}:{a.port}"
    if a.host not in ("127.0.0.1", "localhost", "::1") and not PASSWORD:
        logging.warning("The app is open to the network without a password. Set CLIPPER_PASSWORD.")
    print(f"\n  Clipper 2027 is running at {url}\n")
    if not a.no_browser:
        threading.Timer(1.2, webbrowser.open, (url,)).start()
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning", timeout_graceful_shutdown=3)


if __name__ == "__main__":
    main()
