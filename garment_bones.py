"""Read secondary bone chains from the equipped part's linked animation blueprint."""
from functools import lru_cache
from pathlib import PurePosixPath
import struct
from bisect import bisect_right

import numpy as np

from accessory_fit import B, U
from face_surface import frames, load
from garment_asset import package_exports, settings, override_reference
from part_presets import extract, names_from_header
from paths import CACHE, PAK_DIR, umodel, warn
from player_parts import name_at, properties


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
        raise ValueError("暂不支持该发型的物理曲线格式")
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


def limit_axis(rotation):
    pitch,yaw,roll = np.deg2rad(np.frombuffer(rotation, "<f4"))
    cp,cy,cr = np.cos([pitch,yaw,roll])
    sp,sy,sr = np.sin([pitch,yaw,roll])
    return np.array([-cr*sp*cy-sr*sy, -cr*sp*sy+sr*cy, cr*cp])


def plane_limits(names, data, bind, root):
    """Keep the rest chain on its native side of the moving limit plane."""
    planes = []
    pos = 53
    for _ in range(struct.unpack_from("<i",data)[0]):
        shape,pos = properties(names,data,pos)
        driver = bone_name(names,shape["DrivingBone"][1])
        if driver not in bind:
            warn(f"{root} 配饰平面没有匹配的驱动骨 {driver}")
            continue
        matrix = bind[driver]
        center = matrix[:3,:3] @ (np.frombuffer(shape["OffsetLocation"][1],"<f4")*.01)
        axis = matrix[:3,:3] @ limit_axis(shape["OffsetRotation"][1])
        axis /= np.linalg.norm(axis)
        if np.dot(bind[root][:3,3]-matrix[:3,3]-center,axis) < 0:
            axis = -axis
        planes.append((driver,center.tolist(),axis.tolist()))
    return planes


def node_profiles(asset, doc, binary, *, hair=False, accessory=False):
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
            if accessory:
                config["planes"] = plane_limits(names,row["PlanarLimits"][1],bind,root)
            if hair or accessory:
                config["curves"] = {}
                for field in ("Damping","WorldDampingLocation","WorldDampingRotation","Stiffness","Radius","LimitAngle"):
                    entry = row.get(field+"CurveData")
                    if not entry:
                        continue
                    curve = properties(names, entry[1])[0]
                    ref, = struct.unpack("<i",curve["ExternalCurve"][1])
                    keys = (external_keys(*override_reference(header,names,ref)) if ref < 0
                            else curve_keys(names,curve["EditorCurveData"][1]))
                    if keys:
                        config["curves"][field] = keys
            limits = []
            for key in ("SphericalLimits","CapsuleLimits"):
                arr = row[key][1]
                off = 53
                for _ in range(struct.unpack_from("<i",arr)[0]):
                    shape,off = properties(names,arr,off)
                    bone = bone_name(names,shape["DrivingBone"][1])
                    if bone not in bind:
                        continue
                    if key=="SphericalLimits" and not name_at(names,shape["LimitType"][1],0).endswith("::Outer"):
                        warn(f"{obj}/{root}：内向球体限制尚未接入")
                        continue
                    transform = bind[bone][:3,:3]
                    center = transform @ (np.frombuffer(shape["OffsetLocation"][1],"<f4")*.01)
                    axis = limit_axis(shape["OffsetRotation"][1])
                    half = transform @ axis * struct.unpack("<f",shape.get("Length",(None,bytes(4)))[1])[0]*.005
                    radius = struct.unpack("<f",shape["Radius"][1])[0]*.01
                    limits.append((bone,(center-half).tolist(),(center+half).tolist(),radius))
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
                                                    accessory=accessory)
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
