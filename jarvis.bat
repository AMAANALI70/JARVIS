@echo off
REM Launch J.A.R.V.I.S. (double-click, or pin a shortcut to the taskbar / Startup folder)
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Virtual environment missing. Run setup.bat first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m jarvis
