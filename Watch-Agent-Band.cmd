@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\pythonw.exe" (
  echo Run Setup-Agent-Band.cmd first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -I -X utf8 scripts\monitor.py
