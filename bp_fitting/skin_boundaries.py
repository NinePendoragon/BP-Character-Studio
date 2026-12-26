"""Match oppositely wound open skin edges in the common bind frame."""
from collections import defaultdict
from itertools import product
import numpy as np


def skin_joins(pieces, tolerance=0.00002, *, clusters=None, smooth=None):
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
        if clusters is not None:
            clusters.append([(p, corners[p, v]) for p, v in keys])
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
        if smooth is not None:
            smooth.append([(p, corners[p, v]) for p, v in keys])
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


_ANCHOR = "bp_skin_face_anchor"
_BIND_ANCHOR = "bp_skin_bind_anchor"


def _neck_pair(weights):
    """Accept only the same two joints with at most one byte of weight rounding."""
    if not weights or set(weights[0]) not in ({"Neck_J", "Head_J"}, {"Neck_J__offset", "Head_J__offset"}):
        return False
    return _same_weights(weights)


def _same_weights(weights):
    return bool(weights and weights[0]) and all(row.keys() == weights[0].keys() for row in weights) and all(
        np.ptp([row[name] for row in weights]) <= 1/255 + 1e-6 for name in weights[0])


def _mark_neck(ends, key):
    slots = {obj["bp_slot"] for obj, _ in ends}
    if slots not in ({"upper", "head_back"}, {"underwear_upper", "head_back"}):
        return
    weights = [{obj.vertex_groups[g.group].name: g.weight for g in obj.data.vertices[i].groups
                if g.weight > 0} for obj, i in ends]
    if not _neck_pair(weights):
        return
    donor = min((i, obj.name) for obj, i in ends if obj["bp_slot"] != "head_back")
    _mark_binding(ends, key, donor)


def _mark_binding(ends, key, donor):
    for obj, i in ends:
        attrs = obj.data.attributes
        attr = attrs.get(_BIND_ANCHOR) or attrs.new(_BIND_ANCHOR, "INT", "POINT")
        attr.data[i].value = key if (i, obj.name) == donor else -key


def _align_bindings(body):
    # After joining, identically named joints on different rigs have separate
    # proxy bones. Share the donor's proxies as well as its exact bind position.
    mesh = body.data
    attr = mesh.attributes.get(_BIND_ANCHOR)
    if attr is None:
        return
    ids = np.empty(len(mesh.vertices), np.int32)
    attr.data.foreach_get("value", ids)
    mesh.attributes.remove(attr)
    donors = {ids[i]: int(i) for i in np.flatnonzero(ids > 0)}
    for i in np.flatnonzero(ids < 0):
        source = mesh.vertices[donors[-ids[i]]]
        target = mesh.vertices[int(i)]
        target.co = source.co
        for group in [g.group for g in target.groups if g.weight > 0]:
            body.vertex_groups[group].remove([int(i)])
        for group, weight in [(g.group, g.weight) for g in source.groups if g.weight > 0]:
            body.vertex_groups[group].add([int(i)], weight, "REPLACE")
    mesh.update()
    print(f"Aligned {np.count_nonzero(ids < 0)} split skin vertices at {len(donors)} seam points", flush=True)


def _mark_face_anchors(records, clusters):
    """Carry only rigid, matched skin endpoints through Blender's object join."""
    def rigid_head(obj, index):
        groups = [g for g in obj.data.vertices[index].groups if g.weight > 0]
        if len(groups) == 1 and groups[0].weight == 1:
            return obj.vertex_groups[groups[0].group].name
        return None

    for key, cluster in enumerate(clusters, 1):
        ends = []
        for part, corners in cluster:
            obj, loops = records[part][:2]
            if obj["bp_slot"] in {"face_surface", "head_back", "upper", "underwear_upper"}:
                indices = {obj.data.loops[int(loops[i])].vertex_index for i in corners}
                ends.extend((obj, i) for i in indices)
        face = [(obj, i) for obj, i in ends if obj["bp_slot"] == "face_surface"]
        if not face:
            _mark_neck(ends, key)
            continue
        bones = {rigid_head(obj, i) for obj, i in ends}
        if len(bones) != 1 or bones.pop() not in {"Head_J", "Head_J__offset"}:
            continue
        obj, index = face[0]
        ids = obj.data.attributes.get("bp_face_vertex_id")
        if ids is None:
            continue
        anchor = ids.data[index].value
        for obj, i in ends:
            if obj["bp_slot"] != "face_surface":
                attrs = obj.data.attributes
                attr = attrs.get(_ANCHOR) or attrs.new(_ANCHOR, "INT", "POINT")
                attr.data[i].value = anchor


def align_face_seams(body):
    """Share the exact bind position and proxy bone without welding UVs or face IDs."""
    _align_bindings(body)
    mesh = body.data
    anchors = mesh.attributes.get(_ANCHOR)
    if anchors is None:
        return
    ids = np.empty(len(mesh.vertices), np.int32)
    mesh.attributes["bp_face_vertex_id"].data.foreach_get("value", ids)
    lookup = {ids[i]: int(i) for i in np.flatnonzero(ids)}
    anchors.data.foreach_get("value", ids)
    mesh.attributes.remove(anchors)
    for i in np.flatnonzero(ids):
        source = mesh.vertices[lookup[ids[i]]]
        target = mesh.vertices[int(i)]
        target.co = source.co
        old = next(g.group for g in target.groups if g.weight == 1)
        new = next(g.group for g in source.groups if g.weight == 1)
        if old != new:
            body.vertex_groups[old].remove([int(i)])
            body.vertex_groups[new].add([int(i)], 1, "REPLACE")
    mesh.update()
    print(f"Aligned {np.count_nonzero(ids)} rigid head seam vertices", flush=True)


_SHADING = "bp_skin_shading_anchor"


def _mark_body_joins(records, smooth, offset, daylight):
    # The unique, oppositely wound edges have already passed the crease test.
    # Matching names must be compared before joining renames the proxy groups.
    rigs = {obj: obj.find_armature() for obj, *_ in records}
    for key, cluster in enumerate(smooth, 1):
        ends = set()
        for part, corners in cluster:
            obj, loops = records[part][:2]
            ends.update((obj, obj.data.loops[int(loops[j])].vertex_index) for j in corners)
        if daylight:
            for obj, i in ends:
                attrs = obj.data.attributes
                attr = attrs.get(_SHADING) or attrs.new(_SHADING, "INT", "POINT")
                attr.data[i].value = key
        if any(obj["bp_slot"] in {"face_surface", "head_back"} or not rigs[obj] for obj, _ in ends):
            continue
        weights = [{obj.vertex_groups[g.group].name: g.weight for g in obj.data.vertices[i].groups
                    if g.weight > 0} for obj, i in ends]
        if not _same_weights(weights):
            continue
        if any(name not in rigs[obj].data.bones for obj, _ in ends for name in weights[0]):
            continue
        # Share the deformation reference without merging the UV or color data.
        obj, i = min(ends, key=lambda pair: (not rigs[pair[0]].get("bp_master_rig"),
                                             pair[0]["bp_slot"] not in {"upper", "lower"},
                                             pair[0].name, pair[1]))
        _mark_binding(ends, offset + key, (i, obj.name))


def share_shading(mesh, lookup):
    """Sample one skinned normal per smooth join. Facial directions come first."""
    attr = mesh.attributes.get(_SHADING)
    if attr is None:
        return
    ids = np.empty(len(mesh.vertices), np.int32)
    attr.data.foreach_get("value", ids)
    mesh.attributes.remove(attr)
    groups = defaultdict(list)
    for i in np.flatnonzero((ids > 0) & (lookup >= 0)):
        groups[ids[i]].append(i)
    for vertices in groups.values():
        lookup[vertices] = lookup[vertices].min()


def smooth_body_seams(scene):
    records = collect(scene, {"upper","lower","gloves","shoes","underwear","underwear_upper","head_back","face_surface"})
    clusters = []
    smooth = []
    edits, _, edges, angles = skin_joins([(r[3], r[4]) for r in records], clusters=clusters, smooth=smooth)
    if smooth:
        _mark_body_joins(records, smooth, len(clusters), scene.get("bp_creation_daylight"))
    _mark_face_anchors(records, clusters)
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


def align_glove_ring(upper, glove, tolerance=8e-5):
    """Snap only a closed loop of matching skin edges in the common bind frame."""
    from bp_character.face_surface import array
    from bp_character.ear_outline import append_vectors

    def boundary(doc, buf):
        nodes = [n for n in doc["nodes"] if "mesh" in n]
        if (len(nodes) != 1 or len(doc["meshes"]) != 1 or "skin" not in nodes[0]
                or any(k in nodes[0] for k in ("matrix", "scale", "translation", "rotation"))
                or doc["nodes"].index(nodes[0]) not in doc["scenes"][doc.get("scene", 0)]["nodes"]):
            return {}, {}, []
        skin = doc["skins"][nodes[0]["skin"]]
        bind = array(doc, buf, skin["inverseBindMatrices"])
        joints = [(doc["nodes"][j]["name"], tuple(np.round(matrix, 6)))
                  for j, matrix in zip(skin["joints"], bind)]
        positions, weights, edges = {}, defaultdict(set), defaultdict(list)
        for prim in doc["meshes"][0]["primitives"]:
            if "_skin_" not in doc["materials"][prim["material"]]["name"].lower():
                continue
            attrs = prim["attributes"]
            if not {"JOINTS_0", "WEIGHTS_0"} <= attrs.keys() or "JOINTS_1" in attrs:
                return {}, {}, []
            verts = array(doc, buf, attrs["POSITION"])
            ids = array(doc, buf, prim["indices"]).reshape(-1, 3)
            js, ws = (array(doc, buf, attrs[key]) for key in ("JOINTS_0", "WEIGHTS_0"))
            keys = [tuple(v) for v in np.rint(verts.astype(float) * 1e6).astype(int)]
            for i in np.unique(ids):
                k = keys[i]
                positions[k] = verts[i]
                weights[k].add(tuple(sorted((joints[j], float(w)) for j, w in zip(js[i], ws[i]) if w)))
            for a, b, c in ids:
                for i, j in ((a, b), (b, c), (c, a)):
                    edge = keys[i], keys[j]
                    edges[tuple(sorted(edge))].append(edge)
        return positions, weights, [v[0] for v in edges.values() if len(v) == 1]

    up, uw, uedges = boundary(*upper)
    doc, buf = glove
    gp, gw, gedges = boundary(doc, buf)
    if not uedges or not gedges:
        return buf, 0, 0.0
    upper_ends = np.array([[up[b], up[a]] for a, b in uedges])
    neighbours, targets = defaultdict(set), defaultdict(set)
    for a, b in gedges:
        neighbours[a].add(b)
        neighbours[b].add(a)
        distances = np.linalg.norm(upper_ends - [gp[a], gp[b]], axis=2).max(axis=1)
        hits = np.flatnonzero(distances <= tolerance)
        if len(hits) == 1:
            right, left = uedges[hits[0]]
            if uw[left] == gw[a] and uw[right] == gw[b]:
                targets[a].add(left)
                targets[b].add(right)

    replacements = {}
    remaining = set(neighbours)
    upper_edge_set = set(uedges)
    while remaining:
        stack = [remaining.pop()]
        ring = set(stack)
        while stack:
            todo = neighbours[stack.pop()] & remaining
            remaining.difference_update(todo)
            ring.update(todo)
            stack.extend(todo)
        if not all(len(neighbours[k]) == 2 and len(targets[k]) == 1 for k in ring):
            continue
        mapping = {k: next(iter(targets[k])) for k in ring}
        if len(set(mapping.values())) != len(ring) or not all(
                (mapping[b], mapping[a]) in upper_edge_set for a, b in gedges if a in ring):
            continue
        for k, dest in mapping.items():
            if not np.array_equal(gp[k], up[dest]):
                replacements[k] = up[dest]
    if not replacements:
        return buf, 0, 0.0
    binary = bytearray(buf)
    for accessor in {p["attributes"]["POSITION"] for p in doc["meshes"][0]["primitives"]}:
        verts = array(doc, buf, accessor)
        changed = False
        for i, coord in enumerate(np.rint(verts.astype(float) * 1e6).astype(int)):
            target = replacements.get(tuple(coord))
            if target is not None:
                verts[i] = target
                changed = True
        if changed:
            updated = append_vectors(doc, binary, verts, bounds=True)
            for prim in doc["meshes"][0]["primitives"]:
                if prim["attributes"]["POSITION"] == accessor:
                    prim["attributes"]["POSITION"] = updated
    return binary, len(replacements), max(float(np.linalg.norm(v - gp[k])) for k, v in replacements.items())
