"""Exercise actual clothing surfaces and native cages without enumerating outfits."""
import json
from pathlib import Path
import sys
import traceback
import time
import numpy as np
import bpy

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.skirt_catalog import WORK, resource_tools
from tools.check_cloth_bend import animate, unity_sample
from tools.check_limb_blender import positions
from character import import_part
from bp_garments.garment_asset import read_clothing, read_override
from bp_garments.garment_binding import distinct_clothing, resolve_sections
from bp_garments.garment_collision import collision_shapes
from bp_garments.garment_limits import install_cloth
from bp_garments.garment_drape import bake_preview
from bp_garments.garment_motion import check_saved_cloth_motion, equipped_collisions

def rows(file):
    if not file.is_file():
        return {}
    result = {}
    for line in file.read_text(encoding='utf8').splitlines():
        try:
            v=json.loads(line)
        except json.JSONDecodeError:
            continue
        result[v['ref']]=v
    return result


def test_colliders(asset, doc, binary, cache, slot, rig, body):
    """Provide the matching bare leg rig when the upper part trims calf bones.

    The isolated Unity sample expects one rig. Copy the missing leg bind frames
    to the temporary test rig only. Production uses separate, equipped owners.
    """
    try:
        return list(collision_shapes(asset,doc,binary))
    except KeyError:
        if slot != 'upper':
            raise
    from vrc.export import select
    folder = cache/'Game/Character/Creation'/body/'Lower'
    path = next(folder.glob('*naked*/Model/*bdl_naked.gltf'))
    lower = json.loads(path.read_bytes())
    raw = (path.parent/lower['buffers'][0]['uri']).read_bytes()
    before = set(bpy.data.objects)
    import_part(path,'lower')
    second, = [o for o in set(bpy.data.objects)-before if o.type=='ARMATURE']
    shapes,_,sources,missing = equipped_collisions(asset,doc,binary,dict(lower=second),
                                                   dict(lower=path.stem),lambda n:(lower,raw))
    if missing or not sources:
        raise ValueError(f"Unresolved lower collision joints {missing}")
    select(rig)
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        for j in sorted(second.data.bones,key=lambda b:len(b.parent_recursive)):
            if j.name in rig.data.edit_bones or 'Leg_J' not in j.name:
                continue
            bone = rig.data.edit_bones.new(j.name)
            bone.head = j.head_local
            bone.tail = j.tail_local
            bone.align_roll(j.matrix_local.to_3x3().col[2])
            if j.parent:
                bone.parent = rig.data.edit_bones.get(j.parent.name)
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    animate(rig)
    bpy.context.scene.frame_set(1)
    return shapes


def exercise(cache, item, slot, *, output=None, stage=True):
    ref = item['ref']
    name = ref.split('/')[-1]
    path = cache/(ref[1:]+'.gltf') if item['cached'] else WORK/'geometry'/(name+'.gltf')
    raw = cache/'garment-physics'
    source = raw/'UmodelSaved'/(ref[1:]+'.uasset')
    data = distinct_clothing(read_clothing(source))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start,scene.frame_end,scene.render.fps=1,97,24
    if not import_part(path,slot):
        raise ValueError("空模型")
    obj, = [o for o in scene.objects if o.type=='MESH' and o.find_armature()]
    obj['bp_slot']=slot
    rig=obj.find_armature()
    animate(rig)
    scene.frame_set(1)
    if not data:
        start=positions(obj)
        peak=0.
        for f in (9,17,25,33,41,49,97):
            scene.frame_set(f)
            q=positions(obj)
            if not np.isfinite(q).all():
                raise ValueError("non-finite skinned point")
            peak=max(peak,float(np.linalg.norm(q-start,axis=1).max()))
        return dict(travel=peak,loop=float(np.linalg.norm(q-start,axis=1).max()))
    doc=json.loads(path.read_bytes())
    binary=(path.parent/doc['buffers'][0]['uri']).read_bytes()
    skin=next(m for m in obj.modifiers if m.type=='ARMATURE')
    controls=bpy.data.objects.new('Probe',None)
    scene.collection.objects.link(controls)
    controls.animation_data_create().action=rig.animation_data.action
    used=set()
    panels=[]
    for i,g in enumerate(data):
        if g.override:
            key,part=g.override
            g.config=read_override(raw/item['deps'][key],part)
        shapes = test_colliders(raw/item['deps'][g.collider],doc,binary,cache,slot,rig,
                               name.split('_')[2]) if g.collider else []
        sections,recovered = resolve_sections(g,doc,binary,name,
            lambda key: read_clothing(next(raw.rglob(key+".uasset"))))
        ids={s[0] for s in sections}
        if not ids or ids & used:
            raise ValueError("ambiguous cloth "+g.name)
        used.update(ids)
        label='Probe '+str(i)
        if not install_cloth(obj,source,slot,rig,skin,None,label,shapes,g,sections,'bp_cloth_'+slot+'_'+str(i)):
            raise ValueError("Unbound cloth")
        panels.append((label,g,shapes))
    dest=(output or WORK/'unity')/name
    dest.mkdir(parents=True,exist_ok=True)
    results={}
    for mode in ('live','baked'):
        if mode=='baked':
            for label,g,shapes in panels:
                bake_preview(obj,obj.modifiers[label],rig,g,shapes,controls,scene)
        check_saved_cloth_motion(obj,scene)
        samples=json.loads(scene['bp_cloth_motion_frames'])
        if len(samples)!=97: raise ValueError("Missing frames")
        (dest/(mode+'.json')).write_text(json.dumps(samples))
        results[mode]=[max(s['displacement_mm'] for s in samples),
                       max(s['step_mm'] for s in samples),
                       max(s['step_mm'] for s in samples[-12:]),
                       round(max(s['edge_ratio_p99'] or 0. for s in samples),4),
                       round(max(s['initial_ratio_p99'] or 0. for s in samples),4)]
    if not stage:
        return results
    unity_sample(obj,None,rig,scene,dest)
    results['unity']=json.loads((dest/'Garments.json').read_text())['garments']
    return results


def main(index=0,workers=1,*,skin=False,recheck=False):
    cache=resource_tools()[1]
    catalog=json.loads((WORK/'catalog.json').read_text(encoding='utf8'))
    registry=sorted(catalog)
    if skin and recheck:
        raise ValueError("Rechecks require cloth")
    prefix = 'final' if recheck else ('skin' if skin else 'motion')
    log = WORK/(prefix+str(index)+'.jsonl')
    done=set(k for k,v in rows(log).items() if v['ok'])
    with log.open('a',encoding='utf8') as f:
        while True:
            metadata=rows(WORK/'physics.jsonl')
            ready=rows(WORK/'render.jsonl')
            queue=[k for k in registry[index::workers] if k not in done and ready.get(k,{}).get('ok')
                   and metadata.get(k,{}).get('ok') and bool(metadata[k]['assets'])!=skin]
            queue.sort(key=lambda k:('_pkt_' not in k,'裙' not in str(catalog[k]),k))
            if not queue:
                if len(metadata)>=len(registry) and len(ready)>=sum(r['ok'] for r in metadata.values()):
                    break
                time.sleep(4)
                continue
            for ref in queue[:10]:
                start=time.monotonic()
                try:
                    r=dict(ok=True,**exercise(cache,ready[ref],catalog[ref][0]['slot'],
                                              output=WORK/'recheck' if recheck else None,stage=not recheck))
                except Exception as e:
                    traceback.print_exc()
                    r=dict(ok=False,reason=str(e)[:300])
                r.update(ref=ref,elapsed=round(time.monotonic()-start,2))
                print(json.dumps(r,ensure_ascii=False),file=f,flush=True)
                done.add(ref)
                print("SWEEP",len(done),r['ok'],r['elapsed'],ref.split('/')[-1],flush=True)

if __name__=='__main__':
    main(skin='--skin' in sys.argv,recheck='--recheck' in sys.argv)
