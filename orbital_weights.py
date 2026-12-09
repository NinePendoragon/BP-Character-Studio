"""Recover the cooked eye mesh's additional GPU skinning influences lost by UModel."""
import struct
import numpy as np


def source_weights(model, binary, cooked):
    """Match LOD0 by its complete vertex stream before decoding section-local bone IDs."""
    from face_surface import array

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
        header = struct.pack("<6I", lanes, count * lanes, count, 0, 1, count * lanes * 2)
        offset = cooked.find(header, start + xyz.nbytes)
        if offset >= 0:
            break
    else:
        raise ValueError("无法识别该 LOD 的骨骼权重格式")
    if lanes == 4:
        return {}
    records = np.frombuffer(cooked, "u1", count * 16, offset + len(header)).reshape(count, 16)
    if not np.all(records[:, 8:].sum(axis=1) == 255):
        raise ValueError("原始皮肤权重总和异常")

    result = {}
    offset = 0
    for section, a in enumerate(attrs):
        joints = array(model, binary, a["JOINTS_0"])
        exported = array(model, binary, a["WEIGHTS_0"])
        rows = records[offset:offset + len(joints)]
        offset += len(joints)
        bones, weights = rows[:, :8], rows[:, 8:]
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
