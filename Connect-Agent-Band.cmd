@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
  echo Run Setup-Agent-Band.cmd first.
  pause
  exit /b 1
)
echo Detected hosts and existing skill folders ^(preview only^):
".venv\Scripts\python.exe" -I -X utf8 scripts\install_skills.py --detected --check
if errorlevel 1 (
  echo Cannot complete preview. See docs/d5.3.md for manual selection.
  pause
  exit /b 1
)
echo Add the Agent Band skill to the hosts listed above.
echo This enables automatic skill discovery. Only unchanged D5.2 through D5.10 templates can be upgraded.
echo Custom copies will be preserved. No task or model will be started.
"%SystemRoot%\System32\choice.exe" /m "Connect these hosts"
if errorlevel 2 exit /b 1
".venv\Scripts\python.exe" -I -X utf8 scripts\install_skills.py --detected --update
if errorlevel 1 (
  echo Some skills were not updated. Check preserved or unavailable entries above.
  pause
  exit /b 1
)
echo Start a new session in your agent after installation.
pause
exit /b 0
