@echo off
setlocal DisableDelayedExpansion
set "BP_OUTLINE=0"
"%~dp0..\export-character.cmd" "%~1"
