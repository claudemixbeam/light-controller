@echo off
rem Double-click to start the Light Controller in its own window.
rem The console starts minimized; closing the app window stops everything.
cd /d "%~dp0"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
start "Light Controller" /min "%PY%" run.py --window %*
