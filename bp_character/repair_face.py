"""Replace locally positioned face parts with one surface in body bind space."""
from pathlib import Path
import sys
import bpy
import json
import numpy as np

here = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and sys.path[:1] != [str(here)]:
    sys.path.insert(0, str(here))
from bp_character.face_surface import build
from bp_character.hair_outline import WEIGHTS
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


def apply(resolved_parts=None, adjustments=None, neutral=None, orbital_packages=None, expression_nodes=None,
          *, store_native=True):
    scene = bpy.context.scene
    appearance = json.loads(scene["bp_appearance"])
    parts = {"eye","line","mouth","nose","brow"}
    from bp_character.assemble import head_rig
    body = head_rig(scene)
    with tempfile.TemporaryDirectory() as folder:
        save = Path(folder)/"appearance.json"
        save.write_text(json.dumps({"characreate":appearance}))
        asset = Path(folder)/"face.glb"
        bind_points, lid_points, nose_points, ink_points = [], [], [], []
        expected_lashes = build(save, asset, resolved_parts, adjustments, neutral, orbital_packages,
                                bind_points, lid_points, expression_nodes, nose_points=nose_points, ink_points=ink_points)
        old = [o for o in scene.objects if o.get("bp_slot") in parts | {"face_surface"}]
        before = set(bpy.data.objects)
        # The game skins the authored normals along with positions. Importing
        # the neutral translation/rotation as rest lets glTF do that before
        # Blender encodes custom normals in the deformed triangle frames.
        bpy.ops.import_scene.gltf(filepath=str(asset), merge_vertices=False,
                                  guess_original_bind_pose=False)
        new = set(bpy.data.objects) - before
        mesh, rig = verified_face(new, expected_lashes)
        # Match the FLOAT_VECTOR used by the other outline meshes before joining.
        outline = mesh.data.attributes.get(WEIGHTS)
        if outline is not None:
            rgba = np.empty((len(outline.data), 4), dtype=np.float32)
            outline.data.foreach_get("color", rgba.ravel())
            mesh.data.attributes.remove(outline)
            vector = mesh.data.attributes.new(WEIGHTS, "FLOAT_VECTOR", "POINT")
            vector.data.foreach_set("vector", np.ascontiguousarray(rgba[:, :3]).ravel())
        points = np.concatenate(bind_points)
        if len(points) != len(mesh.data.vertices):
            raise ValueError("Face vertex count changed during neutral pose import")
        attr = mesh.data.attributes.new("bp_makeup_bind_cm", "FLOAT_VECTOR", "POINT")
        attr.data.foreach_set("vector", np.ascontiguousarray(points).ravel())
        # Follow each imported source vertex through Blender joins, material splits
        # and wardrobe filtering. Zero is reserved for non-facial geometry.
        ids = mesh.data.attributes.new("bp_face_vertex_id", "INT", "POINT")
        ids.data.foreach_set("value", np.arange(1, len(points) + 1, dtype=np.int32))
        from bp_assets.gltf_arrays import brow_ink_uvs
        glb = asset.read_bytes()
        brow = brow_ink_uvs(glb)
        # Share one attribute across all three facial masks. Large avatars can
        # exhaust EEVEE's mesh attribute slots if every island needs its own.
        patches = np.zeros((len(points), 3), np.float32)
        patches[:, 0] = np.concatenate(lid_points)
        patches[:, 1] = np.concatenate(nose_points)
        # On separate hull vertices, negative Z identifies jaw and mouth.
        # The brow on ordinary facial skin remains positive.
        patches[:, 2] = np.concatenate(ink_points)
        if brow:
            patches[list(brow), 2] = 1
        if patches.any():
            attr = mesh.data.attributes.new("bp_face_regions", "FLOAT_VECTOR", "POINT")
            attr.data.foreach_set("vector", patches.ravel())
        # Only persisted scenes need the embedded facial rig for later conversion.
        if store_native:
            import base64
            import zlib
            native = bpy.data.texts.new("BP native facial skin")
            native.write(base64.b85encode(zlib.compress(glb)).decode("ascii"))
            native.use_fake_user = True
            scene["bp_native_face_skin"] = native.name
        if patches[:, 0].any():
            print(f"Upper eyelid shading: {np.count_nonzero(patches[:, 0])} vertices on backed eye skin", flush=True)
        # glTF sets camera culling only. The single-sided facial skin, brows and
        # lash cards also use their front faces in the game's shadow pass.
        for material in mesh.data.materials:
            if material and any(k in material.name.lower() for k in ("_skin_", "_brw_", "eyelash")):
                material.use_backface_culling_shadow = material.use_backface_culling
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
