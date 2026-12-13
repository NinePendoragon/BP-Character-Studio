# Modal fitting room. The parent provides path resolution, localization and game settings.
$ErrorActionPreference = 'Stop'
$index = 1
$digest = ''
if ($ui.FromBlend.IsChecked) {
    $source = Full-File $ui.BlendPath.Text (Tr 'BlendFile')
    if ([IO.Path]::GetExtension($source) -ne '.blend') { throw (Tr 'BlendFile') }
} else {
    $source = Full-File $ui.SavePath.Text (Tr 'Json')
    if (!$rosterState.count) { throw (Tr 'InvalidSave') }
    if ($rosterState.count -gt 1) { $index = $ui.CharacterChoice.SelectedIndex }
    if ($index -lt 1) { throw (Tr 'RoomSelect') }
    $digest = $rosterState.digest
}
$folder = Join-Path $env:BP_STUDIO_HOME ('.c\room\' + [guid]::NewGuid().ToString('N'))
$start = New-StudioProcessInfo $source (Join-Path $studioScripts 'wardrobe.py') $false
$start.Arguments += ' "' + $folder + '" ' + $index + ' "' + $digest + '" ' + $lang.index
$packFile = Join-Path $env:BP_STUDIO_HOME '.c\wardrobe-pack.txt'
if ([IO.File]::Exists($packFile)) {
    try { $start.EnvironmentVariables['BP_WARDROBE_PACK'] = [IO.File]::ReadAllText($packFile).Trim() }
    catch { Write-Warning $_.Exception.Message }
}
$start.EnvironmentVariables['BP_ACCESSORIES'] = '1'
$start.EnvironmentVariables['BP_EXPORT_VRC'] = '0'
[xml]$xml = [IO.File]::ReadAllText((Join-Path $studioScripts 'wardrobe.xaml'))
$reader = [Xml.XmlNodeReader]::new($xml)
try { $room = [Windows.Markup.XamlReader]::Load($reader) } finally { $reader.Close() }
if ($window.IsVisible) { $room.Owner = $window }
$room.Height = [math]::Min($room.Height, [Windows.SystemParameters]::WorkArea.Height)
$room.Width = [math]::Min($room.Width, [Windows.SystemParameters]::WorkArea.Width)
$room.Title = 'BP Character Studio   /   ' + (Tr 'RoomName') + '    ·    ' + [IO.Path]::GetFileName($source)
foreach ($entry in $strings.PSObject.Properties) {
    $room.Resources['T.' + $entry.Name] = [string]$entry.Value[$lang.index]
}
$c = @{}
foreach ($node in $xml.SelectNodes('//*[@*[local-name()="Name"]]')) {
    $id = $node.GetAttribute('Name','http://schemas.microsoft.com/winfx/2006/xaml')
    $c[$id] = $room.FindName($id)
}
$s = @{ tab='upper'; slot='upper'; page=0; light=2; changes=@{}; info=$null; loading=$true
        hand='R'; finger='Ring'; busy='init'; pending=$false; zoom=1; valid=$false; hidden=@{}; file=''; byKey=@{}; byVariant=@{}; groups=@{} }
$digits = @('Thumb','Index','Middle','Ring','Pinky')
function Room-Status($message, $tip='') {
    $c.Status.Text = $message
    $c.Status.ToolTip = if ($tip) { $tip } else { $message }
}
function Room-Buttons {
    $saving = $s.busy -in 'blend','vrc'
    $c.Controls.IsEnabled = $c.Stage.IsEnabled = $c.Actions.IsEnabled = ($null -ne $s.info -and !$saving)
    $c.Save.IsEnabled = $c.Vrc.IsEnabled = (!$s.busy -and !$s.pending -and $s.valid)
    $c.Pack.IsEnabled = !$s.busy -and !$s.pending
    $c.Busy.IsIndeterminate = [bool]($s.busy -or $s.pending)
    $c.Busy.Value = 0
}
function Room-Queue {
    $c.Model.Opacity = .65
    $s.pending = $true
    $s.valid = $false
    $s.due = [DateTime]::UtcNow.AddMilliseconds(350)
    Room-Status (Tr 'RoomPreview')
    Room-Buttons
}
function Room-Button($title, $tag) {
    $button = [Windows.Controls.Button]::new()
    $button.Tag = $tag
    $button.Content = $title
    $button.Padding = [Windows.Thickness]::new(7,4,7,4)
    return $button
}
function Room-Highlight($button, $on) {
    $button.Background = if ($on) {'#D8EE54'} else {'#42404E'}
    $button.Foreground = if ($on) {'#23242B'} else {'White'}
}
function Room-Part {
    if ($s.changes.ContainsKey($s.slot)) { return $s.changes[$s.slot] }
    if ($s.info.current[$s.slot]) { return $s.info.current[$s.slot] }
    if ($s.slot -in 'sockL','sockR') { return $s.sock }
}
function Room-Conflict {
    $owner = $s.hidden[$s.slot]
    $c.Conflict.Visibility = if ($owner) { 'Visible' } else { 'Collapsed' }
    if ($owner) { $c.Conflict.Text = (Tr 'RoomHidden') -f (Tr ('Room'+$s.slot)),(Tr ('Room'+$owner)) }
}
function Room-Edit {
    Room-Conflict
    $s.loading = $true
    $part = Room-Part
    $c.Extend.Visibility = if ($s.slot -like 'sock*') {'Visible'} else {'Collapsed'}
    $ring = $s.slot -eq 'ring'
    $c.FingerPanel.Visibility = if ($ring) {'Visible'} else {'Collapsed'}
    if ($ring) {
        if ($part.hand) { $s.hand = $part.hand }
        if ($part.finger) { $s.finger = $part.finger }
        $c.Hand.SelectedIndex = if ($s.hand -eq 'L') {0} else {1}
        $c.Finger.SelectedIndex = $digits.IndexOf($s.finger)
    }
    $active = $part.parts_name -and $part.parts_name -notmatch '_naked$'
    $c.FingerPanel.IsEnabled = [bool]$active
    $c.Dye.IsEnabled = $active -and $s.slot -ne 'hair'
    $c.UndoItem.IsEnabled = $s.changes.ContainsKey($s.slot)
    $c.ClearItem.IsEnabled = ($active -or $s.slot -like 'sock*') -and $s.slot -notin 'hair','underwear','underwear_upper'
    $label = if ($active) {
        $variant = '{0}|{1}|{2}' -f $part.parts_name, [int]$part.parts_color_id, [int]$part.parts_material_id
        $row = $s.byVariant[$variant]
        if (!$row -or $s.slot -like 'sock*') { $row = $s.byKey[$part.parts_name] }
        if ($s.slot -like 'sock*' -and $part.parts_name -eq $s.sock.parts_name) { (Tr 'RoomPair') + ' · ' + $row.name }
        elseif ($row -and $s.slot -like 'sock*') { (Tr 'RoomSock') + ' · ' + $row.name }
        elseif ($row) { $row.name } else { $part.parts_name }
    } elseif (!$part -and $s.slot -like 'sock*') { Tr 'RoomAuto' } else { Tr 'RoomNone' }
    $c.Wearing.Text = (Tr ('Room'+$s.slot)) + '   /   ' + $label
    $c.Wearing.ToolTip = $part.parts_name
    $c.Sat.Value = [int]$part.parts_color_s
    $c.Lum.Value = [int]$part.parts_color_v
    $c.Sat.IsEnabled = $c.Lum.IsEnabled = ([int]$part.parts_color_id -gt 0)
    foreach ($b in $c.Swatches.Children) {
        $b.BorderBrush = if ($b.Tag -eq [int]$part.parts_color_id) {'#EBFF6F'} else {'Transparent'}
    }
    $s.loading = $false
}
# A category silhouette is used only when no local thumbnail can be decoded.
$shapes = @{
    upper='M2,9 L10,4 Q16,12 22,4 L30,9 L26,16 L23,14 L23,28 L9,28 L9,14 L6,16 Z'
    lower='M8,4 L24,4 L26,28 L18,28 L16,13 L14,28 L6,28 Z'
    hat='M5,18 Q6,5 16,5 Q26,5 27,18 L30,21 Q16,25 2,21 Z M6,18 L26,18'
    shoes='M6,4 L17,4 L18,18 L28,22 L29,27 L5,27 Z M6,22 L28,25'
    gloves='M9,28 L3,16 Q3,11 9,16 V6 Q10,3 13,6 V14 V4 Q15,1 17,4 V14 V5 Q20,2 21,6 V15 V9 Q25,5 25,10 V19 L22,28 Z'
    ring='M9,8 L13,3 H19 L23,8 L16,14 Z M10,11 A10,10 0 1 0 22,11'
    glasses='M14,15 A6,6 0 1 1 2,15 A6,6 0 1 1 14,15 L18,15 A6,6 0 1 0 30,15 A6,6 0 1 0 18,15'
    ear='M16,4 A3,3 0 1 0 16,10 A3,3 0 1 0 16,4 M16,10 L10,21 L16,28 L22,21 Z'
    back='M6,27 V13 Q6,7 12,7 V4 H20 V7 Q26,7 26,13 V27 Z M10,25 V17 H22 V25 Z'
    facewear='M3,9 L16,6 L29,9 V20 L16,26 L3,20 Z M8,14 H24 M10,18 H22'
    top='M4,24 L2,8 L10,15 L16,4 L22,15 L30,8 L28,24 Z M4,20 H28'
    tail='M5,28 C25,27 10,10 28,4 C29,22 25,28 5,28 Z'
    underwear='M3,8 H29 L19,23 H13 Z M6,12 H26'
    underwear_upper='M9,4 V10 M23,4 V10 M3,10 H12 L16,16 L20,10 H29 L26,23 H6 Z'
    hair='M6,26 Q0,3 16,3 Q32,3 26,26 L21,18 L19,10 Q15,18 9,19 Z'
}
function Room-Thumbnail($t) {
    $box = [Windows.Controls.Grid]::new()
    $box.Height = 50
    $icon = [Windows.Controls.Image]::new()
    if ($t.icon) { $icon.Source = Read-LocalPortrait $t.icon }
    $sock = $t.slot -like 'sock*'
    if ($icon.Source) {
        [void]$box.Children.Add($icon)
    } else {
        $kind = if ($sock) { 'lower' } elseif ($t.slot -like 'ear*') { 'ear' } else { $t.slot }
        $shape = [Windows.Shapes.Path]::new()
        $shape.Data = [Windows.Media.Geometry]::Parse($shapes[$kind])
        $shape.Stroke = '#CEC6E5'
        $shape.StrokeThickness = 1.7
        $shape.Stretch = 'Uniform'
        $shape.Width = $shape.Height = 31
        [void]$box.Children.Add($shape)
    }
    if ($sock) {
        $badge = [Windows.Controls.TextBlock]::new()
        $badge.Text = Tr 'RoomSock'
        $badge.HorizontalAlignment = 'Left'
        $badge.VerticalAlignment = 'Bottom'
        $badge.Background = '#292733'
        $badge.Foreground = '#DBF259'
        $badge.Padding = [Windows.Thickness]::new(3,0,3,1)
        $badge.FontSize = 11
        [void]$box.Children.Add($badge)
    }
    return $box
}
function Room-Tiles {
    $c.Tiles.Children.Clear()
    $q = $c.Search.Text.Trim()
    $rows = $s.groups[$s.tab]
    if ($q) {
        $rows = @(foreach ($t in $rows) {
            if (("$($t.name) $($t.key) $($t.mod)").IndexOf($q,[StringComparison]::OrdinalIgnoreCase) -ge 0) { $t }
        })
    }
    $pages = [math]::Max(1,[int][math]::Ceiling($rows.Count / 15))
    $s.page = [math]::Max(0,[math]::Min($pages-1,[int]$s.page))
    $c.Prev.IsEnabled = $s.page -gt 0
    $c.Next.IsEnabled = $s.page+1 -lt $pages
    $c.Count.Text = "$($s.page+1) / $pages"
    $c.Empty.Text = if ($rows.Count) {''} elseif ($s.tab -eq 'MOD') {Tr 'RoomNoMod'} else {Tr 'RoomNoItem'}
    if (!$rows.Count -and $q -and ($s.info.unavailable.Keys -contains $q -or
            $s.info.unavailable.Values -contains $q.TrimStart('/'))) {
        $c.Empty.Text = Tr 'RoomMissingMesh'
    }
    if ($s.tab -eq 'MOD' -and $s.info.unindexed.Count) {
        $c.Empty.ToolTip = (Tr 'RoomUnindexed') + ' ' + ($s.info.unindexed -join ', ')
        if (!$rows.Count) { $c.Empty.Text += '  ' + $c.Empty.ToolTip }
    }
    $c.Empty.IsHitTestVisible = $false
    $part = Room-Part
    for ($i=$s.page*15; $i -lt [math]::Min($rows.Count,$s.page*15+15); $i++) {
        $t = $rows[$i]
        $panel = [Windows.Controls.StackPanel]::new()
        [void]$panel.Children.Add((Room-Thumbnail $t))
        $label = [Windows.Controls.TextBlock]::new()
        $label.Text = if ($t.sourceName) { $t.sourceName } else { $t.name }
        $label.TextAlignment = 'Center'
        $label.Width = 80
        $label.FontSize = 12
        $label.TextWrapping = 'Wrap'
        $label.TextTrimming = 'CharacterEllipsis'
        $label.Height = 33
        [void]$panel.Children.Add($label)
        $b = Room-Button $panel $t
        $b.Padding = [Windows.Thickness]::new(2)
        $b.ToolTip = ("$($t.name) · $($t.key) · $($t.color)/$($t.material)  $($t.mod)").Trim()
        if ($t.mod) { $b.Background = '#614875' }
        if ($s.slot -eq $t.slot -and $part.parts_name -eq $t.key -and [int]$part.parts_material_id -eq $t.material) {
            $b.BorderThickness = [Windows.Thickness]::new(2)
            $b.BorderBrush = '#DCFA59'
        }
        $b.Add_Click({
            param($button,$event)
            $t = $button.Tag
            $s.slot = $t.slot
            $s.changes[$s.slot] = @{parts_name=$t.key;parts_color_id=$t.color;parts_material_id=$t.material;studio_tint=[bool]$t.mod}
            if ($s.slot -eq 'ring') {
                $s.changes.ring.hand = $s.hand
                $s.changes.ring.finger = $s.finger
            }
            Room-Refresh
        })
        [void]$c.Tiles.Children.Add($b)
    }
}
function Room-Refresh {
    Room-Edit
    Room-Tiles
    Room-Queue
}
function Room-Tab($tab) {
    $s.tab = $tab
    if ($tab -ne 'MOD') { $s.slot = $tab }
    $s.page = 0
    $c.Search.Clear()
    foreach ($b in $c.Tabs.Children) { Room-Highlight $b ($b.Tag -eq $tab) }
    Room-Edit
    Room-Tiles
}
function Room-Change([int]$color=-1) {
    if ($s.loading) { return }
    $old = Room-Part
    if (!$old.parts_name) { return }
    $part = @{}
    foreach ($key in $old.Keys) { $part[$key] = $old[$key] }
    if ($color -ge 0) {
        $part.parts_color_id = $color
        $part.parts_color_s = $part.parts_color_v = 0
    } else {
        $part.parts_color_s = [int]$c.Sat.Value
        $part.parts_color_v = [int]$c.Lum.Value
    }
    if ($s.byKey[$part.parts_name].mod) { $part.studio_tint = $true }
    if ($s.slot -eq 'ring') {
        $part.hand = @('L','R')[$c.Hand.SelectedIndex]
        $part.finger = $digits[$c.Finger.SelectedIndex]
    }
    $s.changes[$s.slot] = $part
    Room-Edit
    Room-Queue
}
function Room-Light($id) {
    $s.light = $id
    foreach ($b in $c.Lights.Children) { Room-Highlight $b ($b.Tag -eq $id) }
    $inner = @('#DED3F1','#FFF6DF','#FFF7D1','#FFDBBC','#9DA8CE')[$id]
    $outer = @('#726D8C','#DAB7AA','#B59FA9','#915F68','#393951')[$id]
    $c.Stage.Background = [Windows.Media.RadialGradientBrush]::new([Windows.Media.ColorConverter]::ConvertFromString($inner),[Windows.Media.ColorConverter]::ConvertFromString($outer))
    $c.Stage.Background.RadiusX = $c.Stage.Background.RadiusY = .85
}
function Room-Catalog {
    $s.info = $rosterJson.DeserializeObject([IO.File]::ReadAllText((Join-Path $folder 'catalog.json')))
    $s.byKey.Clear()
    $s.byVariant.Clear()
    foreach ($group in $s.groups.Values) { $group.Clear() }
    $hasMetadata = $s.info.hasNames -and $s.info.hasIcons
    $c.Pack.Content = if ($hasMetadata) { Tr 'RoomPack' } else { Tr 'RoomSelectPack' }
    $c.Pack.Foreground = if ($hasMetadata) { 'White' } else { '#FFCB88' }
    $c.Pack.ToolTip = ((Tr 'RoomPickPack') + [Environment]::NewLine + $s.info.pack).Trim()
    foreach ($t in $s.info.items) {
        if ($t.slot -notlike 'sock*') {
            $s.byVariant[('{0}|{1}|{2}' -f $t.key, $t.color, $t.material)] = $t
            if (!$s.byKey.ContainsKey($t.key) -or (!$t.color -and !$t.material)) { $s.byKey[$t.key] = $t }
        }
        [void]$s.groups[$t.slot].Add($t)
        if ($t.mod -and $t.slot -notlike 'sock*') { [void]$s.groups.MOD.Add($t) }
    }
}
function Room-Init {
    foreach ($key in 'upper','lower','hat','gloves','shoes','sockL','sockR','underwear_upper','underwear','top','glasses','facewear','earL','earR','ring','back','tail','MOD','hair') {
        $s.groups[$key] = [Collections.ArrayList]::new()
        if ($key -eq 'hair') { continue }
        $b = Room-Button (Tr ('Room'+$key)) $key
        $b.Padding = [Windows.Thickness]::new(6,5,6,5)
        $b.Add_Click({param($button,$event) Room-Tab $button.Tag})
        [void]$c.Tabs.Children.Add($b)
    }
    Room-Catalog
    $c.Extend.IsChecked = $s.info.extend
    $ring = $s.info.current['ring']
    if ($ring.hand) { $s.hand = $ring.hand }
    if ($ring.finger) { $s.finger = $ring.finger }
    foreach ($hex in $s.info.palette) {
        $id = $c.Swatches.Children.Count
        $b = Room-Button $(if (!$id) {'↺'} else {''}) $id
        $b.Background = $hex
        $b.Padding = [Windows.Thickness]::new(0)
        $b.BorderThickness = [Windows.Thickness]::new(3)
        $b.ToolTip = if (!$id) {Tr 'RoomOriginal'} else {"$id  ·  $hex"}
        $b.Add_Click({param($button,$event) Room-Change $button.Tag})
        [void]$c.Swatches.Children.Add($b)
    }
    $c.Hand.ItemsSource = @((Tr 'RoomLeft'),(Tr 'RoomRight'))
    $c.Finger.ItemsSource = (Tr 'RoomDigits').Split(' ')
    foreach ($title in (Tr 'RoomLights').Split(' ')) {
        $b = Room-Button $title $c.Lights.Children.Count
        $b.Add_Click({param($button,$event) Room-Light $button.Tag; Room-Queue})
        [void]$c.Lights.Children.Add($b)
    }
    Room-Light 2
    Room-Tab 'upper'
    $s.busy = ''
    Room-Queue
}

function Room-Zoom($value, $origin) {
    $s.zoom = [math]::Min(3.0,[math]::Max(1.0,[double]$value))
    $c.Model.RenderTransformOrigin = $origin
    $c.Model.RenderTransform = [Windows.Media.ScaleTransform]::new($s.zoom,$s.zoom)
    $c.Zoom.Content = "$($s.zoom)×"
}
$c.Zoom.Add_Click({
    $z = if ($s.zoom -ge 3) {1} else {$s.zoom+1}
    Room-Zoom $z ([Windows.Point]::new(.5,.5))
})
$c.View.Add_MouseWheel({
    param($sender,$event)
    $pt = $event.GetPosition($c.Model)
    if ($c.Model.ActualHeight -gt 0) {
        Room-Zoom ($s.zoom+[math]::Sign($event.Delta)*.25) ([Windows.Point]::new(($pt.X/$c.Model.ActualWidth),($pt.Y/$c.Model.ActualHeight)))
    }
})
$c.Prev.Add_Click({ $s.page--; Room-Tiles })
$c.Next.Add_Click({ $s.page++; Room-Tiles })
$c.Search.Add_TextChanged({ $s.page=0; Room-Tiles })
$c.UndoItem.Add_Click({ $s.changes.Remove($s.slot); Room-Refresh })
$c.ClearItem.Add_Click({ $s.changes[$s.slot]=@{parts_name=''}; Room-Refresh })
$c.Reset.Add_Click({ $s.changes.Clear(); $c.Extend.IsChecked = $s.info.extend; Room-Refresh })
$c.Extend.Add_Click({ Room-Queue })
$c.Finger.Add_SelectionChanged({ Room-Change })
$c.Hand.Add_SelectionChanged({ Room-Change })
$c.Sat.Add_ValueChanged({ Room-Change })
$c.Lum.Add_ValueChanged({ Room-Change })
$c.Front.Add_Click({ $c.Angle.Value=0 })
function Room-Orbit {
    if (!$c.Figure.Content) { return }
    $radians = $c.Angle.Value * [Math]::PI / 180
    $x = 3 * [Math]::Sin($radians)
    $z = 3 * [Math]::Cos($radians)
    $c.Orbit.Position = [Windows.Media.Media3D.Point3D]::new($x,.135,$z)
    $c.Orbit.LookDirection = [Windows.Media.Media3D.Vector3D]::new(-$x,-.135,-$z)
    $c.Still.Visibility = 'Hidden'
    $c.Turn.Visibility = 'Visible'
    $c.Model.Opacity = 1
}
$c.Angle.Add_ValueChanged({
    $c.AngleLabel.Text="$($c.Angle.Value)°"
    if (!$s.pending) { Room-Queue }
    Room-Orbit
    $s.due = [DateTime]::UtcNow.AddMilliseconds(100)
})
$c.View.Add_MouseLeftButtonDown({
    param($sender,$event)
    $s.drag = $event.GetPosition($sender).X
    $s.startAngle = $c.Angle.Value
    [void]$sender.CaptureMouse()
})
$c.View.Add_MouseMove({
    param($sender,$event)
    if ($sender.IsMouseCaptured -and $event.LeftButton -eq 'Pressed') {
        $delta = [math]::Round(($event.GetPosition($sender).X - $s.drag)*360 / [math]::Max(1,$sender.ActualWidth))
        $c.Angle.Value = (($s.startAngle - $delta + 180) % 360 + 360) % 360 - 180
    }
})
$c.View.Add_MouseLeftButtonUp({ $c.View.ReleaseMouseCapture() })
$c.Actions.IsChecked = if ($ui.FromBlend.IsChecked) { $ui.BlendActions.IsChecked } else { $ui.GameActions.IsChecked }
$c.Open.Add_Click({ Start-Process explorer.exe -ArgumentList ('/select,"'+$s.file+'"') })
$c.Vrc.Add_Click({ Room-Send 'vrc' })
$c.Save.Add_Click({ Room-Send 'blend' })
$c.Pack.Add_Click({
    $choose = [Windows.Forms.FolderBrowserDialog]::new()
    try {
        $choose.Description = Tr 'RoomPickPack'
        $choose.ShowNewFolderButton = $false
        if ($s.info.pack) { $choose.SelectedPath = $s.info.pack }
        if ($choose.ShowDialog() -eq 'OK') {
            Room-Send 'metadata' $choose.SelectedPath
        }
    } finally { $choose.Dispose() }
})
function Room-Send($action, $packPath='') {
    if ($s.busy -or ($action -in 'vrc','blend' -and (!$s.valid -or $s.pending))) { return }
    $s.busy = $action
    $s.pending = $false
    Room-Buttons
    $packet = @{action=$action;changes=$s.changes;extend=[bool]$c.Extend.IsChecked;light=$s.light;angle=[int]$c.Angle.Value;actions=[bool]$c.Actions.IsChecked}
    if ($action -eq 'metadata') {
        $packet.folder = [Uri]::EscapeDataString($packPath)
        Room-Status (Tr 'RoomLoading')
    }
    try {
        $proc.StandardInput.WriteLine($rosterJson.Serialize($packet))
        $proc.StandardInput.Flush()
    } catch { Room-Fail $_.Exception.Message }
}
function Room-Fail($message) {
    $s.busy = ''
    $s.valid = $false
    Room-Status ($message -replace '(?i)(?:0x)?[0-9a-f]{64}',(Tr 'Hidden'))
    Room-Buttons
}
function Room-Read($line) {
    if ($line.StartsWith('BP_STUDIO_PROGRESS ')) {
        $msg = $rosterJson.DeserializeObject($line.Substring(19))
        if ($msg.total -gt 0) {
            $c.Busy.IsIndeterminate = $false
            $c.Busy.Value = 100*$msg.done/$msg.total
        }
        if ($s.busy -eq 'preview' -and $msg.stage -eq '生成角色头像') { Room-Status (Tr 'RoomPreview') }
        else { Room-Status (Tr $msg.stage) }
        return
    }
    if (!$line.StartsWith('BP_ROOM ')) { return }
    $msg = $rosterJson.DeserializeObject($line.Substring(8))
    $s.busy = ''
    if ($msg.type -eq 'ready') { Room-Init; return }
    if ($msg.type -eq 'metadata') {
        if ($msg.loaded) {
            Room-Catalog
            Room-Edit
            Room-Tiles
            try { [IO.File]::WriteAllText($packFile, $s.info.pack) } catch { Write-Warning $_.Exception.Message }
            Room-Status (Tr 'RoomHint')
        } else { Room-Status (Tr 'RoomBadPack') }
        Room-Buttons
        return
    }
    if ($msg.type -eq 'error') { Room-Fail $msg.message; return }
    if ($msg.type -eq 'preview' -and $null -ne $msg.turn -and !$msg.turn) {
        $c.Figure.Content = $null
    }
    if ($msg.type -eq 'preview' -and $msg.turn) {
        try {
            $c.Figure.Content = [WardrobeTurn]::Load((Join-Path $folder 'turn.bin'))
        } catch {
            $c.Figure.Content = $null
            Write-Warning $_.Exception.Message
        }
    }
    if ($s.pending) { return }
    $notes = ''
    if ($msg.warnings.Count) { $notes = '   ·   ' + ((Tr 'Notes') -f $msg.warnings.Count) }
    $tip = (Tr 'RoomHint') + [Environment]::NewLine + ($msg.warnings -join [Environment]::NewLine)
    if ($msg.type -eq 'preview') {
        $bitmap = [Windows.Media.Imaging.BitmapImage]::new()
        $stream = [IO.File]::OpenRead((Join-Path $folder 'preview.png'))
        try {
            $bitmap.BeginInit()
            $bitmap.CacheOption = 'OnLoad'
            $bitmap.StreamSource = $stream
            $bitmap.EndInit()
            $bitmap.Freeze()
        } finally { $stream.Dispose() }
        $c.Still.Source = $bitmap
        $c.Still.Visibility = 'Visible'
        $c.Turn.Visibility = 'Hidden'
        $s.hidden = $msg.hidden
        $s.sock = $msg.sock
        if ($s.slot -in 'sockL','sockR') {
            Room-Edit
            Room-Tiles
        } else { Room-Conflict }
        $c.Model.Opacity = 1
        $s.valid = $true
        Room-Status ((Tr 'RoomHint') + $notes) $tip
    } elseif ($msg.type -eq 'saved') {
        $s.file = $msg.path
        $c.Open.Visibility = 'Visible'
        $ui.OpenFolder.IsEnabled = $true
        Room-Status (((Tr 'RoomDone') -f [IO.Path]::GetFileName($msg.path)) + $notes) $tip
    }
    Room-Buttons
}
$clock = [Windows.Threading.DispatcherTimer]::new()
$clock.Interval = [TimeSpan]::FromMilliseconds(80)
$clock.Add_Tick({
    try {
        for ($i=0; $i -lt 180 -and $s.read.IsCompleted; $i++) {
            $line = $s.read.GetAwaiter().GetResult()
            if ($null -eq $line) {
                $clock.Stop()
                if ($s.busy) { Room-Fail (Tr 'RoomClosed') }
                $c.Controls.IsEnabled = $c.Stage.IsEnabled = $false
                return
            }
            $s.read = $proc.StandardOutput.ReadLineAsync()
            Room-Read $line
        }
        if (!$s.busy -and $s.pending -and [DateTime]::UtcNow -ge $s.due) { Room-Send 'preview' }
    } catch {
        $s.pending = $false
        Room-Fail ($_.Exception.Message + ' ' + $_.InvocationInfo.ScriptLineNumber)
    }
})
$room.Add_Closing({
    param($sender,$event)
    if ($s.busy -in 'vrc','blend') {
        $event.Cancel = [Windows.MessageBox]::Show($room,(Tr 'RoomCancel'),'BP Character Studio','YesNo','Warning') -ne 'Yes'
    }
})
Room-Buttons
Room-Status (Tr 'RoomLoading')
$proc = $null
[void][IO.Directory]::CreateDirectory($folder)
try {
    $proc = [Diagnostics.Process]::Start($start)
    if (!('WardrobeTurn' -as [type])) {
        try {
            Add-Type -Path (Join-Path $studioScripts 'WardrobeTurn.cs') -ReferencedAssemblies WindowsBase,PresentationCore
        } catch { Write-Warning $_.Exception.Message }
    }
    $ui.Key.Clear()
    $s.read = $proc.StandardOutput.ReadLineAsync()
    $s.stderr = $proc.StandardError.ReadToEndAsync()
    $clock.Start()
    [void]$room.ShowDialog()
} finally {
    $clock.Stop()
    if ($proc) {
        if (!$proc.HasExited) {
            $proc.StandardInput.Close()
            if (!$proc.WaitForExit(1200)) {
                & taskkill.exe /PID $proc.Id /T /F 2>&1 | Out-Null
                [void]$proc.WaitForExit(2000)
            }
        }
        $proc.Dispose()
    }
    Remove-Item -LiteralPath $folder -Recurse -Force -ErrorAction SilentlyContinue
}
