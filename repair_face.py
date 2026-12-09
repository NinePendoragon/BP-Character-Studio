"""Replace locally positioned face parts with one surface in body bind space."""
from pathlib import Path
import sys
import bpy
import json

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
from face_surface import build
import tempfile

def verified_face(objects, expected_lashes):
    surfaces = [obj for obj in objects if obj.type == "MESH" and obj.data.get("bp_face_surface")]
    if len(surfaces) != 1:
        names = ", ".join(sorted(obj.name for obj in objects if obj.type == "MESH"))
        raise RuntimeError(f"Expected one marked face mesh, found {len(surfaces)} among [{names}]")
    mesh = surfaces[0]
    rig = mesh.find_armature()
    if rig is None or rig not in objects:
        raise RuntimeError(f"Imported face {mesh.name} has no imported deformation rig")
    lash_slots = {i for i, mat in enumerate(mesh.data.materials) if mat and "eyelash" in mat.name.lower()}
    count = sum(poly.material_index in lash_slots for poly in mesh.data.polygons)
    if count != expected_lashes:
        raise RuntimeError(f"Eyelash import lost geometry on {mesh.name}: expected {expected_lashes}, got {count}")
    print(f"Eyelash faces verified: {count}/{expected_lashes} ({mesh.name})", flush=True)
    skin_slots = {i for i, mat in enumerate(mesh.data.materials) if mat and "_skin_" in mat.name.lower()}
    detail_slots = {i for i, mat in enumerate(mesh.data.materials)
                    if mat and mat.name.split(".")[0] == "M_CH_Outline_nose_C000"}
    skin_count = sum(p.material_index in skin_slots for p in mesh.data.polygons)
    detail_count = sum(p.material_index in detail_slots for p in mesh.data.polygons)
    print(f"Imported facial skin: {skin_count} faces; nose and selected marks: {detail_count} faces", flush=True)
    return mesh, rig


def apply(resolved_parts=None, adjustments=None):
    scene = bpy.context.scene
    appearance = json.loads(scene["bp_appearance"])
    parts = {"eye","line","mouth","nose","brow"}
    body = next(o for o in scene.objects if o.type == "ARMATURE" and o.get("bp_slot") == "upper")
    with tempfile.TemporaryDirectory() as folder:
        save = Path(folder)/"appearance.json"
        save.write_text(json.dumps({"characreate":appearance}))
        asset = Path(folder)/"face.glb"
        expected_lashes = build(save, asset, resolved_parts, adjustments)
        old = [o for o in scene.objects if o.get("bp_slot") in parts | {"face_surface"}]
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=str(asset), merge_vertices=False)
        new = set(bpy.data.objects) - before
        mesh, rig = verified_face(new, expected_lashes)
        from eyelid_fit import mark_face_overlays
        mark_face_overlays(mesh)
        for obj in (mesh, rig):
            obj["bp_slot"] = "face_surface"
        # Track head motion relative to the body's bind frame.
        constraint = rig.constraints.new("CHILD_OF")
        constraint.target = body
        constraint.subtarget = "Head_J"
        constraint.inverse_matrix = (body.matrix_world @ body.data.bones["Head_J"].matrix_local).inverted()
        for obj in old:
            bpy.data.objects.remove(obj, do_unlink=True)
        for screen in bpy.data.screens:
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    area.spaces.active.overlay.show_bones = False
        bpy.ops.object.select_all(action="DESELECT")
        mesh["bp_face_seams_version"] = 1
        mesh.select_set(True)
        bpy.context.view_layer.objects.active = mesh


if __name__ == "__main__":
    apply()
    path = Path(bpy.data.filepath)
    dest = path.with_stem(path.stem+"-face")
    if dest.exists():
        import datetime
        dest = dest.with_stem(dest.stem+"-"+datetime.datetime.now().strftime("%H%M%S%f"))
    bpy.ops.wm.save_as_mainfile(filepath=str(dest))
