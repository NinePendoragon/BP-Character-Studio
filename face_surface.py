"""Build one skinned face in body coordinates from UModel's modular surfaces."""
from collections import defaultdict
import json
import struct
from pathlib import Path
import numpy as np
from character import appearances, resolve

HERE = Path(__file__).resolve().parent
from paths import CACHE


def load(name):
    path = next(CACHE.rglob(name + ".gltf"))
    doc = json.loads(path.read_bytes())
    binary = (path.parent / doc["buffers"][0]["uri"]).read_bytes()
    return doc, binary


def array(doc, binary, index):
    a = doc["accessors"][index]
    v = doc["bufferViews"][a["bufferView"]]
    dtype = {5126: "<f4", 5125: "<u4", 5123: "<u2", 5121: "u1"}[a["componentType"]]
    width = {"MAT4": 16, "SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
    step = np.dtype(dtype).itemsize
    return np.ndarray((a["count"], width), dtype, buffer=binary,
                      offset=v.get("byteOffset", 0) + a.get("byteOffset", 0),
                      strides=(v.get("byteStride", width * step), step)).copy()


def frames(doc, binary):
    skin = doc["skins"][0]
    names = [doc["nodes"][i]["name"] for i in skin["joints"]]
    inverse = array(doc, binary, skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
    return names, np.linalg.inv(inverse)


def lash_index_groups(indices):
    """Give the reverse winding its own glTF primitive so Blender retains both faces."""
    faces = indices.reshape(-1, 3)
    windings = {}
    reverse = np.zeros(len(faces), dtype=bool)
    for i, tri in enumerate(faces):
        a, b, c = map(int, tri)
        key = tuple(sorted((a, b, c)))
        winding = (a > b) ^ (b > c) ^ (c > a)
        reverse[i] = windings.setdefault(key, winding) != winding
    if reverse.any():
        return [faces[~reverse].reshape(-1, 1), faces[reverse].reshape(-1, 1)]
    return [indices]


def build(save, output, parts=None, adjustments=None):
    appearance = appearances(save)[0] if save is not None else {}
    if parts is None:
        parts, _ = resolve(appearance)
    names, matrices = frames(*load(parts["upper"]))
    head = matrices[names.index("Head_J")]
    buf = bytearray()
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0, 1]}],
           "nodes": [{"name": "BP_Face_Surface", "mesh": 0, "skin": 0},
                     {"name": "BP_Face_Rig", "children": []}],
           "meshes": [{"name": "BP_Face_Surface", "extras": {"bp_face_surface": True}, "primitives": []}],
           "skins": [{"joints": [], "skeleton": 1}], "materials": [], "accessors": [], "bufferViews": []}
    def append(values, kind, component, bounds=False):
        buf.extend(bytes(-len(buf) % 4))
        index = len(doc["accessors"])
        acc = {"bufferView": index, "componentType": component, "count": len(values), "type": kind}
        if bounds:
            acc.update(min=values.min(axis=0).tolist(), max=values.max(axis=0).tolist())
        doc["accessors"].append(acc)
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(buf), "byteLength": values.nbytes})
        buf.extend(values.tobytes())
        return index

    from materials import material_double_sided, material_chain
    from face_seams import join_patches
    from face_outline import detail_indices, outline_material
    from ear_outline import PREFIX, prepare_shells
    lash_faces = 0
    skin_pieces = defaultdict(list)
    bones = {}
    transforms = []
    for slot in ("line", "eye", "nose", "mouth", "brow"):
        src, data = load(parts[slot])
        data = prepare_shells(src, data)
        names, rest = frames(src, data)
        align = head @ np.linalg.inv(rest[names.index("Head_J")])
        joints = src["skins"][0]["joints"]
        parents = {child: i for i, n in enumerate(src["nodes"]) for child in n.get("children", [])}
        remap = []
        for j, name in enumerate(names):
            world = align @ rest[j]
            parent_node = parents.get(joints[j])
            parent = remap[joints.index(parent_node)] if parent_node in joints else None
            key = (name, parent)
            idx = bones.get(key)
            if idx is None:
                idx = len(transforms)
                bones[key] = idx
                transforms.append(world)
                local = world if parent is None else np.linalg.solve(transforms[parent], world)
                node = len(doc["nodes"])
                doc["nodes"].append({"name": name, "matrix": local.T.flatten().tolist(), "children": []})
                doc["skins"][0]["joints"].append(node)
                doc["nodes"][1 if parent is None else doc["skins"][0]["joints"][parent]]["children"].append(node)
            elif not np.allclose(transforms[idx], world, atol=0.0001):
                raise ValueError("Incompatible facial bind frame: " + name)
            remap.append(idx)
        for prim in src["meshes"][0]["primitives"]:
            material = src["materials"][prim["material"]]["name"]
            index_accessor = prim["indices"]
            indices = array(src, data, index_accessor)
            detail = material == "M_CH_Outline_nose_C000"
            if detail:
                indices = detail_indices(src, data, prim, indices, appearance)
                if not len(indices):
                    continue
            elif "outline" in material.lower() and not material.startswith(PREFIX):
                continue
            matnames = [m["name"] for m in doc["materials"]]
            if material not in matnames:
                color = [1, 1, 1, 1]
                two_sided = material_double_sided(material, src["materials"][prim["material"]].get("doubleSided", False))
                if material.startswith(PREFIX):
                    definition = src["materials"][prim["material"]]
                    doc["extensionsUsed"] = ["KHR_materials_unlit"]
                elif detail:
                    definition = outline_material(material, material_chain(material))
                    if definition is None:
                        print(f"Missing outline material properties: {material}", flush=True)
                        continue
                    doc["extensionsUsed"] = ["KHR_materials_unlit"]
                else:
                    definition = {"name": material, "doubleSided": two_sided, "pbrMetallicRoughness":
                                  {"baseColorFactor": color, "metallicFactor": 0, "roughnessFactor": 0.8}}
                doc["materials"].append(definition)
            attrs = {}
            values = {}
            formats = {}
            skin = "_skin_" in material.lower()
            for key, ai in prim["attributes"].items():
                v = array(src, data, ai)
                acc = src["accessors"][ai]
                component = acc["componentType"]
                if key == "POSITION":
                    v[:] = v @ align[:3,:3].T + align[:3,3]
                elif key in ("NORMAL","TANGENT"):
                    v[:,:3] = v[:,:3] @ align[:3,:3].T
                elif key == "JOINTS_0":
                    v = np.asarray(remap, dtype="<u2")[v]
                    component = 5123
                elif key == "COLOR_0":
                    # Preserve the game shader mask as data, independent of glTF base color.
                    key = "_BP_FACE_COLOR"
                    if acc.get("normalized"):
                        v = v.astype("<f4") / np.iinfo(v.dtype).max
                        component = 5126
                if skin:
                    values[key] = v
                    formats[key] = (acc["type"], component, bool(acc.get("normalized") and component != 5126))
                    continue
                attrs[key] = append(v, acc["type"], component, key == "POSITION")
                if acc.get("normalized") and component != 5126:
                    doc["accessors"][-1]["normalized"] = True
            if skin:
                layout = tuple(sorted(formats.items()))
                skin_pieces[material, layout].append((slot, values, indices))
                continue
            groups = [indices]
            if "eyelash" in material.lower():
                groups = lash_index_groups(indices)
                for group in groups:
                    # Blender also removes genuinely degenerate and same-winding duplicate faces.
                    triangles = np.sort(group.reshape(-1, 3), axis=1)
                    valid = (triangles[:, 0] != triangles[:, 1]) & (triangles[:, 1] != triangles[:, 2])
                    lash_faces += len(np.unique(triangles[valid], axis=0))
            material_index = [m["name"] for m in doc["materials"]].index(material)
            for group in groups:
                doc["meshes"][0]["primitives"].append({
                    "attributes": attrs,
                    "indices": append(group, "SCALAR", src["accessors"][index_accessor]["componentType"]),
                    "material": material_index,
                })
    for (material, layout), patches in skin_pieces.items():
        values, indices, shared = join_patches(patches)
        attrs = {}
        for key, (kind, component, normalized) in layout:
            if key not in values:
                continue
            attrs[key] = append(values[key], kind, component, key == "POSITION")
            if normalized:
                doc["accessors"][-1]["normalized"] = True
        mat_index = next(i for i, m in enumerate(doc["materials"]) if m["name"] == material)
        doc["meshes"][0]["primitives"].append({
            "attributes": attrs, "indices": append(indices, "SCALAR", 5125), "material": mat_index,
        })
        print(f"Facial skin {material}: {shared} shared boundary vertices", flush=True)
    ibm = np.linalg.inv(np.asarray(transforms)).transpose(0,2,1).astype("<f4").reshape(-1,16)
    doc["skins"][0]["inverseBindMatrices"] = append(ibm,"MAT4",5126)
    if adjustments is not None:
        from face_shape import apply_poses
        changed = apply_poses(doc["nodes"], appearance, adjustments)
        print(f"Face angles: eye={appearance.get('eye_angle', 0)}, brow={appearance.get('eyebrow_angle', 0)}, "
              f"{len(changed)} matching pose tracks", flush=True)
    for node in doc["nodes"]:
        if node.get("children") == []:
            del node["children"]
    buf.extend(bytes(-len(buf)%4))
    doc["buffers"] = [{"byteLength":len(buf)}]
    meta = json.dumps(doc,separators=(",",":")).encode()
    meta += b" " * (-len(meta)%4)
    output.write_bytes(struct.pack("<4sII",b"glTF",2,28+len(meta)+len(buf))+struct.pack("<I4s",len(meta),b"JSON")+meta+
                       struct.pack("<I4s",len(buf),b"BIN\0")+buf)
    return lash_faces


if __name__ == "__main__":
    build(HERE.parent/"data/state/personal_new.json", HERE/"BP-face-surface.glb")
