"""Resolve occupied inner clothing slots from cooked player part definitions."""
from paths import unique_asset
import numpy as np
import re


SHOE_SOCK_SLOT = re.compile(r"m_ch_[fm]\d{3}_sho_socks(?:\.\d{3,})?", re.I)


def glove_opacity_mask(package, cache):
    import struct
    from part_presets import names_from_header
    from player_parts import properties

    asset = unique_asset(cache / "part-presets", package + ".uasset", companion=".uexp")
    if asset is None:
        return 0.
    fields, _ = properties(names_from_header(asset.read_bytes()), asset.with_suffix(".uexp").read_bytes())
    kind, data = fields.get("OpacityMask", (None, b""))
    if kind == "FloatProperty" and len(data) == 4:
        value, = struct.unpack("<f", data)
        if 0 < value <= 1:
            return value
    return 0.


def filter_gloved_arms(model, binary, mask):
    """Filter upper skin indices without renumbering cloth sections or source vertices."""
    import base64
    from face_surface import array

    empty = set()
    removed = 0
    if not mask or len(model["meshes"]) != 1:
        return removed, empty
    for section, prim in enumerate(model["meshes"][0]["primitives"]):
        name = model["materials"][prim["material"]]["name"]
        if not re.match(r"^M_CH_skin_[FM][0-9]{3}_bdu_", name, re.I):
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
        # Keep the opaque base skin and any triangle spanning the cutoff.
        hidden = ((alpha <= mask) & (alpha < 1.))[faces].all(axis=1)
        if not hidden.any():
            continue
        removed += int(hidden.sum())
        if hidden.all():
            empty.add(section)
            continue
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


def bind_shoe_stockings(scene, packages, cache):
    """Use the equipped garment's stocking material on authored shoe sock sections."""
    from part_presets import names_from_header
    from player_parts import properties
    from paths import warn

    targets = []
    sources = {"lower": {}, "upper": {}}
    for obj in scene.objects:
        slot = obj.get("bp_slot")
        if obj.type != "MESH" or slot not in ("lower", "upper", "shoes"):
            continue
        for index, mat in enumerate(obj.data.materials):
            if mat is None:
                continue
            if slot == "shoes":
                if SHOE_SOCK_SLOT.fullmatch(mat.name):
                    targets.append((obj.data, index))
            else:
                name = re.sub(r"\.\d{3,}$", "", mat.name).lower()
                if name.endswith("_socks"):
                    sources[slot].setdefault(name, mat)
    if not targets:
        return
    for slot, materials in sources.items():
        if not materials or slot not in packages:
            continue
        asset = unique_asset(cache / "part-presets", packages[slot] + ".uasset", companion=".uexp")
        if asset is None:
            continue
        fields, _ = properties(names_from_header(asset.read_bytes()), asset.with_suffix(".uexp").read_bytes())
        if fields.get("bIsUsingSocksMaterial") != ("BoolProperty", b"\x01"):
            continue
        if len(materials) != 1:
            warn(f"{packages[slot]} 有多个袜子材质，无法确定脚背应使用哪一个")
            return
        material = next(iter(materials.values()))
        for mesh, index in targets:
            mesh.materials[index] = material
        print(f"脚背袜面使用 {packages[slot]} 的长袜材质 {material.name}", flush=True)
        return


def _smoothstep(value):
    t = np.clip(value, 0, 1)
    return t*t*(3-2*t)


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
    from skin_boundaries import protected_inner_edges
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

def claims_underwear(asset, slot="Underwear"):
    """Read the named sublocation flag from the equipped CP, including one-piece outfits."""
    import struct
    from part_presets import fname, names_from_header

    names = names_from_header(asset.read_bytes())
    required = {"SubLocation", "StructProperty", "CharaPartsSubLocation", slot, "BoolProperty"}
    if not required.issubset(names):
        return False
    data = asset.with_suffix(".uexp").read_bytes()
    tag = fname(names, "SubLocation") + fname(names, "StructProperty")
    start = data.find(tag)
    if start < 0 or data[start+20:start+49] != bytes(4) + fname(names, "CharaPartsSubLocation") + bytes(17):
        return False
    size, = struct.unpack_from("<I", data, start+16)
    payload = data[start+49:start+49+size]
    flag = fname(names, slot) + fname(names, "BoolProperty") + bytes(8)
    return len(payload) == size and flag + bytes((1, 0)) in payload


def underwear_coverage(packages, cache):
    """Resolve the equipped sublocations before importing the extra skinned mesh."""
    import struct
    from part_presets import fname, names_from_header

    folder = cache / "part-presets"
    claims = {}
    for slot in ("lower", "upper", "shoes", "gloves", "hat"):
        package = packages.get(slot)
        if not package:
            continue
        asset = unique_asset(folder, package + ".uasset", companion=".uexp")
        if asset and asset.with_suffix(".uexp").is_file():
            try:
                for location in ("Underwear", "UnderwearUpper"):
                    if claims_underwear(asset, location):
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
                       if mat and "_skin_" not in mat.name.lower()}
        if not cloth_slots:
            continue
        if attr is None:
            attr = mesh.attributes.new("bp_covered_inner_cloth", "BOOLEAN", "FACE")
        for face in mesh.polygons:
            is_cloth = face.material_index in cloth_slots
            attr.data[face.index].value = is_cloth
            hidden += is_cloth
    return hidden


def covered_stockings(scene):
    from skin_coverage import boot_enclosed_faces, covered_faces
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
            elif "_socks" in name:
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
