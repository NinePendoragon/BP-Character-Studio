param([switch]$Gui, [string]$BaseDirectory)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
. (Join-Path $PSScriptRoot 'studio-update.ps1')
if (!$BaseDirectory) {
    $BaseDirectory = $PSScriptRoot
    # Double-clicking a managed copy should still use the original data root.
    $parent = Split-Path -Parent $PSScriptRoot
    if ((Split-Path -Leaf $parent) -eq '.bp-updates' -and (Split-Path -Leaf $PSScriptRoot) -cmatch '^(?:[a-f0-9]{10}|[a-f0-9]{32})$' -and
        [IO.File]::Exists((Join-Path $parent 'active.txt'))) {
        $BaseDirectory = Split-Path -Parent $parent
    }
    $active = Get-ActiveStudioDirectory $BaseDirectory
    if ($active -ne $PSScriptRoot) {
        & (Join-Path $active 'export-character.ps1') -Gui:$Gui -BaseDirectory $BaseDirectory
        exit $LASTEXITCODE
    }
}
$env:BP_STUDIO_HOME = $BaseDirectory
$versionLease = if ($PSScriptRoot -ne $BaseDirectory) {
    [IO.File]::Open((Join-Path $PSScriptRoot 'VERSION'), 'Open', 'Read', 'Read')
}
$game = Split-Path -Parent $BaseDirectory
if (!$game) { $game = $BaseDirectory }
$drive = [IO.Path]::GetPathRoot($PSScriptRoot)
$localData = [Environment]::GetFolderPath('LocalApplicationData')
$toolPathsFile = if ($localData) { Join-Path $localData 'BP Character Studio\paths.json' }
$saved = $null
if ($toolPathsFile -and (Test-Path -LiteralPath $toolPathsFile -PathType Leaf)) {
    try { $saved = Get-Content -Raw -LiteralPath $toolPathsFile -Encoding UTF8 | ConvertFrom-Json }
    catch { Write-Warning '上次保存的路径无法读取，将重新查找。' }
}

function Select-File($title, $filter) {
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    try {
        $dialog.Title = $title
        $dialog.Filter = $filter
        if ($dialog.ShowDialog() -ne 'OK') { exit 0 }
        return $dialog.FileName
    } finally { $dialog.Dispose() }
}

function Find-Executable($label, $override, $candidates) {
    if ($override) {
        if (Test-Path -LiteralPath $override -PathType Leaf) { return (Get-Item -LiteralPath $override).FullName }
        Write-Warning "$label 的指定路径无效：$override"
    }
    foreach ($p in $candidates) {
        if ($p -and (Test-Path -LiteralPath $p -PathType Leaf)) { return (Get-Item -LiteralPath $p).FullName }
    }
    return $null
}

function Find-Paks($paths) {
    foreach ($p in $paths) {
        if (!$p -or !(Test-Path -LiteralPath $p -PathType Container)) { continue }
        if (Get-ChildItem -LiteralPath $p -Filter '*.pak' -File | Select-Object -First 1) {
            return (Get-Item -LiteralPath $p).FullName
        }
    }
}

function Get-ToolPaths {
    $install = if ($env:ProgramFiles) { Join-Path $env:ProgramFiles 'Blender Foundation\Blender 4.4\blender.exe' }
    $blenderPaths = @($saved.blender, $install, (Get-Command blender.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source), (Join-Path $drive 'Blender\blender.exe'))
    $umodelPaths = @($saved.umodel)
    foreach ($name in 'umodel_64.exe', 'umodel.exe') {
        $umodelPaths += Join-Path $BaseDirectory $name
        $umodelPaths += Join-Path $BaseDirectory "umodel_win32\$name"
        $umodelPaths += Join-Path $game "umodel_win32\$name"
        $umodelPaths += (Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Source)
    }
    $umodelPaths += Join-Path $drive 'BP相关\umodel_win32\umodel_64.exe'
    $paks = Find-Paks @($env:BP_PAK_DIR, (Join-Path $game 'BLUEPROTOCOL\Content\Paks'), (Join-Path $game 'Content\Paks'), $saved.paks)
    return @{
        blender = Find-Executable 'Blender 4.4' $env:BP_BLENDER $blenderPaths
        umodel = Find-Executable 'UModel' $env:BP_UMODEL $umodelPaths
        paks = $paks
    }
}

function Save-ToolPaths($blender, $umodel, $paks, $outlines = $saved.outlines, $accessories = $saved.accessories) {
    if (!$toolPathsFile) { return }
    try {
        $configDir = Split-Path -Parent $toolPathsFile
        [IO.Directory]::CreateDirectory($configDir) | Out-Null
        $settings = @{blender=$blender; umodel=$umodel; paks=$paks; outlines=$outlines; accessories=$accessories} | ConvertTo-Json
        $temp = Join-Path $configDir ([IO.Path]::GetRandomFileName())
        try {
            [IO.File]::WriteAllText($temp, $settings)
            if ([IO.File]::Exists($toolPathsFile)) { [IO.File]::Replace($temp, $toolPathsFile, [System.Management.Automation.Language.NullString]::Value) }
            else { [IO.File]::Move($temp, $toolPathsFile) }
        } finally { if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) } }
    } catch { Write-Warning '本次可以继续导出，但未能记住依赖路径。' }

}

try {
    $paths = Get-ToolPaths
    if ($Gui) {
        & (Join-Path $PSScriptRoot 'studio-ui.ps1') -Paths $paths
        exit
    }
    $blender = $paths.blender
    if (!$blender) { $blender = Select-File '选择 Blender 4.4 的可执行文件' 'Blender|blender.exe' }
    $umodel = $paths.umodel
    if (!$umodel) { $umodel = Select-File '选择解压后的 UModel 可执行文件' 'UModel|umodel*.exe' }
    $paks = $paths.paks
    if (!$paks) {
        $file = Select-File '打开蓝色协议的 Content\Paks，任选一个 .pak 来定位整个目录' '蓝色协议游戏包 (*.pak)|*.pak'
        $paks = Split-Path -Parent $file
    }
    Write-Host "Blender  $blender"
    Write-Host "UModel   $umodel"
    Write-Host "Paks     $paks"

    $save = $env:BP_SAVE
    if (!$save) { $save = Select-File '选择角色存档 JSON' '角色存档 (*.json)|*.json' }
    if (!(Test-Path -LiteralPath $save -PathType Leaf)) { throw "找不到存档：$save" }

    Save-ToolPaths $blender $umodel $paks
    $env:BP_UMODEL = $umodel
    $env:BP_PAK_DIR = $paks
    $env:BP_DEPENDENCY_PROMPT = '1'
    & $blender --background --factory-startup --python-exit-code 1 --python (Join-Path $PSScriptRoot 'character.py') -- $save
    exit $LASTEXITCODE
} catch {
    if ($Gui) { [void][System.Windows.Forms.MessageBox]::Show($_.Exception.Message, "BP Character Studio") }
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
} finally { if ($versionLease) { $versionLease.Dispose() } }
