"""Skin and equipment inputs to BLUE PROTOCOL's screen-space outline."""
import re

import numpy as np

from bp_lighting.materials import material_chain, textures
from bp_assets.paths import warn

WEIGHTS = "_BP_BODY_OUTLINE_UV"
CONTROL = "BP Body Outline"
NORMAL = "BP Body View Normal"
ALBEDO = "BP Body Base Color"
FACE = "BP Face Coverage"
LAYER_DEPTH = "BP Body Layer Depth"
SLOTS = {"body", "upper", "lower", "gloves", "shoes", "underwear", "underwear_upper", "hat"}
PARENT = re.compile(r"^Parent = [^']+'/Game/Character/Material/MI_CH_"
                    r"(?:Avatar(?:Skin|CostumeP?|Armor(?:Outer)?|OuterP?|Stockings)"
                    r"|(?P<npc>Enpc(?:Armor(?:Outer)?|CostumeP?)))\.", re.M)

# FOutlineSettings defaults from the installed game, in linear color space.
COLOR = (.04, .02, .022)
WIDTH = 2.0
DEPTH_THRESHOLD = .3
NORMAL_SCALE = 2.0

# EEVEE silhouette reconstruction, tuned against daylight photo mode.
BACKGROUND_RATIO = 1.7
PROFILE_RADIUS = 1.15
PROFILE_COLOR = (.075, .0375, .04125)


def body_weights(blender_uv):
    """Recover game TEXCOORD_1.xy after the Blender glTF importer's V flip."""
    values = np.zeros((len(blender_uv), 3), dtype=np.float32)
    values[:, 0] = blender_uv[:, 0]
    values[:, 1] = 1 - blender_uv[:, 1]
    return values


def accessory_weights(mesh, eligible):
    """Keep UV1 widths on uncovered accessory faces, including sections embedded in MOD hair."""
    from bp_character.ear_outline import ACCESSORY_HULL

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


def bind_layer_depth(mat, camera):
    """Keep equipment coverage separate from native hair and face ink."""
    tree = mat.node_tree
    layer = tree.nodes.new("ShaderNodeCombineXYZ")
    layer.parent = camera.parent
    layer.location = (490, 635)
    tree.links.new(camera.outputs["View Z Depth"], layer.inputs[0])
    if "_acc_" in mat.name.lower() or mat.get("bp_accessory_family") or mat.get("bp_embedded_accessory"):
        layer.inputs[1].default_value = 1.
    return layer.outputs[0]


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
    # The Z pass only records one sample. The AOV follows EEVEE's filtered
    # coverage, including at an edge between two fully opaque materials.
    aov(LAYER_DEPTH, bind_layer_depth(mat, camera), 800, 635)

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
    # Gold trim otherwise lends almost its full brightness to the ink.
    # Change only the AOV donor, preserving both texture and outline width.
    from bp_lighting.toon_lighting import DETAIL
    if DETAIL in nodes and bpy.context.scene.get("bp_creation_daylight", True):
        donor = node("ShaderNodeMixRGB", 230, -920)
        donor.label = "Fabric ink tint"
        donor.inputs[0].default_value = .9
        if mat.get("bp_lace_skirt"):
            # Pale lace uses its own pigment for folds. Keep the regular ink
            # on saturated or dark dyes, including the gold dress variant.
            channels = node("ShaderNodeSeparateColor", -660, -1280)
            link(color, channels.inputs[0])
            floor = channels.outputs[0]
            for i in (1, 2):
                minimum = node("ShaderNodeMath", -660 + i * 185, -1280)
                minimum.operation = "MINIMUM"
                link(floor, minimum.inputs[0])
                link(channels.outputs[i], minimum.inputs[1])
                floor = minimum.outputs[0]
            tint = node("ShaderNodeMapRange", -95, -1280)
            tint.interpolation_type = "SMOOTHSTEP"
            tint.label = "Lace ink · neutral fabric"
            tint.clamp = True
            tint.inputs["From Min"].default_value = .4
            tint.inputs["From Max"].default_value = .8
            tint.inputs["To Min"].default_value = .9
            tint.inputs["To Max"].default_value = 0.
            link(floor, tint.inputs[0])
            link(tint.outputs[0], donor.inputs[0])
        link(color, donor.inputs[1])
        # Reflective ornaments use a warmer ink than matte fabric.
        reflective = mat.get("bp_accessory_family") and any(
            n.label == "Game armor MatCap · SP red" for n in nodes)
        donor.inputs[2].default_value = (.39, .26, .33, 1.) if reflective else (.16, .16, .215, 1.)
        color = donor.outputs[0]
    aov(ALBEDO, color, 480, -920)
    return True


def bind_face_coverage(body, layer):
    """Tag the actual face skin, excluding lashes, nose detail, ears and shells."""
    mesh = body.data
    source = mesh.attributes.get("bp_face_vertex_id")
    weights = mesh.attributes.get(WEIGHTS)
    if source is None or weights is None:
        return
    ids = np.empty(len(mesh.vertices), np.int32)
    source.data.foreach_get("value", ids)
    slots = {i for i, mat in enumerate(mesh.materials)
             if mat and mat.use_nodes and "_skin_" in mat.name.lower()}
    active = {p.material_index for p in mesh.polygons
              if p.material_index in slots and ids[p.vertices[0]] > 0}
    if not active:
        return
    # Z is unused by body UVs. Sharing this attribute keeps the existing
    # outline switch authoritative and avoids another EEVEE vertex input.
    values = np.empty((len(mesh.loops), 3), np.float32)
    weights.data.foreach_get("vector", values.ravel())
    indices = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", indices)
    values[:, 2] = ids[indices] > 0
    weights.data.foreach_set("vector", values.ravel())
    aov = layer.aovs.add()
    aov.name, aov.type = FACE, "COLOR"
    for mat in {mesh.materials[i] for i in active}:
        tree = mat.node_tree
        attr = tree.nodes.new("ShaderNodeAttribute")
        attr.attribute_name = WEIGHTS
        attr.location = (-900, -1250)
        channel = tree.nodes.new("ShaderNodeSeparateXYZ")
        channel.location = (-705, -1250)
        tree.links.new(attr.outputs["Vector"], channel.inputs[0])
        out = tree.nodes.new("ShaderNodeOutputAOV")
        out.aov_name = FACE
        out.location = (-505, -1250)
        tree.links.new(channel.outputs["Z"], out.inputs["Color"])


def composite_body(scene, layer):
    """High-quality post outline using the visible surface's camera-space inputs."""
    import bpy

    layer.use_pass_z = True
    layer.use_pass_shadow = True
    from bp_lighting.blender_nodes import compositor, composite_math, composite_mix, composite_shift, replace_alpha
    from functools import partial
    root, passes, output = compositor(scene, layer)
    image = output.inputs["Image"]
    base = image.links[0].from_socket if image.is_linked else passes.outputs["Image"]

    tree = bpy.data.node_groups.new("BP 身体描边", "CompositorNodeTree")
    sources = [("Image", base), ("Depth", passes.outputs["Depth"]),
               (CONTROL, passes.outputs[CONTROL]), (NORMAL, passes.outputs[NORMAL]),
               (ALBEDO, passes.outputs[ALBEDO]), ("Shadow", passes.outputs["Shadow"])]
    if layer.aovs.get(FACE):
        sources.append((FACE, passes.outputs[FACE]))
    if layer.aovs.get(LAYER_DEPTH):
        sources.append((LAYER_DEPTH, passes.outputs[LAYER_DEPTH]))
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

    math = partial(composite_math, tree)
    mix = partial(composite_mix, tree)
    shift = partial(composite_shift, tree)

    def split(image):
        n = tree.nodes.new("CompositorNodeSeparateColor")
        link(image, n.inputs[0])
        return n.outputs

    def pack(r, g=0, b=0, alpha=1):
        n = tree.nodes.new("CompositorNodeCombineColor")
        for i, value in enumerate((r, g, b, alpha)):
            connect(value, n.inputs[i])
        return n.outputs[0]

    def stage(image):
        # An identity spatial operation splits fused GPU shaders in Blender
        # 4.4. Otherwise the viewport exceeds its texture sampler limit.
        return shift(image, (0., 0., 0.), 0., 0.)

    def stage_values(*values):
        # Keep related scalar results in one texture for the next pass.
        channels = pack(*values)
        return list(split(stage(channels)))[:len(values)]

    def straight(image):
        # EEVEE averages color AOVs with uncovered samples at a silhouette.
        # Decode the values before using them as masks, normals or pigment.
        n = tree.nodes.new("CompositorNodePremulKey")
        if "Type" in n.inputs:
            n.inputs["Type"].default_value = "To Straight"
        else:
            n.mapping = "PREMUL_TO_STRAIGHT"
        link(image, n.inputs[0])
        return n.outputs[0]

    width, priority, keep = list(split(straight(entry.outputs[CONTROL])))[:3]
    valid = math("GREATER_THAN", width, 0)
    depth = math("DIVIDE", 1, entry.outputs["Depth"])
    coverage = math("MULTIPLY", valid, split(entry.outputs[CONTROL])[3])
    layers = entry.outputs.get(LAYER_DEPTH)
    ornament = split(layers)[1] if layers is not None else 0
    neighbors = pack(width, priority, depth, ornament)
    fields = pack(width, priority, math("MULTIPLY", valid, depth), coverage)

    # A pixel outside the mesh borrows the width of eligible neighbours.
    # Reversed depth increases towards the camera, so a nearer object occludes
    # clothing behind it even if that object has no body-outline material.
    radii, count, nearest, direction = 0, 0, depth, (0., 0., 0., 1.)
    exterior_priority, exterior_depth = 0, 0
    front = back = depth
    for x, y in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        sample = split(shift(neighbors, (1., 1., 0.), x * WIDTH, y * WIDTH))
        w, p, z = list(sample)[:3]
        if layers is not None:
            ornament = math("MAXIMUM", ornament, sample[3])
        front = math("MAXIMUM", front, z)
        back = math("MINIMUM", back, z)
        z = math("MULTIPLY", math("GREATER_THAN", w, 0), z)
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

    # At an overlap the foreground owns the stroke, even where it expands
    # onto the back layer. Probe out to the 2x slider limit. A disabled
    # foreground still occludes the clothing behind it.
    if layers is not None:
        def ramp(value, start, span):
            fac = math("DIVIDE", math("SUBTRACT", value, start), span)
            fac.node.use_clamp = True
            return fac

        metric = split(straight(layers))[0]
        probes = pack(width, metric)
        reach = WIDTH * 2
        closest = furthest = metric
        donor = pack(width, .5, .5)
        for x, y in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            probe = split(shift(probes, (1., 1., 0.), x * reach, y * reach))
            distance = probe[1]
            nearer = math("LESS_THAN", distance, closest)
            donor = mix(nearer, donor, pack(probe[0], float(x > 0), float(y > 0)))
            closest = math("MINIMUM", closest, distance)
            furthest = math("MAXIMUM", furthest, distance)
        donor_width, dx, dy = list(split(stage(donor)))[:3]
        # Reject missing AOVs (including hair and open background). Fade in
        # over a few centimetres, leaving shallow fabric folds to the DI.
        gap = math("SUBTRACT", furthest, closest)
        overlap = math("MULTIPLY", math("GREATER_THAN", closest, 0), ramp(gap, .021, .032))
        overlap, metric, gap = stage_values(overlap, metric, gap)
        donor_radius = math("MULTIPLY", WIDTH, donor_width)
        radius = math("ADD", radius, math("MULTIPLY", overlap,
                      math("SUBTRACT", donor_radius, radius)))
        near_sample = metric

    neg = math("MULTIPLY", -1, radius)
    ref_prio = borrow(priority, exterior_priority)
    ref_depth = borrow(depth, exterior_depth)

    ref_prio, ref_depth, depth, coverage = stage_values(ref_prio, ref_depth, depth, coverage)
    front, back, valid, keep = stage_values(front, back, valid, keep)

    # Keep only priority increases and foreground depth discontinuities.
    # Diagonals of the game's eight-tap Sobel filter lie on the same circle.
    spread = coverage
    priority_taps, depth_taps = {}, {}
    for y in (-1, 0, 1):
        for x in (-1, 0, 1):
            if x == y == 0:
                continue
            step = .71 if x and y else 1.
            tap = ((abs(x)*step, abs(y)*step, 0.), neg if x < 0 else radius, neg if y < 0 else radius)
            sample = split(shift(fields, *tap))
            if layers is not None:
                other = split(straight(shift(layers, *tap)))[0]
                # Skip unmarked geometry between the centre and the probe.
                missing = math("LESS_THAN", other, .00001)
                other = math("ADD", other, math("MULTIPLY", missing, metric))
                near_sample = math("MINIMUM", near_sample, other)
            w, p, z = list(sample)[:3]
            spread = math("MAXIMUM", spread, sample[3])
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

    depth_edge, spread, color_keep = stage_values(depth_edge, spread, color_keep)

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
    continuity, = stage_values(continuity)
    inside_ink = math("SUBTRACT", 1, math("MULTIPLY", keep, math("MULTIPLY", continuity, color_keep)))
    # Z is a single sample. At silhouettes it can jump by a whole pixel
    # while EEVEE's color and AOV coverage move by a fraction of a pixel.
    # Use Z only to distinguish distant background from nearby surfaces.
    silhouette = math("GREATER_THAN", front, math("MULTIPLY", BACKGROUND_RATIO, back))
    background = math("GREATER_THAN", front, math("MULTIPLY", BACKGROUND_RATIO, depth))

    def rim(center, expanded, compensation):
        # The base image already contains part of the background. Compensate
        # for it when overlaying the uncovered part of the expanded mask.
        alpha = math("DIVIDE", math("SUBTRACT", expanded, center),
                     math("SUBTRACT", 1, math("MULTIPLY", compensation, center)))
        # A neighboring background sample does not authorize drawing onto
        # a closer occluder (hair, native hull, or another object).
        partial = math("MULTIPLY", silhouette, math("GREATER_THAN", center, 0))
        return math("MULTIPLY", math("MAXIMUM", background, partial), alpha)

    outer = rim(coverage, spread, .98)
    interior = math("MULTIPLY", math("SUBTRACT", 1, silhouette), depth_edge)
    paint = math("SUBTRACT", valid, math("MULTIPLY", silhouette, math("SUBTRACT", valid, coverage)))
    amount = math("MAXIMUM", math("MULTIPLY", paint, inside_ink), math("MAXIMUM", outer, interior))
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
    if layers is not None:
        # Hair and face have no body coverage. At a feather crossing hair
        # the distant-background test fails even with a clear depth step.
        # Use the visible accessory's mask and compensate for partial pixels.
        delta_z = math("SUBTRACT", entry.outputs["Depth"], math("DIVIDE", 1., nearest))
        # At a mixed pixel Z may be the hair sample. Compare filtered
        # equipment depth to the far neighbour instead of that one sample.
        partial_z = math("SUBTRACT", math("DIVIDE", 1., back), metric)
        gap_z = math("ADD", delta_z, math("MULTIPLY", valid, math("SUBTRACT", partial_z, delta_z)))
        in_front = ramp(gap_z, .005, .006)
        uncovered = math("SUBTRACT", 1., split(entry.outputs[CONTROL])[3])
        visible = math("MULTIPLY", ornament, math("SUBTRACT", 1., silhouette))
        border = math("MINIMUM", spread, math("MULTIPLY", 1.45, uncovered))
        border = math("MULTIPLY", border, math("MULTIPLY", visible, in_front))
        hidden = math("MULTIPLY", visible, math("SUBTRACT", 1., in_front))
        hidden = math("MULTIPLY", hidden, math("GREATER_THAN", uncovered, .001))
        amount = math("MAXIMUM", math("MULTIPLY", amount, math("SUBTRACT", 1., hidden)), border)
        edge_color = mix(border, edge_color, (.29, .29, .29, 1.), "MULTIPLY")

        # Equal-priority layers can fall below the Sobel threshold. Use
        # the fraction of the depth step crossed by the tap as coverage.
        # Only supplement weak edges. Preserve authored creases and tint
        # from the foreground, even across a change of background material.
        near_sample, = stage_values(near_sample)
        fraction = math("DIVIDE", math("SUBTRACT", metric, near_sample), gap)
        # A plane with constant slope spans at least twice the probe
        # reach along its gradient. Only ink steeper local transitions.
        slope = math("MULTIPLY", radius, .5 / reach)
        line = ramp(fraction, math("MAXIMUM", .14, math("ADD", slope, .02)), .52)
        enabled = math("GREATER_THAN", donor_width, .002)
        line = math("MULTIPLY", line, enabled)
        painted = math("MULTIPLY", valid, math("SUBTRACT", 1, keep))
        retained = math("MAXIMUM", painted, math("MULTIPLY", amount, enabled))
        target = math("MAXIMUM", retained, line)
        amount = math("ADD", amount, math("MULTIPLY", overlap, math("SUBTRACT", target, amount)))
        delta = [math("MULTIPLY", reach, math("SUBTRACT", math("MULTIPLY", 2, d), 1))
                 for d in (dx, dy)]
        pigment = shift(ink, (1., 1., 0.), *delta)
        pigment = mix(1., pigment, (.43, .43, .43, 1.), "MULTIPLY")
        blend = math("MULTIPLY", overlap, ramp(line, 0., .45))
        edge_color = mix(blend, edge_color, pigment)
    # Unlit albedo can be brighter than the shaded garment. Keep the
    # original interior ink but give the outer stroke a darker pigment.
    edge_color = mix(silhouette, edge_color, (.24, .24, .24, 1.), "MULTIPLY")
    amount, silhouette, background = stage_values(amount, silhouette, background)
    edge_color = stage(edge_color)
    face = entry.outputs.get(FACE)
    if face is not None:
        # The painted jaw shell ends below the nose. Only complete the
        # exposed profile, never trace the boundaries of eyes or bangs.
        center_face = face_spread = split(face)[0]
        for x, y in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            neighbor = split(shift(face, (1., 1., 0.), PROFILE_RADIUS * x, PROFILE_RADIUS * y))[0]
            face_spread = math("MAXIMUM", face_spread, neighbor)
        profile, = stage_values(rim(center_face, face_spread, .9))
        edge_color = mix(math("GREATER_THAN", profile, amount), edge_color, (*PROFILE_COLOR, 1.))
        amount = math("MAXIMUM", amount, profile)
    foreground = replace_alpha(tree, edge_color, amount)
    over = tree.nodes.new("CompositorNodeAlphaOver")
    if "Straight Alpha" in over.inputs:
        over.inputs["Straight Alpha"].default_value = True
    else:
        over.use_premultiply = True
    # Blender 4.5 has the new alpha switch but two legacy Image sockets.
    if "Background" in over.inputs:
        link(entry.outputs["Image"], over.inputs["Background"])
        link(foreground, over.inputs["Foreground"])
    else:
        link(entry.outputs["Image"], over.inputs[1])
        link(foreground, over.inputs[2])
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
