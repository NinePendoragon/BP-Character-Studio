$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $root 'studio-update.ps1')
Add-Type -AssemblyName System.IO.Compression.FileSystem
function Assert($condition, $message) { if (!$condition) { throw $message } }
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
    Assert ($null -ne $window.FindName('Accessories')) 'WPF accessory checkbox'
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
    Test-Package 'v0.1.0-beta.4'
    $first = Get-ActiveStudioDirectory $installed
    Assert ($first -ne $installed) 'first install'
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
    Write-Host 'Windows update tests passed.'
} finally {
    if ([IO.Directory]::Exists($temp)) { [IO.Directory]::Delete($temp, $true) }
}
