"""Character preview controls for rotation and native outline faces."""
import re

from bp_lighting.blender_nodes import modifier_input_path, set_modifier_input
from bp_character.ear_outline import EAR_REGION, PREFIX, style
from bp_character.hair_outline import PROFILE_MATERIALS, WEIGHTS, connect_displacement, read_profile
from bp_assets.paths import warn

NATIVE = "bp_native_outline"


def ink_shader(mat, rgb, profile=None):
    # Inverted hulls must disappear on their camera-facing outside wall.
    mat.diffuse_color = (*rgb, 1)
    mat.use_backface_culling = True
    mat.use_backface_culling_shadow = True
    mat.use_transparent_shadow = True
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    ink = tree.nodes.new("ShaderNodeEmission")
    ink.inputs["Color"].default_value = (*rgb, 1)
    transparent = tree.nodes.new("ShaderNodeBsdfTransparent")
    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    rays = tree.nodes.new("ShaderNodeLightPath")
    hide = tree.nodes.new("ShaderNodeMath")
    hide.operation = "MAXIMUM"
    tree.links.new(geometry.outputs["Backfacing"], hide.inputs[0])
    tree.links.new(rays.outputs["Is Shadow Ray"], hide.inputs[1])
    mix = tree.nodes.new("ShaderNodeMixShader")
    tree.links.new(hide.outputs[0], mix.inputs[0])
    tree.links.new(ink.outputs[0], mix.inputs[1])
    tree.links.new(transparent.outputs[0], mix.inputs[2])
    tree.links.new(mix.outputs[0], out.inputs["Surface"])
    if profile is not None:
        connect_displacement(mat, out, geometry, profile)


def mark_surfaces(scene, *, preserve_lips=False):
    prepared = set()
    for obj in scene.objects:
        slot = obj.get("bp_slot")
        if obj.type != "MESH" or not slot:
            continue
        mesh = obj.data
        native = {i for i, mat in enumerate(mesh.materials) if mat and mat.name.startswith(PREFIX)}
        for i in native:
            mat = mesh.materials[i]
            if mat not in prepared:
                name = re.sub(r"\.\d{3}$", "", mat.name[len(PREFIX):])
                definition, _, _ = style(name)
                rgb = definition["pbrMetallicRoughness"]["baseColorFactor"][:3]
                profile = None
                if name.casefold() in PROFILE_MATERIALS:
                    if mesh.attributes.get(WEIGHTS) is None:
                        raise ValueError(f"{name} 导入时丢失了游戏描边顶点权重")
                    profile = read_profile(name)
                    if profile is None:
                        warn(f"{name} 缺少距离或深度参数，使用近景描边")
                ink_shader(mat, rgb, profile)
                prepared.add(mat)

        if native:
            attr = mesh.attributes.get(NATIVE) or mesh.attributes.new(NATIVE, "BOOLEAN", "FACE")
            # The lip hull covers the teeth at rest. It shares a material
            # with the jaw, so use the original section tags from repair_face.
            regions = mesh.attributes.get("bp_face_regions") if preserve_lips else None
            flags = [p.material_index in native and
                     (regions is None or regions.data[p.vertices[0]].vector.z > -1.5)
                     for p in mesh.polygons]
            attr.data.foreach_set("value", flags)


def count_outline_faces(mesh):
    attr = mesh.attributes.get(NATIVE)
    if attr is None:
        return 0
    import numpy as np
    flags = np.empty(len(attr.data), dtype=np.bool_)
    attr.data.foreach_get("value", flags)
    return int(np.count_nonzero(flags))


def _add_turn_slider(tree):
    # A factor gives Blender a filled slider. Expose degrees so dragging and
    # typing an angle both work regardless of the scene's rotation units.
    angle = tree.interface.new_socket(name="旋转 °", in_out="INPUT", socket_type="NodeSocketFloat")
    angle.subtype = "FACTOR"
    angle.min_value, angle.max_value = -180., 180.
    angle.default_value = 0.
    angle.force_non_field = True
    angle.description = "水平旋转整个角色，输入 0 恢复原朝向。仅用于 Blender 预览和渲染"
    # Blender dims unused inputs even when a driver reads them. Forward the
    # scalar without writing an attribute or transforming the mesh a second time.
    out = tree.interface.new_socket(name="Turn angle", in_out="OUTPUT", socket_type="NodeSocketFloat")
    out.hide_in_modifier = True
    return angle, out


def _outline_scale(key):
    import os
    import math
    try:
        scale = float(os.environ.get(key, "1"))
    except ValueError:
        return 1.
    return min(2., max(0., scale)) if math.isfinite(scale) else 1.


def _outline_part(mat):
    name = mat.name.lower()
    if ("_fac_" in name or "_acc_" in name or mat.get("bp_embedded_accessory")
            or mat.get("bp_accessory_family") or mat.get("bp_glasses")):
        return None
    if "_skin_" in name and "_sock" not in name and not mat.get("bp_sock_dye"):
        return "skin"
    return "cloth"


def add_width_controls(body, modifier):
    """Drive just the width input of body AOVs. Do not edit UVs or the face mask."""
    from bp_character.body_post import CONTROL
    tree = modifier.node_group
    source = next(n for n in tree.nodes if n.type == "GROUP_INPUT")
    output = next(n for n in tree.nodes if n.type == "GROUP_OUTPUT")
    paths = {}
    for part, name, key, hint in (
        ("skin", "身体描边粗细", "BP_SKIN_OUTLINE_SCALE", "调整身体皮肤的描边，不影响五官和头发"),
        ("cloth", "服装描边粗细", "BP_CLOTH_OUTLINE_SCALE", "调整衣服、手套和鞋帽的描边，不影响独立饰品"),
    ):
        socket = tree.interface.new_socket(name=name, in_out="INPUT", socket_type="NodeSocketFloat")
        socket.subtype = "FACTOR"
        socket.min_value, socket.max_value, socket.default_value = 0., 2., 1.
        socket.force_non_field = True
        socket.description = hint + "。0 关闭，1 原版，2 双倍"
        # Keep the slider editable even though the AOV consumes it via a driver.
        out = tree.interface.new_socket(name=part + " width", in_out="OUTPUT", socket_type="NodeSocketFloat")
        out.hide_in_modifier = True
        tree.links.new(source.outputs[name], output.inputs[out.name])
        set_modifier_input(modifier, socket.identifier, _outline_scale(key))
        paths[part] = modifier_input_path(modifier, socket.identifier)

    for mat in set(body.data.materials):
        if not mat or not mat.use_nodes:
            continue
        part = _outline_part(mat)
        if not part:
            continue
        graph = mat.node_tree
        aov = next((n for n in graph.nodes if n.bl_idname == "ShaderNodeOutputAOV"
                    and n.aov_name == CONTROL), None)
        if not aov or not aov.inputs["Color"].is_linked:
            continue
        packed = aov.inputs["Color"].links[0].from_node
        width = packed.inputs[0]
        scale = graph.nodes.new("ShaderNodeMath")
        scale.operation = "MULTIPLY"
        scale.name = "BP outline scale"
        scale.label = "身体描边粗细" if part == "skin" else "服装描边粗细"
        scale["bp_outline_part"] = part
        scale.parent = packed.parent
        scale.location = (packed.location.x, packed.location.y + 320)
        graph.links.new(width.links[0].from_socket, scale.inputs[0])
        graph.links.new(scale.outputs[0], width)
        scale.inputs[1].default_value = 1.
        driver = scale.inputs[1].driver_add("default_value").driver
        driver.type = "AVERAGE"
        var = driver.variables.new()
        var.type = "SINGLE_PROP"
        var.targets[0].id = body
        var.targets[0].data_path = paths[part]


def add_outline_switch(body, enabled, *, turn_root=None):
    import bpy

    tree = bpy.data.node_groups.new("BP 角色控制", "GeometryNodeTree")
    tree.is_modifier = True
    interface = tree.interface
    interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    option = interface.new_socket(name="启用描边", in_out="INPUT", socket_type="NodeSocketBool")
    option.default_value = enabled
    interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    if turn_root is not None:
        angle, angle_output = _add_turn_slider(tree)
    nodes = tree.nodes
    link = tree.links.new
    source = nodes.new("NodeGroupInput")
    output = nodes.new("NodeGroupOutput")
    if turn_root is not None:
        link(source.outputs[angle.name], output.inputs[angle_output.name])

    native = nodes.new("GeometryNodeInputNamedAttribute")
    native.data_type = "BOOLEAN"
    native.inputs["Name"].default_value = NATIVE

    clean = nodes.new("GeometryNodeDeleteGeometry")
    clean.domain = "FACE"
    link(source.outputs["Geometry"], clean.inputs["Geometry"])
    link(native.outputs["Attribute"], clean.inputs["Selection"])
    switch = nodes.new("GeometryNodeSwitch")
    switch.input_type = "GEOMETRY"
    link(source.outputs[option.name], switch.inputs["Switch"])
    off_geometry = clean.outputs["Geometry"]
    from bp_character.body_post import WEIGHTS as BODY_WEIGHTS
    if body.data.attributes.get(EAR_REGION) is not None:
        # Preserve the ear's skin mask in Y. A second shader attribute can
        # displace the face normal on meshes near EEVEE's attribute limit.
        region = nodes.new("GeometryNodeInputNamedAttribute")
        region.data_type = "FLOAT_VECTOR"
        region.inputs["Name"].default_value = EAR_REGION
        gate = nodes.new("ShaderNodeVectorMath")
        gate.operation = "MULTIPLY"
        gate.inputs[1].default_value = (0., 1., 1.)
        link(region.outputs["Attribute"], gate.inputs[0])
        store = nodes.new("GeometryNodeStoreNamedAttribute")
        store.data_type = "FLOAT_VECTOR"
        store.domain = "POINT"
        store.inputs["Name"].default_value = EAR_REGION
        link(off_geometry, store.inputs["Geometry"])
        link(gate.outputs[0], store.inputs["Value"])
        off_geometry = store.outputs["Geometry"]
    if body.data.attributes.get(BODY_WEIGHTS) is not None:
        remove = nodes.new("GeometryNodeRemoveAttribute")
        remove.inputs["Name"].default_value = BODY_WEIGHTS
        link(off_geometry, remove.inputs["Geometry"])
        off_geometry = remove.outputs["Geometry"]
    link(off_geometry, switch.inputs["False"])
    link(source.outputs["Geometry"], switch.inputs["True"])
    link(switch.outputs["Output"], output.inputs["Geometry"])
    modifier = body.modifiers.new("角色控制", "NODES")
    modifier.node_group = tree
    set_modifier_input(modifier, option.identifier, bool(enabled))
    if turn_root is not None:
        # Leave ordinary rotation channels free for manual posing and animation.
        driver = turn_root.driver_add("delta_rotation_euler", 2).driver
        var = driver.variables.new()
        var.type = "SINGLE_PROP"
        var.name = "bp_turn_degrees"
        var.targets[0].id = body
        var.targets[0].data_path = modifier_input_path(modifier, angle.identifier)
        driver.expression = "radians(bp_turn_degrees)"
    if body.data.attributes.get(BODY_WEIGHTS) is not None:
        add_width_controls(body, modifier)
    for item in body.modifiers:
        item.show_expanded = item == modifier
