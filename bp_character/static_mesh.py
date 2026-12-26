"""Recover cooked BP accessory LOD buffers when UModel cannot deserialize the mesh."""
import json
from pathlib import Path
import struct
import shutil
import tempfile

import numpy as np

from bp_assets.part_presets import extract, names_from_header
from bp_assets.paths import asset_index, unique_asset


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
    rgba = None
    if colors:
        if colors!=n or stride!=4:
            raise ValueError("Invalid color buffer")
        rgba=take(4,n,"u1",4)[:,[2,1,0,3]]
    wide,unit,size=struct.unpack_from("<III",data,offset)
    if wide>1 or unit!=1 or not size or size%(12 if wide else 6) or offset+12+size>len(data):
        raise ValueError("Invalid index buffer")
    indices=np.frombuffer(data[offset+12:offset+12+size],"<u4" if wide else "<u2").reshape(-1,3)
    if indices.max()>=n or not np.isfinite(uv).all():
        raise ValueError("Invalid mesh attributes")
    return positions,tangents[:,4:7],uv,indices,rgba


def metadata(asset):
    """Resolve UE material *slots* in serialized order, including duplicate and outline slots."""
    from bp_garments.garment_asset import package_exports, override_reference
    from bp_assets.player_parts import properties
    header = asset.read_bytes()
    names = names_from_header(header)
    exports = package_exports(header, names, asset.with_suffix(".uexp").read_bytes())
    for kind, name, data in exports.values():
        if kind != "StaticMesh":
            continue
        fields, end = properties(names, data)
        slots = fields["StaticMaterials"][1]
        refs = []
        pos = 53
        for _ in range(struct.unpack_from("<i", slots)[0]):
            row, pos = properties(names, slots, pos)
            ref, = struct.unpack("<i", row["MaterialInterface"][1])
            refs.append(override_reference(header, names, ref))
        return refs, data[end:]
    return None


def sections(data, indices, count):
    # UE4.27 cooked static LOD0, FStaticMeshSection is 38 bytes in these packages.
    size, = struct.unpack_from("<I", data, 44)
    if not 1 <= size <= (len(data)-48)//38:
        raise ValueError("无效的配饰材质分段数")
    start = 0
    result = []
    for i in range(size):
        slot, first, n, lo, hi = struct.unpack_from("<5I", data, 48+i*38)
        faces = indices[start:start+n]
        if (slot >= count or first != start*3 or not n or len(faces) != n
                or faces.min() != lo or faces.max() != hi):
            raise ValueError("配饰材质范围和 LOD0 不符")
        result.append((slot, faces))
        start += n
    if start != len(indices):
        raise ValueError("配饰 LOD0 存在未绑定的三角面")
    return result


def convert(asset, output, info=None):
    refs, data0 = info or metadata(asset)
    mismatch = None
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
                pos,norm,uv,idx,rgba=lod(data,offset)
            except (ValueError,struct.error):
                offset+=1
                continue
            # A replacement PAK may inline LOD0 in .uexp while the original
            # .ubulk still supplies valid buffers for a different mesh.
            try:
                groups = sections(data0, idx, len(refs))
                break
            except ValueError as exc:
                mismatch = str(exc)
                offset += 1
        if offset>=0:
            break
    else:
        if mismatch:
            raise ValueError(f"{asset.stem}：{mismatch}")
        return False
    pos=pos[:,[0,2,1]].astype("<f4")*.01
    norm=norm[:,[0,2,1]].astype("<f4")
    norm/=np.maximum(np.linalg.norm(norm,axis=1,keepdims=True),1e-8)
    blob = bytearray()
    views, access, primitives = [], [], []
    def append(arr, kind, component):
        blob.extend(bytes(-len(blob)%4))
        views.append(dict(buffer=0,byteOffset=len(blob),byteLength=arr.nbytes))
        access.append(dict(bufferView=len(views)-1,componentType=component,count=len(arr),type=kind))
        blob.extend(arr.tobytes())
        return len(access)-1

    for slot, faces in groups:
        # Do not import unrelated vertices for every material or leave loose hull vertices.
        ids, local = np.unique(faces.ravel(), return_inverse=True)
        points = pos[ids]
        attrs = dict(POSITION=append(points,"VEC3",5126))
        access[-1].update(min=points.min(0).tolist(),max=points.max(0).tolist())
        attrs["NORMAL"] = append(norm[ids],"VEC3",5126)
        for layer in range(uv.shape[1]):
            attrs[f"TEXCOORD_{layer}"] = append(uv[ids,layer].astype("<f4"),"VEC2",5126)
        if rgba is not None:
            attrs["COLOR_0"] = append(rgba[ids],"VEC4",5121)
            access[-1]["normalized"] = True
        tri = pos[faces]
        local = local.reshape(-1,3)
        if np.sum(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])*norm[faces].mean(axis=1))<0:
            local = local[:,::-1]
        primitives.append(dict(attributes=attrs, indices=append(local.astype("<u4").ravel(),"SCALAR",5125),
                               material=slot))
    doc=dict(asset={"version":"2.0"},scene=0,scenes=[dict(nodes=[0])],nodes=[dict(name=asset.stem,mesh=0)],
             meshes=[dict(primitives=primitives)], materials=[dict(name=name) for _,name in refs],
             buffers=[dict(byteLength=len(blob))],bufferViews=views,accessors=access)
    meta=json.dumps(doc,separators=(",",":")).encode()
    meta+=b" "*(-len(meta)%4)
    payload=struct.pack("<4sII",b"glTF",2,28+len(meta)+len(blob))+struct.pack("<I4s",len(meta),b"JSON")+meta+struct.pack("<I4s",len(blob),b"BIN\0")+blob
    with tempfile.NamedTemporaryFile(dir=output.parent,delete=False) as stream:
        stream.write(payload)
        tmp=Path(stream.name)
    tmp.replace(output)
    return True


def accessory_package(folder, name, exe, pak):
    """Read old nested caches too, but never give UModel the deep cache as its output."""
    cached = unique_asset(folder, name + ".uasset", companion=".uexp")
    if cached:
        return cached

    # UModel appends UmodelSaved/Game/.../Accessory/.../Model to its working
    # directory. On Windows it can abort before writing anything at MAX_PATH.
    with tempfile.TemporaryDirectory(prefix="bp-") as work:
        asset = extract([name], Path(work), exe, pak).get(name)
        if not asset:
            return None
        # Keep the complete package together in this game version's cache.
        # Publish the header last so readers never see it without the buffers.
        with tempfile.TemporaryDirectory(dir=folder) as staging:
            files = [asset.with_suffix(ext) for ext in (".ubulk", ".uptnl", ".uexp")]
            files = [p for p in files if p.is_file()] + [asset]
            for src in files:
                shutil.copyfile(src, Path(staging) / src.name)
            for src in files:
                (Path(staging) / src.name).replace(folder / src.name)
        asset_index.cache_clear()
        return folder / asset.name


def recover(cache, name, exe, pak, export_texture):
    folder = cache/"static-packages"
    folder.mkdir(exist_ok=True)
    asset = accessory_package(folder, name, exe, pak)
    if not asset:
        return None
    info = metadata(asset)
    if info is None:  # Some SK_ packages actually contain a StaticMesh and vice versa.
        return None
    for package, material in info[0]:
        if not unique_asset(cache,material+".props.txt"):
            export_texture(package)
            if not unique_asset(cache,material+".props.txt"):
                export_texture(material)
    dest = folder/(name+"-uv-v2-sections.glb")
    if dest.is_file() and dest.stat().st_mtime_ns >= asset.stat().st_mtime_ns:
        return dest
    if convert(asset,dest,info):
        return dest
    raise ValueError(f"{name} 找不到配饰的静态网格缓冲区")


def import_static(path):
    """Apply the same outline preparation as skeletal glTF without caching material choices."""
    import base64
    import bpy
    from bp_character.ear_outline import prepare_shells
    from bp_assets.paths import warn
    data = path.read_bytes()
    size, = struct.unpack_from("<I", data, 12)
    model = json.loads(data[20:20+size])
    binary = prepare_shells(model, data[28+size:], static_accessory=True)
    for mesh in model["meshes"]:
        visible = []
        for prim in mesh["primitives"]:
            mat = model["materials"][prim["material"]]["name"]
            if mat.lower().startswith("m_ch_outline_"):
                warn(f"{path.stem} 缺少 {mat} 的描边参数或顶点颜色，已略过该轮廓层")
            else:
                visible.append(prim)
        mesh["primitives"] = visible
    model["buffers"] = [{"byteLength":len(binary), "uri":"data:application/octet-stream;base64,"
                         + base64.b64encode(binary).decode("ascii")}]
    with tempfile.TemporaryDirectory() as folder:
        temporary = Path(folder)/"accessory.gltf"
        temporary.write_text(json.dumps(model), encoding="utf-8")
        bpy.ops.import_scene.gltf(filepath=str(temporary))
