"""Prepare the game's reverse-wound outline primitives before glTF import."""
import base64
from functools import lru_cache

import numpy as np

from face_outline import outline_material
from hair_outline import HAIR_MATERIAL, WEIGHTS
from materials import material_chain, material_scalar

PREFIX = "BP outline "


@lru_cache(maxsize=128)
def style(material):
    definition = outline_material(PREFIX + material, material_chain(material))
    width_cm = material_scalar(material, "WeightNear", None)
    power = material_scalar(material, "VertexPower", None)
    if definition is not None and width_cm is not None and width_cm > 0 and power is not None:
        return definition, width_cm / 100, power
    return None


def append_vectors(model, binary, values, *, bounds=False):
    binary.extend(bytes(-len(binary) % 4))
    offset = len(binary)
    binary.extend(values.astype("<f4").tobytes())
    view = len(model["bufferViews"])
    model["bufferViews"].append({"buffer": 0, "byteOffset": offset,
                                 "byteLength": len(binary) - offset, "target": 34962})
    acc = {"bufferView": view, "componentType": 5126, "count": len(values), "type": "VEC3"}
    if bounds:
        acc.update(min=values.min(0).tolist(), max=values.max(0).tolist())
    model["accessors"].append(acc)
    return len(model["accessors"]) - 1


def prepare_shells(model, source):
    from face_surface import array

    materials = model["materials"]
    new_materials = {}
    binary = bytearray()
    for mesh in model["meshes"]:
        for prim in mesh["primitives"]:
            if "material" not in prim:
                continue
            name = materials[prim["material"]].get("name", "")
            if not name.lower().startswith("m_ch_outline_") or name.lower() == "m_ch_outline_nose_c000":
                continue
            attrs = prim["attributes"]
            settings = style(name)
            if not settings or not {"POSITION", "NORMAL", "COLOR_0"} <= attrs.keys():
                continue
            definition, width, power = settings
            colors = array(model, source, attrs["COLOR_0"])
            weights = colors[:, :3].astype(np.float32)
            if colors.dtype.kind != "f":
                weights /= np.iinfo(colors.dtype).max
            red = weights[:, :1]
            positions = array(model, source, attrs["POSITION"])
            positions -= array(model, source, attrs["NORMAL"]) * (red * power * width)
            if not binary:
                binary.extend(source)
            attrs["POSITION"] = append_vectors(model, binary, positions, bounds=True)
            if name.casefold() == HAIR_MATERIAL:
                attrs[WEIGHTS] = append_vectors(model, binary, weights)
            del attrs["COLOR_0"]
            if name not in new_materials:
                new_materials[name] = len(materials)
                materials.append(definition)
            prim["material"] = new_materials[name]
    if binary:
        extensions = model.setdefault("extensionsUsed", [])
        if "KHR_materials_unlit" not in extensions:
            extensions.append("KHR_materials_unlit")
        return binary
    return source


def prepare(model, folder, glove_upper=None):
    if len(model["buffers"]) != 1:
        return False
    source = (folder / model["buffers"][0]["uri"]).read_bytes()
    original = source
    if glove_upper:
        from face_surface import load
        from skin_boundaries import align_glove_ring
        source, vertices, gap = align_glove_ring(load(glove_upper), (model, source))
        if vertices:
            print(f"Wrist skin: aligned {vertices} bind vertices, largest correction {gap*1000:.4f} mm", flush=True)
    binary = prepare_shells(model, source)
    if binary is original:
        return False
    model["buffers"][0] = {"byteLength": len(binary),
                           "uri": "data:application/octet-stream;base64," + base64.b64encode(binary).decode("ascii")}
    return True
