@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
if exist ".venv\Scripts\python.exe" goto run
py -3 -m venv .venv
if errorlevel 1 (
  echo Python 3.10 or newer is required. Install it from https://www.python.org/downloads/windows/ and try again.
  pause
  exit /b 1
)
:run
if exist ".venv\ready.txt" goto launch
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
  echo Dependency installation failed. Check your Internet connection and run this launcher again.
  pause
  exit /b 1
)
echo ready>".venv\ready.txt"
:launch
".venv\Scripts\python.exe" -X utf8 e1tracker.py
if errorlevel 1 pause
