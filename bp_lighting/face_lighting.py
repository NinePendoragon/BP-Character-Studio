"""Skin shading normals independently of moving triangles and split body parts."""
from collections import defaultdict

import numpy as np

NORMAL = "bp_face_normal"
INDEX = "bp_face_normal_index"
MODIFIER = "表情光照"


def _skin_vectors(body, vertices, normals, armature):
    """Skin two points per normal with the same weights. Subtraction cancels translation."""
    import bpy

    data = bpy.data.meshes.new("BP 面部法线")
    # Only the difference matters. A unit baseline keeps precision on small faces.
    points = np.zeros((2 * len(vertices), 3), dtype=np.float32)
    points[1::2] = normals
    data.from_pydata(points.tolist(), [], [])
    obj = bpy.data.objects.new(data.name, data)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = body.parent
    obj.matrix_parent_inverse = body.matrix_parent_inverse.copy()
    obj.matrix_basis = body.matrix_basis.copy()
    obj.hide_render = True
    obj.hide_set(True)
    obj.hide_select = True
    weights = defaultdict(list)
    for i, vertex in enumerate(vertices):
        for g in body.data.vertices[int(vertex)].groups:
            if g.weight > 0:
                weights[g.group, g.weight].extend((2 * i, 2 * i + 1))
    groups = {}
    for (group, weight), pair in weights.items():
        name = body.vertex_groups[group].name
        if name in armature.data.bones:
            if name not in groups:
                groups[name] = obj.vertex_groups.new(name=name)
            groups[name].add(pair, weight, 'REPLACE')
    obj.modifiers.new("蒙皮", 'ARMATURE').object = armature
    return obj


def _transfer(body, source):
    import bpy

    tree = bpy.data.node_groups.new("BP 表情光照", "GeometryNodeTree")
    tree.is_modifier = True
    for direction in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(name="Geometry", in_out=direction, socket_type="NodeSocketGeometry")
    link = tree.links.new
    def node(kind, x, y):
        n = tree.nodes.new(kind)
        n.location = (x, y)
        return n

    obj = node("GeometryNodeObjectInfo", -720, -200)
    obj.inputs["Object"].default_value = source
    pos = node("GeometryNodeInputPosition", -500, -390)
    idx = node("GeometryNodeInputNamedAttribute", -720, -550)
    idx.data_type = 'INT'
    idx.inputs["Name"].default_value = INDEX
    inc = node("ShaderNodeMath", -500, -550)
    inc.operation = 'ADD'
    inc.inputs[1].default_value = 1
    link(idx.outputs["Attribute"], inc.inputs[0])
    delta = node("ShaderNodeVectorMath", -40, -270)
    delta.operation = 'SUBTRACT'
    for i, index in enumerate((inc.outputs[0], idx.outputs["Attribute"])):
        sample = node("GeometryNodeSampleIndex", -260, -160 - 320 * i)
        sample.data_type = 'FLOAT_VECTOR'
        sample.domain = 'POINT'
        sample.clamp = False
        link(obj.outputs["Geometry"], sample.inputs["Geometry"])
        link(pos.outputs[0], sample.inputs["Value"])
        link(index, sample.inputs["Index"])
        link(sample.outputs["Value"], delta.inputs[i])
    unit = node("ShaderNodeVectorMath", 150, -280)
    unit.operation = 'NORMALIZE'
    link(delta.outputs[0], unit.inputs[0])
    store = node("GeometryNodeStoreNamedAttribute", 370, 0)
    store.data_type = 'FLOAT_VECTOR'
    store.domain = 'POINT'
    store.inputs["Name"].default_value = NORMAL
    link(unit.outputs[0], store.inputs["Value"])
    link(node("NodeGroupInput", 140, 0).outputs["Geometry"], store.inputs["Geometry"])
    link(store.outputs["Geometry"], node("NodeGroupOutput", 600, 0).inputs["Geometry"])
    body.modifiers.new(MODIFIER, "NODES").node_group = tree


def _use_normal(tree):
    # A zero attribute (e.g. after disabling the modifier) uses ordinary shading.
    destinations = [l.to_socket for n in tree.nodes if n.type == 'NEW_GEOMETRY'
                    for l in n.outputs["Normal"].links]
    destinations.extend(n.inputs["Normal"] for n in tree.nodes
                        if n.type in ('BSDF_DIFFUSE', 'BSDF_PRINCIPLED') and not n.inputs["Normal"].is_linked)
    if not destinations:
        return
    link = tree.links.new
    def node(kind, x, y):
        n = tree.nodes.new(kind)
        n.location = (x, y)
        return n

    attr = node("ShaderNodeAttribute", -1650, -900)
    attr.attribute_name = NORMAL
    length = node("ShaderNodeVectorMath", -1430, -800)
    length.operation = 'LENGTH'
    link(attr.outputs["Vector"], length.inputs[0])
    world = node("ShaderNodeVectorTransform", -1430, -1010)
    world.vector_type = 'NORMAL'
    world.convert_from, world.convert_to = 'OBJECT', 'WORLD'
    link(attr.outputs["Vector"], world.inputs[0])
    mix = node("ShaderNodeMix", -1000, -850)
    mix.data_type = 'VECTOR'
    link(length.outputs['Value'], mix.inputs[0])
    link(node("ShaderNodeNewGeometry", -1220, -800).outputs["Normal"], mix.inputs[4])
    link(world.outputs[0], mix.inputs[5])
    for socket in destinations:
        link(mix.outputs[1], socket)


def _jaw_transition(tree):
    """Ease the light boundary where the normal turns sharply below the chin."""
    band = next((n for n in tree.nodes if n.label == "Skin Light"), None)
    if band is None:
        return
    # The existing negative Y mask follows the skinned jaw in bind space.
    # Zero (ordinary skin) and positive values (nose) retain the native ramp.
    region = tree.nodes.new("ShaderNodeAttribute")
    region.attribute_name = "bp_face_regions"
    split = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(region.outputs["Vector"], split.inputs[0])
    width = tree.nodes.new("ShaderNodeMapRange")
    width.label = "Jaw light transition"
    width.interpolation_type = "SMOOTHSTEP"
    width.clamp = True
    width.inputs["From Min"].default_value = -.68
    width.inputs["From Max"].default_value = 0.
    width.inputs["To Min"].default_value = .36
    width.inputs["To Max"].default_value = band.inputs["From Max"].default_value
    tree.links.new(split.outputs["Y"], width.inputs["Value"])
    # Keep the zero crossing of the original vertex-red light test.
    negative = tree.nodes.new("ShaderNodeMath")
    negative.operation = "MULTIPLY"
    negative.inputs[1].default_value = -1.
    tree.links.new(width.outputs[0], negative.inputs[0])
    tree.links.new(negative.outputs[0], band.inputs["From Min"])
    tree.links.new(width.outputs[0], band.inputs["From Max"])


def _bind_normals(mesh, ids, vertices, loops):
    import bpy
    import base64
    import zlib
    from vrc.native_face import FaceSurface, face_mapping

    # Read the original neutral directions before Blender's split-normal encoding.
    native = bpy.context.scene.get("bp_native_face_skin")
    if native:
        text = bpy.data.texts[native].as_string()
        surface = FaceSurface(zlib.decompress(base64.b85decode(text)))
        positions = np.empty((len(ids), 3), np.float32)
        mesh.vertices.foreach_get("co", positions.ravel())
        _, _, axes = face_mapping(ids, positions, surface.neutral, surface.outlines)
        return surface.posed_normals({}, axes)[ids[vertices] - 1]
    # Disposable fitting-room previews omit the embedded game mesh.
    normals = np.empty((len(mesh.loops), 3), np.float32)
    mesh.corner_normals.foreach_get("vector", normals.ravel())
    return normals[loops]


def _ear_backs(polygons, ear, positions, side):
    """Classify whole ear islands, keeping the inner folds on the pinna."""
    adjacent = defaultdict(set)
    triangles = []
    for poly in polygons:
        vertices = poly.vertices
        if ear[vertices[0]] and all(ear[i] for i in vertices):
            for i in vertices:
                adjacent[i].update(vertices)
            triangles.extend((vertices[0], vertices[i-1], vertices[i])
                             for i in range(2, len(vertices)))
    rear = np.zeros(len(ear), dtype=bool)
    if not triangles:
        return rear
    # Blender 5 can return the imported stylized normals on mesh.vertices.
    # Classify the back using the physical winding of the ear surface.
    triangles = np.asarray(triangles)
    a, b, c = positions[triangles.T]
    area = np.cross(b - a, c - a)
    normals = np.zeros_like(positions)
    for corners in triangles.T:
        np.add.at(normals, corners, area)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    np.divide(normals, lengths, out=normals, where=lengths > 0)

    while adjacent:
        start = next(iter(adjacent))
        pending, island = [start], {start}
        while pending:
            for i in adjacent.pop(pending.pop()):
                if i not in island:
                    pending.append(i)
                    island.add(i)
        ids = list(island)
        # The ear backs face rearward and slightly towards the skull.
        if np.mean(normals[ids, 1] - .45 * side[ids] * normals[ids, 0]) > .24:
            rear[ids] = True
    return rear


def _nape_field(points, ear, face, width):
    """Signed distance in face widths from the sloping shadow under the ear."""
    center = .5 * (points[face, 0].min() + points[face, 0].max())
    x = (points[:, 0] - center) / width
    if not (np.any(x[ear] < -.25) and np.any(x[ear] > .25)):
        return None
    y = (points[:, 1] - points[ear, 1].min()) / width
    z = (points[:, 2] - points[ear, 2].min()) / width
    # Start at the ear root, then taper towards the front of the neck.
    # Limit the plane before it reaches the chin, cheeks and upper scalp.
    slope = .299 + .45*np.minimum(z, 0) - np.abs(x) + .51*np.minimum(y + .08, 0)
    under = np.minimum(np.minimum(slope, y + .35), .09 - z)
    rear = np.minimum(y + .009, .36 - z)
    return under, rear, np.sign(x)


def _ear_light_normals(points, normals, ear, width, shadow):
    """Keep the light direction continuous between the ear root and jaw."""
    def fade(t):
        t = np.clip(t, 0., 1.)
        return t*t*(3. - 2.*t)

    x = (points[:, 0] - (points[:, 0].min() + points[:, 0].max()) * .5) / width
    y = (points[:, 1] - ear[:, 1].min()) / width
    z = (points[:, 2] - ear[:, 2].min()) / width
    # The imported directions turn through a second terminator where the
    # upper jaw joins the pinna. Follow the nape slope only in that strip.
    weight = (.9 * fade((.055 - z) / .085) * fade((y + .32) / .12)
              * fade((np.abs(x) - .095) / .09) * fade(shadow / .25))
    active = weight > 0
    tilt = -.60 * np.clip((shadow[active] - .22) / .32, 0., 1.)
    forward = np.full_like(tilt, -.12)
    side = np.sign(x[active]) * np.sqrt(1. - tilt*tilt - forward*forward)
    target = np.column_stack((side, forward, tilt))
    mixed = normals[active] + weight[active, None] * (target - normals[active])
    normals[active] = mixed / np.maximum(np.linalg.norm(mixed, axis=1, keepdims=True), 1e-8)
    return active


def _shape_nape(mesh, positions, face, head_skin, width, values, normals):
    """Keep a continuous shadow from the hairline to the collar in bind space."""
    from bp_character.ear_outline import EAR_REGION

    region = mesh.attributes.get(EAR_REGION)
    if not region or region.domain != 'POINT' or region.data_type != 'FLOAT_VECTOR':
        return False
    channels = np.empty_like(positions)
    region.data.foreach_get("vector", channels.ravel())
    head = np.zeros(len(positions), dtype=bool)
    head[list(head_skin)] = True
    ear = head & (channels[:, 2] > .5)
    field = _nape_field(positions, ear, face, width)
    if field is None:
        return False
    under, rear, side = field
    backs = _ear_backs(mesh.polygons, ear, positions, side)
    if not backs.any() or not (ear & ~backs).any():
        return False
    # Avoid tracing the triangle spacing of the collar with a nearest-point
    # mask. Interpolate the plane first, then narrow it at the shading point.
    head[face] = False
    under[head] = np.maximum(under[head], rear[head])
    head[face] = True
    weights = np.clip(.5 + 3 * under[head], 0., 1.)
    # Both copies of the neck seam must stay fully on the shadow side.
    values[head] = np.where(values[head] >= .999, np.maximum(weights, .52), weights)
    values[ear] = backs[ear]
    # X still controls outlines. Only the front of the ear receives the
    # recessed fold tint in Y. Retain Z as the original full ear mask.
    channels[backs, 1] = 0.
    region.data.foreach_set("vector", channels.ravel())
    if normals is not None:
        changed = _ear_light_normals(positions[face], normals, positions[ear], width, values[face])
        if changed.any():
            # The export rig evaluates the same skinned vectors in neutral pose.
            mask = np.zeros(len(positions), dtype=bool)
            mask[face[changed]] = True
            attr = mesh.attributes.new("bp_ear_light", 'BOOLEAN', 'POINT')
            attr.data.foreach_set("value", mask)
    return True


def _neck_shadow(mesh, face, normals=None):
    """Fade the jaw's occlusion into upper-body skin in the joined rest mesh."""
    from mathutils.kdtree import KDTree

    skin = {i: mat.name.lower() for i, mat in enumerate(mesh.materials)
            if mat and mat.use_nodes and "_skin_" in mat.name.lower()
            and mat.node_tree.nodes.get("BP creation daylight")}
    upper = {i for i, name in skin.items() if "_bdu_" in name}
    head = {i for i, name in skin.items() if "_fac_" in name}
    slots = upper | head
    regions = {i: set() for i in slots}
    for poly in mesh.polygons:
        if poly.material_index in regions:
            regions[poly.material_index].update(poly.vertices)
    neck = set().union(*(regions[i] for i in upper))
    if not neck or not len(face):
        return
    positions = np.empty((len(mesh.vertices), 3), np.float32)
    mesh.vertices.foreach_get("co", positions.ravel())
    width = float(np.ptp(positions[face, 0]))
    if width < 1e-6:
        return

    def surface(indices):
        tree = KDTree(len(indices))
        for i in indices:
            tree.insert(positions[i], int(i))
        tree.balance()
        return tree

    def falloff(distance, start, end):
        t = min(1., max(0., (distance / width - start) / (end - start)))
        return 1. - t*t*(3. - 2.*t)

    # Head and upper-body vertices are split at the UV seam under the ear.
    # Carry the same occlusion across both copies, tapering over a shorter
    # distance on the jaw than down the neck. Preserve split UVs and normals.
    head_skin = set().union(*(regions[i] for i in head))
    skull = surface(head_skin.union(face))
    collar = surface(neck)
    values = np.zeros(len(positions), np.float32)
    affected = set()
    for slot, vertices in regions.items():
        for i in vertices:
            distance = skull.find(positions[i])[2] if slot in upper else collar.find(positions[i])[2]
            values[i] = (falloff(distance, .15, .34) if slot in upper
                         else falloff(distance, .015, .115))
            if values[i] > 0:
                affected.add(slot)
    shaped = _shape_nape(mesh, positions, face, head_skin, width, values, normals)
    if shaped:
        affected.update(i for i in head if any(values[j] > 0 for j in regions[i]))
    if not affected:
        return
    attr = mesh.attributes.new("bp_jaw_shadow", 'FLOAT', 'POINT')
    attr.data.foreach_set("value", values)
    for slot in affected:
        tree = mesh.materials[slot].node_tree
        palette = tree.nodes.get("BP lit and shadow palettes")
        if not palette or not palette.inputs[0].is_linked:
            continue
        light = palette.inputs[0].links[0].from_socket
        jaw = tree.nodes.new("ShaderNodeAttribute")
        jaw.attribute_name, jaw.location = attr.name, (-910, -810)
        visible = tree.nodes.new("ShaderNodeMath")
        visible.name = "BP jaw visibility"
        visible.operation, visible.location = 'SUBTRACT', (-670, -810)
        visible.inputs[0].default_value = 1.
        amount = jaw.outputs["Fac"]
        if shaped:
            # Bake this same transition into the Unity shadow atlas alpha.
            band = tree.nodes.new("ShaderNodeMapRange")
            band.label = "Nape shadow"
            band.interpolation_type = "SMOOTHSTEP"
            band.location = (-705, -1040)
            limits = (.818, .872) if slot in upper else (.491, .509)
            band.inputs["From Min"].default_value, band.inputs["From Max"].default_value = limits
            tree.links.new(amount, band.inputs[0])
            amount = band.outputs[0]
        tree.links.new(amount, visible.inputs[1])
        gate = tree.nodes.new("ShaderNodeMath")
        gate.operation, gate.location = 'MULTIPLY', (-450, -810)
        gate.label = "Under jaw"
        tree.links.new(visible.outputs[0], gate.inputs[0])
        tree.links.new(light, gate.inputs[1])
        tree.links.new(gate.outputs[0], palette.inputs[0])
        tree.links.new(gate.outputs[0], tree.nodes["BP creation daylight"].inputs["Light"])


def _jaw_profile(positions, jaw, face):
    """Interpolate depth above the lower outline before shading the pixel."""
    line = positions[jaw]
    span = float(np.ptp(line[:, 0]))
    if span < 1e-6:
        return np.zeros(len(face), dtype=np.float32)
    # Supporting lines of the lower convex envelope in the frontal plane.
    # Unlike nearest-vertex distance, the result is continuous across gaps
    # between contour samples and independent of the rear layer of the hull.
    angles = np.linspace(-1.25, 1.25, 65)
    axes = np.stack((np.sin(angles), np.cos(angles)))
    origin = line[:, (0, 2)].min(axis=0)
    contour = (line[:, (0, 2)] - origin) / span
    points = (positions[face][:, (0, 2)] - origin) / span
    limits = (contour @ axes).min(axis=0)
    depth = (points @ axes - limits).min(axis=1)
    # The outside of the hull may run all the way up the cheeks. End
    # this gradient below the cheekbones, regardless of the outline's span.
    depth = np.maximum(depth, points[:, 1] - .10)
    return np.clip(1. - depth / .122, 0., 1.)


def _jaw_falloff(positions, jaw, face):
    """Soft shading over the lower face, scaled to the native jaw width."""
    from mathutils.kdtree import KDTree

    line = positions[jaw]
    span = float(np.ptp(line[:, 0]))
    if span < 1e-6:
        return np.zeros(len(face), dtype=np.float32)
    tree = KDTree(len(line))
    for i, point in enumerate(line):
        tree.insert(point, i)
    tree.balance()
    distance = np.array([tree.find(point)[2] for point in positions[face]])
    t = np.minimum(distance / (.06 * span), 1.)
    weight = (1 - t*t)**2
    # Some line meshes extend over the cheeks as far as the ears. Limit
    # the falloff to the lower envelope of the front and side profiles.
    # Work in bind space so neither head motion nor the camera moves it.
    for i in np.flatnonzero(weight):
        delta = positions[face[i]] - line
        front = delta[:, 2] - 1.35 * np.abs(delta[:, 0])
        side = delta[:, 2] - 1.6 * np.abs(delta[:, 1])
        height = max(front.max(), side.max()) / span
        fade = min(1., max(0., (height - .014) / .076))
        weight[i] *= 1 - fade*fade*(3 - 2*fade)
    return weight


def _face_incidence(tree, dot):
    """Wrap high key lights around the face without lifting an already upturned normal."""
    new, link = tree.nodes.new, tree.links.new
    normal, key = (socket.links[0].from_socket for socket in dot.inputs[:2])
    up = new("ShaderNodeSeparateXYZ")
    link(normal, up.inputs[0])
    wrap = new("ShaderNodeMapRange")
    wrap.label = "Face sky fill"
    wrap.clamp = True
    wrap.inputs["From Max"].default_value = 1/3
    wrap.inputs["To Min"].default_value = .14
    wrap.inputs["To Max"].default_value = 0.
    link(up.outputs["Z"], wrap.inputs[0])
    # Keep the wrap flat below the horizon. A second ramp on downward
    # normals can overpower the key and reopen a lit island under the chin.
    elevation = new("ShaderNodeSeparateXYZ")
    link(key, elevation.inputs[0])
    gain = new("ShaderNodeMapRange")
    gain.label = "High sun"
    gain.interpolation_type = "SMOOTHSTEP"
    gain.inputs["From Min"].default_value = .25
    gain.inputs["From Max"].default_value = .75
    link(elevation.outputs["Z"], gain.inputs[0])
    result = new("ShaderNodeMath")
    result.operation = "MULTIPLY_ADD"
    link(wrap.outputs[0], result.inputs[0])
    link(gain.outputs[0], result.inputs[1])
    link(dot.outputs["Value"], result.inputs[2])
    return result.outputs[0]


def _face_ink(mesh, face, skin, *, room_preview=False):
    """Drive native jaw and lip ink with a skinned forward vector, not inverted hull normals."""
    import bpy
    from bp_lighting.toon_lighting import KEY_GROUP

    patches = mesh.attributes.get("bp_face_regions")
    if not patches:
        return np.empty(0, dtype=np.int32)
    regions = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    patches.data.foreach_get("vector", regions.ravel())
    jaw = np.flatnonzero(regions[:, 2] == -1)
    if len(jaw):
        positions = np.empty_like(regions)
        mesh.vertices.foreach_get("co", positions.ravel())
        plain = face[~np.any(regions[face], axis=1)]
        # Keep the existing atlas coverage for exported models.
        profile = _jaw_profile if room_preview else _jaw_falloff
        regions[plain, 1] = -profile(positions, jaw, plain)
        patches.data.foreach_set("vector", regions.ravel())
    vertices = np.flatnonzero(regions[:, 2] < 0)
    if not len(vertices):
        return vertices
    slots = {p.material_index for p in mesh.polygons if regions[p.vertices[0], 2] < 0}
    for i in slots:
        mat = mesh.materials[i]
        if not mat or not mat.name.startswith("BP outline "):
            continue
        tree = mat.node_tree
        emission = next((n for n in tree.nodes if n.type == 'EMISSION'), None)
        if not emission:
            continue
        new, link = tree.nodes.new, tree.links.new
        region = new("ShaderNodeAttribute")
        region.attribute_name = "bp_face_regions"
        split = new("ShaderNodeSeparateXYZ")
        link(region.outputs["Vector"], split.inputs[0])
        normal = new("ShaderNodeAttribute")
        normal.attribute_name = NORMAL
        world = new("ShaderNodeVectorTransform")
        world.vector_type = "NORMAL"
        world.convert_from, world.convert_to = "OBJECT", "WORLD"
        link(normal.outputs["Vector"], world.inputs[0])
        light = new("ShaderNodeGroup")
        light.node_tree = bpy.data.node_groups[KEY_GROUP]
        dot = new("ShaderNodeVectorMath")
        dot.operation = "DOT_PRODUCT"
        link(world.outputs[0], dot.inputs[0])
        link(light.outputs["Direction"], dot.inputs[1])
        shade = new("ShaderNodeMapRange")
        shade.interpolation_type = "SMOOTHSTEP"
        shade.inputs["From Min"].default_value = -.19
        shade.inputs["From Max"].default_value = .18
        link(_face_incidence(tree, dot), shade.inputs[0])
        mouth = new("ShaderNodeMath")
        mouth.operation = "LESS_THAN"
        link(split.outputs["Z"], mouth.inputs[0])
        mouth.inputs[1].default_value = -1.5
        strength = new("ShaderNodeMix")
        strength.label = "Face ink · reflected light"
        strength.data_type = "FLOAT"
        link(mouth.outputs[0], strength.inputs[0])
        # Mouth and dental outlines share one inverted hull. A cheek-strength
        # reflection washes the tooth edges into the tongue on open mouths.
        for index, limits in enumerate(((.012, .085), (.0, .012)), 2):
            ramp = new("ShaderNodeMapRange")
            link(shade.outputs[0], ramp.inputs[0])
            ramp.inputs["To Min"].default_value, ramp.inputs["To Max"].default_value = limits
            link(ramp.outputs[0], strength.inputs[index])
        color = new("ShaderNodeMixRGB")
        color.label = "Face ink · skin tint"
        color.inputs[1].default_value = emission.inputs[0].default_value
        color.inputs[2].default_value = (*[c*f for c, f in zip(skin, (1., .83, .78))], 1.)
        link(strength.outputs[0], color.inputs[0])
        link(color.outputs[0], emission.inputs[0])
    return vertices


def _body_normals(mesh, slots):
    """Keep skin shading independent of the triangles on either side of a part cut."""
    loops = np.array([j for p in mesh.polygons if p.material_index in slots for j in p.loop_indices],
                     dtype=np.int32)
    ids = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", ids)
    normals = np.empty((len(mesh.loops), 3), np.float32)
    mesh.corner_normals.foreach_get("vector", normals.ravel())
    vertices, first, inverse = np.unique(ids[loops], return_index=True, return_inverse=True)
    vectors = normals[loops[first]]
    # Retain split normals where the same vertex has a deliberate hard edge.
    keep = np.ones(len(vertices), bool)
    keep[inverse[np.einsum("ij,ij->i", vectors[inverse], normals[loops]) < .9999]] = False
    # Keep authored gradients, including short concave edges. Only matched
    # open seams share a sample, independent of camera direction and pose.
    return vertices[keep], vectors[keep]


def install(body, *, room_preview=False):
    """Use skinned directions only on skin. Clothing and hair keep geometry normals."""
    from bp_lighting.toon_lighting import KEY_GROUP
    mesh = body.data
    if mesh.attributes.get(INDEX):
        return
    slots = {i for i, mat in enumerate(mesh.materials) if mat and mat.use_nodes
             and "_skin_" in mat.name.lower() and mat.node_tree.nodes.get("BP creation daylight")}
    armature = next((m.object for m in body.modifiers if m.type == 'ARMATURE'), None)
    if not slots or not armature:
        return
    ids = np.zeros(len(mesh.vertices), np.int32)
    if attr := mesh.attributes.get("bp_face_vertex_id"):
        attr.data.foreach_get("value", ids)
    # Only facial skin needs the native pre-expression directions. All other
    # skin uses the same bind-space rule regardless of outfit or body region.
    face_slots = {p.material_index for p in mesh.polygons if p.material_index in slots and ids[p.vertices[0]]}
    vertices = np.empty(0, np.int32)
    normals = np.empty((0, 3), np.float32)
    if face_slots:
        loops = np.array([j for p in mesh.polygons if p.material_index in face_slots for j in p.loop_indices])
        indices = np.empty(len(mesh.loops), np.int32)
        mesh.loops.foreach_get("vertex_index", indices)
        vertices, first = np.unique(indices[loops], return_index=True)
        valid = ids[vertices] > 0
        vertices = vertices[valid]
        normals = _bind_normals(mesh, ids, vertices, loops[first[valid]])
        _neck_shadow(mesh, vertices, normals)
        skin = mesh.materials[min(face_slots)].diffuse_color
        ink = _face_ink(mesh, vertices, skin, room_preview=room_preview)
        if len(ink):
            vertices = np.concatenate((vertices, ink))
            normals = np.vstack((normals, np.tile((0., -1., 0.), (len(ink), 1))))
    if body_slots := slots - face_slots:
        skin_vertices, skin_normals = _body_normals(mesh, body_slots)
        vertices = np.concatenate((vertices, skin_vertices))
        normals = np.vstack((normals, skin_normals))
    if not len(vertices):
        return
    source = _skin_vectors(body, vertices, normals, armature)
    lookup = np.full(len(ids), -2, np.int32)
    lookup[vertices] = np.arange(len(vertices), dtype=np.int32) * 2
    from bp_fitting.skin_boundaries import share_shading
    share_shading(mesh, lookup)
    mesh.attributes.new(INDEX, 'INT', 'POINT').data.foreach_set("value", lookup)
    _transfer(body, source)
    copies = {}
    for mat in {mesh.materials[i] for i in slots}:
        tree = mat.node_tree
        for n in tree.nodes:
            if n.type != 'GROUP' or not n.node_tree or n.node_tree.name not in (KEY_GROUP, "BP 捏脸日光 · Skin"):
                continue
            group = n.node_tree
            if group not in copies:
                copies[group] = group.copy()
                copies[group].name = group.name + " · 面部"
                _use_normal(copies[group])
                if group.name == KEY_GROUP and face_slots:
                    _jaw_transition(copies[group])
            n.node_tree = copies[group]
        _use_normal(tree)
    print(f"表情光照：按原始权重绑定 {len(vertices)} 个皮肤与五官法线", flush=True)
