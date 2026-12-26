"""Check all non-accessory part definitions against a mounted UE package inventory."""
import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bp_assets.player_parts import INNER_TABLE, LOCATIONS, MAIN_TABLE, read_part, read_part_table, saved_packages


def inventory_path(line):
    path = line.strip().replace("\\", "/").removesuffix(".uasset")
    if "/Content/" in path:
        return "/Game/" + path.split("/Content/", 1)[1]
    return path


def audit(tables, definitions, inventory, output):
    present = {inventory_path(line).casefold() for line in inventory.read_text().splitlines()}
    rows = {}
    for table in (MAIN_TABLE, INNER_TABLE):
        rows.update(read_part_table(tables / (table + ".uasset")))
    packages = {}
    for path in definitions.rglob("*.uasset"):
        if path.stem in packages:
            raise ValueError(f"Duplicate part definition {path.stem}")
        packages[path.stem] = path
    decoded = {}
    missing_meshes = set()
    stats = Counter(rows=len(rows))
    slot_for = {location: slot for slot, location in LOCATIONS.items()}
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("存档款式", "槽位", "体型", "部件", "网格列表", "MeshID", "游戏引用", "检查结果"))
        for key, (location, refs) in rows.items():
            if not refs:
                stats["empty_rows"] += 1
                writer.writerow((key, location, "", "", "", "", "", "本体表未配置任何体型"))
                continue
            for gender, sex in enumerate("MF"):
                for shape in range(6):
                    variant = f"{sex}{shape}00"
                    expected = refs.get(variant) or refs.get(sex + "000")
                    if not expected:
                        continue
                    slot = slot_for[location]
                    appearance = {"gender": gender, "body_type": 1 + gender * 6 + shape,
                                  slot: {"parts_name": key}}
                    cp = saved_packages(rows, appearance, [slot])[slot]
                    if cp != expected:
                        raise ValueError(f"{key} / {variant}: {cp} != {expected}")
                    stats["body_selections"] += 1
                    if cp not in packages:
                        stats["missing_definitions"] += 1
                        writer.writerow((key, location, variant, cp, "", "", "", "缺少部件定义"))
                        continue
                    if cp not in decoded:
                        decoded[cp] = read_part(packages[cp])
                    part = decoded[cp]
                    if not part.meshes:
                        writer.writerow((key, location, variant, cp, "", "", "", "部件未配置可见网格"))
                    for group, paths in (("MeshList", part.meshes), ("MeshMirrorList", part.mirrored)):
                        for index, ref in enumerate(paths):
                            if ref is None:
                                result = "本体指定空网格"
                            elif ref.split(".", 1)[0].casefold() in present:
                                result = "包索引命中"
                            else:
                                result = "包索引缺少此网格"
                                missing_meshes.add(ref)
                            writer.writerow((key, location, variant, cp, group, index, ref, result))
    all_meshes = {r for part in decoded.values() for r in (*part.meshes, *part.mirrored) if r}
    stats.update(definitions=len(decoded), mesh_refs=len(all_meshes), missing_meshes=len(missing_meshes))
    return dict(stats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tables", type=Path, help="folder containing the two raw game tables")
    parser.add_argument("definitions", type=Path, help="tree containing the extracted CP packages")
    parser.add_argument("inventory", type=Path, help="one mounted game asset path per line")
    parser.add_argument("output", type=Path, help="CSV file to write")
    print(audit(**vars(parser.parse_args())))
