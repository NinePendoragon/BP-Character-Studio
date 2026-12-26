"""Prepare portable game-space facial poses for a Studio character."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np


# Keep the two automatic channels separate from the selectable FX controls.
POSES = {
    "eye": {"E_close_01": "", "E_close_01_L": "左眼眨眼", "E_close_01_R": "右眼眨眼", "E_open_01": "睁大眼睛"},
    "brow": {"B_up_01": "抬眉", "B_ang_01": "皱眉", "B_sad_01": "忧伤眉"},
    "mouth": {"M_open_01": "", "M_smile_01": "微笑", "M_laugh_01": "大笑", "M_neko_01": "猫嘴"},
}


def menu_label(label):
    prefix, family, number, *side = label.split("_")
    group = {"E": "eye", "B": "brow", "M": "mouth"}[prefix]
    names = {
        "eye": {"close": "闭眼", "open": "睁眼", "sharp": "眯眼", "ang": "怒目", "sad": "忧伤眼"},
        "brow": {"up": "抬眉", "ang": "皱眉", "sad": "忧伤眉"},
        "mouth": {"open": "张嘴", "smile": "微笑", "laugh": "大笑", "shout": "喊叫",
                  "neko": "猫嘴", "ha": "哈口型", "sad": "忧伤嘴", "ang": "生气嘴"},
    }
    title = POSES[group].get(label)
    if title is None:
        direction = {"L": "左", "R": "右"}.get(side[0], "") if side else ""
        title = direction + names[group].get(family, family) + " " + number
    return group, title


def prepare(scene):
    from bp_character.eyelid_fit import orbital_layers
    from bp_character.face_shape import apply_poses, pose_asset, read_poses
    from bp_character.face_surface import build
    from bp_assets.paths import CACHE, PAK_DIR, umodel

    parts = json.loads(scene["bp_part_meshes"])
    packages = json.loads(scene["bp_part_packages"])
    appearance = json.loads(scene["bp_appearance"])
    cache_args = CACHE, umodel(), PAK_DIR
    sources = {}
    for slot, field in (("eye", "FacialPoseAssetEye"), ("mouth", "FacialPoseAssetMouth"),
                        ("brow", "FacialPoseAssetBrow")):
        asset = pose_asset(packages[slot], *cache_args, field)
        if asset:
            sources[slot] = (asset.stem, read_poses(asset))
    adjustments = None
    if scene.get("bp_face_shape_source"):
        asset = pose_asset(packages["face"], *cache_args)
        if not asset or asset.stem != scene["bp_face_shape_source"]:
            raise ValueError("DFM pose source differs from the exported face")
        adjustments = read_poses(asset)
    neutral = {}
    for slot, ref in json.loads(scene.get("bp_orbital_poses", "{}")).items():
        asset, label = ref.split("/")
        if sources[slot][0] != asset:
            raise ValueError(f"Different neutral pose asset for {slot}")
        neutral[slot] = sources[slot][1][label]

    pristine = []
    with TemporaryDirectory() as tmp:
        save = Path(tmp) / "face.json"
        save.write_text(json.dumps({"characreate": appearance}))
        build(save, Path(tmp) / "face.glb", parts, expression_nodes=pristine)
    rest = deepcopy(pristine)
    apply_poses(rest, appearance, adjustments, neutral)
    worlds = {}
    def visit(index, parent):
        node = rest[index]
        local = np.array(node.get("matrix", np.eye(4).ravel())).reshape(4, 4).T
        world = parent @ local
        worlds[node["name"]] = world
        for child in node.get("children", []):
            visit(child, world)
    visit(1, np.eye(4))

    poses = {}
    for slot, label in ((slot, label) for slot, (_, tracks) in sources.items() for label in tracks if label.startswith({"eye":"E_", "brow":"B_", "mouth":"M_"}[slot]) and not label.endswith("_def")):
        if slot not in sources or label not in sources[slot][1]:
            continue
        nodes = deepcopy(pristine)
        branch = next(orbital_layers(nodes, {slot: sources[slot][1][label]}))
        other = {s: track for s, track in neutral.items() if s != slot}
        apply_poses(nodes, appearance, adjustments, other, [(branch, 1.0)])
        deltas = {}
        for before, after in zip(rest, nodes):
            if "matrix" not in after:
                continue
            a, b = (np.array(n["matrix"]).reshape(4, 4).T for n in (before, after))
            delta = np.linalg.solve(a, b)
            if not np.allclose(delta, np.eye(4), atol=1e-7, rtol=0):
                deltas[after["name"]] = delta.round(9).tolist()
        if not deltas:
            continue  # Some authored slots equal this character's neutral pose.
        poses[label] = {"asset": sources[slot][0], "deltas": deltas}
    bones = {bone for pose in poses.values() for bone in pose["deltas"]}
    return {"poses": poses, "restWorld": {n: worlds[n].round(9).tolist() for n in sorted(bones)}}


if __name__ == "__main__":
    import argparse
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("context", type=Path, help="Saved Studio scene face properties (JSON)")
    parser.add_argument("destination", type=Path)
    parser.add_argument("--model", required=True, type=Path)
    args = parser.parse_args()
    payload = prepare(json.loads(args.context.read_text(encoding="utf-8")))
    with args.model.open("rb") as stream:
        payload["modelDigest"] = hashlib.file_digest(stream, "sha256").hexdigest()
    args.destination.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
