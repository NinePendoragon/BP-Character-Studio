"""Read secondary bone chains from the equipped part's linked animation blueprint."""
from functools import lru_cache
from pathlib import PurePosixPath
import struct

import numpy as np

from accessory_fit import B, U
from face_surface import frames, load
from garment_asset import package_exports, settings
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


def node_profiles(asset, doc, binary):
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
                    pitch,yaw,roll = np.deg2rad(np.frombuffer(shape["OffsetRotation"][1],"<f4"))
                    cp,cy,cr = np.cos([pitch,yaw,roll])
                    sp,sy,sr = np.sin([pitch,yaw,roll])
                    axis = np.array([-cr*sp*cy-sr*sy,-cr*sp*sy+sr*cy,cr*cp])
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
        blueprint = animation_class(part) if part else None
        if blueprint:
            folder = CACHE/"garment-physics"
            folder.mkdir(parents=True,exist_ok=True)
            asset = extract([blueprint],folder,umodel(),PAK_DIR).get(blueprint)
            if asset:
                return blueprint,*node_profiles(asset,*load(mesh_name))
    except (OSError,ValueError,IndexError,KeyError,struct.error) as exc:
        warn(f"{mesh_name}：服装骨骼物理读取失败：{exc}")
    return None,{},{}
