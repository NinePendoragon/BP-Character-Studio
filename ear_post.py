"""Blender 4.4 implementation of the ear region of the BP post-outline pass."""
from ear_outline import EAR_REGION
from materials import material_scalar

NORMAL = "BP Ear View Normal"
CONTROL = "BP Ear Outline"


def ear_outputs(mat, ear, packed):
    import bpy
    if ear.data.attributes.get(EAR_REGION) is None:
        return
    tree = mat.node_tree
    link = tree.links.new
    nodes = tree.nodes
    region = nodes.new("ShaderNodeAttribute")
    region.attribute_name = EAR_REGION
    channel = nodes.new("ShaderNodeSeparateXYZ")
    link(region.outputs["Vector"], channel.inputs[0])
    mask = channel.outputs["X"]
    normal = nodes.new("ShaderNodeNewGeometry")
    view = nodes.new("ShaderNodeVectorTransform")
    view.vector_type = "NORMAL"
    view.convert_from = "WORLD"
    view.convert_to = "CAMERA"
    link(normal.outputs["Normal"], view.inputs[0])
    covered = nodes.new("ShaderNodeVectorMath")
    covered.operation = "SCALE"
    link(view.outputs[0], covered.inputs[0])
    link(mask, covered.inputs["Scale"])

    # AvatarFace PS writes alpha > 0.5 to the keep channel; it never mixes
    # the ink into albedo. Preserve this independently from the hull.
    keep = nodes.new("ShaderNodeMath")
    keep.operation = "GREATER_THAN"
    link(packed.outputs["Alpha"], keep.inputs[0])
    keep.inputs[1].default_value = 0.5
    local = nodes.new("ShaderNodeMath")
    local.operation = "MULTIPLY"
    link(keep.outputs[0], local.inputs[0])
    link(mask, local.inputs[1])

    camera = nodes.new("ShaderNodeCameraData")
    distances = [material_scalar(mat.name, "Distance" + k, v) / 100
                 for k, v in zip(("Near", "Middle", "Far"), (0.5, 300, 6000))]
    widths = [material_scalar(mat.name, "Weight" + k, v)
              for k, v in zip(("Near", "Middle", "Far"), (1, .4, .2))]
    width = nodes.new("ShaderNodeMath")
    width.operation = "ADD"
    for j in range(2):
        ramp = nodes.new("ShaderNodeMapRange")
        ramp.clamp = True
        link(camera.outputs["View Distance"], ramp.inputs["Value"])
        ramp.inputs["From Min"].default_value = distances[j]
        ramp.inputs["From Max"].default_value = distances[j + 1]
        ramp.inputs["To Min"].default_value = widths[0] if j == 0 else 0
        ramp.inputs["To Max"].default_value = widths[1] if j == 0 else widths[2] - widths[1]
        link(ramp.outputs["Result"], width.inputs[j])
    control = nodes.new("ShaderNodeCombineXYZ")
    link(mask, control.inputs[0])
    link(local.outputs[0], control.inputs[1])
    width_signal = width.outputs[0]
    if len(ear.data.uv_layers) >= 2:
        uv = nodes.new("ShaderNodeUVMap")
        uv.uv_map = ear.data.uv_layers[1].name
        components = nodes.new("ShaderNodeSeparateXYZ")
        link(uv.outputs[0], components.inputs[0])
        weighted = nodes.new("ShaderNodeMath")
        weighted.operation = "MULTIPLY"
        link(width_signal, weighted.inputs[0])
        link(components.outputs["X"], weighted.inputs[1])
        width_signal = weighted.outputs[0]
    link(width_signal, control.inputs[2])

    layer = bpy.context.view_layer
    for name, value in ((NORMAL, covered.outputs[0]), (CONTROL, control.outputs[0])):
        if layer.aovs.get(name) is None:
            aov = layer.aovs.add()
            aov.name = name
            aov.type = "COLOR"
        out = nodes.new("ShaderNodeOutputAOV")
        out.aov_name = name
        link(value, out.inputs["Color"])


def composite_ears(scene, layer, ink):
    """Use projected-normal +/- neighbours, as in the high-quality game pass."""
    if layer.aovs.get(CONTROL) is None:
        return
    scene.use_nodes = True
    tree = scene.node_tree
    nodes, link = tree.nodes, tree.links.new
    passes = next((n for n in nodes if n.type == "R_LAYERS" and n.layer == layer.name), None)
    if passes is None:
        passes = nodes.new("CompositorNodeRLayers")
        passes.layer = layer.name
    output = next((n for n in nodes if n.type == "COMPOSITE"), None)
    if output is None:
        output = nodes.new("CompositorNodeComposite")
    layer.update_render_passes()
    normal = passes.outputs[NORMAL]
    control = passes.outputs[CONTROL]

    def split(socket):
        n = nodes.new("CompositorNodeSeparateColor")
        link(socket, n.inputs[0])
        return n.outputs

    def math(op, a, b):
        n = nodes.new("CompositorNodeMath")
        n.operation = op
        for socket, value in zip(n.inputs, (a, b)):
            if isinstance(value, (int, float)):
                socket.default_value = value
            else:
                link(value, socket)
        return n.outputs[0]

    center = split(normal)
    region, keep, width = list(split(control))[:3]

    def sample(image, scale):
        shift = nodes.new("CompositorNodeDisplace")
        link(image, shift.inputs[0])
        # The color-to-vector conversion preserves the signed view-space XY.
        link(normal, shift.inputs[1])
        link(scale, shift.inputs[2])
        link(scale, shift.inputs[3])
        return split(shift.outputs[0])

    def similarity(scale):
        other = sample(normal, scale)
        products = [math("MULTIPLY", center[i], other[i]) for i in range(3)]
        dot = math("ADD", products[2], math("ADD", products[0], products[1]))
        # Outside this visible surface the game substitutes the center normal.
        valid = sample(control, scale)[0]
        return math("MULTIPLY", .5, math("ADD", math("ADD", 1, dot), math("SUBTRACT", 1, valid)))

    continuity = math("MULTIPLY", similarity(width), similarity(math("MULTIPLY", -1, width)))
    amount = math("SUBTRACT", region, math("MULTIPLY", keep, continuity))
    amount.node.use_clamp = True
    image = output.inputs["Image"]
    base = image.links[0].from_socket if image.is_linked else passes.outputs["Image"]
    mix = nodes.new("CompositorNodeMixRGB")
    mix.label = "耳部 · 游戏屏幕空间勾线"
    link(amount, mix.inputs[0])
    link(base, mix.inputs[1])
    mix.inputs[2].default_value = (*ink, 1)
    link(mix.outputs[0], output.inputs["Image"])
