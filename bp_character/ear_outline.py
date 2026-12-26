"""Prepare the game's reverse-wound outline primitives before glTF import."""
import base64
from functools import lru_cache

import numpy as np

from bp_character.face_outline import outline_material
from bp_character.hair_outline import ACCESSORY_MATERIAL, PROFILE_MATERIALS, WEIGHTS
from bp_lighting.materials import hair_extension, material_chain, material_scalar

PREFIX = "BP outline "
EAR_REGION = "_BP_EAR_REGION"
ACCESSORY_HULL = "_BP_ACCESSORY_HULL"


def ear_region(points, uv, triangles, hull_keys):
    """Flood only UV islands containing a triangle backed by the native ear shell."""
    # Copied shell vertices in the male and mirrored female exports differ by
    # a few micrometres in bind space. UV is part of the key at scalp seams.
    keys = [tuple(row) for row in np.round(np.column_stack((points, uv)), 5)]
    parents = {key: key for key in keys}

    def root(key):
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    seeds = set()
    for i, j, k in triangles:
        a, b, c = keys[i], keys[j], keys[k]
        ra, rb, rc = root(a), root(b), root(c)
        parents[rb] = parents[rc] = ra
        if a in hull_keys and b in hull_keys and c in hull_keys:
            seeds.add(a)
    islands = {root(key) for key in seeds}
    return np.array([root(key) in islands for key in keys], dtype=np.float32)


@lru_cache(maxsize=128)
def style(material):
    definition = outline_material(PREFIX + material, material_chain(material))
    width_cm = material_scalar(material, "WeightNear", None)
    power = material_scalar(material, "VertexPower", None)
    if definition is not None and width_cm is not None and width_cm > 0 and power is not None:
        return definition, width_cm / 100, power
    return None


def append_vectors(model, binary, values, *, bounds=False, indices=False):
    binary.extend(bytes(-len(binary) % 4))
    offset = len(binary)
    binary.extend(values.astype("<u4" if indices else "<f4").tobytes())
    view = len(model["bufferViews"])
    model["bufferViews"].append({"buffer": 0, "byteOffset": offset,
                                 "byteLength": len(binary) - offset, "target": 34963 if indices else 34962})
    acc = {"bufferView": view, "componentType": 5125 if indices else 5126, "count": len(values),
           "type": "SCALAR" if values.ndim == 1 else "VEC3"}
    if bounds:
        acc.update(min=values.min(0).tolist(), max=values.max(0).tolist())
    model["accessors"].append(acc)
    return len(model["accessors"]) - 1


def add_extension_shells(model, mesh, source, binary, export):
    """HairExte uses hair UVs and cannot use the equipment post pass."""
    from bp_assets.gltf_arrays import array

    name = "M_CH_Outline_har_C000"
    material = None
    for prim in list(mesh["primitives"]):
        attrs = prim["attributes"]
        if ("material" not in prim or "indices" not in prim or prim.get("mode", 4) != 4
                or prim.get("targets") or not {"POSITION", "NORMAL"} <= attrs.keys()):
            continue
        if not hair_extension(model["materials"][prim["material"]].get("name", "")):
            continue
        settings = style(name)
        if not settings and export:
            export("/Game/Character/Common/Material/Outline/" + name)
            style.cache_clear()
            settings = style(name)
        if not settings:
            from bp_assets.paths import warn
            warn(f"发饰缺少 {name} 参数，无法补全轮廓")
            return
        definition, width, power = settings
        if material is None:
            material = len(model["materials"])
            model["materials"].append(definition)
        if not binary:
            binary.extend(source)
        points = array(model, source, attrs["POSITION"])
        normals = array(model, source, attrs["NORMAL"])
        faces = array(model, source, prim["indices"]).reshape(-1, 3)
        # The matching native ahg shells use RGB (127, 255, 255).
        weights = np.ones_like(points)
        weights[:, 0] = 127 / 255
        points += normals * (weights[:, :1] * width * power)
        shell = {k: v for k, v in attrs.items() if k.startswith(("TEXCOORD_", "WEIGHTS_", "JOINTS_"))}
        shell["POSITION"] = append_vectors(model, binary, points, bounds=True)
        shell["NORMAL"] = append_vectors(model, binary, -normals)
        shell[WEIGHTS] = append_vectors(model, binary, weights)
        indices = append_vectors(model, binary, faces[:, ::-1].ravel(), indices=True)
        mesh["primitives"].append(dict(material=material, attributes=shell, indices=indices))


def _skin_rim(model, mesh, source):
    """Open skin edges in bind space, ignoring UV and normal splits."""
    from bp_assets.gltf_arrays import array

    pieces = []
    for prim in mesh["primitives"]:
        if ("indices" in prim and prim.get("mode", 4) == 4 and "material" in prim
                and "_skin_" in model["materials"][prim["material"]].get("name", "").lower()):
            points = array(model, source, prim["attributes"]["POSITION"])
            pieces.append(points[array(model, source, prim["indices"]).reshape(-1, 3)])
    if not pieces:
        return np.empty((0, 3))
    points, ids = np.unique(np.concatenate(pieces).reshape(-1, 3), axis=0, return_inverse=True)
    ids = ids.reshape(-1, 3)
    edges = np.stack((ids, np.roll(ids, -1, axis=1)), axis=-1).reshape(-1, 2)
    edges, counts = np.unique(np.sort(edges, axis=1), axis=0, return_counts=True)
    return points[np.unique(edges[counts == 1])]


def prepare_shells(model, source, *, head_back=False, static_accessory=False, accessory=False, export=None):
    from bp_character.face_surface import array

    materials = model["materials"]
    new_materials = {}
    binary = bytearray()
    accessory = accessory or static_accessory
    for mesh in model["meshes"]:
        ear_keys = set()
        rim = _skin_rim(model, mesh, source) if head_back else None
        hull_points = set()
        for prim in mesh["primitives"]:
            if "material" not in prim:
                continue
            name = materials[prim["material"]].get("name", "")
            if not name.lower().startswith("m_ch_outline_") or name.lower() == "m_ch_outline_nose_c000":
                continue
            attrs = prim["attributes"]
            settings = style(name)
            if not settings or not {"POSITION", "NORMAL"} <= attrs.keys():
                continue
            definition, width, power = settings
            positions = array(model, source, attrs["POSITION"])
            if "COLOR_0" in attrs:
                colors = array(model, source, attrs["COLOR_0"])
                weights = colors[:, :3].astype(np.float32)
                if colors.dtype.kind != "f":
                    weights /= np.iinfo(colors.dtype).max
            elif accessory and name.casefold() == ACCESSORY_MATERIAL:
                # An unpainted accessory shell has no color stream. Use white for its
                # vertex mask (full width, no depth shift), never for the ink color.
                weights = np.ones((len(positions), 3), dtype=np.float32)
            else:
                continue
            red = weights[:, :1]
            if accessory and "indices" in prim:
                # Match the original bind positions before displacing the hull.
                # Skeletal sections can share a position buffer, so only take used vertices.
                used = np.unique(array(model, source, prim["indices"]))
                hull_points.update(map(tuple, positions[used].round(5)))
            if head_back and "TEXCOORD_0" in attrs:
                uv = array(model, source, attrs["TEXCOORD_0"])
                used = np.unique(array(model, source, prim["indices"]))
                ear_keys.update(map(tuple, np.round(np.column_stack((positions[used], uv[used])), 5)))
                if len(used) and len(rim):
                    # Stop both width and depth displacement at the attachment.
                    # Allow four shell widths for the shallow return under the
                    # lobe, then taper back to the painted profile.
                    distance = np.array([np.linalg.norm(rim - p, axis=1).min() for p in positions[used]])
                    radius = max(1e-5, 4 * width * power * float(red[used].max()))
                    if distance.max() > radius:
                        fade = np.clip(distance / radius - 1, 0, 1)
                        weights[used, 0] *= fade
                        weights[used, 1] = 1 - (1 - weights[used, 1]) * fade
            positions -= array(model, source, attrs["NORMAL"]) * (red * power * width)
            if not binary:
                binary.extend(source)
            attrs["POSITION"] = append_vectors(model, binary, positions, bounds=True)
            if name.casefold() in PROFILE_MATERIALS:
                attrs[WEIGHTS] = append_vectors(model, binary, weights)
            attrs.pop("COLOR_0", None)
            if name not in new_materials:
                new_materials[name] = len(materials)
                materials.append(definition)
            prim["material"] = new_materials[name]
        if hull_points:
            for prim in mesh["primitives"]:
                attrs = prim["attributes"]
                if "POSITION" not in attrs or "material" not in prim:
                    continue
                name = materials[prim["material"]].get("name", "")
                if name.startswith(PREFIX) or name.lower().startswith("m_ch_outline_"):
                    continue
                points = array(model, source, attrs["POSITION"])
                covered = np.array([tuple(p) in hull_points for p in points.round(5)])
                if covered.any():
                    # Blender 4.4 needs the same float3 layout as the shell weights.
                    attrs[ACCESSORY_HULL] = append_vectors(model, binary, np.repeat(covered[:, None], 3, axis=1))
        elif accessory and not static_accessory:
            add_extension_shells(model, mesh, source, binary, export)
        if ear_keys:
            for prim in mesh["primitives"]:
                if "_skin_" not in materials[prim.get("material", 0)].get("name", "").lower():
                    continue
                attrs = prim["attributes"]
                mask = ear_region(array(model, source, attrs["POSITION"]),
                                  array(model, source, attrs["TEXCOORD_0"]),
                                  array(model, source, prim["indices"]).reshape(-1, 3), ear_keys)
                if mask.any():
                    # Blender 4.4 allocates custom attribute arrays in discovery order
                    # but fills them in set order. Match the hull RGB layout (float3).
                    region = np.repeat(mask[:, None], 3, axis=1)
                    attrs[EAR_REGION] = append_vectors(model, binary, region)
    if binary:
        extensions = model.setdefault("extensionsUsed", [])
        if "KHR_materials_unlit" not in extensions:
            extensions.append("KHR_materials_unlit")
        return binary
    return source


def prepare(model, folder, glove_upper=None, *, head_back=False, accessory=False, export=None):
    if len(model["buffers"]) != 1:
        return False
    source = (folder / model["buffers"][0]["uri"]).read_bytes()
    original = source
    if glove_upper:
        from bp_character.face_surface import load
        from bp_fitting.skin_boundaries import align_glove_ring
        source, vertices, gap = align_glove_ring(load(glove_upper), (model, source))
        if vertices:
            print(f"Wrist skin: aligned {vertices} bind vertices, largest correction {gap*1000:.4f} mm", flush=True)
    binary = prepare_shells(model, source, head_back=head_back, accessory=accessory, export=export)
    if binary is original:
        return False
    model["buffers"][0] = {"byteLength": len(binary),
                           "uri": "data:application/octet-stream;base64," + base64.b64encode(binary).decode("ascii")}
    return True
