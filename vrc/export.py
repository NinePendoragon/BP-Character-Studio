"""Convert a Studio .blend in a disposable background Blender process."""
from pathlib import Path
from tempfile import TemporaryDirectory
from collections import defaultdict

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


def convert_rig(body):
    proxy = body.find_armature() or next(m.object for m in body.modifiers if m.type == "ARMATURE")
    deps = bpy.context.evaluated_depsgraph_get()
    mesh = bpy.data.meshes.new_from_object(body.evaluated_get(deps), preserve_all_data_layers=True, depsgraph=deps)
    obj = body.copy()
    obj.data = mesh
    bpy.context.collection.objects.link(obj)
    world = body.matrix_world.copy()
    obj.modifiers.clear()
    obj.parent = None
    obj.matrix_world = world
    rig_data = bpy.data.armatures.new("BP Skeleton")
    rig = bpy.data.objects.new("BP Skeleton", rig_data)
    bpy.context.collection.objects.link(rig)
    select(rig)
    bpy.ops.object.mode_set(mode="EDIT")
    bones = rig_data.edit_bones

    humanoid = human_names()
    # Follow the original object attachment before considering shared names.
    # A facial Root or Head belongs to the facial rig below the body Head.
    created = {}
    primary = {}
    def attachment(source):
        return next((c for c in source.constraints if c.type == "CHILD_OF"
                     and c.target and c.subtarget), None)

    def joint(source, pose):
        key = (source.name, pose.name)
        if key in created:
            return bones[created[key]]
        follow = attachment(source)
        if pose.parent:
            parent = joint(source, pose.parent)
        elif follow:
            parent = joint(follow.target, follow.target.pose.bones[follow.subtarget])
        else:
            parent = None
        matrix = source.matrix_world @ pose.matrix
        canonical = primary.get(pose.name)
        if canonical and not follow:
            other = bones[canonical]
            if other.parent == parent and (pose.name in humanoid or
                    (other.head - matrix.translation).length < 0.0001):
                created[key] = other.name
                return other
        bone = bones.new(pose.name if not follow else "Face_" + pose.name)
        bone.head = matrix.translation
        bone.tail = source.matrix_world @ pose.tail
        if bone.length < 0.00001:
            bone.tail.z += 0.001
        bone.align_roll(matrix.to_3x3().col[2])
        bone.parent = parent
        created[key] = bone.name
        if not follow:
            primary.setdefault(pose.name, bone.name)
        return bone

    mapping = {}
    links = {}
    for group in obj.vertex_groups:
        binding = proxy.pose.bones.get(group.name)
        if binding:
            links[group.index] = next(c for c in binding.constraints if c.type == "CHILD_OF")
    sources = sorted({link.target for link in links.values()},
                     key=lambda r: (r.get("bp_slot") != "upper", r.name))
    # A rigid glove or short sleeve may have no weight on a tracking joint.
    # Build the humanoid chain first; add garment/face deformation bones later.
    for source in sources:
        if not attachment(source):
            for name in humanoid:
                pose = source.pose.bones.get(name)
                if pose:
                    joint(source, pose)
    for index, link in links.items():
        mapping[index] = joint(link.target, link.target.pose.bones[link.subtarget]).name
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
    obj.modifiers.new("Skin", "ARMATURE").object = rig
    verify_skin(obj, rig)
    return obj, rig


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
    for name in ("Head", "LeftHand", "RightHand", "LeftLowerLeg", "RightLowerLeg"):
        joint = rig.pose.bones[name]
        descendants = {name, *(b.name for b in joint.children_recursive)}
        indices = {g.index for g in obj.vertex_groups if g.name in descendants}
        samples = [v.index for v in obj.data.vertices if v.groups and
                   all(g.group in indices for g in v.groups if g.weight > 0)]
        if not samples:
            raise ValueError(f"No skin follows {name}")
        world = obj.matrix_world.copy()
        rest = joint.matrix.copy()
        original = joint.matrix_basis.copy()
        try:
            joint.rotation_quaternion = Quaternion((0, 0, 1), 0.25)
            bpy.context.view_layer.update()
            delta = joint.matrix @ rest.inverted()
            posed = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
            moved = 0.0
            error = 0.0
            for index in samples[::max(1, len(samples) // 256)]:
                start = world @ obj.data.vertices[index].co
                predicted = delta @ start
                moved = max(moved, (predicted - start).length)
                error = max(error, (world @ posed.vertices[index].co - predicted).length)
            if moved < 0.00001 or error > 0.0001:
                raise ValueError(f"Skin pose check failed: {name}, motion={moved:g}, error={error:g} m")
            print(f"Verified {name}: {len(samples)} fully bound vertices, sampled error {error*1000:.4f} mm")
        finally:
            joint.matrix_basis = original
            bpy.context.view_layer.update()


def bake(obj, dest):
    mesh = obj.data
    original = next(u.name for u in mesh.uv_layers if u.active_render)
    atlas = mesh.uv_layers.new(name="BP_VRC_Atlas")
    mesh.uv_layers.active = atlas
    select(obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(island_margin=0.003)
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh.uv_layers[original].active_render = True
    bpy.context.scene.render.engine = "CYCLES"
    bpy.context.scene.cycles.samples = 1
    mats = {s.material for s in obj.material_slots if s.material}
    size = 4096
    image = bpy.data.images.new("BP avatar color", size, size, alpha=True)
    image.alpha_mode = "CHANNEL_PACKED"
    outputs = []
    for mat in mats:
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
            if src.is_linked:
                tree.links.new(src.links[0].from_socket, color)
            a = shader.inputs["Alpha"]
            opacity = a.default_value
            alpha = a.links[0].from_socket if a.is_linked else None
        hair = next((n for n in tree.nodes if n.label == "Hair palette under scene lighting"), None)
        if hair:
            lit = hair.inputs[0].links[0].from_node.inputs[2]
            tree.links.new(lit.links[0].from_socket, color)
        for n in list(tree.nodes):
            if n.label == "BP dye" and any(t.label == "BP iris diffuse" for t in tree.nodes):
                tree.links.new(n.outputs["Color"], color)
            if n.label == "Filtered eyelash coverage":
                alpha = n.outputs["Color"]
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tree.nodes.active = tex
        outputs.append((tree, color, alpha, opacity, tex))
    def emit():
        result = bpy.ops.object.bake(type="EMIT", uv_layer=atlas.name, margin=4, use_clear=True)
        if "FINISHED" not in result:
            raise RuntimeError("Atlas baking failed")
    emit()
    rgba = np.empty(size * size * 4, dtype=np.float32)
    image.pixels.foreach_get(rgba)
    mask = bpy.data.images.new("Coverage", size, size, is_data=True)
    for tree, color, alpha, opacity, tex in outputs:
        tex.image = mask
        for link in list(color.links):
            tree.links.remove(link)
        color.default_value = (opacity, opacity, opacity, 1)
        if alpha:
            tree.links.new(alpha, color)
    emit()
    coverage = np.empty_like(rgba)
    mask.pixels.foreach_get(coverage)
    rgba[3::4] = coverage[::4]
    image.pixels.foreach_set(rgba)
    image.filepath_raw = str(dest / "Avatar.png")
    image.file_format = "PNG"
    image.save()
    for name in list(mesh.uv_layers.keys()):
        if name != "BP_VRC_Atlas":
            mesh.uv_layers.remove(mesh.uv_layers[name])
    mat = bpy.data.materials.new("BP Avatar")
    mesh.materials.clear()
    mesh.materials.append(mat)
    for p in mesh.polygons:
        p.material_index = 0


def main():
    source = Path(bpy.data.filepath)
    body = bpy.data.objects.get("Character")
    if not body or body.get("bp_slot") != "character":
        raise ValueError("Select a BP Character Studio character .blend")
    rig_only = "--rig-only" in sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else False
    dest = source.with_name(source.stem + ("-VRC-rig" if rig_only else "-VRC"))
    if dest.exists():
        raise FileExistsError(f"Output already exists: {dest}")
    controls = bpy.data.objects.get(body.get("bp_pose_controls", ""))
    if controls and controls.animation_data and controls.animation_data.action:
        if controls.animation_data.action.name == controls.get("bp_preview_action"):
            # Build the avatar bind pose from the saved body proportions.
            controls.data.pose_position = "REST"
            bpy.context.view_layer.update()
    obj, rig = convert_rig(body)
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / dest.name
        stage.mkdir()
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
            bake(obj, stage)
        select(rig)
        obj.select_set(True)
        result = bpy.ops.export_scene.fbx(filepath=str(stage / "Avatar.fbx"), use_selection=True,
                                           add_leaf_bones=False, bake_anim=False, use_mesh_modifiers=False,
                                           axis_forward="-Z", axis_up="Y")
        if "FINISHED" not in result:
            raise RuntimeError("FBX export failed")
        stage.rename(dest)
    print("VRChat export:", dest, flush=True)


if __name__ == "__main__":
    main()
