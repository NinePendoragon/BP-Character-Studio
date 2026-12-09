"""Match oppositely wound open skin edges in the common bind frame."""
from collections import defaultdict
from itertools import product
import numpy as np


def skin_joins(pieces, tolerance=0.00002):
    """Return per-corner normals, matched endpoints and measurements in world space."""
    buckets = defaultdict(list)
    boundaries = []
    positions = []
    corners = defaultdict(list)
    groups = {}
    neighbours = defaultdict(list)
    for part, (triangles, normals) in enumerate(pieces):
        points = triangles.reshape(-1, 3)
        _, first, inverse = np.unique(np.rint(points * 1e6).astype(np.int64), axis=0,
                                      return_index=True, return_inverse=True)
        positions.append(points[first])
        ids = inverse.reshape(-1, 3)
        edges = np.stack((ids, np.roll(ids, -1, axis=1)), axis=-1).reshape(-1, 2)
        _, indices, counts = np.unique(np.sort(edges, axis=1), axis=0,
                                       return_index=True, return_counts=True)
        for start, end in edges[indices[counts == 1]]:
            if start == end:
                continue
            pair = positions[part][[start, end]]
            cell = tuple(np.floor(pair.mean(0) / tolerance).astype(int))
            for step in product((-1, 0, 1), repeat=3):
                for index in buckets[tuple(x+y for x,y in zip(cell, step))]:
                    other, left, right = boundaries[index]
                    if other == part:
                        continue
                    gap = np.linalg.norm(pair - positions[other][[right, left]], axis=1).max()
                    if gap <= tolerance:
                        neighbours[index].append((len(boundaries), gap))
                        neighbours[len(boundaries)].append((index, gap))
            buckets[cell].append(len(boundaries))
            boundaries.append((part, start, end))
        for corner, vertex in enumerate(ids.flat):
            corners[part, vertex].append(corner)

    matched = []
    for index, options in neighbours.items():
        if len(options) != 1:
            continue
        other, gap = options[0]
        if other <= index or len(neighbours[other]) != 1:
            continue
        p, a, b = boundaries[index]
        q, c, d = boundaries[other]
        for left, right in (((p,a),(q,d)), ((p,b),(q,c))):
            union = groups.get(left, {left}) | groups.get(right, {right})
            for key in union:
                groups[key] = union
        matched.append((p,q,float(gap)))

    edits = [dict() for _ in pieces]
    protected = [set() for _ in pieces]
    angles = []
    for cluster in set(map(frozenset, groups.values())):
        keys = sorted(cluster)
        for p, v in keys:
            protected[p].update(corners[p, v])
        sides = [np.unique(pieces[p][1].reshape(-1,3)[corners[p,v]], axis=0) for p,v in keys]
        unit = np.concatenate(sides)
        lengths = np.linalg.norm(unit,axis=1)
        if lengths.min() < 1e-8:
            continue
        unit = unit / lengths[:,None]
        cosine = float(np.min(unit @ unit.T))
        if cosine < 0.94:  # Preserve authored creases and opposing sheets.
            continue
        angle = np.degrees(np.arccos(np.clip(cosine, -1, 1)))
        angles.append(float(angle))
        normal = np.mean([side.mean(axis=0) for side in sides], axis=0)
        normal /= np.linalg.norm(normal)
        if angle > 0.05:
            for p, v in keys:
                edits[p].update(dict.fromkeys(corners[p, v], normal))
    return edits, protected, matched, angles


def collect(scene, slots):
    result = []
    for obj in scene.objects:
        if obj.type != "MESH" or obj.get("bp_slot") not in slots:
            continue
        mesh = obj.data
        mesh.calc_loop_triangles()
        skin = {i for i, mat in enumerate(mesh.materials) if mat and "_skin_" in mat.name.lower()}
        loops = np.asarray([tuple(t.loops) for t in mesh.loop_triangles if t.material_index in skin])
        if not loops.size:
            continue
        world = np.asarray(obj.matrix_world)
        vertices = np.array([tuple(v.co) for v in mesh.vertices])
        indices = np.array([x.vertex_index for x in mesh.loops])[loops]
        positions = vertices[indices] @ world[:3,:3].T + world[:3,3]
        local = np.array([tuple(n.vector) for n in mesh.corner_normals])
        normals = local[loops] @ np.linalg.inv(world[:3,:3])
        normals /= np.maximum(np.linalg.norm(normals, axis=-1, keepdims=True), 1e-15)
        result.append((obj, loops.ravel(), local, positions, normals))
    return result


def protected_inner_edges(scene):
    records = collect(scene, {"underwear", "lower"})
    _, protected, _, _ = skin_joins([(r[3],r[4]) for r in records])
    return {obj: {obj.data.loops[int(loops[i])].vertex_index for i in corners}
            for (obj, loops, _, _, _), corners in zip(records, protected)
            if obj["bp_slot"] == "underwear"}


def smooth_body_seams(scene):
    records = collect(scene, {"upper","lower","gloves","shoes","underwear","head_back","face_surface"})
    edits, _, edges, angles = skin_joins([(r[3],r[4]) for r in records])
    max_error = 0.0
    for (obj, loops, local, _, _), change in zip(records, edits):
        if not change:
            continue
        indices = list(change)
        target_world = np.array(list(change.values()))
        world = np.asarray(obj.matrix_world)[:3, :3]
        normals = target_world @ world
        normals /= np.linalg.norm(normals, axis=1, keepdims=True)
        local[loops[indices]] = normals
        mesh = obj.data
        mesh.normals_split_custom_set(local.tolist())
        mesh.update()
        stored = np.array([tuple(mesh.corner_normals[int(i)].vector) for i in loops[indices]])
        stored = stored @ np.linalg.inv(world)
        stored /= np.maximum(np.linalg.norm(stored, axis=1, keepdims=True), 1e-15)
        agreement = np.einsum("ij,ij->i", stored, target_world)
        error = np.degrees(np.arccos(np.clip(agreement, -1, 1)))
        max_error = max(max_error, float(error.max()))
    scene["bp_matched_skin_edges"] = len(edges)
    scene["bp_skin_edge_max_gap_mm"] = max((e[2] for e in edges), default=0) * 1000
    scene["bp_skin_seam_max_angle_before_deg"] = max(angles, default=0)
    scene["bp_skin_seam_max_normal_error_deg"] = max_error
    gap = scene["bp_skin_edge_max_gap_mm"]
    print(f"Skin seams: {len(edges)} matched edges, max gap {gap:.4f} mm, "
          f"{sum(map(len, edits))} adjusted corners, max stored normal error {max_error:.3f} deg",
          flush=True)
