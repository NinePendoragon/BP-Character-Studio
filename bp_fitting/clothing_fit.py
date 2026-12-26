"""Resolve occupied inner clothing slots from cooked player part definitions."""
from bp_assets.paths import unique_asset
import numpy as np
import re
import struct


SHOE_SOCK_SLOT = re.compile(r"m_ch_[fm]\d{3}_sho_socks(?:\.\d{3,})?", re.I)


def occupied_locations(asset):
    """Only boolean flags inside SubLocation can claim another equipment slot."""
    from bp_assets.part_presets import names_from_header
    from bp_assets.player_parts import properties, sub_locations

    names = names_from_header(asset.read_bytes())
    fields, _ = properties(names, asset.with_suffix(".uexp").read_bytes())
    return sub_locations(names, fields)


def _equipment_float(package, cache, key):
    from bp_assets.part_presets import _asset_fields

    if not package:
        return None
    asset = unique_asset(cache / "part-presets", package + ".uasset", companion=".uexp")
    if asset is None:
        return None
    kind, data = _asset_fields(asset)[2].get(key, (None, b""))
    if kind == "FloatProperty" and len(data) == 4:
        value, = struct.unpack("<f", data)
        if np.isfinite(value):
            return value
    return None


def equipment_opacity_mask(package, cache):
    """Read the equipped shoe/glove CP's cutoff, independent of mesh variants."""
    value = _equipment_float(package, cache, "OpacityMask")
    return value if value is not None and 0 < value <= 1 else 0.


# The client assigns exactly one ECharaPartsCrtBone per arm. A .1 mask
# only clips faces. The other bands do not accumulate towards the wrist.
_SLEEVE_BONES = {np.float32(.2): "ForeArm_UPPER3", np.float32(.4): "ForeArm_UPPER2",
                 np.float32(.6): "ForeArm_UPPER1", np.float32(.8): "Arm_UPPER"}


def sleeve_scales(package, cache, mask):
    bone = _SLEEVE_BONES.get(np.float32(mask))
    if not bone:
        return {}
    value = _equipment_float(package, cache, "CrtBoneScale")
    # An omitted scale defaults to identity. An explicit zero is common
    # and the runtime clamps it before scaling the two transverse axes.
    if value is None or value == 1.:
        return {}
    scale = max(.01, value)
    return {f"CRT_{side}_{bone}": (1., scale, scale) for side in "LR"}


def glove_opacity_mask(package, cache):
    return equipment_opacity_mask(package, cache)


def resolve_limb_coverage(parts, packages, cache, *, occupied_by=None, replace=()):
    """Resolve SubLocation before using the remaining equipment's masks."""
    for owner, targets in (("upper", ("lower", "gloves", "shoes", "underwear_upper")),
                           ("lower", ("gloves", "shoes"))):
        if owner not in parts or owner not in packages:
            continue
        asset = unique_asset(cache / "part-presets", packages[owner] + ".uasset", companion=".uexp")
        if asset is None:
            continue
        occupied = occupied_locations(asset)
        claimed = {slot for slot in targets if slot.title().replace("_", "") in occupied}
        if owner == "upper":
            claimed.difference_update(replace)
        if occupied_by is not None:
            occupied_by[owner] = claimed
        for slot in targets:
            if slot in parts and slot in claimed:
                print(f"{packages[owner]} occupies {slot.title()}: skipping {parts.pop(slot)}", flush=True)
                packages.pop(slot, None)
    return {slot: equipment_opacity_mask(packages[slot], cache)
            if slot in parts and slot in packages else 0. for slot in ("gloves", "shoes")}


def filter_gloved_arms(model, binary, mask):
    return filter_limb_faces(model, binary, glove_mask=mask)


def _limb_vertices(model, binary, attrs, family, alpha, mask):
    from bp_assets.gltf_arrays import array

    # The CP cutoffs are fractions, with some 8-bit values truncated by one.
    # Alpha zero also occurs at unrelated seams, e.g. the collar.
    selected = (alpha > 0.) & (alpha <= np.float32(mask)) & (alpha < 1.)
    if not selected.any():
        return selected
    if len(model.get("skins", ())) != 1 or not {"JOINTS_0", "WEIGHTS_0"} <= attrs.keys():
        # Without a skeleton only trust the observed 1/5 bands.
        band = np.rint(alpha * 5)
        return selected & (band >= 1) & (band <= 4) & (abs(alpha * 255 - band * 51) <= 1.0001)
    pattern = r"Arm|Elbow|Wrist|Hand" if family == "bdu" else r"Leg|Knee|Foot|Ankle"
    joints = model["skins"][0]["joints"]
    limb = np.array([bool(re.search(pattern, model["nodes"][j].get("name", ""), re.I)) for j in joints])
    weights = array(model, binary, attrs["WEIGHTS_0"])
    bones = array(model, binary, attrs["JOINTS_0"])
    dominant = weights.argmax(axis=1)
    return selected & (weights.max(axis=1) > 0) & limb[bones[np.arange(len(alpha)), dominant]]


# Boot rims with verified overlap. Sleeves use the CP correction bones above.
_CUFFS = {
    ("M_CH_F000_bdl_mdn_001_03_socks", "SK_CH_F000_sho_drs_001_03"): (.4, .10),
    ("M_CH_F000_bdl_mdn_001_03_socks", "SK_CH_F000_sho_cmn_002"): (.4, .12),
    ("M_CH_F000_bdl_mdn_001_03_socks", "SK_CH_F000_sho_drs_001_01"): (.2, .33),
    ("M_CH_F000_bdl_mdn_001_03_socks", "SK_CH_F000_sho_gkn_001_01"): (.6, .10),
}


def inset_rims(points, faces, hidden, factor, *, keep_outer_edge=False):
    """Match coincident split vertices on the cut only, preserving IDs and skinning."""
    unique, ids = np.unique(np.rint(points * 1e5), axis=0, return_inverse=True)
    ids = ids.reshape(-1)
    seam = np.intersect1d(ids[faces[hidden]], ids[faces[~hidden]])
    result = points.copy()
    for side in (-1, 1):
        ring = seam[unique[seam, 0] * side > 0]
        if len(ring) < 6:
            continue
        center = unique[ring].mean(axis=0) * 1e-5
        radii = np.linalg.norm(unique[ring] * 1e-5 - center, axis=1)
        if radii.min() < .01 or radii.max() > .09:
            continue
        use = np.isin(ids, ring)
        weight = factor
        if keep_outer_edge:
            # The open side of the folded boot cuff needs the original width.
            lateral = np.abs(unique[ring, 0]) * 1e-5
            u = (lateral.max() - np.abs(points[use, 0])) / max(np.ptp(lateral), 1e-6)
            weight = (factor * np.clip((u - .04) / .125, 0., 1.))[:, None]
        result[use] += (center - result[use]) * weight
    return result


# These cuts run through folded cloth. Apply a short falloff in the plane
# of the cuff so duplicate creases above the cut follow the edge as well.
_FOLDED_RIMS = {
    # This boot shares a cut with the bare leg and multiple sock meshes.
    (name, "SK_CH_F000_sho_drs_001_03"): (.4, .02)
    for name in ("M_CH_skin_F000_bdl_000", "M_CH_F000_bdl_cmn_002_socks",
                 "M_CH_F000_bdl_wnt_001_05_socks", "M_CH_F000_bdl_drs_001_03_socks",
                 "M_CH_F000_bdl_gkn_001_01_socks", "M_CH_F000_bdl_jpn_001_04_socks")
}


def taper_rim(points, faces, hidden, amount, width=.025):
    """Compress near a fitted cut plane without pulling along the limb."""
    unique, ids = np.unique(np.rint(points * 1e5), axis=0, return_inverse=True)
    ids = ids.reshape(-1)
    seam = np.intersect1d(ids[faces[hidden]], ids[faces[~hidden]])
    result = points.copy()
    for sign in (-1, 1):
        ring = unique[seam[sign*unique[seam, 0] > 0]] * 1e-5
        if not 6 <= len(ring) <= 64:
            continue
        center = ring.mean(axis=0)
        relative = ring - center
        if np.linalg.norm(relative,axis=1).max() > .09:
            continue
        _, axes, basis = np.linalg.svd(relative,full_matrices=False)
        if axes[1] < .01 or axes[2] > axes[1] * .4:
            continue
        axis = basis[-1]
        use = np.flatnonzero(np.linalg.norm(points-center,axis=1) < .09+width)
        delta = points[use]-center
        dist = np.linalg.norm(delta[:,None,:]-relative,axis=2).min(axis=1)
        weight = amount*np.clip(1.-dist/width,0.,1.)
        result[use] -= (delta-(delta@axis)[:,None]*axis)*weight[:,None]
    return result


def _store_fit(model, attrs, fitted):
    import base64
    raw = fitted.astype("<f4").tobytes()
    view = len(model["bufferViews"])
    model["bufferViews"].append({"buffer": len(model["buffers"]), "byteLength": len(raw), "target": 34962})
    model["buffers"].append({"byteLength": len(raw), "uri": "data:application/octet-stream;base64," +
                             base64.b64encode(raw).decode("ascii")})
    attrs["POSITION"] = len(model["accessors"])
    model["accessors"].append({"bufferView": view, "type": "VEC3", "count": len(fitted),
                               "componentType": 5126, "min": fitted.min(0).tolist(), "max": fitted.max(0).tolist()})


def fit_boot_buckle(model, binary, lower):
    """Leave room under the folded boot lip, retaining the open side of the sock."""
    from bp_assets.gltf_arrays import array
    if lower != "SK_CH_F000_bdl_mdn_001_03":
        return False
    changed = False
    for mesh in model["meshes"]:
        for prim in mesh["primitives"]:
            if "material" not in prim or "POSITION" not in prim["attributes"]:
                continue
            if model["materials"][prim["material"]].get("name") != "M_CH_F000_sho_cmn_002":
                continue
            attrs = prim["attributes"]
            points = array(model, binary, attrs["POSITION"])
            # glTF is Y up. Fade a two millimetre allowance into the shaft.
            x, height = points[:,0], points[:,1]
            weight = np.clip((np.abs(x)-.132)/.027,0.,1.) * np.clip(1.-np.abs(height-.433)/.050,0.,1.)
            medial = np.clip((.075-np.abs(x))/.021,0.,1.) * np.clip(1.-np.abs(height-.445)/.050,0.,1.)
            if weight.any() or medial.any():
                fitted = points.copy()
                fitted[:,0] += np.sign(x)*(weight*.002-medial*.001)
                _store_fit(model, attrs, fitted)
                changed = True
    return changed


def _fit_cuff(model, binary, attrs, faces, hidden, name, outer, mask):
    from bp_assets.gltf_arrays import array
    key = (name, outer)
    profile = _CUFFS.get(key) or _FOLDED_RIMS.get(key)
    if not profile or abs(profile[0] - mask) > 1e-5 or "POSITION" not in attrs:
        return
    points = array(model, binary, attrs["POSITION"])
    if key in _FOLDED_RIMS:
        fitted = taper_rim(points, faces, hidden, profile[1])
    else:
        fitted = inset_rims(points, faces, hidden, profile[1], keep_outer_edge=outer=="SK_CH_F000_sho_cmn_002")
    if not np.array_equal(points, fitted):
        _store_fit(model, attrs, fitted)


def filter_limb_faces(model, binary, *, glove_mask=0., shoe_mask=0., cuts=None, outer_parts=None):
    """Apply CP coverage to the inner garment only, preserving original vertex IDs.

    One-piece tops also contain bdl legs/stockings. Both the skin and the
    costume itself (sleeves, trouser legs) can carry the authored alpha bands.
    """
    import base64
    from bp_assets.gltf_arrays import array

    empty = set()
    removed = 0
    if not (glove_mask or shoe_mask) or len(model["meshes"]) != 1:
        return removed, empty
    for section, prim in enumerate(model["meshes"][0]["primitives"]):
        if "material" not in prim or "indices" not in prim:
            continue
        name = model["materials"][prim["material"]].get("name", "")
        family = re.match(r"^M_CH_(?:skin_)?[FM][0-9]{3}_(bdu|bdl)_", name, re.I)
        if not family:
            continue
        mask = glove_mask if family[1].lower() == "bdu" else shoe_mask
        if not 0 < mask <= 1:
            continue
        color = prim["attributes"].get("COLOR_0")
        if color is None or model["accessors"][color]["type"] != "VEC4" or prim.get("mode", 4) != 4:
            continue
        alpha = array(model, binary, color)[:, 3]
        if np.issubdtype(alpha.dtype, np.integer):
            if not model["accessors"][color].get("normalized"):
                continue
            alpha = alpha.astype(np.float32) / np.iinfo(alpha.dtype).max
        faces = array(model, binary, prim["indices"]).reshape(-1, 3)
        # Keep triangles spanning a cuff, even when two corners are covered.
        selected = _limb_vertices(model, binary, prim["attributes"], family[1].lower(), alpha, mask)
        hidden = selected[faces].all(axis=1)
        if not hidden.any():
            continue
        removed += int(hidden.sum())
        if cuts is not None:
            cuts[name] = cuts.get(name, 0) + int(hidden.sum())
        if hidden.all():
            empty.add(section)
            continue
        if outer_parts and family[1].lower() == "bdl":
            _fit_cuff(model, binary, prim["attributes"], faces, hidden,
                      name, outer_parts.get("shoes"), mask)
        kept = faces[~hidden].ravel()
        raw = kept.tobytes()
        view = len(model["bufferViews"])
        model["bufferViews"].append({"buffer": len(model["buffers"]), "byteLength": len(raw), "target": 34963})
        model["buffers"].append({"byteLength": len(raw), "uri": "data:application/octet-stream;base64," +
                                 base64.b64encode(raw).decode("ascii")})
        accessor = {"bufferView": view, "type": "SCALAR", "count": len(kept),
                    "componentType": model["accessors"][prim["indices"]]["componentType"],
                    "min": [int(kept.min())], "max": [int(kept.max())]}
        prim["indices"] = len(model["accessors"])
        model["accessors"].append(accessor)
    return removed, empty


def bind_shoe_stockings(scene, packages, cache, *, shoe=None):
    """Share active hosiery or the character's leg skin with replaceable shoe sections."""
    from bp_assets.part_presets import names_from_header
    from bp_assets.player_parts import properties, uses_stocking_foot
    from bp_assets.paths import warn

    targets = []
    sources = {"lower": {}, "upper": {}}
    skin, inner_skin = {}, {}
    for obj in scene.objects:
        slot = obj.get("bp_slot")
        if obj.type != "MESH" or slot not in ("lower", "upper", "shoes", "underwear"):
            continue
        for index, mat in enumerate(obj.data.materials):
            if mat is None:
                continue
            if slot == "shoes":
                # Komachi 04 uses the skin slot even on its closed sock toes.
                original = mat.name.split(".")[0]
                if (SHOE_SOCK_SLOT.fullmatch(original)
                        or (shoe == "SK_CH_F000_sho_jpn_003_04_A" and original == "M_CH_skin_F000_bdl_000")
                        or (shoe == "SK_CH_F000_sho_mnq_socks" and original == "M_CH_skin_F000_bdl_mnq_socks")):
                    targets.append((obj.data, index))
            else:
                name = re.sub(r"\.\d{3,}$", "", mat.name).lower()
                if slot in sources and name.endswith("_socks"):
                    sources[slot].setdefault(name, mat)
                elif re.fullmatch(r"m_ch_skin_[fm]\d{3}_bdl_000", name):
                    (inner_skin if slot == "underwear" else skin).setdefault(name, mat)
    if not targets:
        return
    for slot, materials in sources.items():
        if not materials or slot not in packages:
            continue
        asset = unique_asset(cache / "part-presets", packages[slot] + ".uasset", companion=".uexp")
        if asset is None:
            continue
        fields, _ = properties(names_from_header(asset.read_bytes()), asset.with_suffix(".uexp").read_bytes())
        if not uses_stocking_foot(packages[slot], fields):
            continue
        if len(materials) != 1:
            warn(f"{packages[slot]} 有多个袜子材质，无法确定脚背应使用哪一个")
            return
        material = next(iter(materials.values()))
        for mesh, index in targets:
            mesh.materials[index] = material
        print(f"脚背袜面使用 {packages[slot]} 的长袜材质 {material.name}", flush=True)
        return

    # A sandal or short boot can use the same replaceable slot for bare
    # toes. Its placeholder has an authored tan, unrelated to saved skin.
    for mesh, index in targets:
        name = mesh.materials[index].name
        if not SHOE_SOCK_SLOT.fullmatch(name):
            continue
        body = name.split("_")[2].lower()
        key = f"m_ch_skin_{body}_bdl_000"
        material = skin.get(key) or inner_skin.get(key)
        if material:
            mesh.materials[index] = material


def _smoothstep(value):
    t = np.clip(value, 0, 1)
    return t*t*(3-2*t)


def fit_gacha_costume(model, binary):
    """Fit the GCA ex02 inner surfaces only. Preserve vertex order, UVs and weights."""
    from bp_assets.gltf_arrays import array
    if len(model["meshes"]) != 1:
        return False
    sections = model["meshes"][0]["primitives"]
    # The same player outfit is also used by the stock costume and other MODs.
    # Match the donor's LOD and actual materials, independent of glTF slot order.
    by_count = {model["accessors"][p["indices"]]["count"] // 3: p for p in sections if "indices" in p}
    if len(sections) != 6 or set(by_count) != {166, 1614, 165, 11016, 7359, 5964}:
        return False
    for count, part in ((11016, "bdu"), (7359, "bdl"), (5964, "cloak")):
        name = model["materials"][by_count[count]["material"]].get("name")
        if name != f"M_CH_F000_{part}_gca_000_ex02":
            return False
    changes = []
    for count in (166, 1614, 165):
        attrs = by_count[count]["attributes"]
        positions = array(model, binary, attrs["POSITION"])
        used = np.unique(array(model, binary, by_count[count]["indices"]))
        source = positions[used]
        # glTF is Y-up in metres. Work in cm and fade into the exposed edges.
        x, z, y = (source * 100).T
        ax = np.abs(x)
        if count == 1614:
            # Leave the neck seam and the cuff geometry itself in place.
            wrist = _smoothstep((ax - 41) / 6)
            arm_height = 111.2 - (ax - 47) * .98
            chest = _smoothstep((z - 124) / 9) * _smoothstep((150 - z) / 5) * _smoothstep((18 - ax) / 6)
            shoulder = _smoothstep((ax - 10) / 7) * _smoothstep((32 - ax) / 7) * _smoothstep((z - 128) / 9)
            collar = .04 * _smoothstep((z - 145) / 3) * _smoothstep((155 - z) / 2.5) * _smoothstep((9 - ax) / 3)
            y -= (y + .1) * wrist * .12 + (y + .2) * chest * .065 + (y + .5) * shoulder * .06
            z -= (z - arm_height) * wrist * .09 + shoulder * .26
            x -= (x - np.sign(x) * 47) * wrist * .048 + x * chest * .021
            x *= 1 - collar
            y *= 1 - collar
        else:
            # The 165-triangle section is the opposite thigh, not a helper mesh.
            hip = _smoothstep((z - 86) / 6) * _smoothstep((104 - z) / 5)
            band = _smoothstep((z - 77) / 4) * _smoothstep((88 - z) / 5)
            inset = .04 * np.maximum(hip, band * .75)
            x -= (x - np.sign(x) * 9.7) * inset
            y -= (y + 1) * inset
        fitted = np.column_stack((x, z, y)) * .01
        distance = np.linalg.norm(fitted - source, axis=1)
        if np.max(distance) > .006:
            return False  # Unrecognised scale or a different bind pose.
        moved = distance > 1.e-6
        positions[used[moved]] = fitted[moved]
        changes.append((attrs, positions))
    for attrs, fitted in changes:
        _store_fit(model, attrs, fitted)
    return True


def fit_inner_layer(points):
    # The matching skin and cloth boundaries must undergo the same continuous
    # deformation, including duplicated vertices on UV and material seams.
    points = np.asarray(points, dtype=float)
    result = points.copy()
    z = points[:, 2]
    taper = 0.14 * _smoothstep((1.06-z)/0.07)
    thigh_x = 0.088 * np.tanh(points[:, 0]/0.021)
    result[:, 0] -= (points[:, 0]-thigh_x)*taper
    result[:, 1] -= (points[:, 1]-0.012)*taper
    result[:, 2] += 0.050 * _smoothstep((1.075-z)/0.16)
    return result


def fit_stockings(scene, appearance):
    from mathutils import Vector
    inner = appearance.get("underwear", {}).get("parts_name")
    lower = appearance.get("lower", {}).get("parts_name")
    if inner not in ("udp_vst_001_01","udw_vst_001_01") or lower != "bdl_wnt_001_05":
        return
    from bp_fitting.skin_boundaries import protected_inner_edges
    protected = protected_inner_edges(scene)
    for obj in scene.objects:
        if obj.type != "MESH" or obj.get("bp_slot") not in ("underwear","lower"):
            continue
        geo = obj.data
        selected = set()
        for face in geo.polygons:
            if face.material_index >= len(geo.materials):
                continue
            mat = geo.materials[face.material_index]
            if mat is None:
                continue
            name = mat.name.lower()
            if obj.get("bp_slot") == "lower":
                if "_socks" in name:
                    face.use_smooth = True
            elif "_skin_" in name or "_udp_" in name:
                face.use_smooth = True
                selected.update(face.vertices)
        if selected and not obj.get("bp_inner_fit_v2"):
            locked = {tuple(geo.vertices[i].co) for i in protected.get(obj, ())}
            indices = sorted(i for i in selected if tuple(geo.vertices[i].co) not in locked)
            if not indices:
                continue
            points = [tuple(obj.matrix_world @ geo.vertices[i].co) for i in indices]
            inverse = obj.matrix_world.inverted()
            for index, point in zip(indices, fit_inner_layer(points)):
                geo.vertices[index].co = inverse @ Vector(point)
            obj["bp_inner_fit_v2"] = True
        geo.update()

def underwear_coverage(packages, cache):
    """Resolve the equipped sublocations before importing the extra skinned mesh."""
    from bp_assets.part_presets import fname, names_from_header

    folder = cache / "part-presets"
    claims = {}
    for slot in ("lower", "upper", "shoes", "gloves", "hat"):
        package = packages.get(slot)
        if not package:
            continue
        asset = unique_asset(folder, package + ".uasset", companion=".uexp")
        if asset and asset.with_suffix(".uexp").is_file():
            try:
                occupied = occupied_locations(asset)
                for location in ("Underwear", "UnderwearUpper"):
                    if location in occupied:
                        claims.setdefault(location, package)
            except (OSError, ValueError, struct.error) as exc:
                print(f"Cannot read underwear visibility from {package}: {exc}", flush=True)
    lower = claims.get("Underwear")
    if not lower or not packages.get("underwear"):
        return lower, False

    inner = unique_asset(folder, packages["underwear"] + ".uasset", companion=".uexp")
    if inner and inner.with_suffix(".uexp").is_file():
        try:
            names = names_from_header(inner.read_bytes())
            data = inner.with_suffix(".uexp").read_bytes()
            if {"PartsLocation", "EnumProperty", "ECharaPartsLocation"} <= set(names):
                tag = (fname(names, "PartsLocation") + fname(names, "EnumProperty")
                       + struct.pack("<ii", 8, 0) + fname(names, "ECharaPartsLocation") + bytes(1))
                for location in claims:
                    enum = "ECharaPartsLocation::" + location
                    if enum in names and tag + fname(names, enum) in data:
                        return lower, True
        except (OSError, ValueError, struct.error) as exc:
            print(f"Cannot read equipped location from {inner.stem}: {exc}", flush=True)
    return lower, False


def covered_underwear(scene, replacement):
    """Hide the replaced garment in full, retaining the skin bundled in its mesh."""
    if not replacement:
        return 0
    hidden = 0
    for obj in scene.objects:
        if obj.type != "MESH" or obj.get("bp_slot") != "underwear":
            continue
        if any(c.name.startswith("glTF_not_exported") for c in obj.users_collection):
            continue
        mesh = obj.data
        attr = mesh.attributes.get("bp_covered_inner_cloth")
        cloth_slots = {i for i, mat in enumerate(mesh.materials)
                       if mat and "_skin_" not in mat.name.lower() and not re.search(r"_socks(?:\.\d+)?$", mat.name, re.I)}
        if not cloth_slots:
            continue
        if attr is None:
            attr = mesh.attributes.new("bp_covered_inner_cloth", "BOOLEAN", "FACE")
        for face in mesh.polygons:
            is_cloth = face.material_index in cloth_slots
            attr.data[face.index].value = is_cloth
            hidden += is_cloth
    return hidden


def coincident_faces(inner, outer, tolerance=0.00002):
    """Match same-winding triangles despite seam splits and index reordering."""
    a = np.asarray(inner, dtype=float).reshape(-1, 3, 3)
    b = np.asarray(outer, dtype=float).reshape(-1, 3, 3)
    result = np.zeros(len(a), dtype=bool)
    if not len(a) or not len(b):
        return result
    # Narrow candidates by height before testing all three corners.
    heights = b[:, :, 2].mean(axis=1)
    order = heights.argsort()
    z = a[:, :, 2].mean(axis=1)
    lo, hi = np.searchsorted(heights[order], [z-tolerance, z+tolerance])
    for i in np.flatnonzero(hi > lo):
        candidates = b[order[lo[i]:hi[i]]]
        for offset in range(3):
            delta = candidates - np.roll(a[i], offset, axis=0)
            if ((delta * delta).sum(axis=2) <= tolerance**2).all(axis=1).any():
                result[i] = True
                break
    return result


def covered_leg_skin(scene):
    """A MOD can unlock lower clothing on a dress that already contains legs."""
    legs, lower = [], []
    for obj in scene.objects:
        slot = obj.get("bp_slot")
        if obj.type != "MESH" or slot not in ("upper", "lower"):
            continue
        mesh = obj.data
        indices = set()
        for i, mat in enumerate(mesh.materials):
            if not mat:
                continue
            name = mat.name.lower()
            if re.match(r"m_ch_skin_[fm]\d{3}_bdl_", name) or (
                    slot == "lower" and "_bdl_" in name and "_socks" in name):
                indices.add(i)
        if not indices:
            continue
        faces = [f for f in mesh.polygons if f.material_index in indices and len(f.vertices) == 3]
        triangles = [[tuple(obj.matrix_world @ mesh.vertices[i].co) for i in f.vertices] for f in faces]
        if slot == "upper":
            legs.append((mesh, faces, triangles))
        else:
            lower.extend(triangles)
    count = 0
    for mesh, faces, triangles in legs:
        hidden = coincident_faces(triangles, lower)
        if hidden.any():
            attr = mesh.attributes.new("bp_duplicate_leg_skin", "BOOLEAN", "FACE")
            for i in np.flatnonzero(hidden):
                attr.data[faces[i].index].value = True
            count += int(hidden.sum())
    return count


def covered_stockings(scene, cuts=None):
    from bp_fitting.skin_coverage import boot_enclosed_faces, covered_faces
    shoes, stockings = [], []
    for obj in scene.objects:
        slot = obj.get("bp_slot")
        if obj.type != "MESH" or slot not in ("upper", "lower", "shoes"):
            continue
        mesh = obj.data
        selected = []
        for face in mesh.polygons:
            mat = mesh.materials[face.material_index] if face.material_index < len(mesh.materials) else None
            if not mat or len(face.vertices) != 3:
                continue
            name = mat.name.lower()
            if "outline" in name:
                continue
            if slot == "shoes" and "_sho_" in name:
                if not SHOE_SOCK_SLOT.fullmatch(name):
                    shoes.append([tuple(obj.matrix_world @ mesh.vertices[i].co) for i in face.vertices])
            elif slot != "shoes" and "_socks" in name:
                # Don't trim the preserved cuff twice or cut the shoe's instep.
                original = re.sub(r"\.\d{3,}$", "", mat.name)
                if cuts and original in cuts.get(slot, {}):
                    continue
                selected.append(face)
        if selected:
            stockings.append((obj, selected))
    count = 0
    for obj, faces in stockings:
        triangles = [[tuple(obj.matrix_world @ obj.data.vertices[i].co) for i in face.vertices] for face in faces]
        hidden = covered_faces(triangles, shoes, tolerance=.012)
        hidden |= boot_enclosed_faces(triangles, shoes)
        if hidden.any():
            attr = obj.data.attributes.new("bp_covered_sock", "BOOLEAN", "FACE")
            for i in np.flatnonzero(hidden):
                attr.data[faces[i].index].value = True
            count += int(hidden.sum())
    return count


def mask_covered_cloth(body, attribute="bp_covered_inner_cloth", label="下装遮挡内衣"):
    import bpy
    group = bpy.data.node_groups.new("BP " + label, "GeometryNodeTree")
    group.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    source = group.nodes.new("NodeGroupInput")
    output = group.nodes.new("NodeGroupOutput")
    attr = group.nodes.new("GeometryNodeInputNamedAttribute")
    attr.data_type = "BOOLEAN"
    attr.inputs["Name"].default_value = attribute
    cut = group.nodes.new("GeometryNodeDeleteGeometry")
    cut.domain = "FACE"
    group.links.new(source.outputs["Geometry"], cut.inputs["Geometry"])
    group.links.new(attr.outputs["Attribute"], cut.inputs["Selection"])
    group.links.new(cut.outputs["Geometry"], output.inputs["Geometry"])
    modifier = body.modifiers.new(label, "NODES")
    modifier.node_group = group
