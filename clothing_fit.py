"""Resolve occupied inner clothing slots from cooked player part definitions."""
from paths import unique_asset
import numpy as np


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


def mask_covered_cloth(body):
    import bpy
    group = bpy.data.node_groups.new("BP 下装遮挡", "GeometryNodeTree")
    group.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    source = group.nodes.new("NodeGroupInput")
    output = group.nodes.new("NodeGroupOutput")
    attr = group.nodes.new("GeometryNodeInputNamedAttribute")
    attr.data_type = "BOOLEAN"
    attr.inputs["Name"].default_value = "bp_covered_inner_cloth"
    cut = group.nodes.new("GeometryNodeDeleteGeometry")
    cut.domain = "FACE"
    group.links.new(source.outputs["Geometry"], cut.inputs["Geometry"])
    group.links.new(attr.outputs["Attribute"], cut.inputs["Selection"])
    group.links.new(cut.outputs["Geometry"], output.inputs["Geometry"])
    modifier = body.modifiers.new("下装遮挡内衣", "NODES")
    modifier.node_group = group
