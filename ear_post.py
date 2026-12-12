"""Blender 4.4 implementation of the ear region of the BP post-outline pass."""

NORMAL = "BP Ear View Normal"
CONTROL = "BP Ear Outline"


def ear_geometry_normals(points, triangles):
    """Average unit face normals by corner angle across coincident UV splits."""
    import numpy as np

    corners = points[triangles]
    a = np.roll(corners, -1, axis=1) - corners
    b = np.roll(corners, 1, axis=1) - corners
    cross = np.cross(a, b)
    lengths = np.linalg.norm(cross, axis=2)
    angles = np.arctan2(lengths, np.sum(a * b, axis=2))
    weighted = cross * (angles / np.maximum(lengths, 1e-20))[..., None]
    _, groups = np.unique(points, axis=0, return_inverse=True)
    groups = groups.ravel()
    sums = np.zeros((groups.max() + 1, 3))
    np.add.at(sums, groups[triangles].ravel(), weighted.reshape(-1, 3))
    lengths = np.linalg.norm(sums, axis=1, keepdims=True)
    return (sums / np.maximum(lengths, 1e-20))[groups]


def ear_normal_socket(tree, mesh, region):
    """Store the geometric normal in the deforming surface's tangent frame."""
    import numpy as np

    name = "BP Ear Geometric Normal TS"
    attr = mesh.attributes.get(name)
    if attr is None and mesh.uv_layers and region.domain == "POINT":
        mask = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        region.data.foreach_get("vector", mask.ravel())
        mesh.calc_loop_triangles()
        tris = [t for t in mesh.loop_triangles if (mask[list(t.vertices), 0] > .5).all()]
        if tris:
            vertices = np.array([t.vertices[:] for t in tris])
            loops = np.array([t.loops[:] for t in tris]).ravel()
            points = np.array([v.co[:] for v in mesh.vertices])
            physical = ear_geometry_normals(points, vertices)[vertices.ravel()]
            mesh.calc_tangents(uvmap=mesh.uv_layers[0].name)
            tangent = np.array([loop.tangent[:] for loop in mesh.loops])[loops]
            sign = np.array([loop.bitangent_sign for loop in mesh.loops])[loops]
            normal = np.array([n.vector[:] for n in mesh.corner_normals])[loops]
            bitangent = np.cross(normal, tangent) * sign[:, None]
            encoded = np.tile(np.float32([.5, .5, 1]), (len(mesh.loops), 1))
            valid = (np.linalg.norm(tangent, axis=1) > .5) & (np.linalg.norm(physical, axis=1) > .5)
            basis = np.stack((tangent, bitangent, normal), axis=1)
            local = np.einsum("lij,lj->li", basis[valid], physical[valid])
            encoded[loops[valid]] = .5 + .5 * np.clip(local, -1, 1)
            mesh.free_tangents()
            attr = mesh.attributes.new(name, "FLOAT_VECTOR", "CORNER")
            attr.data.foreach_set("vector", encoded.ravel())
    if attr is None:
        return tree.nodes.new("ShaderNodeNewGeometry").outputs["Normal"]
    data = tree.nodes.new("ShaderNodeAttribute")
    data.attribute_name = name
    decode = tree.nodes.new("ShaderNodeNormalMap")
    decode.uv_map = mesh.uv_layers[0].name
    tree.links.new(data.outputs["Vector"], decode.inputs["Color"])
    return decode.outputs["Normal"]


def ear_outputs(mat, ear, packed):
    import bpy
    from ear_outline import EAR_REGION
    from materials import material_scalar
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
    normal = ear_normal_socket(tree, ear.data, ear.data.attributes[EAR_REGION])
    view = nodes.new("ShaderNodeVectorTransform")
    view.vector_type = "NORMAL"
    view.convert_from = "WORLD"
    view.convert_to = "CAMERA"
    link(normal, view.inputs[0])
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
