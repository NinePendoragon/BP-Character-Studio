"""Convert a Studio .blend in a disposable background Blender process."""
from pathlib import Path
from tempfile import TemporaryDirectory
from collections import defaultdict

import json
import sys

import bpy
import numpy as np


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
    from assemble import mod_root_wrappers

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
        print(f"VRChat {part.name}：按原始骨骼约束恢复 MOD 骨架连接", flush=True)


def _ear_lighting(mesh, surface, mapping):
    """Carry the Blender lighting correction into both FBX normals and pose deltas."""
    region = mesh.attributes.get("bp_ear_light")
    if region is None:
        return
    selected, source, axes = mapping
    mask = np.empty(len(mesh.vertices), dtype=bool)
    region.data.foreach_get("value", mask)
    take = mask[selected]
    if not take.any():
        return
    directions = np.empty((len(mask), 3), dtype=np.float32)
    mesh.attributes["bp_face_normal"].data.foreach_get("vector", directions.ravel())
    ids = selected[take]
    surface.set_neutral_normals(source[take], directions[ids], axes)
    return ids, directions[ids]


def convert_rig(body, live_cloth=False, garment_recipe=None):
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
        # Photo poses are local Blender edits. Do not bind the VRChat mesh
        # with a tilted head or an expression already applied to its rest pose.
        for con in pose.constraints:
            if (con.type == "COPY_TRANSFORMS" and con.target and con.target.get("bpp_layer")
                    and con.target.data == controls.data and con.name.startswith("BP Pose · ")):
                con.mute = True
        pose.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    proxy = next(m.object for m in body.modifiers if m.type == "ARMATURE")
    deps = bpy.context.evaluated_depsgraph_get()
    cloth_mods = []
    if live_cloth:
        from cloth_export import active_cloth_modifiers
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
    if garment_recipe:
        for row in garment_recipe["chains"]:
            part = next((s for s in sources if s.get("bp_slot") == row["slot"] and row["bones"][0] in s.pose.bones), None)
            if part:
                names = row["bones"] + [hull[0] for hull in row["colliders"] + row.get("planes", [])]
                for name in set(names):
                    other = row.get("colliderSlots", {}).get(name)
                    owner = next((s for s in sources if s.get("bp_slot")==other and name in s.pose.bones),
                                 None) if other else part
                    if not owner or name not in owner.pose.bones:
                        continue
                    try:
                        keep.add(driver(owner, name))
                    except ValueError as exc:
                        # Optional equipment bones can be absent from a filtered character.
                        # write_bindings records the affected branch or collider.
                        print(str(exc), flush=True)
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
    # Bake skin and skeleton together so Unity's rest mesh matches the new bind matrices.
    select(obj)
    bpy.ops.object.modifier_apply(modifier=skin.name)
    select(rig)
    bpy.ops.object.mode_set(mode="POSE")
    bpy.ops.pose.armature_apply(selected=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    obj.modifiers.new("Skin", "ARMATURE").object = rig
    bpy.context.view_layer.update()


def verify_skin(obj, rig):
    """Exercise the final skin in the disposable scene before writing any FBX."""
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
                raise ValueError(f"Invalid VRChat bone chain: {parent} -> {child}")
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


def write_native_map(image, dest, stem):
    # Preserve compressed or channel-packed source bytes, including HI2 island IDs.
    data = (image.packed_file.data if image.packed_file else
            Path(bpy.path.abspath(image.filepath, library=image.library)).read_bytes())
    suffix = ".png" if data.startswith(b"\x89PNG\r\n\x1a\n") else Path(image.filepath).suffix.lower()
    if suffix not in {".tga", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
        raise ValueError(f"Unsupported native texture: {image.name} ({suffix})")
    target = dest / (stem + suffix)
    target.write_bytes(data)
    return target.name


def native_hair(tree, lit, dest, index, original):
    nodes = {node.label: node for node in tree.nodes if node.label}
    strand = nodes.get("Hair palette with original DI")
    highlight = nodes.get("Hair highlight atlas")
    atlas = nodes.get("BP VRChat hair highlight")
    if not strand and not highlight and not atlas:
        return lit, None
    slot = f"BP_Hair_{index}"
    info = {"slot": slot, "di": "", "hi": "", "diSRGB": True}
    uv_hi = original
    if strand:
        source = nodes["Original hair DI · UV0"].image
        info["di"] = write_native_map(source, dest, slot + "_DI")
        info["diSRGB"] = source.colorspace_settings.name == "sRGB"
        lit = strand.inputs[2]  # Only bake the dye. Sample DI once, at native UVs, in Unity.
    if atlas:
        info["hi"] = write_native_map(atlas.image, dest, slot + "_HI2")
        uv_hi = atlas["uv"] or original
        info.update({k: atlas[k] for k in ("exponent", "fraction", "power", "scale", "intensity")})
    elif highlight:
        info["hi"] = write_native_map(highlight.image, dest, slot + "_HI2")
        uv_hi = nodes["Highlight UV"].uv_map or original

        def upstream(node, socket):
            return node.inputs[socket].links[0].from_node

        offset = upstream(nodes["Signed centroid distance in UV"], "X")
        amount = upstream(offset, 1)
        response = upstream(upstream(amount, 0), 1)
        fresnel = upstream(response, 0)
        power = upstream(upstream(fresnel, 1), 1)
        glossy = next(n for n in tree.nodes if n.bl_idname in
                      {"ShaderNodeBsdfGlossy", "ShaderNodeBsdfAnisotropic"} and
                      n.inputs["Color"].is_linked and
                      n.inputs["Color"].links[0].from_node.type == "MATH")
        info.update(exponent=power.inputs[1].default_value, fraction=fresnel.inputs[0].default_value,
                    power=response.inputs[1].default_value, scale=amount.inputs[1].default_value,
                    intensity=upstream(glossy, "Color").inputs[1].default_value)
    return lit, (info, uv_hi)


def native_eye_material(tree, shader, dest, index):
    nodes = {n.label: n for n in tree.nodes if n.label}
    slot = f"BP_Eye_{index}"
    if "Filtered eyelash coverage" in nodes:
        image = nodes["Filtered eyelash coverage"].image
        return {"slot": slot, "lash": write_native_map(image, dest, slot + "_Coverage")}
    if "BP iris diffuse" in nodes:
        image = nodes["BP iris diffuse"].image
        item = {"slot": slot, "iris": write_native_map(image, dest, slot + "_Iris")}
        gain = nodes.get("Authored eye glint")
        if gain:
            source = gain.inputs[0].links[0].from_node.image
            item["spec"] = write_native_map(source, dest, slot + "_SP")
            item["emission"] = list(shader.inputs["Emission Color"].default_value[:3])
            item["strength"] = gain.inputs[1].default_value
        return item


def finish_atlas_mesh(obj, atlas_name, original, hair, dest, eyes=None, ink=None, accessories=None):
    mesh = obj.data
    eyes = eyes or {}
    ink = ink or {}
    accessories = accessories or {}
    surfaces = {**{mat: (item, original) for mat, item in ink.items()}, **hair, **{mat: (item, original) for mat, item in eyes.items()}}
    surfaces.update({mat: (item, original) for mat, item in accessories.items()})
    for mat, (entry, _) in surfaces.items():
        if mat.get("bp_material_label"):
            entry["label"] = mat["bp_material_label"]
    has_accessories = any(slot.material and slot.material.get("bp_accessory_family") for slot in obj.material_slots)
    slots = [surfaces.get(slot.material) for slot in obj.material_slots]
    # Snapshot per-corner coordinates before clearing the source UV layers or materials.
    native_layers = {}
    source_names = {uv for _, uv in hair.values()}
    if surfaces:
        source_names.add(original)
    for name in source_names:
        coords = np.empty(len(mesh.loops) * 2, dtype=np.float32)
        mesh.uv_layers[name].uv.foreach_get("vector", coords)
        native_layers[name] = coords.reshape(-1, 2)
    indices = np.zeros(len(mesh.polygons), dtype=np.int32)
    entries = list(surfaces.values())
    if entries:
        offsets = {item["slot"]: i for i, (item, _) in enumerate(entries, 1)}
        highlight_uv = np.zeros((len(mesh.loops), 2), dtype=np.float32)
        for face in mesh.polygons:
            entry = slots[face.material_index]
            if entry:
                item, uv = entry
                indices[face.index] = offsets[item["slot"]]
                corners = slice(face.loop_start, face.loop_start + face.loop_total)
                highlight_uv[corners] = native_layers[uv][corners]
    if ink:
        from surface_ink import accessory_edges, detail_channels, streams
        widths = np.ones(len(mesh.loops), np.float32)
        if len(mesh.uv_layers) > 2:
            source_uv = np.empty((len(mesh.loops),2), np.float32)
            mesh.uv_layers[1].uv.foreach_get("vector", source_uv.ravel())
            widths = source_uv[:,0]
        weights, ear_normals, ears = streams(mesh, slots, atlas_name, widths)
        detail_channels(mesh, slots, native_layers[original], ears)
        accessory_edges(mesh, slots, weights, native_layers[original])
        native_layers[original][ears] = ear_normals[ears]
    for name in list(mesh.uv_layers.keys()):
        if name != atlas_name:
            mesh.uv_layers.remove(mesh.uv_layers[name])
    if entries:
        for name, coords in (("BP_Hair_DI", native_layers[original]), ("BP_Hair_HI2", highlight_uv)):
            layer = mesh.uv_layers.new(name=name, do_init=False)
            layer.uv.foreach_set("vector", coords.ravel())
        if ink:
            mesh.uv_layers.new(name="BP_Post_Weight", do_init=False).uv.foreach_set("vector", weights.ravel())
        mesh.uv_layers.active = mesh.uv_layers[atlas_name]
        mesh.uv_layers[atlas_name].active_render = True
    mesh.materials.clear()
    mesh.materials.append(bpy.data.materials.new("BP Avatar"))
    for item, _ in entries:
        placeholder = bpy.data.materials.new(item["slot"])
        mesh.materials.append(placeholder)
        item["slot"] = placeholder.name
    mesh.polygons.foreach_set("material_index", indices)
    if ink:
        from blender_nodes import scene_compositor
        scene_tree = scene_compositor(bpy.context.scene)
        ear_mix = next((n for n in scene_tree.nodes if n.label == "耳部 · 游戏屏幕空间勾线"), None) if scene_tree else None
        for mat, item in ink.items():
            if item.get("earDI") and ear_mix:
                color = next(s for s in reversed(list(ear_mix.inputs)) if s.enabled and s.type == "RGBA")
                item["earColor"] = list(color.default_value[:3])
        (dest / "SurfaceInk.json").write_text(json.dumps({"materials":list(ink.values()),
            "earCorners":int(ears.sum()), "bodyCorners":int(np.count_nonzero((weights[:,0]>0)&~ears))}),encoding="utf-8")
    if eyes:
        (dest / "Eyes.json").write_text(json.dumps({"materials": list(eyes.values())}), encoding="utf-8")
    if accessories or has_accessories:
        (dest / "AccessorySurfaces.json").write_text(json.dumps({"materials": list(accessories.values())}), encoding="utf-8")
    if hair:
        (dest / "Hair.json").write_text(json.dumps({"materials": [item for item, _ in hair.values()]}),
                                       encoding="utf-8")


def outline_parameters(mat):
    nodes = list(mat.node_tree.nodes)
    info = {"slot": "", "color": list(mat.diffuse_color[:3])}
    ramps = sorted((n for n in nodes if n.label == "距离区间（米）"),
                   key=lambda n: n.inputs["From Min"].default_value)
    if ramps:
        near, far = ramps
        power = next(n for n in nodes if n.label == "沿反向壳法线扩张")
        depth = next(n for n in nodes if n.label == "Z_Shift（米）")
        info.update(distances=[near.inputs["From Min"].default_value, near.inputs["From Max"].default_value,
                               far.inputs["From Max"].default_value],
                    widthSteps=[near.inputs["To Max"].default_value, far.inputs["To Max"].default_value],
                    normalScale=power.inputs[1].default_value, depthShift=depth.inputs[1].default_value)
    return info


def separate_outline(obj, dest):
    import bmesh
    from surface_ink import outline_topology

    mesh = obj.data
    flags = mesh.attributes.get("bp_native_outline")
    if flags is None:
        return None
    selected = np.empty(len(mesh.polygons), dtype=np.bool_)
    flags.data.foreach_get("value", selected)
    if not selected.any():
        return None
    tint = next((list(mat.diffuse_color[:3]) for mat in mesh.materials
                 if mat and "_skin_" in mat.name.lower() and "_fac_" in mat.name.lower()), None)
    # The near displacement and winding are already present on the game's hull.
    # Keep the hull out of the colour bake. Rejoin it before native facial shapes are built.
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
    shell.name = "BP Native Outline"
    mesh = shell.data
    if len(mesh.polygons) != int(selected.sum()):
        raise ValueError("Native outline face count changed during separation")

    indices = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("material_index", indices)
    entries = []
    placeholders = []
    used, remapped = np.unique(indices, return_inverse=True)
    for index in used:
        mat = mesh.materials[int(index)]
        info = outline_parameters(mat)
        if mat.get("bp_material_label"):
            info["label"] = mat["bp_material_label"]
        placeholder = bpy.data.materials.new(f"BP_Ink_{len(entries)}")
        info["slot"] = placeholder.name
        placeholders.append(placeholder)
        entries.append(info)
    weights = np.zeros((len(mesh.loops), 2), dtype=np.float32)
    attr = mesh.attributes.get("_BP_OUTLINE_RGB")
    if any("distances" in item for item in entries):
        if attr is None or attr.domain not in {"POINT", "CORNER"}:
            raise ValueError("Missing original outline weights on exported shell")
        rgb = np.empty((len(attr.data), 3), dtype=np.float32)
        attr.data.foreach_get("vector", rgb.ravel())
        if attr.domain == "POINT":
            vertices = np.empty(len(mesh.loops), dtype=np.int32)
            mesh.loops.foreach_get("vertex_index", vertices)
            rgb = rgb[vertices]
        weights[:] = rgb[:, :2]
        patches = mesh.attributes.get("bp_face_regions")
        if tint is not None and patches and patches.domain == "POINT" and bpy.context.scene.get("bp_native_face_skin"):
            regions = np.empty((len(mesh.vertices), 3), np.float32)
            patches.data.foreach_get("vector", regions.ravel())
            corners = np.empty(len(mesh.loops), np.int32)
            mesh.loops.foreach_get("vertex_index", corners)
            # R is a 0..1 width. Tag whole jaw and mouth triangles in
            # separate UV ranges without changing their displacement.
            region = -regions[corners, 2]
            marked = (region == 1) | (region == 2)
            weights[marked, 0] += 2 * region[marked]
            starts = np.empty(len(mesh.polygons), np.int32)
            mesh.polygons.foreach_get("loop_start", starts)
            for slot in np.unique(remapped.ravel()[marked[starts]]):
                entries[int(slot)]["faceTint"] = tint
    for name in list(mesh.uv_layers.keys()):
        mesh.uv_layers.remove(mesh.uv_layers[name])
    mesh.uv_layers.new(name="BP_Ink_RG", do_init=False).uv.foreach_set("vector", weights.ravel())
    mesh.materials.clear()
    for placeholder in placeholders:
        mesh.materials.append(placeholder)
    mesh.polygons.foreach_set("material_index", remapped.astype(np.int32))
    mesh.calc_loop_triangles()
    triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    polygons = np.empty(len(triangles), dtype=np.int32)
    positions = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
    mesh.loop_triangles.foreach_get("polygon_index", polygons)
    mesh.vertices.foreach_get("co", positions.ravel())
    manifest = outline_topology(entries, positions, triangles, remapped.ravel()[polygons])
    (dest / "Outline.json").write_text(json.dumps(manifest), encoding="utf-8")
    print(f"VRChat native outline: {len(triangles)} triangles, {len(entries)} materials", flush=True)
    select(obj)
    return shell


def pack_atlas(mesh, original, atlas, size):
    """Pack each leg material in one rectangle, even across disconnected mesh rings."""
    import bmesh
    from surface_ink import continuous_leg_uv
    slots = {i: [] for i, mat in enumerate(mesh.materials) if mat and
             "_bdl_" in mat.name.lower() and ("_socks" in mat.name.lower() or "_skin_" in mat.name.lower())}
    bpy.ops.uv.select_all(action="SELECT")
    bm = bmesh.from_edit_mesh(mesh)
    src, dst = bm.loops.layers.uv[original], bm.loops.layers.uv[atlas]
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
        # Newer Blender versions keep UV selection on the BMesh elements.
        if hasattr(quad, "uv_select_set"):
            quad.uv_select_set(True)
        else:
            for loop in quad.loops:
                loop[dst].select = loop[dst].select_edge = True
        for face in faces:
            face.select = False
        charts[index] = quad, loops, (points - lo) / (hi - lo)
        remaining_faces -= len(faces)
    if charts:
        if hasattr(bm, "uv_select_flush_mode"):
            if bpy.context.scene.tool_settings.use_uv_select_sync:
                bm.uv_select_sync_from_mesh()
            bm.uv_select_flush_mode()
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


def wire_atlas_masks(tree, color, alpha, opacity, visibility):
    """Connect coverage (R) and shadow visibility (G) to the mask emission."""
    channels = tree.nodes.new("ShaderNodeCombineColor")
    channels.mode = "RGB"
    for i, source in enumerate((alpha, visibility)):
        if source is None:
            channels.inputs[i].default_value = opacity if i == 0 else 1.
            continue
        if source.type in {"RGBA", "VECTOR"}:
            split = tree.nodes.new("ShaderNodeSeparateColor")
            split.mode = "RGB"
            tree.links.new(source, split.inputs[0])
            source = split.outputs[0]
        tree.links.new(source, channels.inputs[i])
    tree.links.new(channels.outputs[0], color)


def bake(obj, dest):
    mesh = obj.data
    size = 4096
    original = next(u.name for u in mesh.uv_layers if u.active_render)
    # Leaving Edit Mode can rebuild the mesh's UV layers. Keep only the name
    # across mode changes and bake operators, never a borrowed layer reference.
    atlas_name = mesh.uv_layers.new(name="BP_VRC_Atlas").name
    mesh.uv_layers.active = mesh.uv_layers[atlas_name]
    select(obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    # Keep the unwrap and repack with a pixel-sized gutter. With thousands of
    # islands a percentage-sized gap consumed most of the old 4K texture.
    bpy.ops.uv.smart_project(island_margin=0)
    leg_materials = pack_atlas(mesh, original, atlas_name, size)
    if leg_materials:
        print("VRChat continuous leg UVs: " + ", ".join(leg_materials), flush=True)
        (dest / "Atlas.json").write_text(json.dumps({"continuousLegUV": leg_materials}), encoding="utf-8")
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh.calc_loop_triangles()
    coords = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    mesh.uv_layers[atlas_name].uv.foreach_get("vector", coords)
    indices = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("loops", indices)
    triangles = coords.reshape(-1, 2)[indices.reshape(-1, 3)]
    face_points = mesh.attributes.get("bp_makeup_bind_cm")
    if face_points is not None:
        from native_face import allocate_face_charts, recover_opaque_uvs
        points = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        face_points.data.foreach_get("vector", points.ravel())
        verts = np.empty(len(mesh.loop_triangles)*3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", verts)
        face_mask = (points[verts.reshape(-1,3)] != 0).any(axis=2).all(axis=1)
        triangles = allocate_face_charts(triangles, face_mask, size)
        coords.reshape(-1,2)[indices.reshape(-1,3)] = triangles
        mesh.uv_layers[atlas_name].uv.foreach_set("vector", coords)
    a, b = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    area_fraction = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum() / 2
    print(f"Atlas triangle coverage: {area_fraction:.2%} at {size} px", flush=True)
    mesh.uv_layers[original].active_render = True
    bpy.context.scene.render.engine = "CYCLES"
    bpy.context.scene.cycles.samples = 1
    mats = {s.material for s in obj.material_slots if s.material}
    image = bpy.data.images.new("BP avatar color", size, size, alpha=True)
    image.alpha_mode = "CHANNEL_PACKED"
    outputs = []
    shadow_sockets = []
    garment_visibility = {}
    jaw_start = {}
    used = {obj.material_slots[p.material_index].material for p in mesh.polygons}
    hair_materials = {}
    accessories = {}
    eyes = {}
    opaque_face = set()
    from surface_ink import accessory_matcap, atlas_opaque, ink_material, skin_specular, native_detail
    ink, ink_maps, skin_maps = {}, {}, {}
    face_skin = set()
    if face_points is not None:
        material_ids = np.array([tri.material_index for tri in mesh.loop_triangles])
        face_skin = {obj.material_slots[i].material for i in np.unique(material_ids[face_mask])}
    brow_image = None
    brow_color = None
    for mat in sorted(mats, key=lambda m: m.name):
        mat.use_nodes = True
        tree = mat.node_tree
        # A bake may switch the render UV to the destination layer. Keep
        # every original texture lookup tied to its authored coordinates.
        uv = tree.nodes.new("ShaderNodeUVMap")
        uv.uv_map = original
        for node in list(tree.nodes):
            if node.type == "TEX_IMAGE" and not node.inputs["Vector"].is_linked:
                tree.links.new(uv.outputs[0], node.inputs["Vector"])
            if node.type == "TEX_COORD":
                for link in list(node.outputs["UV"].links):
                    tree.links.new(uv.outputs[0], link.to_socket)
        out = tree.get_output_node("CYCLES")
        if not out:
            out = tree.nodes.new("ShaderNodeOutputMaterial")
        shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        em = tree.nodes.new("ShaderNodeEmission")
        tree.links.new(em.outputs[0], out.inputs["Surface"])
        color = em.inputs[0]
        color.default_value = mat.diffuse_color
        alpha = None
        opacity = 1.0
        if shader:
            src = shader.inputs["Base Color"]
            color.default_value = src.default_value
            # Export the undisturbed albedo. Unity supplies its own lighting.
            palette = tree.nodes.get("BP lit and shadow palettes")
            # The daylight preview adds a view-dependent tint after the palette.
            # Never bake the current camera or light into either Unity atlas.
            if src.is_linked and src.links[0].from_node.label == "Skin occlusion in backlight":
                tint = src.links[0].from_node
                if tint.inputs[1].is_linked and tint.inputs[1].links[0].from_node == palette:
                    src = tint.inputs[1]
            if palette is not None and src.is_linked and src.links[0].from_node == palette:
                shadow_sockets.append((tree, color, palette.inputs[1]))
                src = palette.inputs[2]
                color.default_value = src.default_value
            elif "bp_vrc_shadow_table" in mat:
                # Plain .blend files have no daylight graph. Build just the shadow
                # lookup on this disposable copy, using the current edited base color.
                from toon_lighting import shadow_group
                lookup = tree.nodes.new("ShaderNodeGroup")
                lookup.node_tree = shadow_group(mat["bp_vrc_shadow_table"])
                if src.is_linked:
                    tree.links.new(src.links[0].from_socket, lookup.inputs[0])
                else:
                    lookup.inputs[0].default_value = src.default_value
                shadow_sockets.append((tree, color, lookup.outputs[0]))
            if src.is_linked:
                tree.links.new(src.links[0].from_socket, color)
            a = shader.inputs["Alpha"]
            opacity = a.default_value
            alpha = a.links[0].from_socket if a.is_linked else None
        if alpha is None and opacity >= 1 and ("_skin_" in mat.name.lower()
                or "_brw_" in mat.name.lower() or mat.name.split(".")[0].lower().endswith("_mouth")):
            opaque_face.add(mat)
            if mat in face_skin and "_skin_" in mat.name.lower():
                # Follow the very same packed texture as the facial tint node.
                tint = next((n for n in tree.nodes if n.label == "Face DI blue - tint coverage"), None)
                fold = next((n for n in tree.nodes if n.label == "Upper lid · facial ink / skin"), None)
                if tint and fold and tint.inputs[0].is_linked:
                    split = tint.inputs[0].links[0].from_node
                    if split.inputs[0].is_linked and split.inputs[0].links[0].from_node.type == "TEX_IMAGE":
                        brow_image = split.inputs[0].links[0].from_node.image
                        brow_color = list(fold.inputs[1].default_value[:3])
        if mat in used:
            # Both sides of the neck seam need the same atlas visibility.
            # The ear and jaw have their own materials, separate from body DI.
            jaw = tree.nodes.get("BP jaw visibility")
            if jaw is not None:
                garment_visibility[tree] = jaw.outputs[0]
                if jaw.inputs[1].is_linked:
                    band = jaw.inputs[1].links[0].from_node
                    if band.type == "MAP_RANGE" and band.label == "Nape shadow":
                        jaw_start[mat] = band.inputs["From Min"].default_value
            surface = ink_material(tree, mesh, dest, f"BP_Post_{len(ink)}", write_native_map, ink_maps)
            if surface and mat.get("bp_enpc_ink"):
                surface["npcCostumeInk"] = True
            if surface and mat.get("bp_accessory_family"):
                surface["accessoryInk"] = True
            if mat.get("bp_accessory_effects"):
                effects = json.loads(mat["bp_accessory_effects"])
                effects["slot"] = surface["slot"] if surface else f"BP_Accessory_{len(accessories)}"
                mask = next((n.image for n in tree.nodes if n.label == "BP Specular mask"), None)
                if effects.get("punchThrough"):
                    if not mask:
                        raise ValueError(f"{mat.name} 缺少镂空面料的 SP 贴图")
                    effects["shadowDetail"] = tree.nodes.get("BP garment shadow visibility") is not None
                if mask and (effects.get("punchThrough") or any(effects["glow"]) or any(effects["glow2"])):
                    effects["accessoryMask"] = write_native_map(mask, dest, effects["slot"] + "_SP")
                if surface:
                    # An opaque luminous ornament has one FBX slot for both ink and SP emission.
                    surface.update(effects)
                else:
                    accessories[mat] = effects
                    # The dedicated pass controls coverage for translucent accessories.
                    alpha, opacity = None, 1.
            if mat.get("bp_accessory_family"):
                if surface and "bodyDI" in surface:
                    accessory_matcap(tree, color, surface, dest, write_native_map)
                detail = tree.nodes.get("BP garment shadow visibility")
                if detail is not None:
                    garment_visibility[tree] = detail.outputs[0]
            if mat.get("bp_glasses"):
                lens = json.loads(mat["bp_glasses"])
                slot = f"BP_Lens_{len(eyes)}"
                mask = next((n.image for n in tree.nodes if n.label == "BP LensTexture"), None)
                # Keep the dedicated submesh. The shared atlas clips translucent pixels.
                eye = {"slot": slot, "lensTint": lens["tint"], "scale": lens["scale"],
                       "lensOffset": lens["offset"], "intensity": lens["intensity"], "power": lens["power"]}
                if mask:
                    eye["lensMask"] = write_native_map(mask, dest, slot + "_Mask")
            else:
                eye = native_eye_material(tree, shader, dest, len(eyes))
            if eye:
                eyes[mat] = eye
            if surface:
                detail = tree.nodes.get("BP garment shadow visibility")
                if detail is not None and "bodyDI" in surface:
                    garment_visibility[tree] = detail.outputs[0]
                    surface["shadowDetail"] = True
                    if not surface.get("accessoryInk"):
                        surface.update(native_detail(detail, surface["bodyDI"], ink_maps))
                    if mat.get("bp_lace_skirt"):
                        surface["laceSkirt"] = True
                elif "bodyDI" in surface:
                    surface.update(skin_specular(mat, dest, write_native_map, skin_maps))
                    if surface.get("bodySkin"):
                        gate = tree.nodes.get("BP skin visibility")
                        if gate:
                            surface.update(native_detail(gate, surface["bodyDI"], ink_maps))
                        else:
                            # Older and plain blends still carry the original DI for ink.
                            surface.update(nativeChannels=True, detailAO=mat.get("bp_vrc_skin_ao", .5))
                ink[mat] = surface
        hair = next((n for n in tree.nodes if n.label == "Hair palette under scene lighting"), None)
        palette = hair.inputs[0].links[0].from_node if hair else tree.nodes.get("BP VRChat hair palette")
        if palette and mat in used:
            shadow_sockets.append((tree, color, palette.inputs[1]))
            lit, native = native_hair(tree, palette.inputs[2], dest, len(hair_materials), original)
            if native:
                hair_materials[mat] = native
            if lit.is_linked:
                tree.links.new(lit.links[0].from_socket, color)
            else:
                for link in list(color.links):
                    tree.links.remove(link)
                color.default_value = lit.default_value
        for n in list(tree.nodes):
            if n.label == "BP dye" and any(t.label == "BP iris diffuse" for t in tree.nodes):
                tree.links.new(n.outputs["Color"], color)
            if n.label == "Filtered eyelash coverage":
                alpha = n.outputs["Color"]
        # Empty atlas padding can be transparent even on a fully opaque mesh.
        # Decide per source material before merging it into the shared atlas.
        if mat in ink or mat in hair_materials:
            opaque = atlas_opaque(tree, alpha, opacity)
            if mat in ink:
                ink[mat]["atlasOpaque"] = opaque
            if mat in hair_materials:
                hair_materials[mat][0]["atlasOpaque"] = opaque
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tree.nodes.active = tex
        outputs.append((tree, color, alpha, opacity, tex))
    def emit():
        result = bpy.ops.object.bake(type="EMIT", uv_layer=atlas_name, margin=4, use_clear=True)
        if "FINISHED" not in result:
            raise RuntimeError("Atlas baking failed")
    emit()
    rgba = np.empty(size * size * 4, dtype=np.float32)
    image.pixels.foreach_get(rgba)
    shadow_image = bpy.data.images.new("BP avatar shadow palette", size, size, alpha=bool(garment_visibility))
    shadow_image.alpha_mode = "CHANNEL_PACKED"
    for tree, color, socket in shadow_sockets:
        for link in list(color.links):
            tree.links.remove(link)
        if socket.is_output:
            tree.links.new(socket, color)
            continue
        color.default_value = socket.default_value
        if socket.is_linked:
            tree.links.new(socket.links[0].from_socket, color)
    for _, _, _, _, tex in outputs:
        tex.image = shadow_image
    emit()
    # Both masks use the same UV, sampling and dilation. Bake them once into
    # linear R/G channels. Preserve the former red-channel read for RGB inputs
    # (including filtered lashes) instead of converting them to luminance.
    mask = bpy.data.images.new("Coverage and shadow visibility", size, size, is_data=True)
    for tree, color, alpha, opacity, tex in outputs:
        tex.image = mask
        wire_atlas_masks(tree, color, alpha, opacity, garment_visibility.get(tree))
        tree.nodes.active = tex
    emit()
    masks = np.empty_like(rgba)
    mask.pixels.foreach_get(masks)
    rgba[3::4] = masks[::4]
    if garment_visibility:
        shadow_rgba = np.empty_like(rgba)
        shadow_image.pixels.foreach_get(shadow_rgba)
        shadow_rgba[3::4] = masks[1::4]
        shadow_image.pixels.foreach_set(shadow_rgba)
        shadow_image.update()
        del shadow_rgba
    del masks
    bpy.data.images.remove(mask)
    shadow_image.filepath_raw = str(dest / "AvatarShadow.png")
    shadow_image.file_format = "PNG"
    shadow_image.save()
    image.pixels.foreach_set(rgba)
    image.update()
    image.filepath_raw = str(dest / "Avatar.png")
    image.file_format = "PNG"
    image.save()
    # Repair only fully opaque game materials. Lashes and cutout clothing keep
    # their native coverage. UV0 drives both the lit and shadow atlas.
    face_palette = None
    if face_points is not None:
        groups = []
        for slot_index, slot in enumerate(obj.material_slots):
            mat = slot.material
            if mat in opaque_face:
                groups.append(np.flatnonzero(face_mask & (material_ids == slot_index)))
        native = np.empty_like(coords)
        mesh.uv_layers[original].uv.foreach_get("vector", native)
        corners = indices.reshape(-1,3)
        fixed = recover_opaque_uvs(triangles, native.reshape(-1,2)[corners],
                                   rgba[3::4].reshape(size, size), groups)
        changed = np.any(fixed != triangles, axis=(1,2))
        if changed.any():
            coords.reshape(-1,2)[corners[changed]] = fixed[changed]
            mesh.uv_layers[atlas_name].uv.foreach_set("vector", coords)
            print(f"Restored opaque face atlas coverage on {changed.sum()} triangles", flush=True)
        # Only the ordinary opaque face shader has spare UV channels here.
        protected = [np.flatnonzero(face_mask & (material_ids == i)) for i, slot in enumerate(obj.material_slots)
                     if slot.material in opaque_face and slot.material not in (ink.keys() | eyes.keys() | hair_materials.keys())]
        ids = np.concatenate(protected) if protected else []
        if len(ids):
            from native_face import face_corner_palette, face_palette_tags
            shadows = np.empty_like(rgba)
            shadow_image.pixels.foreach_get(shadows)
            lit = face_corner_palette(fixed[ids], rgba.reshape(size, size, 4), byte_srgb=not image.is_float)
            shade = face_corner_palette(fixed[ids], shadows.reshape(size, size, 4), byte_srgb=not shadow_image.is_float)
            jaw = mesh.attributes.get("bp_jaw_shadow")
            if jaw is not None:
                occlusion = np.empty(len(mesh.vertices), dtype=np.float32)
                jaw.data.foreach_get("value", occlusion)
                polygons = np.empty(len(mesh.loop_triangles), dtype=np.int32)
                mesh.loop_triangles.foreach_get("polygon_index", polygons)
                starts = np.array([jaw_start.get(slot.material, 0.) for slot in obj.material_slots], dtype=np.float32)
                shade[:, :, 2] = face_palette_tags(shade[:, :, 2], occlusion, verts.reshape(-1, 3)[ids],
                                                   polygons[ids], starts[material_ids[ids]])
            else:
                # Older blends have no vertex mask. Preserve their baked visibility.
                shade[:, :, 2] = -4 - shade[:, :, 2]
            face_palette = corners[ids].ravel(), lit.reshape(-1, 3), shade.reshape(-1, 3)
    finish_atlas_mesh(obj, atlas_name, original, hair_materials, dest, eyes, ink, accessories)
    if face_palette is not None:
        loops, lit, shade = face_palette
        values = np.column_stack((lit, shade))
        for channel in range(3):
            if len(mesh.uv_layers) <= channel + 1:
                mesh.uv_layers.new(name=f"BP_Palette_{channel}", do_init=False)
            layer = mesh.uv_layers[channel + 1]
            uv = np.empty((len(mesh.loops),2), np.float32)
            layer.uv.foreach_get("vector", uv.ravel())
            uv[loops] = values[:,2*channel:2*channel+2]
            layer.uv.foreach_set("vector", uv.ravel())
        mesh.uv_layers.active = mesh.uv_layers[atlas_name]
        mesh.uv_layers[atlas_name].active_render = True

    if brow_image is not None:
        path = ink_maps.get(brow_image) or write_native_map(brow_image, dest, "BP_Brow_DI")
        return {"di": path, "color": brow_color}


def matching_face_recipe(recipe_path):
    import hashlib
    with Path(bpy.data.filepath).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
    if recipe.get("modelDigest") != digest:
        raise ValueError("Game facial poses do not match this Studio model")
    return recipe


def face_pose_channels(body, rig):
    """Use the selected face's Blender actions or the same cooked pose in game axes."""
    from mathutils import Matrix

    from face_poses import POSES
    labels = [label for options in POSES.values() for label in options]
    controls = bpy.data.objects[body["bp_pose_controls"]]
    result = {}
    for label in labels:
        action = bpy.data.actions.get("Face · " + label)
        if not action or not action.get("bp_source", "").endswith("/" + label):
            continue
        # Studio face actions store one local quaternion/location/scale sample.
        channels = {}
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    for curve in bag.fcurves:
                        path = curve.data_path
                        parts = path.split('"')
                        if len(parts) != 3 or parts[0] != "pose.bones[":
                            continue
                        name, field = parts[1], parts[2].removeprefix("].")
                        if name not in rig.pose.bones or field not in {"location", "rotation_quaternion", "scale"}:
                            continue
                        channel = channels.setdefault(name, {})
                        default = {"location": (0, 0, 0), "rotation_quaternion": (1, 0, 0, 0), "scale": (1, 1, 1)}
                        channel.setdefault(field, list(default[field]))[curve.array_index] = curve.evaluate(1.0)
        from mathutils import Quaternion, Vector
        if not channels:
            continue
        result[label] = {name: Matrix.LocRotScale(Vector(c["location"]),
                                                  Quaternion(c["rotation_quaternion"]), Vector(c["scale"]))
                         for name, c in channels.items()}

    recipe_path = Path(__file__).with_name("NativeFacePoses.json")
    if recipe_path.is_file():
        recipe = matching_face_recipe(recipe_path)
    elif Path(__file__).with_name("face_poses.py").is_file():
        folder = Path(__file__).resolve().parent
        sys.path[:0] = [str(folder), str(folder.parent)]
        from face_poses import prepare
        try:
            recipe = prepare(bpy.context.scene)
        except (ImportError, OSError, KeyError, ValueError) as exc:
            print(f"Game facial poses unavailable: {exc}", flush=True)
            return result
    else:
        return result

    face = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE" and o.get("bp_slot") == "face_surface")
    gltf_to_blender = np.array([[1,0,0],[0,0,-1],[0,1,0]])
    axes = {}
    for name, world in recipe["restWorld"].items():
        bone = face.pose.bones.get(name)
        if bone is None:
            continue
        link = next((c for c in bone.constraints if c.type == "COPY_TRANSFORMS" and c.target == controls), None)
        if not link or link.subtarget not in rig.pose.bones:
            continue
        edit = np.asarray(face.matrix_basis @ bone.bone.matrix_local)[:3, :3]
        correction = np.linalg.solve(gltf_to_blender @ np.array(world)[:3, :3], edit)
        axis = Matrix(correction.tolist()).to_quaternion().to_matrix().to_4x4()
        axes[name] = link.subtarget, axis
    for label, pose in recipe["poses"].items():
        if label in result:
            continue
        result[label] = {axes[n][0]: axes[n][1].transposed() @ Matrix(delta) @ axes[n][1]
                         for n, delta in pose["deltas"].items() if n in axes}
    return result


def bake_face_shapes(obj, rig, poses, stage, native=None):
    if not poses:
        return
    deps = bpy.context.evaluated_depsgraph_get()
    def evaluated_positions():
        bpy.context.view_layer.update()
        data = obj.evaluated_get(deps).data
        points = np.empty((len(data.vertices), 3), dtype=np.float32)
        data.vertices.foreach_get("co", points.ravel())
        return points

    rest = evaluated_positions()
    basis = obj.shape_key_add(name="Basis", from_mix=False)
    original = np.empty_like(rest)
    basis.data.foreach_get("co", original.ravel())
    from face_poses import menu_label
    records = []
    for label, channels in poses.items():
        if native:
            surface, selected, source, axes = native
            delta = np.zeros_like(rest)
            delta[selected] = (surface.evaluate(channels["deltas"]) - surface.neutral)[source] @ axes
        else:
            saved = {n: rig.pose.bones[n].matrix_basis.copy() for n in channels}
            try:
                for n, mat in channels.items():
                    rig.pose.bones[n].matrix_basis = mat
                delta = evaluated_positions() - rest
            finally:
                for n, mat in saved.items():
                    rig.pose.bones[n].matrix_basis = mat
                bpy.context.view_layer.update()
        distance = np.linalg.norm(delta, axis=1)
        if not np.isfinite(distance).all() or distance.max() < 1e-5:
            raise ValueError(f"Game facial pose failed to move the exported skin: {label}")
        key = obj.shape_key_add(name=label, from_mix=False)
        key.data.foreach_set("co", (original + delta).ravel())
        key.value = 0
        group, title = menu_label(label)
        records.append({"name": label, "group": group, "title": title, "movingVertices": int(np.count_nonzero(distance > 1e-5)),
                        "maxDisplacement": float(distance.max())})
        print(f"VRChat face {label}: {np.count_nonzero(distance > 1e-5)} moving vertices, "
              f"maximum {distance.max()*1000:.2f} mm", flush=True)
    if not np.allclose(evaluated_positions(), rest, atol=1e-6, rtol=0):
        raise ValueError("Neutral face changed after baking expression shapes")
    (stage / "FaceShapes.json").write_text(json.dumps({"shapes": records}), encoding="utf-8")


def main(destination=None, command_pack=False):
    source = Path(bpy.data.filepath)
    body = bpy.data.objects.get("Character")
    if not body or body.get("bp_slot") != "character":
        raise ValueError("Select a BP Character Studio character .blend")
    rig_only = "--rig-only" in sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else False
    dest = source.with_name(source.stem + ("-VRC-rig" if rig_only else "-VRC"))
    if destination is not None:
        dest = Path(destination)
    if dest.exists():
        raise FileExistsError(f"Output already exists: {dest}")
    recipe = None
    sys.path.append(str(Path(__file__).resolve().parents[1]))
    if not rig_only:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from garment_chains import recipe_for, write_bindings
        recipe = recipe_for(bpy.context.scene)
    obj, rig = convert_rig(body, live_cloth=not rig_only, garment_recipe=recipe)
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / dest.name
        stage.mkdir()
        shell = None
        garments = []
        has_emotes = False
        normal_bake = None
        if rig_only:
            for item in list(bpy.context.scene.objects):
                if item not in (rig, obj):
                    bpy.data.objects.remove(item, do_unlink=True)
            select(rig)
            rig.show_in_front = True
            for area in bpy.context.screen.areas if bpy.context.screen else ():
                if area.type == "VIEW_3D":
                    area.spaces.active.overlay.show_bones = True
            bpy.ops.wm.save_as_mainfile(filepath=str(stage / "Rig.blend"), copy=True)
        else:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from cloth_export import footwear_points, move_cloth_sections
            from assemble import facial_placeholders, remove_facial_placeholders
            shell = separate_outline(obj, stage)
            # Older Studio files still contain the origin marker. Detect it
            # before material merging, then keep the existing atlas layout.
            placeholders = facial_placeholders(obj)
            shoe_points = footwear_points(obj)
            brow_material = bake(obj, stage)
            remove_facial_placeholders(obj.data, placeholders)
            brow_uv = {}
            garments = move_cloth_sections(body, obj, rig, stage, select, human_names(), shoe_points)
            write_bindings(recipe, body, rig, human_names(), stage)
            scene = bpy.context.scene
            if scene.get("bp_native_face_skin"):
                import base64
                import zlib
                from native_face import FaceSurface, face_mapping
                from face_poses import prepare
                from gltf_arrays import brow_ink_uvs
                glb = zlib.decompress(base64.b85decode(bpy.data.texts[scene["bp_native_face_skin"]].as_string()))
                surface = FaceSurface(glb)
                if shell is not None:
                    # The game's mouth hull surrounds the moving teeth. A separate
                    # renderer misses SDK-driven blink/viseme weights as well as FX.
                    shell.data.uv_layers[0].name = obj.data.uv_layers[0].name
                    select(obj)
                    shell.select_set(True)
                    bpy.ops.object.join()
                    shell = None
                    manifest = stage / "Outline.json"
                    outline = json.loads(manifest.read_text(encoding="utf-8"))
                    outline["onCharacter"] = True
                    manifest.write_text(json.dumps(outline), encoding="utf-8")
                ids = np.empty(len(obj.data.vertices), dtype=np.int32)
                obj.data.attributes["bp_face_vertex_id"].data.foreach_get("value", ids)
                positions = np.empty((len(ids), 3), dtype=np.float32)
                obj.data.vertices.foreach_get("co", positions.ravel())
                mapping = face_mapping(ids, positions, surface.neutral, surface.outlines)
                ear_normals = _ear_lighting(obj.data, surface, mapping)
                original_uv = brow_ink_uvs(glb)
                brow_uv = {int(i): original_uv[j] for i, j in zip(*mapping[:2]) if j in original_uv}
                recipe_file = Path(__file__).with_name("NativeFacePoses.json")
                recipe = matching_face_recipe(recipe_file) if recipe_file.is_file() else prepare(scene)
                poses = recipe["poses"]
                bake_face_shapes(obj, rig, poses, stage, (surface, *mapping))
                normal_bake = positions, mapping, surface, poses, ear_normals
            else:
                bake_face_shapes(obj, rig, face_pose_channels(body, rig), stage)
            if command_pack:
                from studio_export import export_commands
                export_commands(body, rig, stage)
            from emotes import install
            has_emotes = (destination is None or command_pack) and install(body, rig, human_names(), stage)
            if has_emotes:
                # FBX steps the scene through every take. The original Blender
                # garment simulations and preview rigs have already been converted.
                exported = {rig, obj, shell, *garments}
                for item in list(bpy.context.scene.objects):
                    if item not in exported:
                        bpy.data.objects.remove(item, do_unlink=True)
        select(rig)
        obj.select_set(True)
        for garment in garments:
            garment.select_set(True)
        if shell:
            shell.select_set(True)
        result = bpy.ops.export_scene.fbx(filepath=str(stage / "Avatar.fbx"), use_selection=True,
                                           add_leaf_bones=False, bake_anim=has_emotes, use_mesh_modifiers=False,
                                           bake_anim_use_nla_strips=has_emotes, bake_anim_use_all_actions=False,
                                           # A constant bent finger still needs keys on its stationary rotation axis.
                                           bake_anim_use_all_bones=True, bake_anim_force_startend_keying=True,
                                           bake_anim_simplify_factor=0.1,
                                           apply_scale_options="FBX_SCALE_UNITS", axis_forward="-Z", axis_up="Y")
        if "FINISHED" not in result:
            raise RuntimeError("FBX export failed")
        if normal_bake:
            import importlib
            from native_face import set_fbx_shape_normals, write_face_normals, write_fbx_tree
            addon = next(name.rsplit(".",1)[0] for name in sys.modules if name.endswith("io_scene_fbx.export_fbx_bin"))
            path = stage / "Avatar.fbx"
            tree, version = importlib.import_module(addon + ".parse_fbx").parse(str(path))
            set_fbx_shape_normals(tree, *normal_bake)
            write_fbx_tree(path, tree, version, importlib.import_module(addon + ".encode_bin"))
            write_face_normals(tree, path, stage / "FaceNormals.json",
                               brow_uv=brow_uv, brow_material=brow_material)
        if destination is None and not rig_only and "--unity-import" not in sys.argv:
            from shutil import copy2
            scripts = Path(__file__).parent
            (stage / "Editor").mkdir()
            copy2(scripts / "Editor" / "BPAvatarBuilder.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPExportPicker.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPStableGaze.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPFaceNormals.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPHandPoseCheck.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPGarmentPhysics.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPWinterHem.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPGarmentChains.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPGameEmotes.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPStances.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPGroundMotion.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPFaceMenu.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPCommandLibrary.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPMouthPlayback.cs", stage / "Editor")
            copy2(scripts / "BPSurface.cginc", stage)
            copy2(scripts / "BPDaylight.lilcontainer", stage)
            from vrc.package_tryon import LILTOON_FILES, STUDIO_NOTICES
            for name, source in {**STUDIO_NOTICES, **LILTOON_FILES}.items():
                copy2(source, stage / "Editor" / name)
            copy2(scripts / "lilCustomShaderDatas.lilblock", stage)
            copy2(scripts / "BPNativeOutline.shader", stage)
            copy2(scripts / "BPGlasses.shader", stage)
        stage.rename(dest)
    print("VRChat export:", dest, flush=True)


if __name__ == "__main__":
    main()
