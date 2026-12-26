"""Read the player body-scale groups from the client's cooked UE4 data asset."""
import math
import struct

from bp_assets.part_presets import fname, names_from_header, numbered_name


def read_groups(asset):
    names = names_from_header(asset.read_bytes())
    data = asset.with_suffix(".uexp").read_bytes()

    def name(pos):
        index, number = struct.unpack_from("<ii", data, pos)
        if number or not 0 <= index < len(names):
            raise ValueError(f"Invalid property name at {pos}")
        return names[index]

    def tag(pos, limit):
        field = name(pos)
        if field == "None":
            return field, "", pos + 8, pos + 8
        kind = name(pos + 8)
        size, index = struct.unpack_from("<ii", data, pos + 16)
        pos += 24 + {"ArrayProperty": 8, "EnumProperty": 8, "ByteProperty": 8,
                     "StructProperty": 24, "BoolProperty": 1}.get(kind, 0)
        pos += 1 + (16 if data[pos] else 0)
        if index or size < 0 or pos + size > limit:
            raise ValueError(f"Invalid extent for {field}")
        return field, kind, pos, pos + size

    def array(start, end):
        count, = struct.unpack_from("<i", data, start)
        if not 0 < count <= 1024:
            raise ValueError("Unexpected number of body scale rows")
        _, kind, pos, inner_end = tag(start + 4, end)
        if kind != "StructProperty" or inner_end != end:
            raise ValueError("Invalid body scale struct array")
        rows = []
        for _ in range(count):
            row = {}
            while pos + 8 <= end:
                field, kind, begin, pos = tag(pos, end)
                if field == "None":
                    break
                if kind == "ArrayProperty":
                    row[field] = array(begin, pos)
                elif kind == "FloatProperty" and pos - begin == 4:
                    row[field], = struct.unpack_from("<f", data, begin)
                elif kind in {"EnumProperty", "ByteProperty", "NameProperty"} and pos - begin == 8:
                    row[field] = name(begin).split("::")[-1]
            else:
                raise ValueError("Unterminated body scale row")
            rows.append(row)
        if pos != end:
            raise ValueError("Body scale rows do not fill array")
        return rows

    pos = data.index(fname(names, "GroupList") + fname(names, "ArrayProperty"))
    _, _, start, end = tag(pos, len(data))
    return array(start, end)


def scale_value(slider, neutral, low, default, high):
    if not all(math.isfinite(v) for v in (slider, neutral, low, default, high)):
        raise ValueError("Non-finite body scale")
    if not 0 <= neutral <= 1:
        raise ValueError("Invalid slider neutral point")
    slider = min(1., max(0., slider))
    if slider == neutral:
        return default
    if slider < neutral:
        return low + (default - low) * (slider / neutral)
    return default + (high - default) * ((slider - neutral) / (1 - neutral))


def player_package(manager, body_type):
    # ECharaPartsBody. Resolve the object reference inside PlayerBoneScaleList
    # specifically: the manager also contains separate maps for NPCs.
    variants = ("C000", *(f"{sex}{i}00" for sex in "MF" for i in range(6)))
    if type(body_type) is not int or not 0 <= body_type < len(variants):
        raise ValueError(f"Unknown body_type {body_type!r}")
    header = manager.read_bytes()
    names = names_from_header(header)
    data = manager.with_suffix(".uexp").read_bytes()
    start = data.index(fname(names, "PlayerBoneScaleList") + fname(names, "StructProperty"))
    size, = struct.unpack_from("<i", data, start + 16)
    props = data[start + 49:start + 49 + size]
    field = fname(names, variants[body_type]) + fname(names, "ObjectProperty") + struct.pack("<iiB", 4, 0, 0)
    ref, = struct.unpack_from("<i", props, props.index(field) + len(field))
    package = import_name(header, names, ref)
    if not package.startswith("BoneScaleData_"):
        raise ValueError("Unexpected body scale asset")
    return package


def import_name(header, names, ref):
    folder_len, = struct.unpack_from("<i", header, 28)
    summary = 36 + abs(folder_len) * (2 if folder_len < 0 else 1)
    count, table = struct.unpack_from("<ii", header, summary + 24)
    if not -count <= ref < 0:
        raise ValueError("Invalid body data import")
    index, number = struct.unpack_from("<ii", header, table + 28 * (-ref - 1) + 20)
    return numbered_name(names, index, number)


AXES = {"XYZ_Scale": (0, 1, 2), "YZ_Scale": (1, 2), "X_Scale": (0,),
        "Y_Scale": (1,), "Z_Scale": (2,)}
SLIDERS = {"身長": 0, "肉付": 1, "胸囲": 2}


def bone_scales(groups, sliders):
    if not isinstance(sliders, (list, tuple)):
        raise ValueError("Expected a slider array")
    result = {}
    used = {}
    for group in groups:
        label = group["GroupName"]
        index = SLIDERS[label]
        neutral = group["DefaultSliderValue"]
        value = sliders[index] if index < len(sliders) and sliders[index] is not None else 0.5
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"Invalid slider {index}")
        used[label] = value
        for row in group["PartsList"]:
            factor = scale_value(value, neutral, row["MinValue"], row["DefaultValue"], row["MaxValue"])
            if factor <= 0:
                raise ValueError("Non-positive bone scale")
            # The player CustomBoneScaleLocal binding maps source ID 26
            # (L_Pectoral_OPT002) to the two skinned OPT003 joints. Scaling
            # their parent also scales the rest offset to the breast pivot.
            name = row["BoneID"]
            if name == "L_Pectoral_OPT002":
                name = "L_Pectoral_OPT003"
            pair = name.replace("L_", "R_", 1) if name.startswith(("L_", "HLP_L_")) else name
            for target in dict.fromkeys((name, pair)):
                scale = result.setdefault(target, [1., 1., 1.])
                for axis in AXES[row["ScaleType"]]:
                    scale[axis] *= factor
    return used, result


def load_shape(appearance, cache, exe, pak):
    from bp_assets.part_presets import extract
    if "body_type" not in appearance:
        return None
    folder = cache / "body-shape"
    folder.mkdir(exist_ok=True)
    manager = "BP_CharaCreateBoneScaleManager"
    paths = extract([manager], folder, exe, pak)
    if manager not in paths:
        raise ValueError(f"Cannot read player body scale manager {manager}")
    package = player_package(paths[manager], appearance["body_type"])
    paths = extract([package], folder, exe, pak)
    if package not in paths:
        raise ValueError(f"Missing player body scale package {package}")
    used, scales = bone_scales(read_groups(paths[package]), appearance.get("slider", []))
    return package, used, scales


def local_factors(source_rest, blender_rest, factors):
    """Map UE scale axes through UModel's glTF conversion and Blender's bone roll."""
    import numpy as np
    from bp_fitting.accessory_fit import B, U
    # Columns describe the same source joint in Blender world coordinates.
    # Blender's glTF importer may choose a different local +Y for each bone.
    axes = (B @ source_rest @ U)[:3, :3]
    axes /= np.linalg.norm(axes, axis=0)
    rest = np.array(blender_rest)[:3, :3].copy()
    rest /= np.linalg.norm(rest, axis=0)
    change = rest.T @ axes
    local = (change * factors) @ change.T
    if not np.allclose(local, np.diag(np.diag(local)), atol=3e-4):
        raise ValueError("Source scale axes cannot be represented by this bone's local scale")
    return np.diag(local)


def apply_shape(body, appearance, parts, cache, exe, pak, *, sleeves=None):
    import bpy
    import json
    from bp_character.face_surface import load, frames
    shape = load_shape(appearance, cache, exe, pak)
    if shape is None and not sleeves:
        print("Body shape: no body_type in save; retained source rig", flush=True)
        return {}
    package, used, scales = shape or (None, {}, {})
    sleeves = sleeves or {}
    applied = {}
    changes = []
    copied = []
    local_axes = {}
    found = set()
    # Resolve all transforms before editing the scene. The reconstructed face rig
    # is already attached to Head_J and must inherit the head transform only once.
    for rig in bpy.context.scene.objects:
        slot = rig.get("bp_slot")
        if rig.type != "ARMATURE" or slot not in parts or slot.startswith("accessory"):
            continue
        # The correction belongs to the sleeve. Never narrow the glove
        # or a matching joint on an unrelated part.
        factors = scales | sleeves if slot == "upper" else scales
        bones = [p for p in rig.pose.bones if p.name in factors]
        if not bones:
            continue
        names, matrices = frames(*load(parts[slot]))
        source = dict(zip(names, matrices))
        for bone in bones:
            link = next((c for c in bone.constraints if c.type == "COPY_TRANSFORMS"
                         and c.target and c.subtarget == bone.name and c.target_space == "LOCAL"), None)
            try:
                factor = local_factors(source[bone.name], rig.matrix_world @ bone.bone.matrix_local,
                                       factors[bone.name])
            except ValueError as exc:
                raise ValueError(f"{slot}/{bone.name}: {exc}") from exc
            local_axes[rig.name, bone.name] = factor
            if link:
                copied.append((link, factor))
            else:
                changes.append((bone, tuple(v * f for v, f in zip(bone.scale, factor))))
            if slot == "upper" and bone.name in sleeves:
                applied[bone.name] = sleeves[bone.name]
            if bone.name in scales:
                found.add(bone.name)
    if shape and "Root_J" not in found:
        raise ValueError("Cannot apply player shape: Root_J absent")
    for bone, scale in changes:
        bone.scale = scale
    for link, factor in copied:
        other = local_axes.get((link.target.name, link.subtarget))
        if other is not None and all(abs(a - b) < 0.0001 for a, b in zip(factor, other)):
            continue
        # The same named source joint can have a different edit-bone roll on
        # another clothing mesh. Let Blender transform into the owner's basis.
        link.target_space = "LOCAL_OWNER_ORIENT"
    bpy.context.view_layer.update()
    if applied:
        print(f"手套收袖：{applied}", flush=True)
    if not shape:
        return applied
    body["bp_body_shape_source"] = package
    body["bp_body_sliders"] = json.dumps(used, ensure_ascii=False)
    body["bp_root_scale"] = scales["Root_J"][0]
    missing = sorted(scales.keys() - found)
    print(f"Body shape: {package}, {used}, Root_J={scales['Root_J'][0]:.5f}, "
          f"{len(found)}/{len(scales)} matching bone names", flush=True)
    if missing:
        print("Body shape bones absent from selected meshes: " + ", ".join(missing), flush=True)
    return applied
