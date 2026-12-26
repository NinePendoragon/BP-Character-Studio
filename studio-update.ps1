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
        if ($id -cmatch '^(?:[a-f0-9]{10}|[a-f0-9]{32})$') {
            $active = Join-Path $dir $id
            if ((Test-Path -LiteralPath (Join-Path $active 'VERSION') -PathType Leaf) -and
                (Test-Path -LiteralPath (Join-Path $active 'export-character.ps1') -PathType Leaf)) {
                return $active
            }
        }
    }
    return $Root
}

function Set-StudioPointer([string]$Directory, [string]$Id) {
    $pointer = Join-Path $Directory 'active.txt'
    $temp = Join-Path $Directory ([Guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($temp, $Id)
        if ([IO.File]::Exists($pointer)) {
            [IO.File]::Replace($temp, $pointer, [System.Management.Automation.Language.NullString]::Value)
        } else { [IO.File]::Move($temp, $pointer) }
    } finally { [IO.File]::Delete($temp) }
}

function Get-StudioIdLength([string]$Root) {
    # Pre-beta.10 launchers read the *original* resolver on every start.
    # Only adapt the exact shipped file. Leave custom bootstraps untouched.
    $scriptFile = Join-Path $Root 'studio-update.ps1'
    $pattern = '^(?:[a-f0-9]{10}|[a-f0-9]{32})$'
    if (![IO.File]::Exists($scriptFile)) { return 32 }
    $source = [IO.File]::ReadAllText($scriptFile)
    if ($source.Contains($pattern)) { return 10 }
    if ((Get-FileHash -LiteralPath $scriptFile).Hash -ne '60200c30f453fe8918e96559f01b4198d258f83e741a2032ca75270a0bd6d594') { return 32 }
    $dir = Join-Path $Root '.bp-updates'
    if (Test-Path -LiteralPath (Join-Path $dir 'bootstrap.bak')) { return 32 }
    $temp = Join-Path $dir ([Guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($temp, $source.Replace('^[a-f0-9]{32}$', $pattern), [Text.Encoding]::UTF8)
        [IO.File]::Replace($temp, $scriptFile, (Join-Path $dir 'bootstrap.bak'))
        return 10
    } catch {
        # Read-only original scripts can still load a long ID.
        return 32
    } finally { if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) } }
}

function Get-StudioHistory([string]$Root, [string]$Current) {
    if ($Current -eq $Root) { return }
    $dir = Join-Path $Root '.bp-updates'
    $currentKey = Get-StudioVersionKey ([IO.File]::ReadAllText((Join-Path $Current 'VERSION')).Trim())
    $record = Join-Path $Current '.bp-previous'
    $previous = if ([IO.File]::Exists($record)) { [IO.File]::ReadAllText($record).Trim() }
    $candidates = @([IO.DirectoryInfo]::new($Root)) + @([IO.DirectoryInfo]::new($dir).GetDirectories())
    foreach ($item in $candidates) {
        $path = $item.FullName
        $id = if ($path -eq $Root) { 'base' } else { $item.Name }
        if ($path -eq $Current -or ($path -ne $Root -and $id -cnotmatch '^(?:[a-f0-9]{10}|[a-f0-9]{32})$')) { continue }
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { continue }
        try {
            $tag = [IO.File]::ReadAllText((Join-Path $path 'VERSION')).Trim()
            $key = Get-StudioVersionKey $tag
            if (!$key -or !$currentKey) { continue }
            $older = [string]::CompareOrdinal($key, $currentKey) -lt 0
            $manifest = [IO.File]::ReadAllLines((Join-Path $path 'release-files.txt'))
            if (!$manifest.Count -or $manifest -notcontains 'export-character.ps1' -or $manifest -notcontains 'studio-update.ps1') { continue }
            $complete = $true
            foreach ($name in $manifest) {
                if ($name -match '(^|/)[.][.]?(/|$)|[\\:]|^/' -or ![IO.File]::Exists((Join-Path $path $name))) { $complete = $false; break }
            }
            if (!$complete) { continue }
            # Upgrades performed by legacy installers have no predecessor record.
            [pscustomobject]@{ Path=$path; Id=$id; Tag=$tag; Key=$key; Eligible=($older -and (!$previous -or $id -ceq $previous)) }
        } catch { Write-Verbose $_ }
    }
}

function Test-StudioCleanTree([string]$Path) {
    $files = [IO.File]::ReadAllLines((Join-Path $Path 'release-files.txt'))
    $allowed = [Collections.Generic.HashSet[string]]::new($files, [StringComparer]::OrdinalIgnoreCase)
    [void]$allowed.Add('.bp-previous')
    $todo = [Collections.Generic.Stack[IO.DirectoryInfo]]::new()
    $todo.Push([IO.DirectoryInfo]::new($Path))
    while ($todo.Count) {
        foreach ($entry in $todo.Pop().GetFileSystemInfos()) {
            if ($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
            $relative = $entry.FullName.Substring($Path.Length + 1).Replace('\','/')
            if ($entry -is [IO.DirectoryInfo]) {
                if ($entry.Name -in 'output','character-cache','.c','.bp-updates') { return $false }
                if ($entry.Name -ne '__pycache__' -and !($files -like "$([System.Management.Automation.WildcardPattern]::Escape($relative))/*")) { return $false }
                $todo.Push($entry)
            } elseif (!$allowed.Contains($relative) -and $relative -notmatch '(^|/)__pycache__/[^/]+\.pyc$') {
                return $false
            }
        }
    }
    return $true
}

function Get-StudioRollback([string]$Root, [string]$Current, [switch]$Clean) {
    $dir = Join-Path $Root '.bp-updates'
    if ($Root -eq $Current -or ![IO.Directory]::Exists($dir) -or
        ([IO.File]::GetAttributes($dir) -band [IO.FileAttributes]::ReparsePoint)) { return }
    $lock = $null
    try {
        if ($Clean) { $lock = [IO.File]::Open((Join-Path $dir 'install.lock'), 'OpenOrCreate', 'ReadWrite', 'None') }
        if ((Get-ActiveStudioDirectory $Root) -ne $Current) { return }
        $history = @(Get-StudioHistory $Root $Current | Sort-Object Key -Descending)
        $previous = $history | Where-Object Eligible | Select-Object -First 1
        if ($Clean -and $previous) {
            foreach ($old in $history) {
                if ($old.Path -eq $Root -or $old.Path -eq $previous.Path) { continue }
                try {
                    # Every running launcher holds a shared read handle until exit.
                    $probe = [IO.File]::Open((Join-Path $old.Path 'VERSION'), 'Open', 'Read', 'None')
                    $probe.Dispose()
                    if (Test-StudioCleanTree $old.Path) { [IO.Directory]::Delete($old.Path, $true) }
                } catch { Write-Verbose $_ }
            }
        }
        return $previous
    } finally { if ($lock) { $lock.Dispose() } }
}

function Restore-StudioVersion([string]$Root, [string]$Current, $Expected) {
    $dir = Join-Path $Root '.bp-updates'
    $lock = [IO.File]::Open((Join-Path $dir 'install.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    try {
        $previous = Get-StudioRollback $Root $Current
        if (!$previous -or $previous.Id -cne $Expected.Id -or $previous.Tag -cne $Expected.Tag) {
            throw '版本已变更或上一版不完整，请重新打开工具。'
        }
        Set-StudioPointer $dir $previous.Id
    } finally { $lock.Dispose() }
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
    $stage = $null
    $committed = $false
    $lock = $null
    try {
        $lock = [IO.File]::Open((Join-Path $dir 'install.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
        $current = Get-ActiveStudioDirectory $Root
        $currentKey = Get-StudioVersionKey ([IO.File]::ReadAllText((Join-Path $current 'VERSION')).Trim())
        if (!$currentKey -or [string]::CompareOrdinal($key, $currentKey) -le 0) {
            throw '当前安装已有相同或更新的版本，请重新打开工具。'
        }
        do {
            $longId = [Guid]::NewGuid().ToString('N')
            $id = $longId.Substring(0, 10)
            $candidate = Join-Path $dir $id
        } while (Test-Path -LiteralPath $candidate)
        [void][IO.Directory]::CreateDirectory($candidate)
        $stage = $candidate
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
        # Validate the application scripts and layouts before switching versions.
        foreach ($file in $manifest) {
            if ($file -notmatch '^(ui/)?[^/]+\.(ps1|xaml)$') { continue }
            $path = Join-Path $stage $file
            if ($file.EndsWith('.xaml', [StringComparison]::OrdinalIgnoreCase)) {
                [void]([xml][IO.File]::ReadAllText($path))
                continue
            }
            $errors = $null
            [void][System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$null, [ref]$errors)
            if ($errors.Count) { throw "更新包脚本无效：$file" }
        }
        $previous = if ($current -eq $Root) { 'base' } else { Split-Path -Leaf $current }
        [IO.File]::WriteAllText((Join-Path $stage '.bp-previous'), $previous)
        # Adapt the bootstrap only after verifying the complete package.
        if ((Get-StudioIdLength $Root) -eq 32) {
            $longStage = Join-Path $dir $longId
            [IO.Directory]::Move($stage, $longStage)
            $stage = $longStage
            $id = $longId
        }
        Set-StudioPointer $dir $id
        $committed = $true
    } finally {
        try {
            if (!$committed -and $stage -and [IO.Directory]::Exists($stage)) { [IO.Directory]::Delete($stage, $true) }
        } finally { if ($lock) { $lock.Dispose() } }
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
