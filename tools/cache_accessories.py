"""Fill missing accessory geometry in the normal Studio cache, without editing a save."""
from pathlib import Path
import csv
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bp_fitting.accessory_fit import mount
from character import export_mesh_package, resource_tools
from bp_assets.part_presets import extract
from bp_assets.paths import mesh_file, unique_asset
from bp_assets.player_parts import ACCESSORY_TABLE, read_part_table, read_part
from bp_character.static_mesh import accessory_package, metadata, convert


def populate(catalog):
    exe, cache, pak, _ = resource_tools()
    if not Path(exe).is_file() or not pak.is_dir():
        raise FileNotFoundError("Check Studio's UModel and game paths")
    db = read_part_table(unique_asset(cache/"body-shape", ACCESSORY_TABLE+".uasset"))
    with catalog.open(encoding="utf-8-sig") as stream:
        rows = [r for r in csv.DictReader(stream) if r["部件"]]
    if {r["存档款式"] for r in rows} != {k for k, (_, refs) in db.items() if refs}:
        raise ValueError("Catalog does not match the installed game")
    folder = cache/"static-packages"
    folder.mkdir(exist_ok=True)
    outlines = set()
    failures = []
    rows.sort(key=lambda row: (row["存档款式"] != "acc_hdt_ext_000_000", row["类型"] != "骨骼"))
    print("Studio cache", cache.name, flush=True)
    for i, row in enumerate(rows, 1):
        key, cp, name = (row[field] for field in ("存档款式", "部件", "网格"))
        try:
            location, refs = db[key]
            if cp not in refs.values() or not location.startswith("Accessory"):
                raise ValueError("Part table mismatch")
            part = extract([cp], cache/"part-presets", exe, pak).get(cp)
            if not part:
                raise FileNotFoundError("Part unavailable")
            options = read_part(part, accessory=True).meshes
            ref = next((m for m in options if m and m.rsplit("/",1)[-1].split(".")[-1] == name), None)
            if not ref:
                raise ValueError("Mesh reference mismatch")
            mount(cp, location, {"gender":int("F000" in refs)}, cache, exe, pak)
            asset = accessory_package(folder, name, exe, pak)
            if not asset:
                raise FileNotFoundError("Mesh unavailable")
            info = metadata(asset)
            if info is None:
                path = cache/(ref.split(".")[0].lstrip("/")+".gltf")
                if not path.is_file():
                    export_mesh_package(exe, cache, pak, ref.split(".")[0])
                if not path.is_file() and not mesh_file(name, required=False):
                    raise FileNotFoundError("Missing skinned glTF")
            else:
                outlines.update((package, material) for package, material in info[0]
                                if material.lower().startswith("m_ch_outline_"))
                dest = folder/(name+"-uv-v2-sections.glb")
                if not dest.is_file() or dest.stat().st_mtime_ns < asset.stat().st_mtime_ns:
                    if not convert(asset, dest, info):
                        raise ValueError("Static conversion failed")
        except (OSError, ValueError, KeyError, IndexError) as error:
            print("FAILED", key, type(error).__name__, flush=True)
            failures.append(key)
            if i == 3 and len(failures)==3:
                break
        if i in (1, 3, len(rows)) or i % 10 == 0:
            print(f"{i}/{len(rows)}  failed={len(failures)}", flush=True)
    for package, material in sorted(outlines):
        for ref in (package, material):
            if unique_asset(cache, material+".props.txt"):
                break
            export_mesh_package(exe, cache, pak, ref)
        if not unique_asset(cache, material+".props.txt"):
            print("Missing outline material", material, flush=True)
            failures.append(material)
    return failures


if __name__ == "__main__":
    sys.exit(bool(populate(Path(sys.argv[1]))))
