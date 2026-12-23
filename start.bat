@echo off
rem Prima pornire creeaza mediul Python si instaleaza tot; urmatoarele doar deschid aplicatia.
cd /d "%~dp0"
where ffmpeg >nul 2>nul || (echo Lipseste ffmpeg. Ruleaza: winget install Gyan.FFmpeg  apoi redeschide fereastra. & pause & exit /b 1)
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv || python -m venv .venv || (echo Instaleaza Python 3.12 de la https://www.python.org/downloads/ & pause & exit /b 1)
)
if not exist .venv\gata (
  echo Instalez dependentele, o singura data, cateva minute...
  .venv\Scripts\python -m pip install -q --upgrade pip
  .venv\Scripts\python -m pip install -q -e . || (pause & exit /b 1)
  echo ok> .venv\gata
)
set CLIPPER_AUTO_UPDATE=1
.venv\Scripts\python -m clipper %*
if errorlevel 1 pause
