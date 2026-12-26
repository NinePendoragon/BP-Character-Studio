$script:localPaths = Join-Path $PSScriptRoot 'paths.local.json'

function Get-StudioPython([string]$Blender) {
    return [IO.Path]::Combine([IO.Path]::GetDirectoryName($Blender), '4.4\python\bin\python.exe')
}

function Set-StudioPaths($config) {
    $env:BP_BLENDER = $config.blender
    $env:L4D2_ROOT = $config.game
    $env:L4D2_GAME = [IO.Path]::Combine($config.game,'left4dead2')
    $env:BP_PAK_DIR = $config.paks
}

function Import-StudioPaths {
    if (!(Test-Path -LiteralPath $script:localPaths -PathType Leaf)) { return }
    $config = Get-Content -LiteralPath $script:localPaths -Raw -Encoding UTF8 | ConvertFrom-Json
    if (!$config.blender -or !$config.game) { throw '路径配置不完整，请重新保存路径设置。' }
    Set-StudioPaths $config
}

function Save-StudioPaths([string]$Blender,[string]$Game,[string]$Paks) {
    $config = [ordered]@{ blender=$Blender.Trim().Trim('"'); game=$Game.Trim().Trim('"'); paks=$Paks.Trim().Trim('"') }
    foreach ($path in $config.Values) {
        if ($path -and $path -notmatch '^(?:[a-z]:[\\/]|\\\\)') { throw "请填写完整路径 $path" }
    }
    if ([IO.Path]::GetFileName($config.blender) -ne 'blender.exe' -or ![IO.File]::Exists($config.blender) -or
        ![IO.File]::Exists((Get-StudioPython $config.blender))) {
        throw '请选择 Blender 4.4 的 blender.exe，确认安装目录内有自带的 Python。'
    }
    foreach ($file in 'left4dead2\gameinfo.txt','sdk_content\Starter_Kits.zip','bin\studiomdl.exe','bin\vtex.exe','bin\vpk.exe') {
        if (![IO.File]::Exists([IO.Path]::Combine($config.game,$file))) {
            throw "求生之路 2 目录缺少 $file，请选择游戏根目录并安装 Authoring Tools。"
        }
    }
    if ($config.paks -and ![IO.Directory]::Exists($config.paks)) { throw '蓝色协议 Paks 目录不存在。只生成模型时可留空。' }
    [IO.File]::WriteAllText($script:localPaths,($config | ConvertTo-Json),[Text.Encoding]::UTF8)
    Set-StudioPaths $config
}
