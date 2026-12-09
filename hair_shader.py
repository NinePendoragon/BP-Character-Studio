"""Evaluate the saved straight hair gradient on the skinned surface."""
def bind_height(obj):
    mesh = obj.data
    attribute = mesh.attributes.get("bp_hair_height_cm")
    if attribute is None:
        attribute = mesh.attributes.new("bp_hair_height_cm", "FLOAT", "POINT")
    attribute.data.foreach_set("value", [(obj.matrix_world @ vert.co).z * 100 for vert in mesh.vertices])


def surface_palette(tree, mask, ramp, height, spread, inks, shadows, switches):
    def node(kind, label):
        n = tree.nodes.new(kind)
        n.label = label
        return n
    attr = node("ShaderNodeAttribute", "Hair height in bind pose (cm)")
    attr.attribute_name = "bp_hair_height_cm"
    scale = node("ShaderNodeMapRange", "Saved gradient height and width")
    span = max(0.01, spread)
    scale.inputs["From Min"].default_value = height - span / 2
    scale.inputs["From Max"].default_value = height + span / 2
    tree.links.new(attr.outputs["Fac"], scale.inputs["Value"])
    uv = node("ShaderNodeCombineXYZ", "Game gradient coordinates")
    uv.inputs["X"].default_value = 0.5
    tree.links.new(scale.outputs[0], uv.inputs["Y"])
    curve = node("ShaderNodeTexImage", "Game gradient curve")
    curve.image = ramp
    curve.extension = "EXTEND"
    tree.links.new(uv.outputs[0], curve.inputs["Vector"])
    ids = node("ShaderNodeTexImage", "Hair ID mask")
    ids.image = mask
    channels = node("ShaderNodeSeparateColor", "Authored hair regions")
    tree.links.new(ids.outputs["Color"], channels.inputs[0])

    # The game combines selected RGBA regions as 1 - product(1 - mask * switch).
    region = None
    for socket, enabled in zip((*channels.outputs[:3], ids.outputs["Alpha"]), switches):
        if not enabled:
            continue
        part = node("ShaderNodeMath", "Selected streak region")
        part.operation = "MULTIPLY"
        tree.links.new(socket, part.inputs[0])
        part.inputs[1].default_value = enabled
        if region is None:
            region = part.outputs[0]
        else:
            union = node("ShaderNodeMixRGB", "Union of streak masks")
            union.blend_type = "SCREEN"
            union.inputs[0].default_value = 1
            tree.links.new(region, union.inputs[1])
            tree.links.new(part.outputs[0], union.inputs[2])
            region = union.outputs[0]

    def gradient(root, tip):
        graded = node("ShaderNodeMixRGB", "Hair root to tip")
        tree.links.new(curve.outputs[0], graded.inputs[0])
        graded.inputs[1].default_value = (*root, 1)
        graded.inputs[2].default_value = (*tip, 1)
        return graded.outputs[0]

    def palette(colors):
        body = gradient(colors[0], colors[3])
        if region is None:
            return body
        streak = gradient(colors[1], colors[2])
        blend = node("ShaderNodeMixRGB", "Saved hair streaks")
        tree.links.new(region, blend.inputs[0])
        tree.links.new(body, blend.inputs[1])
        tree.links.new(streak, blend.inputs[2])
        return blend.outputs[0]

    return palette(inks), palette(shadows)


def strand_coverage(tree, image):
    """M_CH_ToonHair writes saturate((DiffuseMap.r - .5) * 10) per fragment."""
    image.colorspace_settings.name = "Non-Color"
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.label = "Game hair DI (primary UV)"
    tex.image = image
    uv = tree.nodes.new("ShaderNodeTexCoord")
    tree.links.new(uv.outputs["UV"], tex.inputs["Vector"])
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(tex.outputs["Color"], channels.inputs[0])
    ramp = tree.nodes.new("ShaderNodeMapRange")
    ramp.label = "DI red · strand light coverage"
    ramp.clamp = True
    ramp.inputs["From Min"].default_value = 0.5
    ramp.inputs["From Max"].default_value = 0.6
    tree.links.new(channels.outputs["Red"], ramp.inputs["Value"])
    return ramp.outputs["Result"]
