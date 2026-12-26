@echo off
setlocal DisableDelayedExpansion
set "BP_SAVE=%~1"
powershell -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0..\export-character.ps1" -Gui
exit /b %errorlevel%
