"""Fit accessories and original stocking meshes in the undeformed bind pose."""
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
    slot = {"bdu": "upper", "glv": "gloves"}.get(key[:3], "lower")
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
    colors: list
    joined: bool = False


# The authored centre row can sit ~1.1 micrometres off the symmetry plane.
# Reuse that row rather than cutting a second line of sliver triangles.
_CENTER_EPS = 5e-6
_SEAM_EPS = 1e-6


def _clip_tights(faces, sign, vertices, uv):
    """Clip projection triangles at x=0, including UV seams on both sides.

    These points are used for UV lookup only. The worn mesh has its own
    interpolated skin weights and normals on the shared centre line.
    """
    result, intersections = [], {}

    def cut(i, j):
        if vertices[i].x == 0:
            return i
        if vertices[j].x == 0:
            return j
        edge = min(i, j), max(i, j)
        if edge not in intersections:
            a, b = vertices[i], vertices[j]
            t = a.x / (a.x - b.x)
            v = a.lerp(b, t)
            v.x = 0
            intersections[edge] = len(vertices)
            vertices.append(v)
            uv.append(uv[i].lerp(uv[j], t))
        return intersections[edge]

    for face in faces:
        polygon = []
        for i, j in zip(face, face[1:] + face[:1]):
            a, b = vertices[i].x * sign, vertices[j].x * sign
            if a >= 0:
                polygon.append(i)
            if a * b < 0:
                polygon.append(cut(i, j))
        for i in range(1, len(polygon) - 1):
            result.append([polygon[0], polygon[i], polygon[i+1]])
    return result


def surface(path, side, skin=False, *, section=None, whole=False, shoe_mask=0., glove_mask=0.):
    from gltf_arrays import array
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    import numpy as np
    doc = json.loads(path.read_text(encoding="utf-8"))
    buf = (path.parent/doc["buffers"][0]["uri"]).read_bytes()
    sign = 1 if side == "L" else -1
    vertices, uv, faces = [], [], []
    normals, ink, weights, colors = [], [], [], []
    names = set()
    joined = False
    for index, primitive in enumerate(doc["meshes"][0]["primitives"]):
        if "material" not in primitive:
            continue
        name = doc["materials"][primitive["material"]]["name"]
        lower = name.lower()
        if section is not None:
            if index != section:
                continue
        elif "_bdl_" not in lower or not ("_skin_" in lower if skin else lower.endswith("_socks")):
            continue
        attrs = primitive["attributes"]
        pos = array(doc, buf, attrs["POSITION"])[:, [0,2,1]]
        pos[:,1] *= -1
        indices = array(doc, buf, primitive["indices"]).reshape(-1,3)
        if (shoe_mask or glove_mask) and skin and "COLOR_0" in attrs:
            from clothing_fit import _limb_vertices
            color = array(doc, buf, attrs["COLOR_0"])
            if color.shape[1] == 4:
                alpha = color[:, 3]
                if alpha.dtype.kind == "u":
                    alpha = alpha.astype(np.float32) / np.iinfo(alpha.dtype).max
                covered = _limb_vertices(doc, buf, attrs, "bdu" if glove_mask else "bdl", alpha, glove_mask or shoe_mask)
                indices = indices[~covered[indices].all(axis=1)]
        if not skin:
            pos[abs(pos[:, 0]) <= _CENTER_EPS, 0] = 0
        x = pos[indices,0]
        if whole:
            subset = indices
        elif not skin and ((x.min(axis=1) <= 0) & (x.max(axis=1) >= 0)).any():
            joined = True
            subset = indices[(sign*x).max(axis=1) > 0]
        else:
            subset = indices[sign*x.mean(axis=1)>0]
        if not len(subset):
            continue
        names.add(name)
        faces.extend((subset + len(vertices)).tolist())
        vertices.extend(Vector(v) for v in pos)
        if "JOINTS_0" in attrs and "WEIGHTS_0" in attrs and "JOINTS_1" not in attrs:
            bones = [doc["nodes"][j]["name"] for j in doc["skins"][0]["joints"]]
            joints = array(doc, buf, attrs["JOINTS_0"])
            influences = array(doc, buf, attrs["WEIGHTS_0"])
            for row, values in zip(joints, influences):
                weights.append([(bones[j], float(w / values.sum())) for j, w in zip(row, values) if w])
        if "NORMAL" in attrs:
            for nx, ny, nz in array(doc, buf, attrs["NORMAL"])[:, :3]:
                normals.append(Vector((nx, -nz, ny)))
        if "TEXCOORD_1" in attrs:
            ink.extend(Vector((u, 1-v, 0)) for u, v in array(doc, buf, attrs["TEXCOORD_1"]))
        if "COLOR_0" in attrs:
            rgba = array(doc, buf, attrs["COLOR_0"])
            if rgba.dtype.kind == "u":
                rgba = rgba / np.iinfo(rgba.dtype).max
            if rgba.shape[1] == 4:
                colors.extend(rgba)
        coords = array(doc, buf, attrs["TEXCOORD_0"])
        coords[:,1] = 1. - coords[:,1]
        uv.extend(Vector((u,v,0)) for u,v in coords)
    if len(names) != 1 or not faces:
        raise ValueError(f"{path.stem} 没有可独立替换的单侧袜面")
    if joined:
        faces = _clip_tights(faces, sign, vertices, uv)
        # Only the UV lookup surface is clipped here. For real geometry
        # bisect both sides together after assigning the rig and attributes.
        normals, ink, weights, colors = [], [], [], []
    top = max(vertices[v].z for face in faces for v in face)
    return LegSurface(names.pop(), BVHTree.FromPolygons(vertices, faces, all_triangles=True),
                      faces, vertices, uv, normals, ink, weights, top, colors, joined)


# Heights are measured on the source skeleton, before character proportions.
THIGH = .65
HIP = .885


def detached_tights(appearance):
    """Only a continuous hip shell replaces the saved inner layer.

    The drs_002 dresses have two separate open legs and sewn-in shorts.
    Their shorts must stay in place even when a leg changes.
    """
    from wardrobe import JOINED_SOCKS
    custom = appearance.get("studio_socks")
    if not custom or appearance.get("gender") != 1:
        return None
    if all(part.get("parts_name") in JOINED_SOCKS for part in custom.values()):
        return None
    for slot in ("upper", "lower"):
        key = (appearance.get(slot) or {}).get("parts_name")
        if key in JOINED_SOCKS:
            return None if key.startswith("bdu_drs_002_") else slot
    return None


def extend_stockings(appearance):
    """Use the garment's own hem unless extension was explicitly saved."""
    return appearance.get("studio_extend_socks") is True


def stocking_height(top, extend):
    return max(top, HIP) if extend and top >= THIGH else top


def _split_cuff(sock, minimum=THIGH):
    """A transverse UV seam separates a modelled cuff from the main fabric."""
    seams = {}
    for face in sock.faces:
        for i, j in zip(face, (*face[1:], face[0])):
            a, b = sock.vertices[i], sock.vertices[j]
            if min(a.z, b.z) < minimum or abs(a.z - b.z) >= (a - b).length * .5:
                continue  # Ignore the longitudinal seam down the back of the leg.
            ends = tuple(tuple(round(x, 5) for x in p) for p in (a, b))
            if ends[0] > ends[1]:
                ends = ends[::-1]
                i, j = j, i
            pair = sock.uv[i], sock.uv[j]
            prev = seams.setdefault(ends, pair)
            if all((u - v).length > .12 for u, v in zip(prev, pair)):
                return True
    return False


def _within_hem(points, height):
    # Both triangles between two horizontal rings must make the same decision.
    # Face centroids alternate above/below a hem halfway between the rings.
    low = min(p.z for p in points)
    high = max(p.z for p in points)
    return (low + high) * .5 <= height + .0001


def _leg_panels(triangles, seam=None, *, limit=1.02):
    """Follow the leg through its last complete ring, even under scalloped shorts.

    The bare leg ends at HIP. Some lower garments move the seam up to the
    shorts and split the skin at UV seams. Keep the separate waist panel out.
    """
    from collections import defaultdict
    # Higher cut inner garments reach 1.029 m on the reference skeleton.
    # Cut off torso faces before walking, including on continuous dress meshes.
    corners = {i: [tuple(round(x, 5) for x in p) for p in pts] for i, pts in triangles.items()
               if all(p[2] < limit for p in pts)}
    links = defaultdict(list)
    for index, points in corners.items():
        for point in points:
            links[point].append(index)
    pending = set(corners)
    covered = set()
    while pending:
        stack = [pending.pop()]
        panel = set()
        while stack:
            face = stack.pop()
            panel.add(face)
            for point in corners[face]:
                for neighbor in links.pop(point, ()):
                    if neighbor in pending:
                        pending.remove(neighbor)
                        stack.append(neighbor)
        vertices = {p for face in panel for p in corners[face]}
        if seam is not None and len(vertices & seam) < 2:
            continue
        if min(p[2] for p in vertices) <= HIP:
            covered.update(panel)
    return covered


def _matching_uvs(native, world, sign, sock):
    """Reuse exact loop UVs when two colorways share a folded 3D cuff."""
    from mathutils.kdtree import KDTree
    centers = KDTree(len(sock.faces))
    for index, (a, b, c) in enumerate(sock.faces):
        centers.insert((sock.vertices[a] + sock.vertices[b] + sock.vertices[c]) / 3, index)
    centers.balance()
    result = {}
    for face in native:
        if sign * sum(world[i].x for i in face.vertices) <= 0:
            continue
        if len(face.vertices) != 3:
            return {}
        a, b, c = (world[v] for v in face.vertices)
        _, index, distance = centers.find((a + b + c) / 3)
        if distance > .00003:
            return {}
        remaining = list(sock.faces[index])
        uvs = []
        for point in (a, b, c):
            closest = min(remaining, key=lambda i: (sock.vertices[i] - point).length_squared)
            if (sock.vertices[closest] - point).length > .00003:
                return {}
            remaining.remove(closest)
            uvs.append(sock.uv[closest])
        result[face.index] = uvs
    return result


def _project(data, points, coords, loops, height, *, fill=False, clamp=False, bridge=False, open_panel=False):
    """Transfer fabric, keeping the folded top and its separate UV islands off the thigh."""
    from mathutils.geometry import barycentric_transform, closest_point_on_tri
    fill = fill and any(v.z > .54 for v in points)
    if fill:
        # Sample the fabric below the ornamental rim. Keep the actual ankle,
        # knee and native cuff unchanged. Only the newly covered area needs
        # this mapping when the garment already carries the selected pair.
        points = [v.copy() for v in points]
        start = .54
        end = min(.605, data.top - .045)
        for v in points:
            if v.z > start:
                v.z = start + (end - start) * min(1., (v.z-start) / (height-start))
    elif bridge and (data.top < 1.0 or open_panel) and any(p.z > .76 for p in points):
        # Short-waisted and open-panel tights can be dark where their original
        # skirt covered them. Continue the visible fabric up the new waist.
        points = [p.copy() for p in points]
        for point in points:
            if point.z > .76:
                point.z = .76 + .08 * min(1., (point.z - .76) / .32)
        clamp = True
    center = sum(points[1:], points[0].copy()) / len(points)
    tri = data.faces[data.tree.find_nearest(center)[2]]
    vertices = [data.vertices[i] for i in tri]
    uvs = [data.uv[i] for i in tri]
    for loop, point in zip(loops, points):
        if fill or clamp:
            # Extrapolating from a narrow triangle can sample unrelated
            # texture islands. Keep the result on the donor surface.
            nearest, _, index, _ = data.tree.find_nearest(point)
            ids = data.faces[index]
            v = barycentric_transform(nearest, *(data.vertices[i] for i in ids), *(data.uv[i] for i in ids))
            local = barycentric_transform(closest_point_on_tri(point, *vertices), *vertices, *uvs)
            if (v - local).length > .12:
                v = local
        else:
            v = barycentric_transform(point, *vertices, *uvs)
        coords[loop].uv = v.xy


def _extend_insert(inserts, sign, seam, fabric, sock, tights=False):
    """Some dresses finish the thigh on the inner garment, above the bare-leg ring."""
    for mesh, roles, world in inserts:
        # On a fitted waist all remaining skin belongs to the open leg,
        # including cut triangles that touch the centre or reach above 1.02.
        fitted = mesh.attributes.get("bp_stocking_waist") is not None
        if fitted and tights:
            continue
        triangles = {f.index: [world[i] for i in f.vertices] for f in mesh.polygons
                     if roles.get(f.material_index) == "skin"
                     and (fitted or all(sign * world[i].x > 0 for i in f.vertices))}
        panel = set(triangles) if fitted else _leg_panels(triangles, seam)
        if not panel:
            continue
        if tights:
            # Some outfits end at the upper thigh. Their continuous crotch
            # surface is part of the inner garment, not the leg mesh.
            for face in mesh.polygons:
                if roles.get(face.material_index) != "bridge":
                    continue
                points = [world[i] for i in face.vertices]
                if sign * sum(p.x for p in points) > 0:
                    triangles[face.index] = points
                    panel.add(face.index)
        index = mesh.materials.find(fabric.name)
        if index == -1:
            mesh.materials.append(fabric)
            index = len(mesh.materials) - 1
        coords = mesh.uv_layers.active.data
        for i in panel:
            face = mesh.polygons[i]
            face.material_index = index
            _project(sock, triangles[i], coords, face.loop_indices, HIP, fill=not tights, clamp=tights, bridge=tights)
        mesh.update()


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


def _cuff_patch(scene, owner, world, roles, sign, sock, source, side, material, old_top):
    """Fit a short cuff whose stripe and piping occupy separate UV islands.

    A single host triangle can span three islands. Keep both native surfaces
    around the hem only if their outer edges meet the host on both sides.
    """
    if "cuff" in roles.values():
        return set()
    # Join above the previous cuff when a shorter sock exposes it. Joining
    # inside the old stocking leaves its raised rim painted in skin colour.
    limits = []
    if sock.top < old_top < HIP:
        limits.append((min(HIP, old_top + .09) - sock.top, .006))
    if _split_cuff(sock, sock.top - .06):
        limits.extend(((.06, .001), (.16, .006)))
    if not limits or not owner.find_armature():
        return set()
    try:
        skin = surface(source, side, True)
    except ValueError:
        return set()
    layers = (sock, skin)
    for above, tolerance in limits:
        patch = _match_cuff(owner, world, roles, sign, layers, above, tolerance)
        if patch:
            break
    else:
        return set()
    return _install_cuff(scene, owner, patch, material, source)


def _install_cuff(scene, owner, patch, material, source):
    old, layers, faces = patch
    skin = layers[-1]
    for s, group in zip(layers, faces):
        index = owner.data.materials.find(s.material) if s is skin else -1
        if index < 0:
            index = material(owner.data, s.material, source, s is not skin)
        _leg_object(scene, owner, s, group, owner.data.materials[index])
    print(f"Fitted leg: {len(old)} -> {sum(map(len, faces))} faces", flush=True)
    return {f.index for f in old}


def _match_cuff(owner, world, roles, sign, layers, above, tolerance, *, exposed_top=None):
    """Return fitted copies only when the two boundary loops match edge for edge."""
    from collections import Counter
    from mathutils.kdtree import KDTree

    arm = owner.find_armature()
    if any(len(data) != len(s.vertices) for s in layers
           for data in (s.weights, s.ink, s.colors, s.normals)):
        return None
    layers = tuple(s._replace(vertices=s.vertices.copy(), weights=s.weights.copy()) for s in layers)
    # When the sock has been taken off, only the bare leg is needed.
    sock, skin = layers if exposed_top is None else (None, layers[0])
    hem = sock.top if sock else exposed_top
    bottom = hem - (.08 if sock else .12)

    def inside(v):
        return sign*v.x > 0 and bottom < v.z < hem + above

    old = [f for f in owner.data.polygons if roles.get(f.material_index) in ("skin", "sock")
           and all(inside(world[i]) for i in f.vertices)]
    if not old:
        return None
    faces = [[f for f in s.faces if all(inside(s.vertices[i]) for i in f)] for s in layers]
    if not all(faces):
        return None

    # Weld only for topology checks. Split UVs and normals stay per corner.
    def boundary(rows):
        edges = Counter()
        for face in rows:
            edges.update(tuple(sorted(edge)) for edge in zip(face, face[1:]+face[:1]))
        return {e for e,n in edges.items() if n == 1}

    host = {i: tuple(round(x, 5) for x in world[i]) for f in old for i in f.vertices}
    border = boundary([[host[i] for i in f.vertices] for f in old])
    seam = {v for e in border for v in e}
    if (not seam or not min(v[2] for v in seam) < hem < max(v[2] for v in seam)
            or any(abs(v[2]-hem) < .015 for v in seam)):
        return None
    tree = KDTree(len(host))
    for i, key in host.items():
        if key in seam:
            tree.insert(world[i], i)
    tree.balance()
    # Align the two sides of a split hem before checking the open edges.
    if sock:
        rim = KDTree(len(sock.vertices))
        for i in {i for f in faces[0] for i in f}:
            rim.insert(sock.vertices[i], i)
        rim.balance()
    rows, corners = [], []
    for s, group in zip(layers, faces):
        keys = {}
        for i in {i for f in group for i in f}:
            v = s.vertices[i]
            if sock and s is skin:
                point, j, distance = rim.find(v)
                if distance < .0005:
                    v = s.vertices[i] = point
                    s.weights[i] = sock.weights[j]
            keys[i] = tuple(round(x, 5) for x in v)
            corners.append((s, i, keys[i]))
        rows.extend([[keys[i] for i in f] for f in group])
    # Only snap the outer edges. The host weights keep both joins closed
    # during animation, even on a padded leg with different knee topology.
    mapping = {}
    for edge in boundary(rows):
        for key in edge:
            _, j, distance = tree.find(key)
            if distance >= tolerance:
                return None
            mapping[key] = j
    rows = [[host[mapping[key]] if key in mapping else key for key in row] for row in rows]
    for s, i, key in corners:
        if key in mapping:
            j = mapping[key]
            s.vertices[i] = world[j]
            s.weights[i] = [(owner.vertex_groups[g.group].name, g.weight)
                            for g in owner.data.vertices[j].groups if g.weight]
        if not s.weights[i] or any(name not in arm.data.bones for name, _ in s.weights[i]):
            return None
    if any(len(set(row)) != len(row) for row in rows) or boundary(rows) != border:
        return None
    return old, layers, faces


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
        if mat.get("bp_embedded_sock"):
            roles[i] = "sock"
        elif SHOE_SOCK_SLOT.fullmatch(name):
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
            # The caravan attendant's closed boots share the lower-body
            # naming convention with removable bows.
            if mesh.materials[face.material_index].name.split(".")[0] != "M_CH_F000_bdl_mnt_000_00":
                groups[face.material_index].append(face)
    hidden = set()
    for index, faces in groups.items():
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
        elif (len(subset) == len(faces) == 96 and
              mesh.materials[index].name.split(".")[0] == "M_CH_F000_bdl_spf_002_03"):
            # Star River's right garter has two coincident sides, so
            # interior edges have four uses. Verify every triangle pair.
            pairs = Counter(tuple(sorted(positions[i] for i in f.vertices)) for f in faces)
            if len(pairs) == 48 and all(n == 2 for n in pairs.values()):
                hidden.update(subset)
    return hidden


def _bisect_crotch(obj, roles):
    """Split only fabric crossing the sagittal plane. Keep a welded, rigged seam."""
    import bmesh
    from mathutils import Vector
    mesh, matrix = obj.data, obj.matrix_world
    slots = {i for i, role in roles.items() if role in ("sock", "bridge")}
    if not slots:
        return
    xs = [(matrix @ v.co).x for v in mesh.vertices]
    # Garments imported directly into Blender bypass surface(). Snap only
    # fabric, in world space, including when the mesh already has a seam.
    near = {i for f in mesh.polygons if f.material_index in slots
            for i in f.vertices if 0 < abs(xs[i]) <= _CENTER_EPS}
    if near:
        axis = matrix.to_3x3().inverted() @ Vector((1, 0, 0))
        for i in near:
            mesh.vertices[i].co -= xs[i] * axis
            xs[i] = 0.
        mesh.update()
    crossing = [f.index for f in mesh.polygons if f.material_index in slots
                and min(xs[i] for i in f.vertices) < -_SEAM_EPS
                and max(xs[i] for i in f.vertices) > _SEAM_EPS]
    if not crossing:
        return
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        if mesh.has_custom_normals:
            # BMesh interpolates loop vectors across the cut, but encoded
            # custom normals depend on the original vertex fans.
            normals = bm.loops.layers.float_vector.new("bp_split_normal")
            for face, poly in zip(bm.faces, mesh.polygons):
                for loop, corner in zip(face.loops, poly.loop_indices):
                    loop[normals] = mesh.corner_normals[corner].vector
        else:
            normals = None
        faces = [bm.faces[i] for i in crossing]
        edges = {e for f in faces for e in f.edges}
        plane = matrix.to_3x3().transposed() @ Vector((1, 0, 0))
        bmesh.ops.bisect_plane(bm, geom=faces + list(edges), dist=_SEAM_EPS / plane.length,
                               plane_co=matrix.inverted().translation, plane_no=plane.normalized())
        quads = [f for f in bm.faces if len(f.verts) > 3]
        if quads:
            bmesh.ops.triangulate(bm, faces=quads)
        if normals is not None:
            values = [loop[normals].normalized() for f in bm.faces for loop in f.loops]
            bm.loops.layers.float_vector.remove(normals)
        bm.to_mesh(mesh)
        if normals is not None:
            mesh.normals_split_custom_set(values)
        mesh.update()
    finally:
        bm.free()


def _boundary(positions, faces, low, high):
    """Open ring by position. UV islands often have duplicate indices."""
    from collections import Counter
    edges = Counter()
    points = {}
    for face in faces:
        keys = []
        for i in face:
            key = tuple(round(c, 5) for c in positions[i])
            keys.append(key)
            points[key] = i
        edges.update(tuple(sorted(pair)) for pair in zip(keys, keys[1:] + keys[:1]))
    return {p: points[p] for edge, count in edges.items() if count == 1
            for p in edge if low <= p[2] <= high}


def _hide_faces(mesh, indices):
    attr = mesh.attributes.get("bp_old_sock_trim") or mesh.attributes.new("bp_old_sock_trim", "BOOLEAN", "FACE")
    for i in indices:
        attr.data[i].value = True
    return len(indices)


def _join_rings(points, bottom, top):
    """Connect two waist rings of different resolutions, following their angular order."""
    import math
    def ordered(ids):
        return sorted(ids, key=lambda i: math.atan2(points[i].y, points[i].x))
    a, b = ordered(bottom), ordered(top)
    # Start at the shortest cross-edge so the wrap is also local.
    _, i, j = min(((points[v] - points[w]).length_squared, i, j)
                  for i, v in enumerate(a) for j, w in enumerate(b))
    a, b = a[i:] + a[:i+1], b[j:] + b[:j+1]
    i = j = 0
    while i+1 < len(a) or j+1 < len(b):
        if j+1 == len(b) or (i+1 < len(a) and
                (points[a[i+1]] - points[b[j]]).length_squared <= (points[b[j+1]] - points[a[i]]).length_squared):
            yield [a[i], a[i+1], b[j]]
            i += 1
        else:
            yield [a[i], b[j+1], b[j]]
            j += 1


def _waist(data, inner, world, top):
    """Extend the open waist to the abdominal seam, using the seam's actual weights."""
    seam = [(world[v], inner.data.vertices[v].normal,
             [(inner.vertex_groups[g.group].name, g.weight) for g in inner.data.vertices[v].groups])
            for v in top.values()]
    return _stitch_waist(data, seam)


def _stitch_waist(data, seam):
    if len(data.weights) != len(data.vertices) or len(data.normals) != len(data.vertices):
        return False
    lo = _boundary(data.vertices, data.faces, .97, 1.085)
    if len(lo) not in (30, 32) or len(seam) != 34:
        return False
    start = len(data.vertices)
    for point, normal, weights in seam:
        ref = min(lo.values(), key=lambda i: (data.vertices[i]-point).length_squared)
        data.vertices.append(point)
        data.normals.append(normal.copy())
        data.weights.append(weights)
        data.uv.append(data.uv[ref].copy())
        if data.ink:
            data.ink.append(data.ink[ref])
        if data.colors:
            data.colors.append(data.colors[ref])
    data.faces.extend(_join_rings(data.vertices, lo.values(), range(start, len(data.vertices))))
    return True


def _components(data):
    """Group trim across UV splits before testing whether it belongs to one leg."""
    from collections import defaultdict
    keys = [tuple(round(c, 5) for c in v) for v in data.vertices]
    shared = defaultdict(list)
    for i, face in enumerate(data.faces):
        for v in face:
            shared[keys[v]].append(i)
    remaining = set(range(len(data.faces)))
    while remaining:
        stack = [remaining.pop()]
        points, faces = set(), []
        while stack:
            face = data.faces[stack.pop()]
            faces.append(face)
            for v in face:
                p = keys[v]
                points.add(p)
                for adj in shared.pop(p, ()):
                    if adj in remaining:
                        remaining.remove(adj)
                        stack.append(adj)
        yield points, faces


def _leg_details(path, side, *, tights=None):
    doc = json.loads(path.read_text(encoding="utf8"))
    sign = 1 if side == "L" else -1
    names = [m.get("name", "").lower() for m in doc["materials"]]
    has_skin = any("_bdl_" in n and "_skin_" in n for n in names)
    for i, primitive in enumerate(doc["meshes"][0]["primitives"]):
        if "material" not in primitive:
            continue
        name = doc["materials"][primitive["material"]]["name"].lower()
        if "_bdl_" not in name or name.endswith(("_socks", "_out", "_outer")):
            continue
        skin = "_skin_" in name
        if tights and skin:
            continue
        data = surface(path, side, section=i, whole=True)
        faces = []
        for points, island in _components(data):
            # Some upper-leg inserts continue into shorts or the torso.
            # Retain the shared strip below the standard thigh seam only.
            low = min(p[2] for p in points)
            if tights:
                # Exclude boots and hanging skirt ornaments. Some _bdl_
                # materials also contain free-floating ribbons and stars.
                if low < .12 or min(sign*p[0] for p in points) <= 0 or min(
                        tights.tree.find_nearest(p)[3] for p in points) > .008:
                    continue
            if skin or (not tights and (low < .50 or (not has_skin and .78 <= low < .79))):
                faces.extend(f for f in island if all(sign*data.vertices[j].x > 0 and
                                                      data.vertices[j].z <= HIP+.001 for j in f))
            elif min(sign*p[0] for p in points) > 0 and max(p[2] for p in points) <= HIP+.001:
                faces.extend(island)
        if faces and len(data.weights) == len(data.normals) == len(data.vertices):
            yield data, faces, not skin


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


def _leg_opening(points, sign):
    """Signed distance to the worn inner leg opening in bind space.

    Sample its height around the thigh. A single horizontal plane makes
    the garment cut into the outside of the leg or across the crotch.
    """
    from math import atan2, pi
    from bisect import bisect_right
    ring = [(sign*x, y, z) for x, y, z in points]
    left = min(x for x, y, z in ring)
    cx = (left + max(x for x, y, z in ring)) / 2
    cy = (min(y for x, y, z in ring) + max(y for x, y, z in ring)) / 2
    samples = sorted((atan2(y-cy, x-cx), z) for x, y, z in ring)
    samples.append((samples[0][0] + 2*pi, samples[0][1]))
    angles, heights = zip(*samples)

    def field(point):
        x = sign * point.x
        if x <= 0:
            return -max(.001, abs(x))
        angle = atan2(point.y-cy, x-cx)
        if angle < angles[0]:
            angle += 2*pi
        j = min(bisect_right(angles, angle), len(angles)-1)
        t = (angle-angles[j-1]) / (angles[j]-angles[j-1])
        height = heights[j-1] * (1-t) + heights[j] * t
        return height - point.z

    return field


def _relax_waist(data):
    """Soften the narrow, doubled-back ridges in the original tights.
    Keep both leg openings, the top rim, and matching UV seam copies fixed together.
    """
    from collections import defaultdict
    from mathutils import Vector
    keys = [tuple(p) for p in data.vertices]
    neighbors = defaultdict(set)
    for face in data.faces:
        for a, b in zip(face, face[1:] + face[:1]):
            if keys[a] != keys[b]:
                neighbors[keys[a]].add(keys[b])
                neighbors[keys[b]].add(keys[a])
    # A folded seam has two very close rows flanked by wider triangles.
    positions = {key: Vector(key) for key in neighbors}
    ridge = set()
    for k, others in neighbors.items():
        if HIP+.001 < k[2] < 1.05:
            lengths = [(positions[j]-positions[k]).length for j in others]
            if min(lengths) < .3*max(lengths):
                ridge.add(k)
    for _ in range(2):
        adjusted = {}
        for k in ridge:
            point = positions[k]
            edges = [positions[j] - point for j in neighbors[k]]
            delta = sum(edges, Vector()) / len(edges)
            # Uneven triangulation on either side must not bend the seam.
            if k[0] == 0:
                delta.x = 0.
            adjusted[k] = point + .35*delta
        positions.update(adjusted)
    for i, key in enumerate(keys):
        if key in ridge:
            data.vertices[i] = positions[key]
    normals = dict(zip(keys, data.normals))
    for i, key in enumerate(keys):
        if key in ridge:
            mean = sum((normals[n] for n in neighbors[key]), Vector()).normalized()
            data.normals[i] = data.normals[i].lerp(mean, .65).normalized()


def _split_opening(data, field):
    """Split both materials on identical edges, including UV-split copies."""
    from collections import defaultdict
    values = [0. if abs(d) < _SEAM_EPS else d for d in map(field, data.vertices)]
    cuts = {}
    fabric, skin = [], []

    def cut(a, b):
        if values[a] == 0:
            return a
        if values[b] == 0:
            return b
        if values[a] < 0:
            a, b = b, a
        if (a, b) in cuts:
            return cuts[a, b]
        t = values[a] / (values[a] - values[b])
        index = len(data.vertices)
        cuts[a, b] = index
        for layer in (data.vertices, data.uv, data.normals, data.ink):
            if layer:
                layer.append(layer[a].lerp(layer[b], t))
        data.normals[-1].normalize()
        if data.colors:
            data.colors.append(data.colors[a]*(1-t) + data.colors[b]*t)
        weights = defaultdict(float)
        for i, fraction in ((a, 1-t), (b, t)):
            for name, weight in data.weights[i]:
                weights[name] += weight * fraction
        data.weights.append(list(weights.items()))
        return index

    for face in data.faces:
        if all(values[i] <= 0 for i in face):
            fabric.append(face)
            continue
        if all(values[i] >= 0 for i in face):
            skin.append(face)
            continue
        for sign, out in ((1, skin), (-1, fabric)):
            polygon = []
            for a, b in zip(face, face[1:] + face[:1]):
                if sign*values[a] >= 0:
                    polygon.append(a)
                if values[a]*values[b] < 0:
                    polygon.append(cut(a, b))
            for j in range(1, len(polygon)-1):
                out.append([polygon[0], polygon[j], polygon[j+1]])
    return fabric, skin


def _waist_mask(mesh):
    # Bind-space weight for suppressing the detached garment's baked AO.
    mask = mesh.attributes.new("bp_stocking_waist", "FLOAT", "POINT")
    for v in mesh.vertices:
        mask.data[v.index].value = min(1., max(0., (v.co.z - HIP) / .045))


def _abdomen(mesh, roles, world):
    faces = [list(f.vertices) for f in mesh.polygons if roles.get(f.material_index) == "skin"]
    return _boundary(world, faces, 1.09, 1.101)


def _single_waist(scene, objects, inserts, side, source, template, material, restored):
    """Keep both existing legs, replacing only the folded inner layer above them."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    if len(inserts) != 1:
        return None
    mesh, roles, points = inserts[0]
    inner = next(o for o in scene.objects if o.type == "MESH" and o.data == mesh)
    # The open leg is opposite the selected stocking. Use the boundary of
    # its skin insert, never the underwear's folded fabric or painted trim.
    sign = -1 if side == "L" else 1
    skin = [f for f in mesh.polygons if roles.get(f.material_index) == "skin"]
    top = _boundary(points, [list(f.vertices) for f in skin], 1.09, 1.101)
    for category, owner, host_roles, world in objects:
        if category == "shoes" or not owner.find_armature():
            continue
        legs = [_host_leg(owner.data, host_roles, world, s) for s in (1, -1)]
        if not all(legs):
            continue
        seam = _boundary(world, [list(owner.data.polygons[i].vertices) for i in legs[0] | legs[1]],
                         .86, .886)
        panel = _leg_panels({f.index: [points[i] for i in f.vertices] for f in skin
                             if all(sign*points[i].x > 0 for i in f.vertices)}, set(seam), limit=1.04)
        rim = _boundary(points, [list(mesh.polygons[i].vertices) for i in panel], .89, 1.04)
        if len(rim) < 8 or any(len(mesh.polygons[i].vertices) != 3 for i in panel):
            continue
        # Use a closed in-game waist even for open-panel or boot-cut donors.
        fabric = surface(source, side, whole=True)
        data = surface(template(), side, whole=True)
        faces = [f for f in data.faces if any(data.vertices[i].z > HIP+.001 for i in f)]
        data = data._replace(faces=faces)
        if not _fit_ring([(data, faces, True)], world, seam, owner, .006):
            continue
        abdomen = _abdomen(owner.data, host_roles, world)
        if len(abdomen) == 34:
            fitted = _waist(data, owner, world, abdomen)
        elif restored is not None and len(top) != 34:
            # The detached suit supplied only the legs. Some inner layers
            # have a different or split waist rim. Recover the matching
            # abdomen from the same source as the restored legs.
            base = _boundary(restored.vertices, restored.faces, 1.09, 1.101)
            fitted = _stitch_waist(data, [(restored.vertices[v], restored.normals[v], restored.weights[v])
                                          for v in base.values()])
        else:
            fitted = _waist(data, inner, points, top)
        if not fitted:
            continue
        _relax_waist(data)
        cloth, exposed = _split_opening(data, _leg_opening(rim, sign))
        if not cloth or not exposed:
            continue
        index = material(owner.data, fabric.material, source, True)
        mat = owner.data.materials[index]
        shell = _weighted_piece(scene, owner, data, cloth + exposed, mat)
        # Transfer only skin UVs. All vertices along the cut retain the
        # shell's shared weights and normals, including when the knee bends.
        target = shell.data
        target.materials.append(mesh.materials[mesh.polygons[next(iter(panel))].material_index])
        uv, xyz, triangles = [], [], []
        for i in sorted(panel):
            face = mesh.polygons[i]
            triangles.append(list(range(len(xyz), len(xyz)+3)))
            for loop in face.loop_indices:
                xyz.append(points[mesh.loops[loop].vertex_index])
                uv.append(Vector((*mesh.uv_layers.active.data[loop].uv, 0)))
        bare = LegSurface("", BVHTree.FromPolygons(xyz, triangles, all_triangles=True),
                          triangles, xyz, uv, [], [], [], 0, [])
        coords = target.uv_layers.active.data
        for face in target.polygons:
            visible = face.index >= len(cloth)
            face.material_index = int(visible)
            if visible or fabric.material != data.material:
                pts = [target.vertices[i].co for i in face.vertices]
                _project(bare if visible else fabric, pts, coords, face.loop_indices, HIP,
                         clamp=True, bridge=not visible, open_panel=fabric.top > 1.09)
        target.update()
        _waist_mask(target)
        count = _hide_faces(mesh, range(len(mesh.polygons)))
        print(f"Single tights {side}: {len(cloth)} waist, {len(exposed)} thigh, {count} hidden", flush=True)
        return count, (target, {1: "skin"}, [v.co.copy() for v in target.vertices])
    return None


def _native_tights(scene, objects, inserts, selected, material, continuous):
    """Replace both leg tubes and the folded inner layer with a continuous stocking."""
    if len(selected) != 2 or not all(s.joined for path, s in selected.values()) or len(inserts) > 1:
        return None
    if inserts:
        mesh, roles, points = inserts[0]
        inner = next(o for o in scene.objects if o.type == "MESH" and o.data == mesh)
        top = _abdomen(mesh, roles, points)
    for category, obj, roles, world in objects:
        if category == "shoes" or not obj.find_armature():
            continue
        legs = [_host_leg(obj.data, roles, world, sign) for sign in (1, -1)]
        if not all(legs):
            continue
        # A split inner rim or an empty inner slot must not expose the
        # underlying folds. Use the actual abdomen where available.
        abdomen = _abdomen(obj.data, roles, world)
        if len(abdomen) == 34:
            waist = obj, world, abdomen
        elif inserts and len(top) == 34:
            waist = inner, points, top
        else:
            continue
        # Use a single continuous shell for mixed pairs too. The two sides
        # then share exactly the same positions and weights at the centre.
        def shells():
            for path, sock in sorted(selected.values(), key=lambda item: abs(item[1].top - 1.072)):
                if sock.top <= 1.09 and min(sock.vertices[i].z for f in sock.faces for i in f) < .13:
                    yield path
            # Boot-cut and open-panel garments lack a closed hip or ankle.
            # Transfer their own material onto a continuous in-game base.
            if fallback := continuous():
                yield fallback
        for path in shells():
            data = surface(path, "L", whole=True)
            if obj.get("bp_station"):
                # Keep the fitted legs: their lower edge follows the chosen
                # shoe mask or the original sock inside the loafer.
                faces = [f for f in data.faces if any(data.vertices[i].z > HIP+.001 for i in f)]
                seam = _boundary(world, [list(obj.data.polygons[i].vertices) for i in legs[0] | legs[1]],
                                 .86, .886)
                if not _fit_ring([(data, faces, True)], world, seam, obj):
                    continue
                data = data._replace(faces=faces)
            if not _waist(data, *waist):
                continue
            _relax_waist(data)
            # The shell can come from the right leg or a neutral template.
            # Bind only the two worn fabrics and track its original UVs separately.
            left_path, left = selected["sockL"]
            index = material(obj.data, left.material, left_path, True)
            mat = obj.data.materials[index]
            shell = _weighted_piece(scene, obj, data, data.faces, mat)
            _bisect_crotch(shell, {0: "sock"})
            _waist_mask(shell.data)
            count = 0 if obj.get("bp_station") else _hide_faces(obj.data, legs[0] | legs[1])
            if inserts:
                count += _hide_faces(mesh, range(len(mesh.polygons)))
            print(f"Native tights: {path.stem}, {len(shell.data.polygons)} faces, {count} hidden", flush=True)
            return obj, shell, count, data.material
    return None


def _can_bind(arm, data, faces):
    if not arm or not faces or not len(data.weights) == len(data.normals) == len(data.vertices):
        return False
    return all(data.weights[i] and all(name in arm.data.bones for name, _ in data.weights[i])
               for i in {j for f in faces for j in f})


def _bare_toes(scene, owner, roles, world, sign, ref, cache, exe, pak, material):
    """Use the other native foot on a mixed pair. Keep the shoe shell and its rig."""
    from character import export_mesh_package
    from clothing_fit import SHOE_SOCK_SLOT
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


def _restore_legs(scene, owner, roles, path, cache, shoe_mask, boots):
    """Replace the old shell as a unit. Skin UVs stop at the thigh seam."""
    import bpy
    from paths import bind_material
    skin = surface(path, "L", skin=True, whole=True, shoe_mask=shoe_mask)
    # The mount outfit owns its boots through the 12-vertex calf ring.
    bottom = .348 if boots else 0.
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


def dress_legs(scene, appearance, cache, exe, pak, *, inner_replaced=False, bare_foot_mesh=None,
               detached=None, shoe_mask=0., limb_cuts=None):
    """Replace each selected side from hip through instep, preserving boot cuts and skin weights."""
    import bpy
    from paths import bind_material, material_asset
    custom = appearance.get("studio_socks", {})
    if custom.keys() - {"sockL", "sockR"}:
        raise ValueError("袜子槽位无效")
    if detached:
        # An untouched side still wears the costume fabric. Never modify
        # the saved wardrobe selection when resolving the implicit side.
        custom = {side: custom.get(side, appearance[detached]) for side in ("sockL", "sockR")}
    extend = extend_stockings(appearance)
    selected = {}
    paths = {}
    for slot, part in custom.items():
        key = part.get("parts_name")
        if key:
            if key not in paths:
                paths[key] = donor(key, appearance, cache, exe, pak)
            selected[slot] = paths[key], surface(paths[key], slot[-1])
    joined = [slot for slot, (_, data) in selected.items() if data.joined]
    single = joined[0] if len(joined) == 1 and not inner_replaced else None
    hidden = 0
    objects = []
    inserts = []
    restored = None
    for obj in list(scene.objects):
        category = obj.get("bp_slot")
        if obj.type != "MESH" or category not in ("upper", "lower", "shoes", "underwear"):
            continue
        if obj.get("bp_replaced_legs"):
            continue
        if category == "underwear" and not (extend or joined):
            continue
        mesh = obj.data
        if not mesh.materials or not mesh.uv_layers.active:
            continue
        roles = _sections(mesh, cache)
        if not roles:
            continue
        if category == detached and "sock" in roles.values():
            bare = donor("bdl_naked", appearance, cache, exe, pak)
            world = [obj.matrix_world @ v.co for v in mesh.vertices]
            for side, sign in (("sockL", 1), ("sockR", -1)):
                if custom[side].get("parts_name") != appearance[detached]["parts_name"]:
                    trim = _trim_faces(mesh, roles, world, sign, HIP)
                    if trim:
                        hidden += _hide_faces(mesh, trim)
            obj, count, restored = _restore_legs(scene, obj, roles, bare, cache, shoe_mask,
                                       appearance[detached]["parts_name"] == "bdu_mnt_000_00")
            hidden += count
            mesh, roles = obj.data, {0: "skin"}
        if category == "underwear" and joined and not inner_replaced and not detached:
            for i, mat in enumerate(mesh.materials):
                if mat and "_udp_" in mat.name.lower() and i not in roles:
                    roles[i] = "bridge"
        if custom and category != "shoes" and not (single and category == "underwear"):
            _bisect_crotch(obj, roles)
        world = [obj.matrix_world @ v.co for v in mesh.vertices]
        if category == "underwear":
            inserts.append((mesh, roles, world))
        else:
            objects.append((category, obj, roles, world))

    if detached and not restored:
        raise ValueError("未找到可独立替换的连裤袜网格，请检查服装 MOD")
    pair = None
    # Construct the waist first so a long stocking on the other side
    # can extend to its new leg opening in either orientation.
    for slot in (("sockR", "sockL") if single == "sockR" else ("sockL", "sockR")):
        side = slot[-1]
        sign = 1 if side == "L" else -1
        part = custom.get(slot)
        key = part["parts_name"] if part else None
        source, sock = selected.get(slot, (None, None))
        tights = bool(sock and sock.joined)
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

        if slot == single:
            def template():
                return donor("bdu_spf_002_03", appearance, cache, exe, pak)
            waist = _single_waist(scene, objects, inserts, side, source, template, material, restored)
            if waist:
                count, insert = waist
                hidden += count
                inserts = [insert]
        elif slot == "sockL" and len(joined) == 2 and not inner_replaced:
            def continuous():
                from wardrobe import JOINED_SOCKS
                if all(part.get("parts_name") in JOINED_SOCKS for part in custom.values()):
                    return donor("bdu_spf_002_03", appearance, cache, exe, pak)
            pair = _native_tights(scene, objects, inserts, selected, material, continuous)
            if pair:
                host, shell, count, shell_uv = pair
                hidden += count
                objects.append(("tights", shell, {0: "sock"}, [v.co.copy() for v in shell.data.vertices]))
                inserts.clear()

        def install(owner, layers):
            count = 0
            for data, faces, dye in layers:
                index = material(owner.data, data.material, source, dye)
                _weighted_piece(scene, owner, data, faces, owner.data.materials[index])
                count += len(faces)
            return count

        for category, obj, roles, world in objects:
            mesh = obj.data
            if pair and obj == pair[0] and not obj.get("bp_station"):
                changed += install(obj, _leg_details(source, side, tights=sock))
                hidden += _hide_faces(mesh, _trim_faces(mesh, roles, world, sign, HIP))
                continue
            smooth = []
            foot = category == "shoes"
            if foot and bare_foot_mesh and side in bare_foot_mesh:
                def bare_material():
                    path = donor("bdl_naked", appearance, cache, exe, pak)
                    name = surface(path, side, True).material
                    return mesh.materials[material(mesh, name, path, False)]

                count = _bare_toes(scene, obj, roles, world, sign, bare_foot_mesh[side],
                                   cache, exe, pak, bare_material)
                if count:
                    hidden += count
                    print(f"{slot} native bare toes: {count} sock faces replaced", flush=True)
                    continue
            bare_foot = not part and foot and bool(custom) and "foot" in roles.values()
            if not part and not bare_foot and (not extend or foot or "sock" not in roles.values()):
                continue
            native = [f for f in mesh.polygons if roles.get(f.material_index) == "sock"]
            top = max((world[i].z for f in native for i in f.vertices if sign*world[i].x > 0), default=0)
            if not part and not bare_foot:
                # An implicit pair keeps its authored material, dye and decorative trim.
                if not THIGH <= top < HIP or "skin" not in roles.values():
                    continue
                source = donor(appearance[category]["parts_name"], appearance, cache, exe, pak)
                sock = surface(source, side)
            height = stocking_height(sock.top, extend) if sock else 0
            if category == "tights":
                same = sock.material == shell_uv
            else:
                same = sock and any(mesh.materials[f.material_index].name.split('.')[0] == sock.material for f in native)
            if (not pair and key and key.startswith("bdu_") and not tights and not same and not extend
                    and not foot and obj.find_armature() and any(sock.vertices[i].z < .13 for f in sock.faces for i in f)):
                leg = _host_leg(mesh, roles, world, sign)
                if leg:
                    faces = [f for f in sock.faces if all(sock.vertices[i].z <= HIP+.001 for i in f)]
                    layers = [(sock, faces, True), *_leg_details(source, side)]
                    # Match the upper seam by position so an unrelated MOD
                    # cannot accidentally remove the host's entire thigh.
                    seam = _boundary(world, [list(mesh.polygons[i].vertices) for i in leg], .86, .886)
                    fitted = _fit_ring(layers, world, seam, obj, .00003)
                    if not fitted and max(d.vertices[i].z for d, fs, _ in layers for f in fs for i in f) < .84:
                        # Some dresses end at the preceding 12-point ring.
                        strip = {i for i in leg if all(world[v].z > .80 for v in mesh.polygons[i].vertices)}
                        border = _boundary(world, [list(mesh.polygons[i].vertices) for i in strip], .80, .84)
                        if len(border) == 12 and _fit_ring(layers, world, border, obj):
                            leg -= strip
                            fitted = True
                    # Padded stockings can stand several mm above the leg.
                    tolerance = .010 if sock.top > 1.0 else .006
                    if fitted or _fit_ring(layers, world, seam, obj, tolerance):
                        count = install(obj, layers)
                        changed += count
                        hidden += _hide_faces(mesh, leg | _trim_faces(mesh, roles, world, sign, top))
                        print(f"{slot} native {key}: {count} faces", flush=True)
                        continue
            matched = {}
            if part and not foot and not same and sock and native:
                matched = _matching_uvs(native, world, sign, sock)
            replaced = set()
            if part and not foot and not same and not matched:
                trim = _trim_faces(mesh, roles, world, sign, top)
                if sock and height < THIGH:
                    replaced = _cuff_patch(scene, obj, world, roles, sign, sock, source, side, material, top)
                    # A high boot can leave the entire visible sock in this
                    # fitted patch. Those faces skip the projection loop below.
                    changed += len(replaced)
                # An ordinary short sock or an empty slot can also uncover a
                # raised hem. Restore that band even without a new cuff mesh.
                if (not replaced and height + .12 < top < HIP and "cuff" not in roles.values()
                        and obj.find_armature()):
                    if skin is None:
                        bare = donor("bdl_naked", appearance, cache, exe, pak)
                        skin = surface(bare, side, True)
                    patch = _match_cuff(obj, world, roles, sign, (skin,), min(.09, HIP-top),
                                        .006, exposed_top=top)
                    if patch:
                        replaced = _install_cuff(scene, obj, patch, material, bare)
                trim.update(replaced)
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
            long_pair = not foot and (extend or tights) and height >= THIGH
            transferred = (not foot and not extend and not (same or matched)
                           and THIGH <= height < HIP)
            # A folded cuff cannot be flattened onto an unrelated leg. Reuse
            # the fabric below it without changing the selected hem height.
            plain_cuff = transferred and _split_cuff(sock)
            panels = set()
            if long_pair:
                panels = _leg_panels({
                    f.index: [world[i] for i in f.vertices] for f in mesh.polygons
                    if roles.get(f.material_index) == "skin" and all(sign*world[i].x > 0 for i in f.vertices)
                })
            coords = mesh.uv_layers.active.data
            for face in mesh.polygons:
                role = roles.get(face.material_index)
                if face.index in replaced or role not in ("sock", "cuff", "skin", "foot"):
                    continue
                pts = [world[v] for v in face.vertices]
                if sign * sum(p.x for p in pts) <= 0:
                    continue
                z = sum(p.z for p in pts) / len(pts)
                # A tall boot may include an exposed thigh insert in the
                # same skin material. It is not the replaceable instep.
                if foot and role == "skin" and z > .15:
                    continue
                if bare_foot and role != "foot":
                    continue
                if not part and not bare_foot and role != "skin":
                    continue
                if role == "skin" and not foot:
                    if not long_pair and (same or matched):
                        continue  # Keep the original skin boundary when extension is off.
                    if any(sign * p.x <= 0 for p in pts) or (z > HIP + .0001 and face.index not in panels):
                        continue
                below = _within_hem(pts, height) if transferred else z <= height + .0001
                if sock and not bare_foot and (foot or face.index in panels or below or (tights and role == "sock")):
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
                if foot or (same and role in ("sock", "cuff") and
                            not (category == "tights" and sock.top < 1.0 and z > .74)):
                    continue
                if face.index in matched:
                    for loop, uv in zip(face.loop_indices, matched[face.index]):
                        coords[loop].uv = uv.xy
                    continue
                _project(data, pts, coords, face.loop_indices, height if plain_cuff else max(height, HIP),
                         fill=data is sock and (plain_cuff or (long_pair and sock.top < HIP)),
                         clamp=data is sock and ((transferred and z > height - .16) or (tights and z > HIP)),
                         bridge=tights and data is sock and (top < HIP or category == "tights"),
                         open_panel=category == "tights" and data.top > 1.09)
                if not same and "cuff" in roles.values() and top - .16 <= z <= top + .11:
                    smooth.extend(face.loop_indices)
            if panels and inserts:
                seam = {tuple(round(x, 5) for x in world[i]) for j in panels
                        for i in mesh.polygons[j].vertices if .86 <= world[i].z <= HIP}
                if seam:
                    fabric = mesh.materials[mesh.polygons[next(iter(panels))].material_index]
                    _extend_insert(inserts, sign, seam, fabric, sock, tights)
            if smooth:
                if skin is None:
                    bare = donor("bdl_naked", appearance, cache, exe, pak)
                    skin = surface(bare, side, True)
                _smooth_cuff(obj, world, smooth, skin)
            mesh.update()
        if not changed and key:
            if sock and _sock_hidden(objects, limb_cuts, sign, stocking_height(sock.top, extend)):
                print(f"{slot} {key}: 鞋靴已遮住可替换的袜面，保留选择", flush=True)
                continue
            raise ValueError("当前服装没有可替换的腿部或脚背表面")
        if changed:
            print(f"{slot} {key or '-'}: {changed} faces", flush=True)
    return hidden
