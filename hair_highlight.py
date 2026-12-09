"""Sample the packed hair highlight atlas in its own UV coordinates."""


def highlight_mask(tree, image, uv_name, scale_down):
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
    tree.links.new(start.outputs["Color"], channels.inputs[0])
    geometry = node("ShaderNodeNewGeometry", "View relative to hair surface")
    dot = node("ShaderNodeVectorMath", "Facing")
    dot.operation = "DOT_PRODUCT"
    tree.links.new(geometry.outputs["Normal"], dot.inputs[0])
    tree.links.new(geometry.outputs["Incoming"], dot.inputs[1])
    facing = math("ABSOLUTE", dot.outputs["Value"], 0)
    amount = math("MULTIPLY", facing, max(0,scale_down-1))
    width, height = image.size
    delta = node("ShaderNodeCombineXYZ", "Signed centroid distance in UV")
    for component, size, sign, axis in (("Green",width,1,"X"), ("Blue",height,-1,"Y")):
        encoded = math("SUBTRACT", channels.outputs[component], 127/255)
        disp = math("MULTIPLY", encoded, sign*255/size)
        tree.links.new(math("MULTIPLY", disp, amount), delta.inputs[axis])
    shifted = node("ShaderNodeVectorMath", "Sample outwards to contract the highlight")
    shifted.operation = "ADD"
    tree.links.new(coords, shifted.inputs[0])
    tree.links.new(delta.outputs[0], shifted.inputs[1])
    dest = shifted.outputs["Vector"]
    same_id = node("ShaderNodeMath", "Stay inside the original highlight ID")
    same_id.operation = "COMPARE"
    tree.links.new(start.outputs["Alpha"], same_id.inputs[0])
    tree.links.new(sample(dest,"Closest").outputs["Alpha"], same_id.inputs[1])
    same_id.inputs[2].default_value = 0.5/255
    intensity = node("ShaderNodeSeparateColor", "Painted highlight intensity")
    tree.links.new(sample(dest,"Linear").outputs["Color"], intensity.inputs[0])
    return math("MULTIPLY", intensity.outputs["Red"], same_id.outputs[0])
