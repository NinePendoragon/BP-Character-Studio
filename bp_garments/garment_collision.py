"""Build skinned Blender cloth colliders from the equipped UE physics asset."""
import math
import re
import struct

import numpy as np
from bp_fitting.accessory_fit import B, U
from bp_character.face_surface import frames
from bp_assets.part_presets import fname, names_from_header
from bp_assets.player_parts import name_at, properties


def capsule(length,r0,r1):
    # UE Radius0 is on +Z. Build rings in ascending Z to keep winding outward.
    r0,r1 = r1,r0
    if min(length,r0,r1)<0 or max(r0,r1)==0:
        raise ValueError("装备胶囊碰撞体的长度或半径无效")
    if length<=abs(r0-r1):
        center = -length/2 if r0>=r1 else length/2
        rings = [(max(r0,r1),center,a) for a in np.linspace(-math.pi/2,math.pi/2,17)]
    else:
        join = math.asin((r0-r1)/length)
        lower = np.linspace(-math.pi/2,join,9) if r0 else [0.]
        upper = np.linspace(join,math.pi/2,9) if r1 else [0.]
        rings = [(r0,-length/2,a) for a in lower] + [(r1,length/2,a) for a in upper]
    verts, faces, last = [], [], []
    for r,z,angle in rings:
        radius = r*math.cos(angle)
        row = []
        for i in range(1 if radius < 1e-6 else 32):
            theta = 2*math.pi*i/32
            row.append(len(verts))
            verts.append((radius*math.cos(theta),radius*math.sin(theta),z+r*math.sin(angle)))
        if last:
            for i in range(32):
                j = (i+1)%32
                if len(last)==1:
                    faces.append((last[0],row[j],row[i]))
                elif len(row)==1:
                    faces.append((last[i],last[j],row[0]))
                else:
                    faces.append((last[i],last[j],row[j],row[i]))
        last = row
    return np.asarray(verts),faces


def collision_shapes(asset,doc,binary, *, resolve_missing=None):
    """Use the bind frame of the equipped skin that supplies each collision joint."""
    names = names_from_header(asset.read_bytes())
    data = asset.with_suffix(".uexp").read_bytes()
    joints,matrices = frames(doc,binary)
    bind = dict(zip(joints,matrices))
    tag = fname(names,"AggGeom")+fname(names,"StructProperty")
    for match in re.finditer(re.escape(tag),data):
        setup = properties(names,data,match.start())[0]
        bone = name_at(names,setup["BoneName"][1],0)
        if bone not in bind and resolve_missing is not None:
            frame = resolve_missing(bone)
            if frame is None:
                continue
            bind[bone] = frame
        shapes = properties(names,setup["AggGeom"][1])[0]
        for kind,(_,payload) in shapes.items():
            count, = struct.unpack_from("<I",payload)
            offset = 53
            for _ in range(count):
                fields,offset = properties(names,payload,offset)
                enabled = fields.get("CollisionEnabled")
                if enabled and name_at(names,enabled[1],0).endswith(("NoCollision","QueryOnly")):
                    continue
                def value(key,fmt="f"):
                    return struct.unpack("<"+fmt,fields[key][1])
                if kind=="BoxElems":
                    dims = np.array([value(k)[0] for k in "XYZ"])*.5
                    verts = np.array([(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),
                                      (-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)])*dims
                    faces = [(3,2,1,0),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]
                elif kind in ("SphereElems","SphylElems","TaperedCapsuleElems"):
                    radii = [value(k)[0] for k in ("Radius0","Radius1")] if kind=="TaperedCapsuleElems" else [value("Radius")[0]]*2
                    verts,faces = capsule(value("Length")[0] if "Length" in fields else 0.,*radii)
                else:
                    raise ValueError(f"不支持的衣物碰撞形状 {kind}")
                pitch,yaw,roll = np.deg2rad(value("Rotation","3f") if "Rotation" in fields else (0,0,0))
                cp,cy,cr = np.cos([pitch,yaw,roll])
                sp,sy,sr = np.sin([pitch,yaw,roll])
                rot = np.array([[cp*cy,sr*sp*cy-cr*sy,-cr*sp*cy-sr*sy],
                                [cp*sy,sr*sp*sy+cr*cy,-cr*sp*sy+sr*cy],
                                [sp,-sr*cp,cr*cp]])
                transform = B @ bind[bone] @ U
                center = value("Center","3f") if "Center" in fields else (0,0,0)
                local = (verts @ rot.T + center)*.01
                yield bone, local @ transform[:3,:3].T + transform[:3,3], [face[::-1] for face in faces]


def add_collisions(body,rig,shapes,cloth,config,frame_tree=None, *, owners=None):
    import bpy
    coll = bpy.data.collections.new("裙摆 · 装备碰撞体")
    bpy.context.scene.collection.children.link(coll)
    by_rig = {}
    for shape in shapes:
        owner = (owners or {}).get(shape[0], rig)
        by_rig.setdefault(owner, []).append(shape)
    for owner, group in by_rig.items():
        _collision_mesh(body,owner,group,cloth,config,frame_tree,coll)


def _collision_mesh(body,rig,shapes,cloth,config,frame_tree,coll):
    import bpy
    vs,polys,groups = [],[],[]
    for bone,points,faces in shapes:
        start = len(vs)
        vs.extend(points.tolist())
        polys.extend([start+i for i in face] for face in faces)
        groups.append((bone,list(range(start,len(vs)))))
    mesh = bpy.data.meshes.new("装备碰撞面")
    mesh.from_pydata(vs,[],polys)
    mesh.update()
    obj = bpy.data.objects.new("裙摆 · 身体碰撞",mesh)
    coll.objects.link(obj)
    obj.parent = body.parent
    obj.matrix_world = body.matrix_world.copy()
    for name,indices in groups:
        group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
        group.add(indices,1.,"REPLACE")
    obj.modifiers.new("跟随装备骨骼","ARMATURE").object = rig
    if frame_tree:
        obj.modifiers.new("进入布料坐标系","NODES").node_group = frame_tree
    obj.modifiers.new("裙摆碰撞","COLLISION")
    obj.collision.use = True
    obj.collision.thickness_outer = .001
    cloth.collision_settings.collection = coll
    if "CollisionThickness" in config:
        cloth.collision_settings.distance_min = config["CollisionThickness"] * .01 * body.get("bp_root_scale",1.)
    if config.get("Friction") == 0:
        obj.collision.cloth_friction = 0.
    # Render-disabled objects are omitted from Blender's render collision list.
    material = bpy.data.materials.new("装备碰撞体 · 透明")
    material.use_nodes = True
    nodes = material.node_tree.nodes
    transparent = nodes.new("ShaderNodeBsdfTransparent")
    out = next(n for n in nodes if n.type == "OUTPUT_MATERIAL")
    material.node_tree.links.new(transparent.outputs[0], out.inputs["Surface"])
    mesh.materials.append(material)
    obj.display_type = "WIRE"
    obj.hide_set(True)


def boot_support(garment, shoe, bones, *, baked=False):
    """Supplement leg hulls where fitted boots extend past the native calf.

    Coordinates are in the common F000 bind frame, before the player's limb
    scaling. Both Blender collision paths and the exported Unity hulls use
    this same geometry. Do not add supports to short or unrelated clothing.
    """
    kimono = garment == "SK_CH_F000_bdu_jpn_001_02_Clothing_3"
    tall = shoe == "SK_CH_F000_sho_gkn_001_01"
    if not kimono and garment not in ("SK_CH_F000_bdu_drs_001_03_Clothing_0",
                                      "SK_CH_F000_bdu_jun_000_01_Clothing_1"):
        return
    # Extents measured at the backs of the shafts, excluding toes and heels.
    calf = {
        "SK_CH_F000_sho_cmn_002": (.20, .49, .025, .115),
        "SK_CH_F000_sho_drs_001_03": (.24, .47, .018, .103),
        "SK_CH_F000_sho_gkn_001_01": (.21, .52, .006, .123),
        "SK_CH_F000_sho_wnt_001_04_hl_": (.175, .26, .024, .107),
    }
    for side, sign in (("L", 1), ("R", -1)):
        if kimono and shoe in calf:
            low, high, offset, radius = calf[shoe]
            bone = side + "_Leg_J__offset"
            if bone in bones:
                v, f = capsule(high-low, radius, radius)
                yield bone, v + [sign*.095, offset, (low+high)/2], f
        if tall:
            # Above the joint the outward flap follows the thigh, not the shin.
            bone = side + "_UpLeg_J__offset"
            if bone in bones:
                v, f = capsule(.060, .128, .128)
                # In the baked solver only the sparse cage samples contact.
                # Account for the measured gap between its particles and the
                # rendered flap without pushing out Unity's denser cloth.
                x = .108
                if baked:
                    if kimono:
                        x += .012
                    elif garment == "SK_CH_F000_bdu_jun_000_01_Clothing_1":
                        x += .038
                yield bone, v + [sign*x, -.018, .604], f
