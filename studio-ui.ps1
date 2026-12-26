param([hashtable]$Paths)
$ErrorActionPreference = 'Stop'
$studioScripts = $PSScriptRoot
. (Join-Path $studioScripts 'ui\studio-plugins.ps1')
Add-Type -AssemblyName PresentationFramework
[xml]$layout = [IO.File]::ReadAllText((Join-Path $studioScripts 'studio.xaml'))
$reader = New-Object System.Xml.XmlNodeReader $layout
try { $window = [Windows.Markup.XamlReader]::Load($reader) } finally { $reader.Close() }
$ui = @{}
foreach ($control in $layout.SelectNodes('//*[@*[local-name()="Name"]]')) {
    $name = $control.GetAttribute('Name', 'http://schemas.microsoft.com/winfx/2006/xaml')
    $ui[$name] = $window.FindName($name)
}
$outputFolder = Join-Path $env:BP_STUDIO_HOME 'output'
if ([IO.Path]::GetExtension([string]$env:BP_SAVE) -eq '.blend') {
    $ui.BlendPath.Text = $env:BP_SAVE
} else {
    $ui.SavePath.Text = [string]$env:BP_SAVE
}
$ui.BlenderPath.Text = [string]$Paths.blender
$ui.UModelPath.Text = [string]$Paths.umodel
$ui.PaksPath.Text = [string]$Paths.paks
$ui.Settings.IsExpanded = !($Paths.blender -and $Paths.umodel -and $Paths.paks)
$ui.ExportVRC.IsChecked = $env:BP_EXPORT_VRC -eq '1'
$ui.FixedGaze.IsChecked = $env:BP_FIXED_GAZE -ne '0'
$ui.GameActions.IsChecked = $env:BP_GAME_ACTIONS -eq '1'
$ui.Accessories.IsChecked = if ($env:BP_ACCESSORIES -in '0','1') {
    $env:BP_ACCESSORIES -eq '1'
} else { $saved.accessories -eq $true }
$ui.UseMods.IsChecked = $useMods -ne $false
$ui.Daylight.IsChecked = if ($env:BP_CREATION_DAYLIGHT -in '0','1') {
    $env:BP_CREATION_DAYLIGHT -eq '1'
} elseif ($saved.daylight -is [bool]) {
    $saved.daylight
} else { $true }
$ui.Outlines.IsChecked = if ($env:BP_OUTLINE -in '0','1') {
    $env:BP_OUTLINE -eq '1'
} elseif ($saved.outlines -is [bool]) {
    $saved.outlines
} else { $true }
foreach ($key in 'SkinOutlineScale','ClothOutlineScale') {
    $value = $saved.$key
    if ($null -ne $value -and $value -is [ValueType] -and $value -ge 0 -and $value -le 2) {
        $ui[$key].Value = [double]$value
    }
}
$ui.ResetOutlineScale.Add_Click({
    $ui.SkinOutlineScale.Value = 1
    $ui.ClothOutlineScale.Value = 1
})
$ui.OpenFolder.IsEnabled = [IO.Directory]::Exists($outputFolder)
$jobState = @{ process=$null; streams=@(); cancelled=$false; blender=''; character='' }
$feedback = @{ log=(New-Object Text.StringBuilder); save=''; outlines=$false }
$timer = New-Object Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(125)

$update = @{ job=$null; release=$null; action=''; installed=$false }
$version = [IO.File]::ReadAllText((Join-Path $studioScripts 'VERSION')).Trim()
$window.Height = [Math]::Min($window.Height, [Windows.SystemParameters]::WorkArea.Height)
$window.Width = [Math]::Min($window.Width, [Windows.SystemParameters]::WorkArea.Width)
$window.Title = "BP Character Studio · $version"
$updateTimer = New-Object Windows.Threading.DispatcherTimer
$updateTimer.Interval = [TimeSpan]::FromMilliseconds(250)

$strings = [IO.File]::ReadAllText((Join-Path $studioScripts 'studio-text.json')) | ConvertFrom-Json
$codes = @('zh-CN', 'ja-JP', 'en')
$languageFile = if ($localData) { Join-Path $localData 'BP Character Studio\language.txt' }
$preferred = switch ([Globalization.CultureInfo]::CurrentUICulture.TwoLetterISOLanguageName) {
    'ja' { 1 }
    'en' { 2 }
    default { 0 }
}
if ($languageFile -and [IO.File]::Exists($languageFile)) {
    try {
        $stored = [IO.File]::ReadAllText($languageFile).Trim()
        if ($stored -cin $codes) { $preferred = $codes.IndexOf($stored) }
    } catch { Write-Verbose $_ }
}
$lang = @{ index=$preferred }
function Tr([string]$id) {
    $entry = $strings.PSObject.Properties[$id]
    if (!$entry) { return $id }
    return $entry.Value[$lang.index]
}
$modState = @{ suffix='' }
function Update-ModList {
    $modState.suffix = ''
    $ui.ModStatus.Text = Tr 'ModScan'
    $ui.ModStatus.ToolTip = $null
    if (!$ui.UseMods.IsChecked) {
        $ui.ModStatus.Text = Tr 'ModsOff'
        return
    }
    try {
        $paks = Find-Paks @($ui.PaksPath.Text.Trim().Trim('"'))
        if (!$paks) { return }
        $folder = Join-Path $paks '~mods'
        if (![IO.Directory]::Exists($folder)) { return }
        $files = @(Get-ChildItem -LiteralPath $folder -Filter '*.pak' -File -Recurse -Force |
            Where-Object { $_.Extension -eq '.pak' } | Sort-Object FullName)
        if (!$files.Count) { return }
        $ui.ModStatus.Text = (Tr 'ModFiles') -f $files.Count
        $ui.ModStatus.ToolTip = ($files | Select-Object -First 20 | ForEach-Object {
            $_.FullName.Substring($folder.Length+1)
        }) -join [Environment]::NewLine
        # Keep rendered previews apart when mods are installed, changed or removed.
        $rows = $files | ForEach-Object { "$($_.FullName)|$($_.Length)|$($_.LastWriteTimeUtc.Ticks)" }
        $sha = [Security.Cryptography.SHA256]::Create()
        try {
            $bytes = $sha.ComputeHash([Text.Encoding]::UTF8.GetBytes(($rows -join '|')))
            $modState.suffix = '-' + [BitConverter]::ToString($bytes,0,8).Replace('-','').ToLowerInvariant()
        } finally { $sha.Dispose() }
    } catch { $ui.ModStatus.Text = Tr 'ModError' }
}
function Set-StudioLanguage([int]$index) {
    $lang.index = $index
    foreach ($entry in $strings.PSObject.Properties) {
        $window.Resources['T.' + $entry.Name] = [string]$entry.Value[$index]
    }
    $ui.Byline.Text = "$version   ·   $(Tr 'Byline')"
    $ui.CheckUpdate.Content = if ($update.installed) { Tr 'Restart' } elseif ($update.release) { Tr 'Install' } else { Tr 'Update' }
    if ($update.release) { $ui.UpdateStatus.Text = (Tr 'Available') -f $version,$update.release.Tag }
    else { $ui.UpdateStatus.Visibility = 'Collapsed' }
    if ($jobState.status) { $ui.Status.Text = (Tr $jobState.status) -f $jobState.first,$jobState.second }
    foreach ($item in $ui.Models.Items) { $item.Name = Get-ResultName $item }
    $ui.Models.Items.Refresh()
    Update-PluginPanel
    Update-Result
    Update-ModList
    Update-CharacterList
}
function Get-ResultName($item) {
    $name = [IO.Path]::GetFileName($item.FullName)
    $state = if ($name.EndsWith('.unitypackage')) { Tr 'Package' } elseif ($name -like '*-outline-on.blend') { Tr 'On' } else { Tr 'Off' }
    if ($item.ModCount -gt 0) { $name += '  ·  ' + ((Tr 'ModHits') -f $item.ModCount) }
    if ($item.Warnings.Count) { $name += '  ·  ' + ((Tr 'Notes') -f $item.Warnings.Count) }
    return "$state  ·  $name"
}

function Add-PluginLink($plugin, [bool]$result) {
    $button = New-Object Windows.Controls.Button
    $button.Tag = $plugin
    $title = Tr $plugin.title
    if ($result) {
        $button.Content = if ($plugin.id -eq 'chillbp') { Tr 'PluginChillBPOpen' } else { (Tr 'PluginSend') -f $title }
        $button.Margin = '6,8,0,0'
        [void]$ui.ResultPlugins.Children.Add($button)
    } else {
        $button.Content = $title
        $button.Margin = '0,0,16,0'
        $button.Background = '#16665F'
        $button.Foreground = 'White'
        [void]$ui.PluginLinks.Children.Add($button)
    }
    $button.Add_Click({
        param($sender, $event)
        try {
            $model = ''
            if ($sender.Parent -eq $ui.ResultPlugins) {
                $model = Full-File $ui.Models.SelectedItem.FullName (Tr 'BlendFile')
            } elseif ($ui.FromBlend.IsChecked) {
                $model = $ui.BlendPath.Text.Trim().Trim('"')
            }
            $process = Start-StudioPlugin $sender.Tag $model $ui.BlenderPath.Text.Trim().Trim('"')
            $process.Dispose()
            if ($sender.Tag.id -eq 'chillbp' -and $model -and [IO.File]::Exists($model)) {
                Start-Process -FilePath explorer.exe -ArgumentList ('/select,"' + [IO.Path]::GetFullPath($model) + '"')
            }
        } catch { Show-Problem $_.Exception.Message }
    })
}

$pluginJobs = @{ job=$null; offers=@{}; download=''; target=$null; automatic=$false }
$pluginTimer = New-Object Windows.Threading.DispatcherTimer
$pluginTimer.Interval = [TimeSpan]::FromMilliseconds(250)

function Get-PluginOffer($plugin, $old) {
    if (!$old -or $old.broken) { return }
    $current = Get-StudioVersionKey "v$($old.version)"
    if (!$current) { return }
    $online = $pluginJobs.offers[$plugin.id]
    $bundle = if (!$plugin.upstream) { Get-StudioVersionKey "v$($plugin.version)" }
    if (!$old.version.Contains('-') -and $plugin.version.Contains('-')) { $bundle = $null }
    if ($online) {
        $key = Get-StudioVersionKey "v$($online.Version)"
        if ([string]::CompareOrdinal($key,$current) -gt 0 -and [string]::CompareOrdinal($key,$bundle) -ge 0) {
            if ($key -eq $bundle) { $online.Bundled = $true }
            return $online
        }
    }
    if ([string]::CompareOrdinal($bundle,$current) -gt 0) {
        return [pscustomobject]@{Id=$plugin.id; Version=$plugin.version; Bundled=$true; Notes=(Tr 'PluginBundled')}
    }
}

function Update-PluginPanel([switch]$KeepChoices) {
    $choices = @{}
    if ($KeepChoices) {
        foreach ($item in $ui.PluginList.Items) { $choices[$item.Plugin.id] = $item.Chosen }
    }
    $ui.PluginLinks.Children.Clear()
    $ui.ResultPlugins.Children.Clear()
    $ui.PluginList.Items.Clear()
    $ui.PluginStatus.Text = ''
    $count = 0
    try {
        foreach ($plugin in Get-StudioPlugins) {
            $state = Get-PluginState $plugin
            $old = Get-PluginReceipt $plugin
            $offer = Get-PluginOffer $plugin $old
            $chosen = $state -ne 'PluginAbsent'
            if ($choices.ContainsKey($plugin.id)) { $chosen = $choices[$plugin.id] }
            if ($pluginJobs.download -and $pluginJobs.target.Plugin.id -eq $plugin.id) { $chosen = $true }
            $number = if ($old.version) { $old.version } else { $plugin.version }
            $notes = ''
            $action = ''
            if ($offer) {
                $count++
                $action = (Tr 'PluginUpdate') -f $offer.Version
                $notes = if ($offer.Notes) { $offer.Notes } else { Tr 'PluginNoNotes' }
            }
            [void]$ui.PluginList.Items.Add([pscustomobject]@{
                Plugin=$plugin; State=$state; Chosen=$chosen; Offer=$offer
                Title="$(Tr $plugin.title)   ·   $number"
                Detail=(Tr $plugin.description); Status=(Tr $state)
                CanUpdate=[bool]$offer; Action=$action; Notes=$notes
            })
            if ($state -eq 'PluginInstalled') {
                Add-PluginLink $plugin $false
                Add-PluginLink $plugin $true
            }
        }
        if (!$ui.PluginList.Items.Count) { $ui.PluginStatus.Text = Tr 'PluginEmpty' }
    } catch { $ui.PluginStatus.Text = $_.Exception.Message }
    $ui.Plugins.Content = if ($count) { "$(Tr 'Plugins') ($count)" } else { Tr 'Plugins' }
    $ui.ApplyPlugins.IsEnabled = $ui.PluginList.Items.Count -gt 0 -and !$pluginJobs.download
    $ui.CheckPlugins.IsEnabled = !$pluginJobs.job
    $ui.PluginList.IsEnabled = !$pluginJobs.download
    if ($pluginJobs.download) { $ui.PluginStatus.Text = Tr 'PluginDownloading' }
    elseif ($pluginJobs.job) { $ui.PluginStatus.Text = Tr 'Checking' }
}

function Stop-PluginJob {
    $pluginTimer.Stop()
    if ($pluginJobs.job) { Remove-Job -Job $pluginJobs.job -Force -ErrorAction SilentlyContinue }
    if ($pluginJobs.download) { Remove-Item -LiteralPath $pluginJobs.download -Force -ErrorAction SilentlyContinue }
    $pluginJobs.job = $null
    $pluginJobs.download = ''
    $pluginJobs.target = $null
}

function Start-PluginCheck([switch]$Automatic) {
    if ($pluginJobs.job -or ($Automatic -and !$ui.UpdateNotifications.IsChecked)) { return }
    try {
        $requests = @{}
        foreach ($row in $ui.PluginList.Items) {
            $id = $row.Plugin.id
            if (!$pluginFeeds[$id]) { continue }
            $installed = Get-PluginReceipt $row.Plugin
            if ($installed.version) { $requests[$id] = $installed.version }
        }
        if (!$requests.Count) {
            if (!$Automatic) { $ui.PluginStatus.Text = Tr 'PluginNoneInstalled' }
            return
        }
        $pluginJobs.automatic = [bool]$Automatic
        $pluginJobs.job = Start-Job -ArgumentList $studioScripts,$requests -ScriptBlock {
            param($scripts,$requests)
            $ErrorActionPreference = 'Stop'
            . (Join-Path $scripts 'studio-update.ps1')
            . (Join-Path $scripts 'ui\studio-plugin-update.ps1')
            foreach ($id in $requests.Keys) {
                try {
                    $offer = Find-PluginRelease $id $requests[$id]
                    [pscustomobject]@{Id=$id; Offer=$offer; Failed=$false}
                } catch { [pscustomobject]@{Id=$id; Failed=$true} }
            }
        }
        $ui.CheckPlugins.IsEnabled = $false
        $ui.PluginStatus.Text = Tr 'Checking'
        $pluginTimer.Start()
    } catch { if (!$Automatic) { $ui.PluginStatus.Text = Tr 'PluginCheckFailed' } }
}

function Start-PluginUpgrade($row) {
    if (!$row.Offer -or $pluginJobs.download -or !$row.Chosen) { return }
    try {
        if ($pluginJobs.job) { Stop-PluginJob }
        if ($row.Offer.Bundled) {
            $backup = Install-PluginRelease $row.Plugin $row.Offer ''
            Update-PluginPanel -KeepChoices
            $ui.PluginStatus.Text = if ($backup) { (Tr 'PluginBackup') -f $backup } else { Tr 'PluginUpdated' }
            return
        }
        $pluginJobs.automatic = $false
        Assert-PluginPath $pluginHome
        [void][IO.Directory]::CreateDirectory($pluginHome)
        $pluginJobs.target = $row
        $pluginJobs.download = Join-Path $pluginHome ('.download-' + [guid]::NewGuid().ToString('N'))
        $pluginJobs.job = Start-Job -ArgumentList $studioScripts,$row.Offer,$pluginJobs.download -ScriptBlock {
            param($scripts,$offer,$path)
            $ErrorActionPreference = 'Stop'
            . (Join-Path $scripts 'ui\studio-plugin-update.ps1')
            Save-PluginDownload $offer $path
        }
        $pluginTimer.Start()
        Update-PluginPanel -KeepChoices
    } catch {
        Stop-PluginJob
        Update-PluginPanel -KeepChoices
        $ui.PluginStatus.Text = (Tr 'UpdateError') -f $_.Exception.Message
    }
}

$pluginTimer.Add_Tick({
    $job = $pluginJobs.job
    if (!$job -or $job.State -notin 'Completed','Stopped','Failed') { return }
    $pluginTimer.Stop()
    $message = ''
    try {
        $results = Receive-Job -Job $job -ErrorAction Stop
        if ($job.State -ne 'Completed') { throw (Tr 'Interrupted') }
        if ($pluginJobs.download) {
            $row = $pluginJobs.target
            $backup = Install-PluginRelease $row.Plugin $row.Offer $pluginJobs.download
            $message = if ($backup) { (Tr 'PluginBackup') -f $backup }
                       elseif ($row.Offer.Install) { Tr 'PluginDone' }
                       else { Tr 'PluginUpdated' }
        } else {
            foreach ($result in $results) {
                if ($result.Failed) { $message = Tr 'PluginCheckFailed' }
                else { $pluginJobs.offers[$result.Id] = $result.Offer }
            }
        }
    } catch { $message = (Tr 'UpdateError') -f $_.Exception.Message }
    finally {
        Stop-PluginJob
        Update-PluginPanel -KeepChoices
        if ($message) { $ui.PluginStatus.Text = $message }
        elseif (!$pluginJobs.automatic) {
            $ui.PluginStatus.Text = if ($ui.PluginList.Items | Where-Object CanUpdate) { Tr 'PluginAvailable' } else { Tr 'PluginLatest' }
        }
    }
})
$ui.CheckPlugins.Add_Click({ Start-PluginCheck })
$ui.PluginList.AddHandler([Windows.Controls.Button]::ClickEvent, [Windows.RoutedEventHandler]{
    param($sender,$event)
    if ($event.OriginalSource.Tag -eq 'Upgrade') { Start-PluginUpgrade $event.OriginalSource.DataContext }
})
$ui.Plugins.Add_Click({
    if ($ui.PluginPanel.Visibility -eq 'Visible') {
        $ui.PluginPanel.Visibility = 'Collapsed'
    } else {
        Update-PluginPanel
        $ui.PluginPanel.Visibility = 'Visible'
        $window.UpdateLayout()
        $ui.PluginPanel.BringIntoView()
    }
})
$ui.ClosePlugins.Add_Click({ $ui.PluginPanel.Visibility = 'Collapsed' })
$ui.ApplyPlugins.Add_Click({
    try {
        $added = $false
        $pending = $null
        $backups = foreach ($row in $ui.PluginList.Items) {
            if (($row.Chosen -and $row.State -ne 'PluginInstalled') -or
                (!$row.Chosen -and $row.State -ne 'PluginAbsent')) {
                if ($row.Chosen) {
                    $request = Get-PluginInstallDownload $row.Plugin
                    if ($request) {
                        $pending = [pscustomobject]@{Plugin=$row.Plugin; Offer=$request; Chosen=$true}
                        continue
                    }
                }
                Set-PluginInstalled $row.Plugin $row.Chosen
                if ($row.Chosen -and $row.State -eq 'PluginAbsent') { $added = $true }
            }
        }
        Update-PluginPanel -KeepChoices
        $ui.PluginStatus.Text = if ($backups) { (Tr 'PluginBackup') -f ($backups -join ', ') } else { Tr 'PluginDone' }
        if ($pending) { Start-PluginUpgrade $pending }
        elseif ($added) { Start-PluginCheck -Automatic }
    } catch {
        $message = $_.Exception.Message
        Update-PluginPanel
        Show-Problem $message
    }
})

function Restart-Studio {
    $launcher = Join-Path $env:BP_STUDIO_HOME 'BP-Character-Studio.exe'
    if (![IO.File]::Exists($launcher)) {
        # A source checkout can run the GUI without building the portable launcher.
        $launcher = Join-Path $env:BP_STUDIO_HOME 'commands\角色导出工具.cmd'
    }
    Start-Process -FilePath $launcher -ErrorAction Stop
    $window.Close()
}

try {
    $update.previous = Get-StudioRollback $env:BP_STUDIO_HOME $studioScripts -Clean
    if ($update.previous) { $ui.Rollback.Visibility = 'Visible' }
} catch { Write-Verbose $_ } # In-use/readonly history must never block an export.

$ui.Rollback.Add_Click({
    if (!$update.previous -or $jobState.process -or $update.job -or $update.installed) { return }
    $question = (Tr 'RollbackConfirm') -f $version,$update.previous.Tag
    if ([Windows.MessageBox]::Show($window, $question, 'BP Character Studio', 'YesNo', 'Question', 'No') -ne 'Yes') { return }
    try {
        Restore-StudioVersion $env:BP_STUDIO_HOME $studioScripts $update.previous
        $update.installed = $true
        $update.release = $null
        $ui.CheckUpdate.Content = (Tr 'Restart')
        $ui.Inputs.IsEnabled = $false
        $ui.Start.IsEnabled = $false
        try { Restart-Studio } catch { Show-Problem (Tr 'Reopen') }
    } catch { Show-Problem $_.Exception.Message }
})

# The startup check never owns the export controls or triggers installation.
$notice = @{ job=$null; started=$false }
$noticeFile = if ($localData) { Join-Path $localData 'BP Character Studio\update-notifications.txt' }
$ui.UpdateNotifications.IsChecked = $true
if ($noticeFile -and [IO.File]::Exists($noticeFile)) {
    try { $ui.UpdateNotifications.IsChecked = [IO.File]::ReadAllText($noticeFile).Trim() -ne '0' }
    catch { Write-Verbose $_ }
}
$noticeTimer = New-Object Windows.Threading.DispatcherTimer
$noticeTimer.Interval = [TimeSpan]::FromMilliseconds(500)
function Stop-StudioNotice {
    $noticeTimer.Stop()
    if ($notice.job) {
        Remove-Job -Job $notice.job -Force -ErrorAction SilentlyContinue
        $notice.job = $null
    }
}
function Start-StudioNotice {
    if (!$ui.UpdateNotifications.IsChecked -or $notice.job -or $update.job -or $update.release -or $update.installed) { return }
    try {
        $notice.job = Start-Job -ArgumentList (Join-Path $studioScripts 'studio-update.ps1'),$version -ScriptBlock {
            param($worker, $installedTag)
            $ErrorActionPreference = 'Stop'
            . $worker
            Find-StudioRelease $installedTag
        }
        $noticeTimer.Start()
    } catch { Write-Verbose $_ }
}
$noticeTimer.Add_Tick({
    if (!$notice.job -or $notice.job.State -notin 'Completed','Stopped','Failed') { return }
    try {
        $result = Receive-Job -Job $notice.job -ErrorAction Stop
        if ($notice.job.State -eq 'Completed' -and $result -and $ui.UpdateNotifications.IsChecked -and
            !$update.job -and !$update.installed -and !$update.release) {
            $update.release = $result
            $ui.UpdateStatus.Text = (Tr 'Available') -f $version,$result.Tag
            $ui.UpdateStatus.Visibility = 'Visible'
            $ui.CheckUpdate.Content = Tr 'Install'
        }
    } catch { Write-Verbose $_ }
    finally { Stop-StudioNotice }
})
$window.Add_ContentRendered({
    if (!$notice.started) {
        $notice.started = $true
        Start-StudioNotice
        Start-PluginCheck -Automatic
    }
})
$ui.UpdateNotifications.Add_Click({
    if ($noticeFile) {
        try {
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($noticeFile))
            [IO.File]::WriteAllText($noticeFile, [string][int][bool]$ui.UpdateNotifications.IsChecked)
        } catch { Show-Problem $_.Exception.Message }
    }
    if ($ui.UpdateNotifications.IsChecked) { Start-StudioNotice; Start-PluginCheck -Automatic }
    else {
        Stop-StudioNotice
        if ($pluginJobs.automatic -and $pluginJobs.job) { Stop-PluginJob; Update-PluginPanel -KeepChoices }
    }
})
$window.Add_Closed({ Stop-StudioNotice; Stop-PluginJob })

$ui.CheckUpdate.Add_Click({
    if ($jobState.process -or $update.job) { return }
    try {
        if ($update.installed) { Restart-Studio; return }
        Stop-StudioNotice
        $action = if ($update.release) { 'install' } else { 'check' }
        $worker = Join-Path $studioScripts 'studio-update.ps1'
        $update.job = Start-Job -ArgumentList $worker,$action,$env:BP_STUDIO_HOME,$version,$update.release -ScriptBlock {
            param($worker, $action, $rootDir, $installedTag, $release)
            $ErrorActionPreference = 'Stop'
            . $worker
            if ($action -eq 'check') { Find-StudioRelease $installedTag }
            else { Receive-StudioUpdate $rootDir $release }
        }
        $update.action = $action
        $ui.Rollback.IsEnabled = $false
        $ui.CheckUpdate.IsEnabled = $false
        $ui.Start.IsEnabled = $false
        $ui.Language.IsEnabled = $false
        $ui.Preview.IsEnabled = $false
        $ui.UpdateStatus.Text = if ($action -eq 'check') { (Tr 'Checking') } else { (Tr 'Downloading') -f $update.release.Tag }
        $ui.UpdateStatus.Visibility = 'Visible'
        $updateTimer.Start()
    } catch { Show-Problem $_.Exception.Message }
})

$updateTimer.Add_Tick({
    $job = $update.job
    if (!$job -or $job.State -notin 'Completed','Stopped','Failed') { return }
    $updateTimer.Stop()
    try {
        $result = Receive-Job -Job $job -ErrorAction Stop
        if ($job.State -ne 'Completed') { throw (Tr 'Interrupted') }
        if ($update.action -eq 'check') {
            $update.release = $result
            if ($result) {
                $ui.UpdateStatus.Text = (Tr 'Available') -f $version,$result.Tag
                $ui.CheckUpdate.Content = (Tr 'Install')
            } else {
                $ui.UpdateStatus.Text = (Tr 'Latest') -f $version
            }
        } else {
            $update.installed = $true
            $ui.CheckUpdate.Content = (Tr 'Restart')
            $ui.UpdateStatus.Text = (Tr 'Installed') -f $update.release.Tag
        }
    } catch {
        $ui.UpdateStatus.Text = (Tr 'UpdateError') -f $_.Exception.Message
        $ui.CheckUpdate.Content = (Tr 'Retry')
        $update.release = $null
    } finally {
        Remove-Job -Job $job -Force
        $update.job = $null
        $ui.Rollback.IsEnabled = !$update.installed
        $ui.CheckUpdate.IsEnabled = $true
        $ui.Start.IsEnabled = !$update.installed
        $ui.Language.IsEnabled = $true
        $ui.Preview.IsEnabled = !$update.installed
    }
    if ($update.installed) {
        try { Restart-Studio } catch { Show-Problem (Tr 'Reopen') }
    }
})

function Browse-File($box, $title, $filter) {
    $dialog = New-Object Microsoft.Win32.OpenFileDialog
    $dialog.Title = $title
    $dialog.Filter = $filter
    if ($dialog.ShowDialog($window) -eq $true) {
        if ($box -eq $ui.SavePath -and $box.Text -ceq $dialog.FileName) { Update-CharacterList }
        else { $box.Text = $dialog.FileName }
    }
}
function Show-Problem($message) {
    [void][Windows.MessageBox]::Show($window, $message, 'BP Character Studio', 'OK', 'Warning')
}
function Full-File($value, $label) {
    $value = $value.Trim().Trim('"')
    if (!$value -or ![IO.File]::Exists($value)) { throw ((Tr 'Invalid') -f $label) }
    return [IO.Path]::GetFullPath($value)
}

function Add-LogLine([string]$line) {
    if ($jobState.portraits -and $line -match '^BP_STUDIO_PORTRAIT [0-9]+$') {
        $jobState.rendered++
        return
    }
    $prefix = 'BP_STUDIO_PROGRESS '
    if ($line.StartsWith($prefix)) {
        try {
            $event = $line.Substring($prefix.Length) | ConvertFrom-Json -ErrorAction Stop
            if ($event.stage -and !$jobState.cancelled) {
                if ($event.character) { $jobState.character = ((Tr 'Slot') -f $event.character) + ' · ' }
                $ui.Status.Text = $jobState.character + (Tr $event.stage)
                $ui.Progress.IsIndeterminate = $event.total -le 0
                if ($event.total -gt 0) {
                    $ui.Progress.Value = 100.0 * $event.done / $event.total
                    $ui.ProgressCount.Text = "$($event.done) / $($event.total)"
                } else {
                    $ui.Progress.Value = 0
                    $ui.ProgressCount.Text = ''
                }
            }
            return
        } catch { } # Keep unrecognized messages in the diagnostic log.
    }
    # Only accept a saved model inside this exporter's output directory.
    if ($line.StartsWith('BP_STUDIO_MODEL ')) {
        try {
            $result = $line.Substring(16) | ConvertFrom-Json -ErrorAction Stop
            $path = $result.path
        } catch { $path = $null }
        if ($path -is [string] -and [IO.File]::Exists($path) -and ([IO.Path]::GetExtension($path) -in '.blend','.unitypackage') -and
            [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($path)) -eq $outputFolder) {
            $notes = @($result.warnings | Where-Object { $_ -is [string] })
            $item = [pscustomobject]@{FullName=$path; Name=''; Warnings=$notes; ModCount=[int]$result.mod_count}
            $item.Name = Get-ResultName $item
            [void]$ui.Models.Items.Add($item)
            $ui.Models.SelectedItem = $item
            $ui.Models.Visibility = 'Visible'
            $ui.OpenModel.Visibility = 'Visible'
            $ui.OpenFolder.IsEnabled = $true
            $line = (Tr 'Saved') -f $item.Name
        }
    }
    $line = $line -replace '(?i)(?:0x)?[0-9a-f]{64}', (Tr 'Hidden')
    [void]$feedback.log.AppendLine($line)
    if ($ui.Log.Text.Length -gt 96000) { $ui.Log.Text = $ui.Log.Text.Substring(32000) }
    $ui.Log.AppendText($line + [Environment]::NewLine)
}

function Finish-Export {
    $timer.Stop()
    $exitCode = $jobState.process.ExitCode
    $jobState.process.Dispose()
    $jobState.process = $null
    $jobState.streams = @()
    $ui.Start.IsEnabled = $true
    $ui.Inputs.IsEnabled = $true
    $ui.CheckUpdate.IsEnabled = $true
    $ui.Cancel.Visibility = 'Collapsed'
    $ui.Progress.IsIndeterminate = $false
    $ui.ProgressCount.Text = ''
    $ui.Progress.Value = 0
    $ui.Language.IsEnabled = $true
    $count = $ui.Models.Items.Count
    if ($jobState.portraits) {
        $count = $jobState.rendered
        Update-CharacterList
    }
    $jobState.first = $count
    if ($jobState.cancelled) { $jobState.status = 'Cancelled' }
    elseif ($exitCode -eq 0 -and $count -gt 0) {
        $ui.Progress.Value = 100
        $jobState.status = if ($jobState.portraits) { 'PreviewDone' } else { 'Done' }
    } else {
        $jobState.status = 'Failed'
        $jobState.first = $exitCode
        $jobState.second = $count
        $ui.Details.IsExpanded = $true
    }
    $ui.Status.Text = (Tr $jobState.status) -f $jobState.first,$jobState.second
}

$timer.Add_Tick({
    foreach ($stream in $jobState.streams) {
        for ($i=0; $i -lt 120 -and $null -ne $stream.task -and $stream.task.IsCompleted; $i++) {
            if ($stream.task.IsFaulted) {
                Add-LogLine (Tr 'LogError')
                $stream.task = $null
                break
            }
            $line = $stream.task.GetAwaiter().GetResult()
            if ($null -eq $line) { $stream.task = $null; break }
            Add-LogLine $line
            $stream.task = $stream.reader.ReadLineAsync()
        }
    }
    if ($ui.Details.IsExpanded) { $ui.Log.ScrollToEnd() }
    if ($jobState.process.HasExited -and !$jobState.streams[0].task -and !$jobState.streams[1].task) { Finish-Export }
})

Add-Type -AssemblyName System.Web.Extensions
$rosterJson = New-Object System.Web.Script.Serialization.JavaScriptSerializer
$rosterJson.MaxJsonLength = [int]::MaxValue
$rosterState = @{ digest=''; count=0 }

# Read image bytes only. Never interpret strings in saves as filenames or URLs.
function Read-Portrait($data) {
    try {
        if ($data -is [string]) {
            if ($data.Length -gt 6MB) { return }
            $data = $data -replace '^data:image/(?:png|jpeg);base64,',''
            if ($data -cnotmatch '^(iVBORw0KGgo|/9j/)') { return }
            $data = [Convert]::FromBase64String($data)
        }
        if ($data -isnot [byte[]] -or $data.Length -lt 12 -or $data.Length -gt 4MB) { return }
        if ([BitConverter]::ToString($data,0,4) -notmatch '^(89-50-4E-47|FF-D8-FF-)') { return }
        $stream = [IO.MemoryStream]::new($data,$false)
        try {
            $image = [Windows.Media.Imaging.BitmapImage]::new()
            $image.BeginInit()
            $image.CacheOption = 'OnLoad'
            $image.DecodePixelWidth = 160
            $image.StreamSource = $stream
            $image.EndInit()
            $image.Freeze()
            return $image
        } finally { $stream.Dispose() }
    } catch { return }
}
function Read-LocalPortrait($path) {
    try {
        $file = [IO.FileInfo]::new($path)
        if ($file.Exists -and $file.Length -le 4MB) { Read-Portrait ([IO.File]::ReadAllBytes($path)) }
    } catch { return }
}
function Get-CharacterCard($row, $path, $digest, $slot) {
    $source = Tr 'Embedded'
    $photo = $null
    foreach ($record in @($row, $row['characreate'])) {
        if ($record -isnot [Collections.IDictionary]) { continue }
        foreach ($field in 'avatar','portrait','thumbnail','avatar_image','character_image','player_avatar','icon') {
            $photo = Read-Portrait $record[$field]
            if ($photo) { break }
        }
        if ($photo) { break }
    }
    if (!$photo) {
        $source = Tr 'Local'
        foreach ($ext in 'png','jpg','jpeg') {
            $photo = Read-LocalPortrait ([IO.Path]::ChangeExtension($path, "$slot.$ext"))
            if ($photo) { break }
        }
    }
    if (!$photo) {
        $source = Tr 'Rendered'
        foreach ($folder in '.c\p','character-cache\portraits') {
            $photo = Read-LocalPortrait (Join-Path $env:BP_STUDIO_HOME "$folder\$digest-$slot$($modState.suffix).png")
            if ($photo) { break }
        }
    }
    $symbol = ''
    if (!$photo) { $source = Tr 'Missing'; $symbol = [string][char]0xE77B }
    $name = $row['name']
    if ($name -isnot [string] -or !$name.Trim()) { $name = Tr 'Unnamed' }
    return [pscustomobject]@{ Photo=$photo; Symbol=$symbol; Slot=((Tr 'Slot') -f $slot); Label=$name.Trim(); Source=$source }
}

function Update-CharacterList {
    $choice = $ui.CharacterChoice
    $previous = $choice.SelectedIndex
    $previousDigest = $rosterState.digest
    $choice.Items.Clear()
    $rosterState.count = 0
    $rosterState.digest = ''
    $path = $ui.SavePath.Text.Trim().Trim('"')
    $hint = Tr 'SelectFirst'
    if ([IO.File]::Exists($path)) {
        try {
            $file = [IO.File]::OpenRead($path)
            try {
                $hash = [Security.Cryptography.SHA256]::Create()
                try { $digest = [BitConverter]::ToString($hash.ComputeHash($file)).Replace('-','').ToLowerInvariant() }
                finally { $hash.Dispose() }
                $file.Position = 0
                $reader = [IO.StreamReader]::new($file, [Text.Encoding]::UTF8, $true)
                try { $roster = $rosterJson.DeserializeObject($reader.ReadToEnd()) }
                finally { $reader.Dispose() }
            } finally { $file.Dispose() }
            $rows = @()
            if ($roster -is [Collections.IDictionary]) {
                if ($roster.ContainsKey('gender') -and $roster.ContainsKey('face_type')) {
                    $rows = @($roster)
                } else {
                    $entries = $roster['characters']
                    if (!$roster.ContainsKey('characters')) { $entries = @($roster) }
                    $rows = @($entries | Where-Object {
                        $_ -is [Collections.IDictionary] -and $_['characreate'] -is [Collections.IDictionary]
                    })
                }
            }
            if (!$rows.Count) { throw (Tr 'InvalidSave') }
            if ($rows.Count -gt 1) {
                [void]$choice.Items.Add([pscustomobject]@{
                    Photo=$null; Symbol=[string][char]0xE716; Slot=(Tr 'AllHint')
                    Label=(Tr 'All'); Source=((Tr 'Count') -f $rows.Count)
                })
            }
            for ($i = 0; $i -lt $rows.Count; $i++) {
                [void]$choice.Items.Add((Get-CharacterCard $rows[$i] $path $digest ($i+1)))
            }
            $hint = (Tr 'Hint') -f $rows.Count, ([IO.File]::GetLastWriteTime($path).ToString('yyyy-MM-dd HH:mm'))
            $choice.SelectedIndex = if ($previousDigest -eq $digest -and $previous -ge 0) { $previous } else { 0 }
            $rosterState.digest = $digest
            $rosterState.count = $rows.Count
        } catch {
            $choice.Items.Clear()
            $hint = Tr 'BadSave'
        }
    }
    $ui.RosterHint.Text = $hint
    $choice.Visibility = if ($rosterState.count) { 'Visible' } else { 'Collapsed' }
    $ui.PortraitBar.Visibility = $choice.Visibility
}

function New-StudioProcessInfo($save, $scriptFile, $actions) {
    $blender = Full-File $ui.BlenderPath.Text (Tr 'BlenderFile')
    $umodel = Full-File $ui.UModelPath.Text (Tr 'UModelFile')
    $paks = Find-Paks @($ui.PaksPath.Text.Trim().Trim('"'))
    if (!$paks) { throw (Tr 'PaksError') }
    $key = $ui.Key.Password.Trim()
    if ($key -and $key -notmatch '^(?:0x)?[0-9a-f]{64}$') { throw (Tr 'KeyError') }
    Save-ToolPaths $blender $umodel $paks ([bool]$ui.Outlines.IsChecked) ([bool]$ui.Accessories.IsChecked) ([bool]$ui.Daylight.IsChecked) `
        -skinOutlineScale $ui.SkinOutlineScale.Value -clothOutlineScale $ui.ClothOutlineScale.Value
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $blender
    $info.Arguments = '--background --factory-startup --disable-autoexec --python-exit-code 1 --python "' + $scriptFile + '" -- "' + $save + '"'
    $info.WorkingDirectory = $studioScripts
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.RedirectStandardInput = $true
    $info.StandardOutputEncoding = [Text.Encoding]::UTF8
    $info.StandardErrorEncoding = [Text.Encoding]::UTF8
    Update-ModList
    $info.EnvironmentVariables['BP_USE_MODS'] = if ($ui.UseMods.IsChecked) { '1' } else { '0' }
    $info.EnvironmentVariables['BP_PREVIEW_MOD_SUFFIX'] = $modState.suffix
    $info.EnvironmentVariables['BP_PAK_DIR'] = $paks
    $info.EnvironmentVariables['BP_UMODEL'] = $umodel
    $info.EnvironmentVariables['BP_EXPORT_VRC'] = if ($ui.ExportVRC.IsChecked) { '1' } else { '0' }
    $info.EnvironmentVariables['BP_FIXED_GAZE'] = if ($ui.FixedGaze.IsChecked) { '1' } else { '0' }
    $info.EnvironmentVariables['BP_GAME_ACTIONS'] = if ($actions) { '1' } else { '0' }
    $info.EnvironmentVariables['BP_ACCESSORIES'] = if ($ui.Accessories.IsChecked) { '1' } else { '0' }
    $info.EnvironmentVariables['BP_CREATION_DAYLIGHT'] = if ($ui.Daylight.IsChecked) { '1' } else { '0' }
    $info.EnvironmentVariables['BP_OUTLINE'] = if ($ui.Outlines.IsChecked) { '1' } else { '0' }
    $info.EnvironmentVariables['BP_SKIN_OUTLINE_SCALE'] = $ui.SkinOutlineScale.Value.ToString('0.00', [Globalization.CultureInfo]::InvariantCulture)
    $info.EnvironmentVariables['BP_CLOTH_OUTLINE_SCALE'] = $ui.ClothOutlineScale.Value.ToString('0.00', [Globalization.CultureInfo]::InvariantCulture)
    $info.EnvironmentVariables['BP_STUDIO_GUI'] = '1'
    $info.EnvironmentVariables['BP_DEPENDENCY_PROMPT'] = '0'
    $info.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $info.EnvironmentVariables['PYTHONUNBUFFERED'] = '1'
    if ($key) { $info.EnvironmentVariables['BP_CHARACTER_KEY'] = $key }
    return $info
}

function Start-Export([bool]$portraits) {
    if ($jobState.process -or $update.job -or $update.installed) { return }
    [void]$feedback.log.Clear()
    $ui.Log.Clear()
    $feedback.save = ''
    $feedback.outlines = [bool]$ui.Outlines.IsChecked
    $ui.Feedback.IsEnabled = $true
    $ui.SendFeedback.IsEnabled = !$upload.task
    $fromBlend = [bool]$ui.FromBlend.IsChecked
    if ($fromBlend) {
        $save = Full-File $ui.BlendPath.Text (Tr 'BlendFile')
        if ([IO.Path]::GetExtension($save) -ne '.blend') { throw ((Tr 'Invalid') -f (Tr 'BlendFile')) }
        $actions = $ui.BlendActions.IsChecked
    } else {
        $actions = $ui.GameActions.IsChecked
        $save = Full-File $ui.SavePath.Text (Tr 'Json')
        if ([IO.Path]::GetExtension($save) -ne '.json') { throw (Tr 'Ext') }
        if (!$rosterState.count) { throw (Tr 'InvalidSave') }
        $feedback.save = $save
    }
    $scriptFile = Join-Path $studioScripts 'character.py'
    $info = New-StudioProcessInfo $save $scriptFile $actions
    $blender = $info.FileName
    if ($fromBlend) {
        $info.Arguments += ' --from-blend'
    } else {
        if ($ui.CharacterChoice.SelectedIndex -lt 0) { throw (Tr 'InvalidSave') }
        $index = if ($rosterState.count -eq 1) { 1 } else { $ui.CharacterChoice.SelectedIndex }
        if ($portraits) { $info.Arguments += " --portraits-only" }
        if ($index -gt 0) {
            $info.Arguments += " --character $index --save-sha256 $($rosterState.digest)"
        } elseif ($portraits) {
            $info.Arguments += " --save-sha256 $($rosterState.digest)"
        }
    }
    $process = [Diagnostics.Process]::Start($info)
    $process.StandardInput.Close()
    $ui.Key.Clear()
    $jobState.process = $process
    $jobState.blender = $blender
    $jobState.cancelled = $false
    $jobState.streams = @(
        @{reader=$process.StandardOutput; task=$process.StandardOutput.ReadLineAsync()}
        @{reader=$process.StandardError; task=$process.StandardError.ReadLineAsync()}
    )
    $jobState.portraits = $portraits
    $jobState.rendered = 0
    $ui.Language.IsEnabled = $false
    if (!$portraits) {
        $ui.OpenModel.Visibility = 'Collapsed'
        $ui.Models.Visibility = 'Collapsed'
        $ui.Models.Items.Clear()
    }
    $ui.Log.Clear()
    $ui.Status.Text = if ($portraits) { Tr '生成角色头像' } else { Tr 'Starting' }
    $jobState.character = ''
    $ui.ProgressCount.Text = ''
    $ui.Progress.Value = 0
    $ui.Progress.IsIndeterminate = $true
    $ui.Inputs.IsEnabled = $false
    $ui.Start.IsEnabled = $false
    $ui.CheckUpdate.IsEnabled = $false
    $ui.Cancel.IsEnabled = $true
    $ui.Cancel.Visibility = 'Visible'
    $timer.Start()
}

function Open-SelectedModel {
    $item = $ui.Models.SelectedItem
    if (!$item) { return }
    try {
        if (![IO.File]::Exists($item.FullName)) { throw (Tr 'Moved') }
        if ($item.FullName.EndsWith('.unitypackage')) {
            Start-Process -FilePath explorer.exe -ArgumentList ('/select,"' + $item.FullName + '"')
            return
        }
        Start-Process -FilePath $jobState.blender -ArgumentList ('"' + $item.FullName + '"')
    } catch { Show-Problem $_.Exception.Message }
}

$feedbackEndpoint = $null
try {
    $feedbackConfig = Get-Content -LiteralPath (Join-Path $studioScripts 'feedback-config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($feedbackConfig.endpoint -and ([Uri]$feedbackConfig.endpoint).Scheme -eq 'https') {
        $feedbackEndpoint = [Uri]$feedbackConfig.endpoint
        $ui.SendFeedback.Visibility = 'Visible'
    }
} catch { Write-Verbose '反馈接收地址不可用。' }
$upload = @{ client=$null; task=$null }
$uploadTimer = New-Object Windows.Threading.DispatcherTimer
$uploadTimer.Interval = [TimeSpan]::FromMilliseconds(250)
$uploadTimer.Add_Tick({
    if (!$upload.task.IsCompleted) { return }
    $uploadTimer.Stop()
    try {
        $receipt = [Text.Encoding]::UTF8.GetString($upload.task.GetAwaiter().GetResult()) | ConvertFrom-Json
        $receiptId = [Guid]::Empty
        if (![Guid]::TryParse([string]$receipt.id, [ref]$receiptId)) { throw (Tr 'ReceiptError') }
        $ui.Receipt.Text = (Tr 'Received') -f $receipt.id
    } catch { $ui.Receipt.Text = (Tr 'NotSent') -f $_.Exception.GetBaseException().Message }
    finally {
        $upload.client.Dispose()
        $upload.task = $null
        $ui.SendFeedback.IsEnabled = $true
    }
})

function Submit-Feedback([bool]$online) {
    $stage = $null
    $zip = $null
    try {
        if ($online) {
            $uri = $feedbackEndpoint
        }
        $includeSave = $false
        if ($feedback.save) {
            $action = if ($online) { (Tr 'Online') -f $uri.Host } else { (Tr 'Offline') }
            $choice = [Windows.MessageBox]::Show($window, ((Tr 'AskSave') -f $action,[IO.Path]::GetFileName($feedback.save)), (Tr 'Contents'), 'YesNoCancel', 'Question')
            if ($choice -eq 'Cancel') { return }
            $includeSave = $choice -eq 'Yes'
        }
        if (!$online) {
            $dialog = New-Object Microsoft.Win32.SaveFileDialog
            $dialog.Filter = (Tr 'Zip') + ' ZIP|*.zip'
            $dialog.FileName = 'BP-feedback-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.zip'
            if ($dialog.ShowDialog($window) -ne $true) { return }
        }
        $id = [Guid]::NewGuid().ToString('N')
        $stage = [IO.Directory]::CreateDirectory((Join-Path ([IO.Path]::GetTempPath()) $id)).FullName
        $destination = if ($online) { [IO.Path]::GetTempPath() } else { [IO.Path]::GetDirectoryName($dialog.FileName) }
        $zip = Join-Path $destination ($id + '.tmp')
        $report = "工具版本 $version`r`n描边 $($feedback.outlines)`r`n$($ui.Status.Text)`r`n`r`n$($feedback.log.ToString())"
        [IO.File]::WriteAllText((Join-Path $stage 'export.log'), $report, [Text.Encoding]::UTF8)
        if ($includeSave) { [IO.File]::Copy($feedback.save, (Join-Path $stage 'save.json')) }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::CreateFromDirectory($stage, $zip)
        if ($online) {
            if ((Get-Item -LiteralPath $zip).Length -gt 5MB) { throw (Tr 'Large') }
            $upload.client = New-Object Net.WebClient
            $upload.client.Headers['Content-Type'] = 'application/zip'
            $upload.task = $upload.client.UploadDataTaskAsync($uri, 'POST', [IO.File]::ReadAllBytes($zip))
            $ui.SendFeedback.IsEnabled = $false
            $ui.Receipt.Text = (Tr 'Sending')
            $uploadTimer.Start()
            return
        }
        if ([IO.File]::Exists($dialog.FileName)) { [IO.File]::Replace($zip, $dialog.FileName, $null) }
        else { [IO.File]::Move($zip, $dialog.FileName) }
        [void][Windows.MessageBox]::Show($window, "$(Tr 'ReportSaved')`n$($dialog.FileName)", (Tr 'Zip'), 'OK', 'Information')
    } catch { Show-Problem $_.Exception.Message }
    finally {
        if ($stage) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
        if ($zip) { Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue }
    }
}
$ui.Feedback.Add_Click({ Submit-Feedback $false })
$ui.SendFeedback.Add_Click({ Submit-Feedback $true })

$ui.FromBlend.Add_Checked({
    $jobState.saveVRC = $ui.ExportVRC.IsChecked
    $ui.ExportVRC.IsChecked = $true
    $ui.Start.SetResourceReference([Windows.Controls.ContentControl]::ContentProperty, 'T.BlendStart')
})
$ui.FromSave.Add_Checked({
    $ui.ExportVRC.IsChecked = $jobState.saveVRC
    $ui.Start.SetResourceReference([Windows.Controls.ContentControl]::ContentProperty, 'T.Start')
})
$ui.BrowseBlend.Add_Click({ Browse-File $ui.BlendPath (Tr 'BrowseBlend') ((Tr 'BlendFile') + '|*.blend') })
$ui.SavePath.Add_TextChanged({ Update-CharacterList })
$ui.BrowseSave.Add_Click({ Browse-File $ui.SavePath (Tr 'SelectSave') ((Tr 'Json') + '|*.json') })
$ui.BrowseBlender.Add_Click({ Browse-File $ui.BlenderPath (Tr 'SelectBlender') 'Blender|blender.exe' })
$ui.BrowseUModel.Add_Click({ Browse-File $ui.UModelPath (Tr 'SelectUModel') 'UModel|umodel*.exe' })
$ui.UseMods.Add_Click({
    if ($modsFile) {
        try {
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($modsFile))
            [IO.File]::WriteAllText($modsFile, [string][int][bool]$ui.UseMods.IsChecked)
        } catch { Write-Verbose $_ }
    }
    Update-ModList
    Update-CharacterList
})
$ui.RefreshMods.Add_Click({ Update-ModList; Update-CharacterList })
$ui.PaksPath.Add_LostFocus({ Update-ModList; Update-CharacterList })
$ui.BrowsePaks.Add_Click({
    $dialog = New-Object Microsoft.Win32.OpenFileDialog
    $dialog.Title = (Tr 'SelectPaks')
    $dialog.Filter = (Tr 'Pak') + '|*.pak'
    if ($dialog.ShowDialog($window) -eq $true) {
        $ui.PaksPath.Text = Find-Paks @([IO.Path]::GetDirectoryName($dialog.FileName))
        Update-ModList
        Update-CharacterList
    }
})
function Invoke-StudioJob([bool]$preview) {
    try { Start-Export $preview } catch {
        Add-LogLine $_.Exception.Message
        Add-LogLine "$($_.InvocationInfo.ScriptName) ($($_.InvocationInfo.ScriptLineNumber)) $($_.InvocationInfo.MyCommand.Name)"
        $ui.Details.IsExpanded = $true
        $ui.Progress.Value = 0
        $ui.ProgressCount.Text = ''
        $jobState.status = 'StartError'
        $ui.Status.Text = Tr 'StartError'
        $ui.Settings.IsExpanded = $true
        Show-Problem $_.Exception.Message
    }
}
$ui.Wardrobe.Add_Click({
    try { & (Join-Path $studioScripts 'ui\wardrobe.ps1') }
    catch { Show-Problem $_.Exception.Message }
})
$ui.Start.Add_Click({ Invoke-StudioJob $false })
$ui.Preview.Add_Click({ Invoke-StudioJob $true })
$ui.Cancel.Add_Click({
    if (!$jobState.process -or $jobState.process.HasExited) { return }
    if ([Windows.MessageBox]::Show($window, (Tr 'StopQuestion'), (Tr 'Cancel'), 'YesNo', 'Question') -ne 'Yes') { return }
    if (!$jobState.process -or $jobState.process.HasExited) { return }
    try {
        $kill = Start-Process -FilePath (Join-Path ([Environment]::SystemDirectory) 'taskkill.exe') -ArgumentList "/T /F /PID $($jobState.process.Id)" -WindowStyle Hidden -Wait -PassThru
        if ($kill.ExitCode -ne 0) { throw (Tr 'StopError') }
        $jobState.cancelled = $true
        $ui.Status.Text = (Tr 'Stopping')
        $ui.Cancel.IsEnabled = $false
    } catch { Show-Problem $_.Exception.Message }
})
$ui.OpenModel.Add_Click({ Open-SelectedModel })
function Format-StudioNote([string]$note) {
    if ($note -match '^多个 MOD 替换 (.+)，优先使用 (.+)$') {
        return (Tr 'ModConflict') -f $Matches[1],$Matches[2]
    }
    if ($note -match '^(.+)：染色饱和度和明度调整尚未验证$') {
        return (Tr 'DyeNote') -f $Matches[1]
    }
    if ($note -match '^游戏动作库：(\d+) 项未导出或缺少资源，(\d+) 项含未匹配轨道') {
        return (Tr 'MotionNote') -f $Matches[1],$Matches[2]
    }
    return $note
}
function Update-Result {
    $item = $ui.Models.SelectedItem
    $ui.ResultPlugins.Visibility = if ($item -and [IO.Path]::GetExtension($item.FullName) -eq '.blend') { 'Visible' } else { 'Collapsed' }
    $ui.OpenModel.Content = if ($item -and $item.FullName.EndsWith('.unitypackage')) { (Tr 'Locate') } else { (Tr 'Open') }
    if ($item -and $item.Warnings.Count) {
        $ui.Quality.Text = ($item.Warnings | ForEach-Object { Format-StudioNote $_ }) -join [Environment]::NewLine
        $ui.Quality.Visibility = 'Visible'
    } else {
        $ui.Quality.Text = ''
        $ui.Quality.Visibility = 'Collapsed'
    }
}
$ui.Models.Add_SelectionChanged({ Update-Result })
$ui.Models.Add_MouseDoubleClick({ Open-SelectedModel })
$ui.OpenFolder.Add_Click({
    try { Start-Process -FilePath explorer.exe -ArgumentList ('"' + $outputFolder + '"') }
    catch { Show-Problem $_.Exception.Message }
})
$window.Add_Closing({
    param($sender, $event)
    if ($upload.task) {
        $event.Cancel = $true
        Show-Problem (Tr 'WaitSend')
        return
    }
    if ($update.job) {
        if ($update.action -eq 'install') {
            $event.Cancel = $true
            Show-Problem (Tr 'WaitInstall')
            return
        }
        $updateTimer.Stop()
        Remove-Job -Job $update.job -Force
        $update.job = $null
    }
    if ($jobState.process) {
        $event.Cancel = $true
        Show-Problem (Tr 'WaitExport')
    }
})
if ($ui.BlendPath.Text) { $ui.FromBlend.IsChecked = $true }
$ui.Language.SelectedIndex = $preferred
Set-StudioLanguage $preferred
$ui.Language.Add_SelectionChanged({
    $index = $ui.Language.SelectedIndex
    if ($index -lt 0) { return }
    Set-StudioLanguage $index
    if ($languageFile) {
        try {
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($languageFile))
            [IO.File]::WriteAllText($languageFile,$codes[$index])
        } catch { Write-Verbose $_ }
    }
})
$ui.License.Add_Click({
    try { Start-Process notepad.exe -ArgumentList ('"' + (Join-Path $studioScripts 'LICENSE') + '"') }
    catch { Show-Problem $_.Exception.Message }
})
[void]$window.ShowDialog()
