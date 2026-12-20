"""Character preview controls for rotation and native outline faces."""
import re

from blender_nodes import modifier_input_path, set_modifier_input
from ear_outline import EAR_REGION, PREFIX, style
from hair_outline import PROFILE_MATERIALS, WEIGHTS, connect_displacement, read_profile
from paths import warn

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


def mark_surfaces(scene):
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
            attr.data.foreach_set("value", [p.material_index in native for p in mesh.polygons])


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
    from body_post import WEIGHTS as BODY_WEIGHTS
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
    for item in body.modifiers:
        item.show_expanded = item == modifier
