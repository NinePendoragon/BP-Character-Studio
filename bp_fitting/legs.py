"""Assemble weighted leg, bare-foot and skin meshes in bind space."""
import json
import re

from . import HIP
from .surfaces import surface
from .waist import _boundary


def _clean_leg(scene, owner, world, roles, sign, skin):
    """Replace an open, modelled cuff only when both bare-leg seam rings match.
    This leaves clipped boots and nonstandard MOD bodies on the fitted UV path.
    """
    from mathutils.kdtree import KDTree

    mesh = owner.data
    arm = owner.find_armature()
    if not arm or len(skin.weights) != len(skin.vertices) or len(skin.normals) != len(skin.vertices):
        return None
    old = [f for f in mesh.polygons if roles.get(f.material_index) in ("sock", "cuff", "skin")
           and all(sign * world[i].x > 0 for i in f.vertices)]
    original = {i for f in old for i in f.vertices}
    if not original or max(world[i].z for i in original) > HIP + .001:
        return None
    target = next((f.material_index for f in old if roles[f.material_index] == "skin"), None)
    if target is None:
        return None
    tree = KDTree(len(original))
    for i in original:
        tree.insert(world[i], i)
    tree.balance()
    faces = [f for f in skin.faces if all(skin.vertices[i].z <= HIP and sign * skin.vertices[i].x > 0 for i in f)]
    ids = sorted({i for f in faces for i in f})
    if not ids:
        return None
    seam = [i for i in ids if skin.vertices[i].z < .129 or skin.vertices[i].z > .86]
    if (not any(skin.vertices[i].z < .129 for i in seam) or not any(skin.vertices[i].z > .86 for i in seam)
            or any(tree.find(skin.vertices[i])[2] > .00003 for i in seam)):
        return None
    bones = {name for i in ids for name, weight in skin.weights[i]}
    if not bones or any(name not in arm.data.bones for name in bones):
        return None

    obj = _leg_object(scene, owner, skin, faces, mesh.materials[target])
    return obj, [f.index for f in old]


def _leg_object(scene, owner, skin, faces, mat):
    import bpy
    arm = owner.find_armature()
    ids = sorted({i for f in faces for i in f})
    bones = {name for i in ids for name, weight in skin.weights[i]}
    remap = {v: i for i, v in enumerate(ids)}
    leg = bpy.data.meshes.new("BP fitted leg")
    leg.from_pydata([skin.vertices[i] for i in ids], [], [[remap[i] for i in f] for f in faces])
    leg.materials.append(mat)
    if len(skin.colors) == len(skin.vertices):
        original = owner.data.color_attributes.active_color
        attr = leg.color_attributes.new(name=original.name if original else "Color",
                                        type="FLOAT_COLOR", domain="POINT")
        for i, v in enumerate(ids):
            attr.data[i].color = skin.colors[v]
    for uv in (skin.uv, skin.ink):
        if len(uv) == len(skin.vertices):
            layer = leg.uv_layers.new(name="UVMap")
            for loop in leg.loops:
                layer.data[loop.index].uv = uv[ids[loop.vertex_index]].xy
    leg.uv_layers.active_index = 0
    leg.polygons.foreach_set("use_smooth", [True] * len(faces))
    leg.normals_split_custom_set_from_vertices([skin.normals[i] for i in ids])
    leg.update()
    obj = bpy.data.objects.new("zz BP fitted leg", leg)
    scene.collection.objects.link(obj)
    obj["bp_slot"] = owner["bp_slot"]
    obj.modifiers.new("Skin", "ARMATURE").object = arm
    groups = {k: obj.vertex_groups.new(name=k) for k in sorted(bones)}
    for i, v in enumerate(ids):
        for name, weight in skin.weights[v]:
            groups[name].add([i], weight, "REPLACE")
    return obj


def _hide_faces(mesh, indices):
    attr = mesh.attributes.get("bp_old_sock_trim") or mesh.attributes.new("bp_old_sock_trim", "BOOLEAN", "FACE")
    for i in indices:
        attr.data[i].value = True
    return len(indices)


def _host_leg(mesh, roles, world, sign):
    # Exclude the abdomen, also carried by the lower body's skin material.
    leg = {f.index for f in mesh.polygons if roles.get(f.material_index) in ("sock", "skin", "cuff")
           and all(sign*world[v].x > 0 and world[v].z <= HIP+.001 for v in f.vertices)}
    if not leg:
        return None
    faces = [list(mesh.polygons[i].vertices) for i in leg]
    if len(_boundary(world, faces, .86, .886)) != 12:
        return None
    return leg


def _fit_ring(layers, world, seam, owner, tolerance=.006, *, minimum=.80):
    """Snap the cut edge and its weights, including all copies across UV seams."""
    from mathutils.kdtree import KDTree
    rim = KDTree(len(seam))
    for j in seam.values():
        rim.insert(world[j], j)
    rim.balance()
    matches = []
    for data, faces, _ in layers:
        if len(data.weights) != len(data.vertices) or len(data.normals) != len(data.vertices):
            return False
        for i in {i for f in faces for i in f}:
            if data.vertices[i].z < minimum:
                continue
            point, j, dist = rim.find(data.vertices[i])
            if dist <= tolerance:
                matches.append((data, i, j))
    if {j for _, _, j in matches} != set(seam.values()):
        return False
    for data, i, j in matches:
        data.vertices[i] = world[j]
        data.weights[i] = [(owner.vertex_groups[g.group].name, g.weight) for g in owner.data.vertices[j].groups]
    return True


def _weighted_piece(scene, obj, data, faces, mat):
    """Use donor weights directly. Map costume-only helper bones to the host leg."""
    arm = obj.find_armature()
    tree = None
    for i in {v for f in faces for v in f}:
        if all(name in arm.data.bones for name, w in data.weights[i]):
            continue
        if tree is None:
            from mathutils.kdtree import KDTree
            tree = KDTree(len(obj.data.vertices))
            for v in obj.data.vertices:
                if v.groups:
                    tree.insert(obj.matrix_world @ v.co, v.index)
            tree.balance()
        v = obj.data.vertices[tree.find(data.vertices[i])[1]]
        data.weights[i] = [(obj.vertex_groups[g.group].name, g.weight) for g in v.groups]
    return _leg_object(scene, obj, data, faces, mat)


def _can_bind(arm, data, faces):
    if not arm or not faces or not len(data.weights) == len(data.normals) == len(data.vertices):
        return False
    return all(data.weights[i] and all(name in arm.data.bones for name, _ in data.weights[i])
               for i in {j for f in faces for j in f})


def _bare_toes(scene, owner, roles, world, sign, ref, cache, exe, pak, material):
    """Use the other native foot on a mixed pair. Keep the shoe shell and its rig."""
    from character import export_mesh_package
    from bp_fitting.clothing_fit import SHOE_SOCK_SLOT
    path = cache / (ref.lstrip("/") + ".gltf")
    if not path.is_file():
        export_mesh_package(exe, cache, pak, ref)
    if not path.is_file():
        return 0
    doc = json.loads(path.read_text(encoding="utf8"))
    sections = []
    for index, prim in enumerate(doc["meshes"][0]["primitives"]):
        if "material" not in prim:
            continue
        name = doc["materials"][prim["material"]]["name"]
        if SHOE_SOCK_SLOT.fullmatch(name) or re.fullmatch(r"M_CH_skin_[FM]\d{3}_bdl_(?:000|mnq)", name):
            sections.append(index)
    arm = owner.find_armature()
    if len(sections) != 1 or not arm:
        return 0
    data = surface(path, "L" if sign > 0 else "R", section=sections[0], whole=True)
    faces = [f for f in data.faces if all(sign * data.vertices[i].x > 0 for i in f)]
    old = [f.index for f in owner.data.polygons if roles.get(f.material_index) in ("sock", "foot", "skin")
           and all(sign * world[i].x > 0 for i in f.vertices)]
    if not old or not _can_bind(arm, data, faces):
        return 0
    _leg_object(scene, owner, data, faces, material())
    return _hide_faces(owner.data, old)


def _restore_legs(scene, owner, roles, path, cache, shoe_mask, bottom):
    """Replace the old shell as a unit. Skin UVs stop at the thigh seam."""
    import bpy
    from bp_assets.paths import bind_material
    skin = surface(path, "L", skin=True, whole=True, shoe_mask=shoe_mask)
    faces = [f for f in skin.faces if all(bottom <= skin.vertices[i].z <= HIP for i in f)]
    old = [f.index for f in owner.data.polygons if roles.get(f.material_index) == "sock"]
    arm = owner.find_armature()
    if not old or not _can_bind(arm, skin, faces) or len(_boundary(skin.vertices, faces, .86, .886)) != 24:
        raise ValueError("无法匹配连裤袜与原版腿部网格，请检查服装和身体 MOD")
    mat = bpy.data.materials.new(skin.material)
    mat.use_nodes = True
    bind_material(cache, mat.name, path)
    legs = _leg_object(scene, owner, skin, faces, mat)
    print(f"Restored legs: {len(faces)} faces replacing {len(old)} tights faces", flush=True)
    return legs, _hide_faces(owner.data, old), skin


def _sock_hidden(objects, cuts, sign, height):
    """An outfit such as Ripple can lose its whole ankle insert to a shoe cut."""
    if not cuts:
        return False
    cut_sock = False
    for slot, obj, roles, world in objects:
        if slot not in ("upper", "lower"):
            continue
        if any(n and name.lower().endswith("_socks") for name, n in cuts.get(slot, {}).items()):
            cut_sock = True
        for face in obj.data.polygons:
            role = roles.get(face.material_index)
            if role not in ("skin", "sock", "cuff"):
                continue
            if any(sign * world[i].x > 0 and (role != "skin" or world[i].z <= height + .0001)
                   for i in face.vertices):
                return False
    return cut_sock
