"""Build one skinned face in body coordinates from UModel's modular surfaces."""
from collections import defaultdict
import json
import struct
from pathlib import Path
import sys
import numpy as np

HERE = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and sys.path[:1] != [str(HERE)]:
    sys.path.insert(0, str(HERE))

from character import appearances, resolve

from bp_assets.paths import mesh_file
from bp_assets.gltf_arrays import array


def load(name):
    path = mesh_file(name)
    doc = json.loads(path.read_bytes())
    binary = (path.parent / doc["buffers"][0]["uri"]).read_bytes()
    return doc, binary


def frames(doc, binary):
    skin = doc["skins"][0]
    names = [doc["nodes"][i]["name"] for i in skin["joints"]]
    inverse = array(doc, binary, skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
    return names, np.linalg.inv(inverse)


def set_joint_frames(doc, bones, transforms, conflicts, face, head):
    """Resolve shared pivots before deriving both local rest and inverse bind matrices."""
    joints = doc["skins"][0]["joints"]
    nodes = doc["nodes"]
    if conflicts:
        from bp_assets.paths import warn
        reference = {}
        if face:
            source, data = load(face)
            names, rest = frames(source, data)
            align = head @ np.linalg.inv(rest[names.index("Head_J")])
            by_node = dict(zip(source["skins"][0]["joints"], names))
            parents = {child: by_node.get(i) for i, node in enumerate(source["nodes"])
                       for child in node.get("children", [])}
            reference = {(name, parents.get(i)): align @ frame
                         for (i, name), frame in zip(by_node.items(), rest)}
        for idx in sorted(conflicts):
            name, parent = conflicts[idx]
            parent_name = nodes[joints[parent]]["name"] if parent is not None else None
            frame = reference.get((name, parent_name))
            if frame is None:
                warn(f"{name}：共享骨骼在脸部参考骨架中没有匹配的父子关系，沿用首个部件的绑定姿势")
            else:
                transforms[idx] = frame
                print(f"Shared facial bind: {name} from {face}", flush=True)
    # Children can have unique pivots even when their parent is shared. Derive
    # every local from its final parent without moving vertices in head space.
    for (_, parent), idx in bones.items():
        world = transforms[idx]
        local = world if parent is None else np.linalg.solve(transforms[parent], world)
        nodes[joints[idx]]["matrix"] = local.T.flatten().tolist()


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


def build(save, output, parts=None, adjustments=None, neutral=None, orbital_packages=None, bind_points=None, lid_points=None, expression_nodes=None, *, nose_points=None, ink_points=None):
    appearance = appearances(save)[0] if save is not None else {}
    if parts is None:
        parts, _ = resolve(appearance)
    from bp_assets.player_parts import torso_slot
    names, matrices = frames(*load(parts[torso_slot(parts)]))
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

    from bp_lighting.materials import material_double_sided, material_chain
    from bp_character.face_seams import join_patches, match_nose_patch_rim
    from bp_character.face_outline import detail_indices, outline_material
    from bp_character.ear_outline import PREFIX, prepare_shells
    from bp_character.hair_outline import WEIGHTS
    lash_faces = 0
    skin_pieces = defaultdict(list)
    lid_masks, nose_masks, ink_masks = {}, {}, {}
    bones = {}
    transforms = []
    conflicts = {}
    for slot in ("line", "eye", "nose", "mouth", "brow"):
        src, data = load(parts[slot])
        extra = {}
        if slot in (orbital_packages or {}):
            from bp_character.orbital_weights import source_weights
            from bp_assets.paths import warn
            try:
                package = orbital_packages[slot]
                extra = source_weights(src, data, package.with_suffix(".uexp").read_bytes(),
                                       package.read_bytes() if slot in ("eye", "mouth") else None)
            except (OSError, ValueError, IndexError, struct.error) as exc:
                warn(f"{parts[slot]}：无法恢复原始面部骨骼权重，沿用 glTF 权重（{exc}）")
            if extra:
                restored = sum(np.count_nonzero(w[:, 4:].any(axis=1)) for _, w in extra.values())
                print(f"{parts[slot]}: restored native skin weights on {restored} vertices", flush=True)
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
                node = len(doc["nodes"])
                doc["nodes"].append({"name": name, "children": []})
                doc["skins"][0]["joints"].append(node)
                doc["nodes"][1 if parent is None else doc["skins"][0]["joints"][parent]]["children"].append(node)
            elif not np.allclose(transforms[idx], world, atol=0.0001):
                conflicts[idx] = key
            remap.append(idx)
        for section, prim in enumerate(src["meshes"][0]["primitives"]):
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
                kind = acc["type"]
                if key == "POSITION":
                    if slot == "eye":
                        from bp_character.eyelid_fit import fit_eye_corners
                        indices = fit_eye_corners(parts[slot], material, v, indices)
                    v[:] = v @ align[:3,:3].T + align[:3,3]
                elif key in ("NORMAL","TANGENT"):
                    v[:,:3] = v[:,:3] @ align[:3,:3].T
                elif key in ("JOINTS_0", "JOINTS_1"):
                    v = np.asarray(remap, dtype="<u2")[v]
                    component = 5123
                elif key in ("COLOR_0", WEIGHTS):
                    # Blender 4.4 allocates custom attribute buffers in discovery order
                    # but fills them in set order. Transport both as float4, keeping
                    # the two named masks independent of the glTF base color.
                    if key == "COLOR_0":
                        key = "_BP_FACE_COLOR"
                    if acc.get("normalized"):
                        v = v.astype("<f4") / np.iinfo(v.dtype).max
                    else:
                        v = v.astype("<f4", copy=False)
                    if kind == "VEC3":
                        v = np.pad(v, ((0, 0), (0, 1)), constant_values=1)
                    kind, component = "VEC4", 5126
                values[key] = v
                formats[key] = (kind, component, bool(acc.get("normalized") and component != 5126))
            if section in extra:
                game_joints, weights = extra[section]
                values.update(WEIGHTS_0=weights[:, :4], WEIGHTS_1=weights[:, 4:],
                              JOINTS_0=np.asarray(remap, dtype="<u2")[game_joints[:, :4]],
                              JOINTS_1=np.asarray(remap, dtype="<u2")[game_joints[:, 4:]])
                formats.update(WEIGHTS_0=("VEC4", 5121, True), WEIGHTS_1=("VEC4", 5121, True),
                               JOINTS_1=("VEC4", 5123, False))
            if skin:
                values["_NOSE"] = np.zeros(len(values["POSITION"]), dtype="<f4")
                if slot == "nose":
                    matched = match_nose_patch_rim(values, indices, coverage=values["_NOSE"])
                    if matched:
                        print(f"{parts[slot]}：鼻尖肤色片边缘 {matched} 个顶点已匹配底层皮肤法线", flush=True)
                # Extra influences do not split the shared skin into separate primitives.
                layout = tuple(sorted((k, f) for k, f in formats.items() if k not in ("JOINTS_1", "WEIGHTS_1")))
                if slot == "eye":
                    from bp_character.eyelid_fit import upper_lid_shading
                    joint_names = [doc["nodes"][j]["name"] for j in doc["skins"][0]["joints"]]
                    values["_LID"] = upper_lid_shading(values, indices, joint_names)
                else:
                    values["_LID"] = np.zeros(len(values["POSITION"]), dtype="<f4")
                skin_pieces[material, layout].append((slot, values, indices))
                continue
            for key, v in values.items():
                kind, component, normalized = formats[key]
                attrs[key] = append(v, kind, component, key == "POSITION")
                if normalized:
                    doc["accessors"][-1]["normalized"] = True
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
                if material.startswith(PREFIX) and slot in ("line", "mouth"):
                    # Jaw and mouth share one outline material but come from
                    # distinct source parts. Keep that identity across joins.
                    ink_masks[len(doc["meshes"][0]["primitives"])] = -1 if slot == "line" else -2
                doc["meshes"][0]["primitives"].append({
                    "attributes": attrs,
                    "indices": append(group, "SCALAR", src["accessors"][index_accessor]["componentType"]),
                    "material": material_index,
                })
    for (material, layout), patches in skin_pieces.items():
        if any("JOINTS_1" in values for _, values, _ in patches):
            layout += (("JOINTS_1", ("VEC4", 5123, False)), ("WEIGHTS_1", ("VEC4", 5121, True)))
            for _, values, _ in patches:
                if "JOINTS_1" not in values:
                    n = len(values["POSITION"])
                    values["JOINTS_1"] = np.zeros((n, 4), dtype="<u2")
                    values["WEIGHTS_1"] = np.zeros((n, 4), dtype="u1")
        values, indices, shared = join_patches(patches)
        section = len(doc["meshes"][0]["primitives"])
        lid_masks[section] = values.pop("_LID")
        nose_masks[section] = values.pop("_NOSE")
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
    set_joint_frames(doc, bones, transforms, conflicts, parts.get("face"), head)
    if expression_nodes is not None:
        from copy import deepcopy
        expression_nodes.extend(deepcopy(doc["nodes"]))
    ibm = np.linalg.inv(np.asarray(transforms)).transpose(0,2,1).astype("<f4").reshape(-1,16)
    doc["skins"][0]["inverseBindMatrices"] = append(ibm,"MAT4",5126)
    if adjustments is not None or neutral:
        from bp_character.face_shape import apply_poses
        changed = apply_poses(doc["nodes"], appearance, adjustments, neutral)
        print(f"Face angles: eye={appearance.get('eye_angle', 0)}, brow={appearance.get('eyebrow_angle', 0)}, "
              f"{len(changed)} matching pose tracks", flush=True)
    for node in doc["nodes"]:
        if node.get("children") == []:
            del node["children"]
    if bind_points is not None or lid_points is not None or nose_points is not None or ink_points is not None:
        # The glTF importer emits one vertex for each used index, in ascending
        # order within each primitive when merge_vertices is disabled.
        for i, prim in enumerate(doc["meshes"][0]["primitives"]):
            used = np.unique(array(doc, buf, prim["indices"]))
            if lid_points is not None:
                lid_points.append(lid_masks[i][used] if i in lid_masks else np.zeros(len(used), dtype="<f4"))
            if ink_points is not None:
                ink_points.append(np.full(len(used), ink_masks.get(i, 0), dtype="<f4"))
            if nose_points is not None:
                nose_points.append(nose_masks[i][used] if i in nose_masks else np.zeros(len(used), dtype="<f4"))
            if bind_points is None:
                continue
            positions = array(doc, buf, prim["attributes"]["POSITION"])[used]
            relative = positions - head[:3, 3]
            bind_points.append((relative[:, [0, 2, 1]] * 100).astype("<f4"))
    buf.extend(bytes(-len(buf)%4))
    doc["buffers"] = [{"byteLength":len(buf)}]
    meta = json.dumps(doc,separators=(",",":")).encode()
    meta += b" " * (-len(meta)%4)
    output.write_bytes(struct.pack("<4sII",b"glTF",2,28+len(meta)+len(buf))+struct.pack("<I4s",len(meta),b"JSON")+meta+
                       struct.pack("<I4s",len(buf),b"BIN\0")+buf)
    return lash_faces


if __name__ == "__main__":
    build(HERE.parent/"data/state/personal_new.json", HERE/"BP-face-surface.glb")
