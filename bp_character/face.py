"""Rebuild facial skin and retain the neutral poses needed by the action library."""
import json

from bp_assets.paths import warn


def prepare_face(parts, packages, appearance, cache, exe, pak, *, rebuild, expression_nodes, store_native):
    import bpy
    from bp_character.repair_face import apply as rebuild_face

    adjustments, neutral = None, {}
    if rebuild:
        from bp_character.face_shape import pose_asset, read_poses
        if appearance.get("eye_angle") or appearance.get("eyebrow_angle"):
            asset = pose_asset(packages.get("face"), cache, exe, pak)
            if asset:
                adjustments = read_poses(asset)
                bpy.context.scene["bp_face_shape_source"] = asset.stem
            else:
                print("Face angles: selected face has no FacialPoseAssetDfm", flush=True)
        from bp_character.eyelid_fit import neutral_poses
        neutral, sources = neutral_poses(packages, cache, exe, pak)
        bpy.context.scene["bp_orbital_poses"] = json.dumps(sources)
        print("Neutral facial poses: " + ", ".join(sources.values()), flush=True)
        from bp_assets.part_presets import extract
        orbital_cache = cache / "orbital-meshes"
        orbital_cache.mkdir(exist_ok=True)
        weighted_slots = ("eye", "brow", "mouth")
        assets = extract([parts[s] for s in weighted_slots], orbital_cache, exe, pak)
        for s in weighted_slots:
            if parts[s] not in assets:
                warn(f"{parts[s]}：缺少原始蒙皮数据，使用 glTF 权重")
        rebuild_face(parts, adjustments, neutral,
                     {s: assets[parts[s]] for s in weighted_slots if parts[s] in assets}, expression_nodes,
                     store_native=store_native)
    else:
        warn("面部组件不完整，已跳过面部重建")
    return adjustments, neutral
