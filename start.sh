#!/usr/bin/env bash
# The first start creates the Python environment and installs everything; later ones just open the app.
set -e
cd "$(dirname "$0")"
for d in /opt/homebrew/opt/ffmpeg-full/bin /usr/local/opt/ffmpeg-full/bin; do [ -x "$d/ffmpeg" ] && PATH="$d:$PATH"; done
command -v ffmpeg >/dev/null || { echo "ffmpeg is missing. macOS: brew install ffmpeg-full   Ubuntu/Debian: sudo apt install ffmpeg"; exit 1; }
if ! .venv/bin/python -c "" 2>/dev/null; then  # missing, or left over from a Python removed from the system
  PY=""
  for p in python3.14 python3.13 python3.12 python3; do
    if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(not (3, 12) <= sys.version_info[:2] <= (3, 14))'; then PY=$p; break; fi
  done
  [ -n "$PY" ] || { echo "You need Python 3.12 - 3.14: https://www.python.org/downloads/"; exit 1; }
  "$PY" -m venv --clear .venv || { echo "Cannot create the Python environment. Ubuntu/Debian: sudo apt install python3-venv"; exit 1; }
fi
if ! cmp -s requirements.lock .venv/installed; then
  echo "Installing dependencies (once, a few minutes)..."
  .venv/bin/python -m pip install -q --disable-pip-version-check --retries 10 -r requirements.lock || { echo "The installation failed. Check your internet connection and start again."; exit 1; }
  cp requirements.lock .venv/installed
fi
export CLIPPER_AUTO_UPDATE=1
exec .venv/bin/python -m clipper "$@"
