"""Cross-check same-body clothing pairs in the local Studio cache, without Blender."""
import argparse
import base64
import csv
import json
import re
import sys
from collections import Counter
from copy import deepcopy
from pathlib import Path

import numpy as np

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bp_fitting.clothing_fit import filter_limb_faces, occupied_locations, resolve_limb_coverage
from bp_garments.garment_binding import tag_render_vertices
from gltf_arrays import array
from paths import CACHE
from player_parts import read_part


def embedded(doc, index):
    view = doc["bufferViews"][doc["accessors"][index]["bufferView"]]
    buffer = doc["buffers"][view["buffer"]]
    return array(doc, base64.b64decode(buffer["uri"].split(",")[1]), index)


def check(model, source, slot, masks):
    """Independently check the output against the cached UModel byte alpha stream."""
    doc = deepcopy(model)
    removed, empty = filter_limb_faces(doc, source, glove_mask=masks["gloves"], shoe_mask=masks["shoes"])
    tag_render_vertices(doc, slot)
    base, counts = 1, Counter()
    for i, prim in enumerate(doc["meshes"][0]["primitives"]):
        attrs = prim["attributes"]
        ids = embedded(doc, attrs["_BP_CLOTH_ID_" + slot.upper()])
        np.testing.assert_array_equal(ids[:, 0], np.arange(base, base + len(ids)))
        base += len(ids)
        name = doc["materials"][prim["material"]]["name"].lower()
        original = model["meshes"][0]["primitives"][i]["indices"]
        before = array(doc, source, original).reshape(-1, 3)
        if i in empty:
            after = before[:0]
        elif prim["indices"] == original:
            after = before
        else:
            after = embedded(doc, prim["indices"]).reshape(-1, 3)
        keep = np.ones(len(before), dtype=bool)
        family = re.match(r"m_ch_(?:skin_)?[fm]\d{3}_(bd[ul])_", name)
        if family and "COLOR_0" in attrs:
            limb = "gloves" if family[1] == "bdu" else "shoes"
            colors = array(doc, source, attrs["COLOR_0"])
            if colors.shape[1] == 4 and masks[limb]:
                if colors.dtype != np.uint8 or not doc["accessors"][attrs["COLOR_0"]].get("normalized"):
                    raise ValueError(f"{name}: unexpected color encoding for cache audit")
                alpha = colors[before, 3]
                limit = round(255 * masks[limb])
                region = np.isin(alpha, [50, 51, 101, 102, 152, 153, 203, 204]) & (alpha <= limit)
                keep = ~region.all(axis=1)
                counts[limb] += int((~keep).sum())
                counts["boundary"] += int((keep & region.any(axis=1)).sum())
        np.testing.assert_array_equal(after, before[keep], err_msg=name)
        counts["kept"] += len(after)
    if removed != counts["shoes"] + counts["gloves"]:
        raise ValueError("face counts differ")
    return counts


def audit(cache, output):
    stats = Counter()
    groups = {}
    for folder in ("Upper", "Lower", "Shoes", "Gloves"):
        for cp in sorted((cache / "part-presets").glob("**/Player/" + folder + "/CP_*.uasset")):
            part = read_part(cp)
            ref = part.meshes[part.default] if part.meshes else None
            if not ref:
                stats["no_default"] += 1
                continue
            mesh = cache / (ref.lstrip("/").split(".")[0] + ".gltf")
            if not mesh.is_file():
                stats["missing_mesh"] += 1
                continue
            groups.setdefault(cp.stem.split("_")[2], {}).setdefault(folder, []).append((cp, mesh))
            stats[folder] += 1
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["内层", "鞋靴", "手套", "被占槽位", "鞋阈值", "手套阈值", "腿部裁面", "手臂裁面",
                         "保留跨区面", "保留总面数（含辅助面）"])
        for group in groups.values():
            for folder in ("Upper", "Lower"):
                slot = folder.lower()
                for owner, mesh in group.get(folder, []):
                    model = json.loads(mesh.read_bytes())
                    source = (mesh.parent / model["buffers"][0]["uri"]).read_bytes()
                    shoes = group.get("Shoes", []) if slot == "lower" or "Lower" in occupied_locations(owner) else []
                    gloves = group.get("Gloves", []) if slot == "upper" else []
                    checked = {}
                    for shoe in shoes or [None]:
                        for glove in gloves or [None]:
                            if not (shoe or glove):
                                continue
                            items = {slot: (owner, mesh), "shoes": shoe, "gloves": glove}
                            packages = {s: x[0].stem for s, x in items.items() if x}
                            parts = {s: x[1].stem for s, x in items.items() if x}
                            masks = resolve_limb_coverage(parts, packages, cache)
                            omitted = [s for s, x in items.items() if x and s not in parts]
                            key = tuple(masks.items())
                            if key not in checked:
                                checked[key] = check(model, source, slot, masks)
                            counts = checked[key]
                            writer.writerow([owner.stem, shoe[0].stem if shoe else "", glove[0].stem if glove else "",
                                             ",".join(omitted), round(masks["shoes"], 5), round(masks["gloves"], 5),
                                             counts["shoes"], counts["gloves"], counts["boundary"], counts["kept"]])
                            stats["cases"] += 1
                            stats["occupied"] += bool(omitted)
                            stats["both_cut"] += bool(counts["shoes"] and counts["gloves"])
                            stats["leg_cut"] += bool(counts["shoes"])
                            stats["arm_cut"] += bool(counts["gloves"])
    if not stats["cases"]:
        raise ValueError("No cached CP/mesh pairs found")
    return dict(stats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, default=CACHE)
    print(audit(**vars(parser.parse_args())))
