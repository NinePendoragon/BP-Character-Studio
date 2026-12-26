"""Resolve saved parts through the cooked character tables and their mesh lists."""
import re
import struct
from dataclasses import dataclass
from bp_character.body_shape import import_name
from bp_assets.part_presets import extract, names_from_header, numbered_name
from bp_assets.paths import mesh_refs, warn

COSTUME = {"upper", "lower", "gloves", "shoes", "hat", "underwear", "underwear_upper"}
ACCESSORY_TABLE = "DT_CharaPartsAccessoryDB"
ACCESSORY_SLOTS = tuple(f"accessory{i}" for i in range(1, 10))
# HairType follows client slot order, independently of Blender import order.
_HAIR_SOURCES = ("body", "face", "gloves", "hat", "lower", "upper", "shoes",
                 "eye", "mouth", "brow", "nose", "line", "beard", "head_back",
                 "underwear", "underwear_upper", *ACCESSORY_SLOTS)
SECONDARY_BONE_SLOTS = COSTUME | {"hair", *ACCESSORY_SLOTS}
# Import order is resolved from the actual torso mesh, see torso_slot.
LOCATIONS = {
    "upper": "Upper", "lower": "Lower", "gloves": "Gloves", "shoes": "Shoes",
    "body": "Body", "face": "Face", "line": "Line", "eye": "Eye", "nose": "Nose",
    "mouth": "Mouth", "brow": "Brow", "hair": "Hair", "hat": "Hat",
    "underwear": "Underwear", "underwear_upper": "UnderwearUpper", "beard": "Beard",
    "head_back": "BackOfHead",
}
MAIN_TABLE = "DT_CharaPartsDB"
INNER_TABLE = "DT_CharaPartsUnderwearDB"


def name_at(names, data, pos):
    return numbered_name(names, *struct.unpack_from("<ii", data, pos))


def properties(names, data, pos=0):
    """Read a cooked UE4 tagged struct up to its None terminator."""
    result = {}
    while True:
        field = name_at(names, data, pos)
        pos += 8
        if field == "None":
            return result, pos
        kind = name_at(names, data, pos)
        size, index = struct.unpack_from("<ii", data, pos + 8)
        pos += 16
        # UE serializes a BoolProperty value in the tag, with a zero-size payload.
        bool_value = data[pos:pos + 1] if kind == "BoolProperty" else None
        extra = {"BoolProperty": 1, "ByteProperty": 8, "EnumProperty": 8,
                 "StructProperty": 24, "ArrayProperty": 8, "SetProperty": 8,
                 "MapProperty": 16}.get(kind, 0)
        pos += extra
        pos += 1 + (16 if data[pos] else 0)
        if size < 0 or pos + size > len(data) or index:
            raise ValueError(f"Invalid cooked property {field}")
        result[field] = kind, bool_value if kind == "BoolProperty" else data[pos:pos + size]
        pos += size


def read_part_table(table):
    header = table.read_bytes()
    names = names_from_header(header)
    data = table.with_suffix(".uexp").read_bytes()
    _, pos = properties(names, data)
    guid, count = struct.unpack_from("<ii", data, pos)
    if guid or not 0 <= count <= len(data) // 16:
        raise ValueError(f"Unsupported character table {table.stem}")
    pos += 8
    rows = {}
    for _ in range(count):
        key = name_at(names, data, pos)
        fields, pos = properties(names, data, pos + 8)
        location = name_at(names, fields["PartsLocation"][1], 0).split("::")[-1]
        refs = {}
        for field, (kind, value) in fields.items():
            if kind == "ObjectProperty":
                ref, = struct.unpack("<i", value)
                if ref:
                    refs[field] = import_name(header, names, ref)
        if key in rows:
            raise ValueError(f"Duplicate row {key} in {table.stem}")
        rows[key] = location, refs
    return rows


def body_variant(appearance):
    sex = ("M", "F")[appearance["gender"]]
    body = appearance.get("body_type")
    return f"{sex}{(body - 1) % 6}00" if isinstance(body, int) and 1 <= body <= 12 else sex + "000"


def saved_packages(rows, appearance, slots, *, locations=LOCATIONS):
    variant = body_variant(appearance)
    base = variant[0] + "000"
    packages = {}
    for slot in slots:
        key = (appearance.get(slot) or {}).get("parts_name")
        if slot == "head_back" and not key:
            key = "bhd_000"
        if not key or key == "None":
            continue
        if slot == "underwear" and key.startswith("udw_") and key not in rows:
            key = "udp_" + key[4:]
        location, refs = rows.get(key, (None, {}))
        expected = locations[slot]
        if location != expected and not (slot == "underwear" and location == "UnderwearUpper"):
            raise ValueError(f"{slot}={key} 在游戏部件表中没有对应槽位")
        package = refs.get(variant) or refs.get(base)
        if not package:
            raise ValueError(f"{slot}={key} 在游戏部件表中没有 {variant} 或 {base} 的资源")
        packages[slot] = package
    return packages


def accessory_packages(rows, appearance, slots):
    """The DB, not a CP or mesh filename, determines the socket family."""
    locations = {}
    variant = body_variant(appearance)
    for slot in slots:
        key = appearance[slot]["parts_name"]
        location, refs = rows.get(key, ("", {}))
        if not location.startswith("Accessory") or not refs:
            warn(f"{slot}={key} 在配饰表中没有可用资源，已跳过")
            continue
        if not (refs.get(variant) or refs.get(variant[0] + "000")):
            warn(f"{slot}={key} 在配饰表中没有适用于 {variant} 的资源，已跳过")
            continue
        locations[slot] = location
    packages = saved_packages(rows, appearance, locations, locations=locations)
    return packages, locations


def mesh_list(names, data, *, accessory=False):
    count, = struct.unpack_from("<i", data)
    pos = 4
    if not 0 <= count <= (len(data) - pos) // 12:
        raise ValueError("Invalid mesh list size")
    refs = []
    for _ in range(count):
        path = name_at(names, data, pos)
        subpath_size, = struct.unpack_from("<i", data, pos + 8)
        pos += 12
        if subpath_size:
            raise ValueError(f"Unsupported mesh subobject in {path}")
        if path == "None":
            refs.append(None)
            continue
        package, sep, obj = path.partition(".")
        if not package.startswith("/Game/") or not sep or not obj.startswith(("SK_", "SM_") if accessory else "SK_"):
            raise ValueError(f"Invalid mesh reference {path}")
        refs.append(package if obj == package.rsplit("/", 1)[-1] else path)
    if pos != len(data):
        raise ValueError("Unexpected data after mesh list")
    return tuple(refs)


@dataclass
class Part:
    meshes: tuple
    mirrored: tuple
    default: int
    hair_type: int
    inner_type: int
    coordinates: list
    uses_socks: bool = False
    covers_lower: bool = False
    occupied: frozenset = frozenset()


def sub_locations(names, fields):
    kind, data = fields.get("SubLocation", (None, None))
    if kind != "StructProperty":
        return set()
    flags, _ = properties(names, data)
    return {k for k, value in flags.items() if value == ("BoolProperty", b"\x01")}


def uses_stocking_foot(package, fields):
    # Both winter tights end at the ankle even though the CP omits the
    # flag. The matching boots normally conceal the entire foot.
    return (fields.get("bIsUsingSocksMaterial") == ("BoolProperty", b"\x01")
            or package in {"CP_CH_F000_bdl_wnt_001_02", "CP_CH_F000_bdl_wnt_001_05"})


def read_part(asset, *, accessory=False):
    header = asset.read_bytes()
    names = names_from_header(header)
    fields, _ = properties(names, asset.with_suffix(".uexp").read_bytes())
    def integer(field, default):
        return struct.unpack("<i", fields[field][1])[0] if field in fields else default
    def meshes(field):
        return mesh_list(names, fields[field][1], accessory=accessory) if field in fields else ()
    coords = []
    if "CoordinateList" in fields:
        data = fields["CoordinateList"][1]
        count, = struct.unpack_from("<i", data)
        if count:
            # UE's inner StructProperty tag contains a struct name, GUID and GUID flag.
            if name_at(names, data, 12) != "StructProperty" or data[52] or count < 0:
                raise ValueError(f"Unsupported CoordinateList in {asset.stem}")
            pos = 53
            for _ in range(count):
                row, pos = properties(names, data, pos)
                target = name_at(names, row["TargetLocation"][1], 0).split("::")[-1]
                ref, = struct.unpack("<i", row["TargetParts"][1])
                mesh_id, = struct.unpack("<i", row["MeshID"][1])
                coords.append((target, import_name(header, names, ref) if ref else None, mesh_id))
            if pos != len(data):
                raise ValueError(f"Invalid CoordinateList in {asset.stem}")
    occupied = frozenset(sub_locations(names, fields))
    return Part(meshes("MeshList"), meshes("MeshMirrorList"), integer("DefaultMeshID", 0),
                integer("HairType", -1), integer("UnderwearType", -1), coords,
                uses_stocking_foot(asset.stem, fields),
                "Lower" in occupied, occupied)


def stocking_sides(equipped, socks):
    upper, lower = equipped.get("upper"), equipped.get("lower")
    if upper and upper.covers_lower:
        lower = None
    native = any(p and p.uses_socks for p in (lower, upper))
    socks = socks or {}
    return {side for side in ("sockL", "sockR")
            if (bool(socks[side].get("parts_name")) if side in socks else native)}


def stocking_mesh(options, equipped, socks=None):
    """Choose only verified sock-foot variants of an otherwise bare foot."""
    if not stocking_sides(equipped, socks):
        return None
    if len(options) != 2 or not all(options):
        return None
    base, sock = options
    if base.endswith("_sho_naked") and sock == base.removesuffix("naked") + "socks":
        return 1
    if base.endswith("SK_CH_F000_sho_mnq") and sock == base + "_socks":
        return 1
    # Both heels use the same shoe shell. The A variant has the sock toe
    # topology and UVs, whereas the default has individual bare toes.
    if re.search(r"_sho_mdn_001_0[25]_hl_$", base) and sock == base + "A":
        return 1
    # Open shoes have separate bare and stocking toe geometry. Only
    # switch known pairs, since an arbitrary _A may be a different outfit.
    if (re.search(r"SK_CH_F000_sho_(?:spf_002_0[36]|jpn_003_0[1-6]|jul_001_0[1-6])$", base)
            and sock == base + "_A"):
        return 1
    return None


def outfit_mesh(slot, part, equipped, locations, mirrored, socks=None, *, bare_foot=None):
    options = part.mirrored if mirrored and part.mirrored else part.meshes
    if not options:
        return None
    index = part.default
    for location, target, mesh_id in part.coordinates:
        # The naked shoe has two null targets for Upper/Lower. A missing
        # equipment key alone must never select socks on bare feet.
        if (slot == "shoes" and target is None and location in ("Upper", "Lower")
                and options[0] and options[0].endswith(("_sho_naked", "SK_CH_F000_sho_mnq"))):
            continue
        # A null Upper reference in a hat preset does not identify an
        # equipped coat. Do not match it just because the save omits Upper.
        if slot == "hat" and target is None:
            continue
        if locations.get(location) == target:
            if not 0 <= mesh_id < len(options):
                warn(f"{slot} 与 {location} 的搭配规则指定 MeshID={mesh_id}，列表中没有此项，已跳过该部件")
                return None
            index = mesh_id
            break
    else:
        if slot == "shoes" and index == 0:
            sock = stocking_mesh(options, equipped, socks)
            if sock is not None:
                index = sock
                if bare_foot is not None and socks:
                    worn = stocking_sides(equipped, socks)
                    if len(worn) == 1:
                        bare_foot["R" if "sockL" in worn else "L"] = options[0].split(".")[0]
    if len(options) > 1:
        if slot == "hair":
            # The last non-negative override wins, even if it is zero.
            # Zero leaves the coordinate/default selection in effect.
            override = next((equipped[key].hair_type for key in reversed(_HAIR_SOURCES)
                             if key in equipped and equipped[key].hair_type >= 0), 0)
            if override >= len(options):
                override = part.default
            index = override or index
        elif slot in {"underwear", "underwear_upper"}:
            index = max([index] + [p.inner_type for p in equipped.values()])
    if not 0 <= index < len(options):
        raise ValueError(f"{slot} 选择 MeshID={index}，部件只提供 {len(options)} 项网格")
    return options[index]


def head_coverage(equipped, slot_locations, locations):
    """Resolve hoods before hats. A hidden hat cannot suppress hair or change its mesh."""
    hidden = {}
    for owner in ("upper", "hat"):
        part = equipped.get(owner)
        if not part or owner in hidden:
            continue
        if outfit_mesh(owner, part, equipped, locations, False) is None:
            if owner == "hat" and any(loc == "Upper" and target and target == locations.get(loc)
                                      for loc, target, _ in part.coordinates):
                hidden[owner] = "upper"
            continue
        for slot in equipped:
            location = slot_locations[slot]
            if slot == owner or location not in part.occupied:
                continue
            if slot in ("hat", "hair", "head_back") or location.startswith("AccessoryHead"):
                hidden.setdefault(slot, owner)
    return hidden


def _split_upper(appearance):
    return (appearance.get("gender") == 1
            and (appearance.get("upper") or {}).get("parts_name") in ("bdu_naked", "bdu_aaa_naked"))


def base_layers(appearance, rows):
    """The base arms and legs need separate torso and hip meshes from the inner set."""
    if not _split_upper(appearance):
        return appearance
    variant = body_variant(appearance)
    empty = (None, "", "None")

    def available(key, slot):
        location, refs = rows.get(key, (None, {}))
        return location == slot and (refs.get(variant) or refs.get("F000"))

    def paired(source, prefix, slot):
        # Only carry dye and material choices across a matched pair.
        pair = re.sub(r"^ud[upw]_", prefix, source.get("parts_name") or "")
        if available(pair, slot):
            return dict(source, parts_name=pair)
        default = prefix + "cmn_000_00"
        if available(default, slot):
            return {"parts_name": default}

    lower = appearance.get("underwear") or {}
    upper = appearance.get("underwear_upper") or {}
    changes = {}
    # Older saves can store an upper piece in the single underwear field.
    if rows.get(lower.get("parts_name"), (None,))[0] == "UnderwearUpper":
        if upper.get("parts_name") in empty:
            upper = changes["underwear_upper"] = lower
        lower = changes["underwear"] = {}
    if upper.get("parts_name") in empty:
        if top := paired(lower, "udu_", "UnderwearUpper"):
            changes["underwear_upper"] = top

    # The leg mesh stops at the hip opening. Even the default briefs
    # supply skin there. Never add a second layer under an equipped bottom.
    bottom = (appearance.get("lower") or {}).get("parts_name")
    if bottom in (*empty, "bdl_naked", "bdl_aaa_naked"):
        if lower.get("parts_name") in empty:
            if inner := paired(upper, "udp_", "Underwear"):
                changes["underwear"] = inner
        if bottom in empty and available("bdl_naked", "Lower"):
            changes["lower"] = {"parts_name": "bdl_naked"}
    return dict(appearance, **changes) if changes else appearance


def torso_slot(parts):
    if "underwear_upper" in parts and parts.get("upper", "").endswith("_bdu_naked"):
        return "underwear_upper"
    return "upper"


def resolve_parts(appearance, cache, exe, pak, *, accessory_locations=None, part_sources=None,
                  inferred=None, bare_foot=None, hidden_head=None):
    tables_folder = cache / "body-shape"
    presets_folder = cache / "part-presets"
    for folder in (tables_folder, presets_folder):
        folder.mkdir(parents=True, exist_ok=True)
    needs_inner = any((appearance.get(s) or {}).get("parts_name") not in (None, "None")
                      for s in ("underwear", "underwear_upper"))
    from bp_fitting.wardrobe_fit import detached_tights
    from bp_wardrobe.catalogue import JOINED_SOCKS
    single = (appearance.get("gender") == 1 and
              sum(part.get("parts_name") in JOINED_SOCKS
                  for part in (appearance.get("studio_socks") or {}).values()) == 1)
    from bp_fitting.npc_costumes import STATION, outfit
    station = outfit(appearance) in STATION
    restore_inner = ((appearance.get("underwear") or {}).get("parts_name") in (None, "", "None")
                     and (station or single or detached_tights(appearance) is not None))
    needs_inner |= _split_upper(appearance) or restore_inner
    required = [MAIN_TABLE, INNER_TABLE] if needs_inner else [MAIN_TABLE]
    selected = [slot for slot in ACCESSORY_SLOTS if accessory_locations is not None
                and (appearance.get(slot) or {}).get("parts_name") not in (None, "", "None")]
    if selected:
        required.append(ACCESSORY_TABLE)
    tables = extract(required, tables_folder, exe, pak)
    if absent := set(required) - tables.keys():
        raise ValueError("缺少角色部件表 " + ", ".join(sorted(absent)))
    rows = read_part_table(tables[MAIN_TABLE])
    if needs_inner:
        rows.update(read_part_table(tables[INNER_TABLE]))
    layers = base_layers(appearance, rows)
    if restore_inner and (layers.get("underwear") or {}).get("parts_name") in (None, "", "None"):
        # A save made in a one-piece may have no lower inner selection.
        # Resolve the game default for this build only, without editing it.
        layers = dict(layers, underwear={"parts_name": "udp_vst_001_01" if station else "udp_cmn_000_00"})
    if inferred is not None and layers is not appearance:
        inferred.update({k: v for k, v in layers.items() if v is not appearance.get(k)})
    appearance = layers
    packages = saved_packages(rows, appearance, LOCATIONS)
    slot_locations = dict(LOCATIONS)
    if selected:
        accessories, sockets = accessory_packages(read_part_table(tables[ACCESSORY_TABLE]), appearance, selected)
        packages.update(accessories)
        slot_locations.update(sockets)
    assets = extract(packages.values(), presets_folder, exe, pak)
    if absent := set(packages.values()) - assets.keys():
        raise ValueError("缺少存档引用的游戏部件 " + ", ".join(sorted(absent)))
    if part_sources is not None:
        # Configuration-only mods can change visibility or redirect a part
        # without replacing the mesh. Report the actual selected package.
        for slot, name in packages.items():
            relative = assets[name].relative_to(presets_folder).as_posix().removeprefix("UmodelSaved/")
            if relative.startswith("Game/"):
                part_sources[slot] = relative
    equipped = {slot: read_part(assets[name], accessory=slot in ACCESSORY_SLOTS) for slot, name in packages.items()}
    locations = {slot_locations[slot]: name for slot, name in packages.items()}
    hidden = head_coverage(equipped, slot_locations, locations)
    if hidden_head is not None:
        hidden_head.update(hidden)
    for slot, owner in hidden.items():
        print(f"{packages[owner]} occupies {slot}: skipping {packages[slot]}", flush=True)
        del equipped[slot]
        del packages[slot]
    if hidden:
        locations = {slot_locations[slot]: name for slot, name in packages.items()}
    if selected:
        accessory_locations.update({s: loc for s, loc in sockets.items() if s in packages})
    parts = {}
    for slot, cp in packages.items():
        part = equipped[slot]
        ref = outfit_mesh(slot, part, equipped, locations, slot == "hair" and appearance.get("hair_mirror"),
                          appearance.get("studio_socks"), bare_foot=bare_foot)
        if ref is None:
            print(f"{slot}: {cp} 未指定可见网格", flush=True)
            continue
        name = ref.rsplit("/", 1)[-1].split(".")[-1]
        if name in mesh_refs and mesh_refs[name] != ref:
            raise ValueError(f"同一角色包含不同路径的同名网格：{name}")
        parts[slot] = name
        mesh_refs[name] = ref
        print(f"{slot}: {cp} -> {ref}", flush=True)
    return parts, packages
