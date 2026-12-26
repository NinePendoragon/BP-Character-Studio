"""Extend Blender's mesh audit to locally available headwear and inner layers."""
import csv
import sys
from pathlib import Path
from functools import lru_cache

import bpy
import numpy as np

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.check_limb_blender import GEOM, CACHE, OUT, POSES, pose, positions, load_mesh
from tools.check_outfit_3d import inspect, POSES as LABELS
from bp_assets.player_parts import read_part, outfit_mesh, LOCATIONS
from bp_fitting.clothing_fit import underwear_coverage


@lru_cache(None)
def capture(slot, asset, skin):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    obj = load_mesh(asset.stem, slot, {asset.stem:(asset, False)})
    names = [m.name if m else '' for m in obj.data.materials]
    rig = obj.find_armature()
    samples = []
    for angles in POSES[:1 if slot in ('hair','hat') else 3]:
        if rig:
            pose(rig, angles)
        samples.append(positions(obj))
    obj.data.calc_loop_triangles()
    tris = [t for t in obj.data.loop_triangles
            if not skin or '_skin_' in names[t.material_index].lower()]
    if not tris:
        return None
    key = 'layer-' + asset.stem + ('-skin' if skin else '')
    np.savez(GEOM/(key+'.npz'), xyz=np.stack(samples), names=names,
             faces=np.array([tuple(t.vertices) for t in tris]),
             slots=np.array([t.material_index for t in tris]))
    return key


def main():
    if not bpy.app.background or bpy.data.filepath:
        raise RuntimeError("Requires blank background Blender")
    GEOM.mkdir(exist_ok=True)
    catalog = {}
    for slot in ('hat','hair','underwear','upper','lower'):
        catalog[slot] = {}
        for cp in sorted((CACHE/'part-presets').glob('**/Player/'+LOCATIONS[slot]+'/CP_*.uasset')):
            part = read_part(cp)
            if any(ref and (CACHE/(ref.lstrip('/').split('.')[0]+'.gltf')).is_file()
                   for ref in (*part.meshes,*part.mirrored)):
                catalog[slot][cp.stem] = part
    print('Local CP', {k:len(v) for k,v in catalog.items()},flush=True)
    with (OUT/'BP-Outfit-Layers.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['部位','内层','外层','内层模型','外层模型','类型','姿态','相交面二元组','六向可见组','交线总长mm','六向可见交线长mm','内层材质','外层材质','示例交点XYZ毫米'])
        for a,b in [('hair','hat'), ('underwear','upper'), ('underwear','lower')]:
            for x,inner in catalog[a].items():
                for y,outer in catalog[b].items():
                    if x[6:10]!=y[6:10] or y.endswith('_naked'):
                        continue
                    packages={a:x,b:y}
                    equipped={a:inner,b:outer}
                    locations={LOCATIONS[k]:v for k,v in packages.items()}
                    replacement, omit = underwear_coverage(packages,CACHE) if a=='underwear' else (None,False)
                    seen=set()
                    for flipped in ([False,True] if a=='hair' and inner.mirrored else [False]):
                        refs=tuple(outfit_mesh(k,v,equipped,locations,k=='hair' and flipped) for k,v in equipped.items())
                        if refs in seen:
                            continue
                        seen.add(refs)
                        paths=[CACHE/(ref.lstrip('/').split('.')[0]+'.gltf') if ref else None for ref in refs]
                        prefix=['帽子' if a=='hair' else '内搭',x,y,*[p.stem if p else '' for p in paths]]
                        if omit or not all(paths):
                            w.writerow([*prefix,'占槽跳过' if omit else '无可见部件'])
                            continue
                        if not all(p.is_file() for p in paths):
                            w.writerow([*prefix,'缺少指定网格'])
                            continue
                        u=capture(a,paths[0],bool(replacement))
                        v=capture(b,paths[1],False)
                        if not u or not v:
                            w.writerow([*prefix,'无剩余面'])
                            continue
                        for p,label in enumerate(LABELS[:1 if a=='hair' else 3]):
                            w.writerow([*prefix,'仅保留皮肤' if replacement else '完整',label,*inspect(u,v,p)])
                        f.flush()
    print('Layer check done', capture.cache_info(),flush=True)


if __name__=='__main__':
    main()
