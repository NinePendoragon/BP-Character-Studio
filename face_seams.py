"""Share authored skin edges between modular facial patches in the Blender import mesh."""
from collections import defaultdict
from itertools import combinations

import numpy as np


def match_nose_patch_rim(values, indices, *, coverage=None):
    """Match lighting at the open rim of an authored, skin-backed nose patch."""
    colors = values.get("_BP_FACE_COLOR")
    if colors is None:
        return 0
    faces = indices.reshape(-1, 3)
    blue = colors[faces, 2]
    patch = faces[(blue == 0).all(axis=1)]
    skin = faces[(blue == 1).all(axis=1)]
    if not len(patch) or not len(skin):
        return 0

    points, normals = values["POSITION"], values["NORMAL"]
    used, local = np.unique(patch.ravel(), return_inverse=True)
    # UV splits inside the patch are not open edges.
    _, ids = np.unique(points[used].round(6), axis=0, return_inverse=True)
    triangles = ids.ravel()[local.ravel()].reshape(-1, 3)
    edges = np.stack((triangles, np.roll(triangles, -1, axis=1)), axis=-1).reshape(-1, 2)
    edges, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
    rim = np.isin(ids.ravel(), edges[counts == 1].ravel())
    if not rim.any():
        return 0

    # In body bind coordinates +Z is forward. Require the *whole* patch to
    # sit on front-facing nose skin within 1 mm, including its interior.
    a, b, c = points[skin].transpose(1, 0, 2)
    ab, ac = b-a, c-a
    area = ab[:, 0]*ac[:, 1] - ab[:, 1]*ac[:, 0]
    valid = area > 1e-12
    if not valid.any():
        return 0
    skin, a, ab, ac, area = (x[valid] for x in (skin, a, ab, ac, area))
    delta = points[used, None] - a
    u = (delta[..., 0]*ac[:, 1] - delta[..., 1]*ac[:, 0]) / area
    v = (ab[:, 0]*delta[..., 1] - ab[:, 1]*delta[..., 0]) / area
    bary = np.stack((1-u-v, u, v), axis=-1)
    gap = delta[..., 2] - u*ab[:, 2] - v*ac[:, 2]
    # The two rim corners of M100_nos_01_001 sit 0.029 mm inside the
    # backing skin. Permit a shallow overlap only at open edges. Keep the
    # interior on the outside and select the closest overlapping triangle.
    lower = np.where(rim[:, None], -5e-5, -1e-6)
    gap[(bary.min(axis=-1) < -1e-5) | (gap < lower)] = np.inf
    hit = np.abs(gap).argmin(axis=1)
    depth = gap[np.arange(len(used)), hit]
    if np.any(depth > .001) or not np.any(depth >= 0):
        return 0
    weights = bary[np.flatnonzero(rim), hit[rim]]
    matched = np.einsum("vi,vij->vj", weights, normals[skin[hit[rim]]])
    lengths = np.linalg.norm(matched, axis=1)
    if (lengths < 1e-6).any() or (np.sum(matched * normals[used[rim]], axis=1) <= 0).any():
        return 0
    normals[used[rim]] = matched / lengths[:, None]
    if coverage is not None:
        # Preserve the full island, including UV splits and interior points.
        coverage[used] = 1
    return int(rim.sum())


def join_patches(patches):
    # Each patch has the same material and attribute layout. Blender generates its
    # own tangents from loop UVs and normals and does not import glTF tangents.
    attrs = {k: np.concatenate([values[k] for _, values, _ in patches])
             for k in patches[0][1] if k != "TANGENT"}
    positions = attrs["POSITION"]
    # UModel's independently quantized bind frames can disagree by a few microns.
    tolerance = 0.000005
    boundaries = []
    triangles = []
    start = 0
    for slot, values, indices in patches:
        faces = indices.reshape(-1, 3).astype(np.int64) + start
        triangles.append(faces)
        edges = np.stack((faces, np.roll(faces, -1, axis=1)), axis=-1).reshape(-1, 2)
        _, first, counts = np.unique(np.sort(edges, axis=1), axis=0, return_index=True,
                                     return_counts=True)
        boundaries.append((slot, edges[first[counts == 1]]))
        start += len(values["POSITION"])

    parent = np.arange(len(positions))

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def compatible(i, j):
        for k, v in attrs.items():
            if k in ("JOINTS_0", "JOINTS_1"):
                weights = attrs["WEIGHTS_" + k[-1]][i]
                if not np.array_equal(v[i][weights != 0], v[j][weights != 0]):
                    return False
            elif k == "POSITION":
                if np.linalg.norm(v[i] - v[j]) > tolerance:
                    return False
            elif k == "NORMAL":
                if not np.allclose(v[i], v[j], atol=1e-6, rtol=0):
                    return False
            elif not np.array_equal(v[i], v[j]):
                return False
        return True

    candidates = defaultdict(list)
    for (s, left), (t, right) in combinations(boundaries, 2):
        if s == t:
            continue
        reverse = positions[right[:, ::-1]]
        for a, b in left:
            delta = reverse - positions[[a, b]]
            hits = np.flatnonzero(np.sum(delta * delta, axis=2).max(axis=1) <= tolerance**2)
            for hit in hits:
                c, d = right[hit]
                candidates[a, b].append((c, d))
                candidates[c, d].append((a, b))
    for (a, b), options in candidates.items():
        if len(options) != 1:
            continue
        c, d = options[0]
        if (a, b) >= (c, d) or len(candidates[c, d]) != 1:
            continue
        for i, j in ((a, d), (b, c)):
            if compatible(i, j):
                parent[root(j)] = root(i)

    faces = np.concatenate(triangles)
    ids = np.array([root(i) for i in range(len(positions))])
    used, mapped = np.unique(ids[faces.ravel()], return_inverse=True)
    shared = len(np.unique(faces)) - len(used)
    return {k: v[used] for k, v in attrs.items()}, mapped.astype("<u4").reshape(-1, 1), shared
