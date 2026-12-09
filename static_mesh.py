"""Recover cooked BP accessory LOD buffers when UModel cannot deserialize the mesh."""
import json
from pathlib import Path
import struct

import numpy as np

from part_presets import extract, names_from_header


def lod(data, offset):
    def take(stride, count, dtype, width):
        nonlocal offset
        shape = struct.unpack_from("<II",data,offset)
        if shape != (stride,count) or offset+8+stride*count > len(data):
            raise ValueError("Unexpected static vertex buffer")
        offset += 8
        arr = np.frombuffer(data,dtype,count=count*width,offset=offset).reshape(count,width)
        offset += stride*count
        return arr

    stride,n = struct.unpack_from("<II",data,offset)
    if stride!=12 or not 3<=n<=1000000:
        raise ValueError("Invalid position buffer")
    offset+=8
    positions=take(12,n,"<f4",3)
    if not np.isfinite(positions).all():
        raise ValueError("Invalid positions")
    channels,vertices,precise_uv,precise_normal=struct.unpack_from("<4I",data,offset+2)
    offset+=18
    if vertices!=n or not 1<=channels<=8 or max(precise_uv,precise_normal)>1:
        raise ValueError("Invalid tangent buffer")
    tangents=take(16 if precise_normal else 8,n,"<i2" if precise_normal else "i1",8)
    uv=take(8 if precise_uv else 4,n*channels,"<f4" if precise_uv else "<f2",2).reshape(n,channels,2)
    stride,colors=struct.unpack_from("<II",data,offset+2)
    offset+=10
    if colors:
        if colors!=n or stride!=4:
            raise ValueError("Invalid color buffer")
        take(4,n,"u1",4)
    wide,unit,size=struct.unpack_from("<III",data,offset)
    if wide>1 or unit!=1 or not size or size%(12 if wide else 6) or offset+12+size>len(data):
        raise ValueError("Invalid index buffer")
    indices=np.frombuffer(data[offset+12:offset+12+size],"<u4" if wide else "<u2").reshape(-1,3)
    if indices.max()>=n or not np.isfinite(uv).all():
        raise ValueError("Invalid mesh attributes")
    return positions,tangents[:,4:7],uv[:,0],indices


def convert(asset, output):
    header=names_from_header(asset.read_bytes())
    materials=[p.rsplit("/",1)[-1] for p in header if "/Material/M_CH_" in p and "outline" not in p.lower()]
    mesh_data=asset.with_suffix(".uexp").read_bytes()
    for path in (asset.with_suffix(".ubulk"),asset.with_suffix(".uexp")):
        if not path.exists():
            continue
        data=path.read_bytes()
        offset=0
        while True:
            offset=data.find(b"\x0c\x00\x00\x00",offset)
            if offset<0:
                break
            try:
                pos,norm,uv,idx=lod(data,offset)
                break
            except (ValueError,struct.error):
                offset+=1
        if offset>=0:
            break
    else:
        return False
    # Strip a separate outline section only when both index spans and vertex
    # ranges match the serialized section descriptors for this LOD.
    if any("Outline" in p for p in header) and len(materials)==1:
        start=mesh_data.find(struct.pack("<II",0,0))
        while 0<=start<=len(mesh_data)-58:
            mat,first,num,lo,hi=struct.unpack_from("<5I",mesh_data,start)
            second,next_index,rest,lo2,hi2=struct.unpack_from("<5I",mesh_data,start+38)
            if (0<num<len(idx) and second==1 and next_index==3*num and rest==len(idx)-num
                    and (idx[:num].min(),idx[:num].max())==(lo,hi)
                    and (idx[num:].min(),idx[num:].max())==(lo2,hi2)):
                idx=idx[:num]
                break
            start=mesh_data.find(bytes(8),start+1)
    pos=pos[:,[0,2,1]].astype("<f4")*.01
    norm=norm[:,[0,2,1]].astype("<f4")
    norm/=np.maximum(np.linalg.norm(norm,axis=1,keepdims=True),1e-8)
    idx=idx.copy()
    tri=pos[idx]
    if np.sum(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])*norm[idx].mean(axis=1))<0:
        idx=idx[:,::-1]
    blob=bytearray()
    views=[];access=[]
    for arr,kind,component in ((pos,"VEC3",5126),(norm,"VEC3",5126),(uv.astype("<f4"),"VEC2",5126),(idx.astype("<u4").reshape(-1),"SCALAR",5125)):
        blob.extend(bytes(-len(blob)%4))
        views.append(dict(buffer=0,byteOffset=len(blob),byteLength=arr.nbytes))
        access.append(dict(bufferView=len(views)-1,componentType=component,count=len(arr),type=kind))
        blob.extend(arr.tobytes())
    access[0].update(min=pos.min(0).tolist(),max=pos.max(0).tolist())
    doc=dict(asset={"version":"2.0"},scene=0,scenes=[dict(nodes=[0])],nodes=[dict(name=asset.stem,mesh=0)],
             meshes=[dict(primitives=[dict(attributes=dict(POSITION=0,NORMAL=1,TEXCOORD_0=2),indices=3,material=0)])],
             materials=[dict(name=materials[0] if len(materials)==1 else asset.stem)],
             buffers=[dict(byteLength=len(blob))],bufferViews=views,accessors=access)
    meta=json.dumps(doc,separators=(",",":")).encode()
    meta+=b" "*(-len(meta)%4)
    payload=struct.pack("<4sII",b"glTF",2,28+len(meta)+len(blob))+struct.pack("<I4s",len(meta),b"JSON")+meta+struct.pack("<I4s",len(blob),b"BIN\0")+blob
    import tempfile
    with tempfile.NamedTemporaryFile(dir=output.parent,delete=False) as stream:
        stream.write(payload)
        tmp=Path(stream.name)
    tmp.replace(output)
    return True


def recover(cache,name,exe,pak):
    folder=cache/"static-packages"
    folder.mkdir(exist_ok=True)
    asset=extract([name],folder,exe,pak).get(name)
    if asset:
        dest=folder/(name+".glb")
        try:
            if convert(asset,dest):
                return dest
        except (ValueError,struct.error,OSError) as exc:
            print(f"Cannot recover {name}: {exc}",flush=True)
    return None
