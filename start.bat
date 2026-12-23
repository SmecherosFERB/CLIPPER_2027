@echo off
rem The first start creates the Python environment and installs everything; later ones just open the app.
cd /d "%~dp0"
where ffmpeg >nul 2>nul || (echo ffmpeg is missing. Run: winget install Gyan.FFmpeg  then reopen this window. & pause & exit /b 1)
if exist .venv\Scripts\python.exe .venv\Scripts\python -c "" >nul 2>nul || rmdir /s /q .venv
if not exist .venv\Scripts\python.exe (
  for %%v in (3.14 3.13 3.12) do if not exist .venv\Scripts\python.exe py -%%v -m venv .venv >nul 2>nul
  if not exist .venv\Scripts\python.exe python -c "import sys; sys.exit(not (3,12) <= sys.version_info[:2] <= (3,14))" >nul 2>nul && python -m venv .venv
  if not exist .venv\Scripts\python.exe (
    echo You need Python 3.12 - 3.14. Install 3.14 from https://www.python.org/downloads/
    pause
    exit /b 1
  )
)
fc /b requirements.lock .venv\installed >nul 2>nul
if errorlevel 1 (
  echo Installing dependencies, once, a few minutes...
  .venv\Scripts\python -m pip install -q --disable-pip-version-check --retries 10 -r requirements.lock || (echo The installation failed. Check your internet connection and start again. & pause & exit /b 1)
  copy /y requirements.lock .venv\installed >nul
)
set CLIPPER_AUTO_UPDATE=1
.venv\Scripts\python -m clipper %*
if errorlevel 1 pause
