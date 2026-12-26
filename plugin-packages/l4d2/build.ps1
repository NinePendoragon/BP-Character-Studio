$ErrorActionPreference = 'Stop'
$forward = $args
. (Join-Path $PSScriptRoot 'settings.ps1')
Import-StudioPaths
if (!$env:BP_BLENDER -or !$env:L4D2_ROOT) { throw 'Open BP-L4D2-Studio.cmd and save the Blender and L4D2 paths first.' }
$python = Get-StudioPython $env:BP_BLENDER
& $python -u (Join-Path $PSScriptRoot 'src\build.py') @forward
exit $LASTEXITCODE
