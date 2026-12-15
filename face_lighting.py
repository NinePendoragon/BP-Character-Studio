"""Skin the game's face normals independently of moving eyelid and lip triangles."""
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


def install(body):
    """Keep the shared skin and light groups unchanged for clothing, hair and body."""
    from toon_lighting import KEY_GROUP
    mesh = body.data
    if mesh.attributes.get(INDEX) or not mesh.attributes.get("bp_face_vertex_id"):
        return
    slots = {i for i, mat in enumerate(mesh.materials) if mat and mat.use_nodes
             and "_skin_" in mat.name.lower() and mat.node_tree.nodes.get("BP creation daylight")}
    ids = np.empty(len(mesh.vertices), np.int32)
    mesh.attributes["bp_face_vertex_id"].data.foreach_get("value", ids)
    # Vertex IDs distinguish the actual facial skin from ears using the same shader.
    slots = {p.material_index for p in mesh.polygons if p.material_index in slots and ids[p.vertices[0]]}
    if not slots:
        return
    loops = np.array([j for p in mesh.polygons if p.material_index in slots for j in p.loop_indices])
    indices = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", indices)
    vertices, first = np.unique(indices[loops], return_index=True)
    valid = ids[vertices] > 0
    vertices = vertices[valid]
    normals = _bind_normals(mesh, ids, vertices, loops[first[valid]])
    armature = next(m.object for m in body.modifiers if m.type == 'ARMATURE')
    source = _skin_vectors(body, vertices, normals, armature)
    lookup = np.full(len(ids), -2, np.int32)
    lookup[vertices] = np.arange(len(vertices), dtype=np.int32) * 2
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
            n.node_tree = copies[group]
        _use_normal(tree)
    print(f"表情光照：按原始权重绑定 {len(vertices)} 个面部法线", flush=True)
