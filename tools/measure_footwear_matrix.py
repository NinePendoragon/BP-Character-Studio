"""Compare the moving portions of garments with independently posed shoe meshes.

Uses saved solver runs. For the long dress select the run with the matching
ankle radius. Shoe positions and garment solver runs share one 49-frame clip.
"""
import csv
import json
from pathlib import Path
import sys
import numpy as np

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.measure_cloth_bend import OUT, tree, crossings, unity_data


def frames(xyz, faces):
    if len(xyz) != 49 or not np.isfinite(xyz).all() or not faces.size:
        raise ValueError('Missing or invalid sample')
    for points in xyz.astype(float):
        yield tree(points, faces), points[faces]


def compare(a, b):
    ta, va = a
    tb, vb = b
    candidates = np.array(ta.overlap(tb), dtype=int).reshape(-1, 2)
    if not candidates.size:
        return 0, 0.
    ids, _, lengths = crossings(va[candidates[:,0]], vb[candidates[:,1]])
    return len(ids), round(1000*lengths.sum(), 3)


def panels(folder, name):
    for mode in ('skin', 'live', 'baked'):
        with np.load(folder / (name + '-' + mode + '.npz')) as data:
            faces = data['body_faces']
            if (folder/'moving.npy').exists():
                mask = np.load(folder/'moving.npy')[faces].any(axis=1)
            else:
                mask = np.char.endswith(data['body_names'], '_out')
            yield mode, data['body'], faces[mask]
    if (folder/'unity-bend.dat').exists():
        faces, xyz = unity_data(folder)
        yield 'Unity', xyz, faces
        if (folder/'unity-native.dat').exists():
            faces, xyz = unity_data(folder, 'unity-native.dat')
            yield 'Unity 原碰撞', xyz, faces


def run():
    root = OUT/'outfit-bend'
    sources = [root, *sorted(p.parent for p in root.glob('*/test-baked.npz'))]
    overrides = {tuple(p.name.split('+')) for p in sources if '+' in p.name}
    samples = {}
    for path in sorted((root/'footwear').glob('*.npz')):
        with np.load(path) as d:
            samples[path.stem] = float(d['radius']), d['shoe'], d['shoe_faces']
    if not samples:
        raise ValueError('No footwear samples')
    with (OUT/'BP-Outfit-Bend.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        w = csv.writer(stream)
        w.writerow(['上装','鞋部','模式','采样帧','相交帧','相交三角面对','最长单帧交线mm','涉及帧'])
        for folder in sources:
            case = folder.name if folder != root else 'drs_001_03'
            case, _, selected = case.partition('+')
            for mode, xyz, faces in panels(folder, 'before' if folder == root else 'test'):
                fabric = list(frames(xyz, faces))
                if mode.startswith('Unity') and folder == root:
                    meta = 'Garments.json' if mode == 'Unity' else 'native.json'
                    radius = json.loads((folder/meta).read_text())['garments'][0]['colliders'][1]['ra']
                else:
                    radius = None
                for shoe, (r, points, tris) in samples.items():
                    key = shoe.removeprefix("CP_CH_F000_sho_")
                    if selected and key != selected:
                        continue
                    if not selected and (case, key) in overrides:
                        continue
                    if radius is not None and abs(r-radius)>1e-6:
                        continue
                    stats = [compare(a,b) for a,b in zip(fabric,frames(points,tris))]
                    hits = [str(i+1) for i,v in enumerate(stats) if v[0]]
                    w.writerow([case, shoe, "Unity" if mode.startswith("Unity") else mode, len(stats), len(hits), sum(v[0] for v in stats),
                                max(v[1] for v in stats), ' '.join(hits)])
                stream.flush()
                print(case, mode, len(faces), flush=True)


if __name__ == '__main__':
    run()
