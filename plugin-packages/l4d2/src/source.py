"""Use the installed L4D2 SDK reference frames and compile an isolated survivor."""


import re
import zipfile
from pathlib import Path

import numpy as np

import garments

ROLES = {"Zoey":"teenangst", "Bill":"namvet", "Francis":"biker","Louis":"manager",
         "Rochelle":"producer","Ellis":"mechanic","Nick":"gambler","Coach":"coach"}


def prepare(kit, role, folder):
    """Copy only the needed QC include files and physics references into a private stage."""
    slot = ROLES[role]
    prefix = f"/{role}/models/survivors/Compiling Files/"
    with zipfile.ZipFile(kit) as z:
        items = {n.split(prefix)[1].lower():n for n in z.namelist() if prefix in n}
        original = z.read(items[slot+'.qc']).decode('latin1')
        for key, path in items.items():
            if not re.fullmatch(r'(?:qcis/[a-z_0-9]+\.qci|dmx/(?:teenangst_)?ragdoll(?:_pose)?\.smd)',key):
                continue
            out = folder/key
            out.parent.mkdir(exist_ok=True)
            out.write_bytes(z.read(path))
        if role == "Francis":
            # The original Biker QC depends on an extra animation scene. The SDK's
            # shared L4D1 attachment template binds directly to the base skeleton.
            shared = next(n for n in z.namelist() if "/Bill/models/survivors/" in n and
                          n.lower().endswith("/survivor_attachments_shared.qci"))
            (folder/"qcis/survivors_attachments.qci").write_bytes(z.read(shared))
    includes = re.findall(r'(?im)^\s*\$include\s+"([^"]+\.qci)"',original)
    pieces = [k.replace('\\','/').lower() for k in includes if re.search(
        r'/(?:\w+_bones|survivor_male_ruleshierarchy|\w+attachments\w*|\w+_hitbox|\w+_ragdoll|survivors_bonemerge)\.qci$', k.replace('\\','/'),re.I) and 'jiggle' not in k.lower()]
    defines = [k for k in pieces if k.endswith('_bones.qci')]
    if not defines:
        raise ValueError("SDK 骨骼模板缺失 "+role)
    refs = ''.join((folder/k).read_text(encoding='latin1')+'\n' for k in defines)
    bones = parse_bones(refs)
    # Some of the 2013 starter files refer to optional joints outside the reference rig.
    rules = folder/"qcis/survivor_male_ruleshierarchy.qci"
    lines = rules.read_text(encoding="latin1").splitlines()
    def available(line):
        if re.match(r'^\s*\$(heirarchy|hierarchy|ikchain)\s',line,re.I):
            return all(n.lower() in bones for n in re.findall(r'"([^"]+)"',line))
        return True
    rules.write_text("".join(line+"\n" for line in lines if available(line)),encoding="latin1")
    header = [s.strip() for s in original.splitlines() if re.match(r'^\s*\$(?:attachment|eyeposition)\s',s,re.I)]
    for k in pieces:
        if not (folder/k).is_file():
            raise ValueError("缺少模板 "+k)
    qc = [f'$modelname "survivors/survivor_{slot}.mdl"', f'$cdmaterials "models/bpl4d2/{slot}"',
          '$bbox -13 -13 0 13 13 72', '$surfaceprop "flesh"', '$ambientboost', '$forcecapsules',
          '$mostlyopaque', *header, '$body character "model0.smd"',
          *[f'$include "{k}"' for k in defines], '$sequence reference "model0.smd" fps 1',
          f'$includemodel "survivors/anim_{slot if role!="Louis" else "biker"}.mdl"',
          f'$includemodel "survivors/gestures_{slot if role!="Louis" else "biker"}.mdl"',
          *[f'$include "{k}"' for k in pieces if k not in defines]]
    for index,distance in enumerate([15,35],1):
        qc += [f'$lod {distance}', '{',f' replacemodel "model0.smd" "model{index}.smd"','}']
    (folder/'survivor.qc').write_text('\n'.join(qc)+'\n',encoding='ascii')
    return bones


def parse_bones(text):
    bones = {}
    for line in text.splitlines():
        m = re.match(r'^\s*\$definebone\s+"([^"]+)"\s+"([^"]*)"(.*)',line,re.I)
        if not m:
            continue
        name,parent,values=m.groups()
        v = [float(x) for x in values.split()[:6]]
        # QC uses pitch/yaw/roll in degrees. SMD uses XYZ radians.
        x,y,z=np.radians([v[5],v[3],v[4]])
        cx,cy,cz=np.cos([x,y,z])
        sx,sy,sz=np.sin([x,y,z])
        local=np.eye(4)
        local[:3,:3]=[[cy*cz, sx*sy*cz-cx*sz, cx*sy*cz+sx*sz],
                      [cy*sz,sx*sy*sz+cx*cz,cx*sy*sz-sx*cz],[-sy,sx*cy,cx*cy]]
        local[:3,3]=v[:3]
        par=bones.get(parent.lower())
        if parent and not par:
            raise ValueError(f"{name}: missing parent {parent}")
        matrix=par[3]@local if par else local
        bones[name.lower()] = (len(bones),name,par[0] if par else -1,matrix,(*v[:3],x,y,z))
    return bones


def humanoid():
    names=dict(Hips="Pelvis",Spine="Spine",Chest="Spine2",UpperChest="Spine4",Neck="Neck1",Head="Head1")
    for side in ('Left','Right'):
        limbs=dict(Shoulder='Clavicle',UpperArm='UpperArm',LowerArm='Forearm',Hand='Hand',
                   UpperLeg='Thigh',LowerLeg='Calf',Foot='Foot',Toes='Toe0')
        for i,finger in enumerate(('Thumb','Index','Middle','Ring','Little')):
            for j,joint in enumerate(('Proximal','Intermediate','Distal')):
                limbs[finger+joint]=f"Finger{i}"+(str(j) if j else "")
        for name,valve in limbs.items():
            names[side+name]=side[0]+'_'+valve
    return {k:('ValveBiped.Bip01_'+v).lower() for k,v in names.items()}


def rotation(a,b):
    a,b=a/np.linalg.norm(a),b/np.linalg.norm(b)
    x,y,z=np.cross(a,b)
    skew=np.array([[0,-z,y],[z,0,-x],[-y,x,0]])
    return np.eye(3)+skew+skew@skew/max(1e-7,1+np.dot(a,b))


def body_frame(src,dst):
    """One similarity transform for pelvis, chest, neck, head and accessories."""
    # Fit the standing height to several landmarks, including the shoulders.
    # The base of the model stays at floor level. Exclude hand and foot pivots
    # whose offsets vary with the target rig and the character's shoes.
    landmarks=('Hips','LeftUpperArm','RightUpperArm','Neck','Head')
    height=np.array([src[n][2] for n in landmarks])
    target=np.array([dst[n][2] for n in landmarks])
    scale=float(height@target/(height@height))
    # Centre the upper torso between both animation pivots. A single slight
    # pitch keeps the head's mass over the collar, with no local shear.
    centre=.72*dst['Neck']+.28*dst['Head']
    axis=src['Neck']-src['Hips']
    direction=np.array([0.,centre[1]-dst['Hips'][1],scale*axis[2]])
    rot=rotation(axis,direction)
    origin=dst['Hips'].copy()
    origin[2]=src['Hips'][2]*scale
    return scale,rot,origin


def fit(data,bones,adjust_clothing=True):
    names=list(data['names'])
    links=humanoid()
    ids=np.array([bones[links[k]][0] for k in names])
    dst={k:bones[links[k]][3][:3,3] for k in names}
    src=dict(zip(names,data['joints']))
    points,w,normals=garments.adjust(data) if adjust_clothing else (data['xyz'],data['weights'],data['normals'])
    scale,body,origin=body_frame(src,dst)
    base=(points-src['Hips'])@body.T*scale+origin
    xyz=base.copy()
    R=np.tile(body,(len(points),1,1))
    for side in ('Left','Right'):
        for part,end in [('UpperArm','LowerArm'),('LowerArm','Hand'),('UpperLeg','LowerLeg'),('LowerLeg','Foot')]:
            name,child=side+part,side+end
            a,b=src[child]-src[name],dst[child]-dst[name]
            u=a/np.linalg.norm(a)
            r=rotation(a,b)
            m=r@(scale*np.eye(3)+(np.linalg.norm(b)/np.linalg.norm(a)-scale)*np.outer(u,u))
            weight=w[:,names.index(name),None]
            xyz+=weight*((points-src[name])@m.T+dst[name]-base)
            R+=weight[:,:,None]*(r-body)
        if adjust_clothing:
            # Leave space between the upper arm and bodice in the lowered pose.
            # Taper at both ends so the shoulder seam and wrist stay attached.
            shoulder=src[side+'UpperArm']
            span=src[side+'LowerArm'][0]-shoulder[0]
            if abs(span)>1e-6:
                t=(data['xyz'][:,0]-shoulder[0])/span
                m=w[:,names.index(side+'LowerArm')]+w[:,names.index(side+'UpperArm')]
                offset=garments.ramp((t+.10)/.52)*garments.ramp((1.82-t)/.86)*garments.ramp(m/.65)
                long_sleeve=np.count_nonzero((t>.5)&(t<1.6)&(m>.4)&
                                             (data['xyz'][:,2]<shoulder[2]-.6*abs(span)))>=6
                narrow=abs(dst[side+'UpperArm'][0])<.51*abs(span)*scale
                xyz[:,0]+=(.12 if long_sleeve or narrow else .08)*span*scale*offset
        for part in ('Foot','Toes'):
            weight=w[:,names.index(side+part),None]
            foot=side+'Foot'
            ankle=dst[foot].copy()
            ankle[2]=src[foot][2]*scale
            xyz+=weight*((points-src[foot])*scale+ankle-base)
            R+=weight[:,:,None]*(np.eye(3)-body)
        # Align the palm at the knuckles, then fit each phalanx to its own pivot.
        hand=side+'Hand'
        fingers=[k for k in names if k.startswith(side) and k.endswith(('Proximal','Intermediate','Distal'))]
        roots=[k for k in fingers if k.endswith('Proximal') and 'Thumb' not in k]
        a=np.array([src[k]-src[hand] for k in roots])
        b=np.array([dst[k]-dst[hand] for k in roots])
        U,_,V=np.linalg.svd(a.T@b)
        r=(U@np.diag([1,1,np.sign(np.linalg.det(U@V))])@V).T
        palm_scale=np.linalg.norm(b)/max(np.linalg.norm(a),1e-8)
        for part in [hand]+fingers:
            select=w[:,names.index(part)]>0
            if not select.any():
                continue
            rot=r
            delta=points[select]-src[part]
            moved=delta*palm_scale
            if part!=hand:
                if part.endswith('Distal'):
                    start,end=part[:-6]+'Intermediate',part
                else:
                    start=part
                    end=part.replace('Intermediate','Distal').replace('Proximal','Intermediate')
                a,b=src[end]-src[start],dst[end]-dst[start]
                length=np.linalg.norm(a)
                if min(length,np.linalg.norm(b))>1e-7:
                    rot=rotation(r@a,b)@r
                    if start==part:
                        axis=a/length
                        moved+=(delta@axis)[:,None]*axis*(np.linalg.norm(b)/length-palm_scale)
            weight=w[select,names.index(part),None]
            xyz[select]+=weight*(moved@rot.T+dst[part]-base[select])
            R[select]+=weight[:,:,None]*(rot-body)
    normal=np.einsum('...ij,...j->...i',R[data['faces']],normals)
    normal/=np.maximum(1e-9,np.linalg.norm(normal,axis=2,keepdims=True))
    top=np.argsort(-w,axis=1)[:,:3]
    weights=np.take_along_axis(w,top,axis=1)
    weights[weights<.001]=0
    weights/=weights.sum(axis=1,keepdims=True)
    if not all(np.isfinite(x).all() for x in (xyz,normal,weights,data['uv'])):
        raise ValueError("无效网格数值")
    return xyz,normal,ids[top],weights


def write_smd(path,data,bones):
    xyz,normals,ids,weights=fit(data,bones)
    return write_mesh(path,data,bones,xyz,normals,ids,weights)


def write_mesh(path,data,bones,xyz,normals,ids,weights):
    with path.open("w",encoding="ascii") as f:
        f.write('version 1\nnodes\n')
        for i,name,parent,*_ in bones.values():
            f.write(f'{i} "{name}" {parent}\n')
        f.write('end\nskeleton\ntime 0\n')
        for i,_,_,_,frame in bones.values():
            f.write(str(i)+' '+' '.join(f'{v:.8f}' for v in frame)+'\n')
        f.write('end\ntriangles\n')
        rows=[]
        for p,bs,ws in zip(xyz,ids,weights):
            active=[f"{i} {v:.7f}" for i,v in zip(bs,ws) if v>0]
            rows.append((f"{bs[0]} %.6f %.6f %.6f "%tuple(p),str(len(active))+' '+' '.join(active)))
        for tri,ns,uv,kind in zip(data['faces'],normals,data['uv'],data['slots']):
            f.write(kind+'\n')
            for idx,n,t in zip(tri,ns,uv):
                prefix,suffix=rows[idx]
                f.write(prefix+("%.6f %.6f %.6f %.7f %.7f "%(*n,*t))+suffix+'\n')
        f.write('end\n')
    return sorted(set(data['slots']))
