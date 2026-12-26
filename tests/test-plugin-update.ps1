# Offline update regression tests for Windows PowerShell 5.1.
$ErrorActionPreference = 'Stop'
$source = Split-Path -Parent $PSScriptRoot
$original = $env:BP_STUDIO_HOME
$temp = Join-Path ([IO.Path]::GetTempPath()) ("BP update " + [guid]::NewGuid().ToString('N'))
function Assert($condition,$message) { if (!$condition) { throw $message } }
function Must-Fail($action) {
    try { & $action } catch { return }
    throw "Unexpected success: $action"
}
function Tr($id) { return $id }
function Row($number) {
    @{tag_name="v$number"; prerelease=$number.Contains('-'); body='Release notes'; assets=@(@{
        name="BP-L4D2-Studio-$number-trial.zip"; digest='sha256:' + ('a' * 64); state='uploaded'; size=123
    })}
}
try {
    $env:BP_STUDIO_HOME = $temp
    . "$source\studio-update.ps1"
    . "$source\ui\studio-plugins.ps1"
    $releases = @((Row '1.0.0-rc.3'),(Row '1.0.0-rc.11'),(Row '1.0.0-rc.5'),(Row '1.0.0'))
    $releases[-1].draft = $true
    $r = Select-PluginRelease $releases l4d2 '1.0.0-rc.1'
    Assert ($r.Version -eq '1.0.0-rc.11' -and $r.Notes -eq 'Release notes') 'RC ordering or notes'
    Assert (!(Select-PluginRelease $releases l4d2 '1.0.0-rc.11')) 'offered a downgrade'
    Assert (!(Select-PluginRelease $releases l4d2 '0.9.0')) 'stable promoted to RC'
    $releases[-1].draft = $false
    Assert ((Select-PluginRelease $releases l4d2 '1.0.0-rc.11').Version -eq '1.0.0') 'stable promotion'
    $releases[-1].assets[0].digest = ''
    Must-Fail { Select-PluginRelease $releases l4d2 '1.0.0-rc.11' }
    $releases[-1].assets[0].name = 'Other.zip'
    Assert (!(Select-PluginRelease $releases l4d2 '1.0.0-rc.11')) 'wrong asset'

    $plugin = Get-StudioPlugins | Where-Object { $_.id -eq 'l4d2' }
    Set-PluginInstalled $plugin $true
    $root = Join-Path $pluginHome 'l4d2'
    $file = Join-Path $root '.installed.json'
    $receipt = Get-PluginReceipt $plugin
    $receipt.version = '0.0.1-rc.1'
    [IO.File]::WriteAllText($file,($receipt | ConvertTo-Json -Depth 4))
    $before = Get-PluginHash $file
    [IO.File]::WriteAllText("$root\paths.local.json",'keep')
    [void][IO.Directory]::CreateDirectory("$root\output")
    [IO.File]::WriteAllText("$root\output\keep.vpk",'output')
    Assert ((Get-PluginState $plugin) -eq 'PluginInstalled') 'older version disabled'
    # Reconstruct a standalone ZIP without the model handoff.
    $zip = Join-Path $temp 'download.zip'
    Copy-Item -LiteralPath "$pluginPackages\l4d2.zip" -Destination $zip
    $archive = [IO.Compression.ZipFile]::Open($zip,'Update')
    try {
        $text = [IO.File]::ReadAllText("$root\studio.ps1")
        $hook = [IO.File]::ReadAllText("$pluginPackages\l4d2-hook.ps1")
        $archive.GetEntry('studio.ps1').Delete()
        $writer = [IO.StreamWriter]::new($archive.CreateEntry('studio.ps1').Open(),[Text.Encoding]::UTF8)
        try { $writer.Write($text.Replace($hook,'')) } finally { $writer.Dispose() }
    } finally { $archive.Dispose() }
    $row = Row $plugin.version
    $row.assets[0].size = (Get-Item -LiteralPath $zip).Length
    $row.assets[0].digest = 'sha256:' + (Get-PluginHash $zip)
    $release = Select-PluginRelease @($row) l4d2 $receipt.version
    $copy = Join-Path $temp 'copy.zip'
    [IO.File]::WriteAllBytes($copy,[byte[]]::new($release.Size))
    Must-Fail { Install-PluginRelease $plugin $release $copy }
    Assert ((Get-PluginHash $file) -eq $before) 'bad digest changed install'
    $real = $release.Version
    $release.Version = '8.0.0'
    Copy-Item -LiteralPath $zip -Destination $copy -Force
    Must-Fail { Install-PluginRelease $plugin $release $copy }
    Assert ((Get-PluginHash $file) -eq $before) 'version mismatch changed install'
    $release.Version = $real
    Copy-Item -LiteralPath $zip -Destination $copy -Force
    $lease = [IO.File]::Open("$root\studio.xaml",'Open','Read','Read')
    try { Must-Fail { Install-PluginRelease $plugin $release $copy } } finally { $lease.Dispose() }
    Assert ((Get-PluginHash $file) -eq $before -and (Get-PluginState $plugin) -eq 'PluginInstalled') 'rollback'
    Install-PluginRelease $plugin $release $zip
    $updated = Get-PluginReceipt $plugin
    Assert ($updated.version -eq $real -and $updated.upstream) 'update failed'
    Assert ([IO.File]::ReadAllText("$root\studio.ps1").Contains($hook)) 'handoff not restored'
    Must-Fail { Install-PluginRelease $plugin $release $copy }
    [IO.File]::Delete("$root\src\build.py")
    Set-PluginInstalled $plugin $true
    Assert ((Get-PluginState $plugin) -eq 'PluginInstalled' -and (Get-PluginReceipt $plugin).upstream) 'offline repair'
    Assert ([IO.File]::ReadAllText("$root\paths.local.json") -eq 'keep') 'lost configuration'
    Assert ([IO.File]::ReadAllText("$root\output\keep.vpk") -eq 'output') 'lost output'
    Set-PluginInstalled $plugin $false
    Assert (![IO.File]::Exists((Get-PluginCache $updated))) 'left cached archive on uninstall'
    Write-Host 'PASS plugin versions, digest, compatibility, rollback, handoff, offline repair, data retention'
} finally {
    $env:BP_STUDIO_HOME = $original
    if ([IO.Directory]::Exists($temp)) { [IO.Directory]::Delete($temp,$true) }
}
