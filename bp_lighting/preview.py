"""Build the character creation sky, directional light and shadow links."""
import math

from . import KEY_GROUP, ROOM_SUN, SKIN_LIGHT_HEIGHT, TOON_THRESHOLD, _connect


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
    from bp_lighting.dye_textures import srgb_to_linear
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
