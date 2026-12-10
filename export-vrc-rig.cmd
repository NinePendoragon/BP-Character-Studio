@echo off
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0vrc\export.ps1" -RigOnly %*
set "result=%errorlevel%"
pause
exit /b %result%
