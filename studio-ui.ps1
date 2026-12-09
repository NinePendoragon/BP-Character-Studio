param([hashtable]$Paths)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework
[xml]$layout = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'studio.xaml'))
$reader = New-Object System.Xml.XmlNodeReader $layout
try { $window = [Windows.Markup.XamlReader]::Load($reader) } finally { $reader.Close() }
$ui = @{}
foreach ($control in $layout.SelectNodes('//*[@*[local-name()="Name"]]')) {
    $name = $control.GetAttribute('Name', 'http://schemas.microsoft.com/winfx/2006/xaml')
    $ui[$name] = $window.FindName($name)
}
$outputFolder = Join-Path $env:BP_STUDIO_HOME 'output'
$ui.SavePath.Text = [string]$env:BP_SAVE
$ui.BlenderPath.Text = [string]$Paths.blender
$ui.UModelPath.Text = [string]$Paths.umodel
$ui.PaksPath.Text = [string]$Paths.paks
$ui.Settings.IsExpanded = !($Paths.blender -and $Paths.umodel -and $Paths.paks)
$ui.Outlines.IsChecked = if ($env:BP_OUTLINE -in '0','1') {
    $env:BP_OUTLINE -eq '1'
} elseif ($saved.outlines -is [bool]) {
    $saved.outlines
} else { $true }
$ui.OpenFolder.IsEnabled = [IO.Directory]::Exists($outputFolder)
$jobState = @{ process=$null; streams=@(); cancelled=$false; blender='' }
$timer = New-Object Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(125)

$update = @{ job=$null; release=$null; action=''; installed=$false }
$version = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'VERSION')).Trim()
$window.Title = "BP Character Studio · $version"
$updateTimer = New-Object Windows.Threading.DispatcherTimer
$updateTimer.Interval = [TimeSpan]::FromMilliseconds(250)

function Restart-Studio {
    Start-Process -FilePath (Join-Path $env:BP_STUDIO_HOME 'BP-Character-Studio.exe') -ErrorAction Stop
    $window.Close()
}

$ui.CheckUpdate.Add_Click({
    if ($jobState.process -or $update.job) { return }
    try {
        if ($update.installed) { Restart-Studio; return }
        $action = if ($update.release) { 'install' } else { 'check' }
        $worker = Join-Path $PSScriptRoot 'studio-update.ps1'
        $update.job = Start-Job -ArgumentList $worker,$action,$env:BP_STUDIO_HOME,$version,$update.release -ScriptBlock {
            param($worker, $action, $rootDir, $installedTag, $release)
            $ErrorActionPreference = 'Stop'
            . $worker
            if ($action -eq 'check') { Find-StudioRelease $installedTag }
            else { Receive-StudioUpdate $rootDir $release }
        }
        $update.action = $action
        $ui.CheckUpdate.IsEnabled = $false
        $ui.Start.IsEnabled = $false
        $ui.UpdateStatus.Text = if ($action -eq 'check') { '正在检查 GitHub Releases…' } else { "正在下载并校验 $($update.release.Tag)…" }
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
        if ($job.State -ne 'Completed') { throw '更新任务已中断，可以重试。' }
        if ($update.action -eq 'check') {
            $update.release = $result
            if ($result) {
                $ui.UpdateStatus.Text = "当前 $version，可更新到 $($result.Tag)。"
                $ui.CheckUpdate.Content = '更新并重启'
            } else {
                $ui.UpdateStatus.Text = "当前 $version，已是此发布通道的最新版本。"
            }
        } else {
            $update.installed = $true
            $ui.CheckUpdate.Content = '重启工具'
            $ui.UpdateStatus.Text = "$($update.release.Tag) 已安装，重新打开后生效。"
        }
    } catch {
        $ui.UpdateStatus.Text = "更新失败：$($_.Exception.Message)"
        $ui.CheckUpdate.Content = '重新检查'
        $update.release = $null
    } finally {
        Remove-Job -Job $job -Force
        $update.job = $null
        $ui.CheckUpdate.IsEnabled = $true
        $ui.Start.IsEnabled = !$update.installed
    }
    if ($update.installed) {
        try { Restart-Studio } catch { Show-Problem "新版本已安装。请重新打开 BP-Character-Studio.exe。" }
    }
})

function Browse-File($box, $title, $filter) {
    $dialog = New-Object Microsoft.Win32.OpenFileDialog
    $dialog.Title = $title
    $dialog.Filter = $filter
    if ($dialog.ShowDialog($window) -eq $true) { $box.Text = $dialog.FileName }
}
function Show-Problem($message) {
    [void][Windows.MessageBox]::Show($window, $message, '角色模型导出', 'OK', 'Warning')
}
function Full-File($value, $label) {
    $value = $value.Trim().Trim('"')
    if (!$value -or ![IO.File]::Exists($value)) { throw "请选择有效的$label。" }
    return [IO.Path]::GetFullPath($value)
}

function Add-LogLine([string]$line) {
    # Only accept a saved model inside this exporter's output directory.
    if ($line.StartsWith('BP_STUDIO_MODEL ')) {
        try {
            $result = $line.Substring(16) | ConvertFrom-Json -ErrorAction Stop
            $path = $result.path
        } catch { $path = $null }
        if ($path -is [string] -and [IO.File]::Exists($path) -and [IO.Path]::GetExtension($path) -eq '.blend' -and
            [IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($path)) -eq $outputFolder) {
            $notes = @($result.warnings | Where-Object { $_ -is [string] })
            $name = [IO.Path]::GetFileName($path)
            $state = if ($name -like '*-outline-on.blend') { '描边已开启' } else { '描边已关闭' }
            $name = "$state  ·  $name"
            $summary = if ($notes.Count) { "$name  ·  $($notes.Count) 项提示" } else { $name }
            $item = [pscustomobject]@{FullName=$path; Name=$summary; Warnings=$notes}
            [void]$ui.Models.Items.Add($item)
            $ui.Models.SelectedItem = $item
            $ui.Models.Visibility = 'Visible'
            $ui.OpenModel.Visibility = 'Visible'
            $ui.OpenFolder.IsEnabled = $true
            $line = "已保存 $($item.Name)"
        }
    }
    $line = $line -replace '(?i)(?:0x)?[0-9a-f]{64}', '[密钥已隐藏]'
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
    $ui.Progress.Visibility = 'Collapsed'
    $count = $ui.Models.Items.Count
    if ($jobState.cancelled) { $ui.Status.Text = "导出已取消，已保存 $count 个模型。" }
    elseif ($exitCode -eq 0 -and $count -gt 0) { $ui.Status.Text = "导出完成，共 $count 个模型。" }
    else {
        $ui.Status.Text = "导出未完成（退出码 $exitCode），已保存 $count 个模型。请查看运行日志。"
        $ui.Details.IsExpanded = $true
    }
}

$timer.Add_Tick({
    foreach ($stream in $jobState.streams) {
        for ($i=0; $i -lt 120 -and $null -ne $stream.task -and $stream.task.IsCompleted; $i++) {
            if ($stream.task.IsFaulted) {
                Add-LogLine "无法读取导出日志。"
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

function Start-Export {
    if ($jobState.process -or $update.job -or $update.installed) { return }
    $save = Full-File $ui.SavePath.Text '角色存档 JSON'
    if ([IO.Path]::GetExtension($save) -ne '.json') { throw '请选择 JSON 格式的角色存档。' }
    $blender = Full-File $ui.BlenderPath.Text ' Blender 可执行文件'
    $umodel = Full-File $ui.UModelPath.Text ' UModel 可执行文件'
    $paks = Find-Paks @($ui.PaksPath.Text.Trim().Trim('"'))
    if (!$paks) { throw '请选择包含 .pak 文件的蓝色协议游戏包目录。' }
    $key = $ui.Key.Password.Trim()
    if ($key -and $key -notmatch '^(?:0x)?[0-9a-f]{64}$') { throw 'AES 密钥应为 64 位十六进制，可带 0x 前缀。' }
    Save-ToolPaths $blender $umodel $paks ([bool]$ui.Outlines.IsChecked)
    $scriptFile = Join-Path $PSScriptRoot 'character.py'
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $blender
    $info.Arguments = '--background --factory-startup --python-exit-code 1 --python "' + $scriptFile + '" -- "' + $save + '"'
    $info.WorkingDirectory = $PSScriptRoot
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.RedirectStandardInput = $true
    $info.StandardOutputEncoding = [Text.Encoding]::UTF8
    $info.StandardErrorEncoding = [Text.Encoding]::UTF8
    $info.EnvironmentVariables['BP_PAK_DIR'] = $paks
    $info.EnvironmentVariables['BP_UMODEL'] = $umodel
    $info.EnvironmentVariables['BP_OUTLINE'] = if ($ui.Outlines.IsChecked) { '1' } else { '0' }
    $info.EnvironmentVariables['BP_STUDIO_GUI'] = '1'
    $info.EnvironmentVariables['BP_DEPENDENCY_PROMPT'] = '0'
    $info.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
    $info.EnvironmentVariables['PYTHONUNBUFFERED'] = '1'
    if ($key) { $info.EnvironmentVariables['BP_CHARACTER_KEY'] = $key }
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
    $ui.OpenModel.Visibility = 'Collapsed'
    $ui.Models.Visibility = 'Collapsed'
    $ui.Models.Items.Clear()
    $ui.Log.Clear()
    $ui.Status.Text = '正在从存档生成模型…'
    $ui.Progress.Visibility = 'Visible'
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
        if (![IO.File]::Exists($item.FullName)) { throw '模型文件已移动或删除。' }
        Start-Process -FilePath $jobState.blender -ArgumentList ('"' + $item.FullName + '"')
    } catch { Show-Problem $_.Exception.Message }
}

$ui.BrowseSave.Add_Click({ Browse-File $ui.SavePath '选择角色存档' '角色存档|*.json' })
$ui.BrowseBlender.Add_Click({ Browse-File $ui.BlenderPath '选择 Blender' 'Blender|blender.exe' })
$ui.BrowseUModel.Add_Click({ Browse-File $ui.UModelPath '选择 UModel' 'UModel|umodel*.exe' })
$ui.BrowsePaks.Add_Click({
    $dialog = New-Object Microsoft.Win32.OpenFileDialog
    $dialog.Title = '选择游戏 Content\Paks 内的任一 .pak 文件'
    $dialog.Filter = '游戏包|*.pak'
    if ($dialog.ShowDialog($window) -eq $true) { $ui.PaksPath.Text = [IO.Path]::GetDirectoryName($dialog.FileName) }
})
$ui.Start.Add_Click({
    try { Start-Export } catch {
        $ui.Status.Text = '启动导出失败'
        $ui.Settings.IsExpanded = $true
        Show-Problem $_.Exception.Message
    }
})
$ui.Cancel.Add_Click({
    if (!$jobState.process -or $jobState.process.HasExited) { return }
    if ([Windows.MessageBox]::Show($window, '要停止当前导出吗？正在写入的模型可能不完整。', '取消导出', 'YesNo', 'Question') -ne 'Yes') { return }
    if (!$jobState.process -or $jobState.process.HasExited) { return }
    try {
        $kill = Start-Process -FilePath (Join-Path ([Environment]::SystemDirectory) 'taskkill.exe') -ArgumentList "/T /F /PID $($jobState.process.Id)" -WindowStyle Hidden -Wait -PassThru
        if ($kill.ExitCode -ne 0) { throw '未能停止导出进程。' }
        $jobState.cancelled = $true
        $ui.Cancel.IsEnabled = $false
    } catch { Show-Problem $_.Exception.Message }
})
$ui.OpenModel.Add_Click({ Open-SelectedModel })
$ui.Models.Add_SelectionChanged({
    $item = $ui.Models.SelectedItem
    if ($item -and $item.Warnings.Count) {
        $ui.Quality.Text = $item.Warnings -join [Environment]::NewLine
        $ui.Quality.Visibility = 'Visible'
    } else {
        $ui.Quality.Text = ''
        $ui.Quality.Visibility = 'Collapsed'
    }
})
$ui.Models.Add_MouseDoubleClick({ Open-SelectedModel })
$ui.OpenFolder.Add_Click({
    try { Start-Process -FilePath explorer.exe -ArgumentList ('"' + $outputFolder + '"') }
    catch { Show-Problem $_.Exception.Message }
})
$window.Add_Closing({
    param($sender, $event)
    if ($update.job) {
        if ($update.action -eq 'install') {
            $event.Cancel = $true
            Show-Problem '正在安装更新，请稍候。'
            return
        }
        $updateTimer.Stop()
        Remove-Job -Job $update.job -Force
        $update.job = $null
    }
    if ($jobState.process) {
        $event.Cancel = $true
        Show-Problem '正在导出。请等待导出结束，或先点击“取消导出”。'
    }
})
[void]$window.ShowDialog()
