"""Match and smooth native cuffs at stocking-to-skin seams."""
from . import HIP
from .legs import _leg_object
from .surfaces import _split_cuff, surface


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
