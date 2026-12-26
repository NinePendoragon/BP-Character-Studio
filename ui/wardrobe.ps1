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
[xml]$xml = [IO.File]::ReadAllText((Join-Path $studioScripts 'ui\wardrobe.xaml'))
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
        pitch=0.; heading=0.; previousAngle=0.; together=$false; playing=$false; adjusting=$false; count=1; rate=60.
        details=@{}; live=$false; panX=0.; panY=0.; hand='R'; finger='Ring'; busy='init'; pending=$false; zoom=1; valid=$false; hidden=@{}; file=''; byKey=@{}; byVariant=@{}; groups=@{} }
$digits = @('Thumb','Index','Middle','Ring','Pinky')
function Room-Status($message, $tip='') {
    $c.Status.Text = $message
    $c.Status.ToolTip = if ($tip) { $tip } else { $message }
}
function Room-Buttons {
    $saving = $s.busy -in 'blend','vrc','photo'
    $c.Controls.IsEnabled = $c.Stage.IsEnabled = $c.Actions.IsEnabled = ($null -ne $s.info -and !$saving)
    $c.Save.IsEnabled = $c.Vrc.IsEnabled = (!$s.busy -and !$s.pending -and $s.valid)
    $c.Photo.IsEnabled = $c.Save.IsEnabled -and !$s.badRatio -and $null -ne $c.PhotoSize.SelectedItem
    $c.Pack.IsEnabled = !$s.busy -and !$s.pending
    $c.Busy.IsIndeterminate = [bool]($s.busy -or $s.pending)
    $c.Busy.Value = 0
}
function Room-Queue {
    $playClock.Stop()
    if ($s.stream) { $s.stream.Stop() }
    $s.pending = $true
    $s.valid = $false
    $s.due = [DateTime]::UtcNow.AddMilliseconds(100)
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
function Room-Slots {
    if ($s.slot -eq 'Sock') { return 'sockL','sockR' }
    return $s.slot
}
function Room-Assign($part) {
    foreach ($slot in (Room-Slots)) {
        if ($null -eq $part) { $s.changes.Remove($slot) }
        else { $s.changes[$slot] = $part.Clone() }
    }
}
function Room-PartAt($slot) {
    if ($s.changes.ContainsKey($slot)) { return $s.changes[$slot] }
    if ($s.info.current[$slot]) { return $s.info.current[$slot] }
    if ($slot -in 'sockL','sockR') { return $s.sock }
}
function Room-Part {
    if ($s.slot -ne 'Sock') { return Room-PartAt $s.slot }
    $left = Room-PartAt 'sockL'
    $right = Room-PartAt 'sockR'
    if ($left.parts_name -ne $right.parts_name) { return @{mixed=$true} }
    if (!$left -or !$right) { return $left }
    foreach ($k in 'parts_color_id','parts_color_s','parts_color_v','parts_material_id','studio_tint') {
        if ([int]$left[$k] -ne [int]$right[$k]) { return @{mixed=$true} }
    }
    return $left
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
    $c.UndoItem.IsEnabled = if ($s.slot -eq 'Sock') { $s.changes.ContainsKey('sockL') -or $s.changes.ContainsKey('sockR') } else { $s.changes.ContainsKey($s.slot) }
    $c.ClearItem.IsEnabled = ($active -or $s.slot -like 'sock*') -and $s.slot -notin 'hair','underwear','underwear_upper'
    $label = if ($part.mixed) { Tr 'RoomMix' } elseif ($active) {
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
    underwear='M7,2 V7 M25,2 V7 M4,7 H12 L16,12 L20,7 H28 L25,15 H7 Z M5,19 H27 L19,29 H13 Z'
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
        $badge.Text = Tr $t.badge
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
        if (($s.slot -eq $t.slot -or $s.tab -eq 'Sock') -and $part.parts_name -eq $t.key -and
            [int]$part.parts_material_id -eq $t.material -and
            ($s.tab -eq 'Sock' -or [int]$part.parts_color_id -eq $t.color)) {
            $b.BorderThickness = [Windows.Thickness]::new(2)
            $b.BorderBrush = '#DCFA59'
        }
        $b.Add_Click({
            param($button,$event)
            $t = $button.Tag
            if ($s.tab -ne 'Sock') { $s.slot = $t.slot }
            Room-Assign @{parts_name=$t.key;parts_color_id=$t.color;parts_material_id=$t.material;studio_tint=[bool]$t.mod}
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
    $c.SockTabs.Visibility = if ($tab -eq 'Sock') {'Visible'} else {'Collapsed'}
    foreach ($b in $c.SockTabs.Children) { Room-Highlight $b ($b.Tag -eq $s.slot) }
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
    Room-Assign $part
    if ($color -ge 0) { Room-Tiles }
    Room-Edit
    Room-Queue
}
function Room-Light($id) {
    $s.light = $id
    foreach ($b in $c.Lights.Children) { Room-Highlight $b ($b.Tag -eq $id) }
    Room-Background
    Room-Orbit
}
function Room-Image($path) {
    $bitmap = [Windows.Media.Imaging.BitmapImage]::new()
    $stream = [IO.File]::OpenRead($path)
    try {
        $bitmap.BeginInit()
        $bitmap.CacheOption = 'OnLoad'
        $bitmap.StreamSource = $stream
        $bitmap.EndInit()
        $bitmap.Freeze()
    } finally { $stream.Dispose() }
    return $bitmap
}
function Room-Background {
    $id = $s.light
    $i = $c.Backdrop.SelectedIndex
    if ($i -eq 0) {
        $inner = @('#DED3F1','#FFF6DF','#FFF7D1','#FFDBBC','#9DA8CE')[$id]
        $outer = @('#726D8C','#DAB7AA','#B59FA9','#915F68','#393951')[$id]
        $brush = [Windows.Media.RadialGradientBrush]::new([Windows.Media.ColorConverter]::ConvertFromString($inner),[Windows.Media.ColorConverter]::ConvertFromString($outer))
        $brush.RadiusX = $brush.RadiusY = .85
        $c.Model.Background = $brush
    } elseif ($i -eq 5) {
        $c.Model.Background = $s.picture
    } elseif ($i -gt 0) {
        $c.Model.Background = @('#F5F4F2','#383740','#C5DBF1','Transparent')[$i-1]
    }
}
function Room-SavePicture {
    $bitmap = Room-Image (Join-Path $folder 'photo.png')
    $w = $bitmap.PixelWidth
    $h = $bitmap.PixelHeight
    $rect = [Windows.Rect]::new(0,0,$w,$h)
    $visual = [Windows.Media.DrawingVisual]::new()
    $dc = $visual.RenderOpen()
    try {
        $dc.DrawRectangle($c.Model.Background,$null,$rect)
        $dc.DrawImage($bitmap,$rect)
    } finally { $dc.Close() }
    $target = [Windows.Media.Imaging.RenderTargetBitmap]::new($w,$h,96,96,[Windows.Media.PixelFormats]::Pbgra32)
    $target.Render($visual)
    $png = [Windows.Media.Imaging.PngBitmapEncoder]::new()
    $png.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($target))
    $photos = Join-Path $env:BP_STUDIO_HOME 'output\photos'
    [void][IO.Directory]::CreateDirectory($photos)
    $path = Join-Path $photos ('BP-'+[DateTime]::Now.ToString('yyyyMMdd-HHmmss-fffffff')+'.png')
    $stream = [IO.File]::Open($path,'CreateNew','Write')
    try { $png.Save($stream) } finally { $stream.Dispose() }
    return $path
}
function Room-Option($box,$label,$key) {
    $option=[Windows.Controls.ComboBoxItem]::new()
    $option.Content=$label
    $option.Tag=$key
    if ($key) { $option.ToolTip=$key }
    [void]$box.Items.Add($option)
}
function Room-Resolution([int]$w, [int]$h, $key) {
    [pscustomobject]@{Width=$w; Height=$h; Label="$w × $h"; Key=$key}
}
function Room-Aspect {
    $custom = $c.Aspect.SelectedIndex -eq $s.info.formats.Count
    $c.CustomFrame.Visibility = if ($custom) { 'Visible' } else { 'Collapsed' }
    $s.badRatio = $false
    if ($custom) {
        $x = $y = 0
        $s.badRatio = !([int]::TryParse($c.RatioW.Text,[ref]$x) -and [int]::TryParse($c.RatioH.Text,[ref]$y) -and
            $x -ge 1 -and $x -le 4096 -and $y -ge 1 -and $y -le 4096 -and $x -le 8*$y -and $y -le 8*$x)
        if ($s.badRatio) {
            $c.RatioHint.Text=Tr 'RoomRatioError'
            $c.RatioHint.Foreground='#FFB39C'
            $c.Photo.IsEnabled=$false
            $c.PhotoSize.IsEnabled=$false
            return
        }
        $c.RatioHint.Text=Tr 'RoomRatioHint'
        $c.RatioHint.Foreground='#C6C3D2'
    } else {
        $format=$s.info.formats[$c.Aspect.SelectedIndex]
        $x=[int]$format.width
        $y=[int]$format.height
    }
    # Use whole multiples for common ratios, even if entered as pixel sizes.
    $g=$x; $n=$y
    while ($n) { $rem=$g % $n; $g=$n; $n=$rem }
    $a=[int]($x/$g); $b=[int]($y/$g)
    $long=[math]::Max($a,$b)
    if ($custom) {
        # Reserve rounding room inside the shared 574 x 756 preview buffer.
        $factor=[math]::Min(1280.0/$long,[math]::Sqrt(430000.0/($a*$b)))
        if ($long -le 64) { $factor=[math]::Floor($factor) }
        $w=[int]($a*$factor); $h=[int]($b*$factor)
        $s.aspect=@($w,$h)
    } else {
        $w=$x; $h=$y
        $s.aspect=$format.name
    }
    $key=$c.PhotoSize.SelectedItem.Key
    # Keep the same resolution tier when switching between orientations.
    $edges = switch ($long) {
        1  { 1024,1536,2048,4096 }
        3  { 1200,1920,3000,3840 }
        7  { 1260,1890,2520,3780 }
        54 { 1080,1944,3024,3780 }
        default { 1280,1920,2560,3840 }
    }
    $options=@(
        for ($i=0; $i -lt $edges.Count; $i++) {
            $factor=$edges[$i]/[double]$long
            if ($long -le 64) { $factor=[math]::Round($factor) }
            Room-Resolution ($a*$factor) ($b*$factor) "tier$i"
        }
        if (!$custom) {
            Room-Resolution ($w*2) ($h*2) '2x'
            Room-Resolution ($w*3) ($h*3) '3x'
            if (!$key) { $key='3x' }
        } elseif ($x -ge 64 -and $y -ge 64) {
            Room-Resolution $x $y 'input'
        }
    )
    $choices=@($options | Sort-Object Width,Height -Unique)
    $selected=$options | Where-Object Key -eq $key | Select-Object -First 1
    if ($custom -and $x -ge 64 -and $y -ge 64) { $selected=$options[-1] }
    if (!$selected) { $selected=$options[1] }
    $c.PhotoSize.ItemsSource=$choices
    $c.PhotoSize.SelectedValue=$selected.Label
    $c.PhotoSize.IsEnabled=$true
    $c.Model.Width=$w
    $c.Model.Height=$h
    if ($s.live) {
        $c.Still.Source=$s.stream.Framing($w,$h)
    } elseif ($s.busy -ne 'init') { Room-Queue }
    Room-Buttons
}
function Room-SetupScene {
    Room-Option $c.Motion (Tr 'RoomMotion') ''
    Room-Option $c.Expression (Tr 'RoomFollow') '@motion'
    Room-Option $c.Expression (Tr 'RoomFace') ''
    foreach ($entry in $s.info.faces.GetEnumerator()) { Room-Option $c.Expression $entry.Value $entry.Key }
    Room-Option $c.Mouth (Tr 'RoomMouth') ''
    foreach ($entry in $s.info.mouths.GetEnumerator()) { Room-Option $c.Mouth $entry.Value $entry.Key }
    $c.Mouth.SelectedIndex=0
    $c.Mouth.Add_SelectionChanged({ Room-Queue })
    foreach ($format in $s.info.formats) {
        [void]$c.Aspect.Items.Add($(if ($format.name) { $format.name } else { Tr 'RoomNative' }))
    }
    [void]$c.Aspect.Items.Add((Tr 'RoomCustom'))
    $c.Quality.ItemsSource=(Tr 'RoomQuality').Split('|')
    $c.Quality.SelectedIndex=1
    $c.PhotoSize.DisplayMemberPath=$c.PhotoSize.SelectedValuePath='Label'
    $c.Aspect.SelectedIndex=0
    Room-Aspect
    $c.Aspect.Add_SelectionChanged({ Room-Aspect })
    foreach ($box in $c.RatioW,$c.RatioH) {
        $box.Add_TextChanged({ if ($c.Aspect.SelectedIndex -eq $s.info.formats.Count) { Room-Aspect } })
    }
    $c.Motion.IsEnabled=$false
    $c.Motion.SelectedIndex=$c.Expression.SelectedIndex=0
    $c.Motion.Add_SelectionChanged({ Room-NewClip })
    $c.Expression.Add_SelectionChanged({
        if ($c.Motion.SelectedIndex -gt 0) { Room-Queue } else { Room-NewClip }
    })
    foreach ($title in (Tr 'RoomBackgrounds').Split('|')) { [void]$c.Backdrop.Items.Add($title) }
    $c.Backdrop.SelectedIndex=0
    $c.Backdrop.Add_SelectionChanged({ Room-Background })
    foreach ($key in 'Head','L','R') {
        $label = switch ($key) { 'Head' {Tr 'RoomHead'} 'L' {Tr 'RoomLeft'} 'R' {Tr 'RoomRight'} }
        $b=Room-Button $label $key
        $b.IsEnabled=$false
        $b.Add_Click({
            param($button,$event)
            $d=$s.details[$button.Tag]
            $d.on=!$d.on
            Room-Highlight $button $d.on
            Room-Details
        })
        [void]$c.DetailSwitches.Children.Add($b)
        $box=[Windows.Controls.StackPanel]::new()
        $box.Margin=[Windows.Thickness]::new(4)
        $box.Tag=$key
        $box.Add_MouseWheel({
            param($sender,$event)
            $d=$s.details[$sender.Tag]
            $d.zoom=[math]::Max(.75,[math]::Min(3.,$d.zoom+[math]::Sign($event.Delta)*.25))
            Room-Orbit
        })
        $box.Background='#454254'
        $box.Visibility='Collapsed'
        $view=[Windows.Controls.Image]::new()
        $view.Width=$view.Height=160
        $view.IsHitTestVisible=$false
        if ($s.live) { $view.Source=$s.stream.Image($s.details.Count+1) }
        $caption=[Windows.Controls.TextBlock]::new()
        $caption.Text=$label
        $caption.TextAlignment='Center'
        $caption.Margin=[Windows.Thickness]::new(4)
        [void]$box.Children.Add($view)
        [void]$box.Children.Add($caption)
        [void]$c.Details.Children.Add($box)
        $s.details[$key]=@{zoom=1.;box=$box;view=$view;on=$false;button=$b}
    }
}
function Room-Details {
    foreach ($key in $s.details.Keys) {
        $d=$s.details[$key]
        $d.button.IsEnabled=$s.live -and $s.anchors -contains $key
        $d.box.Visibility=if ($d.on -and $d.button.IsEnabled) {'Visible'} else {'Collapsed'}
    }
    Room-Orbit
}
function Room-Orbit {
    $angle=$c.Angle.Value
    $c.AngleLabel.Text=([math]::Round($angle).ToString()+'°')
    if ($s.live) {
        $d=$s.details
        $s.stream.View($angle,$s.zoom,$s.panX,$s.panY,$s.light,
                       ($d.Head.zoom*[int]$d.Head.on),($d.L.zoom*[int]$d.L.on),($d.R.zoom*[int]$d.R.on),$s.pitch,$s.heading)
    } elseif ($s.info -and $s.busy -notin 'photo','blend','vrc') { Room-Queue }
}
function Room-Zoom($value,$x=0,$y=0) {
    $z=[math]::Max(.5,[math]::Min(5.,[double]$value))
    $s.panX=[math]::Max(-2.,[math]::Min(2.,$s.panX+$x*(1/$s.zoom-1/$z)))
    $s.panY=[math]::Max(-2.,[math]::Min(2.,$s.panY+$y*(1/$s.zoom-1/$z)))
    $s.zoom=$z
    $c.Zoom.Content=([math]::Round($z,2).ToString()+'×')
    Room-Orbit
}
$c.Picture.Add_Click({
    $dialog=[Microsoft.Win32.OpenFileDialog]::new()
    $dialog.Filter='PNG / JPEG / BMP|*.png;*.jpg;*.jpeg;*.bmp'
    if ($dialog.ShowDialog($room)) {
        try {
            $brush=[Windows.Media.ImageBrush]::new((Room-Image $dialog.FileName))
            $brush.Stretch='UniformToFill'
            $s.picture=$brush
            if ($c.Backdrop.Items.Count -eq 5) { [void]$c.Backdrop.Items.Add((Tr 'RoomImage')) }
            $c.Backdrop.SelectedIndex=5
            Room-Background
        } catch { Room-Status $_.Exception.Message }
    }
})
function Room-Aim {
    if ($s.aimBusy) { return }
    if ($s.stream) {
        $s.stream.Aim($c.HeadYaw.Value,$c.HeadPitch.Value,$c.HeadRoll.Value,$c.EyeX.Value,$c.EyeY.Value)
    }
    if (!$s.live -and $s.info) { Room-Queue }
}
function Room-Center($sliders) {
    $s.aimBusy=$true
    try { foreach ($slider in $sliders) { $slider.Value=0 } }
    finally { $s.aimBusy=$false }
    Room-Aim
}
$headAngles=@($c.HeadYaw,$c.HeadPitch,$c.HeadRoll)
$eyeAngles=@($c.EyeX,$c.EyeY)
foreach ($slider in ($headAngles+$eyeAngles)) { $slider.Add_ValueChanged({ Room-Aim }) }
$c.HeadReset.Add_Click({ Room-Center $headAngles })
$c.EyeReset.Add_Click({ Room-Center $eyeAngles })
$c.AimToggle.Add_Click({
    $open=$c.AimPanel.Visibility -ne 'Visible'
    $c.AimPanel.Visibility=if ($open) { 'Visible' } else { 'Collapsed' }
    Room-Highlight $c.AimToggle $open
})
$c.AimClose.Add_Click({ $c.AimPanel.Visibility='Collapsed'; Room-Highlight $c.AimToggle $false })
$c.Photo.Add_Click({ Room-Send 'photo' })
function Room-Wrap([double]$value) { (($value+180)%360+360)%360-180 }
function Room-Turn([double]$yaw,[double]$tilt) {
    if (!$s.together) { $s.pitch=[math]::Max(-87.,[math]::Min(82.,$s.pitch+$tilt)) }
    if ($yaw) { $c.Angle.Value=Room-Wrap ($c.Angle.Value+$yaw) }
    else { Room-Orbit }
}
$c.Angle.Add_ValueChanged({
    $angle=$c.Angle.Value
    if ($s.together) { $s.heading=Room-Wrap ($s.heading+$angle-$s.previousAngle) }
    $s.previousAngle=$angle
    Room-Orbit
})
$c.Front.Add_Click({
    $s.pitch=$s.heading=$s.previousAngle=0.
    $c.Angle.Value=0
    $s.panX=$s.panY=0.
    foreach ($d in $s.details.Values) { $d.zoom=1. }
    Room-Zoom 1
})
$c.ResetSize.Add_Click({
    $s.panX=$s.panY=0.
    Room-Zoom 1
})
$c.Zoom.Add_Click({
    if ($s.zoom -ge 3) { $s.panX=$s.panY=0.; Room-Zoom 1 } else { Room-Zoom ($s.zoom+1) }
})
$c.View.Add_MouseWheel({
    param($sender,$event)
    $pt=$event.GetPosition($c.Model)
    $height=$c.Model.Height
    Room-Zoom ($s.zoom+[math]::Sign($event.Delta)*.25) (($pt.X-$c.Model.Width/2)/$height) (($height/2-$pt.Y)/$height)
})
$c.View.Add_MouseDown({
    param($sender,$event)
    [void]$sender.Focus()
    $s.drag=$event.GetPosition($sender)
    $s.panning=$event.ChangedButton -eq 'Right'
    $s.startX=$s.panX
    $s.startY=$s.panY
    [void]$sender.CaptureMouse()
})
$c.View.Add_MouseMove({
    param($sender,$event)
    if (!$sender.IsMouseCaptured) { return }
    $pt=$event.GetPosition($sender)
    $dx=$pt.X-$s.drag.X
    if ($s.panning) {
        $scale=[math]::Max(1.,[math]::Min($sender.ActualHeight,$sender.ActualWidth*$c.Model.Height/$c.Model.Width)*$s.zoom)
        $s.panX=[math]::Max(-2.,[math]::Min(2.,$s.startX-$dx/$scale))
        $s.panY=[math]::Max(-2.,[math]::Min(2.,$s.startY+($pt.Y-$s.drag.Y)/$scale))
        Room-Orbit
    } else {
        $delta=$dx*360/[math]::Max(1.,$sender.ActualWidth)
        $tilt=($pt.Y-$s.drag.Y)*160/[math]::Max(1.,$sender.ActualHeight)
        $s.drag=$pt
        Room-Turn (-$delta) $tilt
    }
})
$c.View.Add_MouseUp({ $c.View.ReleaseMouseCapture() })
$room.Add_Deactivated({ $c.View.ReleaseMouseCapture() })
$c.CoRotate.Add_Click({
    $s.together = !$s.together
    Room-Highlight $c.CoRotate $s.together
})

# Only the latest requested frame crosses the shared-memory boundary.
# Drive the clock from elapsed time, even if EEVEE misses a display tick.
$playClock = [Windows.Threading.DispatcherTimer]::new()
$playClock.Interval = [TimeSpan]::FromMilliseconds(60)
function Room-Frame([int]$sample, [bool]$displayOnly=$false) {
    $s.adjusting=$true
    try { $c.Moment.Value=$sample } finally { $s.adjusting=$false }
    $prefix=if ($sample -ge $s.sourceFrames) { (Tr 'RoomBridge')+' ' } else { '' }
    $c.FrameLabel.Text=$prefix+($sample+1)+' / '+$s.count
    if ($s.live -and !$displayOnly) { $s.stream.Seek($sample) }
}
function Room-Playback([bool]$enabled) {
    $playClock.Stop()
    if ($s.stream) { $s.stream.Stop() }
    $s.playing=$enabled -and $s.live -and $s.count -gt 1
    $c.Play.IsEnabled=$s.live
    if ($s.playing) {
        $c.PlayIcon.Visibility='Collapsed'
        $c.PauseIcon.Visibility='Visible'
        $c.Play.ToolTip=Tr 'RoomPause'
        $s.stream.Play([int]$c.Moment.Value,$s.count,$s.rate)
        $playClock.Start()
    } else {
        $c.PlayIcon.Visibility='Visible'
        $c.PauseIcon.Visibility='Collapsed'
        $c.Play.ToolTip=Tr 'RoomPlay'
    }
    [Windows.Automation.AutomationProperties]::SetName($c.Play, $c.Play.ToolTip)
}
function Room-NewClip {
    if ($s.stream) { $s.stream.Stop() }
    $s.playing=$true
    $c.Transport.IsEnabled=$false
    Room-Frame 0
    Room-Queue
}
function Room-Pause {
    $capture=$playClock.IsEnabled -and $s.live
    Room-Playback $false
    if ($capture) { Room-Frame $s.stream.Displayed }
}
function Room-Step([int]$delta) {
    Room-Pause
    Room-Frame (([int]$c.Moment.Value+$delta+$s.count)%$s.count)
    if (!$s.live) { Room-Queue }
}
$c.Play.Add_Click({ if ($s.playing) { Room-Pause } else { Room-Playback $true } })
$c.BackFrame.Add_Click({ Room-Step -1 })
$c.ForwardFrame.Add_Click({ Room-Step 1 })
$c.Moment.Add_PreviewMouseLeftButtonDown({ Room-Pause })
$c.Moment.Add_ValueChanged({
    if (!$s.adjusting) {
        Room-Playback $false
        Room-Frame ([int]$c.Moment.Value)
        if (!$s.live) { Room-Queue }
    }
})
$playClock.Add_Tick({
    # Reflect the frame actually presented. Never seek from the UI timer.
    if ($s.live -and $s.stream.Displayed -ne $c.Moment.Value) { Room-Frame $s.stream.Displayed $true }
})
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
        if ($t.slot -eq 'sockR') { continue }
        if ($t.slot -eq 'sockL') { [void]$s.groups.Sock.Add($t) }
        else { [void]$s.groups[$t.slot].Add($t) }
        if ($t.mod -and $t.slot -notlike 'sock*') { [void]$s.groups.MOD.Add($t) }
    }
}
function Room-Init {
    foreach ($key in 'upper','lower','hat','gloves','shoes','Sock','underwear','top','glasses','facewear','earL','earR','ring','back','tail','MOD','hair') {
        $s.groups[$key] = [Collections.ArrayList]::new()
        if ($key -eq 'hair') { continue }
        $b = Room-Button (Tr ('Room'+$key)) $key
        $b.Padding = [Windows.Thickness]::new(6,5,6,5)
        $b.Add_Click({param($button,$event) Room-Tab $button.Tag})
        [void]$c.Tabs.Children.Add($b)
    }
    foreach ($slot in 'Sock','sockL','sockR') {
        $title = if ($slot -eq 'Sock') {Tr 'RoomBoth'} else {Tr ('Room'+$slot)}
        $b = Room-Button $title $slot
        $b.Add_Click({
            param($button,$event)
            $s.slot=$button.Tag
            foreach ($child in $c.SockTabs.Children) { Room-Highlight $child ($child.Tag -eq $s.slot) }
            Room-Edit
            Room-Tiles
        })
        [void]$c.SockTabs.Children.Add($b)
    }
    Room-Catalog
    Room-SetupScene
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
        $b.Add_Click({param($button,$event) Room-Light $button.Tag})
        [void]$c.Lights.Children.Add($b)
    }
    Room-Light 2
    Room-Tab 'upper'
    $s.busy = ''
    Room-Send 'preview'
}

$c.Prev.Add_Click({ $s.page--; Room-Tiles })
$c.Next.Add_Click({ $s.page++; Room-Tiles })
$c.Search.Add_TextChanged({ $s.page=0; Room-Tiles })
$c.UndoItem.Add_Click({ Room-Assign $null; Room-Refresh })
$c.ClearItem.Add_Click({ Room-Assign @{parts_name=''}; Room-Refresh })
$c.Reset.Add_Click({ Room-Center ($headAngles+$eyeAngles); $s.changes.Clear(); $c.Extend.IsChecked = $s.info.extend; Room-Refresh })
$c.Extend.Add_Click({ Room-Queue })
$c.Finger.Add_SelectionChanged({ Room-Change })
$c.Hand.Add_SelectionChanged({ Room-Change })
$c.Sat.Add_ValueChanged({ Room-Change })
$c.Lum.Add_ValueChanged({ Room-Change })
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
    if ($s.busy -or ($action -in 'vrc','blend','photo' -and (!$s.valid -or $s.pending))) { return }
    if ($action -in 'photo','vrc','blend') { Room-Pause }
    if ($action -eq 'preview' -and $s.live -and $s.playing) { $s.stream.PreparePlayback() }
    $s.busy = $action
    $s.pending = $false
    Room-Buttons
    $packet = @{action=$action;changes=$s.changes;extend=[bool]$c.Extend.IsChecked;light=$s.light;angle=$c.Angle.Value
                aim=@($c.HeadYaw.Value,$c.HeadPitch.Value,$c.HeadRoll.Value,$c.EyeX.Value,$c.EyeY.Value)
                aspect=$s.aspect
                pitch=$s.pitch;heading=$s.heading;hd=($c.Quality.SelectedIndex -eq 1);zoom=$s.zoom;pan=@($s.panX,$s.panY)
                take=$c.Motion.SelectedItem.Tag;face=$c.Expression.SelectedItem.Tag;mouth=$c.Mouth.SelectedItem.Tag;frame=[int]$c.Moment.Value
                actions=[bool]$c.Actions.IsChecked}
    if ($action -eq 'photo') {
        $size=$c.PhotoSize.SelectedItem
        $packet.resolution=@($size.Width,$size.Height)
        Room-Status (Tr 'RoomRendering')
    }
    if ($action -eq 'metadata') {
        $packet.folder = [Uri]::EscapeDataString($packPath)
        Room-Status (Tr 'RoomLoading')
    }
    try {
        $proc.StandardInput.WriteLine($rosterJson.Serialize($packet))
        $proc.StandardInput.Flush()
        if ($s.stream) { $s.stream.Notify() }
    } catch { Room-Fail $_.Exception.Message }
}
function Room-Fail($message) {
    if ($s.live -and $s.busy -in 'photo','blend','vrc' -and !$proc.HasExited) { Room-Queue }
    if ($s.busy -notin 'photo','blend','vrc','motions') { $s.valid = $false }
    $s.busy = ''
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
    if ($msg.type -eq 'fallback') {
        $s.live=$false
        $c.Details.Visibility='Collapsed'
        $c.DetailSwitches.IsEnabled=$false
        Room-Queue
        return
    }
    if ($msg.type -eq 'error') { Room-Fail $msg.message; return }
    $s.busy = ''
    if ($msg.type -eq 'motions') {
        foreach ($entry in $msg.items.GetEnumerator()) {
            Room-Option $c.Motion $entry.Value $entry.Key
        }
        $c.Motion.IsEnabled = $msg.items.Count -gt 0
        if (!$msg.items.Count) { Room-Status (Tr 'RoomNoMotion') }
        Room-Buttons
        return
    }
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
    Room-Complete $msg
}
function Room-Complete($msg) {
    if ($s.pending) { return }
    $notes = ''
    if ($msg.warnings.Count) { $notes = '   ·   ' + ((Tr 'Notes') -f $msg.warnings.Count) }
    $tip = (Tr 'RoomHint') + [Environment]::NewLine + ($msg.warnings -join [Environment]::NewLine)
    if ($msg.type -eq 'photo') {
        $s.file = Room-SavePicture
        if ($s.live -and !$msg.live) {
            $s.live=$false
            Room-Queue
        }
        $c.Open.Visibility = 'Visible'
        $ui.OpenFolder.IsEnabled = $true
        Room-Status (((Tr 'RoomDone') -f [IO.Path]::GetFileName($s.file)) + $notes) $tip
    } elseif ($msg.type -eq 'preview') {
        if (!$msg.live) {
            $s.live=$false
            $c.Still.Source=Room-Image (Join-Path $folder 'preview.png')
            $c.DetailSwitches.IsEnabled=$false
            $c.Details.Visibility='Collapsed'
        } else {
            $s.anchors=$msg.anchors
            Room-Details
        }
        $s.count=[int]$msg.frames
        $s.sourceFrames=[int]$msg.sourceFrames
        $s.rate=[double]$msg.rate
        $s.adjusting=$true
        try { $c.Moment.Maximum=$s.count-1 } finally { $s.adjusting=$false }
        Room-Frame ([int]$c.Moment.Value)
        $c.Transport.IsEnabled=$s.count -gt 1
        Room-Playback $s.playing
        $s.hidden = $msg.hidden
        $s.sock = $msg.sock
        if ($s.slot -like 'sock*') {
            Room-Edit
            Room-Tiles
        } else { Room-Conflict }
        $s.valid = $true
        $hint = if ($s.live) {Tr 'RoomCamera'} else {Tr 'RoomFallback'}
        Room-Status ($hint + $notes) $tip
        if (!$s.indexed) { $s.indexed=$true; Room-Send 'motions' }
    } elseif ($msg.type -eq 'saved') {
        if ($s.live) { Room-Queue }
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
                $s.valid = $s.pending = $false
                Room-Fail (Tr 'RoomClosed')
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
    if ($s.busy -in 'vrc','blend','photo') {
        $event.Cancel = [Windows.MessageBox]::Show($room,(Tr 'RoomCancel'),'BP Character Studio','YesNo','Warning') -ne 'Yes'
    }
})
Room-Buttons
Room-Status (Tr 'RoomLoading')
$proc = $null
[void][IO.Directory]::CreateDirectory($folder)
try {
    try {
        if (!('WardrobeTurn' -as [type])) {
            Add-Type -Path (Join-Path $studioScripts 'ui\WardrobeTurn.cs') -ReferencedAssemblies System.Core,WindowsBase,PresentationCore
        }
        $s.stream=[WardrobeTurn]::new()
        $c.Still.Source=$s.stream.Image(0)
        # Blender 4.4's experimental Vulkan backend can crash on repeated
        # offscreen readback. Keep this choice local to the hidden window.
        $start.Arguments=$start.Arguments.Replace('--background ', '--gpu-backend opengl -noaudio -p 0 0 320 240 ')
        $start.WindowStyle='Hidden'
        $start.EnvironmentVariables['BP_ROOM_VIEW']=$s.stream.Name
        foreach ($key in 'TEMP','TMP','TMPDIR') { $start.EnvironmentVariables[$key]=$folder }
        $s.live=$true
    } catch { Write-Warning $_.Exception.Message }
    $proc = [Diagnostics.Process]::Start($start)
    $ui.Key.Clear()
    $s.read = $proc.StandardOutput.ReadLineAsync()
    $s.stderr = $proc.StandardError.ReadToEndAsync()
    $clock.Start()
    [void]$room.ShowDialog()
} finally {
    $playClock.Stop()
    if ($s.stream) { $s.stream.Stop() }
    $clock.Stop()
    if ($proc) {
        if (!$proc.HasExited) {
            $proc.StandardInput.Close()
            if ($s.stream) { $s.stream.Notify() }
            if (!$proc.WaitForExit(2500)) {
                # Blender may finish exiting between WaitForExit and taskkill.
                try { & taskkill.exe /PID $proc.Id /T /F 2>&1 | Out-Null }
                catch { if (!$proc.HasExited) { Write-Warning $_.Exception.Message } }
                [void]$proc.WaitForExit(2000)
            }
        }
        $proc.Dispose()
    }
    if ($s.stream) { $s.stream.Dispose() }
    Remove-Item -LiteralPath $folder -Recurse -Force -ErrorAction SilentlyContinue
}
