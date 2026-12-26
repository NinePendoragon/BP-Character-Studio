"""Replay the limb audit through Blender's glTF importer and evaluated armatures."""
import csv
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
import traceback

import bpy
from mathutils import Quaternion, Vector
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))
from character import import_part
from bp_assets.paths import CACHE, unique_asset
from bp_assets.player_parts import read_part, properties
from bp_assets.part_presets import names_from_header
from bp_fitting.clothing_fit import bind_shoe_stockings, SHOE_SOCK_SLOT, sleeve_scales

OUT = ROOT/"output"
GEOM = OUT/"limb-check-geometry"
# Elbow, wrist, knee, ankle, hip and shoulder, in degrees. High cuffs can
# leave only the proximal part of an inner garment after trimming.
POSES = [(0,0,0,0,0,0), (45,15,45,10,-12,12), (90,-20,85,-18,-25,22)]


def part(name):
    cp = unique_asset(CACHE/"part-presets", name+".uasset")
    info = read_part(cp)
    path = CACHE/(info.meshes[info.default].lstrip("/").split(".")[0]+".gltf")
    fields = properties(names_from_header(cp.read_bytes()), cp.with_suffix(".uexp").read_bytes())[0]
    return path,fields.get("bIsUsingSocksMaterial")==("BoolProperty", b"\x01")


def pose(rig, angles):
    # Rotate in avatar space, compensating for the different roll of each bind bone.
    for side,sign in (("L",1),("R",-1)):
        for joint, angle, axis in zip(("ForeArm","Wrist","Leg","Foot","UpLeg","Arm"), angles,
                                     ((0,0,-sign),(0,sign,0),(1,0,0),(1,0,0),(1,0,0),(0,-sign,0))):
            bone=rig.pose.bones.get(f"{side}_{joint}_J")
            if bone:
                bone.rotation_mode="QUATERNION"
                local=(rig.matrix_world @ bone.bone.matrix_local).to_quaternion().inverted() @ Vector(axis)
                bone.rotation_quaternion=Quaternion(local, np.deg2rad(angle))
    bpy.context.view_layer.update()


def positions(obj):
    evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    xyz=np.empty(3*len(evaluated.data.vertices), dtype=np.float32)
    evaluated.data.vertices.foreach_get("co", xyz)
    m=np.array(evaluated.matrix_world)
    result=xyz.reshape(-1,3) @ m[:3,:3].T + m[:3,3]
    if not np.isfinite(result).all():
        raise ValueError("Non-finite position")
    return result.astype("f")


def examine(cp, slot, glove, shoe, upper, equipment, parts):
    path=parts[cp][0]
    cuts={}
    outer={("gloves" if "_glv_" in item else "shoes"):parts[item][0].stem for item in equipment}
    if slot == "shoes" and upper:
        outer["lower"] = parts[upper][0].stem
    if not import_part(path,slot,glove_mask=glove,shoe_mask=shoe,cuts=cuts,outer_parts=outer,
                       glove_upper=parts[upper][0].stem if upper and slot=="gloves" else None):
        return None, sum(cuts.values()), 0
    rig,=[o for o in bpy.data.objects if o.type=="ARMATURE"]
    obj,=[o for o in bpy.data.objects if o.type=="MESH" and o.find_armature()==rig
          and not any(c.name.startswith("glTF_not_exported") for c in o.users_collection)]
    obj["bp_slot"]=slot
    if slot == "upper" and glove:
        from bp_character.body_shape import apply_shape
        package = next((name for name in equipment if "_glv_" in name), None)
        rig["bp_slot"] = slot
        apply_shape(obj, {}, {slot: path.stem}, CACHE, None, None,
                    sleeves=sleeve_scales(package, CACHE, glove))
    names=[m.name if m else "" for m in obj.data.materials]
    count=len(obj.data.polygons)
    face=np.empty(3*count,dtype=np.int32)
    obj.data.loops.foreach_get("vertex_index",face)
    material=np.empty(count,dtype=np.int32)
    obj.data.polygons.foreach_get("material_index",material)
    poses=[]
    for angles in POSES:
        pose(rig,angles)
        poses.append(positions(obj))
    if np.max(np.abs(poses[0]-poses[-1]))<1e-5:
        raise ValueError(cp + " no limb motion")
    filename=f"{cp}-{glove:.1f}-{shoe:.1f}-{upper or 'base'}"
    if equipment:
        filename += "-" + "-".join(equipment)
    np.savez(GEOM/(filename+".npz"),xyz=np.stack(poses),faces=face.reshape(-1,3),slots=material,names=names)
    return filename, sum(cuts.values()), count


def load_mesh(cp, slot, parts):
    import_part(parts[cp][0],slot)
    obj,=[o for o in bpy.data.objects if o.type=="MESH" and o.find_armature()
          and not o.get("bp_slot") and not any(c.name.startswith("glTF_not_exported") for c in o.users_collection)]
    obj["bp_slot"]=slot
    return obj


def check_sock(inner,shoe,parts):
    slot="lower" if "_bdl_" in inner else "upper"
    a=load_mesh(inner,slot,parts)
    b=load_mesh(shoe,"shoes",parts)
    originals={i:m for i,m in enumerate(b.data.materials) if m and SHOE_SOCK_SLOT.fullmatch(m.name)}
    sources=[m for m in a.data.materials if m and re.sub(r"\.\d{3,}$","",m.name).lower().endswith("_socks")]
    bind_shoe_stockings(SimpleNamespace(objects=[a,b]),{slot:inner,"shoes":shoe},CACHE)
    expected=parts[inner][1] and len(sources)==1
    for index,mat in originals.items():
        if b.data.materials[index] != (sources[0] if expected else mat):
            raise ValueError("Stocking assignment mismatch")
    return sum(p.material_index in originals for p in b.data.polygons) if expected else 0


def main():
    if not bpy.app.background or bpy.data.filepath:
        raise RuntimeError("Start in a blank background Blender process")
    GEOM.mkdir(exist_ok=True)
    with (OUT/"BP-Limb-Current.csv").open(encoding="utf-8-sig") as f:
        rows=list(csv.reader(f))[1:]
    parts={k:part(k) for r in rows for k in r[:3] if k}
    records={}
    def get(cp,slot,g=0.,s=0.,upper=None,equipment=()):
        if not cp:
            return "",0,0
        key=(cp,slot,g,s,upper,equipment)
        if key not in records:
            bpy.ops.wm.read_factory_settings(use_empty=True)
            records[key]=examine(*key,parts)
        return records[key]
    checked={}
    failures=0
    with (OUT/"BP-Limb-Blender.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["内层","鞋靴","手套","占槽","原内层面","处理后内层面","脚背继承袜面","结论","原始组","裁后组","鞋组","手套组"])
        for i,row in enumerate(rows):
            inner,shoe,glove,omitted=row[:4]
            slot="lower" if "_bdl_" in inner else "upper"
            s,g=map(float,row[4:6])
            try:
                base,_,before=get(inner,slot)
                equipment = tuple(item for item,mask in ((shoe,s),(glove,g)) if item and mask)
                cut,n,after=get(inner,slot,g,s,equipment=equipment)
                if n!=int(row[6])+int(row[7]) or before-after!=n:
                    raise ValueError(f"face count {before}-{after}, cuts {n}")
                lower = inner if slot=="lower" and shoe and parts[shoe][0].stem=="SK_CH_F000_sho_cmn_002" else None
                boot=get(shoe,"shoes",upper=lower)[0] if "shoes" not in omitted else ""
                hand=get(glove,"gloves",upper=inner)[0] if "gloves" not in omitted else ""
                transfer=0
                if boot and "sho_socks" in parts[shoe][0].read_text().lower():
                    if (inner,shoe) not in checked:
                        bpy.ops.wm.read_factory_settings(use_empty=True)
                        checked[inner,shoe]=check_sock(inner,shoe,parts)
                    transfer=checked[inner,shoe]
                writer.writerow([*row[:4],before,after,transfer,"通过",base,cut,boot,hand])
            except Exception as e:
                failures+=1
                writer.writerow([*row[:4],"","","",str(e)])
                if failures<4:
                    traceback.print_exc()
                if failures>=8:
                    break
            f.flush()
            if i%50==0:
                print("CHECK",i+1,len(records),failures,flush=True)
    print("SUMMARY",len(records),"imports",len(checked),"instep cases",failures,"failures",flush=True)
    if failures:
        raise ValueError("See BP-Limb-Blender.csv")


if __name__=="__main__":
    main()
