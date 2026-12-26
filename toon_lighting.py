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
# FPostProcessSettings defaults. Skin scales light height before normalization.
TOON_THRESHOLD = .30
SKIN_LIGHT_HEIGHT = .50
KEY_GROUP = "BP 主光明暗"
ROOM_SUN = "bp_room_sun"
DETAIL = "BP garment shadow visibility"
AVATAR_PARENT = re.compile(r"^Parent = [^']+'/Game/Character/Material/MI_CH_Avatar(\w+)\.", re.M)
SURFACES = {"Skin", "Face", "Costume", "CostumeP", "Armor", "ArmorOuter", "Outer", "OuterP", "Stockings"}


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


def _warm_key(tree, sun):
    """Read the actual key colour, without relying on scene time or sun elevation."""
    def channel(path):
        value = tree.nodes.new("ShaderNodeValue")
        value.label = "Key " + path
        driver = value.outputs[0].driver_add("default_value").driver
        driver.type = "AVERAGE"
        variable = driver.variables.new()
        variable.type = "SINGLE_PROP"
        target = variable.targets[0]
        target.id_type = "LIGHT"
        target.id, target.data_path = sun, path
        return value.outputs[0]

    def op(operation, a, b):
        node = tree.nodes.new("ShaderNodeMath")
        node.operation = operation
        _connect(tree, a, node.inputs[0])
        _connect(tree, b, node.inputs[1])
        return node.outputs[0]

    energy = channel("energy")
    r, g, b = (op("MULTIPLY", channel(f"color[{i}]"), energy) for i in range(3))
    # Reject saturated red and magenta effects. Match bpWarmKey in BPSurface.
    amber = op("SUBTRACT", op("MINIMUM", r, op("MULTIPLY", g, 1.8)), b)
    peak = op("MAXIMUM", r, g)
    warmth = tree.nodes.new("ShaderNodeMapRange")
    warmth.interpolation_type = "SMOOTHSTEP"
    warmth.inputs["From Min"].default_value = .26
    warmth.inputs["From Max"].default_value = .72
    tree.links.new(op("DIVIDE", amber, op("MAXIMUM", peak, .05)), warmth.inputs[0])
    return op("MULTIPLY", warmth.outputs[0], op("MINIMUM", peak, 1.))


def _sun_direction(scene, group, lamp, room_preview):
    if room_preview:
        # A transform driver invalidates every material using this group
        # (including its facial copy) on every drag. EEVEE can read a single
        # scene vector per view without updating the material node trees.
        scene[ROOM_SUN] = list(lamp.rotation_euler.to_matrix().col[2])
        attr = group.nodes.new("ShaderNodeAttribute")
        attr.attribute_type = "VIEW_LAYER"
        attr.attribute_name = ROOM_SUN
        return attr.outputs["Vector"]

    # Saved files must follow arbitrary edits to the sun in Blender.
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
    return direction.outputs[0]


def create_preview_light(scene, *, room_preview=False):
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
    group.interface.new_socket(name="Skin Light", in_out="OUTPUT", socket_type="NodeSocketFloat")
    group.interface.new_socket(name="Fabric Light", in_out="OUTPUT", socket_type="NodeSocketFloat")
    group.interface.new_socket(name="Warm Key", in_out="OUTPUT", socket_type="NodeSocketFloat")
    group.interface.new_socket(name="Fabric Backlight", in_out="OUTPUT", socket_type="NodeSocketFloat")
    group.interface.new_socket(name="Skin Backlight", in_out="OUTPUT", socket_type="NodeSocketFloat")
    direction = _sun_direction(scene, group, lamp, room_preview)
    dot = group.nodes.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    geometry = group.nodes.new("ShaderNodeNewGeometry")
    group.links.new(geometry.outputs["Normal"], dot.inputs[0])
    group.links.new(direction, dot.inputs[1])
    # Side locks catch a little more sky along their silhouette. The
    # reflected band follows the view while the main boundary follows the sun.
    facing = group.nodes.new("ShaderNodeVectorMath")
    facing.operation = "DOT_PRODUCT"
    group.links.new(geometry.outputs["Normal"], facing.inputs[0])
    group.links.new(geometry.outputs["Incoming"], facing.inputs[1])
    magnitude = group.nodes.new("ShaderNodeMath")
    magnitude.operation = "ABSOLUTE"
    group.links.new(facing.outputs["Value"], magnitude.inputs[0])
    wrap = group.nodes.new("ShaderNodeMapRange")
    wrap.label = "Hair edge fill"
    wrap.interpolation_type = "SMOOTHSTEP"
    wrap.inputs["From Min"].default_value = .30
    wrap.inputs["From Max"].default_value = .94
    wrap.inputs["To Min"].default_value = .083
    wrap.inputs["To Max"].default_value = 0.
    group.links.new(magnitude.outputs[0], wrap.inputs[0])
    hair = group.nodes.new("ShaderNodeMath")
    hair.operation = "ADD"
    group.links.new(dot.outputs["Value"], hair.inputs[0])
    group.links.new(wrap.outputs[0], hair.inputs[1])

    output = group.nodes.new("NodeGroupOutput")
    wrapped, back = _fabric_direction(group, geometry, direction, dot.outputs["Value"])
    group.links.new(back, output.inputs["Fabric Backlight"])
    red = group.interface.new_socket(name="Vertex Red", in_out="INPUT", socket_type="NodeSocketFloat")
    red.default_value, red.min_value, red.max_value = 1., 0., 1.
    vertex = group.nodes.new("NodeGroupInput").outputs["Vertex Red"]
    factor = group.nodes.new("ShaderNodeMath")
    factor.label = "Toon threshold · vertex red"
    factor.operation = "MULTIPLY_ADD"
    group.links.new(vertex, factor.inputs[0])
    factor.inputs[1].default_value = 1. - TOON_THRESHOLD
    factor.inputs[2].default_value = TOON_THRESHOLD
    scale = group.nodes.new("ShaderNodeVectorMath")
    scale.label = "Skin light height"
    scale.operation = "MULTIPLY"
    group.links.new(direction, scale.inputs[0])
    scale.inputs[1].default_value = (1., 1., SKIN_LIGHT_HEIGHT)
    unit = group.nodes.new("ShaderNodeVectorMath")
    unit.operation = "NORMALIZE"
    group.links.new(scale.outputs[0], unit.inputs[0])
    skin_dot = group.nodes.new("ShaderNodeVectorMath")
    skin_dot.operation = "DOT_PRODUCT"
    group.links.new(geometry.outputs["Normal"], skin_dot.inputs[0])
    group.links.new(unit.outputs[0], skin_dot.inputs[1])
    # AvatarSkin o4.rgb uses the same adjusted light but the view ray,
    # independent of whether the surface passed the N.L test in o4.w.
    view = group.nodes.new("ShaderNodeVectorMath")
    view.operation = "DOT_PRODUCT"
    group.links.new(geometry.outputs["Incoming"], view.inputs[0])
    group.links.new(unit.outputs[0], view.inputs[1])
    backlight = group.nodes.new("ShaderNodeMath")
    backlight.operation, backlight.use_clamp = "MULTIPLY", True
    group.links.new(view.outputs["Value"], backlight.inputs[0])
    backlight.inputs[1].default_value = -3.
    group.links.new(backlight.outputs[0], output.inputs["Skin Backlight"])

    def incidence(ndl, fill=0.):
        # SM5 o4.w: (N.L + 1)/2 * lerp(T, 1, Color.r) >= T.
        # Keep the range in dot units for the EEVEE antialiasing widths.
        add = group.nodes.new("ShaderNodeMath")
        add.operation = "ADD"
        group.links.new(ndl, add.inputs[0])
        add.inputs[1].default_value = 1. + fill
        margin = group.nodes.new("ShaderNodeMath")
        margin.operation = "MULTIPLY_ADD"
        group.links.new(add.outputs[0], margin.inputs[0])
        group.links.new(factor.outputs[0], margin.inputs[1])
        margin.inputs[2].default_value = -2. * TOON_THRESHOLD
        return margin.outputs[0]

    surface = incidence(dot.outputs["Value"])
    skin = incidence(skin_dot.outputs["Value"])
    # EEVEE sky compensation on fabric. Apply it before the vertex gate
    # so turning down red still occludes folds under a high sun.
    fabric = incidence(wrapped, fill=.02)
    # Keep the shadow threshold fixed while warm fill softens the edge.
    # Use the same lamp signal as the hair palette, including its energy.
    warmth = _warm_key(group, sun)
    for name, center, width in (("Light", 0., .022), ("Hair Light", -.328, .004),
                                ("Skin Light", 0., .055), ("Fabric Light", 0., .014)):
        band = group.nodes.new("ShaderNodeMapRange")
        band.label = name
        band.interpolation_type = "SMOOTHERSTEP"
        band.inputs["From Min"].default_value = center - width
        band.inputs["From Max"].default_value = center + width
        if name == "Hair Light":
            for socket, sign in (("From Min", -1), ("From Max", 1)):
                limit = group.nodes.new("ShaderNodeMath")
                limit.operation = "MULTIPLY_ADD"
                group.links.new(warmth, limit.inputs[0])
                limit.inputs[1].default_value = sign * (.0105 - width)
                limit.inputs[2].default_value = center + sign * width
                group.links.new(limit.outputs[0], band.inputs[socket])
        signal = {"Hair Light": hair.outputs[0], "Skin Light": skin,
                  "Fabric Light": fabric}.get(name, surface)
        group.links.new(signal, band.inputs["Value"])
        group.links.new(band.outputs[0], output.inputs[name])
    group.links.new(direction, output.inputs["Direction"])
    group.links.new(warmth, output.inputs["Warm Key"])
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


def _fabric_direction(group, geometry, direction, ndl):
    """Keep fold lighting responsive to the sun, even with baked occlusion."""
    def op(kind, a, b):
        n = group.nodes.new("ShaderNodeMath")
        n.operation = kind
        _connect(group, a, n.inputs[0])
        _connect(group, b, n.inputs[1])
        return n.outputs[0]

    def vertical(socket):
        n = group.nodes.new("ShaderNodeSeparateXYZ")
        group.links.new(socket, n.inputs[0])
        return n.outputs["Z"]

    # Partial sky wrap on down-facing folds, limited to avoid illuminating
    # the underside of a panel or altering light from below.
    nz = vertical(geometry.outputs["Normal"])
    sky = op("MAXIMUM", vertical(direction), 0.)
    slope = op("MINIMUM", op("MAXIMUM", op("MULTIPLY", nz, -1.), 0.), .4)
    # With a high sun the horizontal component is small. Strong fill then
    # erases the moving shadow on almost vertical sleeves as they turn.
    fill = group.nodes.new("ShaderNodeMapRange")
    fill.label = "High sun fabric fill"
    fill.interpolation_type = "SMOOTHSTEP"
    fill.inputs["From Min"].default_value = .81
    fill.inputs["From Max"].default_value = .96
    fill.inputs["To Min"].default_value = .55
    fill.inputs["To Max"].default_value = .21
    group.links.new(sky, fill.inputs["Value"])
    wrapped = op("ADD", ndl, op("MULTIPLY", op("MULTIPLY", slope, sky), fill.outputs[0]))

    # Project the sun onto the ground. Near zenith the backlight fades out.
    flat = group.nodes.new("ShaderNodeVectorMath")
    flat.operation = "MULTIPLY"
    flat.inputs[1].default_value = (-1., -1., 0.)
    group.links.new(direction, flat.inputs[0])
    length = group.nodes.new("ShaderNodeVectorMath")
    length.operation = "LENGTH"
    group.links.new(flat.outputs[0], length.inputs[0])
    dot = group.nodes.new("ShaderNodeVectorMath")
    dot.operation = "DOT_PRODUCT"
    group.links.new(flat.outputs[0], dot.inputs[0])
    group.links.new(geometry.outputs["Incoming"], dot.inputs[1])
    back = group.nodes.new("ShaderNodeMapRange")
    back.interpolation_type = "SMOOTHSTEP"
    back.label = "Fabric backlight"
    back.inputs["From Min"].default_value = .27
    back.inputs["From Max"].default_value = .91
    group.links.new(op("DIVIDE", dot.outputs["Value"], op("MAXIMUM", length.outputs["Value"], .32)),
                    back.inputs[0])
    return wrapped, back.outputs[0]


def key_factor(tree, *, hair=False, skin=False, vertex_color=""):
    import bpy
    group = tree.nodes.new("ShaderNodeGroup")
    group.node_tree = bpy.data.node_groups[KEY_GROUP]
    if vertex_color:
        vertex = tree.nodes.new("ShaderNodeVertexColor")
        vertex.layer_name = vertex_color
        split = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(vertex.outputs["Color"], split.inputs[0])
        tree.links.new(split.outputs["Red"], group.inputs["Vertex Red"])
    if not hair and not skin and tree.nodes.get(DETAIL):
        return group.outputs["Fabric Light"]
    return group.outputs["Hair Light" if hair else "Skin Light" if skin else "Light"]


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


def ear_folds(tree, palette):
    """Tint the inner ear in both palettes, independently of DI alpha ink."""
    from ear_outline import EAR_REGION
    from ear_post import CONTROL

    # The back of the head and the ear share a material. Only ear islands
    # use the dark red-channel shapes as a recessed skin mask.
    if not any(n.bl_idname == "ShaderNodeOutputAOV" and n.aov_name == CONTROL
               for n in tree.nodes):
        return
    tint = next((n for n in tree.nodes if n.label == "Face DI blue - tint coverage"), None)
    if not tint or not tint.inputs[0].is_linked:
        return
    channels = tint.inputs[0].links[0].from_node
    if channels.bl_idname != "ShaderNodeSeparateColor":
        return
    link = tree.links.new
    region = tree.nodes.new("ShaderNodeAttribute")
    region.attribute_name = EAR_REGION
    # X is switched off with outline ink. Y remains valid for shading.
    split = tree.nodes.new("ShaderNodeSeparateXYZ")
    link(region.outputs["Vector"], split.inputs[0])
    fold = tree.nodes.new("ShaderNodeMath")
    fold.operation = "SUBTRACT"
    fold.inputs[0].default_value = 1.
    link(channels.outputs["Red"], fold.inputs[1])
    mask = tree.nodes.new("ShaderNodeMath")
    mask.operation = "MULTIPLY"
    mask.label = "Ear folds · DI red"
    link(fold.outputs[0], mask.inputs[0])
    link(split.outputs["Y"], mask.inputs[1])
    _shade_patch(tree, palette, mask.outputs[0], "Ear folds", (.61, .64, .66), (.77, .73, .77))


def _shade_patch(tree, palette, coverage, label, shadow, sunlight):
    """Include local occlusion in both the live and baked palettes."""
    link = tree.links.new
    for index, color in ((1, shadow), (2, sunlight)):
        target = palette.inputs[index]
        tint = tree.nodes.new("ShaderNodeMixRGB")
        tint.blend_type = "MULTIPLY"
        tint.label = label + (" · shadow" if index == 1 else " · sun")
        link(coverage, tint.inputs[0])
        _connect(tree, target, tint.inputs[1])
        tint.inputs[2].default_value = (*color, 1.)
        link(tint.outputs[0], target)


def _skin_visibility(tree, light, threshold):
    """AvatarSkin SM5 writes DI.r * COLOR0.b >= AOThreshold separately from N.L."""
    tex = next((n for n in tree.nodes if n.type == 'TEX_IMAGE'
                and n.label == "BP Packed detail" and n.image), None)
    if tex is None:
        return None
    tex.image.colorspace_settings.name = "Non-Color"
    tex.image.alpha_mode = "CHANNEL_PACKED"
    packed = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(tex.outputs["Color"], packed.inputs[0])
    signal = packed.outputs["Red"]
    # Both vertex channels must come from the same layer, resolved before join.
    red = light.node.inputs["Vertex Red"]
    if red.is_linked:
        blue = red.links[0].from_node.outputs["Blue"]
        product = tree.nodes.new("ShaderNodeMath")
        product.operation = "MULTIPLY"
        tree.links.new(signal, product.inputs[0])
        tree.links.new(blue, product.inputs[1])
        signal = product.outputs[0]
    gate = tree.nodes.new("ShaderNodeMapRange")
    gate.name = "BP skin visibility"
    gate.label = "Skin occlusion · DI red × vertex blue"
    gate.clamp = True
    gate.inputs["From Min"].default_value = threshold - .5/255
    gate.inputs["From Max"].default_value = threshold + .5/255
    tree.links.new(signal, gate.inputs["Value"])
    return gate


def apply_shadow_tables(scene, *, lip_gloss=None, daylight=True, room_preview=False):
    from paths import warn
    # Resolve before joining. A layer on another part must never make a
    # colorless part read zero, or switch facial skin to the clothing layer.
    materials = {m: obj.data for obj in scene.objects if obj.type == "MESH" and obj.get("bp_slot")
                 for m in obj.data.materials if m and m.use_nodes}
    for mat, mesh in materials.items():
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
            if family == "Skin":
                mat["bp_vrc_skin_ao"] = material_scalar(mat.name, "AOThreshold", .5)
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
        colors = mesh.color_attributes
        layer = colors.get("_BP_FACE_COLOR") or colors.get("Color")
        weight = key_factor(tree, skin=family in {"Skin", "Face"},
                            vertex_color=layer.name if layer else "")
        if family in {"Skin", "Face"}:
            threshold = material_scalar(mat.name, "SpecularThreshold", None)
            if threshold is not None:
                skin_specular_gate(tree, shader, weight.node.outputs["Direction"], threshold)
            if family == "Face" and lip_gloss in (0, 1):
                lip_highlight(tree, shader, lip_gloss)
        detail = tree.nodes.get(DETAIL)
        color = mix.outputs[0]
        if family == "Skin" and ("_skin_" in mat.name.lower() or mat.name.split(".")[0].endswith("_mouth")):
            detail = _skin_visibility(tree, weight, material_scalar(mat.name, "AOThreshold", .5))
            if detail is not None:
                # Keep the authored crease visible even inside the shadow palette.
                amount = tree.nodes.new("ShaderNodeMath")
                amount.operation = "SUBTRACT"
                amount.inputs[0].default_value = 1.
                tree.links.new(detail.outputs[0], amount.inputs[1])
                strength = tree.nodes.new("ShaderNodeMath")
                strength.operation = "MULTIPLY"
                tree.links.new(amount.outputs[0], strength.inputs[0])
                tree.links.new(weight.node.outputs["Skin Backlight"], strength.inputs[1])
                tint = tree.nodes.new("ShaderNodeMixRGB")
                tint.label, tint.blend_type = "Skin occlusion in backlight", "MULTIPLY"
                tree.links.new(strength.outputs[0], tint.inputs[0])
                tree.links.new(color, tint.inputs[1])
                tint.inputs[2].default_value = (.7, .7, .7, 1.)
                color = tint.outputs[0]
        if detail is not None:
            gate = tree.nodes.new("ShaderNodeMath")
            gate.operation = "MULTIPLY"
            tree.links.new(weight, gate.inputs[0])
            tree.links.new(detail.outputs[0], gate.inputs[1])
            weight = gate.outputs[0]
        tree.links.new(weight, mix.inputs[0])
        tree.links.new(shadow.outputs[0], mix.inputs[1])
        tree.links.new(color, base)
        if family == "Face":
            ear_folds(tree, mix)
            if patches := tree.nodes.get("BP facial patches"):
                # Nose and jaw masks occupy disjoint regions of the same
                # channel. Split the signs explicitly before mixing colors.
                for sign, label, dark, lit in (
                    (1, "Nose tip", (.67, .735, .74), (.855, .795, .84)),
                    (-1, "Jaw falloff", (.95, .924, .924), (.919, .865, .86)),
                ):
                    mask = tree.nodes.new("ShaderNodeMath")
                    mask.operation, mask.use_clamp = "MULTIPLY", True
                    mask.inputs[1].default_value = sign
                    tree.links.new(patches.outputs["Y"], mask.inputs[0])
                    coverage = mask.outputs[0]
                    if room_preview and sign < 0:
                        # Interpolate the jaw profile across the triangle
                        # before easing. Keep the tint neutral in both palettes.
                        fade = tree.nodes.new("ShaderNodeMapRange")
                        fade.label = "Jaw profile"
                        fade.interpolation_type = "SMOOTHSTEP"
                        fade.clamp = True
                        fade.inputs["From Min"].default_value = .26
                        fade.inputs["From Max"].default_value = .97
                        tree.links.new(coverage, fade.inputs["Value"])
                        coverage = fade.outputs[0]
                        dark = lit = (.95, .95, .95)
                    _shade_patch(tree, mix, coverage, label, dark, lit)
        mat["bp_shadow_color_table"] = int(index)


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


def _connect(tree, source, target):
    if not hasattr(source, "is_output"):
        target.default_value = source
    elif source.is_output:
        tree.links.new(source, target)
    elif source.is_linked:
        tree.links.new(source.links[0].from_socket, target)
    else:
        target.default_value = source.default_value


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
            if "_brw_" in name:
                _preview_material(tree, shader, "Brow", shader.inputs["Base Color"])
            elif name.endswith("_mouth"):
                _preview_material(tree, shader, "Mouth", shader.inputs["Base Color"])
            else:
                role = "Skin" if "_skin_" in name else "Costume"
                _preview_material(tree, shader, role, shader.inputs["Base Color"], palette.inputs[0])
                # In EEVEE 5.1.2 the blended pass darkens Shader to RGB on
                # lace. Keep its alpha socket and use stochastic coverage.
                if mat.get("bp_accessory_family") == "CostumeBlend" and shader.inputs["Alpha"].is_linked:
                    import bpy
                    if bpy.app.version == (5, 1, 2):
                        mat.surface_render_method = "DITHERED"
        elif "BP iris diffuse" in labels or "Filtered eyelash coverage" in labels:
            role = "Iris" if "BP iris diffuse" in labels else "Lash"
            _preview_material(tree, shader, role, shader.inputs["Base Color"])
        tree.nodes.active = active
