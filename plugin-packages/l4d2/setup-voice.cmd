@echo off
setlocal
cd /d "%~dp0"
call env.cmd
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-voice.ps1" %*
set "result=%errorlevel%"
if "%~1"=="" pause
exit /b %result%
