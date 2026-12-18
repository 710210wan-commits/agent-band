@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "target=%~1"
if "%target%"=="" set "target=detected"
set "args="
for %%H in (codex claude antigravity gemini kimi) do if "%target%"=="%%H" set "args=--host %%H"
if "%target%"=="detected" set "args=--detected"
if "%target%"=="runtime" set "args=runtime"
if not defined args goto usage
if not "%~2"=="" if not "%~2"=="--yes" goto usage
if not "%~3"=="" goto usage
echo Agent Band - Windows x64. Target: %target%
echo Install Git and uv if missing, Python 3.13 and locked dependencies, then run an offline check.
echo Runtime mode skips host registration. Other modes add missing skills and update known templates.
echo Existing customizations will be preserved. No login or inference.
if not "%~2"=="--yes" (
  "%SystemRoot%\System32\choice.exe" /m "Continue"
  if errorlevel 2 exit /b 1
  if not errorlevel 1 exit /b 1
)
call Setup-Agent-Band.cmd --yes --runtime-only || goto fail
call Check-Agent-Band.cmd --yes --runtime-only || goto fail
if "%args%"=="runtime" (
  echo PASS - runtime ready. Existing plugins and skills were not modified.
  exit /b 0
)
".venv\Scripts\python.exe" -I -X utf8 scripts\install_skills.py %args% --update --strict || goto fail
echo PASS - Agent Band installed. Start a new agent session. Model trials are optional.
if not "%~2"=="--yes" pause
exit /b 0
:usage
echo Usage: Install-Agent-Band.cmd [detected^|codex^|claude^|antigravity^|gemini^|kimi^|runtime] [--yes]
exit /b 2
:fail
echo Installation incomplete. Check the errors above before retrying. See docs/d5.12.md.
if not "%~2"=="--yes" pause
exit /b 1
