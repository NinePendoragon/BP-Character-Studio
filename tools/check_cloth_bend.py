"""Exercise production Blender live and baked clothing on a controlled knee bend."""
import json
from pathlib import Path
import sys

import bpy
import numpy as np

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.check_limb_blender import CACHE, OUT, POSES, part, positions, pose
from character import import_part
from bp_garments.garment_asset import read_clothing, read_override
from bp_garments.garment_binding import section_bindings
from bp_garments.garment_limits import install_cloth
from bp_garments.garment_collision import boot_support, collision_shapes
from bp_garments.garment_drape import bake_preview
from bp_fitting.clothing_fit import equipment_opacity_mask


def animate(rig):
    for step, angles in zip((1, 9, 17, 25, 33, 41, 49), (0, 0, 1, 2, 2, 1, 0)):
        pose(rig, POSES[angles])
        for bone in rig.pose.bones:
            if bone.name[2:] in ('ForeArm_J','Wrist_J','Leg_J','Foot_J','UpLeg_J','Arm_J'):
                bone.keyframe_insert('rotation_quaternion', frame=step)


def sample(obj, shoe, scene, out):
    record={}
    for label, mesh in [('body',obj),('shoe',shoe)]:
        mesh.data.calc_loop_triangles()
        names=[mat.name if mat else '' for mat in mesh.data.materials]
        tris=[tri for tri in mesh.data.loop_triangles if 'outline' not in names[tri.material_index].lower()
              and not names[tri.material_index].lower().startswith('dummy_')]
        record[label+'_faces']=np.array([tuple(tri.vertices) for tri in tris],np.int32)
        record[label+'_names']=np.array([names[tri.material_index] for tri in tris])
        record[label]=[]
    for frame in range(scene.frame_start, scene.frame_end+1):
        scene.frame_set(frame)
        for label, mesh in [('body',obj),('shoe',shoe)]:
            v=positions(mesh)
            if len(v)!=len(mesh.data.vertices):
                raise ValueError('Changed topology')
            record[label].append(v)
    np.savez(out, **record)
    print('Saved',out,flush=True)


def unity_sample(body, shoe, rig, scene, out):
    """Stage the same mesh separation, collision hulls and UV2 used for the PC export."""
    from vrc.cloth_export import footwear_points, move_cloth_sections
    from vrc.export import select
    scene.frame_set(1)
    body['bp_pose_controls']=rig.name
    copy=body.copy()
    copy.data=body.data.copy()
    scene.collection.objects.link(copy)
    copy.modifiers.clear()
    cloths=move_cloth_sections(body,copy,rig,out,select,{},footwear_points(shoe) if shoe is not None else None)
    if not cloths:
        raise ValueError("No simulated render panels")
    if len(cloths)==1:
        write_bend(cloths[0],rig,scene,out)
        return
    records=json.loads((out/'Garments.json').read_text())['garments']
    for i, (cloth, record) in enumerate(zip(cloths,records,strict=True)):
        folder=out.with_name(out.name+'-layer'+str(i))
        folder.mkdir(exist_ok=True)
        record['renderer']='BP_Cloth_0'
        (folder/'Garments.json').write_text(json.dumps({'garments':[record]}))
        write_bend(cloth,rig,scene,folder)


def write_bend(cloth,rig,scene,out):
    mesh=cloth.data
    mesh.calc_loop_triangles()
    bones=list(rig.pose.bones)
    lookup={bone.name:i for i,bone in enumerate(bones)}
    def pack(array,kind='<f4'):
        return np.asarray(array,dtype=kind).tobytes()
    # y-up, reflected to Unity, in world metres. All mesh bones start at
    # identity and each animated transform is a rest-to-frame delta.
    convert=np.array([[-1.,0.,0.,0.],[0.,0.,1.,0.],[0.,-1.,0.,0.],[0.,0.,0.,1.]])
    obj_world=convert @ np.asarray(cloth.matrix_world)
    world=convert @ np.asarray(rig.matrix_world)
    pivots = [(world @ np.asarray(p.bone.matrix_local))[:3,3] for p in bones]
    (out/'pivots.bin').write_bytes(pack(pivots))
    with (out/'bend.dat').open('wb') as file:
        file.write(pack([len(mesh.vertices),len(mesh.loop_triangles),len(bones),scene.frame_end],'<i4'))
        for bone in bones:
            name=bone.name.encode()
            file.write(pack([len(name)],'<i4')+name)
        vertex_uv={}
        for loop in mesh.loops:
            vertex_uv[loop.vertex_index]=tuple(mesh.uv_layers[1].data[loop.index].uv)
        for v in mesh.vertices:
            point=obj_world[:3,:3]@v.co+obj_world[:3,3]
            weights=sorted([(g.weight,lookup[cloth.vertex_groups[g.group].name]) for g in v.groups
                            if g.weight>0 and cloth.vertex_groups[g.group].name in lookup],reverse=True)[:4]
            if not weights:
                raise ValueError("Unweighted cloth")
            weights.extend([(0.,0)]*(4-len(weights)))
            file.write(pack(point)+pack(vertex_uv[v.index]))
            file.write(pack([i for w,i in weights],'<i4'))
            w=np.array([w for w,i in weights])
            file.write(pack(w/w.sum()))
        file.write(pack([tuple(t.vertices) for t in mesh.loop_triangles],'<i4'))
        inverse=np.linalg.inv(np.stack([world@np.asarray(p.bone.matrix_local) for p in bones]))
        for frame in range(1,scene.frame_end+1):
            scene.frame_set(frame)
            transforms=np.stack([world@np.asarray(p.matrix) for p in bones])@inverse
            file.write(pack(transforms[:,:3,:]))
    print('Staged Unity sample',len(mesh.vertices),len(mesh.polygons),flush=True)


def main(upper, shoes, label, case=""):
    if bpy.data.filepath or not bpy.app.background:
        raise RuntimeError('Start with a blank background process')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene
    scene.frame_start,scene.frame_end=1,49
    scene.render.fps=24
    model,boot=part(upper)[0],part(shoes)[0]
    assets={p.stem:p for p in (CACHE/'garment-physics').rglob('*.uasset')}
    source=assets[model.stem]
    garment,=read_clothing(source)
    if garment.override:
        package, name=garment.override
        garment.config=read_override(assets[package.split('/')[-1]],name)
    doc=json.loads(model.read_bytes())
    binary=(model.parent/doc['buffers'][0]['uri']).read_bytes()
    shapes=list(collision_shapes(assets[garment.collider],doc,binary)) if garment.collider else []
    sections=list(section_bindings(garment.render_data,doc,binary,garment.xyz))
    import_part(model,'upper',shoe_mask=equipment_opacity_mask(shoes,CACHE),outer_parts={'shoes':boot.stem})
    obj,=[o for o in scene.objects if o.type=='MESH' and o.find_armature()]
    obj['bp_slot']='upper'
    rig=obj.find_armature()
    fit = garment.name, boot.stem, rig.data.bones
    native_shapes = shapes
    shapes = native_shapes + list(boot_support(*fit))
    import_part(boot,'shoes')
    shoe,=[o for o in scene.objects if o.type=='MESH' and o.find_armature() and o!=obj]
    shoe['bp_slot']='shoes'
    for arm in (rig,shoe.find_armature()):
        animate(arm)
    scene.frame_set(1)
    out=OUT/'outfit-bend'/case
    out.mkdir(exist_ok=True)
    if label!='unity':
        sample(obj,shoe,scene,out/(label+'-skin.npz'))
    scene.frame_set(1)
    skin=next(m for m in obj.modifiers if m.type=='ARMATURE')
    if not install_cloth(obj,source,'upper',rig,skin,None,'Test cloth',shapes,garment,sections,'bp_cloth_upper_0'):
        raise ValueError('Could not attach cloth')
    # Retain exactly the render faces that receive cloth movement. Avoid
    # counting the garment's built-in legs as additional fabric panels.
    from vrc.cloth_export import _data, render_constraints, solver_object
    mod = obj.modifiers['Test cloth']
    sim = solver_object(mod.node_group)
    prefixes = sorted({n.inputs["Name"].default_value[:-6] for n in mod.node_group.nodes
                       if n.bl_idname == "GeometryNodeInputNamedAttribute"
                       and n.inputs["Name"].default_value.endswith("_weight")})
    bindings = [(_data(obj.data, p+"weight"), _data(obj.data, p+"bary", 3),
                 np.column_stack([_data(obj.data, p+str(i), integer=True) for i in range(3)]))
                for p in prefixes]
    limit = render_constraints(bindings, _data(sim.data, "bp_max_distance"), None)[0]
    np.save(out/'moving.npy', limit > 1e-7)
    if label=='unity':
        unity_sample(obj,shoe,rig,scene,out)
        return
    sample(obj,shoe,scene,out/(label+'-live.npz'))
    scene.frame_set(1)
    preview_shapes = native_shapes + list(boot_support(*fit, baked=True))
    bake_preview(obj,obj.modifiers['Test cloth'],rig,garment,preview_shapes,rig,scene)
    sample(obj,shoe,scene,out/(label+'-baked.npz'))


if __name__=='__main__':
    main(*sys.argv[sys.argv.index('--')+1:])
