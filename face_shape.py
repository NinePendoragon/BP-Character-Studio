"""Rebuild the AB_Common_Face character-creation DFM additive poses."""
import math
import struct
from pathlib import Path

import numpy as np
from part_presets import extract, fname, names_from_header


def pose_asset(appearance, cache, exe, pak):
    folder = cache / "body-shape"
    folder.mkdir(exist_ok=True)
    db = "DT_CharaPartsDB"
    table = extract([db], folder, exe, pak).get(db)
    if table is None:
        raise ValueError(f"Missing {db}")
    head = table.read_bytes()
    ns = names_from_header(head)
    data = table.with_suffix(".uexp").read_bytes()
    key = appearance.get("face", {}).get("parts_name")
    if not key:
        return None
    # Walk just the selected row; a null body variant uses the same-sex base.
    if key not in ns:
        return None
    row = data.find(fname(ns, key) + fname(ns, "bForceAddCharaCreateViewerList"))
    if row < 0:
        return None
    pos = row + 8
    refs = {}
    while True:
        field, number = struct.unpack_from("<ii", data, pos)
        if number or not 0 <= field < len(ns):
            raise ValueError("Invalid face part row")
        if ns[field] == "None":
            break
        kind = ns[struct.unpack_from("<i", data, pos + 8)[0]]
        size, index = struct.unpack_from("<ii", data, pos + 16)
        pos += 24 + {"EnumProperty": 8, "BoolProperty": 1, "ByteProperty": 8}.get(kind, 0)
        pos += 1 + (16 if data[pos] else 0)
        if size < 0 or pos + size > len(data) or index:
            raise ValueError("Invalid face part property")
        if kind == "ObjectProperty" and size == 4:
            refs[ns[field]], = struct.unpack_from("<i", data, pos)
        pos += size
    sex = ("M", "F")[appearance["gender"]]
    body_type = appearance.get("body_type")
    variant = (f"{sex}{(body_type - 1) % 6}00" if isinstance(body_type, int) and 1 <= body_type <= 12
               else sex + "000")
    ref = refs.get(variant) or refs.get(sex + "000")
    if not ref:
        return None
    from body_shape import import_name
    part = import_name(head, ns, ref)
    cp = extract([part], folder, exe, pak).get(part)
    if cp is None:
        raise ValueError(f"Missing {part}")
    ns = names_from_header(cp.read_bytes())
    if "FacialPoseAssetDfm" not in ns:
        return None
    tag = fname(ns, "FacialPoseAssetDfm") + fname(ns, "SoftObjectProperty")
    data = cp.with_suffix(".uexp").read_bytes()
    name, number = struct.unpack_from("<ii", data, data.index(tag) + 25)
    if not 0 <= name < len(ns) or number:
        raise ValueError(f"Invalid FacialPoseAssetDfm in {part}")
    asset = Path(ns[name]).name.split(".")[0]
    path = extract([asset], folder, exe, pak).get(asset)
    if path is None:
        raise ValueError(f"Missing {asset} for {part}")
    return path


def read_poses(path):
    ns = names_from_header(path.read_bytes())
    d = path.with_suffix(".uexp").read_bytes()

    def locate(key, kind, start=0):
        return d.index(fname(ns, key) + fname(ns, kind), start)

    def count(pos):
        value, = struct.unpack_from("<i", d, pos)
        if not 0 <= value <= 4096:
            raise ValueError("Invalid DFM array count")
        return value

    def names(first, length):
        result = []
        for idx, num in struct.iter_unpack("<ii", d[first:first + 8 * length]):
            if not 0 <= idx < len(ns) or num:
                raise ValueError("Invalid DFM track name")
            result.append(ns[idx])
        return result

    if not d[locate("bAdditivePose", "BoolProperty") + 24]:
        raise ValueError("Expected additive facial poses")
    base, = struct.unpack_from("<i", d, locate("BasePoseIndex", "IntProperty") + 25)
    pos = locate("PoseNames", "ArrayProperty") + 33
    labels = names(pos + 53, count(pos))
    pos = locate("Tracks", "ArrayProperty") + 33
    tracks = names(pos + 4, count(pos))
    pos = locate("Poses", "ArrayProperty") + 33
    if count(pos) != len(labels) or not 0 <= base < len(labels) or labels[base] != "BindPose":
        raise ValueError("Unexpected DFM base pose")
    pos += 53
    poses = {}
    for label in labels:
        head = locate("LocalSpacePose", "ArrayProperty", pos)
        end = head + 33 + struct.unpack_from("<i", d, head + 16)[0]
        pos = head + 86
        transforms = []
        for _ in range(count(head + 33)):
            values = {}
            while d[pos:pos+8] != fname(ns, "None"):
                if pos + 49 > end:
                    raise ValueError("Invalid facial transform extent")
                field = ns[struct.unpack_from("<i", d, pos)[0]]
                size, = struct.unpack_from("<i", d, pos + 16)
                if field not in {"Rotation", "Translation", "Scale3D"} or size != (16 if field == "Rotation" else 12):
                    raise ValueError(f"Unexpected transform field {field}")
                values[field] = np.array(struct.unpack_from("<" + "f" * (size // 4), d, pos + 49))
                pos += 49 + size
            pos += 8
            transforms.append(values)
        if pos != end:
            raise ValueError("Incorrect facial transform array size")
        pos = locate("TrackToBufferIndex", "MapProperty", pos) + 41
        if count(pos):
            raise ValueError("Unexpected removed DFM tracks")
        n = count(pos + 4)
        pos += 8
        if label != labels[base]:
            if n != len(transforms):
                raise ValueError("Facial track/transform count mismatch")
            mapped = {}
            for track, idx in struct.iter_unpack("<ii", d[pos:pos+8*n]):
                if not 0 <= track < len(tracks) or not 0 <= idx < len(transforms):
                    raise ValueError("Invalid facial track index")
                mapped[tracks[track]] = transforms[idx]
            poses[label] = mapped
        pos += 8*n
    return poses


def rotation(q):
    x, y, z, w = q / np.linalg.norm(q)
    return np.array([[1-2*(y*y+z*z), 2*(x*y-w*z), 2*(x*z+w*y)],
                     [2*(x*y+w*z), 1-2*(x*x+z*z), 2*(y*z-w*x)],
                     [2*(x*z-w*y), 2*(y*z+w*x), 1-2*(x*x+y*y)]])


def apply_poses(nodes, appearance, poses):
    # UE local -> UModel glTF local. Additive translations are in the parent's
    # frame, rotations pre-multiply the current local rotation, scale is additive.
    swap = np.eye(3)[[0, 2, 1]]
    targets = {node["name"]:node for node in nodes if "matrix" in node}
    changed = set()
    for field, category in (("eye_angle", "E"), ("eyebrow_angle", "B")):
        amount = appearance.get(field, 0)
        if not isinstance(amount, (float, int)) or not math.isfinite(amount) or abs(amount) > 1:
            raise ValueError(f"Invalid {field}: {amount!r}")
        if amount == 0:
            continue
        label = f"DFM_{category}_" + ("turi" if amount > 0 else "tare")
        weight = abs(amount)
        for name, delta in poses[label].items():
            node = targets.get(name)
            if node is None:
                continue
            m = np.array(node["matrix"]).reshape(4, 4).T
            q = delta["Rotation"].copy()
            if q[3] < 0:
                q *= -1
            q *= weight
            q[3] += 1 - weight
            m[:3, :3] = (swap @ rotation(q) @ swap @ m[:3, :3] @
                         np.diag(1 + weight * (swap @ delta["Scale3D"])))
            m[:3, 3] += swap @ delta["Translation"] * (.01 * weight)
            node["matrix"] = m.T.flatten().tolist()
            changed.add(name)
    return changed
