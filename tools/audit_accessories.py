"""Read-only audit of an accessory catalog against the local DB, blueprint and available meshes."""
import argparse
from collections import Counter
import csv
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory

import numpy as np

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bp_fitting.accessory_fit import ANCHORS, U, mount
from bp_character.face_surface import load
from bp_garments.garment_asset import package_exports
from bp_garments.garment_bones import bone_name, chain_settings, node_profiles
from bp_garments.kimono_sleeves import accessory_capsule_fit
from bp_assets.part_presets import fname, names_from_header
from bp_assets.paths import CACHE, PAK_DIR, mesh_file, unique_asset
from bp_assets.player_parts import ACCESSORY_TABLE, accessory_packages, name_at, properties, read_part_table, read_part
from bp_character.static_mesh import convert


def skeleton(path):
    """Reconstruct just the glTF inverse bind stream from a cooked reference skeleton."""
    names = names_from_header(path.read_bytes())
    data = path.with_suffix(".uexp").read_bytes()
    start = data.index(fname(names, "Root_J") + struct.pack("<i", -1))
    count, = struct.unpack_from("<i", data, start-4)
    if not 0 < count <= 4096 or count != struct.unpack_from("<i", data, start+12*count)[0]:
        raise ValueError("Invalid reference skeleton")
    nodes, frames = [], []
    for i in range(count):
        name = name_at(names, data, start+12*i)
        parent, = struct.unpack_from("<i", data, start+12*i+8)
        if not -1 <= parent < i:
            raise ValueError("Invalid bone parent")
        x,y,z,w,tx,ty,tz,sx,sy,sz = struct.unpack_from("<10f", data, start+12*count+4+40*i)
        m = np.eye(4)
        m[:3,:3] = np.array([[1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
                             [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
                             [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)]]) @ np.diag([sx,sy,sz])
        m[:3,3] = np.array([tx,ty,tz])*.01
        if parent >= 0:
            m = frames[parent] @ m
            nodes[parent].setdefault("children", []).append(i)
        frames.append(m)
        nodes.append({"name":name})
    doc = dict(nodes=nodes, skins=[dict(joints=list(range(count)), inverseBindMatrices=0)],
               bufferViews=[{}], accessors=[dict(bufferView=0, type="MAT4", count=count, componentType=5126)])
    return doc, np.linalg.inv(U @ np.array(frames) @ U).transpose(0,2,1).astype("<f4").tobytes()


def blueprint_limits(asset):
    header = asset.read_bytes()
    names = names_from_header(header)
    result = {}
    for _, obj, payload in package_exports(header, names, asset.with_suffix(".uexp").read_bytes()).values():
        if obj.startswith("Default__"):
            for node, (_, data) in properties(names, payload)[0].items():
                if node.startswith("AnimGraphNode_KawaiiPhysics"):
                    row = properties(names, data)[0]
                    if row["bAlphaBoolEnabled"][1][0] and struct.unpack("<f",row["Alpha"][1])[0]:
                        result[bone_name(names, row["RootBone"][1])] = tuple(
                            struct.unpack_from("<i", row[k][1])[0] for k in ("PlanarLimits", "CapsuleLimits"))
    return result


def measure(asset, doc, binary, roots, limits):
    profiles, pos = node_profiles(asset, doc, binary, accessory=True)
    if set(roots) != set(profiles):
        raise ValueError("骨链根不匹配")
    nodes = {n["name"]: n for n in doc["nodes"] if "name" in n}
    samples, gaps = [], []
    for root, cfg in profiles.items():
        bones = [root]
        while True:
            children = [doc["nodes"][i]["name"] for i in nodes[bones[-1]].get("children", [])]
            children = [n for n in children if n in pos and n not in cfg["excluded"]]
            if not children:
                break
            if len(children) != 1 or children[0] in bones:
                raise ValueError("分叉或循环骨链")
            bones.extend(children)
        if len(bones) == 1 and not cfg["dummy"]:
            raise ValueError("缺少末端")
        if limits[root] != (len(cfg["planes"]), sum(a != b for _,a,b,_ in cfg["colliders"])):
            raise ValueError("碰撞驱动骨不匹配")
        widths = [(cfg | p)["Radius"]*.01 for p in chain_settings(cfg, bones, pos)]
        joints = [(pos[n], widths[max(0,i-1)]) for i,n in enumerate(bones)]
        if cfg["dummy"]:
            direction = np.array(cfg["dummy_direction"][bones[-1]])
            joints.append((pos[bones[-1]]+direction/np.linalg.norm(direction)*cfg["dummy"], widths[-1]))
        for driver, start, end, radius in cfg["colliders"]:
            if start == end:
                continue
            a, b = pos[driver]+start, pos[driver]+end
            key = (driver, tuple(np.round(np.r_[a,b,radius], 5)))
            samples.append((key,a,b,radius,joints))
            # Independently check the finite cylinder and its caps.
            length = np.linalg.norm(b-a)
            unit = (b-a)/length
            for p, width in joints:
                t = (p-a) @ unit
                distance = np.linalg.norm(p-a if t < 0 else p-b) if t < 0 or t > length else np.linalg.norm(np.cross(unit,p-a))
                gaps.append((key, distance-width, radius))
    if not gaps:
        return {}
    fits = accessory_capsule_fit(samples)
    after = min(d-fits.get(k,r) for k,d,r in gaps)
    if after < -1e-7:
        raise ValueError("调整后仍重叠")
    return {"骨点数":len(gaps), "原重叠数":sum(d < r for _,d,r in gaps),
            "原间距mm":round(1000*min(d-r for _,d,r in gaps),3), "调整后间距mm":round(1000*after,3),
            "调整胶囊数":len(fits)}


def audit(catalog, output, samples):
    db = read_part_table(unique_asset(CACHE/"body-shape", ACCESSORY_TABLE+".uasset"))
    asset = unique_asset(CACHE/"garment-physics","AB_AccessoryAnimBlueprint.uasset")
    limits = blueprint_limits(asset)
    with catalog.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if len(rows) != len(db) or {r["存档款式"] for r in rows} != set(db):
        raise ValueError("目录与当前游戏版本不符")
    sources = {p.stem:p for p in samples.rglob("*_CH_C000_acc_*.uasset")
               if p.parent.name == "Model"} if samples else {}
    counts = Counter()
    with TemporaryDirectory() as tmp:
        for row in rows:
            key, mesh, cp = row["存档款式"], row["网格"], row["部件"]
            location, refs = db[key]
            if not refs and not cp:
                row["复核"] = "原表空项"
                continue
            try:
                if location != row["游戏槽位"] or ANCHORS[location] != row["挂点"]:
                    raise ValueError("槽位或挂点不符")
                part = unique_asset(CACHE/"part-presets", cp+".uasset")
                if part and mesh not in {Path(m.split(".")[0]).name for m in read_part(part, accessory=True).meshes}:
                    raise ValueError("部件网格不符")
                variants = 0
                for sex in (0,1):
                    for body in range(1,7):
                        app = dict(gender=sex, body_type=body, accessory1={"parts_name":key})
                        packages, _ = accessory_packages(db, app, ["accessory1"])
                        if not packages:
                            if any(v.startswith("MF"[sex]) for v in refs):
                                raise ValueError("意外缺失体型")
                            continue
                        if packages["accessory1"] != cp:
                            raise ValueError("部件不符")
                        if part:
                            anchor, offset, info = mount(cp, location, app, CACHE, Path(tmp)/"offline", PAK_DIR)
                            if (anchor != row["挂点"] or (info["offset"] or "") != row["偏移表"]
                                    or not np.isfinite(offset).all() or abs(np.linalg.det(offset)) < 1e-8):
                                raise ValueError("挂点偏移不符")
                        variants += 1
                row["适用体型数"] = variants
                row["挂点偏移实读"] = "是" if part else "未缓存"
                counts["variants"] += variants
                roots = row["骨链根"].split(",") if row["骨链根"] else []
                # A few static objects have SK_ package names. Use the catalog's cooked type.
                if bool(roots) != (row["类型"] == "骨骼") or sum(limits[n][0] for n in roots) != int(row["平面数"]):
                    raise ValueError("物理蓝图不符")
                row["胶囊引用数"] = sum(limits[n][1] for n in roots)
                row["复核"] = "目录与蓝图" if roots else "目录"
                path = sources.get(mesh)
                if roots:
                    cached = mesh_file(mesh, required=False)
                    if cached or path:
                        doc, binary = load(mesh) if cached else skeleton(path)
                        row.update(measure(asset, doc, binary, roots, limits))
                        row["复核"] = "缓存骨链" if cached else "样本骨链"
                else:
                    cached = unique_asset(CACHE/"static-packages", mesh+".uasset")
                    if cached or path:
                        if not convert(cached or path, Path(tmp)/"check.glb"):
                            raise ValueError("静态网格转换失败")
                        row["复核"] = "缓存静态网格" if cached else "样本静态网格"
            except (KeyError, ValueError, OSError, struct.error, IndexError, TypeError) as exc:
                row["复核"] = f"异常 {exc}"
                counts["errors"] += 1
    counts.update(r["复核"] for r in rows)
    with output.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        writer.writerows(rows)
    print(counts)
    return counts["errors"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--samples", type=Path)
    args = parser.parse_args()
    sys.exit(bool(audit(args.catalog, args.output, args.samples)))
