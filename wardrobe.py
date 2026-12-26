"""Local fitting room. Only game-table keys, never arbitrary asset paths, cross the UI boundary."""
import json
import os
import re
import sys
from copy import deepcopy
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__" and sys.path[:1] != [str(HERE)]:
    sys.path.insert(0, str(HERE))
SLOTS = {"Hat": "hat", "Upper": "upper", "Lower": "lower", "Gloves": "gloves",
         "Shoes": "shoes", "Underwear": "underwear", "UnderwearUpper": "underwear_upper",
         "AccessoryHeadTop": "top", "AccessoryHeadMid": "glasses", "AccessoryHeadLow": "facewear",
         "AccessoryHeadEar": "ear", "AccessoryFinger": "ring", "AccessoryBodyBack": "back",
         "AccessoryHipBack": "tail", "Hair": "hair"}
FINGERS = ("Thumb", "Index", "Middle", "Ring", "Pinky")
SIDES = ("L", "R")
ACCESSORIES = ("top", "glasses", "facewear", "earL", "earR", "back", "tail", "ring")
BARE = {"upper": "bdu_naked", "lower": "bdl_naked", "hat": "hat_naked",
        "gloves": "glv_naked", "shoes": "sho_naked"}
DEFAULT = dict(parts_color_id=0, parts_color_s=0, parts_color_v=0, parts_material_id=0)


def item(name, color=0, material=0):
    return dict(DEFAULT, parts_name=name, parts_color_id=color, parts_material_id=material)


ITEM_TABLE = "DecryptedData/BF88559D.json"
ICON_FOLDERS = {1: "Hat", 2: "Upper", 3: "Glove", 4: "Lower", 5: "Shoes", 6: "AccessoryHeadTop",
                7: "AccessoryHeadMid", 8: "AccessoryHeadLow", 9: "AccessoryHeadEar",
                10: "AccessoryFinger", 12: "AccessoryBodyBack", 13: "AccessoryHipBack", 14: "Underwear"}


def pack_candidates(pak, source=None, explicit=None):
    """A save may live under BPO/data/state on a different drive from Paks."""
    if explicit:
        root = Path(explicit)
        yield from (root, root / "pack", root / "data/pack")
        return
    seen = set()
    for start in (source.parent if source else None, pak, HERE, Path(os.getenv("BP_STUDIO_HOME", HERE))):
        if not start:
            continue
        for parent in (start, *start.parents[:4]):
            if parent not in seen:
                seen.add(parent)
                yield parent / "data/pack"
                yield parent / "pack"


def optional_json(path, kind):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, kind):
            return data
    except (ValueError, OSError) as exc:
        if not isinstance(exc, FileNotFoundError):
            print("Wardrobe metadata:", exc, flush=True)
    return kind()


def item_icon(folder, icons, row):
    # Some installations have all of the PNGs but no index. Try the actual
    # item icon in its category, never a path supplied by a save.
    indexed = icons.get("3:" + str(row.get("id")))
    try:
        category = ICON_FOLDERS.get(int(row.get("protector_category")))
    except (ValueError, TypeError, OverflowError):
        category = None
    stem = row.get("icon_name")
    paths = [indexed] if isinstance(indexed, str) else []
    if category and isinstance(stem, str) and re.fullmatch(r"[A-Za-z0-9_]+", stem):
        paths.append(f"UI/Icon/Costume/{category}/{stem}.png")
    for rel in dict.fromkeys(paths):
        path = Path(rel.replace("\\", "/"))
        if path.anchor or ".." in path.parts or path.suffix.lower() != ".png":
            continue
        try:
            target = folder / path
            if target.is_file() and target.resolve().is_relative_to(folder):
                return str(target)
        except (OSError, ValueError, RuntimeError):
            continue
    return ""


def read_items(pack, gender, language):
    raw = optional_json(pack / ITEM_TABLE, list)
    if not raw:
        return []
    names = {}
    for locale in dict.fromkeys((("zh", "ja", "en")[language], "en", "zh", "ja")):
        groups = optional_json(pack / f"{locale}_texts.json", list)
        for group in groups:
            if not isinstance(group, dict) or group.get("name") != "costume_text":
                continue
            if not isinstance(group.get("texts"), list):
                continue
            for entry in group["texts"]:
                if isinstance(entry, dict) and isinstance(entry.get("text"), str) and entry["text"].strip():
                    names.setdefault(str(entry.get("id")), entry["text"].strip())
        if all(str(row.get("name")) in names for row in raw if isinstance(row, dict)):
            break
    try:
        folder = (pack / "item_icons").resolve()
    except (OSError, RuntimeError):
        folder = None
    icons = optional_json(folder / "index.json", dict) if folder else {}
    rows = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        try:
            if int(row["equipable_gender"]) != 2 + gender:
                continue
            key = row["costume_parts_name"]
            if not isinstance(key, str) or not key:
                continue
            dye, mat = int(row.get("costume_parts_color_id", 0)), int(row.get("material_id", 0))
            if not (0 <= dye <= 13 and 0 <= mat <= 255):
                continue
            occupied = row.get("occupies_slots")
            rows.append((key, names.get(str(row.get("name")), ""), item_icon(folder, icons, row) if folder else "",
                         dye, mat, occupied if isinstance(occupied, list) else []))
        except (ValueError, TypeError, KeyError, OverflowError):
            continue  # A malformed record must not discard the rest of the catalogue.
    return rows


def local_items(pak, gender, language, source=None, explicit=None):
    preferred = os.getenv("BP_WARDROBE_PACK")
    if not explicit and preferred:
        saved = read_items(Path(preferred), gender, language)
        if any(row[1] or row[2] for row in saved):
            return saved, preferred
    best, directory, score = [], "", 0
    seen = set()
    for pack in pack_candidates(pak, source, explicit):
        if pack in seen:
            continue
        seen.add(pack)
        if not (pack / ITEM_TABLE).is_file():
            continue
        rows = read_items(pack, gender, language)
        found = sum(bool(row[1]) + bool(row[2]) for row in rows)
        if found > score or (rows and not best and not explicit):
            best, directory, score = rows, str(pack), found
            if found == 2 * len(rows):
                break
    return best, directory


def mod_owners(package, owners):
    """Match the CP, model and the model's own material/texture directory, including heel variants."""
    stem = package.casefold().removeprefix("cp_ch_")
    result = set()
    for path, owner in owners.items():
        if path.endswith("/" + package.casefold()) or "/" + stem + "/" in path or re.search(
                r"/(?:sk|sm)_ch_" + re.escape(stem) + r"(?:_hl_*a?|_flp)?$", path):
            result.add(owner)
    return sorted(result)


def listed_packages(output, prefix):
    """UModel -list prints the complete package path before each export table."""
    packages = set()
    for line in output:
        path = line.strip().decode("utf-8", "replace").replace("\\", "/").casefold()
        if (path.startswith("/game/") and path.endswith(".uasset")
                and path.rsplit("/", 1)[-1].startswith(prefix)):
            packages.add(path[:-7])
    return packages


def missing_meshes(definitions, inventory):
    """A CP can share meshes, use another name, or select them by outfit/shape."""
    prefixes = tuple(prefix for prefix, paths in inventory.items() if paths)
    listed = set().union(*inventory.values())
    unavailable = {}
    for cp, refs in definitions.items():
        packages = {ref.partition(".")[0].casefold() for ref in refs if ref}
        # Only decide for families whose wildcard listing succeeded. A single
        # usable alternative or a custom MOD path keeps the part selectable.
        if not packages or packages & listed:
            continue
        if all(path.rsplit("/", 1)[-1].startswith(prefixes) for path in packages):
            unavailable[cp] = sorted(packages)
    return unavailable


def scan_meshes(exe, pak, rows):
    import struct
    import tempfile
    from paths import run_umodel
    from player_parts import read_part
    from studio_progress import progress

    args = [str(exe), "-game=ue4.27", "-path=" + str(pak)]
    if os.getenv("BP_CHARACTER_KEY"):
        args.append("-aes=" + os.environ["BP_CHARACTER_KEY"])
    wanted = {cp.casefold() for loc, variants in rows.values() if loc in SLOTS for cp in variants.values()}
    with tempfile.TemporaryDirectory(prefix="bp-w-") as work:
        folder = Path(work)
        progress("RoomScan", 0, 3)
        # Read the small CP definitions, not the model payloads. Keep them
        # separate from the export cache so partial scans cannot affect export.
        if run_umodel([*args, "-save", "-out=" + work, "CP_CH_*"], folder):
            return None
        definitions = {}
        for path in folder.rglob("*.uasset"):
            cp = path.stem.casefold()
            if cp not in wanted:
                continue
            if cp in definitions:
                definitions[cp] = ()  # ambiguous package name
                continue
            try:
                part = read_part(path, accessory=True)
                definitions[cp] = part.meshes + part.mirrored
            except (OSError, ValueError, IndexError, KeyError, struct.error):
                definitions[cp] = ()
        if not definitions:
            return None
        inventory = {}
        for step, pattern in enumerate(("SK_CH_", "SM_CH_"), 1):
            progress("RoomScan", step, 3)
            with tempfile.TemporaryFile(dir=work) as output:
                if run_umodel([*args, "-list", pattern + "*"], folder, stdout=output):
                    return None
                output.seek(0)
                packages = listed_packages(output, pattern.casefold())
            if not packages:
                return None
            inventory[pattern.casefold()] = packages
        missing = missing_meshes(definitions, inventory)
        # A partial listing or incompatible UModel must never empty the wardrobe.
        if len(missing) > len(definitions) // 10:
            return None
        progress("RoomScan", 3, 3)
        return missing


def unavailable_parts(exe, cache, pak, rows, packages):
    """CACHE is already scoped to the installed PAKs, patches and active MODs."""
    from paths import MODS
    folder = cache / "wardrobe"
    folder.mkdir(exist_ok=True)
    record = folder / "missing-meshes-v1.json"
    try:
        stamp = Path(exe).stat().st_mtime_ns
        saved = optional_json(record, dict)
        missing = saved.get("missing") if saved.get("tool") == stamp else None
        if not isinstance(missing, dict) or not all(
                isinstance(v, list) and v and all(isinstance(s, str) and s.startswith("/game/") for s in v)
                for v in missing.values()):
            missing = scan_meshes(exe, pak, rows)
            if missing is None:
                print("Wardrobe: incomplete mesh inventory, keeping all parts", flush=True)
                return {}
            temporary = record.with_suffix(f".{os.getpid()}.tmp")
            temporary.write_text(json.dumps(dict(tool=stamp, missing=missing)), encoding="utf-8")
            temporary.replace(record)
    except (OSError, ValueError) as exc:
        print("Wardrobe: mesh inventory unavailable:", exc, flush=True)
        return {}
    result = {}
    for key, cp in packages.items():
        refs = missing.get(cp.casefold())
        if not refs:
            continue
        if any(ref.lstrip("/") in MODS.owners or (cache / (ref.lstrip("/") + ".gltf")).is_file()
               for ref in refs):
            continue
        result[key] = cp
    return result


def sock_sources(exe, cache, pak, sex):
    """Index small material headers once per pak fingerprint. Mesh validation follows on selection."""
    from paths import run_umodel, asset_index
    folder = cache / "wardrobe"
    folder.mkdir(exist_ok=True)
    record = folder / (sex + "-socks.json")
    if record.is_file():
        try:
            return set(json.loads(record.read_text()))
        except (ValueError, TypeError, OSError):
            pass
    args = [str(exe), "-save", "-game=ue4.27", "-path="+str(pak), "-out="+str(folder)]
    if os.getenv("BP_CHARACTER_KEY"):
        args.append("-aes=" + os.environ["BP_CHARACTER_KEY"])
    code = run_umodel(args + [f"M_CH_{sex}000_bdl_*"], folder)
    asset_index.cache_clear()
    keys = {p.parent.parent.name.casefold() for p in folder.rglob(f"M_CH_{sex}000_bdl_*_socks.uasset")}
    if not code and keys:
        temporary = record.with_suffix(f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps(sorted(keys)))
        temporary.replace(record)
    return keys


# Catalogue badges for original tights. Actual cuts use mesh geometry.
JOINED_SOCKS = {
    "bdl_drs_004_03", "bdl_drs_004_06", "bdl_wnt_001_02", "bdl_wnt_001_05",
    "bdu_spf_002_03", "bdu_spf_002_06", "bdu_mnt_000_00",
    "bdu_drs_002_02", "bdu_drs_002_03", "bdu_drs_002_05", "bdu_drs_002_06",
}
NO_SOCK_SURFACE = {"bdl_idd_001_04"}


def sock_kind(slot, key, variant, modified):
    if slot not in ("upper", "lower"):
        return None
    if not modified and variant.startswith("F"):
        if key in NO_SOCK_SURFACE:
            return None
        if key in JOINED_SOCKS:
            return "tights"
    return "separate"


def equipped(a, categories):
    from player_parts import ACCESSORY_SLOTS
    selections = {s: a[s] for s in (*BARE, "underwear", "underwear_upper", "hair") if a.get(s)}
    for slot in ACCESSORY_SLOTS:
        part = a.get(slot) or {}
        category = categories.get(part.get("parts_name"))
        if category == "ear":
            for side in SIDES:
                if part.get("studio_side", side) == side:
                    selections["ear"+side] = part
        elif category in ACCESSORIES:
            selections[category] = part
    selections.update(a.get("studio_socks", {}))
    return selections


def wardrobe_items(packages, categories, metadata, variant, stockings, owners, language):
    """Use only display metadata for aliases. Keep the actual part, material and dye intact."""
    from collections import Counter
    labels = json.loads((HERE / "studio-text.json").read_text(encoding="utf-8-sig"))
    entries, references = {}, {}
    keys = {k.casefold(): k for k in packages}
    for raw, name, icon, dye, mat, occupied in metadata:
        key = raw.casefold()
        if key.startswith("udw_") and key not in keys:
            key = "udp_" + key[4:]
        if key not in keys:
            continue
        key = keys[key]
        ident = key, dye, mat
        old_name, old_icon, _ = entries.get(ident, ("", "", []))
        entries[ident] = (old_name or name, old_icon or icon, occupied)
        cp = packages[key]
        old_name, old_icon = references.get((cp, dye, mat), ("", ""))
        references[cp, dye, mat] = (old_name or name, old_icon or icon)
        if key.startswith("udp_") and not dye and not mat:
            other = keys.get("udu_" + key[4:])
            if other:
                references.setdefault((packages[other], 0, 0), (name, icon))
    for key in sorted(packages):
        entries.setdefault((key, 0, 0), ("", "", []))

    items, attached, counts = [], [], Counter()
    for (key, dye, mat), (name, icon, occupied) in entries.items():
        slot, cp = categories[key], packages[key]
        mods = mod_owners(cp, owners)
        if slot == "hair" and not mods:
            continue
        base_name, base_icon = references.get((cp, dye, mat), ("", ""))
        counts[slot] += 1
        if not name:
            label = "RoomEar" if slot == "ear" else "Room" + slot
            name = base_name or f"{labels[label][language]} {counts[slot]:03d}"
            if key.endswith("_naked") and not mods:
                name = labels["RoomNone"][language]
        garment = dict(key=key, name=name, icon=icon or base_icon, color=dye, material=mat,
                       mod=" / ".join(mods), occupies=occupied)
        if slot == "underwear_upper":
            # Only whole sets are user-selectable. The upper CP is resolved
            # when the torso is visible, including its matching material ID.
            continue
        if slot == "underwear":
            upper = keys.get("udu_" + key[4:])
            if upper:
                garment["mod"] = " / ".join(dict.fromkeys([*mods, *mod_owners(packages[upper], owners)]))
        if slot == "ear":
            items.extend(dict(garment, slot="ear"+side) for side in SIDES)
        else:
            items.append(dict(garment, slot=slot))
        if slot in ("upper", "lower") and cp.casefold().removeprefix("cp_ch_") in stockings and not mat and not dye:
            kind = sock_kind(slot, key, variant, mods)
            if kind:
                attached.append(key)
                badge = "RoomTights" if kind == "tights" else "RoomSuitSock" if slot == "upper" else "RoomSock"
                for side in SIDES:
                    items.append(dict(garment, slot="sock"+side, occupies=[], sourceName=name, badge=badge,
                                      name=labels[badge][language] + " · " + name))
    return items, attached


def catalogue(a, language=0, source=None, explicit=None):
    import character
    import player_parts as p
    import save_colors
    from part_presets import extract
    from paths import MODS
    from wardrobe_fit import extend_stockings
    exe, cache, pak, _ = character.resource_tools()
    folder = cache / "body-shape"
    folder.mkdir(exist_ok=True)
    tables = extract([p.MAIN_TABLE, p.INNER_TABLE, p.ACCESSORY_TABLE], folder, exe, pak)
    rows = {}
    if missing := {p.MAIN_TABLE, p.INNER_TABLE, p.ACCESSORY_TABLE} - tables.keys():
        raise ValueError("缺少衣橱部件表 " + ", ".join(sorted(missing)))
    for path in tables.values():
        rows.update(p.read_part_table(path))
    variant = p.body_variant(a)
    packages, categories = {}, {}
    for key, (loc, refs) in rows.items():
        cp = refs.get(variant) or refs.get(variant[0]+"000")
        if loc in SLOTS and cp:
            packages[key], categories[key] = cp, SLOTS[loc]
    selected = equipped(a, categories)
    metadata, pack = local_items(pak, a["gender"], language, source, explicit)
    stockings = sock_sources(exe, cache, pak, variant[0])
    (cache / "part-presets").mkdir(exist_ok=True)
    save_colors.load_game_palette(cache, exe, pak)
    def srgb(c):
        return round(255 * max(0., min(1., 12.92*c if c <= .0031308 else 1.055*c**(1/2.4)-.055)))
    swatches = ["#%02X%02X%02X" % tuple(map(srgb, rgb)) for rgb in save_colors.PALETTE["costume"].values()]
    items, attached = wardrobe_items(packages, categories, metadata, variant, stockings, MODS.owners, language)
    unavailable = unavailable_parts(exe, cache, pak, rows, packages)
    if unavailable:
        print("Wardrobe: missing mesh packages:", ", ".join(sorted(unavailable.values())), flush=True)
        items = [entry for entry in items if entry["key"] not in unavailable]
        attached = [key for key in attached if key not in unavailable]
    return dict(items=items, unavailable=unavailable, pack=pack, hasNames=any(row[1] for row in metadata),
                hasIcons=any(row["icon"] for row in items), current=selected, palette=swatches, variant=variant,
                attached=attached, extend=extend_stockings(a),
                unindexed=MODS.unindexed), categories


def compose(original, changes, categories, allowed):
    """Rebuild from the immutable original on every request, including resets."""
    from player_parts import ACCESSORY_SLOTS
    a = deepcopy(original)
    updates = {}
    for slot, spec in changes.items():
        key = spec["parts_name"]
        valid = (slot, key, spec.get("parts_material_id", 0)) in allowed
        if key and not valid:
            raise ValueError(f"{slot}: {key} 不在本机衣橱中")
        if not key and slot not in (*ACCESSORIES, "sockL", "sockR", *BARE):
            raise ValueError("该部位不可留空")
        part = item(key or BARE.get(slot, ""))
        for k, limit in (("parts_color_id", (0, 13)), ("parts_color_s", (-4, 4)),
                         ("parts_color_v", (-4, 4)), ("parts_material_id", (0, 255))):
            val = spec.get(k, 0)
            if type(val) is not int or not limit[0] <= val <= limit[1]:
                raise ValueError(f"{slot}: {k} 超出范围")
            part[k] = val
        if slot == "ring":
            side, finger = spec.get("hand", "R"), spec.get("finger", "Ring")
            if side not in SIDES or finger not in FINGERS:
                raise ValueError("戒指挂点无效")
            part.update(hand=side, finger=finger)
        if spec.get("studio_tint"):
            part["studio_tint"] = True
        if slot in ("sockL", "sockR"):
            a.setdefault("studio_socks", {})[slot] = part
        elif slot in ACCESSORIES:
            updates[slot] = part
        elif slot == "hair":
            a[slot] = dict(a[slot], parts_name=key)
        else:
            a[slot] = part
    from bp_fitting.npc_costumes import ARMS, BOOTS, outfit
    for slot, suits in (("shoes", BOOTS), ("gloves", ARMS)):
        if slot in changes and outfit(a) in suits:
            a[slot]["studio_replace"] = True
    if "underwear" in changes:
        # Discard stale overrides from older split selections. base_layers
        # derives the top from the set only when the outfit needs its torso.
        a.pop("underwear_upper", None)
    if not updates:
        return a
    # Preserve unrelated accessories, including their slot numbers and cloth chains.
    previous = equipped(original, categories)
    if any(k.startswith("ear") for k in updates):
        for side in SIDES:
            slot = "ear"+side
            updates.setdefault(slot, deepcopy(previous.get(slot, item(""))))
            updates[slot]["studio_side"] = side
    reusable = {}
    for slot in ACCESSORY_SLOTS:
        category = categories.get((a.get(slot) or {}).get("parts_name"))
        if category in updates or (category == "ear" and "earL" in updates):
            reusable.setdefault(category, []).append(slot)
            a.pop(slot)
    # Claim the previous locations first. Empty/removed items then free their
    # slots for other accessories even when all nine were originally used.
    pending = []
    for slot in ACCESSORIES:
        part = updates.get(slot)
        if not part or not part["parts_name"]:
            continue
        pool = reusable.get("ear" if slot.startswith("ear") else slot)
        if pool:
            a[pool.pop(0)] = part
        else:
            pending.append(part)
    for part in pending:
        dest = next((k for k in ACCESSORY_SLOTS if (a.get(k) or {}).get("parts_name") in (None, "", "None")), None)
        if not dest:
            raise ValueError("配饰槽位已满，请先移除一件配饰")
        a[dest] = part
    return a


def finger_anchor(part, original):
    side, finger = part["hand"], part["finger"]
    if side not in SIDES or finger not in FINGERS:
        raise ValueError("戒指挂点无效")
    segment = "2" if original.endswith("2_J") else "1"
    return f"{side}_{finger}{segment}_J"


def read_character(source, index, digest):
    if source.suffix.lower() == ".json":
        from save_input import character_records
        rows = character_records(source, digest)
        if not 1 <= index <= len(rows):
            raise ValueError("请选择单个角色")
        return rows[index-1]
    import bpy
    from vrc.studio_export import validate_scene
    if source.suffix.lower() != ".blend" or not source.is_file():
        raise ValueError("请选择 Studio 角色 .blend 或 JSON 存档")
    bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    validate_scene(bpy.context.scene, bpy.data, False)
    scene = bpy.context.scene
    identity = (scene.get("bp_character_slot", 0), scene.get("bp_character_name", ""))
    return json.loads(scene["bp_appearance"]), identity


# Relative key energy and RGB response for the fitting room's five display conditions.
LIGHTS = ((.56, (.50, .70, 1.36)), (.81, (1., .78, 1.06)), (1., (1., 1., 1.)),
          (.98, (1.15, .81, .75)), (.89, (.65, 1.02, 1.36)))


def turn_sun(scene, yaw):
    import math
    from toon_lighting import ROOM_SUN
    # Rotate the sun in actor space. The linked stage lamp shares its
    # parent's transform and must not receive the same rotation twice.
    for lamp in scene.objects:
        if lamp.type == "LIGHT" and lamp.data.type == "SUN":
            if lamp.parent is not None and lamp.parent.data == lamp.data:
                continue
            if "bp_room_yaw" not in lamp:
                lamp["bp_room_yaw"] = lamp.rotation_euler.z
            lamp.rotation_euler.z = lamp["bp_room_yaw"] - math.radians(yaw)
            if ROOM_SUN in scene:
                scene[ROOM_SUN] = list(lamp.rotation_euler.to_matrix().col[2])
                # Custom properties alone do not refresh the evaluated scene.
                scene.update_tag()


def set_light(scene, light, yaw=0):
    power, rgb = LIGHTS[light]
    turn_sun(scene, yaw)
    for lamp in scene.objects:
        if lamp.type == "LIGHT" and lamp.data.type == "SUN":
            lamp.data.energy = 4.5 * power
    settings = scene.view_settings
    settings.use_curve_mapping = light != 2
    if light != 2:
        settings.curve_mapping.white_level = tuple(1/(v*power) for v in rgb)
        settings.curve_mapping.update()


def preview(body, dest, light, angle, *, zoom=1, pan=(0, 0), scale=1, frame=None, pitch=0, heading=0,
            aspect="", resolution=None):
    import bpy
    from wardrobe_turn import camera_distance, neutral_frame, orbit, photo_dimensions, turn_angles
    scene = bpy.context.scene
    if scene.render.engine not in {'BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'}:
        scene.render.engine = 'BLENDER_EEVEE' if bpy.app.version >= (5, 0, 0) else 'BLENDER_EEVEE_NEXT'
    camera = scene.camera
    if camera is None:
        camera = bpy.data.objects.new("Fitting", bpy.data.cameras.new("Fitting"))
        scene.collection.objects.link(camera)
        scene.camera = camera
    width, height = photo_dimensions(aspect, scale, resolution)
    camera.data.type = "ORTHO"
    camera.data.sensor_fit = "VERTICAL"
    camera.data.shift_x = camera.data.shift_y = 0
    if not (.5 <= zoom <= 5 and all(-2 <= v <= 2 for v in pan) and -180 <= angle <= 180
            and -180 <= heading <= 180 and -87 <= pitch <= 82):
        raise ValueError("相机参数超出范围")
    frame = frame or neutral_frame(body)
    view, yaw = turn_angles(angle, heading)
    target, axes, span = orbit(frame, view, zoom, pan, pitch)
    camera.data.ortho_scale = span
    camera.matrix_world = axes.to_4x4()
    camera.location = target + axes.col[2] * camera_distance(frame[3], span)
    set_light(scene, light, yaw)
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.film_transparent = True
    scene.render.resolution_percentage = 100
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.eevee.taa_render_samples = {1: 4, 2: 8, 3: 16}[scale]
    scene.render.use_high_quality_normals = True
    scene.render.filepath = str(dest)
    if 'FINISHED' not in bpy.ops.render.render(write_still=True):
        raise RuntimeError("EEVEE 预览失败")


def event(kind, **payload):
    print("BP_ROOM " + json.dumps(dict(type=kind, **payload), ensure_ascii=True), flush=True)


def outfit_sock(appearance, hidden, allowed):
    """Match the lower-first order of bind_shoe_stockings, ignoring covered garments."""
    for slot in ("lower", "upper"):
        key = (appearance.get(slot) or {}).get("parts_name")
        if slot not in hidden and ("sockL", key, 0) in allowed:
            return item(key)
    return None


def dye_changes(before, after):
    """Any geometry, placement, variant, or occupancy change requires rebuilding the outfit."""
    def flatten(a):
        return {**{k: v for k, v in a.items() if k != "studio_socks"}, **a.get("studio_socks", {})}
    if before is None:
        return set()
    old, new = flatten(before), flatten(after)
    if old.keys() != new.keys():
        return set()
    changes = set()
    for key, val in new.items():
        prev = old[key]
        if prev == val:
            continue
        if not isinstance(prev, dict) or not isinstance(val, dict):
            return set()
        different = {k for k in prev.keys() | val.keys() if prev.get(k) != val.get(k)}
        if different - {"parts_color_id", "parts_color_s", "parts_color_v", "studio_tint"}:
            return set()
        changes.add(key)
    return changes


def window_context():
    from contextlib import nullcontext
    if not os.environ.get("BP_ROOM_VIEW"):
        return nullcontext()
    import bpy
    return bpy.context.temp_override(window=bpy.context.window_manager.windows[0])


def worker(source, folder, index, digest, language, live=None):
    import character
    import traceback
    from paths import STUDIO_HOME, quality_notes
    from studio_progress import progress
    os.environ.update(BP_ACCESSORIES="1", BP_EXPORT_VRC="0", BP_GAME_ACTIONS="0")
    from save_colors import refresh_fabric
    from wardrobe_pose import PhotoPose, expressions, motion_index, MOUTH_NAMES
    from wardrobe_turn import FORMATS
    faces, weights = expressions(language)
    motions, packages = {}, {}
    recipes = {}
    original, identity = read_character(source, index, digest)

    def load_catalog(explicit=None):
        data, categories = catalogue(original, language, source, explicit)
        if explicit and not data["pack"]:
            return None
        allowed = {(i["slot"], i["key"], i["material"]) for i in data["items"]}
        allowed.update(("sock"+side, key, 0) for side in SIDES for key in data["attached"])
        allowed.update((k, v["parts_name"], v.get("parts_material_id", 0)) for k, v in data["current"].items())
        data["formats"] = [dict(name=k, width=w, height=h) for k, (w, h) in FORMATS.items()]
        data["faces"] = faces
        data["mouths"] = {key: names[language] for key, names in MOUTH_NAMES.items()}
        (folder/"catalog.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
        return data, categories, allowed

    info, categories, allowed = load_catalog()
    event("ready")
    last, body, full_quality = None, None, False
    frame = None  # Shared across costume rebuilds, poses and HD photos for this character.
    for line in live.commands() if live else sys.stdin:
        try:
            request = json.loads(line)
            action = request["action"]
            if action == "close":
                return
            if action == "motions":
                try:
                    motions, packages = motion_index(original.get("gender"), language)
                except (OSError, ValueError):
                    traceback.print_exc()
                    motions, packages = {}, {}
                event("motions", items=motions)
                continue
            if action == "metadata":
                from urllib.parse import unquote
                updated = load_catalog(unquote(request["folder"]))
                if updated:
                    info, categories, choices = updated
                    allowed.update(choices)  # Keep already tried-on variants selectable.
                event("metadata", loaded=bool(updated))
                continue
            appearance = compose(original, request["changes"], categories, allowed)
            appearance["studio_extend_socks"] = request.get("extend", info["extend"]) is True
            base = source.stem.split("-wardrobe")[0].split("-outline")[0]
            stem = re.sub(r"[^\w-]", "_", base[:24]).rstrip("-") + "-wardrobe"
            if action in ("preview", "photo"):
                os.environ["BP_GAME_ACTIONS"] = "0"
                take, face = request.get("take", ""), request.get("face", "")
                if (take and take not in motions) or (face and face != "@motion" and face not in faces):
                    raise ValueError("动作或表情不在当前列表")
                mouth = request.get("mouth", "")
                if mouth and mouth not in MOUTH_NAMES:
                    raise ValueError("未知的嘴型")
                state = (packages[take] if take else "", face, mouth)
                camera = {k: float(request[k]) for k in ("pitch", "heading") if k in request}
                camera["aspect"] = request.get("aspect", "")
                photo = action == "photo"
                if photo and "resolution" in request:
                    camera["resolution"] = request["resolution"]
                hd = photo and request.get("hd", True)
                # Keep the full-resolution scene between shutter presses, including
                # camera changes and new poses. Dye recipes only belong to fast previews.
                rebuilt = appearance != last or (hd and not full_quality)
                if rebuilt:
                    changed = dye_changes(last, appearance)
                    last = None
                    if not hd and refresh_fabric(appearance, changed, recipes):
                        print("Updated dye images:", sorted(changed), flush=True)
                    else:
                        recipes.clear()
                        if live:
                            live.reset()
                        full_quality = hd
                        pose = PhotoPose()
                        pose.frame = frame
                        body = character.export_character(appearance, stem, room_pose=pose,
                                                          preview_dyes=None if hd else recipes)
                        frame = pose.frame
                    last = appearance
                with window_context():
                    posed = pose.configure(body, state, weights, int(request.get("frame", 0)))
                    if "aim" in request:
                        posed = pose.set_aim(body, request["aim"]) or posed
                progress("RoomRendering" if action != "preview" else "生成角色头像")
                with window_context():
                    if photo:
                        # Blender 4.4 invalidates viewport GPU state during
                        # still renders. Keep the scene and discard its buffers.
                        if live:
                            live.release_buffers()
                            live.keys.pop("light", None)
                        preview(body, folder/"photo.png", int(request["light"]), float(request["angle"]),
                                zoom=request["zoom"], pan=request["pan"], scale=3 if hd else 2, frame=frame, **camera)
                    if live and not live.failed and (rebuilt or posed or live.body is None):
                        try:
                            live.pose = pose
                            live.bind(body, frame)
                        except Exception:
                            traceback.print_exc()
                            live.failed = True
                    if not photo and (not live or live.failed):
                        preview(body, folder/"preview.png", int(request["light"]), float(request["angle"]),
                                zoom=request.get("zoom", 1), pan=request.get("pan", (0, 0)), frame=frame, **camera)
                if photo:
                    event("photo", live=bool(live and not live.failed), warnings=sorted(quality_notes))
                else:
                    hidden = json.loads(body["bp_room_occupied"])
                    event("preview", live=bool(live and not live.failed),
                          frames=pose.count, rate=pose.rate, sourceFrames=pose.source_count,
                          anchors=list(live.targets) if live else [], warnings=sorted(quality_notes),
                          hidden=hidden, sock=outfit_sock(appearance, hidden, allowed))
            elif action in ("blend", "vrc"):
                last, body = None, None
                if live:
                    live.reset()
                recipes.clear()
                actions = request.get("actions") is True
                os.environ["BP_GAME_ACTIONS"] = "1" if actions else "0"
                model = character.export_character(appearance, stem, identity=identity)
                notes = sorted(quality_notes)
                if action == "vrc":
                    from vrc.studio_export import export_package
                    with window_context():
                        model, extra = export_package(model, actions, output=STUDIO_HOME/"output")
                    notes.extend(extra)
                event("saved", path=str(model), warnings=notes)
            else:
                raise ValueError(action)
        except Exception as exc:
            last, body = None, None
            traceback.print_exc()
            event("error", message=str(exc))


if __name__ == "__main__":
    import traceback
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
    try:
        src, folder, index, digest, language = sys.argv[sys.argv.index("--")+1:]
        live = None
        if os.environ.get("BP_ROOM_VIEW"):
            from wardrobe_turn import LiveView, hide_window
            hide_window()
            live = LiveView(os.environ["BP_ROOM_VIEW"])
        try:
            worker(Path(src).resolve(), Path(folder).resolve(), int(index), digest or None, int(language), live)
        finally:
            if live:
                live.close()
                import bpy
                with window_context():
                    bpy.context.preferences.edit.undo_steps = 0
                    bpy.ops.wm.quit_blender()
    except Exception as exc:
        traceback.print_exc()
        event("error", message=str(exc))
        raise
