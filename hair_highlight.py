"""Sample the packed hair highlight atlas in its own UV coordinates."""


def highlight_mask(tree, image, uv_name, material):
    from materials import material_scalar

    image.colorspace_settings.name = "Non-Color"
    image.alpha_mode = "CHANNEL_PACKED"
    def node(kind, label):
        obj = tree.nodes.new(kind)
        obj.label = label
        return obj
    def connect(value, socket):
        if hasattr(value, "node"):
            tree.links.new(value, socket)
        else:
            socket.default_value = value
    def math(op, a, b):
        obj = node("ShaderNodeMath", op)
        obj.operation = op
        connect(a, obj.inputs[0])
        connect(b, obj.inputs[1])
        return obj.outputs[0]
    def sample(coords, interpolation):
        tex = node("ShaderNodeTexImage", "Hair highlight atlas")
        tex.image = image
        tex.extension = "EXTEND"
        tex.interpolation = interpolation
        tree.links.new(coords, tex.inputs["Vector"])
        return tex
    uv = node("ShaderNodeUVMap", "Highlight UV")
    uv.uv_map = uv_name
    coords = uv.outputs["UV"]
    start = sample(coords, "Closest")
    channels = node("ShaderNodeSeparateColor", "Centroid offsets")
    tree.links.new(sample(coords, "Linear").outputs["Color"], channels.inputs[0])
    geometry = node("ShaderNodeNewGeometry", "View relative to hair surface")
    dot = node("ShaderNodeVectorMath", "Facing")
    dot.operation = "DOT_PRODUCT"
    tree.links.new(geometry.outputs["Normal"], dot.inputs[0])
    tree.links.new(geometry.outputs["Incoming"], dot.inputs[1])
    # Cooked avatar hair vertex-facing response and material preshader parameters.
    facing = math("MAXIMUM", dot.outputs["Value"], 0)
    grazing = math("MAXIMUM", math("SUBTRACT", 1, facing), 0.0001)
    exponent = material_scalar(material, "SpecularExponent", 3.0)
    fraction = material_scalar(material, "SpecularBaseReflectFraction", 0.01)
    fresnel = math("ADD", fraction, math("MULTIPLY", 1 - fraction, math("POWER", grazing, exponent)))
    response = math("MULTIPLY", fresnel, material_scalar(material, "SpecularPower", 15.0))
    response.node.use_clamp = True
    amount = math("MULTIPLY", math("SUBTRACT", 1, response),
                  material_scalar(material, "HighlightScaleDown", 1.0))
    width, height = image.size
    delta = node("ShaderNodeCombineXYZ", "Signed centroid distance in UV")
    for component, size, sign, axis in (("Green",width,1,"X"), ("Blue",height,-1,"Y")):
        encoded = math("SUBTRACT", channels.outputs[component], 0.5)
        disp = math("MULTIPLY", encoded, sign*256/size)
        tree.links.new(math("MULTIPLY", disp, amount), delta.inputs[axis])
    shifted = node("ShaderNodeVectorMath", "Sample outwards to contract the highlight")
    shifted.operation = "ADD"
    tree.links.new(coords, shifted.inputs[0])
    tree.links.new(delta.outputs[0], shifted.inputs[1])
    dest = shifted.outputs["Vector"]
    # Bilinear coverage after the ID test. Testing one nearest ID for an entire
    # bilinear red sample produces a whole-texel step beside another island.
    def vector(op, source, other=None, add=None):
        n = node("ShaderNodeVectorMath", op)
        n.operation = op
        connect(source, n.inputs[0])
        if other is not None:
            connect(other, n.inputs[1])
        if add is not None:
            connect(add, n.inputs[2])
        return n.outputs[0]

    texels = vector("MULTIPLY_ADD", dest, (width, height, 0), (-0.5, -0.5, 0))
    phase = node("ShaderNodeSeparateXYZ", "Subtexel position")
    tree.links.new(vector("FRACTION", texels), phase.inputs[0])
    rows = []
    for y in (0, 1):
        taps = []
        for x in (0, 1):
            # Continuous offsets preserve the UV derivatives used for mip selection.
            uv = vector("ADD", dest, ((x - 0.5) / width, (y - 0.5) / height, 0))
            tex = sample(uv, "Closest")
            region = tex.outputs["Alpha"]
            same = node("ShaderNodeMath", "Match painted island")
            same.operation = "COMPARE"
            connect(start.outputs["Alpha"], same.inputs[0])
            connect(region, same.inputs[1])
            same.inputs[2].default_value = 0.5 / 255
            allowed = math("MAXIMUM", same.outputs[0], math("LESS_THAN", region, 0.5 / 255))
            red = node("ShaderNodeSeparateColor", "Highlight coverage")
            tree.links.new(tex.outputs["Color"], red.inputs[0])
            taps.append(math("MULTIPLY", red.outputs["Red"], allowed))
        rows.append(math("ADD", taps[0], math("MULTIPLY", phase.outputs["X"],
                                             math("SUBTRACT", taps[1], taps[0]))))
    painted = math("ADD", rows[0], math("MULTIPLY", phase.outputs["Y"],
                                        math("SUBTRACT", rows[1], rows[0])))
    return math("MULTIPLY", painted, material_scalar(material, "SpecularIntensity", 1.0))
