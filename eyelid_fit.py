"""Keep backed eyelid and inner-brow expression patches switchable on the static character."""
from collections import defaultdict
import re

import numpy as np

from skin_coverage import _fully_covered

GROUP = "BP Upper Lid Overlay"
BROW_GROUP = "BP Inner Brow Overlay"


def components(points, faces):
    # UV seams may split an island into several sets of vertex indices.
    ids = np.unique(np.round(points, 6), axis=0, return_inverse=True)[1].ravel()
    parent = np.arange(ids.max() + 1)

    def root(i):
        while i != parent[i]:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in ids[faces]:
        parent[root(b)] = parent[root(c)] = root(a)
    groups = defaultdict(list)
    for i, a in enumerate(ids[faces[:, 0]]):
        groups[root(a)].append(i)
    return groups.values()


def covered_in_view(patch, support, *, max_depth=.006):
    # Intersect each patch triangle with nearby front-facing skin in projected
    # barycentric space. Every part of the footprint needs supporting skin.
    a, b, c = support.transpose(1, 0, 2)
    ab, ac = b - a, c - a
    area = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
    front = area > 1e-12
    if not front.any():
        return False
    a, ab, ac, area = a[front], ab[front], ac[front], area[front]
    for tri in patch:
        delta = tri[:, None, :] - a
        u = (delta[:, :, 0] * ac[:, 1] - delta[:, :, 1] * ac[:, 0]) / area
        v = (ab[:, 0] * delta[:, :, 1] - ab[:, 1] * delta[:, :, 0]) / area
        depth = delta[:, :, 2] - u * ab[:, 2] - v * ac[:, 2]
        constraints = np.stack((u+1e-5, v+1e-5, 1.00001-u-v,
                                max_depth-depth, max_depth+depth), axis=2)
        if not _fully_covered(constraints.transpose(1, 2, 0)):
            return False
    return True


def overlay_vertices(points, faces, influences, *, inner_brow=False):
    """Select detached expression islands backed by continuous facial skin."""
    patches = []
    support = []
    for group in components(points, faces):
        tris = faces[group]
        vertices = np.unique(tris)
        bones = set().union(*(influences[i] for i in vertices))
        if any("_eyelid_down" in b for b in bones):
            support.extend(group)
            continue
        if inner_brow:
            brow_bones = bones - {"Head_J", "Head_J__offset"}
            if brow_bones in ({"L_eyeblow_inner"}, {"R_eyeblow_inner"}):
                patches.append((vertices, tris))
            continue
        for side in ("L", "R"):
            lid = re.compile(side + r"_(?:eyerush_(?:root|mid|tips)|eyeblow\d+|eyelid_up\d+)")
            head = {"Head_J", "Head_J__offset"}
            upper_lid = ({side+"_eyerush_root", side+"_eyerush_mid"} <= bones and
                         all(b in head or lid.fullmatch(b) for b in bones))
            if upper_lid:
                patches.append((vertices, tris))
    selected = []
    if support:
        skin = points[faces[support]]
        for vertices, tris in patches:
            patch = points[tris]
            # Front and both three-quarter views in head-aligned bind coordinates.
            for angle in ((0, -30, 30, -45, 45) if inner_brow else (0, -30, 30)):
                c, s = np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle))
                view = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
                # At oblique angles the ray can hit the opposite slope of the
                # nose bridge. The frontal test still requires adjacent skin.
                max_depth = .012 if inner_brow and angle else .006
                if not covered_in_view(patch @ view, skin @ view, max_depth=max_depth):
                    break
            else:
                selected.extend(vertices.tolist())
    return selected


def mark_face_overlays(obj):
    mesh = obj.data
    mesh.calc_loop_triangles()
    points = np.array([tuple(obj.matrix_world @ v.co) for v in mesh.vertices])[:, [0, 2, 1]]
    points[:, 2] *= -1
    weights = [{obj.vertex_groups[g.group].name for g in v.groups if g.weight > 0}
               for v in mesh.vertices]
    selected = {GROUP: [], BROW_GROUP: []}
    for i, mat in enumerate(mesh.materials):
        if not mat or "_skin_" not in mat.name.lower():
            continue
        faces = np.array([tuple(t.vertices) for t in mesh.loop_triangles if t.material_index == i])
        if len(faces):
            selected[GROUP].extend(overlay_vertices(points, faces, weights))
            selected[BROW_GROUP].extend(overlay_vertices(points, faces, weights, inner_brow=True))
    for name, indices in selected.items():
        if indices:
            group = obj.vertex_groups.new(name=name)
            group.add(indices, 1., "REPLACE")
            print(f"{name}: {len(indices)} overlay vertices above continuous skin", flush=True)


def mask_face_overlays(body):
    for group, label in ((GROUP, "上眼睑"), (BROW_GROUP, "眉心")):
        if body.vertex_groups.get(group) is not None:
            modifier = body.modifiers.new(f"静态预览 · 隐藏{label}重叠层", "MASK")
            modifier.vertex_group = group
            modifier.invert_vertex_group = True
