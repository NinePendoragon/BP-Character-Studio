param([switch]$CheckUI)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
Set-Location -LiteralPath $PSScriptRoot
. (Join-Path $PSScriptRoot 'settings.ps1')
try { Import-StudioPaths } catch { $pathWarning = $_.Exception.Message }
[xml]$layout = Get-Content -LiteralPath "$PSScriptRoot\studio.xaml" -Raw -Encoding UTF8
$window = [Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $layout))
foreach ($node in $layout.SelectNodes('//*[@Name]')) {
    Set-Variable -Name $node.Name -Value $window.FindName($node.Name)
}
$roles = [ordered]@{ Zoey='佐伊'; Rochelle='罗雪儿'; Nick='尼克'; Ellis='艾利斯'; Coach='教练'; Bill='比尔'; Francis='弗朗西斯'; Louis='路易斯' }
foreach ($key in $roles.Keys) { [void]$Survivor.Items.Add("$($roles[$key])   /   $key") }
$Survivor.SelectedIndex = 0
$voices = @('auto','off')
[void]$Voice.Items.Add('跟随存档音色')
[void]$Voice.Items.Add('仅生成模型包')
foreach ($gender in 'F','M') {
    $label = if ($gender -eq 'F') {'女性'} else {'男性'}
    foreach ($index in 1..6) {
        $voices += "AV${gender}0${index}"
        [void]$Voice.Items.Add("$label $index 号")
    }
}
$Voice.Add_SelectionChanged({
    $VoiceGain.IsEnabled = $FriendlyFire.IsEnabled = $Actions.IsEnabled = $Voice.SelectedIndex -ne 1
    $VoiceNote.Text = if ($Voice.SelectedIndex -eq 1) { '仅导出模型，不替换语音' } else { '与模型合并为一个 VPK' }
})
$Voice.SelectedIndex = if ($env:BP_PAK_DIR) {0} else {1}
if (!$env:BP_BLENDER -or !$env:L4D2_ROOT) { $Status.Text = '首次使用请点击「路径设置」，选择 Blender 和求生之路 2。' }
if ($pathWarning) { $Status.Text = "无法读取路径配置，请重新保存。$pathWarning" }
# Keep the action bar fixed. On short screens compress only the section insets.
function Update-StudioLayout {
    $compact = $window.ActualHeight -lt 705
    $inline = $compact -and $window.ActualWidth -ge 830
    $dock = if ($inline) { [Windows.Controls.Dock]::Left } else { [Windows.Controls.Dock]::Top }
    foreach ($field in $Survivor,$Quality,$Shading,$Voice,$VoiceGain) {
        [Windows.Controls.DockPanel]::SetDock($field.Parent.Children[0], $dock)
    }
    $Form.Margin = if ($compact) { '24,6' } else { '24,12' }
    foreach ($card in $ImportArea,$ModelSection,$VoiceSection,$Results) {
        $card.Padding = if ($compact) { '20,5' } else { '20,12' }
    }
    $Portrait.Height = [Math]::Max(180, $window.ActualHeight - 341)
}
$window.Add_SizeChanged({ Update-StudioLayout })

function Select-StudioFolder($box) {
    Add-Type -AssemblyName System.Windows.Forms
    $picker = New-Object System.Windows.Forms.FolderBrowserDialog
    $picker.ShowNewFolderButton = $false
    if ([IO.Directory]::Exists($box.Text)) { $picker.SelectedPath = $box.Text }
    try {
        if ($picker.ShowDialog() -eq 'OK') { $box.Text = $picker.SelectedPath }
    } finally { $picker.Dispose() }
}

function Show-StudioPaths([switch]$CheckOnly) {
    [xml]$xml = Get-Content -LiteralPath "$PSScriptRoot\settings.xaml" -Raw -Encoding UTF8
    $panel = [Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $xml))
    foreach ($node in $xml.SelectNodes('//*[@Name]')) {
        Set-Variable -Name $node.Name -Value $panel.FindName($node.Name)
    }
    foreach ($type in [Windows.Controls.TextBox],[Windows.Controls.Label]) {
        $panel.Resources.Add($type, $window.FindResource($type))
    }
    foreach ($button in $FindBlender,$FindGame,$FindPaks,$SavePaths,$CancelPaths) {
        $button.Style = $window.FindResource([Windows.Controls.Button])
        $button.Height = 36
        $button.Width = 90
        $button.Margin = '8,0,0,0'
    }
    $BlenderPath.Text = $env:BP_BLENDER
    $GamePath.Text = $env:L4D2_ROOT
    $PaksPath.Text = $env:BP_PAK_DIR
    $FindBlender.Add_Click({
        $picker = New-Object Microsoft.Win32.OpenFileDialog
        $picker.Filter = 'Blender 4.4|blender.exe'
        if ($picker.ShowDialog($panel)) { $BlenderPath.Text = $picker.FileName }
    })
    $FindGame.Add_Click({ Select-StudioFolder $GamePath })
    $FindPaks.Add_Click({ Select-StudioFolder $PaksPath })
    $SavePaths.Add_Click({
        try {
            Save-StudioPaths $BlenderPath.Text $GamePath.Text $PaksPath.Text
            $panel.DialogResult = $true
        } catch {
            $PathHint.Foreground = '#AA3722'
            $PathHint.Text = $_.Exception.Message
        }
    })
    if ($CheckOnly) { return $panel }
    $panel.Owner = $window
    if ($panel.ShowDialog()) {
        if (!$env:BP_PAK_DIR) { $Voice.SelectedIndex = 1 }
        $Status.Text = '本机路径已保存。'
    }
}
$PathsButton.Add_Click({ Show-StudioPaths })

function Update-QualityNote {
    $note = @('1024 贴图，近景最多约 2.2 万面。','2048 贴图，保留近景和面部细节。','4096 贴图，服饰更细致，显存占用更高。')[$Quality.SelectedIndex]
    if ($Quality.SelectedIndex -eq 2 -and $Arms.IsChecked) {
        $note = '4096 贴图，细化第一人称手部，开销更高。'
    }
    if ($Shading.SelectedIndex -eq 0 -and $Quality.SelectedIndex -gt 0) {
        $note += ' 兼容时保留头部描边。'
    }
    $QualityNote.Text = $note
}
$Arms.Add_Checked({ Update-QualityNote })
$Arms.Add_Unchecked({ Update-QualityNote })
$Quality.Add_SelectionChanged({ Update-QualityNote })
$Shading.Add_SelectionChanged({ Update-QualityNote })
Update-QualityNote

function Show-StudioDetail([switch]$CheckOnly) {
    if (!$Portrait.Source) { return }
    [xml]$markup = @'
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" Title="检查模型细节"
 Background="#F3F6FB" Foreground="#182840" FontSize="14" FontFamily="Segoe UI, Microsoft YaHei UI, Yu Gothic UI" Width="920" Height="760" WindowStartupLocation="CenterOwner">
 <DockPanel>
  <DockPanel DockPanel.Dock="Top" Margin="24,12">
   <Button Name="CloseDetail" IsCancel="True" DockPanel.Dock="Right" Width="80" Content="关闭"/>
   <TextBlock VerticalAlignment="Center" Text="缩放" Margin="0,0,14,0"/>
   <Slider Name="Scale" Minimum=".5" Maximum="3" Value="1" TickFrequency=".25" VerticalAlignment="Center" Margin="0,0,22,0"/>
  </DockPanel>
  <ScrollViewer HorizontalScrollBarVisibility="Auto" VerticalScrollBarVisibility="Auto">
   <Image Name="Detail" HorizontalAlignment="Center" VerticalAlignment="Center" Stretch="Uniform" RenderOptions.BitmapScalingMode="HighQuality"/>
  </ScrollViewer>
 </DockPanel>
</Window>
'@
    $dialog=[Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $markup))
    $dialog.FindName('CloseDetail').Style=$window.FindResource([Windows.Controls.Button])
    $detail=$dialog.FindName('Detail')
    $detail.Source=$Portrait.Source
    $scale=$dialog.FindName('Scale')
    $scale.Add_ValueChanged({ $detail.Width=$detail.Source.PixelWidth*$scale.Value }.GetNewClosure())
    $detail.Width=$detail.Source.PixelWidth
    if ($CheckOnly) { return $dialog }
    $dialog.Owner=$window
    $dialog.MaxHeight=[Windows.SystemParameters]::WorkArea.Height
    $dialog.MaxWidth=[Windows.SystemParameters]::WorkArea.Width
    [void]$dialog.ShowDialog()
}
$ZoomButton.Add_Click({ Show-StudioDetail })
$Portrait.Add_MouseLeftButtonUp({ Show-StudioDetail })
$script:outDir = Join-Path $PSScriptRoot 'output'
function Show-PoseCheck([switch]$CheckOnly) {
    [xml]$xml = Get-Content -LiteralPath "$PSScriptRoot\poses.xaml" -Raw -Encoding UTF8
    $dialog = [Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $xml))
    $item = $script:poseReport
    $dialog.FindName('PoseImage').Source = $script:poseImage
    $dialog.FindName('PoseTitle').Text = "姿势检查  /  $($item.role)"
    $dialog.FindName('Usage').Text = '近景 {0:N0} 面    图集 {1:N2} MiB    VPK {2:N2} MiB' -f $item.triangles[0],($item.model.atlas_bytes / 1MB),($item.model.vpk_bytes / 1MB)
    $labels = [ordered]@{stride='跨步';crouch='下蹲';reach='前伸';flex='屈肘抬膝'}
    $parts = [ordered]@{sleeve='袖与手臂';pants='下装与腿';sleeve_lower='袖与下半身';bodice='上衣与胸前皮肤';sleeve_chest='袖与胸前'}
    $notes = foreach ($part in $parts.Keys) {
        $base = $item.pose_checks.bind.$part
        if ($null -eq $base) { "$($parts[$part]) 无可比网格"; continue }
        $extra = foreach ($name in $labels.Keys) {
            $val = $item.pose_checks.$name.$part
            if ($null -ne $val -and $val -gt $base) { "$($labels[$name]) +$($val-$base)" }
        }
        $line = "$($parts[$part]) 绑定 $base 面"
        if ($extra) { $line += '，' + ($extra -join '、') }
        $line
    }
    $dialog.FindName('PoseAdvice').Text = $notes -join '    /    '
    if ($CheckOnly) { return $dialog }
    $dialog.Owner = $window
    $dialog.MaxWidth = [Windows.SystemParameters]::WorkArea.Width
    $dialog.MaxHeight = [Windows.SystemParameters]::WorkArea.Height
    [void]$dialog.ShowDialog()
}
$PoseButton.Add_Click({ Show-PoseCheck })
function Reset-Preview {
    $script:poseReport = $null
    $script:poseImage = $null
    $PoseButton.IsEnabled = $false
    $script:fullPic = $null
    $script:handsPic = $null
    $SwapPreview.Visibility = 'Collapsed'
    $SwapPreview.Content = '查看手臂'
    $ZoomButton.IsEnabled = $false
    $Portrait.Cursor = 'Arrow'
    $Stats.Text = ''
    $ResultView.Visibility = 'Collapsed'
    $Hint.Text = '模型已就绪'
    $ImportNote.Visibility = 'Visible'
    $ImportNote.Text = '生成后可查看角色全身、第一人称手臂和姿势检查。'
    $Browse.Content = '更换模型'
    $PreviewCaption.Text = '绑定姿势 · 游戏内光照会变化'
    $IconStrip.Visibility = 'Collapsed'
    $Portrait.Source = $null
    $OptionsScroll.ScrollToHome()
}
$SwapPreview.Add_Click({
    if ($Portrait.Source -eq $script:fullPic) {
        $Portrait.Source = $script:handsPic
        $PreviewCaption.Text = '双手展开 · 检查袖口与手指'
        $Stats.Text = $script:armsStats
        $IconStrip.Visibility = 'Collapsed'
        $SwapPreview.Content = '查看全身'
    } else {
        $Portrait.Source = $script:fullPic
        $PreviewCaption.Text = '绑定姿势 · 游戏内光照会变化'
        $Stats.Text = $script:modelStats
        $IconStrip.Visibility = $script:portraitVisibility
        $SwapPreview.Content = '查看手臂'
    }
})
function Select-Blend([string]$path) {
    if ((Test-Path -LiteralPath $path -PathType Leaf) -and [IO.Path]::GetExtension($path) -eq '.blend') {
        $Blend.Text = [IO.Path]::GetFileName($path)
        $Blend.ToolTip = $path
        $Blend.Foreground = $window.Foreground
        $Status.ToolTip = $null
        $Status.Text = '已选择模型，可以开始生成。'
        Reset-Preview
        $Progress.Value = 0
        $RunButton.IsEnabled = $true
    }
}
function Open-BlendPicker {
    $dialog = New-Object Microsoft.Win32.OpenFileDialog
    $dialog.Filter = 'BP Character Studio (*.blend)|*.blend'
    if ($Blend.ToolTip -and (Test-Path -LiteralPath $Blend.ToolTip)) {
        $dialog.InitialDirectory = Split-Path -LiteralPath $Blend.ToolTip
    }
    if ($dialog.ShowDialog($window)) { Select-Blend $dialog.FileName }
}
$Browse.Add_Click({ Open-BlendPicker })
$window.Add_Drop({
    if ($Browse.IsEnabled -and $_.Data.GetDataPresent([Windows.DataFormats]::FileDrop)) {
        Select-Blend ($_.Data.GetData([Windows.DataFormats]::FileDrop)[0])
    }
})
$BackButton.Add_Click({
    $OptionsScroll.ScrollToHome()
    [void]$Browse.Focus()
})
$OpenButton.Add_Click({
    [void][IO.Directory]::CreateDirectory($script:outDir)
    if (Test-Path -LiteralPath $script:outDir) { Start-Process explorer.exe -ArgumentList ('"' + $script:outDir + '"') }
})
$timer = New-Object Windows.Threading.DispatcherTimer
$timer.Interval = [TimeSpan]::FromMilliseconds(300)
function Toggle-Controls([bool]$enabled) {
    $RunButton.IsEnabled = $enabled -and [bool]$Blend.ToolTip
    $VoiceGain.IsEnabled = $FriendlyFire.IsEnabled = $Actions.IsEnabled = $enabled -and $Voice.SelectedIndex -ne 1
    foreach ($control in $Browse,$Voice,$Survivor,$Quality,$Shading,$Icons,$Arms,$ClothFit,$PathsButton) { $control.IsEnabled = $enabled }
}
function Show-Result([string]$path) {
    $script:outDir = $path
    $report = Get-Content -LiteralPath "$path\report.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    function Load-Image([string]$name) {
        $pic = New-Object Windows.Media.Imaging.BitmapImage
        $pic.BeginInit()
        $pic.CacheOption = 'OnLoad'
        $pic.UriSource = [Uri](Join-Path $path $name)
        $pic.EndInit()
        $pic.Freeze()
        return $pic
    }
    Reset-Preview
    $script:fullPic = Load-Image 'preview.png'
    $Portrait.Source = $script:fullPic
    if ($report.pose_checks -and [IO.File]::Exists((Join-Path $path 'poses.png'))) {
        $script:poseReport = $report
        $script:poseImage = Load-Image 'poses.png'
        $PoseButton.IsEnabled = $true
    }
    if ($report.model.arms) {
        $script:handsPic = Load-Image 'arms.png'
        $script:armsStats = '双臂 {0:N0} 面    顶点 {1:N0}    预览 {2} × {3}' -f $report.model.arms.triangles,$report.model.arms.vertices,$script:handsPic.PixelWidth,$script:handsPic.PixelHeight
        $SwapPreview.Visibility = 'Visible'
    }
    if ($report.model.portraits.hud) {
        $HudPic.Source = Load-Image 'hud.png'
        $LobbyPic.Source = Load-Image 'lobby.png'
        $IncapPic.Source = Load-Image 'incap.png'
        $IconStrip.Visibility = 'Visible'
    } else { $IconStrip.Visibility = 'Collapsed' }
    $ImportNote.Visibility = 'Collapsed'
    $ResultView.Visibility = 'Visible'
    $ZoomButton.IsEnabled = $true
    $Portrait.Cursor = 'Hand'
    $Stats.Text = '近景 {0:N0} 面    描边 {1:N0} 面    贴图 {2}    {3:N1} MiB' -f $report.triangles[0],[int]$report.outline_triangles,$report.texture,($report.model.vpk_bytes / 1MB)
    $script:modelStats = $Stats.Text
    $script:portraitVisibility = $IconStrip.Visibility
    $Progress.Value=100
    $Status.ToolTip = $null
    $Status.Text = "已生成 BP-$($report.role).vpk"
    if ($report.audio.actions) { $Status.Text += " · 含动作语音，替换 $($report.audio.files) 条，静音 $($report.audio.muted) 条" }
    elseif ($report.audio) { $Status.Text += "，已合并语音 +$($report.audio.gain_db) dB，替换 $($report.audio.files) 条，保留 $(@($report.audio.kept_original).Count) 条" }
    if ($report.compact_mesh) { $Status.Text += " · 第三人称已减面，保留 $($report.texture)" }
    elseif ($report.requested_quality) { $Status.Text += "。顶点超限，已切换为轻量模式" }
    if ($report.audio_error) { $Status.Text += "。仅模型，语音失败，$($report.audio_error)" }
    $Status.ToolTip=$Status.Text
    $OptionsScroll.ScrollToEnd()
}
$timer.Add_Tick({
    try {
        while ($script:line.IsCompleted) {
            $msg = $script:line.GetAwaiter().GetResult()
            if ($null -eq $msg) { break }
            if ($msg -match '^(\d+)%\s+(.+)$') {
                $Progress.Value = [int]$Matches[1]
                $Status.Text = $Matches[2]
                if ($Progress.Value -eq 100) { $script:result = $Matches[2] }
            }
            $script:line = $script:task.StandardOutput.ReadLineAsync()
        }
        if (!$script:task.HasExited -or !$script:line.IsCompleted) { return }
        $timer.Stop()
        $errorText = $script:errors.GetAwaiter().GetResult()
        if ($script:result) { Show-Result $script:result }
        else { $Hint.Text = '生成失败'; $ImportNote.Text = '将鼠标移至错误提示查看详情'; $Status.Text = "生成失败。$errorText"; $Status.ToolTip = $errorText }
        $script:task.Dispose()
        Toggle-Controls $true
    } catch {
        $timer.Stop()
        $Hint.Text = '无法显示结果，请检查输出目录'
        $Status.Text = $_.Exception.Message
        Toggle-Controls $true
    }
})
function Start-StudioBuild {
    try {
        if (!$env:BP_BLENDER -or !$env:L4D2_ROOT -or ![IO.File]::Exists((Get-StudioPython $env:BP_BLENDER))) {
            throw '请先在路径设置中选择 Blender 4.4 和求生之路 2。'
        }
        $role = @($roles.Keys)[$Survivor.SelectedIndex]
        $preset = @('low','balanced','high')[$Quality.SelectedIndex]
        $sound = $voices[$Voice.SelectedIndex]
        $script:result = $null
        $arg = '-u "'+$PSScriptRoot+'\src\build.py"'
        $arg += ' "'+$Blend.ToolTip+'" --quality '+$preset
        $arg += ' --style ' + @('toon','base')[$Shading.SelectedIndex]
        if (!$ClothFit.IsChecked) { $arg += ' --no-clothing-fit' }
        if (!$Arms.IsChecked) { $arg += ' --no-arms' }
        if (!$Icons.IsChecked) { $arg += ' --no-icons' }
        $arg += ' --voice-gain ' + @(0,8,12)[$VoiceGain.SelectedIndex]
        if (!$Actions.IsChecked) { $arg += ' --keep-original' }
        if ($FriendlyFire.IsChecked -and $sound -ne 'off') { $arg += ' --friendly-fire' }
        $arg += ' --role '+$role+' --voice '+$sound
        $p = New-Object Diagnostics.ProcessStartInfo
        $p.FileName = Get-StudioPython $env:BP_BLENDER
        $p.EnvironmentVariables['BP_STUDIO_GUI'] = '1'
        $p.EnvironmentVariables['PYTHONUTF8'] = '1'
        $p.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'
        $p.EnvironmentVariables['PYTHONDONTWRITEBYTECODE'] = '1'
        $p.Arguments = $arg
        $p.WorkingDirectory = $PSScriptRoot
        $p.UseShellExecute = $false
        $p.CreateNoWindow = $true
        $p.RedirectStandardOutput = $true
        $p.RedirectStandardError = $true
        $p.StandardOutputEncoding = [Text.Encoding]::UTF8
        $p.StandardErrorEncoding = [Text.Encoding]::UTF8
        $script:task = [Diagnostics.Process]::Start($p)
        $script:line = $script:task.StandardOutput.ReadLineAsync()
        $script:errors = $script:task.StandardError.ReadToEndAsync()
        $Progress.Value = 0
        Reset-Preview
        $Status.ToolTip = $null
        $Status.Text = '准备导出…'
        $Hint.Text = '正在转换模型…'
        $ImportNote.Text = '正在生成 MOD，请留意窗口底部的进度。'
        Toggle-Controls $false
        $timer.Start()
    } catch { $Status.Text = $_.Exception.Message; Toggle-Controls $true }
}
$RunButton.Add_Click({ Start-StudioBuild })

# BP Character Studio integration. Use a saved workshop configuration first.
if (!$env:BP_BLENDER -and [IO.File]::Exists($env:BP_PLUGIN_BLENDER) -and
    [IO.File]::Exists((Get-StudioPython $env:BP_PLUGIN_BLENDER))) {
    $env:BP_BLENDER = $env:BP_PLUGIN_BLENDER
}
if ([IO.File]::Exists($env:BP_PLUGIN_BLEND)) {
    $initialStatus = $Status.Text
    Select-Blend $env:BP_PLUGIN_BLEND
    if (!$env:L4D2_ROOT -or !$env:BP_BLENDER -or $pathWarning) { $Status.Text = $initialStatus }
}

if ($CheckUI) {
    [void](Show-StudioPaths -CheckOnly)
    if ($Survivor.Items.Count -ne 8 -or $Voice.Items.Count -ne 14 -or $Quality.SelectedIndex -ne 1 -or !$ClothFit.IsChecked -or !$Arms.IsChecked -or !$Icons.IsChecked -or $Shading.SelectedIndex -ne 0) { throw 'Invalid choices' }
    $window.Measure((New-Object Windows.Size $window.Width,$window.Height))
    $window.Arrange((New-Object Windows.Rect 0,0,$window.Width,$window.Height))
    Write-Output "UI OK $($voices[4]) $($Survivor.SelectedItem)"
    return
}
$window.MaxHeight=[Windows.SystemParameters]::WorkArea.Height
[void]$window.ShowDialog()
