"""Share authored skin edges between modular facial patches in the Blender import mesh."""
from collections import defaultdict
from itertools import combinations

import numpy as np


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
