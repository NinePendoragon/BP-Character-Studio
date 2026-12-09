"""Place static accessories in the source skeleton's joint frame."""
import struct
from pathlib import Path
import numpy as np
from part_presets import extract, fname, names_from_header

# glTF Y-up -> Blender Z-up, and cooked UE local vectors -> static_mesh.py glTF axes.
B = np.array([[1,0,0,0],[0,0,-1,0],[0,1,0,0],[0,0,0,1]],float)
U = np.eye(4)[[0,2,1,3]]


def read_offset(asset, variant):
    names = names_from_header(asset.read_bytes())
    data = asset.with_suffix(".uexp").read_bytes()
    result = np.eye(4)
    if variant not in names:
        return result
    start = data.index(fname(names,variant)+fname(names,"StructProperty"))
    size, = struct.unpack_from("<i",data,start+16)
    row = data[start+49:start+49+size]
    for key,kind,fmt in (("Rotation","Quat","<4f"),("Scale3D","Vector","<3f"),("Translation","Vector","<3f")):
        if key not in names or kind not in names:
            continue
        tag = fname(names,key)+fname(names,"StructProperty")+struct.pack("<ii",struct.calcsize(fmt),0)+fname(names,kind)+bytes(17)
        offset = row.find(tag)
        if offset<0:
            continue
        v=struct.unpack_from(fmt,row,offset+len(tag))
        if key=="Translation":
            result[:3,3]=np.array(v)*.01
        elif key=="Scale3D":
            result[:3,:3] = result[:3,:3] @ np.diag(v)
        else:
            x,y,z,w=v
            result[:3,:3]=[[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],
                           [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],
                           [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]]
    return U @ result @ U


def accessory_offset(name,variant,cache,exe,pak):
    folder=cache/"part-presets"
    folder.mkdir(exist_ok=True)
    part="CP_"+name.split("_",1)[1]
    cp=extract([part],folder,exe,pak).get(part)
    if cp:
        refs=[Path(n).name for n in names_from_header(cp.read_bytes()) if "/OffsetList/OF_" in n]
        if len(refs)==1:
            asset=extract(refs,folder,exe,pak).get(refs[0])
            if asset:
                return read_offset(asset,variant)
    return np.eye(4)


def bind_accessory(objects,owner,source,anchor,offset):
    import bpy
    from mathutils import Matrix
    from face_surface import frames, load
    names,matrices=frames(*load(source))
    joint=matrices[names.index(anchor)]
    target=Matrix((B @ joint @ offset @ B.T).tolist())
    roots=[(obj,obj.matrix_world.copy()) for obj in objects if obj.parent not in objects]
    for obj,local in roots:
        obj.parent=owner
        obj.parent_type="BONE"
        obj.parent_bone=anchor
        bpy.context.view_layer.update()
        obj.matrix_world=target @ local
        obj["bp_joint_frame"]=anchor
    bpy.context.view_layer.update()
