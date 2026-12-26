"""Recover facial GPU skinning influences from the matching cooked LOD."""
import struct
import numpy as np


def reference_joints(model, header, cooked):
    from bp_assets.part_presets import fname, names_from_header
    from bp_assets.player_parts import name_at
    names = names_from_header(header)
    joints = model["skins"][0]["joints"]
    exported = {model["nodes"][node]["name"]:i for i,node in enumerate(joints)}
    children = {child:i for i,node in enumerate(model["nodes"]) for child in node.get("children",())}
    root = model["nodes"][joints[0]]["name"]
    marker = struct.pack("<i",len(joints)) + fname(names,root) + struct.pack("<i",-1)
    start = cooked.find(marker)
    if start<0 or cooked.find(marker,start+1)>=0:
        raise ValueError("无法定位唯一的原版面部参考骨架")
    table = [name_at(names,cooked,start+4+i*12) for i in range(len(joints))]
    if len(exported)!=len(joints) or set(table)!=set(exported):
        raise ValueError("原版面部参考骨架与 glTF 的骨骼名不符")
    for i,name in enumerate(table[1:],1):
        parent, = struct.unpack_from("<i",cooked,start+12+i*12)
        if not 0<=parent<i or children.get(joints[exported[name]])!=joints[exported[table[parent]]]:
            raise ValueError("原版面部参考骨架与 glTF 的父骨骼不符")
    return np.array([exported[n] for n in table],dtype="<u2")


def section_palette(cooked, end, base, first_index, triangle_count, vertices, remap):
    # FSkelMeshRenderSection, no clothing map on a facial section. Check the
    # index range, base vertex, palette extent and declared influence count.
    anchor = struct.pack("<II",first_index,triangle_count)
    pos = cooked.find(anchor,0,end)
    candidates = []
    while 0<=pos and pos+29<=end:
        base_vertex,cloth_count,size = struct.unpack_from("<III",cooked,pos+17)
        tail = pos+29+size*2
        if base_vertex==base and cloth_count==0 and 0<size<=len(remap) and tail+8<=end:
            count,lanes = struct.unpack_from("<II",cooked,tail)
            palette = np.frombuffer(cooked,"<u2",size,pos+29)
            if count==vertices and 1<=lanes<=8 and palette.max()<len(remap):
                candidates.append(remap[palette])
        pos = cooked.find(anchor,pos+1,end)
    if len(candidates)!=1:
        raise ValueError("无法定位唯一的原版面部材质分段骨骼表")
    return candidates[0]


def source_weights(model, binary, cooked, header=None):
    """Match LOD0 by its complete vertex stream before decoding section-local bone IDs."""
    from bp_character.face_surface import array

    primitives = model["meshes"][0]["primitives"]
    attrs = [p["attributes"] for p in primitives]
    positions = np.concatenate([array(model, binary, a["POSITION"]) for a in attrs])
    count = len(positions)
    position_header = struct.pack("<4I", 12, count, 12, count)
    start = cooked.find(position_header)
    if start < 0:
        raise ValueError("找不到与 glTF 对应的 LOD 顶点缓冲")
    start += len(position_header)
    xyz = np.frombuffer(cooked, "<f4", count * 3, start).reshape(count, 3)
    if not np.allclose(xyz[:, [0, 2, 1]] * .01, positions, rtol=0, atol=1e-6):
        raise ValueError("原始 LOD 顶点顺序与 glTF 不一致")

    for lanes in (8, 4):
        weight_header = struct.pack("<6I", lanes, count * lanes, count, 0, 1, count * lanes * 2)
        offset = cooked.find(weight_header, start + xyz.nbytes)
        if offset >= 0:
            break
    else:
        raise ValueError("无法识别该 LOD 的骨骼权重格式")
    if lanes == 4:
        return {}
    records = np.frombuffer(cooked, "u1", count * 16, offset + len(weight_header)).reshape(count, 16)
    if not np.all(records[:, 8:].sum(axis=1) == 255):
        raise ValueError("原始皮肤权重总和异常")

    result = {}
    remap = reference_joints(model,header,cooked) if header is not None else None
    offset = first_index = 0
    for section, a in enumerate(attrs):
        joints = array(model, binary, a["JOINTS_0"])
        exported = array(model, binary, a["WEIGHTS_0"])
        rows = records[offset:offset + len(joints)]
        base = offset
        offset += len(joints)
        bones, weights = rows[:, :8], rows[:, 8:]
        if remap is not None:
            nindices = model["accessors"][primitives[section]["indices"]]["count"]
            if weights[:,4:].any():
                palette = section_palette(cooked,start-len(position_header),base,first_index,
                                          nindices//3,len(joints),remap)
                active = weights>0
                if bones[active].max()>=len(palette):
                    raise ValueError("原版面部权重索引超出其材质分段骨骼表")
                ids = np.zeros(bones.shape,dtype="<u2")
                ids[active] = palette[bones[active]]
                result[section] = ids, weights
            first_index += nindices
            continue
        if not np.any(weights[:, 4:]):
            continue
        # Verify the same four primary influences, allowing UModel's byte rounding.
        primary = weights[:, :4].astype(float)
        totals = primary.sum(axis=1, keepdims=True)
        if not totals.all():
            raise ValueError("原始主权重缺失")
        expected = primary * (255 / totals)
        if exported.dtype != np.uint8 or np.max(abs(exported - expected)) > 1.01:
            raise ValueError("原始权重与导出网格的主权重不匹配")
        active = primary > 0
        palette = np.full(256, -1, dtype=int)
        local = bones[:, :4][active]
        palette[local] = joints[active]
        if not np.array_equal(palette[local], joints[active]) or np.any(palette[bones[weights > 0]] < 0):
            raise ValueError("无法唯一匹配该分段的骨骼索引")
        result[section] = np.where(weights > 0, palette[bones], 0).astype("<u2"), weights
    return result
