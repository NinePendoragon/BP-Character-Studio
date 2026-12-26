# Release sources are part of Studio, never supplied by a downloaded manifest.
$pluginFeeds = @{
    l4d2 = 'NinePendoragon/BP-L4D2-Studio'
    chillbp = 'XIAOYAO7412/ChillBP-Launcher'
}

function Select-PluginRelease($rows, [string]$id, [string]$version) {
    $best = Get-StudioVersionKey "v$version"
    if (!$best -or !$pluginFeeds[$id]) { throw 'Invalid installed plugin or version' }
    $candidate = $null
    foreach ($row in $rows) {
        $tag = [string]$row.tag_name
        $key = Get-StudioVersionKey $tag
        if (!$key -or $row.draft -or [string]::CompareOrdinal($key, $best) -le 0) { continue }
        if (!$version.Contains('-') -and ($row.prerelease -or $tag.Contains('-'))) { continue }
        $number = $tag.Substring(1)
        $product = $pluginFeeds[$id].Split('/')[1]
        $names = if ($id -eq 'chillbp') { "ChillBP-Launcher-$tag-win-x64.zip" }
                 else { "$product-$number.zip","$product-$number-trial.zip" }
        $asset = $row.assets | Where-Object {
            $_.state -eq 'uploaded' -and $_.name -cin $names
        } | Select-Object -First 1
        if (!$asset) { continue }
        if ($asset.digest -notmatch '^sha256:([a-f0-9]{64})$' -or [long]$asset.size -gt 32MB -or [long]$asset.size -le 0) {
            throw "Invalid release digest or size ($tag)"
        }
        $candidate = [pscustomobject]@{
            Id=$id; Version=$number; Bundled=$false; Name=$asset.name; Hash=$Matches[1]; Size=[long]$asset.size
            Notes=([string]$row.body).Trim()
        }
        $best = $key
    }
    return $candidate
}

function Find-PluginRelease([string]$id, [string]$version) {
    $ProgressPreference = 'SilentlyContinue'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $repo = $pluginFeeds[$id]
    if (!$repo) { return }
    $all = [Collections.Generic.List[object]]::new()
    for ($page=1; ; $page++) {
        $uri = "https://api.github.com/repos/$repo/releases?per_page=100&page=$page"
        $rows = Invoke-RestMethod -Uri $uri -Headers @{Accept='application/vnd.github+json'} -UserAgent 'BP-Character-Studio' -TimeoutSec 25 -ErrorAction Stop
        foreach ($row in $rows) { $all.Add($row) }
        if ($rows.Count -lt 100) { break }
    }
    Select-PluginRelease $all $id $version
}

function Save-PluginDownload($release, [string]$path) {
    $ProgressPreference = 'SilentlyContinue'
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $repo = $pluginFeeds[$release.Id]
    $uri = "https://github.com/$repo/releases/download/v$($release.Version)/$($release.Name)"
    Invoke-WebRequest -UseBasicParsing -Uri $uri -OutFile $path -TimeoutSec 90 -UserAgent 'BP-Character-Studio' -ErrorAction Stop
}

function Get-PluginCache($plugin) {
    if ($plugin.sha256 -notmatch '^[0-9a-f]{64}$') { throw (Tr 'PluginBadPackage') }
    $dir = Join-Path $pluginHome '.packages'
    Assert-PluginPath $dir
    return Get-PluginPath $dir "$($plugin.sha256).zip"
}

# The first install uses the reviewed release, even when GitHub API access is limited.
# Repair an updated copy from its own verified cache or the exact same release.
function Get-PluginInstallDownload($plugin) {
    if ($plugin.id -cne 'chillbp') { return }
    $installed = Get-PluginReceipt $plugin
    $source = if ($installed.upstream -and $installed.version -ne $plugin.version) { $installed } else { $plugin }
    if (!(Get-StudioVersionKey "v$($source.version)") -or $source.size -le 0 -or $source.size -gt 32MB) {
        throw (Tr 'PluginIncompatible')
    }
    if ((Get-PluginHash (Get-PluginCache $source)) -eq $source.sha256) { return }
    return [pscustomobject]@{
        Id=$plugin.id; Version=$source.version; Name="ChillBP-Launcher-v$($source.version)-win-x64.zip"
        Size=$source.size; Hash=$source.sha256; Install=$true; Bundled=$false
    }
}

function Expand-ChillBPRelease($plugin, $archive, $stage) {
    if ($archive.Entries.Count -ne 2 -or $plugin.entry -cne 'ChillBP-Launcher.exe') {
        throw (Tr 'PluginIncompatible')
    }
    $files = [ordered]@{}
    foreach ($name in $plugin.entry,'README.md') {
        $item = $archive.GetEntry("ChillBP-Public-$($plugin.version)/$name")
        if (!$item -or $item.Length -lt 1 -or $item.Length -gt 32MB) { throw (Tr 'PluginIncompatible') }
        $path = Get-PluginPath $stage $name
        [IO.Compression.ZipFileExtensions]::ExtractToFile($item,$path,$false)
        $files[$name] = Get-PluginHash $path
        if ($plugin.files -and $plugin.files.PSObject.Properties[$name].Value -ne $files[$name]) {
            throw (Tr 'PluginBadPackage')
        }
    }
    $plugin.files = [pscustomobject]$files
}

function Install-PluginRelease($plugin, $release, [string]$download) {
    $lock = Enter-PluginLock $plugin
    try {
        $old = Get-PluginReceipt $plugin
        $current = Get-StudioVersionKey "v$($old.version)"
        $target = Get-StudioVersionKey "v$($release.Version)"
        if ($release.Install) {
            $expected = Get-PluginInstallDownload $plugin
            if (!$expected -or $expected.Id -cne $release.Id -or $expected.Version -cne $release.Version -or
                $expected.Hash -ne $release.Hash -or $expected.Size -ne $release.Size -or $release.Bundled -or
                (Get-PluginState $plugin) -eq 'PluginInstalled') { throw (Tr 'PluginStale') }
        } elseif (!$current -or !$target -or $plugin.id -cne $release.Id -or [string]::CompareOrdinal($target,$current) -le 0) {
            throw (Tr 'PluginStale')
        }
        if ($release.Bundled) {
            if ($plugin.version -cne $release.Version) { throw (Tr 'PluginStale') }
            Write-PluginFiles $plugin $true
            return
        }
        if (!$pluginFeeds[$plugin.id] -or (Get-Item -LiteralPath $download).Length -ne $release.Size -or
            (Get-PluginHash $download) -ne $release.Hash) { throw (Tr 'PluginBadPackage') }
        # Keep the verified source ZIP for offline repair, even across exporter updates.
        $next = [pscustomobject]@{
            id=$plugin.id; version=$release.Version; entry=$plugin.entry; sha256=$release.Hash
            upstream=$true; size=$release.Size; files=$null
        }
        if ($release.Install) {
            $next.files = if ($release.Version -eq $plugin.version) { $plugin.files } else { $old.files }
        }
        $cache = Get-PluginCache $next
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($cache))
        if ((Get-PluginHash $cache) -ne $release.Hash) {
            [IO.File]::Delete($cache)
            [IO.File]::Move($download,$cache)
        }
        try { Write-PluginFiles $next $true }
        catch {
            if ($old.sha256 -ne $next.sha256) { [IO.File]::Delete($cache) }
            throw
        }
    } finally { $lock.Dispose() }
}

# The workshop publishes standalone releases. Adapt only the reviewed GUI entry
# point in a private staging directory; a changed contract aborts before swapping.
function Expand-WorkshopRelease($plugin, $archive, $stage) {
    $files = [ordered]@{}
    $size = 0L
    if ($plugin.id -ne 'l4d2' -or $archive.Entries.Count -gt 512) { throw (Tr 'PluginIncompatible') }
    foreach ($entry in $archive.Entries) {
        $name = $entry.FullName
        $size += $entry.Length
        if ($size -gt 96MB -or $files.Contains($name) -or
            $name -match '^(output|tools|work|voice/bin|voice/obj)/|^paths\.local\.json$') {
            throw (Tr 'PluginBadPackage')
        }
        $path = Get-PluginPath $stage $name
        [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($path))
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry,$path,$false)
        $files[$name] = $null
    }
    foreach ($name in $plugin.entry,'src/build.py','studio.ps1','studio.xaml','settings.ps1','settings.xaml','poses.xaml','env.cmd','LICENSE','NOTICE.txt','launcher/Studio.cs') {
        if (!$files.Contains($name)) { throw (Tr 'PluginIncompatible') }
    }
    $exe = [IO.File]::ReadAllBytes((Join-Path $stage $plugin.entry))
    if ($exe.Length -lt 64 -or [BitConverter]::ToUInt16($exe,0) -ne 0x5a4d) { throw (Tr 'PluginIncompatible') }
    $offset = [BitConverter]::ToUInt32($exe,60)
    if ($offset -gt $exe.Length-94 -or [BitConverter]::ToUInt32($exe,$offset) -ne 0x4550 -or
        [BitConverter]::ToUInt16($exe,$offset+92) -ne 2) { throw (Tr 'PluginIncompatible') }
    $build = [IO.File]::ReadAllText((Join-Path $stage 'src/build.py'))
    if ($build -cnotmatch '(?m)^VERSION\s*=\s*[''"]([^''"]+)[''"]\s*$' -or $Matches[1] -cne $plugin.version) { throw (Tr 'PluginIncompatible') }
    $script = Join-Path $stage 'studio.ps1'
    $source = [IO.File]::ReadAllText($script)
    $marker = '$RunButton.Add_Click({ Start-StudioBuild })'
    if ($source.IndexOf($marker) -lt 0 -or $source.IndexOf($marker) -ne $source.LastIndexOf($marker) -or
        !$source.Contains('function Select-Blend(')) { throw (Tr 'PluginIncompatible') }
    $hook = [IO.File]::ReadAllText((Join-Path $pluginPackages 'l4d2-hook.ps1'))
    [IO.File]::WriteAllText($script, $source.Replace($marker,$marker + [char]10 + $hook), [Text.Encoding]::UTF8)
    [IO.File]::AppendAllText((Join-Path $stage 'NOTICE.txt'), ([Environment]::NewLine +
        "BP Character Studio modified studio.ps1 on $(Get-Date -Format yyyy-MM-dd) for model and Blender path handoff. Upstream SHA-256 $($plugin.sha256)"))
    foreach ($name in @($files.Keys)) {
        $path = Join-Path $stage $name
        if ($name.EndsWith('.ps1')) {
            $errors = $null
            [void][System.Management.Automation.Language.Parser]::ParseFile($path,[ref]$null,[ref]$errors)
            if ($errors.Count) { throw (Tr 'PluginIncompatible') }
        }
        if ($name.EndsWith('.xaml')) { [void]([xml][IO.File]::ReadAllText($path)) }
        $files[$name] = Get-PluginHash $path
    }
    $plugin.files = [pscustomobject]$files
}
