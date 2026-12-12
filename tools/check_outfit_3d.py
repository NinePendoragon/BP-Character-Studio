"""Run with Blender -b -P tools/check_outfit_3d.py after check_limb_blender.py."""
import csv
from functools import lru_cache
from pathlib import Path
import numpy as np
from mathutils.bvhtree import BVHTree

OUT = Path(__file__).resolve().parents[1] / "output"
POSES = ("静止", "中度弯曲", "深度弯曲")
RAYS = np.vstack([np.eye(3), -np.eye(3)]).tolist()


@lru_cache(120)
def geometry(key, pose):
    with np.load(OUT / 'limb-check-geometry' / (key + '.npz')) as data:
        points = data['xyz'][pose].astype(float)
        names = data['names'][data['slots']]
        keep = np.array(['outline' not in x.lower() and not x.lower().startswith('dummy_')
                         for x in data['names']])[data['slots']]
        faces = data['faces'][keep]
        if not len(faces) or not np.isfinite(points).all():
            raise ValueError(key)
        tree = BVHTree.FromPolygons(points.tolist(), faces.tolist(), all_triangles=True)
        return tree, points[faces], names[keep]


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-20)


def normal(t):
    return unit(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]))


def section(t, d, axis):
    # Endpoints of the triangle's intersection with the other plane.
    nxt = np.roll(d, -1, axis=1)
    valid = (d * nxt <= 0) & (d != nxt)
    ratio = np.divide(d, d - nxt, out=np.zeros_like(d), where=valid)
    p = t + (np.roll(t, -1, axis=1) - t) * ratio[:, :, None]
    u = (p * axis[:, None]).sum(axis=2)
    return (np.where(valid, u, np.inf).min(axis=1),
            np.where(valid, u, -np.inf).max(axis=1), p[np.arange(len(t)), valid.argmax(axis=1)])


def crossings(a, b):
    na, nb = normal(a), normal(b)
    da = ((a - b[:, :1]) * nb[:, None]).sum(axis=2)
    db = ((b - a[:, :1]) * na[:, None]).sum(axis=2)
    # Strict plane crossings only. Do not count flush seams and point contacts.
    depth = np.minimum.reduce([-da.min(1), da.max(1), -db.min(1), db.max(1)])
    indices = np.flatnonzero(depth > .00002)
    axis = unit(np.cross(na[indices], nb[indices]))
    x, y, p = section(a[indices], da[indices], axis)
    u, v, _ = section(b[indices], db[indices], axis)
    lo, hi = np.maximum(x, u), np.minimum(y, v)
    keep = hi - lo > .0001
    middle = p + axis * ((hi + lo) / 2 - (p * axis).sum(1))[:, None]
    return indices[keep], middle[keep], (hi - lo)[keep]


@lru_cache(None)
def inspect(first, second, pose):
    ta, a, ma = geometry(first, pose)
    tb, b, mb = geometry(second, pose)
    pairs = np.array(ta.overlap(tb), dtype=int).reshape(-1, 2)
    ids, mid, length = crossings(a[pairs[:, 0]], b[pairs[:, 1]])
    if not len(ids):
        return (0, 0, 0, 0, '', '', '')
    # A ray starting just outside the intersection must clear both garments.
    # This is pairwise visibility, before any other clothing or alpha cutouts.
    exposed = np.zeros(len(ids), dtype=bool)
    for direction in RAYS:
        for i in np.flatnonzero(~exposed):
            start = (mid[i] + np.multiply(direction, .00005)).tolist()
            exposed[i] = (ta.ray_cast(start, direction)[0] is None and
                          tb.ray_cast(start, direction)[0] is None)
    i = np.argmax(length) if not exposed.any() else np.argmax(length * exposed)
    k, j = pairs[ids[i]]
    return (len(ids), int(exposed.sum()), round(length.sum()*1000, 3),
            round(length[exposed].sum()*1000, 3), ma[k], mb[j],
            ' '.join(f'{n*1000:.2f}' for n in mid[i]))


def tests():
    a = np.array([[[-1., -1, 0], [1, -1, 0], [0, 1, 0]]])
    b = np.array([[[0., 0, -1], [0, 0, 1], [0, 2, 0]]])
    for x, y in [(a,b), (b,a), (a,b[:,::-1])]:
        idx, points, lengths = crossings(x,y)
        assert list(idx)==[0] and np.allclose(points,[0,.5,0]) and np.allclose(lengths,[1])
    for x in [a, a + [0,0,.001], b + [0,0,1], b + [0,2,0], b*0]:
        assert not len(crossings(a, x)[0])


def main():
    tests()
    with (OUT / 'BP-Limb-Blender.csv').open(encoding='utf-8-sig') as f:
        rows = list(csv.reader(f))[1:]
    checks = []
    for i, r in enumerate(rows, 2):
        if r[7] != '通过' or not r[9]:
            raise ValueError(f'Incomplete Blender case {i}')
        for slot in (1, 2):
            if r[slot+9]:
                checks.append((i, '鞋靴' if slot==1 else '手套', r[0], r[slot], r[9], r[slot+9]))
    uppers = {r[0]:r[8] for r in rows if '_bdu_' in r[0] and not r[1]}
    lowers = {r[0]:r[8] for r in rows if '_bdl_' in r[0]}
    for a, outer in uppers.items():
        for b, inner in lowers.items():
            if a[6:10] == b[6:10]:
                checks.append(('', '上下装', b, a, inner, outer))
    with (OUT / 'BP-Outfit-3D.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['原搭配表行号','部位','内层','外层','姿态','相交面二元组','六向可见组','交线总长mm',
                    '六向可见交线长mm','示例内层材质','示例外层材质','示例交点XYZ毫米'])
        for pose, name in enumerate(POSES):
            for i, (row, slot, x, y, a, b) in enumerate(checks):
                w.writerow([row, slot, x, y, name, *inspect(a, b, pose)])
                if i % 100 == 0:
                    f.flush()
                    print('Checked', name, i, '/', len(checks), flush=True)
            geometry.cache_clear()
    print('Finished', len(rows), len(checks), inspect.cache_info())


if __name__ == '__main__':
    main()
