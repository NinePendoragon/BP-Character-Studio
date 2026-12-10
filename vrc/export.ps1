param([string]$Model, [switch]$RigOnly)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
function Pick($filter) {
    $dialog = New-Object Windows.Forms.OpenFileDialog
    try {
        $dialog.Filter = $filter
        if ($dialog.ShowDialog() -ne 'OK') { exit 0 }
        return $dialog.FileName
    } finally { $dialog.Dispose() }
}
if (!$Model) { $Model = Pick 'BP Character (*.blend)|*.blend' }
$localData = [Environment]::GetFolderPath('LocalApplicationData')
$config = if ($localData) { Join-Path $localData 'BP Character Studio\paths.json' }
$b = $env:BP_BLENDER
if (!$b -and $config -and (Test-Path -LiteralPath $config)) { $b = (Get-Content -Raw -Encoding UTF8 -LiteralPath $config | ConvertFrom-Json).blender }
if (!$b -or !(Test-Path -LiteralPath $b -PathType Leaf)) { $b = Pick 'Blender (blender.exe)|blender.exe' }
$extra = @()
if ($RigOnly) { $extra = @('--','--rig-only') }
& $b --background --factory-startup --disable-autoexec $Model --python-exit-code 1 --python (Join-Path $PSScriptRoot 'export.py') @extra
exit $LASTEXITCODE
