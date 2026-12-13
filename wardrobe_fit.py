"""Side-specific accessories and stocking UV transfer in the undeformed bind pose."""
import json
import re
from typing import NamedTuple


def trim_ear(objects, side):
    import bmesh
    import bpy
    sign = 1 if side == "L" else -1   # character faces -Y
    count = 0
    for obj in list(objects):
        if obj.type != "MESH" or any(c.name.startswith("glTF_not_exported") for c in obj.users_collection):
            continue
        mesh = obj.data
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            opposite = [v for v in bm.verts if sign * (obj.matrix_world @ v.co).x < 0]
            bmesh.ops.delete(bm, geom=opposite, context="VERTS")
            if not bm.faces:
                bpy.data.objects.remove(obj, do_unlink=True)
                continue
            bm.to_mesh(mesh)
            mesh.update()
            count += len(mesh.vertices)
        finally:
            bm.free()
    if not count:
        raise ValueError("所选耳饰没有这一侧的网格，请更换款式")
    return count


def donor(key, appearance, cache, exe, pak):
    """Resolve the real mesh through the CP, including parts with an unrelated filename."""
    from character import export_mesh_package
    from player_parts import saved_packages, read_part_table, read_part, MAIN_TABLE
    from part_presets import extract
    table = extract([MAIN_TABLE], cache/"body-shape", exe, pak)[MAIN_TABLE]
    slot = "upper" if key.startswith("bdu_") else "lower"
    cp = saved_packages(read_part_table(table), dict(appearance, **{slot: {"parts_name": key}}), [slot])[slot]
    asset = extract([cp], cache/"part-presets", exe, pak)[cp]
    part = read_part(asset)
    ref = part.meshes[part.default].split(".")[0]
    path = cache / (ref.lstrip("/") + ".gltf")
    if not path.is_file():
        export_mesh_package(exe, cache, pak, ref)
    if not path.is_file():
        raise ValueError(f"没有可用于换袜的网格 {key}")
    return path


class LegSurface(NamedTuple):
    material: str
    tree: object
    faces: list
    vertices: list
    uv: list
    normals: list
    ink: list
    weights: list
    top: float


def surface(path, side, skin=False):
    from gltf_arrays import array
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    import numpy as np
    doc = json.loads(path.read_text(encoding="utf-8"))
    buf = (path.parent/doc["buffers"][0]["uri"]).read_bytes()
    sign = 1 if side == "L" else -1
    vertices, uv, faces = [], [], []
    normals, ink, weights = [], [], []
    names = set()
    for primitive in doc["meshes"][0]["primitives"]:
        if "material" not in primitive:
            continue
        name = doc["materials"][primitive["material"]]["name"]
        lower = name.lower()
        if "_bdl_" not in lower or not ("_skin_" in lower if skin else lower.endswith("_socks")):
            continue
        attrs = primitive["attributes"]
        pos = array(doc, buf, attrs["POSITION"])[:, [0,2,1]]
        pos[:,1] *= -1
        indices = array(doc, buf, primitive["indices"]).reshape(-1,3)
        x = pos[indices,0]
        if not skin and ((x.min(axis=1) <= 0) & (x.max(axis=1) >= 0)).any():
            raise ValueError("连体袜不能拆分，请在服装分类中整件更换")
        subset = indices[sign*x.mean(axis=1)>0]
        if not len(subset):
            continue
        names.add(name)
        faces.extend((subset + len(vertices)).tolist())
        vertices.extend(Vector(v) for v in pos)
        if skin:
            if "JOINTS_0" in attrs and "WEIGHTS_0" in attrs and "JOINTS_1" not in attrs:
                bones = [doc["nodes"][j]["name"] for j in doc["skins"][0]["joints"]]
                joints = array(doc, buf, attrs["JOINTS_0"])
                influences = array(doc, buf, attrs["WEIGHTS_0"])
                for row, values in zip(joints, influences):
                    weights.append([(bones[j], float(w / values.sum())) for j, w in zip(row, values) if w])
            for nx, ny, nz in array(doc, buf, attrs["NORMAL"])[:, :3]:
                normals.append(Vector((nx, -nz, ny)))
            if "TEXCOORD_1" in attrs:
                ink.extend(Vector((u, 1-v, 0)) for u, v in array(doc, buf, attrs["TEXCOORD_1"]))
        coords = array(doc, buf, attrs["TEXCOORD_0"])
        coords[:,1] = 1. - coords[:,1]
        uv.extend(Vector((u,v,0)) for u,v in coords)
    if len(names) != 1 or not faces:
        raise ValueError(f"{path.stem} 没有可独立替换的单侧袜面")
    top = max(vertices[v].z for face in faces for v in face)
    return LegSurface(names.pop(), BVHTree.FromPolygons(vertices, faces, all_triangles=True),
                      faces, vertices, uv, normals, ink, weights, top)


# Heights are measured on the source skeleton, before character proportions.
THIGH = .65
HIP = .885


def stocking_height(top, extend):
    return max(top, HIP) if extend and top >= THIGH else top


def _project(data, points, coords, loops, height):
    """Use one UV island per triangle. Compress only the upper leg, leaving ankle UVs intact."""
    from mathutils.geometry import barycentric_transform
    top = data.top
    if height > top:
        points = [v.copy() for v in points]
        for v in points:
            if v.z > .45:
                v.z = .45 + (v.z - .45) * (top - .45) / (height - .45)
    center = sum(points[1:], points[0].copy()) / len(points)
    tri = data.faces[data.tree.find_nearest(center)[2]]
    for loop, point in zip(loops, points):
        v = barycentric_transform(point, *(data.vertices[i] for i in tri), *(data.uv[i] for i in tri))
        coords[loop].uv = v.xy


def _clean_leg(scene, owner, world, roles, sign, skin):
    """Replace an open, modelled cuff only when both bare-leg seam rings match.
    This leaves clipped boots and nonstandard MOD bodies on the fitted UV path.
    """
    from mathutils.kdtree import KDTree
    import bpy

    mesh = owner.data
    arm = owner.find_armature()
    if not arm or len(skin.weights) != len(skin.vertices):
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

    remap = {v: i for i, v in enumerate(ids)}
    leg = bpy.data.meshes.new("BP fitted leg")
    leg.from_pydata([skin.vertices[i] for i in ids], [], [[remap[i] for i in f] for f in faces])
    leg.materials.append(mesh.materials[target])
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
    return obj, [f.index for f in old]


def _smooth_cuff(obj, world, loops, skin):
    """Conform the old piping to the bare limb while preserving the garment bind and boot cut."""
    from mathutils.geometry import barycentric_transform
    mesh = obj.data
    normals = [tuple(n.vector) for n in mesh.corner_normals]
    inverse = obj.matrix_world.inverted()
    normal_matrix = obj.matrix_world.to_3x3().transposed()
    outline = mesh.uv_layers[1].data if len(mesh.uv_layers) > 1 and len(skin.ink) == len(skin.vertices) else None
    samples = {}
    for loop in loops:
        index = mesh.loops[loop].vertex_index
        if index not in samples:
            point, _, face, distance = skin.tree.find_nearest(world[index])
            if distance > .018:
                continue
            ids = skin.faces[face]
            triangle = [skin.vertices[i] for i in ids]
            n = barycentric_transform(point, *triangle, *(skin.normals[i] for i in ids))
            ink = barycentric_transform(point, *triangle, *(skin.ink[i] for i in ids)) if outline else None
            samples[index] = tuple((normal_matrix @ n).normalized()), ink
            mesh.vertices[index].co = inverse @ point
        normals[loop], uv = samples[index]
        if outline:
            outline[loop].uv = uv.xy
    mesh.update()
    mesh.normals_split_custom_set(normals)


def _sections(mesh, cache):
    """A kimono's open cuff connects the leg to the stocking and shares its texture.
    Separate closed trim (garters, bows) must instead come off with the old pair.
    """
    from paths import material_asset
    from clothing_fit import SHOE_SOCK_SLOT
    roles = {}
    for i, mat in enumerate(mesh.materials):
        if not mat or mat.get("bp_sock_dye"):
            continue
        name = re.sub(r"\.\d+$", "", mat.name.lower())
        if SHOE_SOCK_SLOT.fullmatch(name):
            roles[i] = "foot"
        elif "_bdl_" in name:
            if name.endswith("_socks"):
                roles[i] = "sock"
            elif "_skin_" in name:
                roles[i] = "skin"
            elif not name.endswith(("_out", "_outer")):
                roles[i] = "trim"
    if "sock" in roles.values():
        for i, role in roles.items():
            if role == "trim":
                path = material_asset(cache, mesh.materials[i].name, ".mat")
                if path and re.search(r"^Diffuse=.*_socks_", path.read_text(errors="replace"), re.I | re.M):
                    roles[i] = "cuff"
    return roles


def _trim_faces(mesh, roles, world, sign, sock_top):
    """Remove only isolated, closed accessories confined to the old stocking's leg.
    Never delete a shared skirt panel or an open band that forms part of the leg.
    """
    if not sock_top or "trim" not in roles.values():
        return set()
    from collections import defaultdict, Counter
    groups = defaultdict(list)
    for face in mesh.polygons:
        if roles.get(face.material_index) == "trim":
            groups[face.material_index].append(face)
    hidden = set()
    for faces in groups.values():
        verts = {i for f in faces for i in f.vertices}
        if max(world[i].z for i in verts) > min(HIP + .01, sock_top + .10):
            continue
        edges = Counter()
        positions = {v: tuple(round(x, 5) for x in world[v]) for v in verts}
        subset = []
        for f in faces:
            if all(sign * world[i].x > 0 for i in f.vertices):
                subset.append(f.index)
                edges.update(tuple(sorted((positions[a], positions[b]))) for a, b in f.edge_keys)
        if subset and all(count == 2 for count in edges.values()):
            hidden.update(subset)
    return hidden


def dress_legs(scene, appearance, cache, exe, pak):
    """Replace each selected side from hip through instep, preserving boot cuts and skin weights."""
    import bpy
    from paths import bind_material, material_asset
    custom = appearance.get("studio_socks", {})
    if custom.keys() - {"sockL", "sockR"}:
        raise ValueError("袜子槽位无效")
    extend = appearance.get("studio_extend_socks", False)
    hidden = 0
    objects = []
    for obj in scene.objects:
        category = obj.get("bp_slot")
        if category not in ("upper", "lower", "shoes") or obj.type != "MESH":
            continue
        mesh = obj.data
        if not mesh.materials or not mesh.uv_layers.active:
            continue
        roles = _sections(mesh, cache)
        if not roles:
            continue
        world = [obj.matrix_world @ v.co for v in mesh.vertices]
        objects.append((category, obj, roles, world))

    for slot in ("sockL", "sockR"):
        side = slot[-1]
        sign = 1 if side == "L" else -1
        part = custom.get(slot)
        key = part["parts_name"] if part else None
        source = donor(key, appearance, cache, exe, pak) if key else None
        sock = surface(source, side) if source else None
        skin = None
        materials = {}
        changed = 0

        def material(mesh, name, path, dye):
            if name not in materials:
                mat = bpy.data.materials.new(name)
                mat.use_nodes = True
                bind_material(cache, mat.name, path)
                if not material_asset(cache, mat.name, ".props.txt") and not material_asset(cache, mat.name, ".mat"):
                    raise ValueError(f"袜子材质缺失 {name}")
                if dye:
                    mat["bp_sock_dye"] = json.dumps(part)
                    mat["bp_sock_side"] = slot
                materials[name] = mat
            mat = materials[name]
            index = mesh.materials.find(mat.name)
            if index == -1:
                mesh.materials.append(mat)
                index = len(mesh.materials)-1
            return index

        for category, obj, roles, world in objects:
            mesh = obj.data
            smooth = []
            foot = category == "shoes"
            bare_foot = not part and foot and bool(custom) and "foot" in roles.values()
            if not part and not bare_foot and (not extend or category != "upper" or "sock" not in roles.values()):
                continue
            native = [f for f in mesh.polygons if roles.get(f.material_index) == "sock"]
            if not foot and any(min(world[v].x for v in f.vertices) <= 0 <= max(world[v].x for v in f.vertices)
                                for f in native):
                if part:
                    raise ValueError("当前衣服使用连体袜，无法拆分左右脚")
                continue
            top = max((world[i].z for f in native for i in f.vertices if sign*world[i].x > 0), default=0)
            if not part and not bare_foot:
                # An implicit pair keeps its authored material, dye and decorative trim.
                if not THIGH <= top < HIP or "skin" not in roles.values():
                    continue
                source = donor(appearance[category]["parts_name"], appearance, cache, exe, pak)
                sock = surface(source, side)
            height = stocking_height(sock.top, extend) if sock else 0
            same = sock and any(mesh.materials[f.material_index].name.split('.')[0] == sock.material for f in native)
            if part and not foot and not same:
                trim = _trim_faces(mesh, roles, world, sign, top)
                replacement = None
                if category == "upper" and "cuff" in roles.values():
                    if skin is None:
                        bare = donor("bdl_naked", appearance, cache, exe, pak)
                        skin = surface(bare, side, True)
                    replacement = _clean_leg(scene, obj, world, roles, sign, skin)
                    if replacement:
                        trim.update(replacement[1])
                if trim:
                    mask = mesh.attributes.get("bp_old_sock_trim") or mesh.attributes.new("bp_old_sock_trim", "BOOLEAN", "FACE")
                    for i in trim:
                        mask.data[i].value = True
                    hidden += len(trim)
                if replacement:
                    obj = replacement[0]
                    mesh = obj.data
                    roles = {0: "skin"}
                    world = [v.co for v in mesh.vertices]
                    print(f"{slot} verified bare leg: {len(mesh.polygons)} faces", flush=True)
            coords = mesh.uv_layers.active.data
            for face in mesh.polygons:
                role = roles.get(face.material_index)
                if role not in ("sock", "cuff", "skin", "foot"):
                    continue
                pts = [world[v] for v in face.vertices]
                if sign * sum(p.x for p in pts) <= 0:
                    continue
                z = sum(p.z for p in pts) / len(pts)
                if bare_foot and role != "foot":
                    continue
                if not part and not bare_foot and role != "skin":
                    continue
                if sock and not bare_foot and (foot or z <= height + .0001):
                    data, path = sock, source
                elif role != "skin":
                    if skin is None:
                        bare = donor("bdl_naked", appearance, cache, exe, pak)
                        skin = surface(bare, side, True)
                    data, path = skin, bare
                else:
                    continue
                if part or bare_foot:
                    face.material_index = material(mesh, data.material, path, data is sock)
                else:
                    face.material_index = native[0].material_index
                changed += 1
                if foot or (same and role in ("sock", "cuff")):
                    continue
                _project(data, pts, coords, face.loop_indices, height if data is sock else 0)
                if not same and "cuff" in roles.values() and top - .16 <= z <= top + .11:
                    smooth.extend(face.loop_indices)
            if smooth:
                if skin is None:
                    bare = donor("bdl_naked", appearance, cache, exe, pak)
                    skin = surface(bare, side, True)
                _smooth_cuff(obj, world, smooth, skin)
            mesh.update()
        if not changed and key:
            raise ValueError("当前服装没有可替换的腿部或脚背表面")
        if changed:
            print(f"{slot} {key or '-'}: {changed} faces", flush=True)
    return hidden
