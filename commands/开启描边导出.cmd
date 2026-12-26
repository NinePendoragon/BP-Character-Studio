@echo off
setlocal DisableDelayedExpansion
set "BP_OUTLINE=1"
"%~dp0..\export-character.cmd" "%~1"
