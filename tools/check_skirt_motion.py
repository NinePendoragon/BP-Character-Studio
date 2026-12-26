"""Blank background Blender, after skirt_sample.py. No outfit combinations."""
import csv
import json
from pathlib import Path
import sys
import traceback

import bpy
import numpy as np

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.check_cloth_bend import animate, unity_sample
from tools.check_limb_blender import CACHE, OUT, part, positions
from character import import_part
from bp_garments.garment_asset import read_clothing, read_override
from bp_garments.garment_binding import section_bindings
from bp_garments.garment_collision import collision_shapes
from bp_garments.garment_limits import install_cloth
from bp_garments.garment_drape import bake_preview
from bp_garments.garment_motion import check_saved_cloth_motion


def run(row, raw):
    tag, title, code, cp, name, expected, state = row
    bpy.ops.wm.read_factory_settings(use_empty=True)
    path, _ = part(cp)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end, scene.render.fps = 1, 97, 24
    slot = 'upper' if code.startswith('bdu') else 'lower'
    if not path.is_file() or path.stem != name or not import_part(path, slot):
        raise ValueError('缺少模型')
    mesh, = [o for o in scene.objects if o.type=='MESH' and o.find_armature()]
    mesh['bp_slot'] = slot
    rig = mesh.find_armature()
    animate(rig)
    scene.frame_set(1)
    # Measure cloth and skirt vertices, never the uncovered feet.
    materials = [m.name.lower() if m else '' for m in mesh.data.materials]
    valid = {i for i, name in enumerate(materials) if name.startswith("m_ch_")
             and not any(t in name for t in ("_skin_", "outline", "_socks", "_spats"))}
    ids = sorted({i for f in mesh.data.polygons if f.material_index in valid for i in f.vertices})
    origin = positions(mesh)[ids]
    scene.frame_set(25)
    travel = np.linalg.norm(positions(mesh)[ids]-origin,axis=1).max()
    scene.frame_set(1)
    source = raw[name]
    data = read_clothing(source)
    if len(data)!=int(expected):
        raise ValueError('布料分区不一致')
    folder = OUT/'skirt-motion'/code
    folder.mkdir(parents=True,exist_ok=True)
    if not data:
        peak = 0.
        prev = origin
        for f in range(2,98):
            scene.frame_set(f)
            xyz = positions(mesh)[ids]
            peak = max(peak, float(np.linalg.norm(xyz-prev,axis=1).max()))
            prev = xyz
        yield ['骨骼',97,0,round(float(travel)*1000,2),round(peak*1000,2),
               round(float(np.linalg.norm(prev-origin,axis=1).max())*1000,2),'','未引用 NvCloth']
        return
    garment, = data
    if garment.override:
        key, obj = garment.override
        garment.config = read_override(raw[key.split('/')[-1]],obj)
    doc = json.loads(path.read_bytes())
    binary = (path.parent/doc['buffers'][0]['uri']).read_bytes()
    shapes = list(collision_shapes(raw[garment.collider],doc,binary)) if garment.collider else []
    sections = list(section_bindings(garment.render_data,doc,binary,garment.xyz))
    skin = next(m for m in mesh.modifiers if m.type=='ARMATURE')
    label = 'Test cloth'
    if not install_cloth(mesh,source,slot,rig,skin,None,label,shapes,garment,sections,'bp_cloth_'+slot+'_0'):
        raise ValueError('可见布料绑定失败')
    controls = bpy.data.objects.new('Test action', None)
    scene.collection.objects.link(controls)
    controls.animation_data_create().action = rig.animation_data.action
    for mode in ['实时','烘焙']:
        if mode=='烘焙':
            bake_preview(mesh,mesh.modifiers[label],rig,garment,shapes,controls,scene)
        check_saved_cloth_motion(mesh,scene)
        samples = json.loads(scene['bp_cloth_motion_frames'])
        (folder/(mode+'.json')).write_text(json.dumps(samples))
        peak = max(r['displacement_mm'] for r in samples)
        step = max(r['step_mm'] for r in samples)
        still = max(r['step_mm'] for r in samples[-12:])
        stretch = max(r['edge_ratio_p99'] or 0 for r in samples)
        if not np.isfinite([peak,step,still,stretch]).all() or len(samples)!=97:
            raise ValueError('时间序列无效')
        yield [mode,len(samples),len(garment.xyz),peak,step,still,round(stretch,3),'已采样']
    unity_sample(mesh,None,rig,scene,folder)


def main():
    if bpy.data.filepath or not bpy.app.background:
        raise RuntimeError('Requires blank background Blender')
    raw = {p.stem:p for p in (CACHE/'garment-physics').rglob('*.uasset')}
    with (OUT/'BP-Skirt-Sample.csv').open(encoding='utf-8-sig') as f:
        rows = list(csv.reader(f))[1:]
    report = 'BP-Skirt-Results.csv'
    if '--skin-only' in sys.argv:
        rows = [r for r in rows if r[5]=='0']
        report = 'BP-Skirt-Skin.csv'
    with (OUT/report).open('w',encoding='utf-8-sig',newline='') as f:
        w = csv.writer(f)
        w.writerow(['来源','名称','款式','模式','帧','粒子','位移峰值mm','最大帧差mm','末段帧差或回位误差mm','P99边长比','状态'])
        for row in rows:
            try:
                for values in run(row,raw):
                    w.writerow([*row[:3],*values])
                    f.flush()
            except Exception as e:
                traceback.print_exc()
                w.writerow([*row[:3],'异常',0,'','','','','',str(e)[:160]])
                f.flush()


if __name__=='__main__':
    main()
