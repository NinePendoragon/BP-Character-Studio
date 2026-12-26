"""Build the wardrobe catalogue from the equipped variant, game packages and MODs."""
import json
import os
from pathlib import Path
import re

from .metadata import HERE, local_items, optional_json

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
    from bp_assets.paths import run_umodel
    from bp_assets.player_parts import read_part
    from bp_character.studio_progress import progress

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
    from bp_assets.paths import MODS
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
    from bp_assets.paths import run_umodel, asset_index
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
    from bp_assets.player_parts import ACCESSORY_SLOTS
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
    from bp_assets import player_parts as p
    from bp_lighting import save_colors
    from bp_assets.part_presets import extract
    from bp_assets.paths import MODS
    from bp_fitting.wardrobe_fit import extend_stockings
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
