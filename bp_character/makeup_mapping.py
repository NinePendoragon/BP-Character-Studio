"""Read per-pattern projection settings from the cooked creation makeup table."""
from dataclasses import dataclass
import math
import struct

from bp_assets.part_presets import names_from_header


@dataclass(frozen=True)
class Mapping:
    projected: bool = False
    scale: float = 1.0
    offset_x: float = 0.0
    offset_z: float = 0.0


@dataclass(frozen=True)
class MakeupRow:
    mask: str | None
    mapping: Mapping


def read_table(asset):
    names = names_from_header(asset.read_bytes())
    data = asset.with_suffix(".uexp").read_bytes()
    pos = 0

    def take(count):
        nonlocal pos
        if count < 0 or pos + count > len(data):
            raise ValueError("Truncated makeup table")
        start = pos
        pos += count
        return data[start:pos]

    def name():
        idx, number = struct.unpack("<ii", take(8))
        if not 0 <= idx < len(names) or number:
            raise ValueError("Invalid makeup table name")
        return names[idx]

    def fields():
        values = {}
        while (label := name()) != "None":
            kind = name()
            size, index = struct.unpack("<ii", take(8))
            if index or size < 0:
                raise ValueError("Invalid makeup property")
            if kind == "StructProperty":
                name()
                take(16)
            elif kind == "EnumProperty":
                name()
            elif kind == "BoolProperty":
                values[label] = bool(take(1)[0])
            elif kind not in {"IntProperty", "ObjectProperty", "FloatProperty", "SoftObjectProperty"}:
                raise ValueError(f"Unknown makeup property type {kind}")
            if take(1)[0]:
                take(16)
            payload = take(size)
            if label == "ProjectionScale":
                values[label], = struct.unpack("<f", payload)
            elif label == "ProjectionOffset":
                values[label] = struct.unpack("<2f", payload)
            elif label == "MaskTexture":
                idx, suffix, subpath_len = struct.unpack("<iii", payload)
                if not 0 <= idx < len(names) or suffix or subpath_len:
                    raise ValueError("Invalid makeup mask reference")
                if names[idx].startswith("/Game/"):
                    values[label] = names[idx].split(".", 1)[0]
        return values

    fields()  # UDataTable properties, followed by the optional object GUID.
    if struct.unpack("<i", take(4))[0]:
        take(16)
    count, = struct.unpack("<i", take(4))
    if not 0 < count <= len(data) // 16:
        raise ValueError("Invalid makeup row count")
    result = {}
    for _ in range(count):
        key = name().casefold()
        row = fields()
        mapping = Mapping(row.get("bProjection", False), row.get("ProjectionScale", 1.0),
                          *row.get("ProjectionOffset", (0.0, 0.0)))
        if key in result or not all(math.isfinite(x) for x in (mapping.scale, mapping.offset_x, mapping.offset_z)):
            raise ValueError(f"Invalid makeup row {key}")
        result[key] = MakeupRow(row.get("MaskTexture"), mapping)
    return result


def bind_coordinates(objects, pivot):
    import numpy as np
    for obj in objects:
        mesh = obj.data
        attr = mesh.attributes.get("bp_makeup_bind_cm")
        if attr is not None:
            continue  # Reconstructed face already carries original game bind positions.
        attr = mesh.attributes.new("bp_makeup_bind_cm", "FLOAT_VECTOR", "POINT")
        points = np.asarray([tuple(obj.matrix_world @ v.co - pivot) for v in mesh.vertices])
        points *= (100, -100, 100)
        attr.data.foreach_set("vector", np.ascontiguousarray(points, dtype=np.float32).ravel())


def projection_transform(height, radius, vertical, mapping, mirror):
    # The UE material unfolds the cylinder in cm: (angle/pi) * (radius*pi).
    # Apply row offsets before scaling. Blender's texture V grows upwards.
    scale = mapping.scale
    v_scale = scale * vertical
    return ((-scale if mirror else scale) * radius, 0.5 - scale * mapping.offset_x,
            v_scale, 0.5 - (height + mapping.offset_z) * v_scale)


def projection_node(tree, height, radius, vertical, mapping, mirror):
    """Sample the continuous head-relative angle after position interpolation."""
    attr = tree.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = "bp_makeup_bind_cm"
    xyz = tree.nodes.new("ShaderNodeSeparateXYZ")
    tree.links.new(attr.outputs["Vector"], xyz.inputs[0])
    angle = tree.nodes.new("ShaderNodeMath")
    angle.operation = "ARCTAN2"
    tree.links.new(xyz.outputs["X"], angle.inputs[0])
    tree.links.new(xyz.outputs["Y"], angle.inputs[1])
    u_scale, u_offset, v_scale, v_offset = projection_transform(height, radius, vertical, mapping, mirror)
    h = tree.nodes.new("ShaderNodeMath")
    h.operation = "MULTIPLY_ADD"
    tree.links.new(angle.outputs[0], h.inputs[0])
    h.inputs[1].default_value = u_scale
    h.inputs[2].default_value = u_offset
    v = tree.nodes.new("ShaderNodeMath")
    v.operation = "MULTIPLY_ADD"
    tree.links.new(xyz.outputs["Z"], v.inputs[0])
    v.inputs[1].default_value = v_scale
    v.inputs[2].default_value = v_offset
    out = tree.nodes.new("ShaderNodeCombineXYZ")
    tree.links.new(h.outputs[0], out.inputs["X"])
    tree.links.new(v.outputs[0], out.inputs["Y"])
    return out.outputs[0]


def bind_fade(mesh):
    import numpy as np
    attr = mesh.attributes.get("bp_makeup_fade")
    if attr is not None:
        return
    color = mesh.color_attributes.get("_BP_FACE_COLOR") or mesh.color_attributes.get("Color")
    if color is None:
        return
    rgba = np.empty((len(color.data), 4), dtype=np.float32)
    color.data.foreach_get("color", rgba.ravel())
    alpha = rgba[:, 3]
    if color.domain == "POINT":
        alpha = alpha[[loop.vertex_index for loop in mesh.loops]]
    attr = mesh.attributes.new("bp_makeup_fade", "FLOAT", "CORNER")
    attr.data.foreach_set("value", np.ascontiguousarray(alpha))
