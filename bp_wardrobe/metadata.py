"""Look up localized item names and icons in local data packs."""
import json
import os
from pathlib import Path
import re

HERE = Path(__file__).resolve().parents[1]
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
