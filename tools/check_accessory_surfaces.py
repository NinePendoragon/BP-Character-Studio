"""Background Blender regression sweep over the local accessory catalog and material sets."""
import csv
import json
from pathlib import Path
import sys
import traceback

import bpy
import numpy as np
from mathutils import Quaternion

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))
from bp_fitting.accessory_fit import bind_accessory, mount
from bp_character.assemble import add_pose_controls, join_character
from character import import_part, resource_tools, export_mesh_package
from bp_actions.character_actions import write_action
from bp_lighting.hair_palette import load_hair_tables
from bp_garments.kimono_sleeves import bake
from bp_lighting.materials import apply
from bp_assets.part_presets import _asset_fields, load_part_presets
from bp_assets.paths import CACHE, bind_material, material_dirs, mesh_file, quality_notes, unique_asset
from bp_lighting.save_colors import apply_colors, load_game_palette
from bp_character.static_mesh import recover
from bp_lighting.toon_lighting import apply_shadow_tables, create_preview_light
from vrc.garment_chains import prepare

SLOT = "accessory1"


def test_motion(obj, info, owner):
    scene = bpy.context.scene
    owner["bp_slot"] = "upper"
    body = join_character()
    rig = add_pose_controls(body)
    recipe = prepare(scene)
    assert recipe["chains"] and not recipe["skipped"], recipe
    anchor = rig.pose.bones[info["anchor"]]
    keys = np.array([1., 6., 12., 18., 45.])
    values = np.array([tuple(Quaternion((.2, .5, .7), a)) for a in (0., .65, -.65, 0., 0.)])
    action = write_action(rig, "Socket check", "test", [(anchor, "rotation_quaternion", values)],
                          keys, {"actions": []})
    assert bake(action, rig, obj, 30.), "no secondary motion"
    curves = action.layers[0].strips[0].channelbags[0].fcurves
    peaks = []
    for row in recipe["chains"]:
        segments = row["bones"] if row["dummy"] else row["bones"][:-1]
        for index, bone in enumerate(segments):
            pose = rig.pose.bones[SLOT + "_" + bone]
            path = pose.path_from_id("rotation_quaternion")
            q = np.array([[p.co[1] for p in curves.find(path, index=i).keyframe_points] for i in range(4)])
            assert np.isfinite(q).all() and np.allclose(np.linalg.norm(q, axis=0), 1., atol=1e-5)
            peak = float(np.degrees(2*np.arccos(np.clip(abs(q[0]).min(), 0, 1))))
            rule = row["perJoint"][index] if row["perJoint"] else row
            assert not rule["angle"] or peak <= rule["angle"] + .02, (bone, peak, rule["angle"])
            peaks.append(peak)
    assert max(peaks) > .001 or all(r["stiffness"] >= 1 for r in recipe["chains"]), "no swing"
    return len(recipe["chains"]), round(max(peaks), 4)


def check(row, variant, exe, pak, hair, eyes):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    create_preview_light(bpy.context.scene)
    material_dirs.clear()
    quality_notes.clear()
    name, part = row["网格"], row["部件"]
    app = {"gender": 1, "body_type": 1, SLOT: dict(parts_name=row["存档款式"], parts_color_id=0,
           parts_material_id=variant), "hair": {f"parts_color_{i}_id": i for i in (1, 2, 3)},
           "hair_gradation_parts_name": "f_hairgradation_000", "hair_gradation_height": 165,
           "hair_gradation_range": 25}
    meshes, packages, variants = {SLOT:name}, {SLOT:part}, {}
    palette = load_part_presets(meshes, CACHE, exe, pak, packages, appearance=app, material_sets=variants)
    export = lambda ref: export_mesh_package(exe, CACHE, pak, ref)
    asset = recover(CACHE, name, exe, pak, export) or mesh_file(name)
    import_part(asset, SLOT)
    objects = set(bpy.data.objects)
    arm = next((o for o in objects if o.type == "ARMATURE"), None)
    assert bool(arm) == (row["类型"] == "骨骼")
    body = "SK_CH_F000_fac_001"
    import_part(mesh_file(body), "body")
    owner, = [o for o in set(bpy.data.objects)-objects if o.type == "ARMATURE"]
    anchor, offset, info = mount(part, row["游戏槽位"], app, CACHE, exe, pak)
    bind_accessory(objects, arm, owner, body, anchor, offset)
    mats = set()
    for obj in objects:
        obj["bp_slot"] = SLOT
        if obj.type == "MESH":
            for mat in obj.data.materials:
                if not mat or "outline" in mat.name.lower():
                    continue
                path = variants.get(SLOT, {}).get(mat.name.lower())
                binding = CACHE / path[1:] if path else None
                if binding and not binding.with_suffix(".props.txt").is_file():
                    export(path)
                bind_material(CACHE, mat.name, asset, variant=binding)
                mats.add(mat)
    assert mats and (not variant or variants.get(SLOT))
    apply(export)
    reports = []
    for index in (0, 4):
        app[SLOT]["parts_color_id"] = index
        for mat in mats:
            if mat.get("bp_saved_tint"):
                del mat["bp_saved_tint"]
        apply_colors(app, palette, hair, eyes, meshes=meshes)
        reports.append({mat.name: json.loads(mat["bp_color_record"]) for mat in mats})
        for mat in mats:
            report = reports[-1][mat.name]
            assert "approximate" not in report["source"], report
            if mat.get("bp_glasses"):
                assert mat.surface_render_method == "BLENDED"
                continue
            tex = mat.node_tree.nodes["BP dyed texture"].image
            assert min(tex.size)>0 and tex.packed_file
            if report["region"] == "HairExte":
                assert "hair LUT" in report["source"]
            elif index and report["region"] == "main":
                assert "Color4" in report["source"]
            assert np.isfinite(report["colors"]).all()
    apply_shadow_tables(bpy.context.scene)
    chains, peak = 0, 0.
    if arm:
        arm["bp_mount_scale"] = info["scale"]
        scene = bpy.context.scene
        scene["bp_part_meshes"] = json.dumps(meshes)
        scene["bp_part_packages"] = json.dumps(packages)
        scene["bp_accessories"] = json.dumps({SLOT:dict(info, skinned=True)})
        for obj in set(bpy.data.objects) - objects:
            if obj.type == "MESH":
                obj["bp_slot"] = "upper"
        chains, peak = test_motion(arm, info, owner)
    return [len(mats), len(palette.get(SLOT, {})), chains, peak,
            " | ".join(sorted(r["source"] for r in reports[-1].values()))]


def main():
    if not bpy.app.background or bpy.data.filepath:
        raise RuntimeError("Use Blender --background --factory-startup")
    exe, cache, pak, _ = resource_tools()
    hair, eyes = load_hair_tables(cache, exe, pak), load_game_palette(cache, exe, pak)
    folder = ROOT/"output"
    with (folder/"BP-Accessory-Audit.csv").open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r["部件"]]
    rows.sort(key=lambda r: (r["类型"] != "骨骼", r["存档款式"]))
    failures = 0
    with (folder/"BP-Accessory-Validation.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["款式", "材质编号", "状态", "材质数", "色表行数", "骨链数", "最大转角°",
                         "色号4来源", "提示"])
        for i,row in enumerate(rows, 1):
            cp = unique_asset(cache/"part-presets", row["部件"]+".uasset")
            field = _asset_fields(cp)[2].get("MaterialSetList")
            for variant in range(int.from_bytes(field[1][:4], "little") if field else 1):
                try:
                    result = check(row, variant, exe, pak, hair, eyes)
                    status = "通过"
                except Exception as exc:
                    status, result = repr(exc), [""]*5
                    failures += 1
                    traceback.print_exc()
                writer.writerow([row["存档款式"], variant, status, *result, " | ".join(sorted(quality_notes))])
                f.flush()
            print("CHECK", i, len(rows), "failed", failures, flush=True)
    if failures:
        raise RuntimeError(f"{failures} checks failed")


if __name__ == "__main__":
    main()
