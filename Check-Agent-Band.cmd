@echo off
setlocal
cd /d "%~dp0" || exit /b 1
echo Agent Band - offline check. No login or model calls.
set "PATH=%ProgramFiles%\Git\cmd;%LOCALAPPDATA%\Programs\Git\cmd;%PATH%"
if not exist ".venv\Scripts\python.exe" goto fail
git.exe --version || goto fail
".venv\Scripts\python.exe" -I -X utf8 -c "import ai_jury,sys;print('Python',sys.version.split()[0],'ai-jury',ai_jury.__version__);sys.exit(not (sys.version_info[:2]==(3,13) and sys.maxsize>2**32 and ai_jury.__version__=='1.28.0'))" || goto fail
".venv\Scripts\python.exe" -I -X utf8 scripts\probe.py --mock >nul || goto fail
echo PASS - local runtime and synthetic review. Live accounts not checked.
if "%~2"=="--runtime-only" exit /b 0
echo Codex skills ^(read only^):
".venv\Scripts\python.exe" -I -X utf8 scripts\install_skills.py --host codex --check || goto fail
echo Use Setup-Agent-Band.cmd for missing skills or Connect-Agent-Band.cmd for other hosts.
if not "%~1"=="--yes" pause
exit /b 0
:fail
echo Check failed. Run Setup-Agent-Band.cmd and see README.md.
if not "%~1"=="--yes" pause
exit /b 1
