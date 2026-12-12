"""Evaluate only cloth motion, separately from pose-driven displacement."""
from pathlib import Path
import json
import csv
import numpy as np

OUT = Path(__file__).resolve().parents[1]/'output'


def disconnected(n, faces, source, vertices):
    """Find separate solver islands with no zero-distance anchor."""
    limit = np.full(n, np.inf)
    np.minimum.at(limit, faces, vertices['uv'][source,0])
    parent = list(range(n))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a,b,c in faces.reshape(-1,3):
        parent[root(a)] = root(c)
        parent[root(b)] = root(c)
    labels = np.asarray([root(i) for i in range(n)])
    free = np.setdiff1d(np.unique(labels), np.unique(labels[limit<=1e-7]))
    return len(free), np.isin(labels,free)


def unity(path):
    vertex = np.dtype([('pos','<3f4'), ('uv','<2f4'), ('bones','<4i4'), ('w','<4f4')])
    with (path/'bend.dat').open('rb') as f:
        nv, nt, nb, nf = np.fromfile(f,'<i4',4)
        for _ in range(nb):
            f.read(int(np.fromfile(f,'<i4',1)[0]))
        v = np.fromfile(f, vertex, nv)
        tris = np.fromfile(f,'<i4',nt*3)
        transforms = np.fromfile(f,'<f4').reshape(nf,nb,3,4)
    with (path/'unity-rest.dat').open('rb') as f:
        n, count = np.fromfile(f,'<i4',2)
        welded = np.fromfile(f,'<i4',count)
        points = np.fromfile(f,'<f4').reshape(nf+144,n,3)
    if nf != 97 or nt*3 != count or not np.isfinite(points).all():
        raise ValueError(path.name)
    # Undo Unity particle welding via the per-corner map saved by the probe.
    _, index = np.unique(welded,return_index=True)
    base = v[tris[index]]
    if len(index)!=n:
        raise ValueError('Incomplete particle map')
    xyz = np.column_stack((base['pos'],np.ones(n,np.float32)))
    skin = np.zeros_like(points[:nf])
    for i in range(4):
        m = transforms[:,base['bones'][:,i]]
        skin += np.einsum('fnij,nj->fni',m,xyz)*base['w'][None,:,i,None]
    ref = skin[:,:,[0,2,1]]*[-1,-1,1]
    offsets = (points[:nf]-ref)*1000
    steps = np.linalg.norm(np.diff(offsets,axis=0),axis=2)
    dist = np.linalg.norm(offsets,axis=2)
    groups, free = disconnected(n,welded,tris,v)
    below = points[-1,:,2] < 0
    stats = [groups, int(free.sum()), int(below.sum()), int((free & below).sum()),
             round(1000*float(points[-1,:,2].min()),1)]
    last = points[-24:]
    residual = np.linalg.norm(np.diff(last,axis=0),axis=-1)*1000
    deviation = np.linalg.norm(points[-1]-ref[-1],axis=-1)*1000
    return [round(float(a),2) for a in (dist.max(), steps.max(),residual.max(),
                                         np.linalg.norm(points[-1]-points[0],axis=1).max()*1000, np.percentile(residual,99), deviation.max())] + stats


def rows(name):
    with (OUT/name).open(encoding='utf-8-sig') as f:
        return list(csv.reader(f))[1:]


def run():
    skin = {r[2]:r for r in rows('BP-Skirt-Results.csv') if r[3]=='骨骼'}
    if (OUT/'BP-Skirt-Skin.csv').exists():
        skin.update({r[2]:r for r in rows('BP-Skirt-Skin.csv')})
    with (OUT/'BP-Skirt-Motion.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w = csv.writer(f)
        w.writerow(['来源','裙装','款式','模式','采样帧','最大位移mm','最大帧差mm','停止末段最大帧差mm','最后一帧帧差mm','P99边长比峰值','首尾最大距离mm','静止末段帧差P99mm','末帧偏离蒙皮峰值mm','无固定点分片数','无固定点粒子数','末帧低于零平面粒子数','其中无固定点分片所属粒子数','末帧最低点mm'])
        for tag,title,code,_,_,n,status in rows('BP-Skirt-Sample.csv'):
            folder = OUT/'skirt-motion'/code
            if n=='0':
                r = skin[code]
                if r[3]!='骨骼' or not float(r[6]):
                    raise ValueError(code)
                w.writerow([tag,title,code,'Blender 蒙皮',97,*r[6:8],'','','',r[8],'','',*['']*5])
                continue
            if not n:
                raise ValueError(status)
            for mode in ['实时','烘焙']:
                data=json.loads((folder/(mode+'.json')).read_text())
                if len(data)!=97:
                    raise ValueError(code)
                w.writerow([tag,title,code,'Blender '+mode,len(data),max(r['displacement_mm'] for r in data),
                            max(r['step_mm'] for r in data),max(r['step_mm'] for r in data[-13:-1]),
                            data[-1]['step_mm'],round(max(r['edge_ratio_p99'] for r in data),3),'','','',*['']*5])
            peak,step,still,end,p99,delta,*stats=unity(folder)
            print(code,peak,step,still,end,p99,delta)
            w.writerow([tag,title,code,'Unity Cloth',241,peak,step,still,'','',end,p99,delta,*stats])


if __name__=='__main__':
    run()
