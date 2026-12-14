"""Character-creation lighting and the client's AWorldSettings toon shadow tables."""
import math
import re

from materials import material_chain, material_scalar

# FToonShadowHSV uses hue offsets in degrees and S/V offsets in percent.
# The three slots in WorldSettings are distinct even when a material is undyed.
HUE_KNOTS = (0, 17, 27, 37, 48.5, 60, 86.5, 113, 139, 165, 173,
             181, 191.5, 202, 230.5, 259, 284.5, 310, 325.5, 341, 360)
TABLES = (
    ((0, -5, -10, -10, 10, 10, 8, 4, 4, 4),
     (15, 10, 10, 10, 10, 7.5, 5, 5), (-5, -10, -15, -20, -30, -35, -35, -35)),
    ((0, -15, -12.5, -10, 10, 10, 8, 4, 4, 0),
     (1, 2, 3, 3, 4, 4, 5, 5), (-3,) * 8),
    ((0, -2.5, -5, -7.5, 10, 10, 8, 4, 4, 4),
     (1, 2, 3, 3, 4, 4, 5, 5), (-3,) * 8),
)
KEY_GROUP = "BP 主光明暗"
DETAIL = "BP garment shadow visibility"
AVATAR_PARENT = re.compile(r"^Parent = [^']+'/Game/Character/Material/MI_CH_Avatar(\w+)\.", re.M)
SURFACES = {"Skin", "Face", "Costume", "CostumeP", "Armor", "ArmorOuter", "Outer", "Stockings"}


def avatar_family(name):
    # Eye and Eyelash inherit AvatarSkin farther up the same material chain.
    for props in material_chain(name):
        parent = AVATAR_PARENT.search(props)
        if parent:
            return parent[1]
    return None


def character_creation_sky(tree, background, tint, *, backdrop=None):
    """Rebuild the two constant hemispheres of the creation sky light capture."""
    new, link = tree.nodes.new, tree.links.new
    # CharaCreateMap_SKY uses SLS_SpecifiedCubemap. All six 512x512 faces of
    # pureWhite (PF_FloatRGBA) contain fp16 0x3bf7 in RGB; the lower half
    # is overridden by SkyLightComponent.LowerHemisphereColor in linear RGB.
    upper = (0.99560546875,) * 3
    lower = (0.397728, 0.445, 0.436089)
    axis = new("ShaderNodeSeparateXYZ")
    direction = new("ShaderNodeNewGeometry")
    link(direction.outputs["Position"], axis.inputs[0])
    below = new("ShaderNodeMath")
    below.operation = "LESS_THAN"
    below.label = "Sky capture · lower hemisphere"
    below.inputs[1].default_value = 0
    link(axis.outputs["Z"], below.inputs[0])
    sky = new("ShaderNodeMixRGB")
    sky.label = "CharaCreateMap · sky irradiance source"
    link(below.outputs[0], sky.inputs[0])
    for socket, rgb in zip((sky.inputs[1], sky.inputs[2]), (upper, lower)):
        socket.default_value = (*[t * c for t, c in zip(tint, rgb)], 1)
    # The capture illuminates diffuse and glossy surfaces. Camera rays see
    # the neutral studio backdrop, so no artificial horizon crosses a portrait.
    visible = new("ShaderNodeMixRGB")
    visible.label = "Studio background"
    link(new("ShaderNodeLightPath").outputs["Is Camera Ray"], visible.inputs[0])
    link(sky.outputs[0], visible.inputs[1])
    visible.inputs[2].default_value = (*(tint if backdrop is None else backdrop), 1)
    link(visible.outputs[0], background.inputs["Color"])
    background.inputs["Strength"].default_value = .8


def create_preview_light(scene):
    """Use the serialized sun transform and colors from CharaCreateMap_SKY."""
    import bpy
    from mathutils import Vector
    from dye_textures import srgb_to_linear
    import numpy as np

    pitch, yaw = map(math.radians, (-47.726448, -67.370979))
    # UE world XYZ -> UModel glTF XZY -> Blender X,-Y,Z.
    ray = Vector((math.cos(pitch) * math.cos(yaw), -math.cos(pitch) * math.sin(yaw),
                  math.sin(pitch)))
    sun = bpy.data.lights.new("BP 捏脸场景主光", "SUN")
    lamp = bpy.data.objects.new(sun.name, sun)
    scene.collection.objects.link(lamp)
    lamp.rotation_euler = ray.to_track_quat("-Z", "Y").to_euler()
    # The character faces -Y in the exported studio. Align the creation
    # stage with that front view, keeping the authored altitude.
    lamp.rotation_euler.z += math.pi / 2
    lamp.location = lamp.rotation_euler.to_matrix() @ Vector((0, 0, 3))
    sun.color = srgb_to_linear(np.array([255, 251, 227]) / 255)
    sun.energy = 4.5
    world = scene.world or bpy.data.worlds.new("BP 捏脸场景环境光")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        character_creation_sky(world.node_tree, bg, srgb_to_linear(np.array([182, 229, 255]) / 255),
                               backdrop=(1.17, 1.034, .822))
    # The presentation curves below target the sRGB display directly.
    scene.view_settings.view_transform = "Standard"

    group = bpy.data.node_groups.new(KEY_GROUP, "ShaderNodeTree")
    group.interface.new_socket(name="Light", in_out="OUTPUT", socket_type="NodeSocketFloat")
    group.interface.new_socket(name="Direction", in_out="OUTPUT", socket_type="NodeSocketVector")
    group.interface.new_socket(name="Hair Light", in_out="OUTPUT", socket_type="NodeSocketFloat")
    angles = group.nodes.new("ShaderNodeCombineXYZ")
    for socket, axis in zip(angles.inputs, "XYZ"):
        driver = socket.driver_add("default_value").driver
        driver.type = "AVERAGE"
        var = driver.variables.new()
        var.type = "TRANSFORMS"
        target = var.targets[0]
        target.id = lamp
        target.transform_type = "ROT_" + axis
        target.transform_space = "WORLD_SPACE"
        target.rotation_mode = "XYZ"
    direction = group.nodes.new("ShaderNodeVectorRotate")
    direction.rotation_type = "EULER_XYZ"
    direction.inputs["Vector"].default_value = (0, 0, 1)
    group.links.new(angles.outputs[0], direction.inputs["Rotation"])
    dot = group.nodes.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    geometry = group.nodes.new("ShaderNodeNewGeometry")
    group.links.new(geometry.outputs["Normal"], dot.inputs[0])
    group.links.new(direction.outputs[0], dot.inputs[1])
    # The bun stays lit farther around its silhouette than the cheek.
    # Filter the two terminators independently on the same animated normal.
    output = group.nodes.new("NodeGroupOutput")
    for name, center in (("Light", 0.), ("Hair Light", -.215)):
        band = group.nodes.new("ShaderNodeMapRange")
        band.label = name
        band.interpolation_type = "SMOOTHERSTEP"
        band.inputs["From Min"].default_value = center - .022
        band.inputs["From Max"].default_value = center + .022
        group.links.new(dot.outputs["Value"], band.inputs["Value"])
        group.links.new(band.outputs[0], output.inputs[name])
    group.links.new(direction.outputs[0], output.inputs["Direction"])
    return lamp


def link_character_shadows(scene, lamp, body):
    """Receive stage shadows on the character and cast its silhouette on the stage."""
    import bpy

    avatar = bpy.data.collections.new("BP 角色光照对象")
    stage = bpy.data.collections.new("BP 场景光照对象")
    for obj in scene.objects:
        if obj == body or (obj.type == "MESH" and obj.get("bp_slot", "").startswith("accessory")):
            avatar.objects.link(obj)
    stage.children.link(avatar)
    stage.collection_children[0].light_linking.link_state = "EXCLUDE"
    lamp.light_linking.receiver_collection = avatar
    lamp.light_linking.blocker_collection = stage
    # Share the sun's energy/color and inherit its transform. Only the second
    # lamp lights the environment; it accepts all shadow casters.
    environment = bpy.data.objects.new("BP 场景主光", lamp.data)
    scene.collection.objects.link(environment)
    environment.parent = lamp
    environment.light_linking.receiver_collection = stage


def key_factor(tree, *, hair=False):
    import bpy
    group = tree.nodes.new("ShaderNodeGroup")
    group.node_tree = bpy.data.node_groups[KEY_GROUP]
    return group.outputs["Hair Light" if hair else "Light"]


def shadow_stops(index):
    hues, saturation, value = TABLES[index]
    offsets = []
    for i, hue in enumerate(hues):
        offsets.extend((hue, (hue + hues[(i + 1) % len(hues)]) / 2))
    offsets.append(hues[0])
    # Color ramps store normalized channels, including our signed offsets.
    hue_stops = [(degree / 360, (.5 + delta / 360,) * 3)
                 for degree, delta in zip(HUE_KNOTS, offsets)]
    sv_stops = [((2 + i) / 10, (.5 + s / 100, .5 + v / 100, 0))
                for i, (s, v) in enumerate(zip(saturation, value))]
    return hue_stops, sv_stops


def shadow_group(index):
    import bpy
    name = f"BP 游戏阴影色表 {index}"
    if group := bpy.data.node_groups.get(name):
        return group
    group = bpy.data.node_groups.new(name, "ShaderNodeTree")
    group.interface.new_socket(name="Base", in_out="INPUT", socket_type="NodeSocketColor")
    group.interface.new_socket(name="Shadow", in_out="OUTPUT", socket_type="NodeSocketColor")
    new, link = group.nodes.new, group.links.new
    base = new("NodeGroupInput").outputs[0]
    hsv = new("ShaderNodeSeparateColor")
    hsv.mode = "HSV"
    link(base, hsv.inputs[0])

    def ramp(source, stops):
        node = new("ShaderNodeValToRGB")
        link(source, node.inputs["Fac"])
        elements = node.color_ramp.elements
        elements.remove(elements[1])
        for i, (pos, color) in enumerate(stops):
            el = elements.new(pos) if i else elements[0]
            el.position = pos
            el.color = (*color, 1)
        return node.outputs[0]

    hue_stops, sv_stops = shadow_stops(index)
    hue = ramp(hsv.outputs[0], hue_stops)
    luma = new("ShaderNodeVectorMath")
    luma.operation = "DOT_PRODUCT"
    link(base, luma.inputs[0])
    luma.inputs[1].default_value = (.30, .59, .11)
    sv = ramp(luma.outputs["Value"], sv_stops)
    split = new("ShaderNodeSeparateColor")
    link(sv, split.inputs[0])
    result = new("ShaderNodeCombineColor")
    result.mode = "HSV"
    for i, delta in enumerate((hue, split.outputs[0], split.outputs[1])):
        signed = new("ShaderNodeMath")
        signed.operation = "SUBTRACT"
        link(delta, signed.inputs[0])
        signed.inputs[1].default_value = .5
        add = new("ShaderNodeMath")
        add.operation = "ADD"
        link(hsv.outputs[i], add.inputs[0])
        link(signed.outputs[0], add.inputs[1])
        add.use_clamp = i != 0
        channel = add.outputs[0]
        if i == 0:
            wrap = new("ShaderNodeMath")
            wrap.operation = "FRACT"
            link(channel, wrap.inputs[0])
            channel = wrap.outputs[0]
        if i == 1:
            # CalcToonShadowColor leaves achromatic input achromatic.
            chromatic = new("ShaderNodeMath")
            chromatic.operation = "GREATER_THAN"
            link(hsv.outputs[1], chromatic.inputs[0])
            chromatic.inputs[1].default_value = 0
            masked = new("ShaderNodeMath")
            masked.operation = "MULTIPLY"
            link(channel, masked.inputs[0])
            link(chromatic.outputs[0], masked.inputs[1])
            channel = masked.outputs[0]
        link(channel, result.inputs[i])
    link(result.outputs[0], new("NodeGroupOutput").inputs[0])
    return group


def skin_specular_gate(tree, shader, key, threshold):
    """AvatarSkin base pass gates the dielectric specular term per pixel."""
    target = shader.inputs["Specular IOR Level"]
    mask = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.label == "BP Specular mask"), None)
    if mask is None or not target.is_linked or threshold <= 0:
        return
    strength = target.links[0].from_socket
    new, link = tree.nodes.new, tree.links.new
    geo = new("ShaderNodeNewGeometry")

    def vector(op, a, b=None):
        node = new("ShaderNodeVectorMath")
        node.operation = op
        link(a, node.inputs[0])
        if b is not None:
            link(b, node.inputs[1])
        return node.outputs["Value" if op == "DOT_PRODUCT" else "Vector"]

    def scalar(op, a, b, clamp=False):
        node = new("ShaderNodeMath")
        node.operation = op
        link(a, node.inputs[0])
        if isinstance(b, (int, float)):
            node.inputs[1].default_value = b
        else:
            link(b, node.inputs[1])
        node.use_clamp = clamp
        return node.outputs[0]

    channels = new("ShaderNodeSeparateColor")
    link(mask.outputs["Color"], channels.inputs[0])
    normal = geo.outputs["Normal"]
    half_vector = vector("NORMALIZE", vector("ADD", geo.outputs["Incoming"], key))
    # Compiled AvatarSkin PS: saturate(N.L) * pow(saturate(N.H + SP.r), exponent).
    # The exponent is a shader literal, independent of the instance roughness.
    ndoth = vector("DOT_PRODUCT", normal, half_vector)
    base = scalar("ADD", ndoth, channels.outputs["Red"], clamp=True)
    lobe = scalar("POWER", base, 207.93658447265625)
    ndotl = scalar("MAXIMUM", vector("DOT_PRODUCT", normal, key), 0, clamp=True)
    below = scalar("LESS_THAN", scalar("MULTIPLY", ndotl, lobe), threshold)
    gated = new("ShaderNodeMixRGB")
    gated.label = "AvatarSkin · specular threshold"
    link(below, gated.inputs[0])
    link(strength, gated.inputs[1])
    gated.inputs[2].default_value = (0, 0, 0, 1)
    link(gated.outputs[0], target)


def lip_highlight(tree, shader, enabled):
    # The female face SP green channel only covers the narrow lower-lip glint.
    # Preserve its existing light/view gate. A regular dielectric reflection
    # alone can disappear entirely under Blender's diffuse preview sky.
    mask = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.label == "BP Specular mask"), None)
    level = shader.inputs["Specular IOR Level"]
    if not (mask and mask.image and mask.image.name.split(".")[0].lower() == "f000_fac_00_sp"
            and level.is_linked):
        return
    if not enabled:
        tree.links.remove(level.links[0])
        level.default_value = 0
    elif not shader.inputs["Emission Strength"].is_linked:
        shader.inputs["Emission Color"].default_value = (1, 1, 1, 1)
        tree.links.new(level.links[0].from_socket, shader.inputs["Emission Strength"])


def apply_shadow_tables(scene, *, lip_gloss=None, daylight=True):
    from paths import warn
    materials = {m for obj in scene.objects if obj.type == "MESH" and obj.get("bp_slot")
                 for m in obj.data.materials if m and m.use_nodes}
    for mat in materials:
        family = avatar_family(mat.name)
        if family not in SURFACES and not mat.get("bp_accessory_family"):
            continue
        index = material_scalar(mat.name, "ShadowColorTable", 0)
        if index not in range(len(TABLES)):
            warn(f"{mat.name}：未识别的游戏阴影色表 {index}")
            continue
        tree = mat.node_tree
        shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if shader is None:
            continue
        if not daylight:
            # Only store the numbers needed to construct Unity's shadow atlas
            # later. Leave the editable Principled graph untouched.
            mat["bp_vrc_shadow_table"] = int(index)
            if family in {"Skin", "Face"}:
                threshold = material_scalar(mat.name, "SpecularThreshold", None)
                if threshold is not None and threshold > 0:
                    mat["bp_vrc_skin_threshold"] = threshold
                    mat["bp_vrc_skin_gain"] = material_scalar(mat.name, "SpecularIntensity", 1.0)
            continue
        if family in {"Skin", "Face"}:
            # AvatarSkin writes zero metallic to GBuffer B.r. UModel's glTF
            # placeholder (0.1) otherwise leaves a colored reflection even
            # where the native dielectric specular mask is completely black.
            metallic = shader.inputs["Metallic"]
            for link in list(metallic.links):
                tree.links.remove(link)
            metallic.default_value = 0.0
        base = shader.inputs["Base Color"]
        shadow = tree.nodes.new("ShaderNodeGroup")
        shadow.node_tree = shadow_group(int(index))
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.name = "BP lit and shadow palettes"
        for target in (shadow.inputs[0], mix.inputs[2]):
            if base.is_linked:
                tree.links.new(base.links[0].from_socket, target)
            else:
                target.default_value = base.default_value
        weight = key_factor(tree)
        if family in {"Skin", "Face"}:
            threshold = material_scalar(mat.name, "SpecularThreshold", None)
            if threshold is not None:
                skin_specular_gate(tree, shader, weight.node.outputs["Direction"], threshold)
            if family == "Face" and lip_gloss in (0, 1):
                lip_highlight(tree, shader, lip_gloss)
        if detail := tree.nodes.get(DETAIL):
            gate = tree.nodes.new("ShaderNodeMath")
            gate.operation = "MULTIPLY"
            tree.links.new(weight, gate.inputs[0])
            tree.links.new(detail.outputs[0], gate.inputs[1])
            weight = gate.outputs[0]
        tree.links.new(weight, mix.inputs[0])
        tree.links.new(shadow.outputs[0], mix.inputs[1])
        tree.links.new(mix.outputs[0], base)
        mat["bp_shadow_color_table"] = int(index)


# Approximate the middle daylight setting in the character creator. Values
# are linear-light knots fitted to the supplied stills, not texture data.
DAYLIGHT_CURVES = {
    "Hair": ((.10, .05), (.27, .182), (.34, .297), (.50, .555),
             (.58, .617), (.80, .742), (1., .86)),
    "Skin": ((.12, .10), (.42, .39), (.58, .565), (.68, .639),
             (.87, .72), (1., .81)),
    "Costume": ((.06, .002), (.11, .01), (.14, .024), (.20, .063), (.26, .115),
                (.36, .22), (.53, .486), (.68, .61), (.84, .745), (1., .83)),
}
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


def _connect(tree, source, target):
    if not hasattr(source, "is_output"):
        target.default_value = source
    elif source.is_output:
        tree.links.new(source, target)
    elif source.is_linked:
        tree.links.new(source.links[0].from_socket, target)
    else:
        target.default_value = source.default_value


def _daylight_group(role):
    import bpy

    name = "BP 捏脸日光 · " + role
    if group := bpy.data.node_groups.get(name):
        return group
    group = bpy.data.node_groups.new(name, "ShaderNodeTree")
    new, link = group.nodes.new, group.links.new
    group.interface.new_socket(name="Palette", in_out="INPUT", socket_type="NodeSocketColor")
    if role in ("Skin", "Costume", "Hair"):
        control = "Highlight" if role == "Hair" else "Light"
        group.interface.new_socket(name=control, in_out="INPUT", socket_type="NodeSocketFloat")
    if role == "Costume":
        group.interface.new_socket(name="Albedo", in_out="INPUT", socket_type="NodeSocketColor")
    group.interface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    entry = new("NodeGroupInput")
    entry.location = (-1250, 300)

    def mix(label, location, a, b, factor=1., mode="MULTIPLY"):
        n = new("ShaderNodeMixRGB")
        n.label, n.location, n.blend_type = label, location, mode
        for source, socket in zip((factor, a, b), n.inputs):
            _connect(group, source, socket)
        return n.outputs[0]

    curve = {"Iris": "Skin", "Ink": "Costume"}.get(role, role)
    color = _curve(group, entry.outputs[0], DAYLIGHT_CURVES[curve], "Daylight response", (-1010, 400))
    if role in ("Skin", "Costume"):
        # Generated coordinates follow the joined rest mesh through posing.
        # The same cloth gets cooler and darker from shoulder to hem.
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
            low, high = (.78, .82, .90, 1), (1.045, 1.05, 1.05, 1)
            shade = (.945, .93, .95, 1)
        else:
            low, high = (.50, .555, .67, 1), (.99, 1.08, 1.04, 1)
            shade = (.57, .57, .695, 1)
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
            fill = mix("Sky fill", (110, 20), (.010, .014, .019, 1), color, 1., "DARKEN")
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
    if role == "Hair":
        color = mix("Atlas glint", (350, 350), color, (1., 1., 1., 1.), entry.outputs["Highlight"], "MIX")

    white = new("ShaderNodeBsdfDiffuse")
    white.location = (-450, -430)
    white.inputs["Color"].default_value = (1., 1., 1., 1.)
    rgb = new("ShaderNodeShaderToRGB")
    rgb.location = (-210, -430)
    link(white.outputs[0], rgb.inputs[0])
    light = _curve(group, rgb.outputs[0], IRRADIANCE, "Scene illumination", (80, -410))
    result = mix("Scene light", (1210, 350), color, light)
    out = new("NodeGroupOutput")
    out.location = (1420, 350)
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
    group.node_tree = _daylight_group(role)
    group.name, group.location = "BP creation daylight", (490, -480)
    _connect(tree, source, group.inputs[0])
    if control is not None:
        _connect(tree, control, group.inputs[1])
    if role == "Costume":
        _connect(tree, tree.nodes["BP lit and shadow palettes"].inputs[2], group.inputs["Albedo"])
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


def apply_creation_preview(scene):
    materials = {m for obj in scene.objects if obj.type == "MESH" and obj.get("bp_slot")
                 for m in obj.data.materials if m and m.use_nodes}
    for mat in materials:
        tree = mat.node_tree
        if tree.nodes.get("BP creation daylight"):
            continue
        labels = {n.label: n for n in tree.nodes if n.label}
        shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if shader is None or mat.get("bp_glasses"):
            continue
        active = tree.nodes.active
        if hair := labels.get("Hair palette under scene lighting"):
            highlight = next((n.inputs["Color"] for n in tree.nodes
                              if n.bl_idname in {"ShaderNodeBsdfGlossy", "ShaderNodeBsdfAnisotropic"}
                              and n.inputs["Color"].is_linked), None)
            _preview_material(tree, shader, "Hair", hair.inputs[0], highlight)
        elif palette := tree.nodes.get("BP lit and shadow palettes"):
            name = mat.name.lower().split(".")[0]
            if "_brw_" in name or name.endswith("_mouth"):
                _preview_material(tree, shader, "Ink", shader.inputs["Base Color"])
            else:
                role = "Skin" if "_skin_" in name else "Costume"
                _preview_material(tree, shader, role, shader.inputs["Base Color"], palette.inputs[0])
        elif "BP iris diffuse" in labels or "Filtered eyelash coverage" in labels:
            role = "Iris" if "BP iris diffuse" in labels else "Ink"
            _preview_material(tree, shader, role, shader.inputs["Base Color"])
        tree.nodes.active = active
