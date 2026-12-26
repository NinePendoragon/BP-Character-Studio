"""Resolve facial rest poses and fit the selected eyelids in bind space."""
from bp_assets.paths import warn


# Source primitive indices, before joining skin patches or splitting UVs.
# The sclera uses the mouth atlas, but only in the eye mesh. Never apply
# these offsets to a mouth part or to a different revision of the topology.
_CORNER_LAYOUTS = {
    ("SK_CH_F100_eye_01_004", "M_CH_skin_F100_fac_01"): (552, "f00f508093472654"),
    ("SK_CH_F300_eye_02_005", "M_CH_skin_F300_fac_02"): (600, "098f202c3e23b056"),
    ("SK_CH_F300_eye_02_005", "M_CH_F000_mouth"): (339, "0a80578e4523aea1"),
}


def fit_eye_corners(mesh, material, positions, indices):
    """Fit local copies before axis conversion, preserving vertex order and weights."""
    import hashlib
    import numpy as np

    layout = _CORNER_LAYOUTS.get((mesh, material))
    if layout is None:
        return indices
    signature = hashlib.sha256(indices.astype("<u4", copy=False).tobytes()).hexdigest()[:16]
    if (len(positions), signature) != layout:
        warn(f"{mesh} / {material}：眼部网格布局已变更，跳过该分区的眼角微调")
        return indices

    if material == "M_CH_F000_mouth":
        # Two rigid supports per side protrude through the moving outer fold.
        # Local +Z points out of the face. Leave the moving sclera rim intact.
        positions[[290, 334], 2] -= .0015
        positions[[156, 71], 2] -= .0007
        return indices

    # Close the three-edge openings with the opposite winding to their rims.
    # F300's inner openings share a vertex with another boundary loop.
    if mesh == "SK_CH_F100_eye_01_004":
        caps = ((67, 74, 64), (430, 416, 412))
    else:
        caps = ((360, 212, 377), (433, 592, 593))
        # Local +X is up. Give the folded skin a little overlap on tight
        # closures without moving the visible lash line in the neutral pose.
        positions[[527, 528, 297, 298]] += (.00065, 0, .000325)
    return np.concatenate((indices.ravel(), np.asarray(caps, dtype=indices.dtype).ravel())).reshape(-1, 1)


def neutral_poses(packages, cache, exe, pak):
    from bp_character.face_shape import pose_asset, read_poses

    # A mouth mesh is authored slightly open. Use the selected part's
    # PoseAsset for its closed rest pose, including teeth variants that
    # share a pose library but have different geometry.
    tracks, sources = {}, {}
    for slot, field, label in (("eye", "FacialPoseAssetEye", "E_def"),
                               ("brow", "FacialPoseAssetBrow", "B_def"),
                               ("mouth", "FacialPoseAssetMouth", "M_def")):
        part = packages.get(slot)
        if not part:
            continue
        try:
            asset = pose_asset(part, cache, exe, pak, field)
            if asset is None:
                warn(f"{part} 未指定 {field}，保留该部件的绑定姿势")
                continue
            poses = read_poses(asset)
            if label not in poses:
                raise ValueError(f"{asset.stem} 缺少 {label}")
        except (OSError, ValueError) as exc:
            warn(f"无法读取 {part} 的常态表情：{exc}")
            continue
        tracks[slot] = poses[label]
        sources[slot] = f"{asset.stem}/{label}"
    return tracks, sources


def orbital_layers(nodes, neutral):
    # Branch filters from AB_Common_Face. PoseAssets can also contain mouth,
    # tongue and wrinkle tracks, including the same track in multiple assets.
    for slot, roots in (("eye", {"L_eye_root", "R_eye_root"}),
                        ("brow", {"eyeblow_center", "L_eyeblow_root", "R_eyeblow_root"})):
        if slot not in neutral:
            continue
        pending = [node for node in nodes if node["name"] in roots]
        active = {}
        while pending:
            node = pending.pop()
            name = node["name"]
            if name in neutral[slot]:
                active[name] = neutral[slot][name]
            pending.extend(nodes[i] for i in node.get("children", []))
        yield active
    if "mouth" in neutral:
        # AB_Common_Face filters the eye/brow overlays. The mouth PoseAsset
        # also animates bones outside the lip hierarchy (nose and cheek).
        names = {n["name"] for n in nodes}
        yield {name: delta for name, delta in neutral["mouth"].items() if name in names}


def upper_lid_shading(values, indices, bone_names):
    """Match a backed upper-lid island's shading to its own supporting eye skin."""
    from collections import defaultdict
    import re
    import numpy as np

    points = values["POSITION"]
    faces = indices.reshape(-1, 3)
    mask = np.zeros(len(points), dtype="<f4")
    # Rejoin UV splits across a full edge. Some lids touch the supporting
    # skin at a single coincident point, which must not weld the two islands.
    ids = np.unique(points.round(6), axis=0, return_inverse=True)[1].ravel()
    parent = np.arange(len(points))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    edges = {}
    for a, b, c in faces:
        parent[root(b)] = parent[root(c)] = root(a)
        for i, j in ((a, b), (b, c), (c, a)):
            x, y = ids[i], ids[j]
            if x != y:
                edge = (min(x, y), max(x, y))
                parent[root(edges.setdefault(edge, i))] = root(i)
    groups = defaultdict(list)
    for i, vertex in enumerate(faces[:, 0]):
        groups[root(vertex)].append(i)

    support, islands = [], []
    for group in groups.values():
        vertices = np.unique(faces[group])
        bones = set()
        for suffix in ("0", "1"):
            if "JOINTS_" + suffix in values:
                weights = values["WEIGHTS_" + suffix][vertices]
                joints = values["JOINTS_" + suffix][vertices]
                bones.update(bone_names[i] for i in np.unique(joints[weights > 0]))
        if any("_eyelid_down" in name for name in bones):
            support.extend(group)
        else:
            local = bones - {"Head_J", "Head_J__offset"}
            for side in ("L_", "R_"):
                # The native secondary weights include side lids, centre
                # brows and, on some lash folds, iris/highlight controls.
                pattern = side + (r"(?:eyerush_(?:root|mid|tips)|eyelid_(?:up|side)\d+|"
                                  r"eyeblow(?:\d+|_c)|eyelash_up\d+|iris|eye_highlight\d+)")
                # Mirrored lids can share a few influences with the opposite lash root.
                opposite = "R_" if side == "L_" else "L_"
                if {side+"eyerush_mid", side+"eyerush_root"} <= local and all(
                        re.fullmatch(pattern, name) or re.fullmatch(opposite + r"(?:eyerush_root|eyelid_up\d+)", name)
                        for name in local):
                    islands.append(vertices)
                    break
    if not support or not islands:
        return mask
    triangles = faces[support]
    a, b, c = points[triangles].astype(float).transpose(1, 0, 2)
    ab, ac = b - a, c - a
    area = ab[:, 0]*ac[:, 1] - ab[:, 1]*ac[:, 0]
    front = area > 1e-12
    a, ab, ac, area, triangles = a[front], ab[front], ac[front], area[front], triangles[front]
    for vertices in islands:
        if not len(triangles):
            break
        delta = points[vertices, None] - a
        u = (delta[..., 0]*ac[:, 1] - delta[..., 1]*ac[:, 0]) / area
        v = (ab[:, 0]*delta[..., 1] - ab[:, 1]*delta[..., 0]) / area
        bary = np.stack((1-u-v, u, v), axis=-1)
        gap = abs(delta[..., 2] - u*ab[:, 2] - v*ac[:, 2])
        gap[bary.min(axis=-1) < -1e-5] = np.inf
        row = np.arange(len(vertices))
        hit = gap.argmin(axis=1)
        # Accept the entire island only if backed by adjacent skin in bind space (metres).
        if np.any(gap[row, hit] > .006):
            continue
        normals = np.einsum("vi,vij->vj", bary[row, hit], values["NORMAL"][triangles[hit]])
        length = np.linalg.norm(normals, axis=1, keepdims=True)
        if np.all(length > 1e-6):
            values["NORMAL"][vertices] = normals / length
            mask[vertices] = 1
    return mask
