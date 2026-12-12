"""Read UModel ActorX clips and convert samples to the same joint space as its glTF meshes."""
import configparser
import struct

import numpy as np


def read_psa(path):
    data = memoryview(path.read_bytes())
    chunks = {}
    offset = 0
    while offset + 32 <= len(data):
        tag, _, size, count = struct.unpack_from("<20s3i", data, offset)
        offset += 32
        end = offset + size * count
        if min(size, count) < 0 or end > len(data):
            raise ValueError("PSA 数据块长度错误")
        chunks[tag.rstrip(b"\0")] = (size, data[offset:end])
        offset = end
    if offset != len(data) or any(chunks.get(tag, (0,))[0] != size for tag, size in
                                  ((b"BONENAMES", 120), (b"ANIMINFO", 168), (b"ANIMKEYS", 32))):
        raise ValueError("PSA 骨骼或动画格式不受支持")
    names = [name.partition(b"\0")[0].decode() for name, in
             struct.iter_unpack("<64s56x", chunks[b"BONENAMES"][1])]
    if not names or len(set(names)) != len(names):
        raise ValueError("PSA 骨骼表无效")
    keys = np.frombuffer(chunks[b"ANIMKEYS"][1], "<f4").reshape(-1, len(names), 8)
    config = configparser.ConfigParser(interpolation=None, strict=False, allow_no_value=True)
    config.read(path.with_suffix(".config"), encoding="utf-8-sig")
    removed = config["RemoveTracks"] if config.has_section("RemoveTracks") else {}
    info = chunks[b"ANIMINFO"][1]
    for pos in range(0, len(info), 168):
        name = bytes(info[pos:pos+64]).partition(b"\0")[0].decode()
        bones, _, _, _, _, _, rate, _, first, count = struct.unpack_from("<4i3f3i", info, pos+128)
        if (bones != len(names) or first < 0 or count < 1 or first+count > len(keys)
                or not np.isfinite(rate) or (count > 1 and rate <= 0)):
            raise ValueError(f"{name} 的骨骼数、帧数或采样率无效")
        tracks = {}
        for i, bone in enumerate(names):
            exclude = removed.get(f"{name}.{i}", "").lower()
            if exclude == "all":
                continue
            if exclude not in {"", "trans", "rot"}:
                raise ValueError(f"未知的 PSA 轨道标记 {exclude}")
            values = keys[first:first+count, i]
            # Undo the ActorX Y mirror, then use UModel's glTF axis swap and
            # its root quaternion convention (ExportPsk.cpp / ExportGLTF.cpp).
            xyz = values[:, [0, 2, 1]] * [.01, .01, -.01] if exclude != "trans" else None
            quat = values[:, [3, 5, 4, 6]] * [1., 1., -1., -1.] if exclude != "rot" else None
            if quat is not None:
                if i == 0:
                    quat[:, :3] *= -1
                norm = np.linalg.norm(quat, axis=1, keepdims=True)
                if not np.isfinite(norm).all() or norm.min() < 1e-6:
                    raise ValueError(f"{bone} 的旋转轨道无效")
                quat /= norm
            if xyz is not None and not np.isfinite(xyz).all():
                raise ValueError(f"{bone} 的位移轨道无效")
            tracks[bone] = xyz, quat
        yield name, count, rate, tracks


def product(a, b):
    """Hamilton product in glTF XYZW order, including whole tracks."""
    a, b = np.broadcast_arrays(a, b)
    xyz = a[..., 3:] * b[..., :3] + b[..., 3:] * a[..., :3] + np.cross(a[..., :3], b[..., :3])
    return np.concatenate((xyz, a[..., 3:] * b[..., 3:] - (a[..., :3]*b[..., :3]).sum(axis=-1, keepdims=True)), axis=-1)


def inverse(q):
    return q * [-1., -1., -1., 1.]


def continuous(q):
    signs = np.where(np.sum(q[1:] * q[:-1], axis=1) < 0, -1, 1)
    return q * np.cumprod(np.r_[1, signs])[:, None]


def uniform_curves(labels, payload):
    constants, frames, rate = struct.unpack_from("<iif", payload)
    n = len(labels)
    words = (n + 31) // 32
    size = 12 + 4*(words + constants + (n-constants)*frames)
    if (not 0 <= constants <= n or frames < 1 or size != len(payload)
            or not np.isfinite(rate) or (frames > 1 and rate <= 0)):
        raise ValueError("游戏表情曲线采样表无效")
    bits = np.unpackbits(np.frombuffer(payload, 'u1', count=4*words, offset=12), bitorder="little")[:n].astype(bool)
    if np.count_nonzero(bits) != constants:
        raise ValueError("游戏表情常量曲线数量不一致")
    values = np.frombuffer(payload, "<f4", offset=12+4*words)
    if not np.isfinite(values).all():
        raise ValueError("无效的表情曲线权重")
    fixed = iter(values[:constants])
    moving = iter(values[constants:].reshape(frames, n-constants).T)
    return frames, rate, {name: np.broadcast_to(next(fixed), frames) if static else next(moving)
                          for name, static in zip(labels, bits)}


def sequence_curves(path):
    """UE4.27 cooked FCompressedAnimSequence following the sequence's tagged properties."""
    from part_presets import fname, names_from_header
    from player_parts import properties, name_at

    names = names_from_header(path.read_bytes())
    data = path.with_suffix(".uexp").read_bytes()
    tag = fname(names, "NumFrames") + fname(names, "IntProperty")
    _, end = properties(names, data, data.index(tag))
    # UObject optional GUID, raw data GUID, editor strip flags, bSerializeCompressedData.
    guid, = struct.unpack_from("<i", data, end)
    if guid not in (0, 1):
        raise ValueError("未知的动画对象头格式")
    pos = end + 4 + 16*guid + 16 + 2
    compressed, _, bone_count = struct.unpack_from("<iii", data, pos)
    if compressed != 1 or not 0 <= bone_count <= 65536:
        raise ValueError("未知的动画压缩头")
    pos += 12 + 4*bone_count
    count, = struct.unpack_from("<i", data, pos)
    if count == 0:
        return None
    if not 0 < count <= 4096:
        raise ValueError("游戏表情曲线数无效")
    labels = [name_at(names, data, pos+4+8*i) for i in range(count)]
    pos += 4+8*count
    size, bulk = struct.unpack_from("<ii", data, pos)
    if size < 0 or bulk:
        raise ValueError("不支持独立 bulk 动画曲线")
    pos += 8+size
    for _ in range(2):
        length, = struct.unpack_from("<i", data, pos)
        pos += 4
        if length < 0 or length > len(data)-pos:
            raise ValueError("动画压缩器名称无效")
        codec = data[pos:pos+length].rstrip(b"\0")
        pos += length
    length, = struct.unpack_from("<i", data, pos)
    if b"UniformlySampled" not in codec or length < 12 or length > len(data)-pos-4:
        raise ValueError("不支持的脸部曲线压缩格式 " + codec.decode(errors="replace"))
    return uniform_curves(labels, data[pos+4:pos+4+length])


def translation_modes(path):
    """Read FBoneNode translation policies and reference lengths keyed by the real bone names."""
    from part_presets import fname, names_from_header
    from player_parts import name_at, properties

    names = names_from_header(path.read_bytes())
    data = path.with_suffix(".uexp").read_bytes()
    tag = fname(names, "BoneTree") + fname(names, "ArrayProperty")
    props, pos = properties(names, data, data.index(tag))
    tree = props["BoneTree"][1]
    count, = struct.unpack_from("<i", tree)
    guid, = struct.unpack_from("<i", data, pos)
    pos += 4 + (16 if guid else 0)
    n, = struct.unpack_from("<i", data, pos)
    if n != count or not 0 < n < 65536:
        raise ValueError("骨架参考姿态与骨骼表不一致")
    pos += 4
    ref = pos + n*12
    if struct.unpack_from("<i", data, ref)[0] != n:
        raise ValueError("骨架变换表长度错误")
    cursor = 53
    modes = {}
    for i in range(n):
        row, cursor = properties(names, tree, cursor)
        value = row.get("TranslationRetargetingMode")
        mode = name_at(names, value[1], 0).split("::")[-1] if value else "Animation"
        xyz = struct.unpack_from("<3f", data, ref+4+40*i+16)
        modes[name_at(names, data, pos+12*i)] = mode, .01*np.linalg.norm(xyz)
    return modes


def sequence_settings(path):
    from body_shape import import_name
    from part_presets import fname, names_from_header

    header = path.read_bytes()
    names = names_from_header(header)
    data = path.with_suffix(".uexp").read_bytes()
    def scalar(field, kind, fmt, default):
        if field not in names or kind not in names:
            return default
        pos = data.find(fname(names, field)+fname(names, kind))
        return struct.unpack_from(fmt, data, pos+25)[0] if pos >= 0 else default
    skeleton = scalar("Skeleton", "ObjectProperty", "<i", 0)
    length = scalar("SequenceLength", "FloatProperty", "<f", 0.)
    speed = scalar("RateScale", "FloatProperty", "<f", 1.)
    return (import_name(header, names, skeleton) if skeleton < 0 else None), length, speed


def notify_states(path, notify_name):
    """Resolve timed UE notify states and their instanced settings."""
    from part_presets import fname, names_from_header
    from player_parts import properties, name_at
    header = path.read_bytes()
    names = names_from_header(header)
    if "Notifies" not in names or notify_name not in names:
        return []
    data = path.with_suffix(".uexp").read_bytes()
    marker = fname(names, "Notifies") + fname(names, "ArrayProperty")
    if marker not in data:
        return []
    fields, _ = properties(names, data, data.index(marker))
    rows = fields["Notifies"][1]
    count, = struct.unpack_from("<i", rows)
    folder, = struct.unpack_from("<i", header, 28)
    summary = 36 + abs(folder) * (2 if folder < 0 else 1)
    exports, table, _, _, end = struct.unpack_from("<5i", header, summary+16)
    stride, remainder = divmod(end-table, exports)
    if remainder or stride < 44:
        raise ValueError("无法读取表情指令引用的对象表")
    pos, events = 53, []
    for _ in range(count):
        row, pos = properties(names, rows, pos)
        label = row.get("NotifyName")
        if label is None or name_at(names, label[1], 0) != notify_name:
            continue
        ref, = struct.unpack("<i", row["NotifyStateClass"][1])
        if not 1 <= ref <= exports:
            raise ValueError("表情指令缺少状态对象")
        address, = struct.unpack_from("<q", header, table+(ref-1)*stride+36)
        props, _ = properties(names, data, address-len(header))
        method = name_at(names, row["LinkMethod"][1], 0).split("::")[-1]
        start, = struct.unpack("<f", row["LinkValue"][1])
        if method != "Absolute":
            raise ValueError("未知的表情事件时间基准 " + method)
        duration, = struct.unpack("<f", row["Duration"][1])
        events.append((start, duration, props, names))
    return events


def facial_events(path):
    from player_parts import name_at
    return [(name_at(names, props["SetFacial"][1], 0).split("::")[-1], start, duration)
            for start, duration, props, names in notify_states(path, "SetFacial") if "SetFacial" in props]


def curve_samples(values, times, tolerance):
    # Drop a block's internal samples only if every original value is within
    # tolerance of the straight line between the two retained endpoints.
    size = len(values)
    if np.ptp(values, axis=0).max() < tolerance:
        return np.array([0])
    keep = np.ones(size, dtype=bool)
    step = 2
    while step < 2 * size:
        starts = np.arange(0, size - step, step)
        if not len(starts):
            break
        interior = np.arange(1, step)
        indices = starts[:, None] + interior
        left = values[starts, None, :]
        span = times[starts+step] - times[starts]
        fraction = (times[indices] - times[starts, None]) / span[:, None]
        line = left + (values[starts+step, None, :] - left) * fraction[:, :, None]
        good = np.max(np.abs(line - values[indices]), axis=(1, 2)) <= tolerance
        keep[indices[good]] = False
        step *= 2
    return np.flatnonzero(keep)
