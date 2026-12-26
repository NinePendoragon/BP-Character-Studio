"""Evaluate the avatar hair masks and saved gradient on the skinned surface."""
from pathlib import Path
import re


# These ID/gradation assets inherit Texture2D sRGB in the cooked player packages.
# The other player ID and gradation masks override it to false.
SRGB_MASKS = {
    "m000_har_long_000_00_id", "m000_har_pony_003_00_id",
    "m000_har_short_010_00_id", "m000_har_short_014_00_id",
    "m000_har_vst_003_00_id", "m000_har_vst_004_00_id", "c000_gra_004_mask",
}


def hair_srgb(path):
    path = Path(path)
    props = path.with_suffix(".props.txt")
    if props.is_file():
        setting = re.search(r"^\s*SRGB\s*=\s*(true|false)\b",
                            props.read_text(errors="replace"), re.I | re.M)
        if setting:
            return setting[1].lower() == "true"
    name = path.stem.lower()
    return name.endswith("_di") or name in SRGB_MASKS


def bind_coordinates(obj):
    mesh = obj.data
    attr = mesh.attributes.get("bp_hair_bind_cm")
    if attr is None:
        attr = mesh.attributes.new("bp_hair_bind_cm", "FLOAT_VECTOR", "POINT")
    coords = [obj.matrix_world @ vertex.co for vertex in mesh.vertices]
    attr.data.foreach_set("vector", [component * 100 for point in coords for component in point])


def surface_palette(tree, mask, ramp, mapping, inks, shadows, switches, patterned):
    def node(kind, label):
        n = tree.nodes.new(kind)
        n.label = label
        return n

    if ramp is not None:
        def control(name, label, value, y):
            n = node("ShaderNodeValue", label)
            n.name = name
            n.outputs[0].default_value = value
            n.location = (-1930, y)
            n.width = 220
            return n.outputs[0]

        def math_node(op, label, a, b, x, y):
            n = node("ShaderNodeMath", label)
            n.operation = op
            n.location = (x, y)
            tree.links.new(a, n.inputs[0])
            if hasattr(b, "node"):
                tree.links.new(b, n.inputs[1])
            else:
                n.inputs[1].default_value = b
            return n.outputs[0]

        attr = node("ShaderNodeAttribute", "Hair bind position (cm)")
        attr.attribute_name = "bp_hair_bind_cm"
        attr.location = (-1930, 480)
        pos = node("ShaderNodeSeparateXYZ", "Hair bind coordinates")
        pos.location = (-1640, 480)
        tree.links.new(attr.outputs["Vector"], pos.inputs[0])
        # Keep the two editable save values in cm, separate from bundle offsets.
        height = control("BP Hair Height", "渐变位置 · HairGradationHeight", mapping.height, 960)
        span = control("BP Hair Range", "渐变范围 · HairGradationRange", mapping.span, 810)
        center = math_node("ADD", "Bundle height offset", height, mapping.height_offset, -1640, 960)
        span = math_node("MAXIMUM", "Minimum gradient span", span, 0.01, -1640, 720)
        delta = math_node("SUBTRACT", "Height relative to gradient", pos.outputs["Z"], center, -1440, 960)
        fraction = math_node("DIVIDE", "Saved gradient range", delta, span, -1240, 960)
        v = math_node("ADD", "Gradient V", fraction, 0.5, -1040, 960)
        if patterned:
            # The original glTF X,Z plane corresponds to Blender X,-Y.
            forward = math_node("MULTIPLY", "Bind forward", pos.outputs["Y"], -1, -1440, 400)
            angle = math_node("ARCTAN2", "Angle around head", pos.outputs["X"], forward, -1240, 480)
            turn = math_node("MULTIPLY_ADD", "Angle to wrapped U", angle, mapping.angle_scale, -1040, 480)
            turn.node.inputs[2].default_value = mapping.angle_bias
            # Wrap U at the back of the head, extend the end texels in V.
            limit = node("ShaderNodeClamp", "Gradient end texels")
            limit.location = (-840, 960)
            half = 0.5 / ramp.size[1]
            limit.inputs["Min"].default_value = half
            limit.inputs["Max"].default_value = 1 - half
            tree.links.new(v, limit.inputs["Value"])
            v = limit.outputs[0]

        def sample(u, y):
            uv = node("ShaderNodeCombineXYZ", "Game gradient coordinates")
            uv.location = (-640, y)
            if u is None:
                uv.inputs["X"].default_value = 0.5
            else:
                tree.links.new(u, uv.inputs["X"])
            tree.links.new(v, uv.inputs["Y"])
            curve = node("ShaderNodeTexImage", "Game gradient curve")
            curve.location = (-450, y)
            curve.image = ramp
            curve.extension = "REPEAT" if patterned else "EXTEND"
            curve.interpolation = "Linear"
            tree.links.new(uv.outputs[0], curve.inputs["Vector"])
            return curve.outputs["Color"]

        color = sample(turn if patterned else None, 620)
        if patterned and mapping.repeat % 1 == 0:
            # atan2 jumps by a full turn at the nape. Even with REPEAT,
            # implicit derivatives there select a blurred mip for a pixel pair.
            # Move the cut to the front for the rear sample. Select *after*
            # filtering so neither sample uses derivatives across its own cut.
            negative = math_node("LESS_THAN", "Negative hair angle", angle, 0, -1240, 220)
            shift = math_node("MULTIPLY", "Whole pattern periods", negative, mapping.repeat, -1040, 220)
            rear = math_node("SUBTRACT", "Continuous rear U", turn, shift, -840, 220)
            behind = math_node("GREATER_THAN", "Back of head", pos.outputs["Y"], 0, -640, -80)
            select = node("ShaderNodeMixRGB", "Hair pattern hemisphere")
            select.location = (-100, 620)
            tree.links.new(behind, select.inputs[0])
            tree.links.new(color, select.inputs[1])
            tree.links.new(sample(rear, 220), select.inputs[2])
            color = select.outputs[0]
        red = node("ShaderNodeSeparateColor", "Gradient red")
        red.location = (100, 620)
        tree.links.new(color, red.inputs[0])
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
        if ramp is None:
            graded.inputs[0].default_value = 0
        else:
            tree.links.new(red.outputs["Red"], graded.inputs[0])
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


# Integrate the game's steep transfer over one source texel. Offsets are in
# texels, so switching hairstyle or texture size does not change their scale.
STRAND_TAPS = ((-.375, -.125), (.125, -.375), (.375, .125), (-.125, .375))


def strand_light_coverage(red):
    """Approximate fixed coverage for a static texture that cannot evaluate the shader."""
    import numpy as np

    light = np.clip((red - 0.5) * 10, 0, 1)
    if min(light.shape) < 3:
        return light
    height, width = light.shape
    padded = np.pad(light, 2, mode="wrap")

    def at(y, x):
        return padded[2+y:2+y+height, 2+x:2+x+width]

    gx = (at(-1, 2) + 2*at(0, 2) + at(1, 2)
          - at(-1, -2) - 2*at(0, -2) - at(1, -2))
    gy = (at(2, -1) + 2*at(2, 0) + at(2, 1)
          - at(-2, -1) - 2*at(-2, 0) - at(-2, 1))
    ax, ay = np.abs(gx), np.abs(gy)
    horizontal = ax <= 0.414214 * ay
    vertical = ay <= 0.414214 * ax
    diagonal = (gx * gy) < 0
    result = light.copy()
    for dy, dx, selected in ((0, 1, horizontal), (1, 0, vertical),
                             (1, 1, ~horizontal & ~vertical & diagonal),
                             (1, -1, ~horizontal & ~vertical & ~diagonal)):
        filtered = (at(-2*dy, -2*dx) + 4*at(-dy, -dx) + 6*light
                    + 4*at(dy, dx) + at(2*dy, 2*dx)) / 16
        np.copyto(result, filtered, where=selected & ((ax + ay) > 0.01))
    return result


def strand_coverage(tree, image):
    """Filter projected DI coverage without changing the native transfer or image."""
    width, height = image.size
    uv = tree.nodes.new("ShaderNodeTexCoord").outputs["UV"]
    total = None
    for dx, dy in STRAND_TAPS:
        offset = tree.nodes.new("ShaderNodeVectorMath")
        offset.operation = "ADD"
        tree.links.new(uv, offset.inputs[0])
        offset.inputs[1].default_value = (dx / width, dy / height, 0)
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.label = "Original hair DI · UV0"
        tex.image = image
        tex.interpolation = "Linear"
        tree.links.new(offset.outputs[0], tex.inputs["Vector"])
        red = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(tex.outputs["Color"], red.inputs[0])
        transfer = tree.nodes.new("ShaderNodeMath")
        transfer.operation = "MULTIPLY_ADD"
        transfer.use_clamp = True
        tree.links.new(red.outputs["Red"], transfer.inputs[0])
        transfer.inputs[1].default_value = 10
        transfer.inputs[2].default_value = -5
        value = transfer.outputs[0]
        if total is not None:
            add = tree.nodes.new("ShaderNodeMath")
            add.operation = "ADD"
            tree.links.new(total, add.inputs[0])
            tree.links.new(value, add.inputs[1])
            value = add.outputs[0]
        total = value
    mean = tree.nodes.new("ShaderNodeMath")
    mean.label = "Hair strand coverage · one native texel"
    mean.operation = "MULTIPLY"
    tree.links.new(total, mean.inputs[0])
    mean.inputs[1].default_value = 1 / len(STRAND_TAPS)
    return mean.outputs[0]
