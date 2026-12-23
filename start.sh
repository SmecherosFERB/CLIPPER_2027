#!/usr/bin/env bash
# Prima pornire creează mediul Python și instalează tot; următoarele doar deschid aplicația.
set -e
cd "$(dirname "$0")"
command -v ffmpeg >/dev/null || { echo "Lipsește ffmpeg. macOS: brew install ffmpeg   Ubuntu/Debian: sudo apt install ffmpeg"; exit 1; }
PY=""
for p in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$p" >/dev/null && "$p" -c 'import sys; sys.exit(not (3, 10) <= sys.version_info[:2] <= (3, 13))'; then PY=$p; break; fi
done
[ -n "$PY" ] || { echo "Ai nevoie de Python 3.10 - 3.13: https://www.python.org/downloads/"; exit 1; }
[ -x .venv/bin/python ] || "$PY" -m venv .venv
if [ ! -f .venv/gata ] || [ pyproject.toml -nt .venv/gata ]; then
  echo "Instalez dependențele (o singură dată, câteva minute)..."
  .venv/bin/python -m pip install -q --upgrade pip
  .venv/bin/python -m pip install -q -e .
  touch .venv/gata
fi
export CLIPPER_AUTO_UPDATE=1
exec .venv/bin/python -m clipper "$@"
