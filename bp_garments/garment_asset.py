"""Read the clothing objects actually referenced by a cooked UE4 skeletal mesh."""
from dataclasses import dataclass
import re
import struct
import numpy as np
from bp_character.body_shape import import_name
from bp_assets.part_presets import fname, names_from_header
from bp_assets.player_parts import name_at, properties


@dataclass
class ClothAsset:
    name: str
    collider: str
    config: dict
    xyz: np.ndarray
    triangles: np.ndarray
    maps: dict
    bones: list
    inverse_masses: np.ndarray
    self_indices: np.ndarray
    normals: np.ndarray
    render_data: bytes
    override: tuple[str, str] | None = None  # Cooked package path and exported object name.


def numbers(payload, dtype):
    count, = struct.unpack_from("<i", payload)
    values = np.frombuffer(payload, dtype, offset=4)
    if count != len(values):
        raise ValueError("布料数组长度不匹配")
    return values


def settings(names, fields):
    result = {}
    for key, (kind, value) in fields.items():
        if kind == "FloatProperty":
            result[key], = struct.unpack("<f", value)
        elif kind == "BoolProperty":
            result[key] = bool(value[0])
        elif kind in ("EnumProperty", "ByteProperty") and len(value) == 8:
            result[key] = name_at(names, value, 0)
        elif kind == "StructProperty" and len(value) == 12:
            result[key] = struct.unpack("<3f", value)
        elif kind == "StructProperty":
            result[key] = settings(names, properties(names,value)[0])
        else:
            # Keep serialized overrides even when Blender has no corresponding field.
            result[key] = {"type":kind, "bytes":value.hex()}
    return result


def bone_weights(names, raw, bones, count):
    offset = 53
    result = []
    for _ in range(count):
        indices, weights = {}, {}
        while True:
            key = name_at(names, raw, offset)
            offset += 8
            if key == "None":
                break
            size, lane = struct.unpack_from("<ii", raw, offset+8)
            offset += 17
            if key == "BoneIndices":
                indices[lane], = struct.unpack_from("<H", raw, offset)
            elif key == "BoneWeights":
                weights[lane], = struct.unpack_from("<f", raw, offset)
            offset += size
        row = [(bones[indices[k]], w) for k,w in weights.items() if w>0]
        if abs(sum(w for _,w in row)-1) > .01:
            raise ValueError("布料骨权重异常")
        result.append(row)
    return result


def package_exports(header,names,data):
    length, = struct.unpack_from("<i",header,28)
    summary = 36 + abs(length)*(2 if length<0 else 1)
    count, table = struct.unpack_from("<ii",header,summary+16)
    end, = struct.unpack_from("<i",header,summary+32)
    if end-table != count*104:
        raise ValueError("不支持的 UE4 布料导出表布局")
    exports = {}
    for index in range(count):
        offset = table+index*104
        ref, = struct.unpack_from("<i",header,offset)
        cls = import_name(header,names,ref) if ref<0 else ""
        size,start = struct.unpack_from("<qq",header,offset+28)
        start -= len(header)
        if start<0 or size<0 or start+size>len(data):
            raise ValueError("布料导出表范围无效")
        exports[index+1] = cls,name_at(names,header,offset+16),data[start:start+size]

    return exports


def override_reference(header, names, ref):
    # FObjectImport stores the owning package as an outer import. Clothing
    # color variants commonly point at a config in another variant's folder.
    obj = import_name(header, names, ref)
    length, = struct.unpack_from("<i", header, 28)
    summary = 36 + abs(length) * (2 if length < 0 else 1)
    table, = struct.unpack_from("<i", header, summary+28)
    pos = table + 28 * (-ref-1)
    outer, = struct.unpack_from("<i", header, pos+16)
    package = import_name(header, names, outer)
    if not package.startswith("/Game/") or ".." in package.split("/"):
        raise ValueError(f"{obj} 的外部布料包路径无效")
    return package, obj


def read_override(asset, object_name):
    header = asset.read_bytes()
    names = names_from_header(header)
    exports = package_exports(header, names, asset.with_suffix(".uexp").read_bytes())
    wrappers = [data for cls,name,data in exports.values()
                if cls=="ClothConfigAssetNv" and name==object_name]
    if len(wrappers)!=1:
        raise ValueError(f"{asset.stem} 缺少唯一的 NvCloth 配置对象 {object_name}")
    fields, _ = properties(names, wrappers[0])
    ref, = struct.unpack("<i", fields["ClothConfig"][1])
    target = exports.get(ref)
    if not target or target[0]!="ClothConfigNv":
        raise ValueError(f"{object_name} 未引用有效的 ClothConfigNv")
    return settings(names, properties(names, target[2])[0])


def read_clothing(asset):
    header = asset.read_bytes()
    names = names_from_header(header)
    if "MeshClothingAssets" not in names or "ClothingAssetCommon" not in names:
        return []
    data = asset.with_suffix(".uexp").read_bytes()
    exports = package_exports(header,names,data)
    clothing = []
    for cls,_,mesh in exports.values():
        if cls != "SkeletalMesh":
            continue
        fields, tail = properties(names,mesh)
        if "MeshClothingAssets" not in fields:
            continue
        render_data = mesh[tail:]
        for ref in numbers(fields["MeshClothingAssets"][1], "<i4"):
            cls,name,payload = exports[ref]
            if cls != "ClothingAssetCommon":
                raise ValueError(f"不支持的衣料类型 {cls}")
            fields,_ = properties(names,payload)
            lod = numbers(fields["LodMap"][1],"<i4")[0]
            if lod < 0:
                continue
            override_id, = struct.unpack("<i", fields.get("OverrideClothConfigAsset",(None,bytes(4)))[1])
            override = override_reference(header,names,override_id) if override_id else None
            configs = fields["ClothConfigs"][1]
            removed, num = struct.unpack_from("<ii",configs)
            if removed or len(configs)!=8+12*num:
                raise ValueError("不支持的布料配置表")
            config = None
            for k in range(num):
                ref, = struct.unpack_from("<i",configs,16+12*k)
                if ref in exports and exports[ref][0]=="ClothConfigNv":
                    config = settings(names,properties(names,exports[ref][2])[0])
            if config is None and not override:
                raise ValueError(f"{name} 缺少 NvCloth 配置")
            ref, = struct.unpack("<i",fields.get("PhysicsAsset",(None,bytes(4)))[1])
            collider = import_name(header,names,ref) if ref<0 else ""
            bone_data = fields["UsedBoneNames"][1]
            bones = [name_at(names,bone_data,4+8*j) for j in range(struct.unpack_from("<i",bone_data)[0])]
            lods = fields["LodData"][1]
            tag = fname(names,"PhysicalMeshData")+fname(names,"StructProperty")
            offsets = [m.start() for m in re.finditer(re.escape(tag),lods)]
            if len(offsets)!=struct.unpack_from("<i",lods)[0] or lod>=len(offsets):
                raise ValueError("布料 LOD 引用无效")
            row = properties(names,lods,offsets[lod]+49)[0]
            xyz = np.frombuffer(row["Vertices"][1][53:],"<f4").reshape(-1,3)*[.01,-.01,.01]
            normals = np.frombuffer(row["Normals"][1][53:],"<f4").reshape(-1,3)*[1,-1,1]
            triangles = numbers(row["Indices"][1],"<u4").reshape(-1,3)
            raw_maps = row["WeightMaps"][1]
            removed,num = struct.unpack_from("<ii",raw_maps)
            if removed or not len(triangles) or triangles.max()>=len(xyz):
                raise ValueError("布料物理三角面或权重表无效")
            maps,offset = {},8
            for _ in range(num):
                key, = struct.unpack_from("<i",raw_maps,offset)
                entry,offset = properties(names,raw_maps,offset+4)
                values = numbers(entry["Values"][1],"<f4") if "Values" in entry else np.empty(0)
                if len(values):
                    if len(values)!=len(xyz) or not np.isfinite(values).all():
                        raise ValueError("布料顶点权重图无效")
                    maps[key] = values
            if 1 not in maps or maps[1].min()<0:
                raise ValueError("布料缺少有效的 MaxDistance")
            inv = numbers(row["InverseMasses"][1],"<f4")
            self_ids = numbers(row.get("SelfCollisionIndices",(None,bytes(4)))[1],"<u4")
            if len(inv)!=len(xyz) or len(normals)!=len(xyz) or (len(self_ids) and self_ids.max()>=len(xyz)):
                raise ValueError("布料粒子属性与网格不匹配")
            weights = bone_weights(names,row["BoneData"][1],bones,len(xyz))
            clothing.append(ClothAsset(name,collider,config or {},xyz,triangles,maps,weights,inv,self_ids,
                                       normals,render_data,override))
    return clothing


def config_mapping(config, has_colliders):
    """Describe exactly which serialized overrides affect Blender playback."""
    mapped = {}
    for key in config:
        target = {
            "Damping":"按三轴平均值映射到拉伸、压缩、剪切与弯曲阻尼（近似）",
            "LinearDrag":"映射到空气阻力（近似）",
            "BendConstraint":"刚度映射到弯曲弹簧（近似）",
            "ShearConstraint":"刚度映射到剪切弹簧（近似）",
            "VerticalConstraint":"经纬向刚度取平均映射到拉伸与压缩弹簧（近似）",
            "HorizontalConstraint":"经纬向刚度取平均映射到拉伸与压缩弹簧（近似）",
            "LinearInertiaScale":"用固定粒子的中心建立随动平移坐标系，按轴保留惯性（近似）",
            "TetherLimit":"从本衣物固定点重建的网格路径长度倍率（近似）",
            "TetherStiffness":"对超出固定点距离的位移施加回拉的比例（近似）",
            "GravityScale":"Cloth.effector_weights.gravity（场景重力倍率）",
            "SolverFrequency":"按场景帧率换算 Cloth.quality 子步数（近似）",
            "SelfCollisionRadius":"自碰撞上限按身高缩放，再按初始蒙皮面间距限制 Blender 表面厚度（近似）",
            "SelfCollisionStiffness":"参与自碰撞启用判定，刚度数值保留",
        }.get(key)
        if has_colliders and key=="CollisionThickness":
            target = "厘米转米并按角色身高缩放后写入 distance_min（近似）"
        if has_colliders and key=="Friction" and config[key]==0:
            target = "身体碰撞体 cloth_friction = 0"
        mapped[key] = target or "已保存原值，Blender 求解尚未使用"
    return mapped
