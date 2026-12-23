@echo off
rem Prima pornire creeaza mediul Python si instaleaza tot; urmatoarele doar deschid aplicatia.
cd /d "%~dp0"
where ffmpeg >nul 2>nul || (echo Lipseste ffmpeg. Ruleaza: winget install Gyan.FFmpeg  apoi redeschide fereastra. & pause & exit /b 1)
if exist .venv\Scripts\python.exe .venv\Scripts\python -c "" >nul 2>nul || rmdir /s /q .venv
if not exist .venv\Scripts\python.exe (
  for %%v in (3.14 3.13 3.12) do if not exist .venv\Scripts\python.exe py -%%v -m venv .venv >nul 2>nul
  if not exist .venv\Scripts\python.exe python -c "import sys; sys.exit(not (3,12) <= sys.version_info[:2] <= (3,14))" >nul 2>nul && python -m venv .venv
  if not exist .venv\Scripts\python.exe (
    echo Ai nevoie de Python 3.12 - 3.14. Instaleaza 3.14 de la https://www.python.org/downloads/
    pause
    exit /b 1
  )
)
fc /b requirements.lock .venv\gata >nul 2>nul
if errorlevel 1 (
  echo Instalez dependentele, o singura data, cateva minute...
  .venv\Scripts\python -m pip install -q --disable-pip-version-check --retries 10 -r requirements.lock || (echo Instalarea nu a reusit. Verifica internetul si porneste din nou. & pause & exit /b 1)
  copy /y requirements.lock .venv\gata >nul
)
set CLIPPER_AUTO_UPDATE=1
.venv\Scripts\python -m clipper %*
if errorlevel 1 pause
