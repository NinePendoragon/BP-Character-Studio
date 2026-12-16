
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
