"""Small rest-pose and weight corrections for the Studio T-pose."""
import numpy as np


def ramp(t):
    t=np.clip(t,0,1)
    return t*t*(3-2*t)


def smooth_fabric(data,weights,mask,strength):
    """Diffuse abrupt skin changes only along fabric edges, sharing UV splits."""
    faces=data['faces']
    faces=faces[mask[faces].all(1)]
    if not len(faces):
        return
    idx=np.unique(faces)
    pos,inv=np.unique(data['xyz'][idx].round(5),axis=0,return_inverse=True)
    inv=inv.reshape(-1)
    tri=inv[np.searchsorted(idx,faces)]
    edges=np.stack((tri.ravel(),np.roll(tri,1,1).ravel()),1)
    a,b=np.unique(np.concatenate([edges,edges[:,::-1]]),axis=0).T
    length=np.linalg.norm(pos[a]-pos[b],axis=1)
    influence=1/np.maximum(length,.004)
    influence/=np.bincount(a,influence)[a]
    w=np.zeros((len(pos),weights.shape[1]))
    np.add.at(w,inv,weights[idx])
    w/=np.bincount(inv)[:,None]
    for _ in range(3):
        avg=np.zeros_like(w)
        np.add.at(avg,a,w[b]*influence[:,None])
        w+=.65*(avg-w)
    weights[idx]+=strength[idx,None]*(w[inv]-weights[idx])


def adjust(data):
    normals=data['normals'].copy()
    if 'material_names' not in data:
        return data['xyz'],data['weights'],normals
    names=list(data['names'])
    joints=dict(zip(names,data['joints']))
    points=data['xyz'].copy()
    weights=data['weights'].copy()
    materials=[s.lower() for s in data['material_names']]
    def mask(tag):
        ids=[i for i,s in enumerate(materials)
             if tag in s and '_skin_' not in s and '_socks' not in s]
        selected=np.zeros(len(points),bool)
        selected[data['faces'][np.isin(data['material_ids'],ids)]]=True
        return selected
    sleeves=mask('_bdu_')
    # Reserve clearance in the front of the bodice. Use the inherited chest
    # height to make the clearance proportional to the fitted body.
    chest=joints['Chest']
    height=joints['Neck'][2]-chest[2]
    if height>1e-6:
        x,depth,z=((points-chest)/height).T
        front=sleeves*ramp((-depth-.20)/.28)*ramp((.85-np.abs(x))/.30)
        front*=ramp((z+.40)/.38)*ramp((.89-z)/.26)
        # Keep the collar and exposed skin intact. Follow the torso instead of
        # pulling the bust inward with the shoulder when crossing the arms.
        points[:,1]-=front*height*.035
        for side in ('Left','Right'):
            for joint in ('UpperArm','Shoulder'):
                j=names.index(side+joint)
                move=weights[:,j]*front*.85
                weights[:,j]-=move
                weights[:,names.index('UpperChest')]+=move
    for side,sign in [('Left',1),('Right',-1)]:
        hand,arm=side+'Hand',side+'LowerArm'
        wrist=joints[hand]
        length=np.linalg.norm(wrist-joints[arm])
        if length<1e-6:
            continue
        drop=(wrist[2]-points[:,2])/length
        wi,ai=names.index(hand),names.index(arm)
        shoulder=joints[side+'UpperArm']
        span=abs(joints[arm][0]-shoulder[0])
        along=sign*(data['xyz'][:,0]-shoulder[0])/max(span,1e-6)
        # Gather excess cloth below the elbow before orienting the sleeve.
        deep=np.count_nonzero(sleeves & (drop>.8) & (weights[:,ai]+weights[:,wi]>.8))>=6
        beyond=sign*(points[:,0]-wrist[0])
        if deep and span>1e-6:
            area=sleeves*ramp((along-.02)/.52)
            fall=area*ramp((drop-.12)/.30)
            elbow=ramp((along-0.58)/0.68)
            weights*=1-fall[:,None]
            weights[:,names.index(side+'UpperArm')]+=fall*(1-elbow)
            weights[:,ai]+=fall*elbow
            # Keep the drape broad. Preserve a positive slope even at the hem.
            extra=np.maximum(0,drop-.20)
            points[:,2]+=area*length*0.22*(extra-.14*np.tanh(extra/.14))
            points[:,0]-=sign*fall*np.maximum(0,beyond+.16*length)*0.2
            points[:,1]+=length*area*extra*.035
            # Roll the cuff away from the chest, then ease back toward vertical at the hem.
            roll=area*np.radians(102-9*ramp((drop-.10)/.68))
            c,s=np.cos(roll),np.sin(roll)
            y,z=(points[:,1:]-wrist[1:]).T
            points[:,1]=wrist[1]+c*y-s*z
            points[:,2]=wrist[2]+s*y+c*z
            c,s=c[data['faces']],s[data['faces']]
            y,z=normals[:,:,1].copy(),normals[:,:,2].copy()
            normals[:,:,1]=c*y-s*z
            normals[:,:,2]=s*y+c*z
        else:
            drape=sleeves*ramp((drop-.17)/.48)*ramp((weights[:,wi]+weights[:,ai]-.2)/.6)
            moved=weights[:,wi]*drape
            weights[:,wi]-=moved
            weights[:,ai]+=moved
            points[:,0]-=sign*drape*np.maximum(0,beyond+.18*length)*.77
            points[:,2]+=drape*length*np.maximum(0,drop-.24)*.74
            points[:,1]+=drape*length*np.maximum(0,drop-.22)*.52

        # Leave the outer rim covering the skin. Recess only the inner cap.
        radial=points[:,1:]-wrist[1:]
        radius=np.linalg.norm(radial,axis=1)/length
        t=beyond/length
        cuff=sleeves*ramp((t+1.1)/.4)*ramp((.12-t)/.14)*ramp((.27-radius)/.1)
        points[:,1:]+=radial*(cuff*.18)[:,None]
        points[:,0]-=sign*length*.04*cuff*ramp((t+.32)/.2)*ramp((.15-radius)/.07)

        if deep:
            points[:,0]-=sign*length*.08*sleeves*ramp((t+.42)/.43)

    # Restore collar coverage without changing the head, jaw or neck.
    # Raise only upper fabric around the neckline, easing out at the shoulders.
    unit=joints['Head'][2]-joints['Neck'][2]
    if unit>1e-6:
        x,y,z=((points-joints['Neck'])/unit).T
        extent=np.hypot(x,y)
        lift=sleeves*ramp((z+1.55)/1.48)*ramp((1.80-extent)/.8)
        # Fitted chokers and pendants can share the shirt material. When
        # the neckline is already high, leave the entire assembly in place.
        rim=z[sleeves & (extent<.65)]
        clearance=ramp((.47-rim.max())/.12) if rim.size else 1.
        points[:,2]+=unit*.35*lift*clearance
        # On a high neckline, move only the fabric below the neckband
        # slightly away from the collarbone. Keep the pendant and choker level.
        seam=(1-clearance)*sleeves*ramp((extent-.77)/.25)*ramp((1.87-extent)/.56)
        seam*=ramp((z+.97)/.45)*ramp((.09-z)/.32)
        points[:,1]-=unit*.025*seam*ramp((-y-.21)/.31)
    lower=mask('_bdl_')
    hip=joints['Hips']
    thigh=np.linalg.norm(joints['LeftUpperLeg']-joints['LeftLowerLeg'])
    if thigh>1e-6:
        h=(points[:,2]-hip[2])/thigh
        clearance=lower*ramp((h+.5)/.26)*ramp((.35-h)/.19)
        points[:,:2]+=(points[:,:2]-hip[:2])*clearance[:,None]*.11
        # Only long panels reaching from the waist to the knee need extra
        # room to follow a lifted thigh. Short hems must retain their taper.
        long_panel=np.zeros(len(points),bool)
        for mat in np.unique(data['material_ids']):
            vertices=data['faces'][data['material_ids']==mat].ravel()
            if lower[vertices].all() and h[vertices].min()<-.9 and h[vertices].max()>-.1:
                long_panel[vertices]=True
        front=long_panel*ramp(((hip[1]-points[:,1])/thigh-.04)/.1)*ramp((h+.55)/.28)*ramp((.3-h)/.22)
        points[:,1]-=front*.035*thigh
        pelvis=names.index('Hips')
        for side,sign in [('Left',1),('Right',-1)]:
            leg=names.index(side+'UpperLeg')
            transfer=.35*front*weights[:,leg]*weights[:,pelvis]*ramp(sign*(points[:,0]-hip[0])/thigh/.15)
            weights[:,pelvis]-=transfer
            weights[:,leg]+=transfer
            delta=points[:,:2]-joints[side+'UpperLeg'][:2]
            radius=np.linalg.norm(delta,axis=1)/thigh
            band=lower*ramp((h+1.)/.2)*ramp((-.32-h)/.2)*ramp((.26-radius)/.07)
            points[:,:2]+=delta*(band*.15)[:,None]
        smooth_fabric(data,weights,lower,lower*ramp((.15-h)/.25)*.75)
    return points,weights,normals
