"""Skin and equipment inputs to BLUE PROTOCOL's screen-space outline."""
import re

import numpy as np

from materials import material_chain, textures
from paths import warn

WEIGHTS = "_BP_BODY_OUTLINE_UV"
CONTROL = "BP Body Outline"
NORMAL = "BP Body View Normal"
ALBEDO = "BP Body Base Color"
SLOTS = {"body", "upper", "lower", "gloves", "shoes", "underwear", "hat"}
PARENT = re.compile(r"^Parent = [^']+'/Game/Character/Material/MI_CH_"
                    r"(?:Avatar(?:Skin|CostumeP?|Armor(?:Outer)?|Outer|Stockings)"
                    r"|(?P<npc>Enpc(?:Armor(?:Outer)?|CostumeP?)))\.", re.M)

# FOutlineSettings defaults from the installed game, in linear color space.
COLOR = (.04, .02, .022)
WIDTH = 2.0
DEPTH_THRESHOLD = .3
NORMAL_SCALE = 2.0


def body_weights(blender_uv):
    """Recover game TEXCOORD_1.xy after the Blender glTF importer's V flip."""
    values = np.zeros((len(blender_uv), 3), dtype=np.float32)
    values[:, 0] = blender_uv[:, 0]
    values[:, 1] = 1 - blender_uv[:, 1]
    return values


def accessory_weights(mesh, eligible):
    """Keep UV1 widths on uncovered accessory faces, including sections embedded in MOD hair."""
    from ear_outline import ACCESSORY_HULL

    count = len(mesh.loops)
    if len(mesh.uv_layers) >= 2:
        uv = np.empty((count, 2), dtype=np.float32)
        mesh.uv_layers[1].uv.foreach_get("vector", uv.ravel())
        weights = body_weights(uv)
    else:
        # Some ports only carry their diffuse UV. Never interpret that as line width.
        weights = np.tile(np.array([1., .5, 0.], np.float32), (count, 1))
    sizes = np.empty(len(mesh.polygons), np.int32)
    materials = np.empty_like(sizes)
    mesh.polygons.foreach_get("loop_total", sizes)
    mesh.polygons.foreach_get("material_index", materials)
    slots = np.repeat(materials, sizes)
    weights[~np.isin(slots, list(eligible))] = 0
    hull = mesh.attributes.get(ACCESSORY_HULL)
    if hull is not None:
        points = np.empty((len(hull.data), 3), np.float32)
        hull.data.foreach_get("vector", points.ravel())
        indices = np.empty(count, np.int32)
        mesh.loops.foreach_get("vertex_index", indices)
        backed = points[indices, 0] > .5
        covered = np.logical_and.reduceat(backed, np.cumsum(sizes) - sizes)
        weights[np.repeat(covered, sizes), 0] = 0
        mesh.attributes.remove(hull)
    return weights, set(np.unique(slots[weights[:, 0] > 0]).tolist())


def outline_parent(name):
    # NPC ports keep their Enpc parent and painted width/priority UVs.
    for props in material_chain(name):
        match = PARENT.search(props)
        if match:
            return "Enpc" if match["npc"] else "Avatar"
    return None


def mark_body_surfaces(scene):
    bound = {}
    for obj in scene.objects:
        if obj.type != "MESH":
            continue
        slot = obj.get("bp_slot") or ""
        accessory = slot.startswith("accessory") or slot == "hair"
        if slot not in SLOTS and not accessory:
            continue
        mesh = obj.data
        if not mesh.polygons or (not accessory and len(mesh.uv_layers) < 2):
            continue
        npc_accessories = set()
        if accessory:
            # A single hair mesh can contain hair, its native shell, and several
            # costume sections. Only the latter use the equipment ink channels.
            eligible = set()
            for i, mat in enumerate(mesh.materials):
                if (not mat or (slot == "hair" and not mat.get("bp_embedded_accessory"))
                        or mat.get("bp_glasses") or mat.surface_render_method == "BLENDED"):
                    continue
                family = mat.get("bp_accessory_family")
                if family in {"Armor", "Costume", "CostumeP", "Outer"}:
                    eligible.add(i)
                elif not family and outline_parent(mat.name) == "Enpc":
                    npc_accessories.add(i)
            eligible.update(npc_accessories)
            if not eligible:
                continue
            weights, indices = accessory_weights(mesh, eligible)
        else:
            indices = {p.material_index for p in mesh.polygons}
        active = False
        for index in indices:
            mat = mesh.materials[index] if index < len(mesh.materials) else None
            if not mat:
                continue
            if mat not in bound:
                bound[mat] = False
                parent = outline_parent(mat.name) if not accessory else None
                if accessory or parent:
                    detail = textures(mat.name).get("Packed detail")
                    if (detail or accessory) and mat.use_nodes and mat.surface_render_method != "BLENDED":
                        bound[mat] = bind_material(mat, detail)
                        if bound[mat] and (parent == "Enpc" or index in npc_accessories):
                            mat["bp_enpc_ink"] = True
                    else:
                        warn(f"{mat.name}：缺少可用于身体描边的 DI 贴图或不透明渲染通道")
            active |= bound[mat]
        if active:
            if not accessory:
                uv = np.empty((len(mesh.loops), 2), dtype=np.float32)
                mesh.uv_layers[1].uv.foreach_get("vector", uv.ravel())
                weights = body_weights(uv)
            attr = mesh.attributes.new(WEIGHTS, "FLOAT_VECTOR", "CORNER")
            attr.data.foreach_set("vector", weights.ravel())
    return sorted(mat.name for mat in bound if bound[mat])


def bind_material(mat, detail):
    import bpy

    tree = mat.node_tree
    nodes, link = tree.nodes, tree.links.new
    shader = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if shader is None:
        return False
    frame = nodes.new("NodeFrame")
    frame.label = "身体描边 · 游戏材质通道"

    def node(kind, x, y):
        n = nodes.new(kind)
        n.parent = frame
        n.location = (x, y)
        return n

    def aov(name, socket, x, y):
        layer = bpy.context.view_layer
        if layer.aovs.get(name) is None:
            entry = layer.aovs.add()
            entry.name, entry.type = name, "COLOR"
        out = node("ShaderNodeOutputAOV", x, y)
        out.aov_name = name
        link(socket, out.inputs["Color"])

    attr = node("ShaderNodeAttribute", 0, 0)
    attr.attribute_name = WEIGHTS
    uv = node("ShaderNodeSeparateXYZ", 200, 0)
    link(attr.outputs["Vector"], uv.inputs[0])
    packed = node("ShaderNodeTexImage", 0, -300)
    if detail:
        packed.image = bpy.data.images.load(str(detail), check_existing=True)
    else:
        # A few original accessories have no DI. Opaque alpha suppresses painted
        # interior lines while keeping silhouette and depth discontinuities.
        name = "BP Accessory Neutral DI"
        packed.image = bpy.data.images.get(name) or bpy.data.images.new(name, width=2, height=2, alpha=True)
        packed.image.generated_color = (1., 1., 1., 1.)
        if not packed.image.packed_file:
            packed.image.pack()
    packed.image.colorspace_settings.name = "Non-Color"
    packed.image.alpha_mode = "CHANNEL_PACKED"
    keep = node("ShaderNodeMath", 300, -280)
    keep.operation = "GREATER_THAN"
    link(packed.outputs["Alpha"], keep.inputs[0])
    keep.inputs[1].default_value = .5

    camera = node("ShaderNodeCameraData", 0, 320)
    def ramp(limits, values, x, y):
        n = node("ShaderNodeMapRange", x, y)
        n.clamp = True
        link(camera.outputs["View Distance"], n.inputs["Value"])
        for key, v in zip(("From Min", "From Max", "To Min", "To Max"), (*limits, *values)):
            n.inputs[key].default_value = v
        return n.outputs["Result"]

    # Constants baked into the body base-pass shaders, in metres.
    near = ramp((.005, 3), (1, .4), 200, 580)
    far = ramp((3, 60), (0, -.2), 200, 300)
    weight = node("ShaderNodeMath", 400, 370)
    weight.operation = "ADD"
    link(near, weight.inputs[0])
    link(far, weight.inputs[1])
    width = node("ShaderNodeMath", 600, 340)
    width.operation = "MULTIPLY"
    link(weight.outputs[0], width.inputs[0])
    link(uv.outputs["X"], width.inputs[1])
    control = node("ShaderNodeCombineXYZ", 800, 100)
    for socket, value in zip(control.inputs, (width.outputs[0], uv.outputs["Y"], keep.outputs[0])):
        link(value, socket)
    aov(CONTROL, control.outputs[0], 1000, 100)

    geo = node("ShaderNodeNewGeometry", 0, -620)
    view = node("ShaderNodeVectorTransform", 230, -620)
    view.vector_type, view.convert_from, view.convert_to = "NORMAL", "WORLD", "CAMERA"
    link(geo.outputs["Normal"], view.inputs[0])
    aov(NORMAL, view.outputs[0], 480, -620)

    # The game tints ink from the unlit GBuffer base color.
    base = shader.inputs["Base Color"]
    if base.is_linked:
        color = base.links[0].from_socket
    else:
        rgb = node("ShaderNodeRGB", 0, -920)
        rgb.outputs[0].default_value = base.default_value
        color = rgb.outputs[0]
    aov(ALBEDO, color, 480, -920)
    return True


def composite_body(scene, layer):
    """High-quality post outline using the visible surface's camera-space inputs."""
    import bpy

    layer.use_pass_z = True
    layer.use_pass_shadow = True
    scene.use_nodes = True
    root = scene.node_tree
    passes = next((n for n in root.nodes if n.type == "R_LAYERS" and n.layer == layer.name), None)
    if passes is None:
        passes = root.nodes.new("CompositorNodeRLayers")
        passes.layer = layer.name
    layer.update_render_passes()
    output = next((n for n in root.nodes if n.type == "COMPOSITE"), None)
    if output is None:
        output = root.nodes.new("CompositorNodeComposite")
    image = output.inputs["Image"]
    base = image.links[0].from_socket if image.is_linked else passes.outputs["Image"]

    tree = bpy.data.node_groups.new("BP 身体描边", "CompositorNodeTree")
    sources = [("Image", base), ("Depth", passes.outputs["Depth"]),
               (CONTROL, passes.outputs[CONTROL]), (NORMAL, passes.outputs[NORMAL]),
               (ALBEDO, passes.outputs[ALBEDO]), ("Shadow", passes.outputs["Shadow"])]
    for name, _ in sources:
        kind = "NodeSocketFloat" if name == "Depth" else "NodeSocketColor"
        tree.interface.new_socket(name=name, in_out="INPUT", socket_type=kind)
    tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    entry = tree.nodes.new("NodeGroupInput")
    link = tree.links.new

    def connect(value, socket):
        if isinstance(value, (int, float, tuple)):
            socket.default_value = value
        else:
            link(value, socket)

    def math(op, a, b=0):
        n = tree.nodes.new("CompositorNodeMath")
        n.operation = op
        connect(a, n.inputs[0])
        connect(b, n.inputs[1])
        return n.outputs[0]

    def mix(fac, a, b, mode="MIX", *, clamp=False):
        n = tree.nodes.new("CompositorNodeMixRGB")
        n.blend_type = mode
        n.use_clamp = clamp
        for i, value in enumerate((fac, a, b)):
            connect(value, n.inputs[i])
        return n.outputs[0]

    def split(image):
        n = tree.nodes.new("CompositorNodeSeparateColor")
        link(image, n.inputs[0])
        return n.outputs

    def pack(r, g, b):
        n = tree.nodes.new("CompositorNodeCombineColor")
        for i, value in enumerate((r, g, b, 1)):
            connect(value, n.inputs[i])
        return n.outputs[0]

    def shift(image, direction, sx, sy):
        n = tree.nodes.new("CompositorNodeDisplace")
        for i, value in enumerate((image, direction, sx, sy)):
            connect(value, n.inputs[i])
        return n.outputs[0]

    def straight(image):
        # EEVEE averages color AOVs with uncovered samples at a silhouette.
        # Decode the values before using them as masks, normals or pigment.
        n = tree.nodes.new("CompositorNodePremulKey")
        n.mapping = "PREMUL_TO_STRAIGHT"
        link(image, n.inputs[0])
        return n.outputs[0]

    width, priority, keep = list(split(straight(entry.outputs[CONTROL])))[:3]
    valid = math("GREATER_THAN", width, 0)
    depth = math("DIVIDE", 1, entry.outputs["Depth"])
    fields = pack(width, priority, math("MULTIPLY", valid, depth))

    # A pixel outside the mesh borrows the width of eligible neighbours.
    # Reversed depth increases towards the camera, so a nearer object occludes
    # clothing behind it even if that object has no body-outline material.
    radii, count, nearest, direction = 0, 0, depth, (0., 0., 0., 1.)
    exterior_priority, exterior_depth = 0, 0
    for x, y in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        sample = split(shift(fields, (1., 1., 0.), x * WIDTH, y * WIDTH))
        w, p, z = list(sample)[:3]
        eligible = math("GREATER_THAN", z, depth)
        count = math("ADD", count, eligible)
        radii = math("ADD", radii, math("MULTIPLY", eligible, w))
        exterior_priority = math("ADD", exterior_priority, math("MULTIPLY", eligible, p))
        exterior_depth = math("ADD", exterior_depth, math("MULTIPLY", eligible, z))
        closer = math("GREATER_THAN", z, nearest)
        direction = mix(closer, direction, (float(x > 0), float(y > 0), 0., 1.))
        nearest = math("MAXIMUM", z, nearest)

    outside = math("SUBTRACT", 1, valid)
    def borrow(center, total):
        return math("ADD", math("MULTIPLY", valid, center),
                    math("MULTIPLY", outside, math("DIVIDE", total, count)))

    radius = math("MULTIPLY", WIDTH, borrow(width, radii))
    neg = math("MULTIPLY", -1, radius)
    ref_prio = borrow(priority, exterior_priority)
    ref_depth = borrow(depth, exterior_depth)

    # Keep only priority increases and foreground depth discontinuities.
    # Diagonals of the game's eight-tap Sobel filter lie on the same circle.
    priority_taps, depth_taps = {}, {}
    for y in (-1, 0, 1):
        for x in (-1, 0, 1):
            if x == y == 0:
                continue
            step = .71 if x and y else 1.
            sample = split(shift(fields, (abs(x)*step, abs(y)*step, 0.),
                                 neg if x < 0 else radius, neg if y < 0 else radius))
            w, p, z = list(sample)[:3]
            p = math("MULTIPLY", math("GREATER_THAN", w, 0), p)
            priority_taps[x, y] = math("MAXIMUM", ref_prio, p)
            depth_taps[x, y] = math("MAXIMUM", depth, z)

    def sobel(samples):
        def row(a, b, c):
            return math("ADD", math("ADD", a, c), math("MULTIPLY", 2, b))
        def gradient(line1, line2):
            return math("SUBTRACT", row(*(samples[p] for p in line1)),
                        row(*(samples[p] for p in line2)))
        axis = (-1, 0, 1)
        gx = gradient([(-1, y) for y in axis], [(1, y) for y in axis])
        gy = gradient([(x, -1) for x in axis], [(x, 1) for x in axis])
        return math("SQRT", math("ADD", math("MULTIPLY", gx, gx), math("MULTIPLY", gy, gy)))

    color_keep = math("SUBTRACT", 1, sobel(priority_taps))
    threshold = math("MULTIPLY", math("MAXIMUM", ref_depth, .000001),
                     math("ADD", ref_prio, DEPTH_THRESHOLD))
    depth_edge = math("GREATER_THAN", sobel(depth_taps), threshold)

    normal = straight(entry.outputs[NORMAL])
    center = split(normal)
    def normal_response(scale):
        # Filter premultiplied normals first, so an adjacent face or hair
        # without a body AOV cannot pull the sampled normal toward zero.
        other = split(straight(shift(entry.outputs[NORMAL], normal, scale, scale)))
        products = [math("MULTIPLY", center[i], other[i]) for i in range(3)]
        dot = math("ADD", products[0], math("ADD", products[1], products[2]))
        has_neighbor = math("GREATER_THAN", split(shift(fields, normal, scale, scale))[0], 0)
        return math("SUBTRACT", 1, math("MULTIPLY", math("MULTIPLY", .5, has_neighbor),
                                        math("SUBTRACT", 1, dot)))

    continuity = math("POWER", math("MULTIPLY", normal_response(radius), normal_response(neg)),
                      NORMAL_SCALE)
    inside_ink = math("SUBTRACT", 1, math("MULTIPLY", keep, math("MULTIPLY", continuity, color_keep)))
    amount = math("MAXIMUM", math("MULTIPLY", valid, inside_ink), depth_edge)
    amount.node.use_clamp = True

    # Sample the foreground material's ink outside its silhouette.
    d = split(direction)
    offsets = [math("MULTIPLY", WIDTH, math("SUBTRACT", math("MULTIPLY", 2, d[i]), 1))
               for i in range(2)]
    # FPostOutlinePS uses a 30 m distance ramp, with separate intensity in
    # shadow. EEVEE's shadow pass stores the fraction of direct light visible.
    far = math("DIVIDE", entry.outputs["Depth"], 30.)
    far.node.use_clamp = True
    shadow = math("LESS_THAN", split(entry.outputs["Shadow"])[0], .3)
    lit_strength = math("SUBTRACT", 1.2, math("MULTIPLY", .2, far))
    shadow_strength = math("ADD", .6, math("MULTIPLY", .4, far))
    strength = math("ADD", lit_strength, math("MULTIPLY", shadow,
                    math("SUBTRACT", shadow_strength, lit_strength)))
    tint = mix(1, straight(entry.outputs[ALBEDO]), (.21, .21, .21, 1.), "SUBTRACT")
    tint = mix(1, tint, (1/.79, 1/.79, 1/.79, 1.), "MULTIPLY", clamp=True)
    tint = mix(math("MULTIPLY", shadow, .5), tint, (0., 0., 0., 1.))
    ink = mix(.5, mix(1, (*COLOR, 1.), pack(strength, strength, strength), "MULTIPLY"), tint)
    edge_color = mix(valid, shift(ink, (1., 1., 0.), *offsets), ink)
    alpha = tree.nodes.new("CompositorNodeSetAlpha")
    alpha.mode = "REPLACE_ALPHA"
    link(edge_color, alpha.inputs["Image"])
    link(amount, alpha.inputs["Alpha"])
    over = tree.nodes.new("CompositorNodeAlphaOver")
    over.use_premultiply = True
    link(entry.outputs["Image"], over.inputs[1])
    link(alpha.outputs[0], over.inputs[2])
    end = tree.nodes.new("NodeGroupOutput")
    link(over.outputs[0], end.inputs["Image"])

    # Lay out the generated graph in dependency order for inspection.
    heights = {}
    for n in tree.nodes:
        upstream = [socket.links[0].from_node.location.x for socket in n.inputs if socket.is_linked]
        x = max(upstream) + 190 if upstream else 0
        n.location = (x, heights.get(x, 0))
        n.hide = n.type not in {"GROUP_INPUT", "GROUP_OUTPUT"}
        heights[x] = n.location.y - (55 if n.hide else 200)

    group = root.nodes.new("CompositorNodeGroup")
    group.node_tree = tree
    group.location = (output.location.x, output.location.y)
    output.location.x += 220
    for name, socket in sources:
        root.links.new(socket, group.inputs[name])
    root.links.new(group.outputs["Image"], image)
