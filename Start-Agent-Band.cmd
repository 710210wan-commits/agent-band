@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" goto setup
".venv\Scripts\python.exe" -I -c "import ai_jury" 2>nul && goto launch
:setup
call Setup-Agent-Band.cmd --prepare || exit /b 1
:launch
set "PATH=%ProgramFiles%\Git\cmd;%LOCALAPPDATA%\Programs\Git\cmd;%PATH%"
for /f "delims=" %%P in ('%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile -NonInteractive -Command "(Get-AppxPackage -Name OpenAI.Codex | Select-Object -First 1).InstallLocation"') do set "CODEX_APP_RUNTIME_CLI_PATH=%%P\app\resources\codex.exe"
".venv\Scripts\python.exe" -I -X utf8 scripts\dashboard.py
if errorlevel 1 pause
