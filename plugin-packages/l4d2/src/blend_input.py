# SPDX-License-Identifier: GPL-3.0-only
"""Read the packed character from a .blend in the local Blender process.

Adapted 2026-12-15 from BP Character Studio v0.1.3. See NOTICE.txt.
Only the mesh, binding and UV routines needed by the L4D2 converter live here.
"""
from collections import defaultdict
import json
import re

import bpy
import numpy as np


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


def solver_object(tree):
    """Version 6 files can lose modifier ID properties when Blender reloads them."""
    if tree is None:
        return None
    for node in tree.nodes:
        if node.bl_idname == "GeometryNodeObjectInfo":
            obj = node.inputs["Object"].default_value
            if obj and obj.get("bp_nvcloth_config") and obj.get("bp_clothing_asset"):
                return obj
    return None


def active_cloth_modifiers(body):
    # Armature and other built-in modifiers can reject all ID-property reads.
    return [mod for mod in body.modifiers if mod.type == "NODES" and mod.show_viewport
            and (mod.get("bp_clothing_asset") or solver_object(getattr(mod, "node_group", None)))]


def select(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def human_names():
    humanoid = {"Hip_J":"Hips", "Spine1_J":"Spine", "Spine2_J":"Chest",
                "Spine3_J":"UpperChest", "Neck_J":"Neck", "Head_J":"Head"}
    limbs = {"UpLeg":"UpperLeg", "Leg":"LowerLeg", "Foot":"Foot", "Toe":"Toes",
             "Clavicle":"Shoulder", "Arm":"UpperArm", "ForeArm":"LowerArm", "Wrist":"Hand"}
    for prefix, side in (("L", "Left"), ("R", "Right")):
        for bp, unity in limbs.items():
            humanoid[f"{prefix}_{bp}_J"] = side + unity
        for finger in ("Thumb", "Index", "Middle", "Ring", "Pinky"):
            for i, segment in enumerate(("Proximal", "Intermediate", "Distal"), 1):
                humanoid[f"{prefix}_{finger}{i}_J"] = side + ("Little" if finger == "Pinky" else finger) + segment
    return humanoid


def reconnect_mod_controls(bones, sources, mapping, mesh, driver):
    """Recover auxiliary branches from pre-fix .blends on the export copy only."""

    main = bones.get("Root_J")
    if not main or main.parent:
        return
    for part in sources:
        wrappers = mod_root_wrappers(part)
        if not wrappers or driver(part, "Root_J") != main.name:
            continue
        nodes = {driver(part, name) for name in wrappers}
        groups = {i for i, name in mapping.items() if name in nodes}
        if any(g.group in groups and g.weight > 0 for v in mesh.vertices for g in v.groups):
            continue
        # Old controls duplicated the entire hierarchy below the wrapper.
        # A unique corrective bone can still depend on a shared, copied parent.
        # Follow the source constraints instead of guessing from .001 suffixes.
        for pose in part.pose.bones:
            if not pose.parent or pose.name in wrappers or pose.name == "Root_J":
                continue
            child = bones[driver(part, pose.name)]
            if not any(p.name in nodes for p in child.parent_recursive):
                continue
            parent = bones[driver(part, pose.parent.name)]
            if main in parent.parent_recursive or parent == main:
                child.use_connect = False
                child.parent = parent
                # Another skin may already drive the same corrective joint.
                # Share only matching leaf joints in the same bind frame.
                for other in sources:
                    peer = other.pose.bones.get(pose.name)
                    if other == part or not peer or not peer.parent or peer.parent.name != pose.parent.name:
                        continue
                    if other.get("bp_slot", "").startswith("accessory"):
                        continue
                    sibling = bones[driver(other, pose.name)]
                    if sibling == child or sibling.parent != parent or sibling.children or child.children:
                        continue
                    if np.allclose(sibling.matrix, child.matrix, atol=1e-5, rtol=0):
                        for index, name in mapping.items():
                            if name == sibling.name:
                                mapping[index] = child.name
        for i in groups:
            del mapping[i]
        print(f"L4D2 {part.name}：按原始骨骼约束恢复 MOD 骨架连接", flush=True)


def convert_rig(body):
    """Reuse the Studio pose skeleton including saved proportions and finger pivots."""
    from mathutils import Matrix

    controls = bpy.data.objects.get(body.get("bp_pose_controls", ""))
    if not controls or controls.type != "ARMATURE":
        raise ValueError("请使用正式版 v0.1.0 重新导出含 Character Pose 的角色。")
    # Only remove the Studio turntable offset in this disposable conversion.
    # Keep authored root transforms and older .blend files intact.
    root = body.parent
    if root and root.animation_data:
        turn = root.animation_data.drivers.find("delta_rotation_euler", index=2)
        if turn and turn.driver.expression == "radians(bp_turn_degrees)":
            turn.mute = True
            root.delta_rotation_euler.z = 0.
    controls.animation_data_clear()
    controls.data.pose_position = "POSE"
    for pose in controls.pose.bones:
        pose.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    proxy = next(m.object for m in body.modifiers if m.type == "ARMATURE")
    deps = bpy.context.evaluated_depsgraph_get()
    cloth_mods = active_cloth_modifiers(body)
    # Bind a live solver to the skinned neutral surface. A preview action can
    # leave cloth draped at frame 1, which would apply the displacement twice.
    try:
        for modifier in cloth_mods:
            modifier.show_viewport = False
        if cloth_mods:
            bpy.context.view_layer.update()
        mesh = bpy.data.meshes.new_from_object(body.evaluated_get(deps), preserve_all_data_layers=True, depsgraph=deps)
    finally:
        for modifier in cloth_mods:
            modifier.show_viewport = True
        if cloth_mods:
            bpy.context.view_layer.update()
    obj = body.copy()
    obj.data = mesh
    bpy.context.collection.objects.link(obj)
    world = body.matrix_world.copy()
    obj.modifiers.clear()
    obj.parent = None
    obj.matrix_world = world

    def driver(part, bone_name):
        seen = set()
        while part != controls:
            key = (part.name, bone_name)
            if key in seen:
                raise ValueError(f"Circular pose binding: {key}")
            seen.add(key)
            bone = part.pose.bones[bone_name]
            link = next((c for c in bone.constraints if c.type == "COPY_TRANSFORMS"
                         and c.target and c.subtarget and not c.mute and c.influence > 0), None)
            if link is None:
                raise ValueError(f"Missing pose binding: {part.name}/{bone_name}")
            part, bone_name = link.target, link.subtarget
        return bone_name

    mapping = {}
    for group in obj.vertex_groups:
        binding = proxy.pose.bones.get(group.name)
        if binding:
            link = next(c for c in binding.constraints if c.type == "CHILD_OF")
            mapping[group.index] = driver(link.target, link.subtarget)

    rig_data = controls.data.copy()
    rig = bpy.data.objects.new("BP Skeleton", rig_data)
    bpy.context.collection.objects.link(rig)
    rig.matrix_world = controls.matrix_world.copy()
    select(rig)
    bpy.ops.object.mode_set(mode="EDIT")
    bones = rig_data.edit_bones
    humanoid = human_names()
    sources = {c.target for p in proxy.pose.bones for c in p.constraints if c.type == "CHILD_OF" and c.target}
    reconnect_mod_controls(bones, sources, mapping, mesh, driver)
    keep = set(mapping.values()) | set(humanoid).intersection(bones.keys())
    keep.update(n for n in ("L_eye_root", "R_eye_root") if n in bones)
    for name in list(keep):
        keep.update(b.name for b in bones[name].parent_recursive)
    for name in list(bones.keys()):
        if name not in keep:
            bones.remove(bones[name])
    for bone in bones:
        if bone.parent is None and bone.name != "Root_J":
            if bone.name.split(".")[0] != "Head_J":
                raise ValueError(f"Unattached skeleton root: {bone.name}")
            bone.parent = bones["Head_J"]
        bone.use_deform = True
    bpy.ops.object.mode_set(mode="OBJECT")
    weights = []
    for vert in mesh.vertices:
        sums = defaultdict(float)
        for ref in vert.groups:
            if ref.group in mapping and ref.weight > 0:
                sums[mapping[ref.group]] += ref.weight
        if not sums:
            raise ValueError(f"Missing skin weights on vertex {vert.index}")
        weights.append(sorted(sums.items(), key=lambda entry: -entry[1])[:4])
    obj.vertex_groups.clear()
    groups = {n: obj.vertex_groups.new(name=n) for n in sorted(set(mapping.values()))}
    for index, row in enumerate(weights):
        total = sum(w for _, w in row)
        for name, weight in row:
            groups[name].add([index], weight / total, "REPLACE")
    for old, new in humanoid.items():
        bone = rig_data.bones.get(old)
        if bone and new not in rig_data.bones:
            bone.name = new
            group = obj.vertex_groups.get(old)
            if group:
                group.name = bone.name
    obj.parent = rig
    obj.matrix_world = world
    obj.modifiers.new("Skin", "ARMATURE").object = rig
    set_t_pose(obj, rig)
    verify_skin(obj, rig)
    return obj, rig


def set_t_pose(obj, rig):
    """Use the character's shoulder, elbow and wrist pivots to rest the arms horizontally."""
    from mathutils import Matrix, Vector
    skin = next(m for m in obj.modifiers if m.type == "ARMATURE")
    for side, sign in (("Left", 1), ("Right", -1)):
        target = Vector((sign, 0, 0))
        for segment, child in (("UpperArm", "LowerArm"), ("LowerArm", "Hand")):
            bone = rig.pose.bones[side + segment]
            end = rig.pose.bones[side + child]
            axis = (end.head - bone.head).normalized()
            rotation = axis.rotation_difference(target).to_matrix().to_4x4()
            pivot = Matrix.Translation(bone.head)
            bone.matrix = pivot @ rotation @ pivot.inverted() @ bone.matrix
            bpy.context.view_layer.update()
            if (end.head - bone.head).normalized().dot(target) < 0.999:
                raise ValueError(f"Failed to set T-pose on {bone.name}")
    # Bake skin and skeleton together so the rest mesh matches the new bind matrices.
    select(obj)
    bpy.ops.object.modifier_apply(modifier=skin.name)
    select(rig)
    bpy.ops.object.mode_set(mode="POSE")
    bpy.ops.pose.armature_apply(selected=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    obj.modifiers.new("Skin", "ARMATURE").object = rig
    bpy.context.view_layer.update()


def verify_skin(obj, rig):
    """Exercise the final skin in the disposable scene before remapping to ValveBiped."""
    from mathutils import Quaternion
    bones = rig.data.bones
    chains = [["Hips", "Spine", "Chest", "UpperChest", "Neck", "Head"]]
    for side in ("Left", "Right"):
        chains.append(["UpperChest"] + [side + n for n in ("Shoulder", "UpperArm", "LowerArm", "Hand")])
        chains.append(["Hips"] + [side + n for n in ("UpperLeg", "LowerLeg", "Foot")])
        for finger in ("Thumb", "Index", "Middle", "Ring", "Little"):
            segments = [side + finger + n for n in ("Proximal", "Intermediate", "Distal")]
            if any(n in bones for n in segments):
                chains.append([side + "Hand"] + segments)
    for chain in chains:
        for parent, child in zip(chain, chain[1:]):
            if child not in bones or parent not in bones or bones[parent] not in bones[child].parent_recursive:
                raise ValueError(f"Invalid L4D2 bone chain: {parent} -> {child}")
    check = ["Head", "LeftHand", "RightHand", "LeftLowerLeg", "RightLowerLeg"]
    check.extend(segment for chain in chains if chain[0] in ("LeftHand", "RightHand") for segment in chain[1:])
    humanoid = human_names()
    for slot, info in json.loads(bpy.context.scene.get("bp_accessories", "{}")).items():
        anchor = humanoid.get(info["anchor"], info["anchor"])
        if anchor not in bones:
            raise ValueError(f"{slot} 缺少导出的配饰挂点 {anchor}")
        for root in info.get("chains", []):
            name = f"{slot}_{root}"
            if name not in bones or bones[anchor] not in bones[name].parent_recursive:
                raise ValueError(f"{slot} 物理骨链 {root} 未连接到 {anchor}")
            check.append(name)
    weights = [[(g.group, g.weight) for g in v.groups if g.weight > 0] for v in obj.data.vertices]
    for name in check:
        joint = rig.pose.bones[name]
        descendants = {name, *(b.name for b in joint.children_recursive)}
        indices = {g.index for g in obj.vertex_groups if g.name in descendants}
        samples = [(i, sum(w for g, w in row if g in indices)) for i, row in enumerate(weights)]
        samples = [(i, w) for i, w in samples if w > 0.01]
        if not samples:
            raise ValueError(f"No skin follows {name}")
        world = obj.matrix_world.copy()
        rest = joint.matrix.copy()
        original = joint.matrix_basis.copy()
        try:
            joint.rotation_quaternion = Quaternion((0, 0, 1), 0.25)
            bpy.context.view_layer.update()
            delta = rig.matrix_world @ joint.matrix @ rest.inverted() @ rig.matrix_world.inverted()
            posed = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
            moved = 0.0
            error = 0.0
            for index, influence in samples[::max(1, len(samples) // 256)]:
                start = world @ obj.data.vertices[index].co
                predicted = start.lerp(delta @ start, min(1.0, influence))
                moved = max(moved, (predicted - start).length)
                error = max(error, (world @ posed.vertices[index].co - predicted).length)
            if moved < 0.00001 or error > 0.0001:
                raise ValueError(f"Skin pose check failed: {name}, motion={moved:g}, error={error:g} m")
            print(f"Verified {name}: {len(samples)} influenced vertices, sampled error {error*1000:.4f} mm")
        finally:
            joint.matrix_basis = original
            bpy.context.view_layer.update()


def remove_outline(obj):
    import bmesh

    mesh = obj.data
    flags = mesh.attributes.get("bp_native_outline")
    if flags is None:
        return None
    selected = np.empty(len(mesh.polygons), dtype=np.bool_)
    flags.data.foreach_get("value", selected)
    if not selected.any():
        return None
    # The near displacement and winding are already present on the game's hull.
    # Keep the hull out of the colour bake.
    previous = set(bpy.context.scene.objects)
    select(obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.select_all(action="DESELECT")
    edit = bmesh.from_edit_mesh(mesh)
    edit.faces.ensure_lookup_table()
    for index in np.flatnonzero(selected):
        edit.faces[int(index)].select_set(True)
    bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    bpy.ops.mesh.separate(type="SELECTED")
    bpy.ops.object.mode_set(mode="OBJECT")
    shell, = set(bpy.context.scene.objects) - previous
    bpy.data.objects.remove(shell, do_unlink=True)
    return True


def continuous_leg_uv(native, projected):
    """Match the area budget of the smart projection. Reject tiled or collapsed UVs."""
    def area(uv):
        a, b = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
        return np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])

    if (not len(native) or not np.isfinite(native).all() or not np.isfinite(projected).all()
            or native.min() < 0 or native.max() > 1):
        return None
    src, dst = area(native), area(projected)
    if np.any((src < 1e-12) & (dst > 1e-10)) or src.sum() < 1e-10 or dst.sum() < 1e-10:
        return None
    scale = np.sqrt(dst.sum() / src.sum())
    return (native - .5) * scale + .5


def pack_atlas(mesh, original, atlas, size, detail=False):
    """Pack each leg material in one rectangle, even across disconnected mesh rings."""
    import bmesh
    slots = {i: [] for i, mat in enumerate(mesh.materials) if mat and
             "_bdl_" in mat.name.lower() and ("_socks" in mat.name.lower() or "_skin_" in mat.name.lower())}
    bpy.ops.uv.select_all(action="SELECT")
    bm = bmesh.from_edit_mesh(mesh)
    src, dst = bm.loops.layers.uv[original], bm.loops.layers.uv[atlas]
    if detail:
        # Scale the whole material together so shared UV edges stay welded.
        factors=[]
        for mat in mesh.materials:
            name=mat.name.lower() if mat else ''
            factors.append(1.55 if any(k in name for k in ('_eye_', '_fac_', '_brw_'))
                           else 1.10 if '_har_' in name else 1.)
        for face in bm.faces:
            factor=factors[face.material_index]
            if factor!=1.:
                for loop in face.loops:
                    loop[dst].uv *= factor
        bmesh.update_edit_mesh(mesh)
    if slots:
        for face in bm.faces:
            if face.material_index in slots:
                slots[face.material_index].append(face)
    charts = {}
    remaining_faces = len(bm.faces)
    for index, faces in slots.items():
        if not faces or any(len(f.loops) != 3 for f in faces):
            continue
        loops = [loop for face in faces for loop in face.loops]
        uv = np.array([loop[src].uv for loop in loops]).reshape(-1, 3, 2)
        projected = np.array([loop[dst].uv for loop in loops]).reshape(-1, 3, 2)
        chart = continuous_leg_uv(uv, projected)
        if chart is None:
            continue
        # Packing the original islands separately reintroduces seams at the
        # stock game's mesh section boundaries. Reserve their common UV bounds.
        points = chart.reshape(-1, 2)
        lo, hi = points.min(0), points.max(0)
        quad = bm.faces.new([bm.verts.new((x, y, 0)) for x, y in
                             (lo, (hi[0], lo[1]), hi, (lo[0], hi[1]))])
        quad.select_set(True)
        for loop in quad.loops:
            loop[dst].uv = loop.vert.co.xy
            loop[dst].select = loop[dst].select_edge = True
        for face in faces:
            face.select = False
        charts[index] = quad, loops, (points - lo) / (hi - lo)
        remaining_faces -= len(faces)
    if charts:
        bmesh.update_edit_mesh(mesh)
    # Blender 4.4 can stall packing a rectangle with a lone triangle in CONVEX mode.
    shape = "AABB" if charts and remaining_faces <= 1 else "CONVEX"
    bpy.ops.uv.pack_islands(rotate=True, margin_method="FRACTION", margin=3 / size,
                            shape_method=shape)
    for quad, loops, local in charts.values():
        origin, u, _, v = np.array([loop[dst].uv for loop in quad.loops])
        for loop, point in zip(loops, origin + local @ np.stack((u - origin, v - origin))):
            loop[dst].uv = point
        bmesh.ops.delete(bm, geom=list(quad.verts), context="VERTS")
    if charts:
        bmesh.update_edit_mesh(mesh)
        bpy.ops.mesh.select_all(action="SELECT")
    return [mesh.materials[i].name for i in charts]
