"""Run in a new background Blender process. Validate imported accessory skin against socket motion."""
import csv
import json
import math
from pathlib import Path
import sys
import time
import traceback
from tempfile import TemporaryDirectory

import bpy
from mathutils import Matrix, Quaternion
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))
from bp_fitting.accessory_fit import mount, bind_accessory
from character import import_part
from bp_assets.paths import CACHE, PAK_DIR, mesh_file, quality_notes


def verify_outline(obj, expected):
    """Check the actual Blender switch and the VRC converter's separate hull."""
    from bp_character.character_outline import add_outline_switch, count_outline_faces, mark_surfaces
    from vrc.export import separate_outline
    obj["bp_slot"] = "accessory1"
    mark_surfaces(bpy.context.scene)
    if count_outline_faces(obj.data) != expected:
        raise ValueError("Missing native accessory outline")
    counts = []
    for enabled in (True, False):
        add_outline_switch(obj, enabled)
        bpy.context.view_layer.update()
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        counts.append(len(evaluated.data.polygons))
        obj.modifiers.remove(obj.modifiers[-1])
    if counts[0] - counts[1] != expected:
        raise ValueError(f"Outline switch changed wrong face count: {counts}")
    with TemporaryDirectory() as tmp:
        shell = separate_outline(obj, Path(tmp))
        report = json.loads((Path(tmp)/"Outline.json").read_text(encoding="utf-8"))
        if report["faceCount"] != expected or not all("distances" in m for m in report["materials"]):
            raise ValueError("VRC outline lost faces or distance parameters")
        weights = np.empty(len(shell.data.loops)*2, dtype=np.float32)
        shell.data.uv_layers["BP_Ink_RG"].uv.foreach_get("vector", weights)
        if not np.isfinite(weights).all() or not weights[::2].any():
            raise ValueError("VRC accessory outline has no width weights")
        return expected


def world_points(meshes):
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    points = []
    for obj in meshes:
        evaluated = obj.evaluated_get(graph)
        vertices = evaluated.data.vertices
        coords = np.empty(3 * len(vertices), dtype=np.float32)
        vertices.foreach_get("co", coords)
        matrix = np.array(evaluated.matrix_world)
        points.append(coords.reshape(-1, 3) @ matrix[:3,:3].T + matrix[:3,3])
    return np.vstack(points)


def check(row, owner, body, baseline):
    name = row["网格"]
    path = CACHE/"static-packages"/(name+"-uv-v2-sections.glb")
    if not path.is_file():
        path = mesh_file(name)
    if not import_part(path, "accessory1"):
        raise ValueError("No mesh imported")
    objects = set(bpy.data.objects) - baseline
    rig = next((o for o in objects if o.type == "ARMATURE"), None)
    if bool(rig) != (row["类型"] == "骨骼"):
        raise ValueError("Unexpected armature")
    if rig:
        absent = set(row["骨链根"].split(",")) - set(rig.data.bones.keys())
        if absent:
            raise ValueError(f"Missing bones {sorted(absent)}")
    anchor, offset, _ = mount(row["部件"], row["游戏槽位"], {"gender":1,"body_type":1},
                              CACHE, ROOT/"offline", PAK_DIR)
    if anchor != row["挂点"]:
        raise ValueError("Unexpected socket " + anchor)
    count = bind_accessory(objects, rig, owner, body, anchor, offset)
    meshes = [o for o in objects if o.type=="MESH" and o.find_armature() == (rig or owner)
              and not any(c.name.startswith("glTF_not_exported") for c in o.users_collection)]
    initial = world_points(meshes)
    if len(initial) != count or not np.isfinite(initial).all():
        raise ValueError("Invalid geometry")
    joint = owner.pose.bones[anchor]
    start = (owner.matrix_world @ joint.matrix).inverted()
    max_error = 0.
    for angle in (-30, 30):
        joint.rotation_mode = 'QUATERNION'
        joint.rotation_quaternion = Quaternion((.4,.7,.2), math.radians(angle))
        actual = world_points(meshes)
        move = np.array(owner.matrix_world @ joint.matrix @ start)
        expected = initial @ move[:3,:3].T + move[:3,3]
        if not np.isfinite(actual).all() or np.max(np.abs(expected - initial)) < 1e-5:
            raise ValueError("Invalid pose")
        max_error = max(max_error, float(np.max(np.linalg.norm(actual - expected, axis=1))))
    outline_faces = 0
    if path.suffix == ".glb":
        with path.open("rb") as stream:
            size = int.from_bytes(stream.read(20)[12:16], "little")
            doc = json.loads(stream.read(size))
        expected = sum(doc["accessors"][p["indices"]]["count"]//3 for mesh in doc["meshes"]
                       for p in mesh["primitives"]
                       if doc["materials"][p["material"]]["name"].casefold() == "m_ch_outline_acc")
        if expected:
            outline_faces = verify_outline(meshes[0], expected)
    return count, round(max_error*1000., 6), outline_faces


def main():
    if not bpy.app.background or bpy.data.filepath:
        raise RuntimeError("Use background Blender with factory startup")
    folder = ROOT/"output"
    with (folder/"BP-Accessory-Audit.csv").open(encoding="utf-8-sig") as f:
        rows = [row for row in csv.DictReader(f) if row["部件"]]
    rows.sort(key=lambda r: (r["存档款式"] != "acc_hdt_ext_000_000", r["类型"] != "骨骼"))
    if "--wait-cache" in sys.argv:
        # Studio indexes directories on the first lookup. Wait for the cache builder's
        # atomic GLB renames before indexing part and offset packages in this process.
        pending = [CACHE/"static-packages"/(r["网格"]+"-uv-v2-sections.glb")
                   for r in rows if r["类型"] == "静态"]
        deadline = time.monotonic() + 300
        while pending and time.monotonic() < deadline:
            pending = [p for p in pending if not p.is_file()]
            if pending:
                time.sleep(2)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    body = "SK_CH_F000_fac_001"
    import_part(mesh_file(body), "body")
    owner, = [obj for obj in bpy.data.objects if obj.type=="ARMATURE"]
    baseline = set(bpy.data.objects)
    failed = 0
    with (folder/"BP-Accessory-Blender.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["款式","挂点","类型","测试体型","顶点数","挂点旋转±30度最大误差mm","检查结果","导入提示","静态配饰描边核对面数"])
        for index,row in enumerate(rows, 1):
            count, error, outlines = None, None, None
            quality_notes.clear()
            try:
                count, error, outlines = check(row, owner, body, baseline)
                result = "通过" if error < .1 else "挂点跟随偏差"
            except Exception as exc:
                result = str(exc)
                traceback.print_exc()
            finally:
                for obj in set(bpy.data.objects) - baseline:
                    bpy.data.objects.remove(obj, do_unlink=True)
                owner.pose.bones[row["挂点"]].matrix_basis = Matrix.Identity(4)
                bpy.context.view_layer.update()
            writer.writerow([row["存档款式"],row["挂点"],row["类型"],"F000",count,error,result," | ".join(sorted(quality_notes)),outlines])
            f.flush()
            failed += result != "通过"
            if index % 20 == 0 or index in (1,len(rows)):
                print("Accessory check", index, "of", len(rows), "failed", failed, flush=True)
    if failed:
        raise ValueError(f"{failed} accessory checks failed")


if __name__ == "__main__":
    main()
