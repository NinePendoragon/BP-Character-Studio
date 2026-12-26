"""Fit the hip-back accessory to the rear surface of the equipped clothing."""
from pathlib import Path
import json
import sys
HERE = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and sys.path[:1] != [str(HERE)]:
    sys.path.insert(0, str(HERE))
from bp_character.face_surface import array, frames, load
from bp_assets.paths import mesh_file
from character import resolve
import numpy as np


def waist_point(parts):
    doc, buf = load(parts["upper"])
    names, rest = frames(doc, buf)
    hips = rest[names.index("Hip_J")][:3, 3]
    # Sacrum placement, just above the hip pivot. glTF faces positive Z.
    x, y = hips[0], hips[1] + 0.055
    hits = []
    for slot in ("lower", "upper"):
        doc, buf = load(parts[slot])
        for mesh in doc["meshes"]:
            for prim in mesh["primitives"]:
                pts = array(doc, buf, prim["attributes"]["POSITION"])
                tri = pts[array(doc, buf, prim["indices"]).reshape(-1,3)]
                a = tri[:,0]
                u, v = tri[:,1] - a, tri[:,2] - a
                det = u[:,0]*v[:,1] - u[:,1]*v[:,0]
                mask = abs(det) > 1e-10
                a,u,v,det = a[mask],u[mask],v[mask],det[mask]
                s = ((x-a[:,0])*v[:,1] - (y-a[:,1])*v[:,0])/det
                t = (u[:,0]*(y-a[:,1]) - u[:,1]*(x-a[:,0]))/det
                inside = (s >= -1e-6) & (t >= -1e-6) & (s+t <= 1.000001)
                hits.extend((a[:,2]+s*u[:,2]+t*v[:,2])[inside])
    if not hits:
        raise ValueError("No clothing intersection at the hip-back mount")
    return float(x), float(y), float(min(hits))


def apply():
    import bpy
    from mathutils import Matrix
    parts, _ = resolve(json.loads(bpy.context.scene["bp_appearance"]))
    body = next(o for o in bpy.context.scene.objects if o.type=="ARMATURE" and o.get("bp_slot")=="upper")
    for slot,name in parts.items():
        if name != "SK_CH_C000_acc_hpb_kmt_000_000":
            continue
        original = [o for o in bpy.context.scene.objects if o.get("bp_slot")==slot]
        if not original:
            raise ValueError("Tail objects missing in scene")
        asset = mesh_file(name)
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=str(asset))
        imported = set(bpy.data.objects)-before
        rig = next(o for o in imported if o.type=="ARMATURE")
        x,y,z = waist_point(parts)
        # This mesh extends towards negative X while curving away from the back.
        # Roll about the rearward axis to point that lateral sweep downward.
        from math import radians
        offset = Matrix.Translation((x,-z,y)) @ Matrix.Rotation(radians(-90), 4, "Y")
        for root in [o for o in imported if o.parent not in imported]:
            root.matrix_world = offset @ root.matrix_world
            con = root.constraints.new("CHILD_OF")
            con.target, con.subtarget = body,"Hip_J"
            con.inverse_matrix = (body.matrix_world @ body.data.bones["Hip_J"].matrix_local).inverted()
        oldmesh = next(o for o in original if o.type=="MESH")
        newmesh = next(o for o in imported if o.type=="MESH")
        if len(oldmesh.material_slots)==len(newmesh.material_slots):
            for old,new in zip(oldmesh.material_slots,newmesh.material_slots):
                new.material = old.material
        for obj in imported:
            obj["bp_slot"] = slot
        for obj in original:
            bpy.data.objects.remove(obj,do_unlink=True)
        bpy.context.view_layer.update()
        return True
    return False


if __name__=="__main__":
    import bpy
    from datetime import datetime
    if not apply():
        raise ValueError("This scene does not contain the supported hip-back tail")
    path=Path(bpy.data.filepath)
    dest=path.with_stem(path.stem+"-tail-"+datetime.now().strftime("%H%M%S%f"))
    bpy.ops.wm.save_as_mainfile(filepath=str(dest))
