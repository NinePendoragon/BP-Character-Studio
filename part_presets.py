"""Read named dye presets from cooked UE4 tagged CharaParts ColorList arrays."""
from paths import asset_index, unique_asset, warn
from pathlib import Path
import re
import struct
import subprocess
import os


def names_from_header(data):
    if data[:4] != bytes.fromhex("c1832a9e") or struct.unpack_from("<i", data, 20)[0] != 0:
        raise ValueError("Unsupported package summary")
    length = struct.unpack_from("<i", data, 28)[0]
    count, pos = struct.unpack_from("<ii", data, 36 + abs(length) * (2 if length < 0 else 1))
    names = []
    for _ in range(count):
        size = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        end = pos + abs(size) * (2 if size < 0 else 1)
        if not size or end + 4 > len(data):
            raise ValueError("Invalid package name")
        names.append(data[pos:end].decode("utf-16-le" if size < 0 else "utf-8").rstrip("\0"))
        pos = end + 4
    return names


def fname(names, key):
    return struct.pack("<ii", names.index(key), 0)


def numbered_name(names, index, number):
    if not 0 <= index < len(names) or number < 0:
        raise ValueError("Invalid UE name reference")
    return names[index] if number == 0 else f"{names[index]}_{number - 1}"


def read_presets(asset):
    names = names_from_header(asset.read_bytes())
    data = asset.with_suffix(".uexp").read_bytes()
    # A struct array has an inner StructProperty tag before its first element.
    if not {"ColorList", "ArrayProperty", "StructProperty", "StrProperty", "Name", "LinearColor"} <= set(names):
        return {}
    prefix = fname(names, "ColorList") + fname(names, "ArrayProperty")
    start = data.find(prefix)
    if start < 0:
        return {}
    size, index = struct.unpack_from("<ii", data, start+16)
    if index or data[start+24:start+33] != fname(names,"StructProperty")+b"\0":
        return {}
    value = data[start+33:start+33+size]
    marker = fname(names, "Name") + fname(names, "StrProperty")
    rows = list(re.finditer(re.escape(marker),value))
    result = {}
    for idx, m in enumerate(rows):
        row = value[m.start():rows[idx+1].start() if idx+1<len(rows) else len(value)]
        size, array_index = struct.unpack_from("<ii",row,16)
        if array_index or size < 5 or len(row)<25+size:
            continue
        length = struct.unpack_from("<i",row,25)[0]
        if length <= 0 or size != length+4:
            continue
        label = row[29:29+length-1].decode("ascii", errors="replace")
        colors = []
        for i in range(1,5):
            field = f"BaseColor{i}"
            if field not in names:
                break
            tag = (fname(names,field) + fname(names,"StructProperty") + struct.pack("<ii",16,0)
                   + fname(names,"LinearColor") + bytes(17))
            offset = row.find(tag)
            if offset < 0:
                break
            colors.append(struct.unpack_from("<3f",row,offset+len(tag)))
        if len(colors)==4 and label not in result:
            result[label] = colors
    return result


def extract(names, folder, exe, pak):
    names = set(names)
    def available(requested):
        result = {}
        for name in requested:
            if name.startswith("/Game/"):
                relative = name.lstrip("/") + ".uasset"
                path = next((p for root in (folder / "UmodelSaved", folder)
                             if (p := root / relative).is_file() and p.with_suffix(".uexp").is_file()), None)
            else:
                path = unique_asset(folder, name + ".uasset", companion=".uexp")
            if path:
                result[name] = path
        return result
    assets = available(names)
    missing = sorted(set(names)-assets.keys())
    if missing and Path(exe).is_file() and pak.is_dir():
        args = [str(exe), "-save", "-game=ue4.27", "-path="+str(pak), "-out="+str(folder)]
        if os.environ.get("BP_CHARACTER_KEY"):
            args.append("-aes="+os.environ["BP_CHARACTER_KEY"])
        for package in missing:
            run = subprocess.run(args+[package], cwd=folder, stdout=subprocess.DEVNULL, check=False)
            if run.returncode:
                print(f"UModel -save failed for {package} (exit {run.returncode})")
        asset_index.cache_clear()
        assets.update(available(missing))
    absent = sorted(set(names)-assets.keys())
    if absent:
        warn("缺少游戏部件或数据表：" + ", ".join(absent))
    return assets

def load_part_presets(parts, cache, exe, pak, packages=None):
    wanted = {slot: "CP_" + mesh.split("_",1)[1] for slot,mesh in parts.items()
              if slot in {"upper","lower","gloves","shoes","underwear","hat"} or slot.startswith("accessory")}
    wanted.update(packages or {})
    folder = cache / "part-presets"
    folder.mkdir(exist_ok=True)

    assets = extract(wanted.values(), folder, exe, pak)
    result = {}
    external = {}
    for slot,name in wanted.items():
        asset = assets.get(name)
        if not asset:
            continue
        try:
            result[slot] = read_presets(asset)
            refs = {Path(n).name for n in names_from_header(asset.read_bytes())
                    if n.startswith("/Game/") and "/ColorList/" in n}
            if len(refs)==1:
                external[slot] = refs.pop()
        except (OSError, ValueError, struct.error) as exc:
            print(f"Cannot read {name} dye presets: {exc}")
    if external:
        assets = extract(external.values(), folder, exe, pak)
        for slot,name in external.items():
            if name in assets:
                try:
                    overrides = read_presets(assets[name])
                    result[slot].update(overrides)
                except (OSError, ValueError, struct.error) as exc:
                    print(f"Cannot read {name} dye presets: {exc}")
    return result

def costume_ranges(cache):
    manager = unique_asset(cache / "part-presets", "BP_CharaCreateColorManager.uasset", companion=".uexp")
    if not manager:
        return []
    names = names_from_header(manager.read_bytes())
    data = manager.with_suffix(".uexp").read_bytes()
    tag = fname(names,"CostumeColorValiationArray") + fname(names,"ArrayProperty")
    start = data.find(tag)
    if start < 0:
        return []
    size, = struct.unpack_from("<i",data,start+16)
    array = data[start+33:start+33+size]
    count, = struct.unpack_from("<i",array)
    columns = []
    for field in ("ValueMin","ValueMax"):
        tag = fname(names,field)+fname(names,"FloatProperty")+struct.pack("<ii",4,0)+bytes(1)
        column = [struct.unpack_from("<f",array,m.end())[0] for m in re.finditer(re.escape(tag),array)]
        if len(column) != count:
            return []
        columns.append(column)
    return list(zip(*columns))
