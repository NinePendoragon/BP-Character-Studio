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


def character_creation_sky(tree, background, tint):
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
    visible.inputs[2].default_value = (*tint, 1)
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
    lamp.location = -ray * 3
    sun.color = srgb_to_linear(np.array([255, 251, 227]) / 255)
    sun.energy = 4.5
    world = scene.world or bpy.data.worlds.new("BP 捏脸场景环境光")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        character_creation_sky(world.node_tree, bg, srgb_to_linear(np.array([182, 229, 255]) / 255))

    group = bpy.data.node_groups.new(KEY_GROUP, "ShaderNodeTree")
    group.interface.new_socket(name="Light", in_out="OUTPUT", socket_type="NodeSocketFloat")
    group.interface.new_socket(name="Direction", in_out="OUTPUT", socket_type="NodeSocketVector")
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
    # The angle is independent of HDRI intensity. The narrow transition is
    # a Blender preview approximation to the game's filtered toon terminator.
    band = group.nodes.new("ShaderNodeMapRange")
    band.interpolation_type = "SMOOTHERSTEP"
    band.inputs["From Min"].default_value = -.05
    band.inputs["From Max"].default_value = .05
    group.links.new(dot.outputs["Value"], band.inputs["Value"])
    output = group.nodes.new("NodeGroupOutput")
    group.links.new(band.outputs[0], output.inputs["Light"])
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


def key_factor(tree):
    import bpy
    group = tree.nodes.new("ShaderNodeGroup")
    group.node_tree = bpy.data.node_groups[KEY_GROUP]
    return group.outputs[0]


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


def apply_shadow_tables(scene, *, lip_gloss=None):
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
