"""Resolve the ordinary eye and brow poses for the selected game parts."""
from paths import warn


def neutral_poses(packages, cache, exe, pak):
    from face_shape import pose_asset, read_poses

    tracks, sources = {}, {}
    for slot, field, label in (("eye", "FacialPoseAssetEye", "E_def"),
                               ("brow", "FacialPoseAssetBrow", "B_def")):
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
    # Treat UV splits as connected when classifying the original eye section.
    ids = np.unique(points.round(6), axis=0, return_inverse=True)[1].ravel()
    parent = np.arange(len(points))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in ids[faces]:
        parent[root(b)] = parent[root(c)] = root(a)
    groups = defaultdict(list)
    for i, vertex in enumerate(ids[faces[:, 0]]):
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
                pattern = side + r"(?:eyerush_(?:root|mid|tips)|eyelid_up\d+|eyeblow\d+)"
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
