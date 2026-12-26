"""Measure strict skirt / footwear triangle intersections in each saved frame."""
import csv
import sys
from pathlib import Path
import numpy as np
from mathutils.bvhtree import BVHTree

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.check_outfit_3d import OUT, crossings


def tree(points, faces):
    return BVHTree.FromPolygons(points.tolist(), faces.tolist(), all_triangles=True)


def unity_data(folder, filename='unity-bend.dat'):
    with (folder/filename).open('rb') as stream:
        n, size = np.fromfile(stream, '<i4', 2)
        faces = np.fromfile(stream, '<i4', size).reshape(-1,3)
        points = np.fromfile(stream, '<f4').reshape(-1,n,3)
    if not np.isfinite(points).all() or np.max(np.abs(points))>4 or faces.min()<0 or faces.max()>=n:
        raise ValueError("Invalid Unity output")
    print("Unity",points.shape, points.min((0,1)),points.max((0,1)),flush=True)
    return faces,points


def measure(out, label, mode):
    with np.load(out/(label+'-'+('skin' if mode=='unity' else mode)+'.npz')) as data:
        mask=np.char.endswith(data['body_names'],'_out')
        if not mask.any():
            raise ValueError("No outer skirt faces")
        fa=data['body_faces'][mask]
        fb=data['shoe_faces']
        cloth=data['body']
        boots=data['shoe']
    if mode=='unity':
        fa,cloth=unity_data(out)
    if len(cloth)!=len(boots) or not len(cloth):
        raise ValueError('Missing frame')
    affected=0
    total=0
    for i,(a,b) in enumerate(zip(cloth,boots),1):
        a,b=a.astype(float),b.astype(float)
        ta,tb=tree(a,fa),tree(b,fb)
        cand=np.array(ta.overlap(tb),dtype=int).reshape(-1,2)
        ids,mid,dist=crossings(a[fa[cand[:,0]]],b[fb[cand[:,1]]])
        total+=len(ids)
        affected+=bool(len(ids))
        yield [mode,i,len(ids),round(dist.sum()*1000,2)]
    print(mode,len(cloth),affected,total,flush=True)


def main(label, report, unity):
    folder=OUT/'outfit-bend'
    with (folder/(report+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['模式','帧','相交三角面对','交线总长mm'])
        for mode in (['skin','live','baked','unity'] if unity else ['skin','live','baked']):
            writer.writerows(measure(folder,label,mode))


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("sample")
    parser.add_argument("--report")
    parser.add_argument("--unity", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    main(args.sample, args.report or args.sample, args.unity)
