# Windows PowerShell 5.1. Test in a temporary home, without running a launcher.
param([string]$Archive)
$ErrorActionPreference = 'Stop'
$source = Split-Path -Parent $PSScriptRoot
$original = $env:BP_STUDIO_HOME
$temp = Join-Path ([IO.Path]::GetTempPath()) ('BP Chill [test] ' + [guid]::NewGuid().ToString('N'))
function Assert($condition,$message) { if (!$condition) { throw $message } }
function Must-Fail($action) {
    try { & $action } catch { return }
    throw "Unexpected success: $action"
}
function Tr($id) { return $id }
function Fixture($version, $extra=$false) {
    $path = Join-Path $temp ([guid]::NewGuid().ToString('N') + '.zip')
    $archive = [IO.Compression.ZipFile]::Open($path,'Create')
    try {
        $names = @('ChillBP-Launcher.exe','README.md')
        if ($extra) { $names += '../Models/keep.cbp' }
        foreach ($name in $names) {
            $writer = New-Object IO.StreamWriter($archive.CreateEntry("ChillBP-Public-$version/$name").Open())
            try { $writer.Write("fixture $version $name") } finally { $writer.Dispose() }
        }
    } finally { $archive.Dispose() }
    return $path
}
try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $env:BP_STUDIO_HOME = $temp
    . "$source\studio-update.ps1"
    . "$source\ui\studio-plugins.ps1"
    $plugin = Get-StudioPlugins | Where-Object id -eq 'chillbp'
    $offer = Get-PluginInstallDownload $plugin
    Assert ($offer.Name -ceq "ChillBP-Launcher-v$($plugin.version)-win-x64.zip") 'wrong pinned asset'
    Assert ((Get-PluginState $plugin) -eq 'PluginAbsent' -and ![IO.Directory]::Exists($pluginHome)) 'must be opt-in'
    $root = Join-Path $pluginHome 'chillbp'
    [void][IO.Directory]::CreateDirectory("$root\Models")
    $sentinels = @("$root\Models\keep.cbp","$root\paths.local.txt","$root\LastImport.log")
    foreach ($path in $sentinels) { [IO.File]::WriteAllText($path,'keep') }
    $bad = Fixture $plugin.version $true
    Must-Fail { Install-PluginRelease $plugin $offer $bad }
    if ($Archive) {
        $zip = Join-Path $temp 'actual.zip'
        [IO.File]::Copy($Archive,$zip)
    } else {
        $zip = Fixture $plugin.version
        $plugin.size = (Get-Item -LiteralPath $zip).Length
        $plugin.sha256 = Get-PluginHash $zip
        foreach ($file in $plugin.files.PSObject.Properties) {
            $probe = "$temp\probe"
            [IO.File]::WriteAllText($probe,"fixture $($plugin.version) $($file.Name)")
            $file.Value = Get-PluginHash $probe
        }
        $offer = Get-PluginInstallDownload $plugin
    }
    Install-PluginRelease $plugin $offer $zip
    Assert ((Get-PluginState $plugin) -eq 'PluginInstalled') 'first install'
    Assert (!(Get-PluginInstallDownload $plugin)) 'ignored verified cache'
    $exe = Join-Path $root $plugin.entry
    [IO.File]::Delete($exe)
    Set-PluginInstalled $plugin $true
    Assert ((Get-PluginState $plugin) -eq 'PluginInstalled') 'offline repair'
    $asset = @{name='ChillBP-Launcher-v1.2.3-win-x64.zip';state='uploaded';digest='sha256:' + (Get-PluginHash $bad);size=(Get-Item -LiteralPath $bad).Length}
    $row = @{tag_name='v1.2.3';assets=@($asset);prerelease=$true}
    Assert (!(Select-PluginRelease @($row) chillbp $plugin.version)) 'promoted preview'
    $row.prerelease=$false
    $upgrade=Select-PluginRelease @($row) chillbp $plugin.version
    Must-Fail { Install-PluginRelease $plugin $upgrade $bad }
    Assert ((Get-PluginState $plugin) -eq 'PluginInstalled') 'unsafe archive changed install'
    $zip=Fixture '1.2.3'
    $asset.size=(Get-Item -LiteralPath $zip).Length
    $asset.digest='sha256:' + (Get-PluginHash $zip)
    $upgrade=Select-PluginRelease @($row) chillbp $plugin.version
    Install-PluginRelease $plugin $upgrade $zip
    $receipt=Get-PluginReceipt $plugin
    Assert ($receipt.version -eq '1.2.3') 'update failed'
    [IO.File]::Delete((Get-PluginCache $receipt))
    [IO.File]::Delete($exe)
    $repair=Get-PluginInstallDownload $plugin
    Assert ($repair.Version -eq '1.2.3') 'would downgrade on repair'
    Install-PluginRelease $plugin $repair (Fixture '1.2.3')
    Assert ((Get-PluginState $plugin) -eq 'PluginInstalled') 'online repair failed'
    Set-PluginInstalled $plugin $false
    Assert ((Get-PluginState $plugin) -eq 'PluginAbsent' -and ![IO.File]::Exists($exe)) 'uninstall'
    foreach ($path in $sentinels) { Assert ([IO.File]::ReadAllText($path) -eq 'keep') 'user data changed' }
    'PASS ChillBP install / repair / update / uninstall'
} finally {
    $env:BP_STUDIO_HOME=$original
    if ([IO.Directory]::Exists($temp)) { [IO.Directory]::Delete($temp,$true) }
}
