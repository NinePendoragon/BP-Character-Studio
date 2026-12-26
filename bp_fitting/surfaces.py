"""Read native leg surfaces, select panels and transfer stocking UVs."""
import json
from typing import NamedTuple

from . import HIP, THIGH, _CENTER_EPS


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
    from bp_assets.gltf_arrays import array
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
            from bp_fitting.clothing_fit import _limb_vertices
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
