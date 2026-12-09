"""Create one editable skinned mesh while retaining each source rig's bind frame."""
import bpy
from mathutils import Vector


def join_character():
    scene = bpy.context.scene
    accessories = bpy.data.collections.new("Accessories")
    scene.collection.children.link(accessories)
    meshes = []
    for obj in list(scene.objects):
        slot = obj.get("bp_slot")
        if not slot or any(c.name.startswith("glTF_not_exported") for c in obj.users_collection):
            continue
        if slot.startswith("accessory"):
            for collection in list(obj.users_collection):
                collection.objects.unlink(obj)
            accessories.objects.link(obj)
        elif obj.type == "MESH" and len(obj.data.vertices):
            meshes.append(obj)
    if not meshes:
        raise ValueError("No character geometry")
    meshes.sort(key=lambda o: (o.get("bp_slot") != "upper", o.name))
    root = bpy.data.objects.new("Character root", None)
    scene.collection.objects.link(root)
    skeleton = bpy.data.armatures.new("Character deformation")
    proxy = bpy.data.objects.new("Character deformation", skeleton)
    scene.collection.objects.link(proxy)
    bpy.ops.object.select_all(action="DESELECT")
    proxy.select_set(True)
    bpy.context.view_layer.objects.active = proxy
    bpy.ops.object.mode_set(mode="EDIT")
    bindings = {}
    for mesh in meshes:
        rig = mesh.find_armature()
        if not rig:
            continue
        for group in mesh.vertex_groups:
            bone = rig.data.bones.get(group.name)
            if bone is None:
                continue
            key = (rig, bone.name)
            if key not in bindings:
                rest = rig.matrix_world @ bone.matrix_local
                edit = skeleton.edit_bones.new(f"bind_{len(bindings):04d}")
                edit.head = rest.translation
                edit.tail = edit.head + Vector((0, 0.025, 0))
                bindings[key] = (edit.name, rest.copy())
            group.name = bindings[key][0]
    bpy.ops.object.mode_set(mode="OBJECT")
    for (rig, name), (target, rest) in bindings.items():
        constraint = proxy.pose.bones[target].constraints.new("CHILD_OF")
        constraint.target = rig
        constraint.subtarget = name
        constraint.target_space = "CUSTOM"
        constraint.space_object = root
        constraint.owner_space = "POSE"
        constraint.inverse_matrix = rest.inverted()
    bpy.context.view_layer.update()
    count = sum(len(m.data.vertices) for m in meshes)
    bpy.ops.object.select_all(action="DESELECT")
    for mesh in meshes:
        matrix = mesh.matrix_world.copy()
        mesh.parent = None
        mesh.matrix_world = matrix
        for mod in list(mesh.modifiers):
            if mod.type != "ARMATURE":
                raise ValueError(f"Unsupported modifier on {mesh.name}: {mod.name}")
            mesh.modifiers.remove(mod)
        mesh.select_set(True)
    body = meshes[0]
    bpy.context.view_layer.objects.active = body
    if len(meshes) > 1:
        bpy.ops.object.join()
    if len(body.data.vertices) != count:
        raise ValueError("Character merge lost vertices")
    body.name = "Character"
    body["bp_slot"] = "character"
    skin = body.modifiers.new("Character skin", "ARMATURE")
    skin.object = proxy
    # Moving the body control moves accessories, source rigs and deform rig together.
    for obj in list(scene.objects):
        if obj.parent is None and (obj.get("bp_slot") or obj == proxy):
            if any(c.name.startswith("glTF_not_exported") for c in obj.users_collection):
                continue
            obj.parent = root
    return body
