"""Create one editable skinned mesh while retaining each source rig's bind frame."""
import re

import bpy
from mathutils import Vector


def mod_root_wrappers(rig, mesh_name=None):
    """Identify a single chain of FBX mesh nodes above the game's Root_J."""
    root = rig.data.bones.get("Root_J")
    if not root or not root.parent:
        return []
    parents = root.parent_recursive
    if any(len(b.children) != 1 for b in parents):
        return []
    names = [b.name for b in parents]
    # A replacement can retain the donor FBX name (e.g. bdu_spf on bdl_cmn).
    # UModel numbers duplicate joints by appending digits, Blender uses .001.
    if not mesh_name or not all(name.startswith(mesh_name) for name in names):
        donor = names[-1]
        if not re.fullmatch(r"SK_CH_[A-Za-z0-9_]+", donor):
            return []
        if not all(re.fullmatch(re.escape(donor) + r"(?:[0-9]+)?(?:\.[0-9]{3,})?", name)
                   for name in names):
            return []
    return names


def normalize_mod_root(rig, objects, mesh_name):
    """Drop only unweighted FBX armature wrappers above the game's Root_J."""
    names = mod_root_wrappers(rig, mesh_name)
    if not names:
        return
    meshes = [o for o in objects if o.type == "MESH" and o.find_armature() == rig]
    if not meshes:
        return
    for mesh in meshes:
        indices = {g.index for g in mesh.vertex_groups if g.name in names}
        if any(g.group in indices and g.weight > 0 for v in mesh.data.vertices for g in v.groups):
            return
    # Edit bones use armature space. Keep Root_J's bind frame and every weighted
    # child unchanged so the pose controls can share the main body's hierarchy.
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        bones = rig.data.edit_bones
        bones["Root_J"].parent = None
        for name in names:
            bones.remove(bones[name])
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    for mesh in meshes:
        for name in names:
            if group := mesh.vertex_groups.get(name):
                mesh.vertex_groups.remove(group)
    print(f"MOD {mesh_name}：合并 Root_J 上方 {len(names)} 个无权重的导入节点", flush=True)


def head_rig(scene):
    """Support older saved rigs as well as separate upper arms and torso."""
    rigs = [o for o in scene.objects if o.type == "ARMATURE"
            and o.get("bp_slot") in {"upper", "underwear_upper"} and "Head_J" in o.data.bones]
    if not rigs:
        raise ValueError("上身和内搭都缺少头部绑定骨骼 Head_J")
    return min(rigs, key=lambda o: (not o.get("bp_master_rig"), o["bp_slot"] != "upper"))


def facial_placeholders(obj):
    """Find isolated one-triangle face slots at the rig origin, below the feet."""
    mesh = obj.data
    ids = mesh.attributes.get("bp_face_vertex_id")
    bind = mesh.attributes.get("bp_makeup_bind_cm")
    if ids is None or bind is None:
        return []
    slots = {i: [] for i, mat in enumerate(mesh.materials) if mat and
             "_skin_" in mat.name.lower() and "_fac_" in mat.name.lower()}
    for face in mesh.polygons:
        if face.material_index in slots:
            slots[face.material_index].append(face)
    candidates = [list(f.vertices) for group in slots.values() if len(group) == 1
                  for f in group if len(f.vertices) == 3]
    # A second tiny triangle inside the head belongs to a different source.
    # Require both the original head-relative coordinates and the rest position.
    return [tri for tri in candidates if all(
        ids.data[i].value == 0 and bind.data[i].vector.z < -100 and
        (obj.matrix_world @ mesh.vertices[i].co).length < .02 for i in tri)]


def remove_facial_placeholders(mesh, candidates):
    if not candidates:
        return
    import bmesh
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.verts.ensure_lookup_table()
        drop = []
        for tri in candidates:
            verts = [bm.verts[i] for i in tri]
            if (all(len(v.link_faces) == 1 and len(v.link_edges) == 2 for v in verts)
                    and set(verts[0].link_faces[0].verts) == set(verts)):
                drop.extend(verts)
        if drop:
            bmesh.ops.delete(bm, geom=drop, context="VERTS")
            bm.to_mesh(mesh)
            mesh.update()
            print(f"Removed {len(drop)//3} isolated facial placeholder(s) at rig origin", flush=True)
    finally:
        bm.free()


def join_character():
    scene = bpy.context.scene
    meshes = []
    for obj in list(scene.objects):
        slot = obj.get("bp_slot")
        if not slot or any(c.name.startswith("glTF_not_exported") for c in obj.users_collection):
            continue
        if obj.type == "MESH" and len(obj.data.vertices):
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
        # CHILD_OF converts the target into owner pose space. Removing the
        # character root from the target here would cancel its scale twice.
        constraint.target_space = "WORLD"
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
    remove_facial_placeholders(body.data, facial_placeholders(body))
    body.name = "Character"
    body["bp_slot"] = "character"
    skin = body.modifiers.new("Character skin", "ARMATURE")
    skin.object = proxy
    # Moving the body control moves accessories, source rigs and deform rig together.
    for obj in list(scene.objects):
        if obj.parent is None and (obj.get("bp_slot") or obj == proxy):
            if any(c.name.startswith("glTF_not_exported") for c in obj.users_collection):
                continue
            # Face and socket rigs already inherit the root through a bone.
            # Parenting them again doubles that transform on the face and gear.
            if obj.type == "ARMATURE" and any(
                    c.type == "CHILD_OF" and c.target and c.subtarget and not c.mute
                    and c.influence == 1 for c in obj.constraints):
                continue
            obj.parent = root
    return body


def add_pose_controls(body):
    """Drive the original part rigs from a single armature in the .blend."""
    import numpy as np

    layer = bpy.context.view_layer
    proxy = next(m.object for m in body.modifiers if m.type == "ARMATURE")
    root = proxy.parent
    parts = sorted({c.target for p in proxy.pose.bones for c in p.constraints
                    if c.type == "CHILD_OF" and c.target},
                   key=lambda r: (r.get("bp_slot", "").startswith("accessory"),
                                  not r.get("bp_master_rig", r.get("bp_slot") == "upper"), r.name))

    def vertices():
        evaluated = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = evaluated.data
        points = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", points)
        return points.reshape(-1, 3)

    before = vertices()
    data = bpy.data.armatures.new("Character Pose")
    controls = bpy.data.objects.new("Character Pose", data)
    bpy.context.collection.objects.link(controls)
    controls.parent = root
    basis = root.matrix_world.inverted_safe()
    bpy.ops.object.select_all(action="DESELECT")
    controls.select_set(True)
    layer.objects.active = controls
    bpy.ops.object.mode_set(mode="EDIT")
    by_source = {}
    shared = {}
    for part in parts:
        follow = next((c for c in part.constraints if c.type == "CHILD_OF"
                       and c.target and c.subtarget), None)
        # Parents precede children, including the upper-body Head_J before the face root.
        for pose in sorted(part.pose.bones, key=lambda b: len(b.parent_recursive)):
            parent = None
            if pose.parent:
                parent = by_source[part.name, pose.parent.name]
            elif follow:
                parent = by_source.get((follow.target.name, follow.subtarget))
            key = (part.name if follow else "", parent, pose.name)
            name = shared.get(key)
            if name is None:
                # Separate accessory rigs often share Root_J and OPT names.
                slot = part.get("bp_slot", "")
                label = f"{slot}_{pose.name}" if slot.startswith("accessory") else pose.name
                edit = data.edit_bones.new(label)
                space = basis @ part.matrix_world
                edit.head = space @ pose.head
                edit.tail = space @ pose.tail
                if edit.length < 0.00001:
                    edit.tail = edit.head + Vector((0, 0.001, 0))
                edit.align_roll((space @ pose.matrix).to_3x3().col[2])
                if parent:
                    edit.parent = data.edit_bones[parent]
                edit.use_deform = False
                name = shared[key] = edit.name
            by_source[part.name, pose.name] = name
    bpy.ops.object.mode_set(mode="OBJECT")
    for part in parts:
        for pose in part.pose.bones:
            # These bones already receive their complete local pose from the
            # master part, including its controls and saved body proportions.
            if any(c.type == "COPY_TRANSFORMS" and c.target in parts and
                   c.subtarget == pose.name and not c.mute and c.influence == 1
                   for c in pose.constraints):
                continue
            link = pose.constraints.new("COPY_TRANSFORMS")
            link.name = "Character Pose"
            link.target = controls
            link.subtarget = by_source[part.name, pose.name]
            link.target_space = "LOCAL"
            link.owner_space = "LOCAL"
            link.mix_mode = "AFTER_FULL"

    controls.show_in_front = True
    data.display_type = "STICK"
    main = data.collections.new("身体与手指")
    details = data.collections.new("脸部、发型与辅助骨")
    details.is_visible = False
    for bone in data.bones:
        category = main if bone.name.endswith("_J") else details
        for old in list(bone.collections):
            old.unassign(bone)
        category.assign(bone)
    for source in [*parts, proxy]:
        source.hide_set(True)
    layer.update()
    after = vertices()
    if before.shape != after.shape or not np.allclose(before, after, atol=0.00001, rtol=0):
        raise ValueError("Character Pose changed the neutral mesh during binding")
    # Leave the mesh selected for appearance editing; the rig remains selectable.
    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    layer.objects.active = body
    body["bp_pose_controls"] = controls.name
    return controls
