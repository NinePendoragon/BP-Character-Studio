param([hashtable]$Paths)
$ErrorActionPreference = 'Stop'
$studioScripts = $PSScriptRoot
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
$ui.SavePath.Text = [string]$env:BP_SAVE
$ui.BlenderPath.Text = [string]$Paths.blender
$ui.UModelPath.Text = [string]$Paths.umodel
$ui.PaksPath.Text = [string]$Paths.paks
$ui.Settings.IsExpanded = !($Paths.blender -and $Paths.umodel -and $Paths.paks)
$ui.ExportVRC.IsChecked = $env:BP_EXPORT_VRC -eq '1'
$ui.GameActions.IsChecked = $env:BP_GAME_ACTIONS -eq '1'
$ui.Accessories.IsChecked = if ($env:BP_ACCESSORIES -in '0','1') {
    $env:BP_ACCESSORIES -eq '1'
} else { $saved.accessories -eq $true }
$ui.Outlines.IsChecked = if ($env:BP_OUTLINE -in '0','1') {
    $env:BP_OUTLINE -eq '1'
} elseif ($saved.outlines -is [bool]) {
    $saved.outlines
} else { $true }
$ui.OpenFolder.IsEnabled = [IO.Directory]::Exists($outputFolder)
$jobState = @{ process=$null; streams=@(); cancelled=$false; blender=''; character='' }
$feedback = @{ log=(New-Object Text.StringBuilder); save=''; outlines=$false }
$timer = New-Object Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(125)

$update = @{ job=$null; release=$null; action=''; installed=$false }
$version = [IO.File]::ReadAllText((Join-Path $studioScripts 'VERSION')).Trim()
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
        $worker = Join-Path $studioScripts 'studio-update.ps1'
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
    if ($dialog.ShowDialog($window) -eq $true) {
        if ($box -eq $ui.SavePath -and $box.Text -ceq $dialog.FileName) { Update-CharacterList }
        else { $box.Text = $dialog.FileName }
    }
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
    $prefix = 'BP_STUDIO_PROGRESS '
    if ($line.StartsWith($prefix)) {
        try {
            $event = $line.Substring($prefix.Length) | ConvertFrom-Json -ErrorAction Stop
            if ($event.stage -and !$jobState.cancelled) {
                if ($event.character) { $jobState.character = "角色 $($event.character) · " }
                $ui.Status.Text = $jobState.character + $event.stage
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
            $name = [IO.Path]::GetFileName($path)
            $state = if ($path.EndsWith('.unitypackage')) { 'VRChat PC 试穿包' } elseif ($name -like '*-outline-on.blend') { '描边已开启' } else { '描边已关闭' }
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
    $count = $ui.Models.Items.Count
    if ($jobState.cancelled) { $ui.Status.Text = "导出已取消，已保存 $count 个文件。" }
    elseif ($exitCode -eq 0 -and $count -gt 0) {
        $ui.Progress.Value = 100
        $ui.Status.Text = "导出完成，共 $count 个文件。"
    }
    else {
        $ui.Status.Text = "导出未完成（退出码 $exitCode），已保存 $count 个文件。请查看运行日志。"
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

Add-Type -AssemblyName System.Web.Extensions
$rosterJson = New-Object System.Web.Script.Serialization.JavaScriptSerializer
$rosterJson.MaxJsonLength = [int]::MaxValue
$rosterState = @{ digest=''; count=0 }

function Update-CharacterList {
    $choice = $ui.CharacterChoice
    $choice.Items.Clear()
    $choice.IsEnabled = $false
    $rosterState.count = 0
    $rosterState.digest = ''
    $path = $ui.SavePath.Text.Trim().Trim('"')
    $hint = '请先选择角色存档'
    if ([IO.File]::Exists($path)) {
        try {
            $file = [IO.File]::OpenRead($path)
            try {
                $hash = [Security.Cryptography.SHA256]::Create()
                try { $digest = [BitConverter]::ToString($hash.ComputeHash($file)).Replace('-','') }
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
            if (!$rows.Count) { throw '存档中没有可导出的角色外观' }
            if ($rows.Count -gt 1) { [void]$choice.Items.Add("全部角色（$($rows.Count) 个）") }
            for ($i = 0; $i -lt $rows.Count; $i++) {
                $label = "角色 $($i + 1)"
                $name = $rows[$i]['name']
                if ($name -is [string] -and $name.Trim()) { $label += " · $($name.Trim())" }
                [void]$choice.Items.Add($label)
            }
            $rosterState.digest = $digest
            $rosterState.count = $rows.Count
            $choice.IsEnabled = $rows.Count -gt 1
        } catch {
            $choice.Items.Clear()
            $hint = '无法读取角色列表，请检查存档 JSON'
        }
    }
    if (!$rosterState.count) { [void]$choice.Items.Add($hint) }
    $choice.SelectedIndex = 0
}

function Start-Export {
    if ($jobState.process -or $update.job -or $update.installed) { return }
    [void]$feedback.log.Clear()
    $ui.Log.Clear()
    $feedback.save = ''
    $feedback.outlines = [bool]$ui.Outlines.IsChecked
    $ui.Feedback.IsEnabled = $true
    $ui.SendFeedback.IsEnabled = !$upload.task
    $save = Full-File $ui.SavePath.Text '角色存档 JSON'
    if ([IO.Path]::GetExtension($save) -ne '.json') { throw '请选择 JSON 格式的角色存档。' }
    if (!$rosterState.count) { throw '请先选择含有角色外观的有效 JSON 存档。' }
    $feedback.save = $save
    $blender = Full-File $ui.BlenderPath.Text ' Blender 可执行文件'
    $umodel = Full-File $ui.UModelPath.Text ' UModel 可执行文件'
    $paks = Find-Paks @($ui.PaksPath.Text.Trim().Trim('"'))
    if (!$paks) { throw '请选择包含 .pak 文件的蓝色协议游戏包目录。' }
    $key = $ui.Key.Password.Trim()
    if ($key -and $key -notmatch '^(?:0x)?[0-9a-f]{64}$') { throw 'AES 密钥应为 64 位十六进制，可带 0x 前缀。' }
    Save-ToolPaths $blender $umodel $paks ([bool]$ui.Outlines.IsChecked) ([bool]$ui.Accessories.IsChecked)
    $scriptFile = Join-Path $studioScripts 'character.py'
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $blender
    $info.Arguments = '--background --factory-startup --python-exit-code 1 --python "' + $scriptFile + '" -- "' + $save + '"'
    $index = if ($rosterState.count -eq 1) { 1 } else { $ui.CharacterChoice.SelectedIndex }
    if ($index -gt 0) {
        $info.Arguments += " --character $index --save-sha256 $($rosterState.digest)"
    }
    $info.WorkingDirectory = $studioScripts
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.RedirectStandardInput = $true
    $info.StandardOutputEncoding = [Text.Encoding]::UTF8
    $info.StandardErrorEncoding = [Text.Encoding]::UTF8
    $info.EnvironmentVariables['BP_PAK_DIR'] = $paks
    $info.EnvironmentVariables['BP_UMODEL'] = $umodel
    $info.EnvironmentVariables['BP_EXPORT_VRC'] = if ($ui.ExportVRC.IsChecked) { '1' } else { '0' }
    $info.EnvironmentVariables['BP_GAME_ACTIONS'] = if ($ui.GameActions.IsChecked) { '1' } else { '0' }
    $info.EnvironmentVariables['BP_ACCESSORIES'] = if ($ui.Accessories.IsChecked) { '1' } else { '0' }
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
        if (![IO.File]::Exists($item.FullName)) { throw '模型文件已移动或删除。' }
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
        if (![Guid]::TryParse([string]$receipt.id, [ref]$receiptId)) { throw '无效回执' }
        $ui.Receipt.Text = "反馈已送达，编号 $($receipt.id)"
    } catch { $ui.Receipt.Text = "未取得发送回执，可重试或保存反馈包。$($_.Exception.GetBaseException().Message)" }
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
            $action = if ($online) { "将向 $($uri.Host) 发送本次运行日志。" } else { '反馈包将包含本次运行日志。' }
            $choice = [Windows.MessageBox]::Show($window, "${action}是否同时附上本次使用的存档 $([IO.Path]::GetFileName($feedback.save))？", '反馈内容', 'YesNoCancel', 'Question')
            if ($choice -eq 'Cancel') { return }
            $includeSave = $choice -eq 'Yes'
        }
        if (!$online) {
            $dialog = New-Object Microsoft.Win32.SaveFileDialog
            $dialog.Filter = '反馈包 ZIP|*.zip'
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
            if ((Get-Item -LiteralPath $zip).Length -gt 5MB) { throw '反馈包超过 5 MB，请仅发送日志或保存反馈包。' }
            $upload.client = New-Object Net.WebClient
            $upload.client.Headers['Content-Type'] = 'application/zip'
            $upload.task = $upload.client.UploadDataTaskAsync($uri, 'POST', [IO.File]::ReadAllBytes($zip))
            $ui.SendFeedback.IsEnabled = $false
            $ui.Receipt.Text = '正在发送反馈…'
            $uploadTimer.Start()
            return
        }
        if ([IO.File]::Exists($dialog.FileName)) { [IO.File]::Replace($zip, $dialog.FileName, $null) }
        else { [IO.File]::Move($zip, $dialog.FileName) }
        [void][Windows.MessageBox]::Show($window, "反馈包已保存，可发给维护者。`n$($dialog.FileName)", '反馈包', 'OK', 'Information')
    } catch { Show-Problem $_.Exception.Message }
    finally {
        if ($stage) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
        if ($zip) { Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue }
    }
}
$ui.Feedback.Add_Click({ Submit-Feedback $false })
$ui.SendFeedback.Add_Click({ Submit-Feedback $true })

$ui.SavePath.Add_TextChanged({ Update-CharacterList })
Update-CharacterList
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
        Add-LogLine $_.Exception.Message
        Add-LogLine "$($_.InvocationInfo.ScriptName) ($($_.InvocationInfo.ScriptLineNumber)) $($_.InvocationInfo.MyCommand.Name)"
        $ui.Details.IsExpanded = $true
        $ui.Progress.Value = 0
        $ui.ProgressCount.Text = ''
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
        $ui.Status.Text = '正在取消导出…'
        $ui.Cancel.IsEnabled = $false
    } catch { Show-Problem $_.Exception.Message }
})
$ui.OpenModel.Add_Click({ Open-SelectedModel })
$ui.Models.Add_SelectionChanged({
    $item = $ui.Models.SelectedItem
    $ui.OpenModel.Content = if ($item -and $item.FullName.EndsWith('.unitypackage')) { '定位 Unity 试穿包' } else { '打开 Blender 模型' }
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
    if ($upload.task) {
        $event.Cancel = $true
        Show-Problem '正在发送反馈，请稍候。'
        return
    }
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
