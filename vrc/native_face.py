"""Evaluate face poses on the original inverse binds and all game skin influences."""
import json
import struct

import numpy as np


class FaceSurface:
    def __init__(self, glb):
        from gltf_arrays import array

        magic, version, size, length, kind = struct.unpack_from("<4sIII4s", glb)
        if (magic, version, size, kind) != (b"glTF", 2, len(glb), b"JSON"):
            raise ValueError("Invalid native face GLB")
        doc = json.loads(glb[20:20 + length])
        data = memoryview(glb)[28 + length:]
        nodes = doc["nodes"]
        self.nodes = nodes
        self.local = np.stack([np.array(n.get("matrix", np.eye(4).ravel())).reshape(4, 4).T for n in nodes])
        skin = doc["skins"][0]
        self.joints = skin["joints"]
        self.root = skin["skeleton"]
        self.inverse = array(doc, data, skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
        positions, normals, weights, joints, outlines = [], [], [], [], []
        for primitive in doc["meshes"][0]["primitives"]:
            used = np.unique(array(doc, data, primitive["indices"]))
            attrs = primitive["attributes"]
            def read(key):
                return array(doc, data, attrs[key])[used]
            p = read("POSITION")
            material = doc["materials"][primitive["material"]].get("name", "")
            outlines.append(np.full(len(p), material.startswith("BP outline ")))
            normals.append(read("NORMAL"))
            w = np.zeros((len(p), 8))
            j = np.zeros(w.shape, dtype=np.int32)
            for slot in (0, 1):
                key = "WEIGHTS_" + str(slot)
                if key in attrs:
                    values = read(key)
                    columns = slice(slot * 4, slot * 4 + 4)
                    w[:, columns] = values
                    if doc["accessors"][attrs[key]].get("normalized"):
                        w[:, columns] /= np.iinfo(values.dtype).max
                    j[:, columns] = read("JOINTS_" + str(slot))
            total = w.sum(axis=1)
            if np.any(total <= 0):
                raise ValueError("Unweighted native face vertex")
            positions.append(np.column_stack((p, np.ones(len(p)))))
            weights.append(w / total[:, None])
            joints.append(j)
        self.positions = np.concatenate(positions)
        self.weights = np.concatenate(weights)
        self.indices = np.concatenate(joints)
        self.normals = np.concatenate(normals)
        self.outlines = np.concatenate(outlines)
        self.neutral = self.evaluate({})

    def skin_matrices(self, deltas):
        worlds = np.empty_like(self.local)
        def visit(i, parent):
            node = self.nodes[i]
            matrix = parent @ self.local[i]
            if node["name"] in deltas:
                matrix = matrix @ deltas[node["name"]]
            worlds[i] = matrix
            for child in node.get("children", ()):
                visit(child, matrix)
        visit(self.root, np.eye(4))
        return worlds[self.joints] @ self.inverse

    def evaluate(self, deltas):
        transforms = self.skin_matrices(deltas)
        return np.einsum("vk,vkij,vj->vi", self.weights, transforms[self.indices, :3], self.positions)

    def posed_normals(self, deltas, axes):
        transforms = self.skin_matrices(deltas)[:, :3, :3]
        # Skin the authored normal with the same eight influences as the position.
        n = np.einsum("vk,vkij,vj->vi", self.weights, transforms[self.indices], self.normals)
        n = n @ np.linalg.inv(axes).T
        return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def face_corner_palette(triangles, pixels, *, byte_srgb=False):
    """Sample inside each triangle so a minified chart cannot pick up an adjacent material."""
    height, width = pixels.shape[:2]
    uv = .9 * triangles + .1 * triangles.mean(axis=1, keepdims=True)
    x, y = np.moveaxis(np.floor(uv * [width, height]).astype(int), -1, 0)
    rgb = pixels[y % height, x % width, :3]
    if byte_srgb:
        # Blender exposes normalized bytes for its sRGB bake. The Unity vertex
        # payload is linear, just like a sample of the imported sRGB texture.
        rgb = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
    return rgb


def face_mapping(ids, target, neutral, outlines=None):
    """Fit the per-avatar head transform with explicit source vertex identities."""
    selected = np.flatnonzero(ids > 0)
    source = ids[selected] - 1
    if not len(source) or source.max() >= len(neutral):
        raise ValueError("原始面部顶点编号与角色不匹配")
    ref = np.column_stack((neutral[source], np.ones(len(source))))
    # Outfit-specific line widths can displace the shell before the FBX bake.
    # Fit on the skin and apply the resulting pose deltas to both surfaces.
    fit = np.ones(len(source), bool) if outlines is None else ~outlines[source]
    if not np.any(fit):
        raise ValueError("原始脸缺少用于对齐描边的皮肤顶点")
    transform, _, rank, _ = np.linalg.lstsq(ref[fit], target[selected[fit]], rcond=None)
    error = np.linalg.norm(ref[fit] @ transform - target[selected[fit]], axis=1)
    if rank != 4 or not np.isfinite(error).all() or error.max() > .00025:
        raise ValueError(f"角色静止脸与游戏面部无法对齐，最大偏差 {error.max()*1000:.3f} mm")
    return selected, source, transform[:3]


def recover_opaque_uvs(atlas_uv, native_uv, opacity, groups):
    """Recover uncovered opaque facial triangles from the same material's native UV neighborhood.

    Smart-project can give a folded eyelid less than one texel in neutral. Only
    reuse donor triangles whose interior samples survive bilinear alpha testing.
    Each replacement stays inside a single donor chart, including its edges.
    """
    result = atlas_uv.copy()
    fractions = np.array([(a / 8, b / 8, (8-a-b) / 8)
                          for a in range(9) for b in range(9-a)])
    height, width = opacity.shape

    def coverage(coords):
        xy = coords * [width, height] - .5
        lo = np.floor(xy).astype(int)
        dx, dy = np.moveaxis(xy - lo, -1, 0)
        x, y = np.moveaxis(lo, -1, 0)
        def sample(i, j):
            return opacity[(y + j) % height, (x + i) % width]
        return ((1-dy) * ((1-dx)*sample(0,0) + dx*sample(1,0))
                + dy * ((1-dx)*sample(0,1) + dx*sample(1,1)))

    for indices in groups:
        if not len(indices):
            continue
        uv = atlas_uv[indices]
        valid = np.min(coverage(fractions @ uv), axis=1) >= .99
        if valid.all():
            continue
        src = native_uv[indices]
        donor = np.flatnonzero(valid)
        if not len(donor):
            raise ValueError("面部不透明材质缺少可恢复颜色的图集区域")
        centers = src[donor].mean(axis=1)
        for i in np.flatnonzero(~valid):
            # Use original UV distances, keeping teeth, tongue, lid and cheek
            # colors separate even when those surfaces coincide in 3D.
            score = np.sum((centers - src[i].mean(0))**2, axis=1)
            candidates = donor[np.argsort(score)[:24]]
            corners = src[candidates]
            # Project each source corner to the nearest point in a donor triangle.
            a = corners[:, :1]
            ab, ac = corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
            det = ab[:, 0]*ac[:, 1] - ab[:, 1]*ac[:, 0]
            denom = np.where(abs(det) > 1e-14, det, 1)[:, None]
            rel = src[i] - a
            b = (rel[:,:,0]*ac[:,None,1] - rel[:,:,1]*ac[:,None,0]) / denom
            c = (ab[:,None,0]*rel[:,:,1] - ab[:,None,1]*rel[:,:,0]) / denom
            bary = np.stack((1-b-c, b, c), axis=-1)
            outside = (bary.min(axis=2) < 0) | (abs(det[:,None]) <= 1e-14)
            edges = np.roll(corners, -1, axis=1) - corners
            diff = src[i][None,:,None,:] - corners[:,None,:,:]
            along = np.clip(np.einsum("nvki,nki->nvk", diff, edges)
                            / np.maximum((edges**2).sum(-1)[:,None,:], 1e-20), 0, 1)
            best = ((diff - along[...,None]*edges[:,None])**2).sum(-1).argmin(-1)
            weights = np.take_along_axis(along, best[...,None], axis=2)
            eye = np.eye(3)
            edge_bary = eye[best]*(1-weights) + eye[(best+1)%3]*weights
            bary = np.where(outside[...,None], edge_bary, bary)
            error = ((bary @ corners - src[i])**2).sum(axis=(1,2))
            choice = error.argmin()
            # Leave a margin inside the donor for filtered samples at the seam.
            replacement = (.90*bary[choice] + .10/3) @ uv[candidates[choice]]
            if coverage(fractions @ replacement).min() < .99:
                samples = fractions @ uv[candidates[choice]]
                replacement = np.broadcast_to(samples[coverage(samples).argmax()], (3, 2))
            result[indices[i]] = replacement
    return result


def allocate_face_charts(uv, face_mask, size):
    """Give sub-texel neutral triangles enough samples before baking their original shader."""
    pixels = uv * size
    edges = np.roll(pixels, -1, axis=1) - pixels
    longest = np.linalg.norm(edges, axis=2).max(axis=1)
    twice_area = np.abs(edges[:,0,0]*edges[:,1,1] - edges[:,0,1]*edges[:,1,0])
    thin = np.flatnonzero(face_mask & (twice_area < 4 * longest + 1e-8))
    if not len(thin):
        return uv
    # A 16-pixel triangle with a four-pixel gutter inside each chart.
    cell = 26
    columns = size // cell
    rows = (len(thin) + columns - 1) // columns
    height = rows * cell + 8
    if height >= size:
        raise ValueError("面部纹理区域超过图集可用尺寸")
    result = uv.copy()
    result[:,:,1] *= 1 - height/size
    index = np.arange(len(thin))
    origin = np.column_stack((index % columns * cell + 4,
                              size - height + 8 + index // columns * cell + 4))
    result[thin] = (origin[:,None,:] + [[0,0],[16,0],[0,16]]) / size
    return result


def set_fbx_shape_normals(tree, positions, mapping, surface, poses):
    """Replace Blender's zero-filled FBX shape normals, including normal-only motion."""
    def child(node, tag):
        return next(e for e in node.elems if e.id == tag)

    objects = child(tree, b"Objects").elems
    connections = child(tree, b"Connections").elems
    parents = {c.props[1]: c.props[2] for c in connections if c.props[0] == b"OO"}
    by_id = {o.props[0]: o for o in objects if o.props}
    selected, source, axes = mapping
    neutral = surface.posed_normals({}, axes)
    finished = set()
    checked = set()
    for shape in objects:
        if shape.id != b"Geometry" or shape.props[2] != b"Shape":
            continue
        label = shape.props[1].split(b"\0")[0].decode()
        if label not in poses:
            continue
        channel = parents[shape.props[0]]
        owner = parents[parents[channel]]
        if owner not in checked:
            control = np.asarray(child(by_id[owner], b"Vertices").props[0]).reshape(-1, 3)
            if control.shape != positions.shape or not np.allclose(control, positions, atol=1e-6, rtol=0):
                raise ValueError("FBX 面部控制点与原始形态键次序不一致")
            checked.add(owner)
        normal_delta = surface.posed_normals(poses[label]["deltas"], axes) - neutral
        delta = np.zeros_like(positions, dtype=float)
        delta[selected] = normal_delta[source]
        indices = child(shape, b"Indexes")
        vertex = child(shape, b"Vertices")
        old = np.asarray(indices.props[0])
        ids = np.union1d(old, np.flatnonzero(np.linalg.norm(delta, axis=1) > 1e-6))
        motion = np.zeros((len(ids), 3))
        motion[np.searchsorted(ids, old)] = np.asarray(vertex.props[0]).reshape(-1, 3)
        indices.props[0] = ids.astype(np.int32)
        vertex.props[0] = motion.ravel()
        child(shape, b"Normals").props[0] = delta[ids].ravel()
        child(by_id[channel], b"FullWeights").props[0] = np.full(len(ids), 100.)
        finished.add(label)
    if finished != set(poses):
        raise ValueError("FBX 缺少原始面部形态键：" + ", ".join(sorted(set(poses) - finished)))


def write_fbx_tree(path, tree, version, encoder):
    methods = dict(zip("BCZYILDFRSilfdbc", (
        "bool", "char", "int8", "int16", "int32", "int64", "float64", "float32",
        "bytes", "string", "int32_array", "int64_array", "float32_array", "float64_array",
        "bool_array", "byte_array")))

    def encode(node):
        out = encoder.FBXElem(node.id)
        for fmt, value in zip(node.props_type, node.props):
            getattr(out, "add_" + methods[chr(fmt)])(value)
        out.elems.extend(encode(child) for child in node.elems)
        return out

    from pathlib import Path
    temporary = Path(path).with_suffix(".partial.fbx")
    try:
        with encoder.FBXElem.enable_multithreading_cm():
            output = encode(tree)
        encoder.write(str(temporary), output, version)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
