"""Blender API differences for Geometry Nodes controls and scene compositing."""


def modifier_input(modifier, identifier):
    """Newer Blender exposes typed RNA inputs in place of modifier ID properties."""
    inputs = getattr(getattr(modifier, "properties", None), "inputs", None)
    return getattr(inputs, identifier) if inputs is not None else None


def set_modifier_input(modifier, identifier, value):
    field = modifier_input(modifier, identifier)
    if field is None:
        modifier[identifier] = value
    else:
        field.value = value


def modifier_input_path(modifier, identifier):
    field = modifier_input(modifier, identifier)
    if field is None:
        return f'{modifier.path_from_id()}["{identifier}"]'
    return field.path_from_id("value")


def scene_compositor(scene):
    if hasattr(scene, "compositor_effects"):
        effect = scene.compositor_effects.active
        return effect.node_group if effect else None
    if hasattr(scene, "compositing_node_group"):
        return scene.compositing_node_group
    return scene.node_tree


def compositor(scene, layer):
    """Share one render layer and final image between the ear and body passes."""
    import bpy

    if hasattr(scene, "compositor_effects") or hasattr(scene, "compositing_node_group"):
        tree = scene_compositor(scene)
        if tree is None:
            tree = bpy.data.node_groups.new("BP 描边合成", "CompositorNodeTree")
            if hasattr(scene, "compositor_effects"):
                effect = scene.compositor_effects.new("BP 描边合成")
                effect.node_group = tree
            else:
                scene.compositing_node_group = tree
        output = next((n for n in tree.nodes if n.type == "GROUP_OUTPUT" and n.is_active_output), None)
        if output is None:
            output = tree.nodes.new("NodeGroupOutput")
        if "Image" not in output.inputs:
            tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    else:
        scene.use_nodes = True
        tree = scene.node_tree
        output = next((n for n in tree.nodes if n.type == "COMPOSITE"), None)
        if output is None:
            output = tree.nodes.new("CompositorNodeComposite")
    passes = next((n for n in tree.nodes if n.type == "R_LAYERS" and n.layer == layer.name), None)
    if passes is None:
        passes = tree.nodes.new("CompositorNodeRLayers")
        passes.scene = scene
        passes.layer = layer.name
    layer.update_render_passes()
    return tree, passes, output


def _connect(tree, value, socket):
    if isinstance(value, (int, float, tuple)):
        socket.default_value = value
    else:
        tree.links.new(value, socket)


def composite_math(tree, op, a, b=0):
    import bpy
    kind = "CompositorNodeMath" if hasattr(bpy.types, "CompositorNodeMath") else "ShaderNodeMath"
    node = tree.nodes.new(kind)
    node.operation = op
    _connect(tree, a, node.inputs[0])
    _connect(tree, b, node.inputs[1])
    return node.outputs[0]


def replace_alpha(tree, color, alpha):
    node = tree.nodes.new("CompositorNodeSetAlpha")
    if "Type" in node.inputs:
        node.inputs["Type"].default_value = "Replace Alpha"
    else:
        node.mode = "REPLACE_ALPHA"
    _connect(tree, color, node.inputs["Image"])
    _connect(tree, alpha, node.inputs["Alpha"])
    return node.outputs[0]


def composite_mix(tree, fac, a, b, mode="MIX", *, clamp=False, label=""):
    import bpy
    legacy = hasattr(bpy.types, "CompositorNodeMixRGB")
    if legacy:
        node = tree.nodes.new("CompositorNodeMixRGB")
        node.use_clamp = clamp
        inputs, result = node.inputs, node.outputs[0]
    else:
        node = tree.nodes.new("ShaderNodeMix")
        node.data_type = "RGBA"
        node.clamp_factor = False
        node.clamp_result = clamp
        inputs = [socket for socket in node.inputs if socket.enabled]
        result = next(socket for socket in node.outputs if socket.enabled)
    node.label = label
    node.blend_type = mode
    for value, socket in zip((fac, a, b), inputs):
        _connect(tree, value, socket)
    if legacy:
        return result
    # The old compositor kept A's alpha even when mixing with an opaque color.
    if isinstance(a, tuple):
        alpha = a[3]
    else:
        split = tree.nodes.new("CompositorNodeSeparateColor")
        _connect(tree, a, split.inputs[0])
        alpha = split.outputs["Alpha"]
    return replace_alpha(tree, result, alpha)


def composite_shift(tree, image, direction, sx, sy):
    node = tree.nodes.new("CompositorNodeDisplace")
    _connect(tree, image, node.inputs[0])
    if "Displacement" in node.inputs:
        # Blender 5 folds the two scale sockets into a single XY displacement.
        scale = tree.nodes.new("ShaderNodeCombineXYZ")
        _connect(tree, sx, scale.inputs[0])
        _connect(tree, sy, scale.inputs[1])
        product = tree.nodes.new("ShaderNodeVectorMath")
        product.operation = "MULTIPLY"
        _connect(tree, direction, product.inputs[0])
        _connect(tree, scale.outputs[0], product.inputs[1])
        _connect(tree, product.outputs[0], node.inputs["Displacement"])
        node.inputs["Interpolation"].default_value = "Anisotropic"
    else:
        # 4.5 kept separate scale inputs but its direction is already XY.
        if isinstance(direction, tuple):
            direction = direction[:len(node.inputs[1].default_value)]
        for i, value in enumerate((direction, sx, sy), 1):
            _connect(tree, value, node.inputs[i])
    return node.outputs[0]
