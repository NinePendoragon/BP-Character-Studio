"""Deterministic pose probes using the same three skin weights sent to studiomdl."""
import numpy as np
from source import humanoid

POSES={
    'bind': {},
    'stride': dict(LeftUpperLeg=(-36,0),RightUpperLeg=(20,0),LeftLowerLeg=(12,0),
                   RightLowerLeg=(32,0),LeftFoot=(20,0),RightFoot=(-32,0),
                   LeftUpperArm=(24,12),RightUpperArm=(-30,-12),
                   LeftLowerArm=(-24,0),RightLowerArm=(-27,0)),
    'crouch': dict(LeftUpperLeg=(-61,-11),RightUpperLeg=(-61,11),
                   LeftLowerLeg=(96,0),RightLowerLeg=(96,0),
                   LeftFoot=(-35,0),RightFoot=(-35,0),Spine=(16,0),Neck=(-14,0),
                   LeftUpperArm=(-41,4),RightUpperArm=(-41,-4),
                   LeftLowerArm=(-43,0),RightLowerArm=(-43,0)),
    'reach': dict(LeftUpperArm=(-68,18),RightUpperArm=(-68,-18),
                  LeftLowerArm=(-27,0),RightLowerArm=(-27,0),
                  LeftHand=(13,0),RightHand=(13,0)),
    'flex': dict(LeftUpperArm=(-18,8),RightUpperArm=(-18,-8),
                     LeftLowerArm=(-95,0),RightLowerArm=(-95,0),
                     LeftHand=(42,0),RightHand=(42,0),
                     LeftUpperLeg=(-80,-9),RightUpperLeg=(10,9),
                     LeftLowerLeg=(103,0),RightLowerLeg=(26,0))
}


def pose(bones,xyz,ids,weights,angles):
    links=humanoid()
    changes={links[name]:value for name,value in angles.items()}
    transforms=np.repeat(np.eye(4)[None],len(bones),axis=0)
    for name,(i,_,parent,frame,_) in bones.items():
        if parent>=0:
            transforms[i]=transforms[parent]
        if name not in changes:
            continue
        x,y=np.radians(changes[name])
        sx,sy=np.sin([x,y])
        cx,cy=np.cos([x,y])
        matrix=np.eye(4)
        matrix[:3,:3]=[[cy,0,sy],[sx*sy,cx,-sx*cy],[-cx*sy,sx,cx*cy]]
        pivot=frame[:3,3]
        matrix[:3,3]=pivot-matrix[:3,:3]@pivot
        transforms[i]=transforms[i]@matrix
    blended=np.einsum('ij,ijkl->ikl',weights,transforms[ids])
    return np.einsum('ijk,ik->ij',blended[:,:3,:3],xyz)+blended[:,:3,3]


def groups(data):
    # Separate the clothing from skin and hosiery using the original mesh materials.
    slots=[s.lower() for s in data['material_names']]
    faces=data['faces']
    names=list(data['names'])
    arm=[i for i,k in enumerate(names) if k.endswith(('Hand','LowerArm','UpperArm','Proximal','Intermediate','Distal'))]
    influence=data['weights'][:,arm].sum(1)[faces].mean(1)
    def select(fn):
        return np.array([fn(s) for s in slots])[data['material_ids']]
    upper=select(lambda s:'_bdu_' in s)
    lower=select(lambda s:'_bdl_' in s)
    skin=select(lambda s:'_skin_' in s or '_socks' in s)
    joints=dict(zip(names,data['joints']))
    centre=joints['Chest']
    height=max(joints['Neck'][2]-centre[2],1e-6)
    x,y,z=((data['xyz'][faces].mean(1)-centre)/height).T
    chest=upper & (influence<.25) & (np.abs(x)<.86) & (y<-.20) & (z>-.38) & (z<.89)
    return dict(bodice=chest & ~skin,chest_skin=chest & skin,chest=chest,
                sleeve=upper & ~skin & (influence>.65),
                arm=upper & skin & (influence>.65),
                pants=lower & ~skin,leg=lower & skin,lower=lower)


def crossings(first,second):
    # Segment against the strict interior of the other triangle. Shared edges,
    # isolated point contact and coplanar cloth seams are excluded.
    a,b,c=second.transpose(1,0,2)
    u,v=b-a,c-a
    norm=np.cross(u,v)
    delta=first-a[:,None]
    h=np.einsum('ijk,ik->ij',delta,norm)
    other=np.roll(h,-1,axis=1)
    hit=h*other < -1e-15
    fraction=np.divide(h,h-other,out=np.zeros_like(h),where=hit)
    p=delta+fraction[:,:,None]*(np.roll(delta,-1,axis=1)-delta)
    x=np.einsum('ijk,ik->ij',np.cross(p,v[:,None]),norm)
    y=np.einsum('ijk,ik->ij',np.cross(u[:,None],p),norm)
    area=(norm**2).sum(axis=1)[:,None]
    eps=area*1e-5
    return (hit & (x>eps) & (y>eps) & (x+y<area-eps)).any(axis=1)


def intersects(triangles,source,target):
    cloth=triangles[source]
    skin=triangles[target]
    if not len(skin) or not len(cloth):
        return None
    lo,hi=skin.min(1).T,skin.max(1).T
    hits=0
    # Discard entire regions outside the other group's bounds first.
    cloth=cloth[((cloth.min(1)<=hi.max(1))&(cloth.max(1)>=lo.min(1))).all(1)]
    for start in range(0,len(cloth),128):
        group=cloth[start:start+128]
        a,b=group.min(1).T,group.max(1).T
        overlaps=(b[0,:,None]>=lo[0])&(a[0,:,None]<=hi[0])
        for k in (1,2):
            overlaps&=(b[k,:,None]>=lo[k])&(a[k,:,None]<=hi[k])
        i,j=np.nonzero(overlaps)
        if len(i):
            crossed=crossings(group[i],skin[j])|crossings(skin[j],group[i])
            hits+=len(np.unique(i[crossed]))
    return hits


def evaluate(data,bones,fitted):
    xyz,_,ids,weights=fitted
    groups_by_name=groups(data)
    faces=data['faces']
    variants={}
    report={}
    for key,angles in POSES.items():
        pos=pose(bones,xyz,ids,weights,angles)
        if not np.isfinite(pos).all() or (not angles and not np.allclose(pos,xyz,atol=1e-5)):
            raise ValueError('姿势检查失败 '+key)
        variants[key]=pos
        tris=pos[faces]
        report[key]={a:intersects(tris,groups_by_name[a],groups_by_name[b])
                     for a,b in [('sleeve','arm'),('pants','leg')]}
        report[key]['sleeve_lower']=intersects(tris,groups_by_name['sleeve'],groups_by_name['lower'])
        report[key]['bodice']=intersects(tris,groups_by_name['bodice'],groups_by_name['chest_skin'])
        report[key]['sleeve_chest']=intersects(tris,groups_by_name['sleeve'],groups_by_name['chest'])
    return variants,report