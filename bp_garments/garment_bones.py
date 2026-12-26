"""Read secondary bone chains from the equipped part's linked animation blueprint."""
from functools import lru_cache
from pathlib import PurePosixPath
import struct
from bisect import bisect_right

import numpy as np

from bp_fitting.accessory_fit import B, U
from bp_character.face_surface import frames, load
from bp_garments.garment_asset import package_exports, settings, override_reference
from bp_assets.part_presets import extract, names_from_header
from bp_assets.paths import CACHE, PAK_DIR, umodel, warn
from bp_assets.player_parts import name_at, properties


def bone_name(names,payload):
    row = properties(names,payload)[0]
    return name_at(names,row["BoneName"][1],0) if "BoneName" in row else None


def animation_class(part):
    names = names_from_header(part.read_bytes())
    fields = properties(names,part.with_suffix(".uexp").read_bytes())[0]
    soft = fields.get("SubAnimClass1")
    if soft and soft[0] == "SoftObjectProperty":
        path = name_at(names,soft[1],0)
        if path.startswith("/Game/"):
            return PurePosixPath(path.partition(".")[0]).name
    return None


@lru_cache(maxsize=128)
def external_keys(package, obj):
    asset = extract([package], CACHE/"garment-physics", umodel(), PAK_DIR).get(package)
    if asset is None:
        raise ValueError(f"缺少物理曲线 {package}")
    header = asset.read_bytes()
    names = names_from_header(header)
    for kind, name, data in package_exports(header,names,asset.with_suffix(".uexp").read_bytes()).values():
        if kind == "CurveFloat" and name == obj:
            fields = properties(names,data)[0]
            return curve_keys(names,fields["FloatCurve"][1])
    raise ValueError(f"缺少 FloatCurve {package}.{obj}")


def curve_keys(names, data):
    fields = properties(names,data)[0]
    if "Keys" not in fields:
        return []
    raw = fields["Keys"][1]
    count, = struct.unpack_from("<i",raw)
    keys = list(struct.iter_unpack("<3B6f",raw[53:]))
    if len(keys) != count or any(k[0] > 2 or k[2] != 0 for k in keys):
        raise ValueError("暂不支持该骨链的物理曲线格式")
    return keys


def curve_value(keys, x):
    i = bisect_right(keys, x, key=lambda k: k[3])
    if not i or i == len(keys):
        return keys[0 if not i else -1][4]
    a,b = keys[i-1:i+1]
    dt = b[3]-a[3]
    t = (x-a[3])/dt
    if a[0] == 1:  # RCIM_Constant
        return a[4]
    if a[0] == 0:  # RCIM_Linear
        return a[4] + t*(b[4]-a[4])
    return ((2*t**3-3*t*t+1)*a[4] + (t**3-2*t*t+t)*dt*a[7]
            + (3*t*t-2*t**3)*b[4] + (t**3-t*t)*dt*b[5])


def chain_settings(cfg, bones, positions):
    """Evaluate the game's length-rate curves at each simulated child, including the dummy tip."""
    lengths = [np.linalg.norm(positions[b]-positions[a]) for a,b in zip(bones,bones[1:])]
    lengths.append(cfg["dummy"])
    total = sum(lengths)
    return [{k: cfg[k]*curve_value(keys, distance/total) for k,keys in cfg.get("curves", {}).items()}
            for distance in np.cumsum(lengths)] if total else [{} for _ in bones]


def mounted_profile(cfg, bones, positions, scale):
    """Apply socket stretch before measuring the remaining rig-to-source scale."""
    if scale is None or np.allclose(scale, 1.):
        return cfg, positions
    stretch = np.asarray(scale, dtype=float)
    if stretch.shape != (3,) or not np.isfinite(stretch).all() or min(stretch) <= 0:
        raise ValueError("配饰挂点缩放无效")
    # Profile vectors are already in Blender axes. Rotation is handled at bind time.
    tip = bones[-1]
    direction = np.asarray(cfg["dummy_direction"][tip]) * stretch
    length = np.linalg.norm(direction)
    if length < 1e-8:
        raise ValueError(f"{tip} 配饰末端方向无效")
    planes = []
    for bone, center, normal in cfg.get("planes", ()):
        axis = np.asarray(normal) / stretch
        planes.append((bone, (stretch * center).tolist(), (axis / np.linalg.norm(axis)).tolist()))
    # Both solvers expose a scalar radius. Enclose the stretched cross-section.
    width = float(max(stretch))
    colliders = [(bone, (stretch * a).tolist(), (stretch * b).tolist(), r * width)
                 for bone, a, b, r in cfg["colliders"]]
    result = dict(cfg, planes=planes, colliders=colliders, Radius=cfg["Radius"] * width,
                  dummy=cfg["dummy"] * float(length),
                  dummy_direction={tip: (direction / length).tolist()})
    return result, {b: stretch * positions[b] for b in bones}


def limit_axis(rotation):
    pitch,yaw,roll = np.deg2rad(np.frombuffer(rotation, "<f4"))
    cp,cy,cr = np.cos([pitch,yaw,roll])
    sp,sy,sr = np.sin([pitch,yaw,roll])
    return np.array([-cr*sp*cy-sr*sy, -cr*sp*sy+sr*cy, cr*cp])


def _bound_plane(driver, frame, root_position, offset, normal):
    """Keep the rest chain on its native side of the moving limit plane."""
    center = frame[:3, :3] @ offset
    axis = frame[:3, :3] @ normal
    axis /= np.linalg.norm(axis)
    if np.dot(root_position - frame[:3, 3] - center, axis) < 0:
        axis = -axis
    return driver, center.tolist(), axis.tolist()


def plane_limits(names, data, bind, root, *, pending=None):
    planes = []
    pos = 53
    for _ in range(struct.unpack_from("<i",data)[0]):
        shape,pos = properties(names,data,pos)
        driver = bone_name(names,shape["DrivingBone"][1])
        if driver not in bind and (pending is None or not (driver or "").startswith("Spine")):
            warn(f"{root} 物理平面没有匹配的驱动骨 {driver}")
            continue
        offset = np.frombuffer(shape["OffsetLocation"][1], "<f4") * .01
        normal = limit_axis(shape["OffsetRotation"][1])
        if driver not in bind:
            # A wig may only have the spine joint, while its limit follows
            # the torso's distinct offset joint. Keep the local coordinates.
            pending.append((driver, offset.tolist(), normal.tolist()))
        else:
            planes.append(_bound_plane(driver, bind[driver], bind[root][:3, 3], offset, normal))
    return planes


def node_profiles(asset, doc, binary, *, hair=False, accessory=False, hat=False):
    header = asset.read_bytes()
    names = names_from_header(header)
    exports = package_exports(header,names,asset.with_suffix(".uexp").read_bytes())
    joints, matrices = frames(doc,binary)
    bind = {name:B @ matrix @ U for name,matrix in zip(joints,matrices)}
    profile = {}
    for _,obj,payload in exports.values():
        if not obj.startswith("Default__"):
            continue
        for node,(_,data) in properties(names,payload)[0].items():
            if not node.startswith("AnimGraphNode_KawaiiPhysics"):
                continue
            row = properties(names,data)[0]
            root = bone_name(names,row["RootBone"][1])
            if root not in bind:
                continue
            def scalar(key,fmt):
                return struct.unpack("<"+fmt,row[key][1])[0]
            if not scalar("bAlphaBoolEnabled","?") or not scalar("Alpha","f"):
                continue
            config = settings(names,properties(names,row["PhysicsSettings"][1])[0])
            # Clothing uses the same KawaiiPhysics node as mounted hair. Some
            # garment nodes have non-constant limits and external curve assets.
            if "PlanarLimits" in row and (accessory or not hair):
                pending = [] if hat else None
                config["planes"] = plane_limits(names, row["PlanarLimits"][1], bind, root, pending=pending)
                if pending:
                    config["pending_planes"] = pending
            config["curves"] = {}
            for field in ("Damping","WorldDampingLocation","WorldDampingRotation","Stiffness","Radius","LimitAngle"):
                entry = row.get(field+"CurveData")
                if not entry:
                    continue
                try:
                    curve = properties(names, entry[1])[0]
                    ref, = struct.unpack("<i",curve["ExternalCurve"][1])
                    keys = (external_keys(*override_reference(header,names,ref)) if ref < 0
                            else curve_keys(names,curve["EditorCurveData"][1]))
                except (OSError,KeyError,ValueError,struct.error) as exc:
                    warn(f"{asset.stem}/{root}：{field} 曲线读取失败，保留基础参数：{exc}")
                    continue
                if keys:
                    config["curves"][field] = keys
            limits = []
            unresolved = []
            for key in ("SphericalLimits","CapsuleLimits"):
                arr = row[key][1]
                off = 53
                for _ in range(struct.unpack_from("<i",arr)[0]):
                    shape,off = properties(names,arr,off)
                    bone = bone_name(names,shape["DrivingBone"][1])
                    if bone not in bind and not (bone or "").endswith(("Leg_J", "Leg_J__offset")):
                        continue
                    if key=="SphericalLimits" and not name_at(names,shape["LimitType"][1],0).endswith("::Outer"):
                        warn(f"{obj}/{root}：内向球体限制尚未接入")
                        continue
                    transform = bind[bone][:3,:3] if bone in bind else np.eye(3)
                    center = transform @ (np.frombuffer(shape["OffsetLocation"][1],"<f4")*.01)
                    axis = limit_axis(shape["OffsetRotation"][1])
                    half = transform @ axis * struct.unpack("<f",shape.get("Length",(None,bytes(4)))[1])[0]*.005
                    radius = struct.unpack("<f",shape["Radius"][1])[0]*.01
                    target = limits if bone in bind else unresolved
                    target.append((bone,(center-half).tolist(),(center+half).tolist(),radius))
            config["unresolved"] = unresolved
            excluded = row["ExcludeBones"][1]
            offset,ignored = 53,set()
            for _ in range(struct.unpack_from("<i",excluded)[0]):
                bone, offset = properties(names,excluded,offset)
                if "BoneName" in bone:
                    ignored.add(name_at(names,bone["BoneName"][1],0))
            axis_name = name_at(names,row["BoneForwardAxis"][1],0).split("::")[-1]
            axis = np.zeros(3)
            axis["XYZ".index(axis_name[0])] = -1 if axis_name.endswith("Negative") else 1
            config["dummy_direction"] = {n:(m[:3,:3] @ axis).tolist() for n,m in bind.items()}
            config.update(gravity=(np.frombuffer(row["Gravity"][1],"<f4")*[.01,-.01,.01]).tolist(),
                          dummy=scalar("DummyBoneLength","f")*.01,
                          target_fps=scalar("TargetFramerate","i"), colliders=limits, excluded=ignored)
            profile[root] = config
    return profile, {n:m[:3,3] for n,m in bind.items()}


@lru_cache(maxsize=64)
def linked_profile(part_name,mesh_name):
    try:
        part = extract([part_name],CACHE/"part-presets",umodel(),PAK_DIR).get(part_name)
        accessory = "_acc_" in part_name.casefold()
        blueprint = animation_class(part) if part else None
        if accessory and part and not blueprint:
            blueprint = "AB_AccessoryAnimBlueprint"
        if blueprint:
            folder = CACHE/"garment-physics"
            folder.mkdir(parents=True,exist_ok=True)
            asset = extract([blueprint],folder,umodel(),PAK_DIR).get(blueprint)
            if asset:
                profiles, positions = node_profiles(asset,*load(mesh_name), hair="_har_" in mesh_name,
                                                    accessory=accessory, hat="_hat_" in mesh_name)
                if accessory:
                    fields = properties(names_from_header(part.read_bytes()), part.with_suffix(".uexp").read_bytes())[0]
                    for cfg in profiles.values():
                        for field in ("Damping", "Stiffness"):
                            if field+"Scale" in fields:
                                cfg[field] *= struct.unpack("<f",fields[field+"Scale"][1])[0]
                            cfg[field] = min(1.,max(0.,cfg[field]))
                return blueprint, profiles, positions
    except (OSError,ValueError,IndexError,KeyError,struct.error) as exc:
        warn(f"{mesh_name}：骨骼物理读取失败：{exc}")
    return None,{},{}


def equipped_profile(part, mesh, meshes):
    """Resolve leg capsules and hat collision planes on sibling skins without changing the cached blueprint."""
    blueprint, profiles, positions = linked_profile(part, mesh)
    slots = []
    if any(row.get("unresolved") for row in profiles.values()):
        slots.extend(("lower", "shoes", "underwear"))
    if any(row.get("pending_planes") for row in profiles.values()):
        slots.extend(("upper", "underwear_upper"))
    if not slots:
        return blueprint, profiles, positions
    extra = tuple((slot, meshes[slot]) for slot in slots
                  if meshes.get(slot) and meshes[slot] != mesh)
    return _shared_profile(part, mesh, extra)


@lru_cache(maxsize=32)
def _shared_profile(part, mesh, extra):
    blueprint, profiles, positions = linked_profile(part, mesh)
    drivers = {}
    needed = {h[0] for row in profiles.values() for field in ("unresolved", "pending_planes")
              for h in row.get(field, [])}
    for slot, other in extra:
        if not needed:
            break
        try:
            names, matrices = frames(*load(other))
        except (KeyError, ValueError, OSError) as exc:
            warn(f"{mesh}：无法校验 {other} 的碰撞骨骼：{exc}")
            continue
        for name, frame in zip(names, matrices):
            if name in needed:
                drivers[name] = slot, B @ frame @ U
                needed.remove(name)
    resolved = {}
    for root, cfg in profiles.items():
        hulls, slots = list(cfg["colliders"]), {}
        for name, a, b, radius in cfg.get("unresolved", []):
            if name in drivers:
                slots[name], frame = drivers[name]
                rotation = frame[:3, :3]
                hulls.append((name, (rotation @ a).tolist(), (rotation @ b).tolist(), radius))
        planes = list(cfg.get("planes", []))
        for name, offset, normal in cfg.get("pending_planes", []):
            if name in drivers:
                slots[name], frame = drivers[name]
                planes.append(_bound_plane(name, frame, positions[root], offset, normal))
        resolved[root] = dict(cfg, colliders=hulls, planes=planes, collider_slots=slots)
    if needed:
        warn(f"{mesh}：缺少骨链碰撞驱动 {', '.join(sorted(needed))}")
    return blueprint, resolved, positions
