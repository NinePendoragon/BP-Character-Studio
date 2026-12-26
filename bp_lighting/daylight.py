"""Build the material response curves and daylight preview shaders."""
from . import DETAIL, _connect

# Approximate the middle daylight setting in the character creator. Values
# are linear-light knots fitted to the supplied stills, not texture data.
DAYLIGHT_CURVES = {
    "Hair": ((.10, .05), (.27, .182), (.34, .297), (.50, .528),
             (.58, .603), (.67, .692), (.80, .745), (1., .86)),
    # Preserve the mouth atlas midtones. The fabric curve collapses
    # the cavity to black and makes the tongue as saturated as the lips.
    "Mouth": ((.05, .014), (.205, .13), (.315, .254), (.35, .323),
              (.64, .62), (.86, .745), (1., .83)),
    "Skin": ((.12, .10), (.42, .39), (.58, .565), (.68, .639),
             (.87, .72), (1., .81)),
    # The thin lash cards retain more sky fill than dyed fabric. Keep
    # the pupil dark independently of the authored glint and coverage.
    "Lash": ((.10, .046), (.30, .19), (.60, .49), (1., .81)),
    # The creation screen separates bright iris markings from the dark
    # pupil. Preserve intermediate dyes and roll off before white.
    "Iris": ((.06, .0135), (.14, .062), (.26, .164), (.42, .33),
             (.56, .508), (.8, .69), (1., .83)),
    "IrisLight": ((.06, .011), (.105, .045), (.16, .12), (.25, .28),
                  (.42, .46), (.56, .57), (.8, .74), (1., .83)),
    "Costume": ((.06, .002), (.11, .01), (.14, .024), (.20, .063), (.26, .115),
                (.36, .22), (.53, .486), (.68, .61), (.84, .745), (1., .83)),
}
# Keep the response of opaque fabric continuous through the midtones.
# The old steep segment exaggerated light straps when DI green varied.
DAYLIGHT_CURVES["Fabric"] = DAYLIGHT_CURVES["Costume"][:6] + (
    (.53, .365), (.68, .506), (.84, .68), (1., .83))
# Compress only the irradiance of a white diffuse probe. Bright surfaces
# retain their painted values while shadows and colored lights still respond.
IRRADIANCE = ((.10, .70), (.24, .948), (.45, .97), (.78, .992), (1., 1.))


def _curve(tree, source, knots, label, location):
    node = tree.nodes.new("ShaderNodeRGBCurve")
    node.label, node.location = label, location
    curve = node.mapping.curves[3]
    curve.points[-1].location = knots[-1]
    for x, y in knots[:-1]:
        curve.points.new(x, y)
    for point in curve.points:
        point.handle_type = "VECTOR"
    node.mapping.extend = "HORIZONTAL"
    node.mapping.update()
    tree.links.new(source, node.inputs["Color"])
    return node.outputs[0]


def _daylight_group(role, *, fabric=False):
    import bpy

    variant = "Fabric" if fabric else role
    name = "BP 捏脸日光 · " + variant
    if group := bpy.data.node_groups.get(name):
        return group
    group = bpy.data.node_groups.new(name, "ShaderNodeTree")
    new, link = group.nodes.new, group.links.new
    group.interface.new_socket(name="Palette", in_out="INPUT", socket_type="NodeSocketColor")
    if role in ("Skin", "Costume", "Hair"):
        control = "Highlight" if role == "Hair" else "Light"
        group.interface.new_socket(name=control, in_out="INPUT", socket_type="NodeSocketFloat")
    if role == "Hair":
        for socket in ("Light", "Strands"):
            group.interface.new_socket(name=socket, in_out="INPUT", socket_type="NodeSocketFloat").default_value = 1.
        group.interface.new_socket(name="Warm Key", in_out="INPUT", socket_type="NodeSocketFloat")
    if role == "Costume":
        group.interface.new_socket(name="Albedo", in_out="INPUT", socket_type="NodeSocketColor")
    if fabric:
        for name in ("Backlight", "Occlusion"):
            group.interface.new_socket(name=name, in_out="INPUT", socket_type="NodeSocketFloat")
    group.interface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    entry = new("NodeGroupInput")
    entry.location = (-1250, 300)

    def mix(label, location, a, b, factor=1., mode="MULTIPLY"):
        n = new("ShaderNodeMixRGB")
        n.label, n.location, n.blend_type = label, location, mode
        for source, socket in zip((factor, a, b), n.inputs):
            _connect(group, source, socket)
        return n.outputs[0]

    def product(a, b, x, y):
        n = new("ShaderNodeMath")
        n.operation, n.location = "MULTIPLY", (x, y)
        _connect(group, a, n.inputs[0])
        _connect(group, b, n.inputs[1])
        return n.outputs[0]

    def pale_mask(source, label, low, high):
        channels = new("ShaderNodeSeparateColor")
        channels.location = (-1680, -390)
        link(source, channels.inputs[0])
        floor = channels.outputs[0]
        for i in (1, 2):
            minimum = new("ShaderNodeMath")
            minimum.operation, minimum.location = "MINIMUM", (-1670 + i*190, -400)
            link(floor, minimum.inputs[0])
            link(channels.outputs[i], minimum.inputs[1])
            floor = minimum.outputs[0]
        pale = new("ShaderNodeMapRange")
        pale.label, pale.location = label, (-1090, -390)
        pale.interpolation_type = "SMOOTHSTEP"
        pale.inputs["From Min"].default_value = low
        pale.inputs["From Max"].default_value = high
        link(floor, pale.inputs[0])
        return pale

    curve = "Fabric" if fabric else {"Brow": "Skin"}.get(role, role)
    color = _curve(group, entry.outputs[0], DAYLIGHT_CURVES[curve], "Daylight response", (-1010, 400))
    if role == "Iris":
        # Grade the dye before illumination. A bright pixel in just one
        # channel can be a saturated iris, so fade in on the lowest channel.
        pale = pale_mask(entry.outputs[0], "Light iris dye", .055, .14)
        lift = _curve(group, entry.outputs[0], DAYLIGHT_CURVES["IrisLight"],
                      "Light iris response", (-1010, 980))
        chroma = new("ShaderNodeHueSaturation")
        chroma.label, chroma.location = "Iris chroma", (-740, 980)
        chroma.inputs["Saturation"].default_value = 1.15
        link(lift, chroma.inputs["Color"])
        color = mix("Iris dye contrast", (-520, 460), color, chroma.outputs[0], pale.outputs[0], "MIX")
        color = mix("Iris sky fill", (-300, 460), color, (.001, .0035, .0038, 1.), mode="ADD")
    if role in ("Skin", "Costume"):
        # Generated coordinates follow the joined rest mesh through posing.
        # Keep the luminance ramp independent of hue, dye and outfit.
        coords = new("ShaderNodeTexCoord")
        coords.location = (-1260, -20)
        axis = new("ShaderNodeSeparateXYZ")
        axis.location = (-1020, -20)
        link(coords.outputs["Generated"], axis.inputs[0])
        height = new("ShaderNodeMapRange")
        height.location = (-810, -20)
        height.inputs["From Min"].default_value = .025
        height.inputs["From Max"].default_value = .82
        height.clamp = True
        link(axis.outputs["Z"], height.inputs[0])
        level = height.outputs[0]
        if role == "Skin":
            low, high = .817, 1.054
            shade = (.865, .805, .83, 1)
        else:
            low, high = .552, 1.058
            shade = (.57, .57, .695, 1)
        low, high = (low,)*3 + (1.,), (high,)*3 + (1.,)
        fill = mix("Height tint", (-580, -20), low, high, level, "MIX")
        color = mix("Vertical falloff", (-350, 350), color, fill)
        light = entry.outputs["Light"]
        if role == "Costume":
            lift = new("ShaderNodeMath")
            lift.operation, lift.location = "MULTIPLY", (-340, 0)
            link(level, lift.inputs[0])
            link(level, lift.inputs[1])
            # Only lift sky-facing fabric. Preserve the dark authored AO
            # under the collar and avoid adding light to zero reflectance.
            visible = new("ShaderNodeMath")
            visible.operation, visible.location = "MULTIPLY", (-120, 0)
            link(lift.outputs[0], visible.inputs[0])
            link(light, visible.inputs[1])
            fill = mix("Sky fill", (110, 20), (.0135,)*3 + (1.,), color, 1., "DARKEN")
            color = mix("Reflected light", (120, 370), color, fill, visible.outputs[0], "ADD")
        dark = mix("Shadow tint", (350, 350), color, shade)
        if role == "Costume":
            # Keep white frills and light trim distinct in shade. The bounce
            # fades near the ground, where the lining receives less skylight.
            bounce = new("ShaderNodeMapRange")
            bounce.label, bounce.location = "Light fabric", (340, 0)
            bounce.inputs["From Min"].default_value = .14
            bounce.inputs["From Max"].default_value = .82
            bounce.inputs["To Max"].default_value = .32
            bounce.clamp = True
            link(entry.outputs["Albedo"], bounce.inputs[0])
            amount = new("ShaderNodeMath")
            amount.operation, amount.location = "MULTIPLY", (550, 0)
            link(lift.outputs[0], amount.inputs[0])
            link(bounce.outputs[0], amount.inputs[1])
            dark = mix("Diffuse bounce", (770, 30), dark, entry.outputs["Albedo"], amount.outputs[0], "MIX")
        color = mix("Sun visibility", (990, 350), dark, color, light, "MIX")
    if fabric:
        # Ambient sky on dark dyes. Leave pure black and bright trim alone.
        def window(start, end, low, high, y):
            n = new("ShaderNodeMapRange")
            n.interpolation_type = "SMOOTHSTEP"
            n.location = (420, y)
            n.inputs["From Min"].default_value = start
            n.inputs["From Max"].default_value = end
            n.inputs["To Min"].default_value = low
            n.inputs["To Max"].default_value = high
            link(entry.outputs["Albedo"], n.inputs[0])
            return n.outputs[0]

        amount = level
        for i, mask in enumerate((window(0., .11, 0., 1., -290), window(.17, .49, 1., 0., -570))):
            scale = new("ShaderNodeMath")
            scale.operation, scale.location = "MULTIPLY", (630 + i*180, -280)
            link(mask, scale.inputs[0])
            link(amount, scale.inputs[1])
            amount = scale.outputs[0]
        sky = mix("Cloth sky tint", (1000, -120), (.013,)*3 + (1.,),
                  (.0245,)*3 + (1.,), light, "MIX")
        color = mix("Cloth sky fill", (1210, 350), color, sky, amount, "ADD")

        # The painted creases deepen in backlight. The unoccluded side
        # remains lighter when the sun moves behind the cloth.
        mid = product(amount, window(.14, .30, 0., 1., -800), 1050, -530)
        back = product(mid, entry.outputs["Backlight"], 1240, -530)
        crease = product(back, entry.outputs["Occlusion"], 1450, -530)
        ambient = (.013, .013, .013, 1.)
        indirect = mix("Fabric ambient", (1450, -80), ambient, (0., 0., 0., 1.), light, "MIX")
        color = mix("Cloth indirect light", (1450, 350), color, indirect, mid, "ADD")
        color = mix("Cloth backlight", (1670, 350), color, (.022,)*3 + (1.,), back, "ADD")
        color = mix("Occluded folds", (1890, 350), color, (.233,)*3 + (1.,), crease)
    if role == "Hair":
        # DI already mixes the two palettes in sun. In shade both inputs
        # coincide, so retain the painted strokes as a relative attenuation.
        def scalar(op, location, *args):
            node = new("ShaderNodeMath")
            node.operation, node.location = op, location
            for src, dest in zip(args, node.inputs):
                _connect(group, src, dest)
            return node.outputs[0]

        sun = entry.outputs["Light"]
        shade = scalar("SUBTRACT", (-1000, 80), 1., sun)
        ink = scalar("SUBTRACT", (-1000, -110), 1., entry.outputs["Strands"])
        strokes = scalar("MULTIPLY", (-780, 80), shade, ink)
        grey = new("ShaderNodeRGBToBW")
        grey.location = (-790, 420)
        link(color, grey.inputs[0])
        tint = scalar("MULTIPLY", (-580, 180), shade, .32)
        color = mix("Shadow chroma", (-560, 430), color, grey.outputs[0], tint, "MIX")
        color = mix("Shadow strands", (-340, 400), color, (.69, .69, .69, 1.), strokes)
        # Preserve the cool reflected light on shaded locks, separately
        # from the neutral glints and the original gradient texture.
        fill = mix("Hair sky fill", (-335, -190), (.79, .86, 1.02, 1.),
                   (.987, 1., 1.045, 1.), sun, "MIX")
        color = mix("Hair indirect tint", (-105, 670), color, fill)
        # Warm bounce fills the shadow palette and the darker painted strokes.
        # Screen against the dyed colour so black roots stay black.
        warmth = entry.outputs["Warm Key"]
        indirect = scalar("MULTIPLY", (-850, 1060), ink, .68)
        covered = scalar("MULTIPLY_ADD", (-655, 1060), sun, indirect, shade)
        amount = scalar("MULTIPLY", (-465, 1060), warmth, covered)
        bounce = mix("Warm hair bounce", (-275, 1110), color, (1.34, .91, .14, 1.))
        color = mix("Warm shadow fill", (-90, 1110), color, bounce, amount, "SCREEN")
        direct = scalar("MULTIPLY", (110, 940), warmth, sun)
        color = mix("Warm key tint", (300, 1110), color, (1.02, .97, .94, 1.), direct)
        # Sky reflections stay visible where the direct light drops out.
        # The atlas mask already includes the material's specular intensity.
        gloss = scalar("MULTIPLY_ADD", (-560, 10), sun, -.36, 1.22)
        mask = scalar("MULTIPLY", (-330, 10), entry.outputs["Highlight"], gloss)
        color = mix("Atlas glint", (-100, 400), color, (1., 1., 1., 1.), mask, "MIX")

        geo = new("ShaderNodeNewGeometry")
        geo.location = (-90, 140)
        dot = new("ShaderNodeVectorMath")
        dot.operation, dot.location = "DOT_PRODUCT", (120, 140)
        for i, name in enumerate(("Normal", "Incoming")):
            link(geo.outputs[name], dot.inputs[i])
        facing = scalar("ABSOLUTE", (320, 140), dot.outputs["Value"])
        rim = new("ShaderNodeMapRange")
        rim.interpolation_type, rim.location = "SMOOTHSTEP", (530, 140)
        rim.inputs["From Min"].default_value = .14
        rim.inputs["From Max"].default_value = .32
        rim.inputs["To Min"].default_value = .64
        rim.inputs["To Max"].default_value = 0.
        link(facing, rim.inputs[0])
        strength = scalar("MULTIPLY", (750, 140), rim.outputs[0], sun)
        color = mix("Sunlit hair rim", (980, 400), color, (.96, .985, 1., 1.), strength, "MIX")

    white = new("ShaderNodeBsdfDiffuse")
    white.location = (-450, -430)
    white.inputs["Color"].default_value = (1., 1., 1., 1.)
    if role == "Skin":
        # The palette already shades the underside of the chin. Sample sky
        # fill there, avoiding another hard wedge from the lower hemisphere.
        geom = new("ShaderNodeNewGeometry")
        geom.location = (-1000, -420)
        normal = new("ShaderNodeMix")
        normal.data_type, normal.location = "VECTOR", (-720, -420)
        normal.label = "Skin sky fill"
        normal.inputs[4].default_value = (0., 0., 1.)
        link(geom.outputs["Normal"], normal.inputs[5])
        link(entry.outputs["Light"], normal.inputs[0])
        link(normal.outputs[1], white.inputs["Normal"])
    rgb = new("ShaderNodeShaderToRGB")
    rgb.location = (-210, -430)
    link(white.outputs[0], rgb.inputs[0])
    light = _curve(group, rgb.outputs[0], IRRADIANCE, "Scene illumination", (80, -410))
    if role in ("Skin", "Costume", "Hair"):
        # Balance the diffuse probe, never the authored palette. Dye value
        # cannot distinguish a sky cast from a colored lamp.
        hsv = new("ShaderNodeSeparateColor")
        hsv.mode, hsv.location = "HSV", (450, -1000)
        link(light, hsv.inputs[0])
        neutral = new("ShaderNodeMapRange")
        neutral.label, neutral.location = "Neutral sky", (660, -1040)
        neutral.interpolation_type = "SMOOTHSTEP"
        neutral.inputs["From Min"].default_value = .20
        neutral.inputs["From Max"].default_value = .40
        neutral.inputs["To Min"].default_value = 1.
        neutral.inputs["To Max"].default_value = 0.
        link(hsv.outputs[1], neutral.inputs[0])
        luma = new("ShaderNodeRGBToBW")
        luma.location = (900, -1230)
        link(light, luma.inputs[0])
        light = mix("Sky balance", (1100, -990), light, luma.outputs[0], neutral.outputs[0], "MIX")
    if role in ("Lash", "Iris"):
        # Read the diffuse probe before its display compression. A soft
        # transition keeps the eye cards stable as the head turns.
        sun = new("ShaderNodeMapRange")
        sun.label, sun.location = "Eye sunlight", (90, -140)
        sun.interpolation_type = "SMOOTHSTEP"
        sun.inputs["From Min"].default_value = .45
        sun.inputs["From Max"].default_value = 1.12
        link(rgb.outputs[0], sun.inputs[0])
        if role == "Lash":
            shade, lit = (.86, .72, 1., 1.), (1.48, 1., 1.05, 1.)
        else:
            shade, lit = (.73, .82, 1., 1.), (.99, 1., 1., 1.)
        tint = mix("Eye palette", (400, -90), shade, lit, sun.outputs[0], "MIX")
        color = mix("Eye response", (760, 350), color, tint)
    end_x = 2110 if fabric else 1210
    result = mix("Scene light", (end_x, 350), color, light)
    out = new("NodeGroupOutput")
    out.location = (end_x + 210, 350)
    link(result, out.inputs[0])
    return group


def _preview_material(tree, shader, role, source, control=None):
    # The original Principled path stays on ALL for Cycles and atlas baking.
    # Only replace the EEVEE surface. Leave displacement and AOV links intact.
    new, link = tree.nodes.new, tree.links.new
    output = tree.get_output_node("EEVEE")
    if output is None:
        return
    if output.target != "EEVEE":
        output = new("ShaderNodeOutputMaterial")
        output.target = "EEVEE"
    output.location = (1540, -480)
    group = new("ShaderNodeGroup")
    group.node_tree = _daylight_group(role, fabric=role == "Costume" and DETAIL in tree.nodes)
    group.name, group.location = "BP creation daylight", (490, -480)
    _connect(tree, source, group.inputs[0])
    if control is not None:
        _connect(tree, control, group.inputs[1])
    if role == "Hair" and source.is_linked:
        palette = source.links[0].from_node
        _connect(tree, palette.inputs[0], group.inputs["Light"])
        if palette.inputs[0].is_linked:
            warm = palette.inputs[0].links[0].from_node.outputs.get("Warm Key")
            if warm is not None:
                link(warm, group.inputs["Warm Key"])
        strands = next((n for n in tree.nodes if n.label == "Hair palette with original DI"), None)
        if strands:
            _connect(tree, strands.inputs[0], group.inputs["Strands"])
    if role == "Costume":
        _connect(tree, tree.nodes["BP lit and shadow palettes"].inputs[2], group.inputs["Albedo"])
        if detail := tree.nodes.get(DETAIL):
            # Reuse the sun driving the fabric ramp. Older material trees
            # can lack the backlight output, in which case it stays at zero.
            for node in tree.nodes:
                if node.type == "GROUP" and "Fabric Backlight" in node.outputs:
                    link(node.outputs["Fabric Backlight"], group.inputs["Backlight"])
                    break
            occlusion = new("ShaderNodeMath")
            occlusion.operation = "SUBTRACT"
            occlusion.inputs[0].default_value = 1.
            link(detail.outputs[0], occlusion.inputs[1])
            link(occlusion.outputs[0], group.inputs["Occlusion"])
    pigment = new("ShaderNodeEmission")
    pigment.location = (740, -480)
    link(group.outputs[0], pigment.inputs[0])
    surface = pigment.outputs[0]
    if role == "Hair":
        # Retain a small physical lobe for highlights in colored stage light.
        blend = new("ShaderNodeMixShader")
        blend.location = (1150, -480)
        blend.inputs[0].default_value = .025
        link(surface, blend.inputs[1])
        link(output.inputs[0].links[0].from_socket, blend.inputs[2])
        surface = blend.outputs[0]
    else:
        power = shader.inputs["Emission Strength"]
        if power.is_linked or power.default_value > 0:
            glow = new("ShaderNodeEmission")
            glow.location = (740, -700)
            _connect(tree, shader.inputs["Emission Color"], glow.inputs[0])
            if role == "Iris":
                # Leave headroom for the additive white catchlight in Standard.
                # Scale only this preview branch, never the authored SP mask.
                gain = new("ShaderNodeMath")
                gain.label, gain.location = "Iris glint exposure", (490, -740)
                gain.operation = "MULTIPLY"
                gain.inputs[1].default_value = .82
                _connect(tree, power, gain.inputs[0])
                power = gain.outputs[0]
            _connect(tree, power, glow.inputs[1])
            add = new("ShaderNodeAddShader")
            add.location = (980, -480)
            link(surface, add.inputs[0])
            link(glow.outputs[0], add.inputs[1])
            surface = add.outputs[0]
        alpha = shader.inputs["Alpha"]
        if alpha.is_linked or alpha.default_value < 1:
            clear = new("ShaderNodeBsdfTransparent")
            clear.location = (980, -800)
            coverage = new("ShaderNodeMixShader")
            coverage.location = (1230, -480)
            _connect(tree, alpha, coverage.inputs[0])
            link(clear.outputs[0], coverage.inputs[1])
            link(surface, coverage.inputs[2])
            surface = coverage.outputs[0]
    link(surface, output.inputs["Surface"])
    output.is_active_output = True
