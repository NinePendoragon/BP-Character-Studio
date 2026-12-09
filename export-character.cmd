@echo off
setlocal DisableDelayedExpansion
set "BP_SAVE=%~1"
if "%BP_OUTLINE%"=="1" goto export
if "%BP_OUTLINE%"=="0" goto export
echo BP Character Studio - Character outlines
choice /c 120 /n /m "1 = Outlines ON    2 = Outlines OFF    0 = Cancel: "
if errorlevel 255 exit /b 1
if errorlevel 3 exit /b 0
if errorlevel 2 goto without_outline
if not errorlevel 1 exit /b
set "BP_OUTLINE=1"
goto export
:without_outline
set "BP_OUTLINE=0"
:export
if "%BP_OUTLINE%"=="1" (echo Outlines ON) else (echo Outlines OFF)
powershell -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0export-character.ps1"
set "BP_EXPORT_STATUS=%errorlevel%"
pause
exit /b %BP_EXPORT_STATUS%
