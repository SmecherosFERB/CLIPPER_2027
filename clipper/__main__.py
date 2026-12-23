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
    for f in (sys.stdout, sys.stderr):  # ieșire redirecționată pe Windows: fără eroare la „ă”
        if hasattr(f, "reconfigure"):
            f.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(prog="clipper", description="Clipper 2027: taie videouri lungi în clipuri.")
    ap.add_argument("--host", default="127.0.0.1", help="0.0.0.0 pentru acces din rețea (setează și CLIPPER_PASSWORD)")
    ap.add_argument("--port", type=int, default=8027)
    ap.add_argument("--no-browser", action="store_true", help="nu deschide browserul la pornire")
    ap.add_argument("--fetch-models", action="store_true", help="descarcă modelele acum și ieși")
    ap.add_argument("--check", nargs="?", const="tot", default="", help="verifică instalarea și ieși")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    for n in ("httpx", "httpx2", "faster_whisper", "huggingface_hub"):
        logging.getLogger(n).setLevel(logging.ERROR)
    try:
        from . import config, download, media, report, safe
    except OSError as e:
        sys.exit(f"Folderul de date {os.environ.get('CLIPPER_DATA', 'data')} nu poate fi folosit: {e.strerror}. Aplicația are nevoie să scrie în el.\n"
                 f"În Docker, pentru un folder legat din afară: sudo chown -R {getattr(os, 'getuid', lambda: 1000)()} <folderul>")
    probe = config.DATA / ".scriere"
    try:
        probe.write_text("ok")
        probe.unlink()
    except OSError as e:
        if e.errno not in (errno.EACCES, errno.EPERM, errno.EROFS):  # disc plin: pornim, ca omul să poată șterge videouri
            logging.warning("scriere de probă: %s", e)
        else:
            sys.exit(f"Nu pot scrie în {config.DATA}: {e.strerror}. Verifică permisiunile folderului și spațiul liber.")
    try:
        media.require_ffmpeg()
    except media.MediaError as e:
        sys.exit(str(e))
    if a.check:
        from . import check
        sys.exit(check.run(a.check))
    if a.fetch_models:
        from . import signals, transcribe
        signals._yamnet()
        for n in dict.fromkeys(("base", *transcribe.model_names("en"), *transcribe.model_names("ro"))):
            transcribe._get(n)
        print("Modelele sunt pregătite.")
        return
    where = "127.0.0.1" if a.host in ("0.0.0.0", "::") else a.host
    try:
        socket.create_connection((where, a.port), 1).close()
        sys.exit(f"Portul {a.port} e deja folosit: poate Clipper rulează deja (http://localhost:{a.port}). Închide-l sau pornește cu --port {a.port + 1}.")
    except OSError:
        pass
    if not safe.only_one(config.DATA, 35):  # la o actualizare, cea veche are câteva secunde să se închidă
        sys.exit(f"Alt Clipper folosește deja folderul {config.DATA}. Închide-l pe acela sau dă-i acestuia alt folder (CLIPPER_DATA).")
    report.begin()  # după lacăt: jurnalul e al aplicației care rulează, nu al unei verificări pornite alături
    download.keep_fresh()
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
