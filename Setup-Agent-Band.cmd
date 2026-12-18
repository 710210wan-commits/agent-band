@echo off
setlocal
cd /d "%~dp0" || exit /b 1
echo Agent Band - Windows x64 setup
echo This prepares Python 3.13 and locked dependencies.
if not "%~2"=="--runtime-only" echo Missing Codex skills will also be installed.
echo Missing Git or uv will be installed with WinGet. Network access may be needed.
echo Existing skills will be preserved. No AI clients or model weights will be installed.
if not "%~1"=="--yes" (
  "%SystemRoot%\System32\choice.exe" /m "Continue with setup"
  if errorlevel 2 exit /b 1
)
set "PATH=%USERPROFILE%\.local\bin;%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
"%SystemRoot%\System32\where.exe" "$PATH:uv.exe" >nul 2>nul
if errorlevel 1 (
  "%SystemRoot%\System32\where.exe" "$PATH:winget.exe" >nul 2>nul || goto no_winget
  echo Installing uv via WinGet ...
  winget.exe install --id astral-sh.uv -e --source winget || goto fail
)
"%SystemRoot%\System32\where.exe" "$PATH:git.exe" >nul 2>nul
if errorlevel 1 (
  "%SystemRoot%\System32\where.exe" "$PATH:winget.exe" >nul 2>nul || goto no_winget
  echo Installing Git via WinGet ...
  winget.exe install --id Git.Git -e --source winget || goto fail
  set "PATH=%ProgramFiles%\Git\cmd;%LOCALAPPDATA%\Programs\Git\cmd;%PATH%"
)
uv.exe --version || goto fail
git.exe --version || goto fail
if not exist ".venv\Scripts\python.exe" (
  if exist ".venv" (
    echo Incomplete .venv found. Preserve it and retry in a fresh folder.
    goto fail
  )
  uv.exe run --no-project --python 3.13 python -I -m venv --without-pip .venv || goto fail
)
".venv\Scripts\python.exe" -I -c "import sys;assert sys.version_info[:2]==(3,13) and sys.maxsize>2**32" || goto fail
uv.exe pip install --python .venv\Scripts\python.exe --require-hashes -r requirements.lock || goto fail
if "%~2"=="--runtime-only" exit /b 0
".venv\Scripts\python.exe" -I -X utf8 scripts\install_skills.py || goto fail
echo Setup complete. Check-Agent-Band.cmd runs an offline demo.
echo For other hosts, run Connect-Agent-Band.cmd and start a new session.
if "%~1"=="--prepare" exit /b 0
if "%~1"=="--yes" exit /b 0
call Start-Agent-Band.cmd
exit /b %errorlevel%
:no_winget
echo WinGet unavailable. Install Git for Windows and uv manually, then reopen the terminal.
echo https://git-scm.com/download/win
echo https://docs.astral.sh/uv/getting-started/installation/
:fail
echo Setup incomplete. Check WinGet, Git, uv and network. Reopen the terminal and retry.
if not "%~1"=="--yes" pause
exit /b 1
