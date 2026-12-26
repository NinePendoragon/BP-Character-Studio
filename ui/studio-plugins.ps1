# Built-in catalogue lives with the active exporter version. Installed files and
# user data belong to the portable home, which survives updates and rollbacks.
. (Join-Path $PSScriptRoot 'studio-plugin-update.ps1')
$pluginPackages = Join-Path (Split-Path -Parent $PSScriptRoot) 'plugin-packages'
$pluginHome = Join-Path $env:BP_STUDIO_HOME 'plugins'

function Assert-PluginPath([string]$path) {
    if ((Test-Path -LiteralPath $path) -and
        ([IO.File]::GetAttributes($path) -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Linked plugin path: $path"
    }
}

function Get-PluginPath([string]$root, [string]$name) {
    foreach ($part in $name.Split('/')) {
        if ($part -notmatch '^[a-z0-9_][a-z0-9_. -]*$' -or
            $part -match '[. ]$|^(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(\.|$)') {
            throw "Invalid plugin path: $name"
        }
        $root = Join-Path $root $part
        Assert-PluginPath $root
    }
    return $root
}

function Get-StudioPlugins {
    if (![IO.Directory]::Exists($pluginPackages)) { return }
    foreach ($file in Get-ChildItem -LiteralPath $pluginPackages -File -Filter '*.json') {
        $plugin = [IO.File]::ReadAllText($file.FullName) | ConvertFrom-Json
        if ($file.BaseName -cne $plugin.id -or $plugin.id -cnotmatch '^[a-z][a-z0-9-]*$' -or
            $plugin.sha256 -notmatch '^[a-f0-9]{64}$' -or $plugin.entry -notmatch '^[a-z0-9_-]+\.exe$' -or
            !$plugin.files.PSObject.Properties[$plugin.entry]) { throw "Invalid plugin: $file" }
        $plugin
    }
}

function Get-PluginHash([string]$path) {
    if (![IO.File]::Exists($path)) { return '' }
    return (Get-FileHash -LiteralPath $path -Algorithm SHA256 -ErrorAction Stop).Hash
}

function Get-PluginReceipt($plugin) {
    Assert-PluginPath $pluginHome
    $root = Get-PluginPath $pluginHome $plugin.id
    $receipt = Join-Path $root '.installed.json'
    Assert-PluginPath $receipt
    if ([IO.File]::Exists($receipt)) {
        try { $old = [IO.File]::ReadAllText($receipt) | ConvertFrom-Json -ErrorAction Stop }
        catch { $old = $null }
        if ($old.id -cne $plugin.id -or !$old.files) {
            # A broken receipt can only claim current package files. Any edits
            # to these files are backed up during repair or removal.
            return [pscustomobject]@{ broken=$true; files=$plugin.files }
        }
        return $old
    }
}

function Get-PluginState($plugin) {
    $old = Get-PluginReceipt $plugin
    if (!$old) { return 'PluginAbsent' }
    if ($old.broken) { return 'PluginRepair' }
    # A newer bundle or online release is an offer, not a launch requirement.
    if ($old.version -ne $plugin.version -or $old.upstream) {
        if ($old.entry -cne $plugin.entry -or !$old.files.PSObject.Properties[$plugin.entry] -or
            $old.sha256 -notmatch '^[0-9a-f]{64}$') { return 'PluginRepair' }
        $plugin = $old
    } elseif ($old.sha256 -ne $plugin.sha256) { return 'PluginRepair' }
    $root = Join-Path $pluginHome $plugin.id
    foreach ($file in $plugin.files.PSObject.Properties) {
        if ((Get-PluginHash (Get-PluginPath $root $file.Name)) -ne $file.Value) { return 'PluginRepair' }
    }
    return 'PluginInstalled'
}

function Expand-PluginPackage($plugin, $stage) {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = if ($plugin.upstream) { Get-PluginCache $plugin } else { Join-Path $pluginPackages ($plugin.id + '.zip') }
    if ((Get-PluginHash $zip) -ne $plugin.sha256) { throw (Tr 'PluginBadPackage') }
    $archive = [IO.Compression.ZipFile]::OpenRead($zip)
    try {
        if ($plugin.upstream) {
            if ($plugin.id -ceq 'chillbp') {
                Expand-ChillBPRelease $plugin $archive $stage
            } else {
                Expand-WorkshopRelease $plugin $archive $stage
            }
        } else {
            $files = @($plugin.files.PSObject.Properties)
            if ($archive.Entries.Count -ne $files.Count) { throw (Tr 'PluginBadPackage') }
            # Only extract explicitly listed files. Check each digest before committing.
            foreach ($file in $files) {
                $entry = $archive.GetEntry($file.Name)
                if (!$entry) { throw (Tr 'PluginBadPackage') }
                $path = Get-PluginPath $stage $file.Name
                [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($path))
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $path, $false)
                if ((Get-PluginHash $path) -ne $file.Value) { throw (Tr 'PluginBadPackage') }
            }
        }
        [IO.File]::WriteAllText((Join-Path $stage '.installed.json'), ($plugin | ConvertTo-Json -Depth 4))
    } finally { $archive.Dispose() }
}

function Enter-PluginLock($plugin) {
    Assert-PluginPath $pluginHome
    [void][IO.Directory]::CreateDirectory($pluginHome)
    $lock = Join-Path $pluginHome ('.lock-' + $plugin.id)
    Assert-PluginPath $lock
    try {
        return [IO.FileStream]::new($lock, 'OpenOrCreate', 'ReadWrite', 'None', 4096, 'DeleteOnClose')
    } catch [IO.IOException] { throw (Tr 'PluginBusy') }
}

function Set-PluginInstalled($plugin, [bool]$install) {
    $lock = Enter-PluginLock $plugin
    try {
        $old = Get-PluginReceipt $plugin
        if ($install -and $old.upstream) {
            if ($old.entry -cne $plugin.entry) { throw (Tr 'PluginIncompatible') }
            $plugin = $old
        }
        Write-PluginFiles $plugin $install
    } finally { $lock.Dispose() }
}

function Write-PluginFiles($plugin, [bool]$install) {
    $old = Get-PluginReceipt $plugin
    if (!$install -and !$old) { return }
    $root = Join-Path $pluginHome $plugin.id
    $exe = Get-PluginPath $root $plugin.entry
    if ([IO.File]::Exists($exe)) {
        try { [IO.File]::Open($exe, 'Open', 'ReadWrite', 'None').Dispose() }
        catch { throw (Tr 'PluginBusy') }
    }
    $stage = Join-Path $pluginHome ('.stage-' + [guid]::NewGuid().ToString('N'))
    $backup = Join-Path $stage '.old'
    $moved = [Collections.Generic.List[string]]::new()
    $created = [Collections.Generic.List[string]]::new()
    [void][IO.Directory]::CreateDirectory($stage)
    $clean = $true
    try {
        if ($install) {
            Expand-PluginPackage $plugin $stage
            foreach ($file in $plugin.files.PSObject.Properties) {
                $path = Get-PluginPath $root $file.Name
                if ((Test-Path -LiteralPath $path) -and !($old -and $old.files.PSObject.Properties[$file.Name])) {
                    throw ((Tr 'PluginConflict') -f $path)
                }
            }
        }
        # Keep paths.local.json, output, voice binaries and all other user files in place.
        $changed = @()
        $owned = @()
        if ($old) {
            foreach ($file in $old.files.PSObject.Properties) {
                $path = Get-PluginPath $root $file.Name
                if (![IO.File]::Exists($path)) { continue }
                if ((Get-PluginHash $path) -ne $file.Value) { $changed += $file.Name }
                $owned += $file.Name
            }
            $owned += '.installed.json'
        }
        $clean = $false
        try {
            foreach ($name in $owned) {
                $dest = Join-Path $backup $name
                [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
                [IO.File]::Move((Join-Path $root $name), $dest)
                $moved.Add($name)
            }
            if ($install) {
                foreach ($name in (@($plugin.files.PSObject.Properties.Name) + '.installed.json')) {
                    $dest = Join-Path $root $name
                    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
                    [IO.File]::Move((Join-Path $stage $name), $dest)
                    $created.Add($dest)
                }
            }
            if ($changed.Count) {
                $saved = Join-Path $root ('backup-' + [guid]::NewGuid().ToString('N'))
                foreach ($name in $changed) {
                    $dest = Join-Path $saved $name
                    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($dest))
                    [IO.File]::Copy((Join-Path $backup $name), $dest)
                }
                $saved
            }
        } catch {
            foreach ($path in $created) { [IO.File]::Delete($path) }
            foreach ($name in $moved) { [IO.File]::Move((Join-Path $backup $name), (Join-Path $root $name)) }
            $clean = $true
            throw
        }
        $clean = $true
        if ($old.upstream -and (!$install -or $plugin.sha256 -ne $old.sha256)) {
            try { [IO.File]::Delete((Get-PluginCache $old)) } catch { Write-Verbose $_ }
        }
    } finally {
        if ($clean) { [IO.Directory]::Delete($stage, $true) }
    }
}

function Start-StudioPlugin($plugin, [string]$model, [string]$blender) {
    $lock = Enter-PluginLock $plugin
    try {
        if ((Get-PluginState $plugin) -ne 'PluginInstalled') { throw (Tr 'PluginNeedsRepair') }
        $info = New-Object Diagnostics.ProcessStartInfo
        $info.WorkingDirectory = Join-Path $pluginHome $plugin.id
        $info.FileName = Join-Path $info.WorkingDirectory $plugin.entry
        $info.UseShellExecute = $false
        $info.EnvironmentVariables.Remove('BP_CHARACTER_KEY')
        $info.EnvironmentVariables.Remove('BP_SAVE')
        $info.EnvironmentVariables['BP_PLUGIN_BLEND'] = ''
        if ($plugin.id -eq 'chillbp') {
            # The standalone launcher accepts drag and drop, not a model argument.
            $info.EnvironmentVariables.Remove('BP_PLUGIN_BLEND')
            $info.EnvironmentVariables.Remove('BP_PLUGIN_BLENDER')
            return [Diagnostics.Process]::Start($info)
        }
        if ($model -and [IO.Path]::GetExtension($model) -eq '.blend' -and [IO.File]::Exists($model)) {
            $info.EnvironmentVariables['BP_PLUGIN_BLEND'] = [IO.Path]::GetFullPath($model)
        }
        $info.EnvironmentVariables['BP_PLUGIN_BLENDER'] = $blender
        [Diagnostics.Process]::Start($info)
    } finally { $lock.Dispose() }
}
