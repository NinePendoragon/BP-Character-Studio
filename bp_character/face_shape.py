"""Rebuild the AB_Common_Face character-creation DFM additive poses."""
import math
import struct
from pathlib import Path

import numpy as np
from bp_assets.part_presets import extract, fname, names_from_header, numbered_name
from bp_assets.player_parts import name_at, properties


def pose_asset(part, cache, exe, pak, field="FacialPoseAssetDfm"):
    if not part:
        return None
    folder = cache / "body-shape"
    folder.mkdir(exist_ok=True)
    cp = extract([part], cache / "part-presets", exe, pak).get(part)
    if cp is None:
        raise ValueError(f"Missing {part}")
    ns = names_from_header(cp.read_bytes())
    fields, _ = properties(ns, cp.with_suffix(".uexp").read_bytes())
    if field not in fields:
        return None
    kind, payload = fields[field]
    if kind != "SoftObjectProperty":
        raise ValueError(f"Invalid {field} in {part}")
    reference = name_at(ns, payload, 0)
    if reference == "None":
        return None
    asset = Path(reference.partition(".")[0]).name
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
            result.append(numbered_name(ns, idx, num))
        return result

    if not d[locate("bAdditivePose", "BoolProperty") + 24]:
        raise ValueError("Expected additive facial poses")
    # Some assets omit the index for the first pose. Still require the
    # referenced entry to be BindPose after reading the labels below.
    base = 0
    if "BasePoseIndex" in ns:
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
    bind_data = None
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
        if label == labels[base]:
            bind_data = d[head:end]
        elif n == 0 and d[head:end] == bind_data:
            # Some E_def/E_open rows repeat the complete reference pose
            # with no additive tracks. Applying it as a delta doubles the bind.
            poses[label] = {}
        else:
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


def apply_poses(nodes, appearance, poses, neutral=None, expression_layers=()):
    # UE local -> UModel glTF local. Additive translations are in the parent's
    # frame, rotations pre-multiply the current local rotation, scale is additive.
    swap = np.eye(3)[[0, 2, 1]]
    targets = {node["name"]:node for node in nodes if "matrix" in node}
    changed = set()
    layers = []
    if neutral:
        from bp_character.eyelid_fit import orbital_layers
        layers.extend((tracks, 1.0) for tracks in orbital_layers(nodes, neutral))
    layers.extend(expression_layers)
    for field, category in (("eye_angle", "E"), ("eyebrow_angle", "B")):
        amount = appearance.get(field, 0)
        if not isinstance(amount, (float, int)) or not math.isfinite(amount) or abs(amount) > 1:
            raise ValueError(f"Invalid {field}: {amount!r}")
        if amount == 0 or poses is None:
            continue
        label = f"DFM_{category}_" + ("turi" if amount > 0 else "tare")
        layers.append((poses[label], abs(amount)))
    for tracks, weight in layers:
        for name, delta in tracks.items():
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
