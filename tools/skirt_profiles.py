"""Check the fitted cloth cage and secondary chains on the garment inventory in Blender."""
import json
from pathlib import Path
import sys
import traceback
from unittest.mock import patch

import bpy
import numpy as np
from mathutils import Quaternion

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.skirt_sweep import WORK, rows, resource_tools, import_part, read_clothing, distinct_clothing
from bp_character.assemble import join_character, add_pose_controls
from bp_character.body_shape import apply_shape
from bp_actions.character_actions import write_action
from bp_garments.garment_motion import neutral_cloth_transforms, cloth_skin
from bp_garments.garment_bones import linked_profile
from bp_garments.kimono_sleeves import bake
from bp_assets.part_presets import extract
from vrc.garment_chains import prepare, write_bindings


def check_chain(scene, rig, name, item, files, cache, body=None):
    slot = item['slot']
    scene['bp_part_meshes'] = json.dumps({slot:name})
    scene['bp_part_packages'] = json.dumps({slot:item['part']})
    blueprint, profile, _ = linked_profile(item['part'], name)
    if not blueprint:
        raise ValueError('Missing linked blueprint')
    if any(c.get('unresolved') for c in profile.values()):
        lower = next((cache/'Game/Character/Creation'/item['body']/'Lower').glob('*naked*/Model/*bdl_naked.gltf'))
        if lower.stem not in files:
            before = set(scene.objects)
            import_part(lower,'lower')
            other, = [o for o in set(scene.objects)-before if o.type=='MESH' and o.find_armature()]
            other['bp_slot'] = other.find_armature()['bp_slot'] = 'lower'
            files[lower.stem] = lower
        scene['bp_part_meshes'] = json.dumps({slot:name,'lower':lower.stem})
    recipe = prepare(scene)
    stats = dict(blueprint=blueprint, nodes=len(profile), chains=len(recipe['chains']),
                 skipped=recipe['skipped'])
    if profile:
        stats['shared'] = sum(len(r.get('colliderSlots',{})) for r in recipe['chains'])
        body = body or join_character()
        controls = add_pose_controls(body)
        dest = WORK/'chains'/name
        dest.mkdir(exist_ok=True,parents=True)
        write_bindings(recipe,body,controls,{},dest)
        transfer = json.loads((dest/'GarmentChains.json').read_text(encoding='utf8'))
        if transfer["skipped"] or len(transfer["chains"]) != len(profile):
            raise ValueError(transfer['skipped'])
        stats['planes'] = sum(len(r['planes']) for r in recipe['chains'])
        stats['profiles'] = sum(bool(r['perJoint']) for r in recipe['chains'])
        bones = []
        for b in sorted(controls.data.bones,key=lambda b:len(b.parent_recursive)):
            x,y,z = controls.matrix_world @ b.head_local
            bones.append(dict(name=b.name,parent=b.parent.name if b.parent else '',x=-x,y=z,z=-y))
        (dest/'rest.json').write_text(json.dumps(dict(bones=bones)),encoding='utf8')
        root = controls.pose.bones['Root_J']
        values = np.array([tuple(Quaternion((.2,.5,.7), a)) for a in (0., .65, -.65, 0., 0.)])
        action = write_action(controls, 'Bend', 'test', [(root,'rotation_quaternion',values)],
                              np.array([1.,6.,12.,18.,45.]), {'actions':[]})
        if not bake(action, controls, rig, 30.):
            raise ValueError('Motion missing')
        curves = action.layers[0].strips[0].channelbags[0].fcurves
        generated = [c for c in curves if c.data_path != root.path_from_id('rotation_quaternion')]
        if not generated or len(generated)%4:
            raise ValueError('Incomplete chain keys')
        values = np.array([[p.co[1] for p in c.keyframe_points] for c in generated]).reshape(len(generated)//4,4,-1)
        if not np.allclose(np.linalg.norm(values,axis=1),1.,atol=1.e-5):
            raise ValueError('Invalid rotations')
        stats.update(joints=len(values), frames=values.shape[2],
                     peak=float(np.degrees(2*np.arccos(np.clip(abs(values[:,0]).min(),0,1)))))
    return stats


def exercise(ref, item, cached, tools, cloth, anim):
    exe,cache,pak,_ = tools
    name = ref.split('/')[-1]
    path = cache/(ref[1:]+'.gltf') if cached else WORK/'geometry'/(name+'.gltf')
    slot = item['slot']
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    import_part(path,slot)
    obj, = [o for o in scene.objects if o.type=='MESH' and o.find_armature()]
    rig = obj.find_armature()
    obj['bp_slot'] = rig['bp_slot'] = slot
    out = {}
    files = {name:path}
    with patch('face_surface.mesh_file',side_effect=files.get):
        if cloth:
            assets = distinct_clothing(read_clothing(cache/'garment-physics/UmodelSaved'/(ref[1:]+'.uasset')))
            subset = {slot:name}
            rigs = {slot:rig}
            if any(b not in rig.data.bones for g in assets for row in g.bones for b,_ in row):
                lower = next((cache/'Game/Character/Creation'/item['body']/'Lower').glob('*naked*/Model/*bdl_naked.gltf'))
                before = set(scene.objects)
                import_part(lower,'lower')
                other, = [o for o in set(scene.objects)-before if o.type=='MESH' and o.find_armature()]
                other['bp_slot'] = other.find_armature()['bp_slot'] = 'lower'
                rigs['lower'] = other.find_armature()
                files[lower.stem] = lower
                subset['lower'] = lower.stem
                obj = join_character()
            initial = [(p,p.scale.copy()) for arm in rigs.values() for p in arm.pose.bones]
            cases = []
            for end in (0.,1.):
                app = dict(body_type=8 if item['body'][0]=='F' else 2,slider=[end]*3)
                with patch("face_surface.mesh_file",side_effect=files.get):
                    apply_shape(obj,app,subset,cache,exe,pak)
                transforms = neutral_cloth_transforms(obj)
                points = np.concatenate([cloth_skin(g,slot,rigs,obj.find_armature(),transforms)[2] for g in assets])
                cases.append(dict(package=obj['bp_body_shape_source'],scale=obj['bp_root_scale'],
                                  extent=np.ptp(points,axis=0).tolist(),count=len(points)))
                for pose, scale in initial:
                    pose.scale = scale
                bpy.context.view_layer.update()
            if np.allclose(cases[0]['extent'],cases[1]['extent']):
                raise ValueError('Cage unchanged')
            out['fit'] = cases
        if anim:
            out.update(check_chain(scene,rig,name,item,files,cache,obj if obj.get("bp_slot")=="character" else None))
    return out


def main():
    tools = resource_tools()
    catalog = json.loads((WORK/'catalog.json').read_text(encoding='utf8'))
    ready = rows(WORK/'render.jsonl')
    meta = rows(WORK/'physics.jsonl')
    animation = {r['cp']:r['anim'] for r in map(json.loads,(WORK/'parts.jsonl').read_text(encoding='utf8').splitlines()) if r.get('anim')}
    target = WORK/'profiles_v2.jsonl'
    done = rows(target)
    extract(set(animation.values()),tools[1]/'garment-physics',tools[0],tools[2])
    with target.open('a',encoding='utf8') as f:
        for ref, parts in sorted(catalog.items()):
            if done.get(ref,{}).get('ok') or not ready.get(ref,{}).get('ok'):
                continue
            part = next((p for p in parts if p['part'] in animation),parts[0])
            cloth = bool(meta[ref]['assets'])
            anim = animation.get(part['part'])
            if not (cloth or anim):
                continue
            try:
                result = exercise(ref,part,ready[ref]['cached'],tools,cloth,anim)
                result['ok'] = not result.get('skipped')
            except Exception as exc:
                traceback.print_exc()
                result = dict(ok=False,reason=repr(exc))
            print(json.dumps(dict(result,ref=ref)),file=f,flush=True)


if __name__ == '__main__':
    main()
