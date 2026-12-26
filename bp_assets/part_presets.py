"""Read indexed dye presets from cooked UE4 tagged CharaParts ColorList arrays."""
from bp_assets.paths import asset_index, run_umodel, unique_asset, warn
from pathlib import Path
import math
import re
import struct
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


def _asset_fields(asset):
    from bp_assets.player_parts import properties
    header = asset.read_bytes()
    names = names_from_header(header)
    fields, _ = properties(names, asset.with_suffix(".uexp").read_bytes())
    return header, names, fields


def _struct_rows(names, data):
    from bp_assets.player_parts import name_at, properties
    count, = struct.unpack_from("<i", data)
    if count == 0:
        return
    # UE4 inner struct array tag, including GUID and property GUID flag.
    if (count < 0 or len(data) < 53 or name_at(names, data, 12) != "StructProperty"
            or data[52] or struct.unpack_from("<i", data, 20)[0] != len(data) - 53):
        raise ValueError("Invalid color array header")
    pos = 53
    for index in range(count):
        row, pos = properties(names, data, pos)
        yield index, row
    if pos != len(data):
        raise ValueError("Color array size mismatch")


def color_label(index):
    return "Default" if index == 0 else f"Color{index}"


def _palette(names, fields):
    if "ColorList" not in fields:
        return {}
    result = {}
    for index, row in _struct_rows(names, fields["ColorList"][1]):
        if row.get("IsValid") == ("BoolProperty", b"\0"):
            continue
        # A zero-length FString is a valid indexed swatch. Never compact
        # disabled rows, as this would shift every subsequent saved color.
        raw = row.get("Name", ("", bytes(4)))[1]
        count, = struct.unpack_from("<i", raw)
        if len(raw) != 4 + abs(count) * (2 if count < 0 else 1):
            raise ValueError("Invalid color label")
        label = raw[4:].decode("utf-16-le" if count < 0 else "utf-8").rstrip("\0")
        colors = []
        for i in range(1, 5):
            kind, rgb = row.get(f"BaseColor{i}", (None, None))
            if kind != "StructProperty" or len(rgb) != 16:
                break
            colors.append(struct.unpack_from("<3f", rgb))
        if len(colors) == 4 and all(math.isfinite(x) for color in colors for x in color):
            result.setdefault(label or color_label(index), colors)
    return result


def read_presets(asset):
    _, names, fields = _asset_fields(asset)
    return _palette(names, fields)


def _variant_ref(names, fields, field, index):
    """Select a soft object by saved material ID, including empty entries."""
    from bp_assets.player_parts import name_at
    if field not in fields or not index:
        return None
    if not isinstance(index, int):
        raise ValueError(f"Invalid {field} index")
    data = fields[field][1]
    count, = struct.unpack_from("<i", data)
    if len(data) != 4 + count * 12:
        raise ValueError(f"Invalid {field}")
    if not 0 <= index < count:
        raise ValueError(f"Missing {field} entry {index}")
    path = name_at(names, data, 4 + 12 * index).split(".", 1)[0]
    if path == "None":
        return None
    if not path.startswith("/Game/Character/") or ".." in path:
        raise ValueError(f"Invalid {field} path")
    return path


def _color_list(header, names, fields, material_id):
    from bp_character.body_shape import import_name
    alternate = _variant_ref(names, fields, "MaterialColorListAsset", material_id)
    if alternate:
        return Path(alternate).name
    if "ColorListAsset" in fields:
        ref, = struct.unpack("<i", fields["ColorListAsset"][1])
        if ref:
            return import_name(header, names, ref)
    return None


def _material_paths(asset):
    from bp_character.body_shape import import_name
    header, names, fields = _asset_fields(asset)
    data = fields["Materials"][1]
    count, = struct.unpack_from("<i", data)
    if len(data) != 4 + count * 4:
        raise ValueError("Invalid material set")
    # Resolve by base material name. Blender can discard empty mesh sections
    # during import, so slot numbers are not stable at this point.
    result = {}
    for ref, in struct.iter_unpack("<i", data[4:]):
        if not ref:
            continue
        name = import_name(header, names, ref)
        key = re.sub(r"_ex\d+$", "", name, flags=re.I)
        if key == name or "_skin_" in key.lower() or "outline" in key.lower():
            continue
        matches = [path for path in names if path.startswith("/Game/Character/Creation/")
                   and path.endswith("/" + name) and ".." not in path]
        if len(matches) != 1:
            raise ValueError(f"Ambiguous material {name}")
        result[key.lower()] = matches[0]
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
            code = run_umodel(args + [package], folder)
            if code:
                print(f"UModel -save failed for {package} (exit {code})")
        asset_index.cache_clear()
        assets.update(available(missing))
    absent = sorted(set(names)-assets.keys())
    if absent:
        warn("缺少游戏部件或数据表：" + ", ".join(absent))
    return assets


def load_part_presets(parts, cache, exe, pak, packages=None, *, appearance=None, material_sets=None):
    wanted = {slot: "CP_" + mesh.split("_",1)[1] for slot,mesh in parts.items()
              if slot in {"upper","lower","gloves","shoes","underwear","hat"} or slot.startswith("accessory")}
    wanted.update(packages or {})
    folder = cache / "part-presets"
    folder.mkdir(exist_ok=True)

    assets = extract(wanted.values(), folder, exe, pak)
    result = {}
    external = {}
    variants = {}
    for slot,name in wanted.items():
        asset = assets.get(name)
        if not asset:
            continue
        try:
            header, names, fields = _asset_fields(asset)
            result[slot] = _palette(names, fields)
            material_id = ((appearance or {}).get(slot) or {}).get("parts_material_id", 0)
            try:
                if material_sets is not None and material_id:
                    path = _variant_ref(names, fields, "MaterialSetList", material_id)
                    if path:
                        variants[slot] = path
                ref = _color_list(header, names, fields, material_id)
            except (ValueError, struct.error) as exc:
                warn(f"{name}：材质编号 {material_id} 无法匹配，使用基础材质配色，{exc}")
                variants.pop(slot, None)
                ref = _color_list(header, names, fields, 0)
            if ref:
                external[slot] = ref
        except (OSError, ValueError, struct.error) as exc:
            warn(f"{name}：无法解析部件配色或材质变体，{exc}")
    if variants:
        sets = extract(variants.values(), folder, exe, pak)
        for slot, path in variants.items():
            if path in sets:
                try:
                    material_sets[slot] = _material_paths(sets[path])
                except (KeyError, OSError, ValueError, struct.error) as exc:
                    warn(f"{path}：无法解析材质组，{exc}")
    if external:
        assets = extract(external.values(), folder, exe, pak)
        for slot,name in external.items():
            if name in assets:
                try:
                    overrides = read_presets(assets[name])
                    result[slot].update(overrides)
                except (OSError, ValueError, struct.error) as exc:
                    warn(f"{name}：无法解析外部配色表，{exc}")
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
    ranges = []
    for _, row in _struct_rows(names, array):
        bounds = []
        for key in ("SaturationMin", "SaturationMax", "ValueMin", "ValueMax"):
            kind, payload = row.get(key, (None, None))
            if kind != "FloatProperty" or len(payload) != 4:
                return []
            bounds.append(struct.unpack("<f", payload)[0])
        s_min, s_max, v_min, v_max = bounds
        if not (0 <= s_min <= s_max <= 1 and 0 <= v_min <= v_max <= 1):
            return []
        ranges.append(tuple(bounds))
    return ranges
