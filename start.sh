#!/usr/bin/env bash
# Prima pornire creează mediul Python și instalează tot; următoarele doar deschid aplicația.
set -e
cd "$(dirname "$0")"
for d in /opt/homebrew/opt/ffmpeg-full/bin /usr/local/opt/ffmpeg-full/bin; do [ -x "$d/ffmpeg" ] && PATH="$d:$PATH"; done
command -v ffmpeg >/dev/null || { echo "Lipsește ffmpeg. macOS: brew install ffmpeg-full   Ubuntu/Debian: sudo apt install ffmpeg"; exit 1; }
if ! .venv/bin/python -c "" 2>/dev/null; then  # lipsește sau a rămas de la un Python scos din sistem
  PY=""
  for p in python3.14 python3.13 python3.12 python3; do
    if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(not (3, 12) <= sys.version_info[:2] <= (3, 14))'; then PY=$p; break; fi
  done
  [ -n "$PY" ] || { echo "Ai nevoie de Python 3.12 - 3.14: https://www.python.org/downloads/"; exit 1; }
  "$PY" -m venv --clear .venv || { echo "Nu pot crea mediul Python. Ubuntu/Debian: sudo apt install python3-venv"; exit 1; }
fi
if ! cmp -s requirements.lock .venv/gata; then
  echo "Instalez dependențele (o singură dată, câteva minute)..."
  .venv/bin/python -m pip install -q --disable-pip-version-check --retries 10 -r requirements.lock || { echo "Instalarea nu a reușit. Verifică internetul și pornește din nou."; exit 1; }
  cp requirements.lock .venv/gata
fi
export CLIPPER_AUTO_UPDATE=1
exec .venv/bin/python -m clipper "$@"
