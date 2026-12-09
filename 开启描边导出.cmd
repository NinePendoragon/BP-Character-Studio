@echo off
setlocal DisableDelayedExpansion
set "BP_OUTLINE=1"
"%~dp0export-character.cmd" "%~1"
