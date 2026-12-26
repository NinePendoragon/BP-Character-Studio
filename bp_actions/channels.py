"""Map source joints into control-bone space and write Blender action slots."""
import bpy
from mathutils import Matrix
import numpy as np

from bp_fitting.accessory_fit import B, U
from bp_character.face_shape import rotation
from bp_character.face_surface import load
from bp_actions.game_motion import continuous, curve_samples, inverse, product


def quaternion(matrix):
    return np.roll(np.asarray(Matrix(matrix.tolist()).to_quaternion()), -1)


def joint_matrices(nodes):
    by_name = {}
    children = {child for node in nodes for child in node.get("children", ())}
    pending = [(i, np.eye(4)) for i in range(len(nodes)) if i not in children]
    while pending:
        index, parent = pending.pop()
        node = nodes[index]
        if "matrix" in node:
            local = np.asarray(node["matrix"]).reshape(4, 4).T
        else:
            local = np.eye(4)
            local[:3, 3] = node.get("translation", (0, 0, 0))
            local[:3, :3] = rotation(np.array(node.get("rotation", (0, 0, 0, 1)))) @ np.diag(node.get("scale", (1, 1, 1)))
        world = parent @ local
        by_name[node["name"]] = local, world
        pending.extend((child, world) for child in node.get("children", ()))
    return by_name


def target_bones(rig, controls, nodes, grip_axes=None):
    frames = joint_matrices(nodes)
    result = {}
    for bone in rig.pose.bones:
        link = next((c for c in bone.constraints if c.type == "COPY_TRANSFORMS" and c.target == controls), None)
        if link is None or bone.name not in frames:
            continue
        local, world = frames[bone.name]
        # Native glTF joint axes and Blender edit-bone roll can differ even for
        # identically named bones. Constraints consume the source bone's LOCAL channels.
        edit = np.asarray(rig.matrix_basis @ bone.bone.matrix_local)[:3, :3]
        correction = np.linalg.solve(B[:3, :3] @ world[:3, :3], edit)
        basis = quaternion(correction)
        control = controls.pose.bones[link.subtarget]
        result[bone.name] = (control, local, basis)
        if grip_axes is not None and bone.name.endswith("_GripOffset_J"):
            # Convert native socket vectors into the shaped control's local space.
            shaped = np.asarray(rig.matrix_world @ bone.matrix)[:3, :3]
            control_rest = np.asarray(controls.matrix_world @ control.bone.matrix_local)[:3, :3]
            grip_axes.setdefault(bone.name, np.linalg.solve(control_rest, shaped) @ rotation(basis).T @ U[:3, :3])
    return result


def write_action(controls, title, source, samples, times, report, facial=None):
    groups = [(samples, times)]
    if facial:
        face_samples, face_times = facial
        occupied = {(pose.name, prop) for pose, prop, _ in face_samples}
        groups = [([s for s in samples if (s[0].name, s[1]) not in occupied], times),
                  (face_samples, face_times)]
    if not any(channels for channels, _ in groups):
        raise ValueError("没有可绑定到当前角色的姿势通道")
    action = bpy.data.actions.new(title)
    try:
        slot = action.slots.new('OBJECT', controls.name)
        strip = action.layers.new("Game").strips.new(type='KEYFRAME')
        curves = strip.channelbags.new(slot).fcurves
        for channels, key_times in groups:
            for pose, prop, values in channels:
                path = pose.path_from_id(prop)
                indices = curve_samples(values, key_times, 1e-6 if prop == "location" else 1e-5)
                for axis in range(values.shape[1]):
                    curve = curves.new(path, index=axis)
                    points = curve.keyframe_points
                    points.add(len(indices))
                    points.foreach_set("co", np.column_stack((key_times[indices], values[indices, axis])).astype('f').ravel())
                    points.foreach_set("interpolation", np.ones(len(indices), dtype=np.int32))  # LINEAR
                    curve.update()
        action.use_frame_range = True
        action.frame_end = max(float(t[-1]) for _, t in groups)
        action.frame_start = 1
        action.use_fake_user = True
        action.asset_mark()
        action["bp_source"] = source
        report["actions"].append({"action": action.name, "source": source, "frames": max(len(t) for _, t in groups)})
        return action
    except Exception:
        bpy.data.actions.remove(action)
        raise


def local_channels(target, xyz, quat):
    pose, rest, basis = target
    if xyz is not None:
        xyz = np.linalg.solve(rest[:3, :3], (xyz-rest[:3, 3]).T).T @ rotation(basis)
        yield pose, "location", xyz
    if quat is not None:
        delta = product(product(inverse(basis), inverse(quaternion(rest[:3, :3]))), product(quat, basis))
        yield pose, "rotation_quaternion", np.roll(continuous(delta), 1, axis=1)


def skeletal_channels(name, tracks, targets, policies, report):
    missing = sorted(tracks.keys() - targets.keys())
    if missing:
        report["unmapped_tracks"].setdefault(name, []).extend(missing)
    samples = []
    for bone, (xyz, quat) in tracks.items():
        if bone not in targets:
            continue
        mode, length = policies.get(bone, ("Animation", 0.))
        if mode == "Skeleton":
            xyz = None
        elif mode == "AnimationScaled" and xyz is not None and length > 1e-7:
            xyz = xyz * (np.linalg.norm(targets[bone][1][:3, 3]) / length)
        elif mode not in {"Animation", "AnimationScaled"}:
            report["unmapped_tracks"].setdefault(name, []).append(f"{bone} 位移模式 {mode}")
            xyz = None
        samples.extend(local_channels(targets[bone], xyz, quat))
    return samples


def body_targets(controls, parts):
    body = {}
    grip_axes = {}
    rigs = sorted((r for r in bpy.context.scene.objects if r.type == "ARMATURE" and r.get("bp_slot") in parts),
                  key=lambda r: not r.get("bp_master_rig", r.get("bp_slot") == "upper"))
    for rig in rigs:
        slot = rig["bp_slot"]
        if slot.startswith("accessory"):
            continue
        doc, _ = load(parts[slot])
        for name, target in target_bones(rig, controls, doc["nodes"], grip_axes).items():
            body.setdefault(name, target)
    return body, grip_axes
