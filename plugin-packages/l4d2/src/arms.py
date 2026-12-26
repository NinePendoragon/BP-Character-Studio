"""Fit the user's hands and sleeves to the installed survivor's first-person bind pose."""
from pathlib import Path
import re
import shutil
import struct

import numpy as np

from source import ROLES, humanoid, rotation, write_mesh
from stock import read_files

SIDES=('Left','Right')
DIGITS=('Thumb','Index','Middle','Ring','Little')
JOINTS=('Proximal','Intermediate','Distal')
PARTS=('UpperArm','LowerArm','Hand')+tuple(d+j for d in DIGITS for j in JOINTS)


def model_name(role):
    stem=role.lower() if role in ('Bill','Louis','Francis','Zoey') else ROLES[role]+'_new'
    return 'models/weapons/arms/v_arms_'+stem+'.mdl'


def skeleton(mdl):
    if mdl[:4]!=b'IDST' or len(mdl)<164:
        raise ValueError('手臂模型头无效')
    count,offset=struct.unpack_from('<ii',mdl,156)
    if not 36<=count<=256 or offset<164 or offset+count*216>len(mdl):
        raise ValueError('手臂骨架数据无效')
    bones={}
    links=humanoid()
    required={links[s+p] for s in SIDES for p in PARTS}
    rows=[]
    for i in range(count):
        o=offset+i*216
        rel,parent=struct.unpack_from('<ii',mdl,o)
        pos=o+rel
        label=mdl[pos:mdl.index(0,pos)].decode('ascii')
        if parent>=i or parent < -1 or not re.fullmatch(r'[\w. -]+',label):
            raise ValueError('手臂骨架层级无效')
        inv=np.eye(4)
        inv[:3]=np.array(struct.unpack_from('<12f',mdl,o+96)).reshape(3,4)
        rows.append((label,parent,inv))
    # Keep only the hand and arm chains and the ancestors needed to pose them.
    used=set()
    for i,(label,_,_) in enumerate(rows):
        if label.lower() in required:
            while i!=-1 and i not in used:
                used.add(i)
                i=rows[i][1]
    for i in sorted(used):
        label,parent,inv=rows[i]
        frame=np.linalg.inv(inv)
        local=rows[parent][2]@frame if parent>=0 else frame
        # Convert the rigid pose to SMD's XYZ Euler angles.
        c=np.hypot(local[0,0],local[1,0])
        y=np.arctan2(-local[2,0],c)
        if c>1e-6:
            x=np.arctan2(local[2,1],local[2,2])
            z=np.arctan2(local[1,0],local[0,0])
        else:
            x=np.arctan2(-local[1,2],local[1,1])
            z=0.
        p=bones[rows[parent][0].lower()][0] if parent>=0 else -1
        bones[label.lower()]=(len(bones),label,p,frame,(*local[:3,3],x,y,z))
    if not required.issubset(bones):
        raise ValueError('本机手臂骨架缺少手指或手腕')
    return bones


def unit(a):
    return a/max(np.linalg.norm(a),1e-9)


def close_wrist(data,keep,src):
    """Unify nearly coincident boundary pairs left by the original wrist split."""
    faces=data['faces'][keep].copy()
    if 'material_ids' not in data:
        return faces
    skin=np.array(['_skin_' in name.lower() and '_bdu_' in name.lower()
                   for name in data['material_names']])[data['material_ids'][keep]]
    tris=faces[skin]
    edges=np.concatenate([tris[:,[0,1]],tris[:,[1,2]],tris[:,[2,0]]])
    edges,counts=np.unique(np.sort(edges,axis=1),axis=0,return_counts=True)
    border=np.unique(edges[counts==1])
    points=data['xyz']
    length=np.linalg.norm(src['Hand']-src['LowerArm'])
    ring=border[np.linalg.norm(points[border]-src['Hand'],axis=1)<.22*length]
    remap=np.arange(len(points))
    for j,i in enumerate(ring):
        near=ring[:j][np.linalg.norm(points[ring[:j]]-points[i],axis=1)<length*.001]
        if len(near)!=1:
            continue
        target=remap[near[0]]
        if target in faces[(faces==i).any(1)]:
            continue
        remap[i]=target
    return remap[faces]


def split_corners(active):
    """Triangulate all eight patterns of split edges with consistent winding.

    In each face, corner 3+i is the midpoint of edge i to (i+1)%3.
    Splitting both incident faces prevents T-junctions at the glove trim.
    """
    parent=[]
    corners=[]
    codes=active @ np.array([1,2,4])
    for code in range(8):
        rows=np.flatnonzero(codes==code)
        if not len(rows):
            continue
        if code==0:
            pattern=[[0,1,2]]
        elif code==7:
            pattern=[[0,3,5],[1,4,3],[2,5,4],[3,4,5]]
        else:
            single=code in (1,2,4)
            i=(code if single else 7-code).bit_length()-1
            j,k=(i+1)%3,(i+2)%3
            if single:
                pattern=[[i,i+3,k],[i+3,j,k]]
            else:
                pattern=[[k,k+3,j+3],[i,j,j+3],[i,j+3,k+3]]
        parent.append(np.repeat(rows,len(pattern)))
        corners.append(np.tile(pattern,(len(rows),1)))
    return np.concatenate(parent),np.concatenate(corners)


def smooth_skin(xyz,faces,uv,slots,w,normals,skin,gloved=False):
    """One bounded Loop pass on first-person skin or glove fingers."""
    selected=faces[skin]
    if not len(selected):
        return xyz,faces,uv,slots,w,normals
    # Split a shared edge exactly once, including across UV charts.
    edges=np.stack([selected,np.roll(selected,-1,axis=1)],axis=2).reshape(-1,2)
    edges,inv,count=np.unique(np.sort(edges,axis=1),axis=0,
                              return_inverse=True,return_counts=True)
    inv=inv.ravel()
    split=np.ones(len(edges),bool)
    if gloved:
        # Do not round over buckles, straps, or seams around the palm.
        digit=w[:,3:].sum(1)
        split=digit[edges].min(1)>.60
    if (split.any() and len(faces)+count[split].sum()<=10000 and count.max()<=2 and
            not np.intersect1d(selected,faces[~skin]).size):
        a,b=edges.T
        middle=(xyz[a]+xyz[b])*.5
        interior=count==2
        opposite=np.roll(selected,1,axis=1).ravel()
        far=np.zeros_like(middle)
        np.add.at(far,inv,xyz[opposite])
        strength=.72
        middle[interior]+=strength*.125*(far[interior]-2*middle[interior])
        total=np.zeros_like(xyz)
        np.add.at(total,a,xyz[b])
        np.add.at(total,b,xyz[a])
        degree=np.bincount(edges.ravel(),minlength=len(xyz))
        move=degree>=3
        move[edges[~interior | ~split]]=False
        xyz[move]+=strength*.375*(total[move]/degree[move,None]-xyz[move])
        # Interpolate influences before the engine's three-link reduction.
        w=np.concatenate([w,((w[a]+w[b])*.5)[split]])
        mids=(len(xyz)-1+np.cumsum(split))[inv].reshape(-1,3)
        xyz=np.concatenate([xyz,middle[split]])
        parent,index=split_corners(split[inv].reshape(-1,3))
        def expand(original,extra):
            corners=np.concatenate([original,extra],axis=1)
            return corners[parent[:,None],index]
        def split_values(values):
            v=values[skin]
            return np.concatenate([values[~skin],expand(v,(v+np.roll(v,-1,axis=1))*.5)])
        faces=np.concatenate([faces[~skin],expand(selected,mids)])
        uv=split_values(uv)
        slots=np.concatenate([slots[~skin],slots[skin][parent]])
        normals=split_values(normals)
        skin=np.arange(len(faces))>=len(faces)-len(parent)
    # Rebuild smooth normals on the fitted surface, so rotated finger joints
    # and stitched wrist vertices share lighting even across UV boundaries.
    f=faces[skin]
    p=xyz[f]
    edge=np.roll(p,-1,axis=1)-p
    other=np.roll(p,1,axis=1)-p
    area=np.cross(edge,other)
    size=np.linalg.norm(area,axis=2)
    angle=np.arctan2(size,(edge*other).sum(2))
    acc=np.zeros_like(xyz)
    np.add.at(acc,f,area*(angle/np.maximum(size,1e-12))[:,:,None])
    length=np.linalg.norm(acc,axis=1)
    unit_norm=acc/np.maximum(length[:,None],1e-10)
    valid=length[f]>1e-8
    if gloved:
        valid&=w[:,3:].sum(1)[f]>.50
    normals[skin]=np.where(valid[:,:,None],unit_norm[f],normals[skin])
    return xyz,faces,uv,slots,w,normals


def fit_bands(xyz,faces,w,skin,rings,dst):
    from motion import intersects
    for digit in DIGITS:
        part=digit+'Proximal'
        influence=w[:,PARTS.index(part)]
        band=rings & (influence[faces].min(1)>.75)
        if not band.any():
            continue
        ids=np.unique(faces[band])
        if np.intersect1d(ids,faces[~band]).size:
            continue
        axis=unit(dst[digit+'Intermediate']-dst[part])
        offset=xyz[ids]-dst[part]
        radial=offset-(offset@axis)[:,None]*axis
        original=xyz[ids].copy()
        # Test the whole hand, including adjacent fingers. Keep the smallest
        # expansion that improves contact, and leave a good fit unchanged.
        best=intersects(xyz[faces],band,skin)
        amount=0.
        for step in (.04,.08,.12,.16):
            if not best:
                break
            xyz[ids]=original+step*radial
            hits=intersects(xyz[faces],band,skin)
            if hits<best:
                best,amount=hits,step
        xyz[ids]=original+amount*radial


def one_side(data,bones,side,high=False):
    names=list(data['names'])
    labels=[side+p for p in PARTS]
    links=humanoid()
    w=data['weights'][:,[names.index(n) for n in labels]]
    orig=data['xyz']
    faces=data['faces']
    # Cut inside the upper arm, away from collar, hair and torso vertices.
    src={p:data['joints'][names.index(side+p)] for p in PARTS}
    dst={p:bones[links[side+p]][3][:3,3] for p in PARTS}
    axis=src['LowerArm']-src['UpperArm']
    along=(orig-src['UpperArm'])@unit(axis)
    mask=(w.sum(1)>.56)&(along>.22*np.linalg.norm(axis))
    keep=mask[faces].all(axis=1)
    source_faces=close_wrist(data,keep,src)
    if high:
        materials=np.char.lower(data['material_names'][data['material_ids'][keep]])
        gloves=np.char.find(materials,'_glv_')>=0
        # FBX splits glove geometry at every UV chart. Restore exact position
        # matches per material before fitting, retaining separate corner UVs.
        for material in np.unique(materials[gloves]):
            group=materials==material
            vertices=source_faces[group]
            _,first,back=np.unique(orig[vertices.ravel()],axis=0,return_index=True,return_inverse=True)
            merged=vertices.ravel()[first][back.ravel()].reshape(-1,3)
            if not (merged==np.roll(merged,1,axis=1)).any():
                source_faces[group]=merged
    indices,remap=np.unique(source_faces.ravel(),return_inverse=True)
    if not len(indices):
        raise ValueError('无法分离左右手臂')
    faces=remap.reshape(-1,3)
    points=orig[indices]
    w=w[indices].copy()
    w/=w.sum(1,keepdims=True)
    if any(w[:,i].max()<.1 for i in (1,2,3,6,9,12,15)):
        raise ValueError('手掌或手指权重缺失')
    # Long kimono-style panels can extend past the outstretched fingertips.
    # Gather only the low drape toward the forearm before transferring the pose.
    # Work in the Studio T-pose so mirrored sleeves share the same constraints.
    length=np.linalg.norm(src['LowerArm']-src['Hand'])
    drop=(src['Hand'][2]-points[:,2])/length
    drape=np.clip((drop-.19)/.34,0,1)
    drape=drape*drape*(3-2*drape)
    forward=unit(src['Hand']-src['LowerArm'])
    extent=(points-src['Hand'])@forward
    if high:
        skin=np.char.find(materials,'_skin_')>=0
        hand=np.zeros(len(points),bool)
        hand[faces[skin|gloves]]=True
        # A short change in the source weights can fold the wrist as it
        # rotates. Spread the same forearm/palm mass across the joint.
        t=np.clip((extent/length+.115)/.23,0.,1.)
        region=hand & (np.abs(extent)<.145*length)
        mass=w[region,1]+w[region,2]
        w[region,2]=mass*(t*t*(3.-2*t))[region]
        w[region,1]=mass-w[region,2]
        drape[hand]=0
        drop[hand]=0
    gather=np.maximum(0,extent+.14*length)*.77+.08*length
    points-=forward*(drape*gather)[:,None]
    points[:,2]+=np.maximum(0,drop-.21)*length*.86
    transfer=w[:,2]*drape
    w[:,1]+=transfer
    w[:,2]-=transfer
    xyz=np.zeros_like(points)
    rotations=np.zeros((len(points),3,3))

    def transform(part,rot,scale,stretch=None):
        weights=w[:,PARTS.index(part),None]
        delta=points-src[part]
        moved=delta*scale
        if stretch is not None:
            a,b=stretch
            moved+=(delta@unit(a))[:,None]*unit(a)*(np.linalg.norm(b)/np.linalg.norm(a)-scale)
        xyz[:]+=weights*(dst[part]+moved@rot.T)
        rotations[:]+=weights[:,:,None]*rot

    # Fit the palm to the four knuckles. A rigid, uniform scale preserves rings.
    roots=[d+'Proximal' for d in DIGITS[1:]]
    a=np.array([src[p]-src['Hand'] for p in roots])
    b=np.array([dst[p]-dst['Hand'] for p in roots])
    u,_,v=np.linalg.svd(a.T@b)
    palm=(u@np.diag([1,1,np.sign(np.linalg.det(u@v))])@v).T
    scale=np.linalg.norm(b)/np.linalg.norm(a)
    transform('Hand',palm,scale)
    for digit in DIGITS:
        for i,joint in enumerate(JOINTS):
            part=digit+joint
            if i<2:
                end=digit+JOINTS[i+1]
                a,b=src[end]-src[part],dst[end]-dst[part]
                rot=rotation(palm@a,b)@palm
                transform(part,rot,scale,(a,b))
            else:
                transform(part,rot,scale)
    for part,end in [('UpperArm','LowerArm'),('LowerArm','Hand')]:
        a,b=src[end]-src[part],dst[end]-dst[part]
        transform(part,rotation(a,b),scale*.91,(a,b))

    # Bound hanging sleeves in first person while leaving fingers untouched.
    axis=unit(dst['Hand']-dst['LowerArm'])
    delta=xyz-dst['LowerArm']
    lateral=delta-(delta@axis)[:,None]*axis
    radius=np.linalg.norm(lateral,axis=1,keepdims=True)
    excess=np.maximum(0.,radius-3.15)
    compression=excess-1.45*np.tanh(excess/1.45)
    if high:
        compression[hand]=0
    xyz-=lateral*compression/np.maximum(radius,1e-8)
    normals=np.einsum('...ij,...j->...i',rotations[faces],data['normals'][keep])
    normals/=np.maximum(1e-9,np.linalg.norm(normals,axis=2,keepdims=True))
    uv,slots=data['uv'][keep],data['slots'][keep]
    if high:
        # Finger bands are authored against a different finger radius. Move
        # only bands that intersect the fitted finger, never the finger itself.
        rings=np.char.find(materials,'_acc_fng_')>=0
        if rings.any() and (skin|gloves).any():
            fit_bands(xyz,faces,w,skin|gloves,rings,dst)
        cover=gloves.any() and np.any(w[faces[gloves],3:].sum(2)>.5)
        xyz,faces,uv,slots,w,normals=smooth_skin(xyz,faces,uv,slots,w,normals,
                                                gloves if cover else skin,gloved=cover)
    order=np.argsort(-w,axis=1)[:,:3]
    weights=np.take_along_axis(w,order,axis=1)
    weights[weights<.001]=0
    weights/=weights.sum(axis=1,keepdims=True)
    ids=np.array([bones[links[n]][0] for n in labels])[order]
    if not np.isfinite(xyz).all() or not np.isfinite(normals).all():
        raise ValueError('手臂坐标异常')
    return dict(xyz=xyz,normals=normals,faces=faces,ids=ids,weights=weights,
                uv=uv,slots=slots)


def fit(data,bones,high=False):
    left,right=[one_side(data,bones,s,high) for s in SIDES]
    right['faces']+=len(left['xyz'])
    return {k:np.concatenate([left[k],right[k]]) for k in left}


def compile_arms(game,folder,role,compiler,run,reference=None,high=False):
    name=model_name(role)
    bones=skeleton(reference if reference is not None else read_files(game,[name])[name])
    source=folder/'hands-source.npz'
    with np.load(source if high and source.exists() else folder/'mesh0.npz') as data:
        mesh=fit(dict(data),bones,high)
    kinds=write_mesh(folder/'arms.smd',mesh,bones,mesh['xyz'],mesh['normals'],mesh['ids'],mesh['weights'])
    qc=[f'$modelname "{name[7:]}"',f'$cdmaterials "models/bpl4d2/{ROLES[role]}"',
        '$body arms "arms.smd"','$sequence idle "arms.smd" fps 1',
        *[f'$bonemerge "{row[1]}"' for row in bones.values()]]
    (folder/'arms.qc').write_text('\n'.join(qc)+'\n',encoding='ascii')
    run(folder,[compiler,'-game',folder/'game','-nop4','arms.qc'],'arms-compile')
    mdl=folder/'game'/name
    compiled=skeleton(mdl.read_bytes())
    error=max(np.abs(compiled[n][3]-bones[n][3]).max() for n in bones)
    if not np.isfinite(error) or error>.002:
        raise ValueError(f'第一人称骨架与原版偏差过大 {error:.5f}')
    vvd=mdl.with_suffix('.vvd').read_bytes()
    vtx=mdl.with_suffix('.dx90.vtx').read_bytes()
    if vvd[:4]!=b'IDSV' or not (mdl.read_bytes()[8:12]==vvd[8:12]==vtx[16:20]):
        raise ValueError('手臂网格校验失败')
    np.savez(folder/'arms.npz',**{k:mesh[k] for k in ('xyz','faces','slots','uv')})
    return dict(path=name,bones=len(compiled),triangles=len(mesh['faces']),materials=kinds,
                high_detail=high,independent_source=high and source.exists(),
                vertices=struct.unpack_from('<I',vvd,16)[0],max_bind_error=float(error))


def include(folder,addon,info):
    path=Path(info['path'])
    (addon/path.parent).mkdir(parents=True,exist_ok=True)
    for suffix in ('.mdl','.vvd','.dx90.vtx'):
        item=path.with_suffix(suffix)
        shutil.copyfile(folder/'game'/item,addon/item)
