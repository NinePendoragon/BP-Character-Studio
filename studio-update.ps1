# Functions shared by the bootstrap, the background update job and the Windows tests.
function Get-StudioVersionKey([string]$Tag) {
    if ($Tag -cnotmatch '^v(0|[1-9][0-9]{0,7})\.(0|[1-9][0-9]{0,7})\.(0|[1-9][0-9]{0,7})(?:-(alpha|beta|rc)\.(0|[1-9][0-9]{0,7}))?$') {
        return
    }
    $rank = 3
    if ($Matches[4]) { $rank = @('alpha','beta','rc').IndexOf($Matches[4]) }
    return ('{0:D8}.{1:D8}.{2:D8}.{3}.{4:D8}' -f [int]$Matches[1], [int]$Matches[2], [int]$Matches[3], $rank, [int]$Matches[5])
}

function Select-StudioRelease($Releases, [string]$Installed) {
    $best = Get-StudioVersionKey $Installed
    if (!$best) { throw "本机版本号无效：$Installed" }
    $selected = $null
    foreach ($release in $Releases) {
        $tag = [string]$release.tag_name
        $key = Get-StudioVersionKey $tag
        if (!$key -or $release.draft) { continue }
        if (!$Installed.Contains('-') -and ($release.prerelease -or $tag.Contains('-'))) { continue }
        if ([string]::CompareOrdinal($key, $best) -gt 0) {
            $selected = $release
            $best = $key
        }
    }
    if (!$selected) { return }
    $tag = $selected.tag_name
    foreach ($name in "BP-Character-Studio-$tag.zip", 'BP-Character-Studio.zip') {
        $asset = $selected.assets | Where-Object { $_.state -eq 'uploaded' -and $_.name -ceq $name } | Select-Object -First 1
        if ($asset) {
            if ($asset.digest -notmatch '^sha256:([0-9a-f]{64})$') { throw "$tag 的发布包尚无 SHA-256 校验值，请稍后重试。" }
            return [pscustomobject]@{ Tag=$tag; Name=$name; Hash=$Matches[1]; Size=[long]$asset.size }
        }
    }
    throw "$tag 已发布，Windows 压缩包尚未上传。"
}

function Find-StudioRelease([string]$Installed) {
    $ProgressPreference = 'SilentlyContinue'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $all = New-Object Collections.ArrayList
    for ($page = 1; ; $page++) {
        $uri = "https://api.github.com/repos/NinePendoragon/BP-Character-Studio/releases?per_page=100&page=$page"
        $rows = Invoke-RestMethod -Uri $uri -Headers @{Accept='application/vnd.github+json'} -UserAgent 'BP-Character-Studio' -TimeoutSec 30 -ErrorAction Stop
        foreach ($row in $rows) { [void]$all.Add($row) }
        if ($rows.Count -lt 100) { break }
    }
    Select-StudioRelease $all $Installed
}

function Get-ActiveStudioDirectory([string]$Root) {
    $dir = Join-Path $Root '.bp-updates'
    $pointer = Join-Path $dir 'active.txt'
    if ([IO.File]::Exists($pointer)) {
        $id = [IO.File]::ReadAllText($pointer).Trim()
        if ($id -cmatch '^[a-f0-9]{32}$') {
            $active = Join-Path $dir $id
            if ((Test-Path -LiteralPath (Join-Path $active 'VERSION') -PathType Leaf) -and
                (Test-Path -LiteralPath (Join-Path $active 'export-character.ps1') -PathType Leaf)) {
                return $active
            }
        }
    }
    return $Root
}

function Install-StudioArchive([string]$Root, [string]$Zip, $Release) {
    $ErrorActionPreference = 'Stop'
    $key = Get-StudioVersionKey $Release.Tag
    if (!$key) { throw '无效的更新版本号。' }
    if ((Get-Item -LiteralPath $Zip).Length -ne $Release.Size -or
        (Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash -ne $Release.Hash) {
        throw '下载文件校验失败，请重试。'
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $dir = Join-Path $Root '.bp-updates'
    [void][IO.Directory]::CreateDirectory($dir)
    # Fresh, private-to-this-install directory. Only active.txt makes it visible to the launcher.
    $id = [Guid]::NewGuid().ToString('N')
    $stage = Join-Path $dir $id
    $tempPointer = Join-Path $dir ($id + '.tmp')
    $pointer = Join-Path $dir 'active.txt'
    $committed = $false
    $lock = $null
    try {
        $lock = [IO.File]::Open((Join-Path $dir 'install.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
        $current = Get-ActiveStudioDirectory $Root
        $currentKey = Get-StudioVersionKey ([IO.File]::ReadAllText((Join-Path $current 'VERSION')).Trim())
        if (!$currentKey -or [string]::CompareOrdinal($key, $currentKey) -le 0) {
            throw '当前安装已有相同或更新的版本，请重新打开工具。'
        }
        [void][IO.Directory]::CreateDirectory($stage)
        $archive = [IO.Compression.ZipFile]::OpenRead($Zip)
        try {
            $extracted = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
            $total = 0L
            foreach ($entry in $archive.Entries) {
                if ($entry.FullName -ceq 'bp-character-studio/') { continue }
                if (!$entry.FullName.StartsWith('bp-character-studio/', [StringComparison]::Ordinal)) { throw '更新包目录结构无效。' }
                $relative = $entry.FullName.Substring('bp-character-studio/'.Length)
                $parts = $relative.TrimEnd('/').Split('/')
                foreach ($part in $parts) {
                    if (!$part -or $part -match '[\\:\x00-\x1f<>|"?*]|[. ]$|^(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(\.|$)') {
                        throw '更新包包含无效路径。'
                    }
                }
                $target = Join-Path $stage ($parts -join [IO.Path]::DirectorySeparatorChar)
                if ($entry.FullName.EndsWith('/')) { [void][IO.Directory]::CreateDirectory($target); continue }
                if (!$extracted.Add($relative)) { throw "更新包包含重名文件：$relative" }
                $total += $entry.Length
                if ($total -gt 512MB) { throw '更新包展开后超出大小限制。' }
                [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $target, $false)
            }
        } finally { $archive.Dispose() }

        foreach ($file in 'VERSION','release-files.txt','BP-Character-Studio.exe','export-character.ps1','studio-ui.ps1','studio-update.ps1','studio.xaml','character.py','game-palette.json','mesh-names.json') {
            if (!(Test-Path -LiteralPath (Join-Path $stage $file) -PathType Leaf)) { throw "更新包缺少 $file" }
        }
        $manifest = [IO.File]::ReadAllLines((Join-Path $stage 'release-files.txt'))
        if (!$extracted.SetEquals($manifest)) { throw '更新包文件与发行清单不一致。' }
        if ([IO.File]::ReadAllText((Join-Path $stage 'VERSION')).Trim() -cne $Release.Tag) { throw '更新包内部版本与发布标签不一致。' }
        foreach ($script in Get-ChildItem -LiteralPath $stage -Filter '*.ps1' -File) {
            $errors = $null
            [void][System.Management.Automation.Language.Parser]::ParseFile($script.FullName, [ref]$null, [ref]$errors)
            if ($errors.Count) { throw "更新包脚本无效：$($script.Name)" }
        }
        [void]([xml][IO.File]::ReadAllText((Join-Path $stage 'studio.xaml')))
        [IO.File]::WriteAllText($tempPointer, $id)
        if ([IO.File]::Exists($pointer)) {
            [IO.File]::Replace($tempPointer, $pointer, [System.Management.Automation.Language.NullString]::Value)
        } else { [IO.File]::Move($tempPointer, $pointer) }
        $committed = $true
    } finally {
        if ($lock) { $lock.Dispose() }
        if ([IO.File]::Exists($tempPointer)) { [IO.File]::Delete($tempPointer) }
        if (!$committed -and [IO.Directory]::Exists($stage)) { [IO.Directory]::Delete($stage, $true) }
    }
}

function Receive-StudioUpdate([string]$Root, $Release) {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $zip = [IO.Path]::GetTempFileName()
    try {
        $uri = "https://github.com/NinePendoragon/BP-Character-Studio/releases/download/$($Release.Tag)/$($Release.Name)"
        Invoke-WebRequest -UseBasicParsing -Uri $uri -OutFile $zip -TimeoutSec 120 -UserAgent 'BP-Character-Studio'
        Install-StudioArchive $Root $zip $Release
    } finally { [IO.File]::Delete($zip) }
}
