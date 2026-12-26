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
from bp_assets.gltf_arrays import array
from bp_assets.paths import CACHE
from bp_assets.player_parts import read_part


def embedded(doc, index):
    view = doc["bufferViews"][doc["accessors"][index]["bufferView"]]
    buffer = doc["buffers"][view["buffer"]]
    return array(doc, base64.b64decode(buffer["uri"].split(",")[1]), index)


def covered_vertices(model, source, attrs, limb, cutoff):
    """Check raw UModel colors against the source skeleton, independently of the exporter."""
    colors = array(model, source, attrs["COLOR_0"])
    if colors.dtype != np.uint8 or not model["accessors"][attrs["COLOR_0"]].get("normalized"):
        raise ValueError("Expected normalized byte colors in the UModel cache")
    alpha = colors[:, 3]
    # The end values also mark unrelated geometry. Intermediate bytes can be
    # interpolated at the wrist, so the familiar 1/5 bands alone are insufficient.
    selected = (alpha != 0) & (alpha != 255) & (alpha.astype(np.float32) / 255 <= np.float32(cutoff))
    skins = model.get("skins", [])
    if len(skins) != 1 or "JOINTS_0" not in attrs or "WEIGHTS_0" not in attrs:
        bands = np.arange(51, 255, 51)[:, None] + [-1, 0, 1]
        return selected & np.isin(alpha, bands)

    words = ("arm", "elbow", "wrist", "hand") if limb == "gloves" else ("leg", "knee", "foot", "ankle")
    names = [model["nodes"][j].get("name", "").lower() for j in skins[0]["joints"]]
    allowed = [i for i, name in enumerate(names) if any(word in name for word in words)]
    weights = array(model, source, attrs["WEIGHTS_0"])
    joints = array(model, source, attrs["JOINTS_0"])
    primary = np.take_along_axis(joints, weights.argmax(axis=1, keepdims=True), axis=1)[:, 0]
    return selected & weights.any(axis=1) & np.isin(primary, allowed)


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
        original_prim = model["meshes"][0]["primitives"][i]
        original = original_prim["indices"]
        before = array(model, source, original).reshape(-1, 3)
        if i in empty:
            after = before[:0]
        elif prim["indices"] == original:
            after = before
        else:
            after = embedded(doc, prim["indices"]).reshape(-1, 3)
        keep = np.ones(len(before), dtype=bool)
        family = re.match(r"m_ch_(?:skin_)?[fm]\d{3}_(bd[ul])_", name)
        source_attrs = original_prim["attributes"]
        color = source_attrs.get("COLOR_0")
        if family and color is not None and model["accessors"][color]["type"] == "VEC4":
            limb = "gloves" if family[1] == "bdu" else "shoes"
            if 0 < masks[limb] <= 1 and original_prim.get("mode", 4) == 4:
                region = covered_vertices(model, source, source_attrs, limb, masks[limb])[before]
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
