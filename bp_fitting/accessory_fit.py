"""Place rigid and skinned accessories in the source skeleton's joint frame."""
import struct
import numpy as np
from bp_assets.part_presets import extract, fname, names_from_header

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


ANCHORS = {
    "AccessoryHeadTop": "Head_J", "AccessoryHeadMid": "Head_J",
    "AccessoryHeadLow": "Head_J", "AccessoryHeadEar": "Head_J",
    "AccessoryBodyBack": "Spine2_J", "AccessoryHipBack": "Hip_J",
    "AccessoryFinger": "R_Ring1_J",
}


def mount(package, location, appearance, cache, exe, pak):
    from bp_assets.player_parts import body_variant, properties, name_at
    from bp_character.body_shape import import_name
    folder = cache/"part-presets"
    cp = extract([package], folder, exe, pak)[package]
    header = cp.read_bytes()
    names = names_from_header(header)
    fields = properties(names, cp.with_suffix(".uexp").read_bytes())[0]
    anchor = ANCHORS.get(location)
    if "AccessoryLocation" in fields:
        socket = name_at(names, fields["AccessoryLocation"][1], 0).split("::")[-1]
        anchor = {"R_IndexFinger2":"R_Index2_J", "HandR":"R_Wrist_J", "HandL":"L_Wrist_J",
                  "Head":"Head_J", "BodyBack":"Spine2_J", "HipBack":"Hip_J"}.get(socket, anchor)
    if not anchor:
        raise ValueError(f"{package} 未知配饰挂点 {location}")
    variant = body_variant(appearance)
    offset = np.eye(4)
    name = None
    if "OffsetListAsset" in fields:
        ref, = struct.unpack("<i",fields["OffsetListAsset"][1])
        if ref:
            name = import_name(header, names, ref)
            asset = extract([name],folder,exe,pak).get(name)
            if not asset:
                raise ValueError(f"{package} 缺少配饰偏移表 {name}")
            # UE omits an identity transform from these tagged properties.
            offset = read_offset(asset,variant)
    scale = np.linalg.norm((B @ offset @ B.T)[:3, :3], axis=0)
    return anchor, offset, {"anchor":anchor, "variant":variant, "offset":name, "scale":scale.tolist()}


def bind_accessory(objects, rig, owner, source, anchor, offset):
    """Place in bind space before body scaling. All geometry goes through Character skin."""
    import bpy
    from mathutils import Matrix
    from bp_character.face_surface import frames, load
    names, matrices = frames(*load(source))
    joint = matrices[names.index(anchor)]
    target = Matrix((B @ joint @ offset @ B.T).tolist())
    meshes = [o for o in objects if o.type=="MESH" and len(o.data.vertices)
              and not any(c.name.startswith("glTF_not_exported") for c in o.users_collection)]
    if not meshes:
        raise ValueError(f"{anchor} 没有可绑定的配饰网格")
    for obj in objects:
        if obj.parent not in objects:
            obj.matrix_world = target @ obj.matrix_world
    bpy.context.view_layer.update()
    if rig is None:
        for mesh in meshes:
            group = mesh.vertex_groups.new(name=anchor)
            group.add(list(range(len(mesh.data.vertices))), 1., "REPLACE")
            mesh.modifiers.new("Accessory skin","ARMATURE").object = owner
    else:
        # Keep the glTF's local inverse bind matrices. Its Root_J is NOT the player root.
        follow = rig.constraints.new("CHILD_OF")
        follow.target, follow.subtarget = owner, anchor
        follow.inverse_matrix = (owner.matrix_world @ owner.data.bones[anchor].matrix_local).inverted()
        rig["bp_mount_rotation"] = list(target.to_quaternion())
    bpy.context.view_layer.update()
    for mesh in meshes:
        arm = rig if rig is not None else owner
        valid = {group.index for group in mesh.vertex_groups if group.name in arm.data.bones}
        if mesh.find_armature() != arm or any(
                not any(g.group in valid and g.weight > 0 for g in v.groups) for v in mesh.data.vertices):
            raise ValueError(f"{mesh.name} 配饰存在未绑定顶点或缺少蒙皮骨架")
    return sum(len(o.data.vertices) for o in meshes)
