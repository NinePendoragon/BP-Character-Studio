"""Compare the keyed game actions in two Studio .blend files in a fresh background Blender."""
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np


def action_signature(action):
    """Hash the channel address, key coordinates and interpolation in each Studio action."""
    digest = sha256()
    channels = keys = 0
    for layer_index, layer in enumerate(action.layers):
        for strip_index, strip in enumerate(layer.strips):
            for bag in strip.channelbags:
                for curve in bag.fcurves:
                    points = curve.keyframe_points
                    count = len(points)
                    address = (layer_index, strip_index, bag.slot_handle, curve.data_path,
                               curve.array_index, curve.extrapolation, count)
                    digest.update(json.dumps(address).encode())
                    coordinates = np.empty(count * 2, dtype=np.float32)
                    interpolation = np.empty(count, dtype=np.int32)
                    points.foreach_get("co", coordinates)
                    points.foreach_get("interpolation", interpolation)
                    digest.update(coordinates)
                    digest.update(interpolation)
                    channels += 1
                    keys += count
    return (action.frame_start, action.frame_end, action.get("bp_source"), channels, keys, digest.hexdigest())


def snapshot(path):
    import bpy

    status = bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    if "FINISHED" not in status or Path(bpy.data.filepath).resolve() != path:
        raise RuntimeError(f"Could not load {path}")
    scene = bpy.context.scene
    report = json.loads(scene["bp_export_report"]).get("game_actions", {})
    if not report.get("actions"):
        raise ValueError(f"No Studio game action library in {path.name}")
    indexed = {}
    for entry in report["actions"]:
        name = entry["action"]
        if name in indexed:
            raise ValueError(f"Duplicate action in report: {name}")
        indexed[name] = action_signature(bpy.data.actions[name])
    print(path.name, len(indexed), "actions,", sum(v[3] for v in indexed.values()), "curves,",
          sum(v[4] for v in indexed.values()), "keys", flush=True)
    return indexed, {key: report.get(key) for key in ("preview_action", "skipped", "unmapped_tracks", "events")}


def main(args):
    import bpy

    if not bpy.app.background or bpy.data.filepath or len(args) != 2:
        raise RuntimeError("Run Blender -b --factory-startup --disable-autoexec -P tools/compare_game_actions.py -- old.blend new.blend")
    paths = [Path(arg).resolve(strict=True) for arg in args]
    if any(path.suffix.lower() != ".blend" for path in paths) or paths[0].samefile(paths[1]):
        raise ValueError("Expected two distinct .blend files")
    (before, first), (after, last) = map(snapshot, paths)
    changed = [name for name in before.keys() & after.keys() if before[name] != after[name]]
    fields = [name for name in first if first[name] != last[name]]
    if before.keys() != after.keys() or changed or fields:
        raise ValueError(f"Missing: {sorted(before.keys()-after.keys())}, added: {sorted(after.keys()-before.keys())}, "
                         f"changed: {sorted(changed)}, changed report fields: {fields}")
    print("Studio game action keys and report fields match.")


if __name__ == "__main__":
    main(sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else [])
