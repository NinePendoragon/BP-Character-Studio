# Run under Windows PowerShell 5.1. Never install in the user's portable home.
$ErrorActionPreference = 'Stop'
$source = Split-Path -Parent $PSScriptRoot
$original = $env:BP_STUDIO_HOME
$temp = Join-Path ([IO.Path]::GetTempPath()) ("BP plugins [1] " + [guid]::NewGuid().ToString('N'))
function Assert($condition, $message) { if (!$condition) { throw $message } }
function Must-Fail($action) {
    try { & $action } catch { return }
    throw "Unexpected success: $action"
}
function Tr($id) { return $id }
try {
    $env:BP_STUDIO_HOME = $temp
    . "$source\ui\studio-plugins.ps1"
    $plugin = Get-StudioPlugins | Where-Object { $_.id -eq 'l4d2' }
    Assert ($plugin -and (Get-PluginState $plugin) -eq 'PluginAbsent') 'not opt-in'
    Assert (![IO.Directory]::Exists($pluginHome)) 'wrote on discovery'
    $root = Join-Path $pluginHome 'l4d2'
    foreach ($unsafe in '..','src/../bad','x/CON.txt','x:abc','/main','a\b','name.','trailing ') {
        Must-Fail { Get-PluginPath $root $unsafe }
    }
    $catalog = $pluginPackages
    $pluginPackages = Join-Path $temp 'fixture'
    [void][IO.Directory]::CreateDirectory($pluginPackages)
    [IO.File]::WriteAllText("$pluginPackages\l4d2.zip", 'broken')
    Must-Fail { Set-PluginInstalled $plugin $true }
    Assert (![IO.Directory]::Exists($root)) 'partial install'
    $pluginPackages = $catalog

    [void][IO.Directory]::CreateDirectory("$root\output")
    $sentinels = @("$root\output\keep.vpk","$root\paths.local.json","$root\notes.txt")
    foreach ($path in $sentinels) { [IO.File]::WriteAllText($path,'keep') }
    [IO.File]::WriteAllText("$root\studio.ps1",'private')
    Must-Fail { Set-PluginInstalled $plugin $true }
    Assert ([IO.File]::ReadAllText("$root\studio.ps1") -eq 'private') 'clobbered unowned script'
    [IO.File]::Delete("$root\studio.ps1")
    Set-PluginInstalled $plugin $true
    Assert ((Get-PluginState $plugin) -eq 'PluginInstalled') 'install failed'
    # A second catalogue item can be selected independently and removed
    # without disturbing the first installation.
    $other = Get-StudioPlugins | Where-Object { $_.id -eq 'l4d2' }
    $other.id = 'sample'
    $pluginPackages = Join-Path $temp 'fixture'
    Copy-Item -LiteralPath "$catalog\l4d2.zip" -Destination "$pluginPackages\sample.zip"
    Set-PluginInstalled $other $true
    Assert ((Get-PluginState $other) -eq 'PluginInstalled') 'second plugin'
    Set-PluginInstalled $other $false
    Assert ((Get-PluginState $other) -eq 'PluginAbsent') 'second plugin removal'
    Assert ((Get-PluginState $plugin) -eq 'PluginInstalled') 'unrelated installation affected'
    $pluginPackages = $catalog
    $lease = Enter-PluginLock $plugin
    try { Must-Fail { Set-PluginInstalled $plugin $false } } finally { $lease.Dispose() }

    # Hold a non-entry file open. Previously moved files must roll back.
    $lease = [IO.File]::Open("$root\studio.xaml",'Open','Read','Read')
    try { Must-Fail { Set-PluginInstalled $plugin $false } } finally { $lease.Dispose() }
    Assert ((Get-PluginState $plugin) -eq 'PluginInstalled') 'rollback failed'
    [IO.File]::WriteAllText("$root\studio.ps1",'edited')
    [IO.File]::Delete("$root\src\bake.py")
    Assert ((Get-PluginState $plugin) -eq 'PluginRepair') 'damage undetected'
    Must-Fail { Start-StudioPlugin $plugin '' '' }
    $backup = Set-PluginInstalled $plugin $true
    Assert ([IO.File]::ReadAllText("$backup\studio.ps1") -eq 'edited') 'edits lost'
    Assert ((Get-PluginState $plugin) -eq 'PluginInstalled') 'repair failed'

    $receipt = "$root\.installed.json"
    $older = Get-PluginReceipt $plugin
    $older.sha256 = '0' * 64
    [IO.File]::WriteAllText($receipt, ($older | ConvertTo-Json -Depth 4))
    Assert ((Get-PluginState $plugin) -eq 'PluginRepair') 'receipt mismatch undetected'
    Set-PluginInstalled $plugin $true
    [IO.File]::WriteAllText($receipt, '{')
    Assert ((Get-PluginState $plugin) -eq 'PluginRepair') 'bad receipt undetected'
    Set-PluginInstalled $plugin $true
    Set-PluginInstalled $plugin $false
    Assert ((Get-PluginState $plugin) -eq 'PluginAbsent') 'uninstall failed'
    foreach ($name in $plugin.files.PSObject.Properties.Name) {
        Assert (![IO.File]::Exists((Join-Path $root $name))) "left behind $name"
    }
    foreach ($path in $sentinels) { Assert ([IO.File]::ReadAllText($path) -eq 'keep') "changed $path" }

    # Exercise the adapter without downloading or redistributing the upstream package.
    $face = Get-StudioPlugins | Where-Object { $_.id -eq 'bpface' }
    Set-PluginInstalled $face $true
    $adapter = Join-Path $pluginHome 'bpface'
    $compiled = Join-Path $temp 'Rebuilt.exe'
    & "$env:SystemRoot\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /codepage:65001 /optimize /target:winexe "/out:$compiled" "$adapter\Studio.cs"
    Assert ($LASTEXITCODE -eq 0) 'face adapter failed to compile'
    $fixture = @'
BPExpressionStudio09
BPExpressionStudio09
static D Selected()
using(new EditorGUI.DisabledScope(!mesh
var regions=new Regions(m);
public Regions(Mesh m)
v=m.vertices;count=v.Length;
if(original.isLoaded)SceneManager.SetActiveScene(original);
'@
    # Keep this script ASCII for Windows PowerShell 5.1 without a BOM.
    $menu = -join ([char[]](0x9762,0x6355,0x5de5,0x4f5c,0x53f0)) + ' v0.2.2'
    $fixture = "$fixture`n$menu`n$menu`n$menu"
    $expected = $null
    foreach ($binary in $compiled, (Join-Path $adapter $face.entry)) {
        $assembly = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes($binary))
        $method = $assembly.GetType('Studio', $true).GetMethod('Adapt', [Reflection.BindingFlags]'Static,NonPublic')
        $result = $method.Invoke($null, @($fixture))
        foreach ($token in 'BPStudioFaceTracking', 'bool optIn;', '!optIn || !mesh', 'Must(!write || optIn',
                            'new Regions(m,1.4355f-z)', 'float shiftZ', 'v[i].z+=shiftZ',
                            'EditorSceneManager.CloseScene(original,true)') {
            Assert ($result.Contains($token)) "missing face adapter change: $token"
        }
        if ($expected) { Assert ($expected -ceq $result) 'packaged adapter differs from source' }
        $expected = $result
        foreach ($anchor in 'static D Selected()', 'var regions=new Regions(m);', 'BPExpressionStudio09', $menu) {
            $missing = $fixture.Replace($anchor, '')
            $duplicate = "$fixture`n$anchor"
            Must-Fail { $method.Invoke($null, @($missing)) }
            Must-Fail { $method.Invoke($null, @($duplicate)) }
        }
        Must-Fail { $method.Invoke($null, @($result)) }
    }
    Set-PluginInstalled $face $false
    Write-Host 'PASS face adapter compilation and offline patch comparison'
    Write-Host 'PASS plugin lifecycle, validation, conflicts, locks, recovery and data retention'
} finally {
    $env:BP_STUDIO_HOME = $original
    if ([IO.Directory]::Exists($temp)) { [IO.Directory]::Delete($temp,$true) }
}
