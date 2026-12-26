@echo off
setlocal
if not exist "%~dp0BP-L4D2-Studio.exe" (
    call "%~dp0launcher\build.cmd"
    if errorlevel 1 (
        pause
        exit /b 1
    )
)
start "" "%~dp0BP-L4D2-Studio.exe"
