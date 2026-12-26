param([string]$Cache)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
Set-Location -LiteralPath $PSScriptRoot
Add-Type -AssemblyName System.IO.Compression.FileSystem
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$offline = [bool]$Cache
if (!$Cache) { $Cache = Join-Path $PSScriptRoot 'downloads' }
$cacheRoot = [IO.Directory]::CreateDirectory($Cache).FullName
$tools = [IO.Directory]::CreateDirectory((Join-Path $PSScriptRoot 'tools')).FullName

function Install-VoiceArchive($Name,$Entry,$Zip,$Url,$Hash,$SubFolder='') {
    $target = Join-Path $tools $Name
    if (Test-Path -LiteralPath (Join-Path $target $Entry) -PathType Leaf) { return }
    if (Test-Path -LiteralPath $target) { throw "已有不完整的 $target，请检查目录后重试。" }
    $archive = Join-Path $cacheRoot $Zip
    Write-Host "准备 $Zip"
    if (![IO.File]::Exists($archive)) {
        if ($offline) { throw "离线目录中缺少 $Zip" }
        $client = New-Object Net.WebClient
        try {
            $client.Headers.Add('User-Agent','BP-L4D2-Studio')
            $client.DownloadFile($Url, "$archive.part")
            [IO.File]::Move("$archive.part",$archive)
        } finally { $client.Dispose() }
    }
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $Hash) {
        throw "校验失败，未解压。请检查 $archive 后重试。"
    }
    # Windows may keep a newly extracted SDK directory open. Extract flat
    # archives in place. Only FFmpeg has an extra top-level folder.
    $stage = if ($SubFolder) { Join-Path $tools ([guid]::NewGuid().ToString('N').Substring(0,8)) } else { $target }
    New-Item -Path $target -ItemType Directory -ErrorAction Stop | Out-Null
    try {
        [IO.Compression.ZipFile]::ExtractToDirectory($archive,$stage)
        if ($SubFolder) {
            $source = Join-Path $stage $SubFolder
            Get-ChildItem -LiteralPath $source -Force | Copy-Item -Destination $target -Recurse -Force
        }
        if (![IO.File]::Exists((Join-Path $target $Entry))) { throw "安装包结构不匹配 $Zip" }
    } catch {
        [IO.Directory]::Delete($target,$true)
        throw
    } finally {
        if ($SubFolder -and [IO.Directory]::Exists($stage)) { [IO.Directory]::Delete($stage,$true) }
    }
}

Install-VoiceArchive 'dotnet' 'dotnet.exe' 'dotnet-sdk-10.0.405-win-x64.zip' `
    'https://dotnetcli.blob.core.windows.net/dotnet/Sdk/10.0.405/dotnet-sdk-10.0.405-win-x64.zip' `
    'd88229e853e254122027af63a802d62bbc70e3e83779b1a7adfebb00def9c794'
Install-VoiceArchive 'ffmpeg' 'bin\ffmpeg.exe' 'ffmpeg.zip' `
    'https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip' `
    'b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd' 'ffmpeg-9.1-essentials_build'
Install-VoiceArchive 'vgmstream' 'vgmstream-cli.exe' 'vgmstream.zip' `
    'https://github.com/vgmstream/vgmstream/releases/download/r2168/vgmstream-win64.zip' `
    '692d45070852a35c1fa42726aa3c9de528e44eec925d37d99b1074256b99a229'
$feed = if ($offline) { Join-Path $cacheRoot 'nuget' } else { 'https://api.nuget.org/v3/index.json' }
$dotnet = Join-Path $tools 'dotnet\dotnet.exe'
& $dotnet restore voice --source $feed --locked-mode -p:NuGetAudit=false
if ($LASTEXITCODE) { throw '语音依赖还原失败。' }
& $dotnet build voice -c Release --no-restore --disable-build-servers
if ($LASTEXITCODE) { throw '语音组件编译失败。' }
Write-Host '语音组件准备完成。请打开 Studio，在路径设置中选择本机 Paks 目录。'
