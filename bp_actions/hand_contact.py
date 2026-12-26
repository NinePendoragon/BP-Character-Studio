"""Bake cooked applause contact windows onto the character's shaped arm chains."""
import math
import struct

import numpy as np

from bp_character.face_shape import rotation
from bp_actions.game_motion import continuous, inverse, notify_states, product
from bp_assets.part_presets import fname, names_from_header
from bp_assets.player_parts import name_at, properties


def contact_windows(path):
    windows = []
    for start, duration, props, names in notify_states(path, "SBPlayerHandIK_Advanced"):
        settings = {}
        for side in ("Right", "Left"):
            field = props.get(side + "HandSetting")
            settings[side] = properties(names, field[1])[0] if field else {}
        enabled = [side for side, row in settings.items() if row.get("bIKEnabled", ("", b"\0"))[1][0]]
        if len(enabled) != 1:
            raise ValueError("拍掌事件需要单侧手部 IK")
        side = enabled[0]
        other = "Right" if side == "Left" else "Left"
        row = settings[side]
        target = name_at(names, row["SocketName"][1], 0)
        moving = name_at(names, settings[other]["SocketName"][1], 0)
        offset = struct.unpack("<3f", row.get("LocationOffset", ("", bytes(12)))[1])
        speed, = struct.unpack("<f", props.get("InterpSpeed", ("", bytes(4)))[1])
        windows.append((max(0., start), duration, side[0], moving, target, offset, speed))
    return windows


def socket_points(skeleton, sockets):
    """Return attachment bones and socket-relative transforms in UE axes / cm."""
    names = names_from_header(skeleton.read_bytes())
    data = skeleton.with_suffix(".uexp").read_bytes()
    result = {}
    for name in sockets:
        tag = fname(names, "SocketName") + fname(names, "NameProperty") + struct.pack("<iiB", 8, 0, 0) + fname(names, name)
        pos = data.find(tag)
        if pos < 0:
            raise ValueError(f"找不到游戏手部插槽 {name}")
        row = properties(names, data, pos)[0]
        bone = name_at(names, row["BoneName"][1], 0)
        def vector(key, default):
            return np.array(struct.unpack("<3f", row[key][1])) if key in row else np.array(default)
        pivot = vector("RelativeLocation", (0., 0., 0.))
        pitch, yaw, roll = np.deg2rad(vector("RelativeRotation", (0., 0., 0.)))
        def axis(i, angle):
            q = np.zeros(4)
            q[i], q[3] = math.sin(angle/2), math.cos(angle/2)
            return rotation(q)
        axes = axis(2, yaw) @ axis(1, -pitch) @ axis(0, -roll) @ np.diag(vector("RelativeScale", (1., 1., 1.)))
        result[name] = bone, pivot, axes
    return result


def swing(a, b):
    a = a / np.linalg.norm(a)
    b = b / np.linalg.norm(b)
    q = np.r_[np.cross(a, b), 1. + np.clip(a @ b, -1., 1.)]
    if np.linalg.norm(q) < 1e-8:
        q = np.r_[np.cross(a, np.eye(3)[np.argmin(abs(a))]), 0.]
    return q / np.linalg.norm(q)


def arm_turns(shoulder, elbow, wrist, goal):
    """World-space swings of upper arm then forearm, keeping the elbow's bend plane."""
    upper, lower = elbow-shoulder, wrist-elbow
    a, b = np.linalg.norm(upper), np.linalg.norm(lower)
    line = goal-shoulder
    length = np.linalg.norm(line)
    if min(a, b, length) < 1e-8:
        raise ValueError("拍掌 IK 骨链或目标长度为零")
    line /= length
    distance = np.clip(length, max(abs(a-b), 1e-8), a+b)
    along = (distance*distance+a*a-b*b) / (2.*distance)
    pole = upper-line*(upper@line)
    if np.linalg.norm(pole) < 1e-8:
        pole = np.cross(line, np.eye(3)[np.argmin(abs(line))])
    new_upper = along*line + math.sqrt(max(0., a*a-along*along))*pole/np.linalg.norm(pole)
    turn = swing(upper, new_upper)
    return turn, swing(rotation(turn) @ lower, distance*line-new_upper)


def bake_contacts(samples, seconds, windows, parents, rest, points, chains):
    """Input and output rotation samples are Blender WXYZ in bone-local space."""
    if not windows:
        return samples, []
    count = len(seconds)
    channels = {(n, prop): v for n, prop, v in samples}
    identity = np.array([1., 0., 0., 0.])
    changed = {}
    errors = []
    for start, duration, side, moving, target, offset, speed in windows:
        arm, fore, wrist = chains[side]
        src, src_pivot, _ = points[moving]
        dst, dst_pivot, dst_axes = points[target]
        if parents[fore] != arm or parents[wrist] != fore:
            raise ValueError("缺少游戏拍掌所需的上臂、前臂或手腕父子关系")
        chain = []
        for bone in (src, dst):
            branch = []
            while bone and bone not in chain:
                branch.append(bone)
                bone = parents[bone]
            chain.extend(reversed(branch))
        if not {arm, fore, wrist}.issubset(chain):
            raise ValueError("握持点不在预期的手部骨链上")
        for n in (arm, fore, wrist):
            if n not in changed:
                orig = channels.get((n, "rotation_quaternion"), identity)
                changed[n] = np.broadcast_to(orig, (count, 4)).copy()
        # The target stays in contact throughout the notify. Ease back to the
        # authored motion over one interpolation time outside either boundary.
        width = 1./speed if speed > 0 else 0.
        worst = 0.
        for i, t in enumerate(seconds):
            gap = max(start-t, t-start-duration, 0.)
            if gap > 1e-7 and (not width or gap >= width):
                continue
            weight = max(0., 1.-gap/width) if width else 1.
            weight = weight*weight*(3.-2.*weight)
            world = {}
            for n in chain:
                basis = np.eye(4)
                keys = channels.get((n, "rotation_quaternion"))
                basis[:3,:3] = rotation(np.roll(keys[i], -1)) if keys is not None else np.eye(3)
                loc = channels.get((n, "location"))
                if loc is not None:
                    basis[:3,3] = loc[i]
                matrix = rest[n] @ basis
                world[n] = world[parents[n]] @ matrix if parents[n] else matrix
            def point(n, v):
                return world[n][:3,3] + world[n][:3,:3] @ v
            delta = point(dst, dst_pivot + dst_axes @ offset) - point(src, src_pivot)
            s, e, w = (world[n][:3,3] for n in (arm, fore, wrist))
            q1, q2 = arm_turns(s, e, w, w+weight*delta)
            total = product(q2, q1)
            for n, turn, axes in ((arm, q1, world[arm][:3,:3]),
                                  (fore, q2, rotation(q1) @ world[fore][:3,:3]),
                                  (wrist, inverse(total), world[wrist][:3,:3])):
                local = np.r_[axes.T @ turn[:3], turn[3]]
                orig = channels.get((n, "rotation_quaternion"))
                old = np.roll(orig[i], -1) if orig is not None else np.roll(identity, -1)
                changed[n][i] = np.roll(product(old, local), 1)
            reached = s + rotation(q1) @ (e-s) + rotation(total) @ (w-e)
            if gap < 1e-7:
                worst = max(worst, np.linalg.norm(reached-w-delta))
        errors.append(float(worst))
    out = [(n, prop, v) for n, prop, v in samples if prop != "rotation_quaternion" or n not in changed]
    out.extend((n, "rotation_quaternion", np.roll(continuous(np.roll(v, -1, axis=1)), 1, axis=1))
               for n, v in changed.items())
    return out, errors
