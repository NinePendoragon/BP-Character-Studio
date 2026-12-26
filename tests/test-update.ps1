param([string]$BuiltLauncher)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'studio-update.ps1')
Add-Type -AssemblyName System.IO.Compression.FileSystem
function Assert($condition, $message) { if (!$condition) { throw $message } }
function Test-StudioLauncher($binary, $directory) {
    # Run beside an isolated stub, never open the real Studio or user files.
    [void][IO.Directory]::CreateDirectory($directory)
    $exe = Join-Path $directory 'BP-Character-Studio.exe'
    [IO.File]::Copy($binary, $exe)
    $probe = Join-Path $directory 'probe.txt'
    [IO.File]::WriteAllText((Join-Path $directory 'export-character.ps1'), @'
param([switch]$Gui)
if ($Gui) {
    [IO.File]::WriteAllText("$PSScriptRoot\result.tmp", $env:BP_SAVE)
    [IO.File]::Move("$PSScriptRoot\result.tmp", "$PSScriptRoot\probe.txt")
}
'@)
    $save = Join-Path $directory '角色 测试 [1].json'
    $proc = Start-Process -FilePath $exe -ArgumentList ('"' + $save + '"') -PassThru
    Assert ($proc.WaitForExit(15000) -and $proc.ExitCode -eq 0) 'launcher failed'
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    while (![IO.File]::Exists($probe) -and [DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 100
    }
    Assert ([IO.File]::Exists($probe) -and [IO.File]::ReadAllText($probe) -ceq $save) 'launcher arguments'
}
function Test-StudioCommands($source, $directory) {
    # Use only the entry scripts and a recording stub. Never start an actual export.
    [void][IO.Directory]::CreateDirectory($directory)
    Copy-Item -LiteralPath (Join-Path $source 'commands') -Destination $directory -Recurse
    Copy-Item -LiteralPath (Join-Path $source 'export-character.cmd') -Destination $directory
    [IO.File]::WriteAllText((Join-Path $directory 'export-character.ps1'), @'
param([switch]$Gui)
$mode = if ($Gui) { 'GUI' } else { $env:BP_OUTLINE }
[IO.File]::WriteAllText((Join-Path $PSScriptRoot 'received.txt'), "$mode|$env:BP_SAVE")
'@)
    $save = Join-Path $directory '角色 测试 [1].json'
    $inputFile = Join-Path $directory 'input.txt'
    [IO.File]::WriteAllText($inputFile, "x`r`n")
    $modes = @{'角色导出工具' = 'GUI'; '开启描边导出' = '1'; '关闭描边导出' = '0'}
    foreach ($key in $modes.Keys) {
        $scriptFile = Join-Path $directory "commands\$key.cmd"
        $proc = Start-Process -FilePath $env:ComSpec -ArgumentList ('/d /c ""' + $scriptFile + '" "' + $save + '""') -PassThru -RedirectStandardInput $inputFile -WindowStyle Hidden
        [void]$proc.Handle  # Keep the exit code available with redirected stdin on PowerShell 5.1.
        Assert ($proc.WaitForExit(15000) -and $proc.ExitCode -eq 0) "command failed: $key"
        $value = [IO.File]::ReadAllText((Join-Path $directory 'received.txt'))
        Assert ($value -ceq ($modes[$key] + '|' + $save)) "command arguments: $key"
    }
}
function Mock-Release($tag, $prerelease) {
    @{ tag_name=$tag; draft=$false; prerelease=$prerelease; assets=@(@{
        state='uploaded'; name="BP-Character-Studio-$tag.zip"; size=100; digest=('sha256:' + 'a' * 64)
    }) }
}
function Must-Fail([scriptblock]$command) {
    try { & $command } catch { return }
    throw 'Unexpected success'
}
$releases = @((Mock-Release 'v1.0.0-beta.9' $true), (Mock-Release 'v1.0.0-beta.10' $true))
Assert ((Select-StudioRelease $releases 'v1.0.0-beta.3').Tag -eq 'v1.0.0-beta.10') 'numeric beta order'
Assert ($null -eq (Select-StudioRelease $releases 'v0.9.0')) 'stable channel'
$releases += Mock-Release 'v1.0.0' $false
Assert ((Select-StudioRelease $releases 'v1.0.0-beta.10').Tag -eq 'v1.0.0') 'promote to stable'
Assert ($null -eq (Select-StudioRelease $releases 'v1.0.0')) 'same version'
$releases[2].draft = $true
Assert ($null -eq (Select-StudioRelease $releases 'v1.0.0-beta.10')) 'skip draft'
$releases[1].assets[0].digest = ''
Must-Fail { Select-StudioRelease $releases 'v1.0.0-beta.3' }

$temp = Join-Path ([IO.Path]::GetTempPath()) ("BP 更新 test " + [guid]::NewGuid())
try {
    $installed = Join-Path $temp 'installed'
    $stage = Join-Path $temp 'new'
    $tree = Join-Path $stage 'bp-character-studio'
    $version = [IO.File]::ReadAllText((Join-Path $root 'VERSION')).Trim()
    $package = Join-Path (Split-Path -Parent $root) "BP-Character-Studio-$version.zip"
    [IO.Compression.ZipFile]::ExtractToDirectory($package, $stage)
    Test-StudioLauncher (Join-Path $tree 'BP-Character-Studio.exe') (Join-Path $temp 'portable')
    Test-StudioCommands $tree (Join-Path $temp 'commands test')
    if ($BuiltLauncher) { Test-StudioLauncher $BuiltLauncher (Join-Path $temp 'compiled') }
    Copy-Item -LiteralPath $tree -Destination $installed -Recurse
    [void][IO.Directory]::CreateDirectory((Join-Path $installed 'output'))
    [IO.File]::WriteAllText((Join-Path $installed 'output/personal.blend'), 'preserve')
    [IO.File]::WriteAllText((Join-Path $installed 'VERSION'), 'v0.1.0-beta.3')
    # Exercise the real base bootstrap without opening WPF or requiring Blender.
    [IO.File]::WriteAllText((Join-Path $tree 'export-character.ps1'),
        'param([switch]$Gui, [string]$BaseDirectory); [IO.File]::WriteAllText((Join-Path $BaseDirectory "probe.txt"), $PSScriptRoot); exit 0')
    Add-Type -AssemblyName PresentationFramework
    $layout = [xml][IO.File]::ReadAllText((Join-Path $installed 'studio.xaml'))
    $reader = [Xml.XmlNodeReader]::new($layout)
    try { $window = [Windows.Markup.XamlReader]::Load($reader) } finally { $reader.Dispose() }
    Assert ($null -ne $window.FindName('CheckUpdate')) 'WPF update button'
    Assert ($null -ne $window.FindName('UpdateNotifications')) 'WPF automatic update notice option'
    Assert ($null -ne $window.FindName('Accessories')) 'WPF accessory checkbox'
    $layout = [xml][IO.File]::ReadAllText((Join-Path $installed 'ui/wardrobe.xaml'))
    $reader = [Xml.XmlNodeReader]::new($layout)
    try { $room = [Windows.Markup.XamlReader]::Load($reader) } finally { $reader.Dispose() }
    Assert ($null -ne $room.FindName('SockTabs')) 'WPF wardrobe tabs'
    Add-Type -Path (Join-Path $installed 'ui/WardrobeTurn.cs') -ReferencedAssemblies System.Core,WindowsBase,PresentationCore
    function Test-Package($tag) {
        [IO.File]::WriteAllText((Join-Path $tree 'VERSION'), $tag)
        $fixtureZip = Join-Path $temp "$tag.zip"
        $archive = [IO.Compression.ZipFile]::Open($fixtureZip, 'Create')
        try {
            foreach ($member in [IO.File]::ReadAllLines((Join-Path $tree 'release-files.txt'))) {
                [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, (Join-Path $tree $member), "bp-character-studio/$member")
            }
        } finally { $archive.Dispose() }
        $release = @{Tag=$tag; Size=(Get-Item -LiteralPath $fixtureZip).Length; Hash=(Get-FileHash -LiteralPath $fixtureZip).Hash}
        $release.Name = "BP-Character-Studio-$tag.zip"
        # Local HTTP substitutes let the test cover checking and downloading with no published fixture.
        function Invoke-RestMethod {
            param($Uri, $Headers, $UserAgent, $TimeoutSec, $ErrorAction)
            Assert ($Uri -like 'https://api.github.com/repos/NinePendoragon/BP-Character-Studio/releases?*') 'release repository'
            $response = Mock-Release $tag $true
            $response.assets[0].size = $release.Size
            $response.assets[0].digest = "sha256:$($release.Hash)"
            return ,@($response)
        }
        function Invoke-WebRequest {
            param([switch]$UseBasicParsing, $Uri, $OutFile, $TimeoutSec, $UserAgent)
            Assert ($Uri -ceq "https://github.com/NinePendoragon/BP-Character-Studio/releases/download/$tag/$($release.Name)") 'asset URL'
            [IO.File]::Copy($fixtureZip, $OutFile, $true)
        }
        $chosen = Find-StudioRelease 'v0.1.0-beta.1'
        Receive-StudioUpdate $installed $chosen
    }
    # Even a correctly hashed archive must not activate with broken nested UI files.
    foreach ($broken in @('ui/wardrobe.ps1', 'ui/wardrobe.xaml')) {
        $path = Join-Path $tree $broken
        $original = [IO.File]::ReadAllBytes($path)
        [IO.File]::WriteAllText($path, '{')
        $badTag = if ($broken.EndsWith('.ps1')) { 'v0.1.0-beta.31' } else { 'v0.1.0-beta.32' }
        Must-Fail { Test-Package $badTag }
        Assert ((Get-ActiveStudioDirectory $installed) -eq $installed) 'activated broken UI'
        [IO.File]::WriteAllBytes($path, $original)
    }
    Test-Package 'v0.1.0-beta.4'
    $first = Get-ActiveStudioDirectory $installed
    Assert ($first -ne $installed) 'first install'
    $baseTarget = Get-StudioRollback $installed $first
    Assert ($baseTarget.Path -eq $installed) 'first update rollback target'
    Restore-StudioVersion $installed $first $baseTarget
    Assert ((Get-ActiveStudioDirectory $installed) -eq $installed) 'restore original installer'
    Set-StudioPointer (Join-Path $installed '.bp-updates') (Split-Path -Leaf $first)
    Test-Package 'v0.1.0-beta.5'
    $second = Get-ActiveStudioDirectory $installed
    Assert ($first -ne $second) 'second install'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $installed 'export-character.ps1') -Gui
    Assert ($LASTEXITCODE -eq 0 -and [IO.File]::ReadAllText((Join-Path $installed 'probe.txt')) -eq $second) 'bootstrap starts updated code'
    Assert ([IO.File]::ReadAllText((Join-Path $installed 'output/personal.blend')) -eq 'preserve') 'user data'
    $zip = Join-Path $temp 'v0.1.0-beta.4.zip'
    $bad = @{Tag='v0.1.0-beta.6'; Size=(Get-Item $zip).Length; Hash=('0' * 64)}
    Must-Fail { Install-StudioArchive $installed $zip $bad }
    $bad.Hash = (Get-FileHash $zip).Hash
    Must-Fail { Install-StudioArchive $installed $zip $bad } # Tag and bundled VERSION differ.
    Must-Fail { Test-Package 'v0.1.0-beta.2' }
    Assert ((Get-ActiveStudioDirectory $installed) -eq $second) 'failed update retained active version'
    Assert ($null -ne $window.FindName('Rollback')) 'WPF rollback button'
    Assert ((Split-Path -Leaf $second).Length -eq 10) 'short directory'
    $firstRestore = Get-StudioRollback $installed $first
    Assert (!$firstRestore) 'stale window must not roll back'
    $previous = Get-StudioRollback $installed $second -Clean
    Assert ($previous.Path -eq $first) 'retained first update'
    $lease = [IO.File]::Open((Join-Path $first 'VERSION'), 'Open','Read','Read')
    try {
        Test-Package 'v0.1.0-beta.6'
        $third = Get-ActiveStudioDirectory $installed
        $target = Get-StudioRollback $installed $third -Clean
        Assert ($target.Path -eq $second) 'rollback target'
        Assert (Test-Path -LiteralPath $first) 'in-use update retained'
    } finally { $lease.Dispose() }
    $extra = Join-Path $first 'notes.txt'
    [IO.File]::WriteAllText($extra,'user file')
    [void](Get-StudioRollback $installed $third -Clean)
    Assert (Test-Path -LiteralPath $extra) 'unknown files retained'
    [IO.File]::Delete($extra)
    $py = Join-Path $first '__pycache__'
    [void][IO.Directory]::CreateDirectory($py)
    [IO.File]::WriteAllText((Join-Path $py 'test.cpython-311.pyc'),'cache')
    [void](Get-StudioRollback $installed $third -Clean)
    Assert (!(Test-Path -LiteralPath $first)) 'unused updates cleaned'
    Must-Fail { Restore-StudioVersion $installed $second $previous }
    Assert ((Get-ActiveStudioDirectory $installed) -eq $third) 'stale rollback did not change selection'
    Restore-StudioVersion $installed $third $target
    Assert ((Get-ActiveStudioDirectory $installed) -eq $second) 'restored last update'
    Assert ([IO.File]::ReadAllText((Join-Path $installed 'output/personal.blend')) -eq 'preserve') 'rollback preserves output'
    Write-Host 'Windows update tests passed.'
} finally {
    if ([IO.Directory]::Exists($temp)) { [IO.Directory]::Delete($temp, $true) }
}
