"""Build selectable game actions on the same armature that drives the saved character."""
from copy import deepcopy
from pathlib import Path
import configparser
import math
import os
import re
import struct
import tempfile

import bpy
import numpy as np
from mathutils import Matrix

from studio_progress import progress
from bp_commands import facial_anchor
from bp_stance import idle_sources, standing_order
from bp_fitting.accessory_fit import B, U
from face_shape import apply_poses, pose_asset, read_poses, rotation
from face_surface import load
from bp_character.eyelid_fit import orbital_layers
from game_motion import curve_samples, continuous, inverse, product, read_psa, sequence_curves, sequence_settings, translation_modes, facial_events
from game_motion import M01_TRANSITIONS, creation_transition
from vrc.emotes import gait_sources, gait_actions, jump_sources, jump_actions
from paths import run_umodel, warn

ASSET_ERRORS = (OSError, ValueError, KeyError, IndexError, struct.error, configparser.Error)
POSE_FIELDS = {"eye": "FacialPoseAssetEye", "brow": "FacialPoseAssetBrow", "mouth": "FacialPoseAssetMouth"}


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


def facial_library(controls, packages, appearance, pristine, adjustments, neutral, cache, exe, pak, report):
    rig = next(r for r in bpy.context.scene.objects if r.type == "ARMATURE" and r.get("bp_slot") == "face_surface")
    current = deepcopy(pristine)
    apply_poses(current, appearance, adjustments, neutral)
    targets = target_bones(rig, controls, current)
    library = {}
    for slot, field in POSE_FIELDS.items():
        try:
            asset = pose_asset(packages.get(slot), cache, exe, pak, field)
            if not asset:
                raise ValueError(f"部件没有指定 {field}")
            poses = read_poses(asset)
        except ASSET_ERRORS as exc:
            report["skipped"][field] = str(exc)
            continue
        for label, tracks in poses.items():
            source = asset.stem + "/" + label
            try:
                branch = next(orbital_layers(pristine, {slot: tracks}))
                if not targets.keys() & branch.keys():
                    raise ValueError("当前脸部骨架没有该姿势的分支轨道")
                library[label] = slot, branch
                samples = pose_channels(pristine, appearance, adjustments, neutral, targets,
                                        [(slot, branch, 1.0)])
                write_action(controls, "Face · " + label, source, samples, np.array([1.]), report)
            except ASSET_ERRORS as exc:
                report["skipped"][source] = str(exc)
    return targets, library


def pose_channels(pristine, appearance, adjustments, neutral, targets, weighted):
    nodes = deepcopy(pristine)
    active_slots = {slot for slot, _, _ in weighted}
    other = {slot: track for slot, track in neutral.items() if slot not in active_slots}
    layers = []
    for slot in active_slots:
        remaining = 1. - sum(weight for kind, _, weight in weighted if kind == slot)
        if remaining > 1e-6 and slot in neutral:
            default = next(orbital_layers(nodes, {slot: neutral[slot]}))
            layers.append((default, remaining))
    layers.extend((track, weight) for _, track, weight in weighted if weight)
    apply_poses(nodes, appearance, adjustments, other, layers)
    covered = set().union(*(track for _, track, _ in weighted))
    for branch in orbital_layers(nodes, {s: t for s, t in neutral.items() if s in active_slots}):
        covered.update(branch)
    samples = []
    for node in nodes:
        name = node["name"]
        if name not in targets or name not in covered:
            continue
        pose, rest, basis = targets[name]
        local = np.asarray(node["matrix"]).reshape(4, 4).T
        axis = np.eye(4)
        axis[:3, :3] = rotation(basis)
        delta = axis.T @ np.linalg.solve(rest, local) @ axis
        loc, rot, scale = Matrix(delta.tolist()).decompose()
        samples.extend((pose, prop, np.asarray(value)[None, :]) for prop, value in
                       (("location", loc), ("rotation_quaternion", rot), ("scale", scale)))
    return samples


def bake_curves(name, decoded, library, args, fps, speed, report):
    count, rate, curves = decoded
    labels = [label for label, values in curves.items() if np.any(values) and label in library]
    unknown = [label for label, v in curves.items() if np.any(v) and label not in library]
    if unknown:
        report["unmapped_tracks"].setdefault(name, []).extend(unknown)
    if not labels:
        return False
    # Many expressions are held. Evaluate each distinct set of weights once.
    rows, order = np.unique(np.column_stack([curves[k] for k in labels]), axis=0, return_inverse=True)
    results = []
    for row in rows:
        weighted = [(*library[label], float(weight)) for label, weight in zip(labels, row)]
        results.append(pose_channels(*args, weighted))
    samples = []
    for column in zip(*results):
        pose, prop, _ = column[0]
        values = np.vstack([v for _, _, v in column])[order.ravel()]
        if prop == "rotation_quaternion":
            values = continuous(values)
        samples.append((pose, prop, values))
    times = 1 + np.arange(count) * fps / ((rate or 1.) * (abs(speed) or 1.))
    if speed < 0:
        samples = [(pose, prop, v[::-1]) for pose, prop, v in samples]
    return samples, times


def game_packages(folder, family, face_type, run, report):
    sex = "Female" if family == "F" else "Male"
    patterns = [f"AS_AN_Creation_Face*_{sex}*", "AS_C*_EMO_*", f"AS_{family}*_EMO_*", f"AS_CH_{family}000_fai_*",
                "SM_Em*", "SM_Qem*", "BS_EMO_*", "BS_FEMO_*", "AST_C000_HoldHand"]
    gaits = set(gait_sources(family).values())
    if family == "M":
        gaits.update(n.replace("AS_C000_", "AS_M000_") for n in gait_sources(family).values())
    gaits.update(jump_sources(family).values())
    gaits.update(idle_sources(family))
    patterns.extend(sorted(gaits))
    if face_type:
        patterns.append(f"AS_CH_{face_type}_fac_*")
    code = run("-save", folder, patterns)
    if code:
        report["skipped"]["游戏动作索引"] = f"UModel 搜索退出码 {code}"
    # Blend spaces and command states can reference player clips outside the
    # EMO naming convention. Follow their cooked package imports as well.
    from part_presets import names_from_header
    from body_shape import import_name
    refs = set()
    for path in folder.rglob("*.uasset"):
        if path.parent.name.lower() != "emote" or "StateMachine" not in path.parts:
            continue
        try:
            header = path.read_bytes()
            names = names_from_header(header)
            length, = struct.unpack_from("<i", header, 28)
            summary = 36 + abs(length) * (2 if length < 0 else 1)
            count, = struct.unpack_from("<i", header, summary+24)
            for i in range(count):
                ref = import_name(header, names, -i-1)
                if re.fullmatch(rf"/Game/Animations/Player/(?:C000|{family}000)/AS_\w+", ref):
                    refs.add(ref)
        except ASSET_ERRORS as exc:
            report["skipped"][path.stem] = str(exc)
    existing = {path.stem for path in folder.rglob("*.uasset")}
    missing = sorted(ref for ref in refs if Path(ref).name not in existing)
    for start in range(0, len(missing), 32):
        run("-save", folder, missing[start:start+32])
    assets = {}
    for path in folder.rglob("*.uasset"):
        parts = path.relative_to(folder).parts
        if "Game" not in parts:
            continue
        package = "/" + "/".join(parts[parts.index("Game"):])[:-7]
        body = re.fullmatch(rf"/Game/Animations/Player/(?:C000|{family}000)/AS_(?:C|{family})\d{{3}}_\w+_EMO_\w+", package, re.I)
        face = re.fullmatch(rf"/Game/Facial/(?:{family}000|{face_type})/AS_CH_(?:{family}000_fai|{face_type}_fac)_\d+", package, re.I)
        preview = re.fullmatch(rf"/Game/Character/Common/Skeleton/AS_AN_Creation_Face\w+_{sex}", package)
        if body or face or preview or package in refs or path.stem in gaits:
            assets[path.stem] = (package, bool(face), path)
    for ref in refs:
        if Path(ref).name not in assets:
            report["skipped"][ref] = "没有提取到指令引用的动画包"
    return assets


def bake_clap(controls, samples, times, fps, speed, path, skeleton, body, grip_axes):
    from hand_contact import bake_contacts, contact_windows, socket_points
    windows = contact_windows(path)
    if not windows:
        return samples, times, []
    if skeleton is None:
        raise ValueError("缺少包含握持插槽的游戏骨架")
    points = {}
    for socket, (bone, pivot, axes) in socket_points(skeleton, {n for w in windows for n in w[3:5]}).items():
        to_control = .01 * grip_axes[bone]
        points[socket] = body[bone][0].name, to_control @ pivot, to_control @ axes
    bones = controls.data.bones
    parents = {b.name: b.parent.name if b.parent else None for b in bones}
    rest = {b.name: np.asarray(b.parent.matrix_local.inverted() @ b.matrix_local if b.parent else b.matrix_local)
            for b in bones}
    # Keep authored sample times and evaluate contact at the exact notify edges
    # and at displayed frames, including when the game and scene rates differ.
    rate = fps / (abs(speed) or 1.)
    edges = [1 + t*rate for start, length, *_ in windows for t in (start, start+length)]
    frames = np.unique(np.clip(np.r_[times, edges, np.arange(np.ceil(times[0]), times[-1])],
                               times[0], times[-1]).astype(np.float32)).astype(float)
    sampled = []
    for pose, prop, values in samples:
        v = np.stack([np.interp(frames, times, col) for col in values.T], axis=1)
        if prop == "rotation_quaternion":
            v /= np.linalg.norm(v, axis=1, keepdims=True)
        sampled.append((pose.name, prop, v))
    chains = {side: [body[side+"_"+joint+"_J"][0].name for joint in ("Arm", "ForeArm", "Wrist")]
              for side in {w[2] for w in windows}}
    corrected, errors = bake_contacts(sampled, (frames-1)/rate, windows, parents, rest, points, chains)
    return [(controls.pose.bones[n], prop, v) for n, prop, v in corrected], frames, errors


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


def import_creation_transition(name, assets, controls, body, fps, report, skeletons):
    from bp_garments.kimono_sleeves import bake_equipped

    source, _, path = assets[name]
    skeleton, duration, speed = sequence_settings(path)
    if not skeleton or not np.isfinite([duration, speed]).all() or duration <= 0 or not speed:
        raise ValueError("M01 动作的骨架或时长无效")
    _, policies = skeletons(skeleton)
    # translation_modes preserves the reference skeleton's serialized order.
    count, tracks = creation_transition(path, list(policies))
    samples = skeletal_channels(name, tracks, body, policies, report)
    if speed < 0:
        samples = [(p, prop, values[::-1]) for p, prop, values in samples]
    times = np.linspace(1, 1 + fps*duration/abs(speed), count)
    action = write_action(controls, name, source, samples, times, report)
    bake_equipped(action, controls, bpy.context.scene)
    report["skipped"].pop(name, None)
    print(f"从本机动画包读取 {name}（{count} 帧）", flush=True)


def import_batch(batch, assets, folder, run, controls, face, body, fps, report, skeletons, facial, grip_axes):
    with tempfile.TemporaryDirectory(dir=folder) as output:
        dest = Path(output)
        code = run("-export", dest, [assets[n][0] for n in batch])
        pending = set(batch)
        for psa in sorted(dest.rglob("*.psa")):
            try:
                for name, count, rate, tracks in read_psa(psa):
                    if name not in pending:
                        continue
                    source, face_clip, path = assets[name]
                    skeleton, duration, speed = sequence_settings(path)
                    skeleton_path, policies = skeletons(skeleton) if skeleton else (None, {})
                    targets = face if face_clip else body
                    samples = skeletal_channels(name, tracks, targets, policies, report)
                    if face_clip:
                        samples = [sample for sample in samples if not facial_anchor(sample[0].name)]
                    moving = any(np.max(np.abs(v[:, 1:] if prop == "rotation_quaternion" else v)) > 1e-5
                                 for _, prop, v in samples)
                    if moving or facial.get(name):
                        if duration > 0 and speed:
                            times = np.linspace(1, 1 + fps*duration/abs(speed), count)
                        else:
                            times = 1 + np.arange(count) * fps / (rate or 1.)
                        if "applause" in name.lower():
                            try:
                                samples, times, errors = bake_clap(controls, samples, times, fps, speed, path,
                                                                   skeleton_path, body, grip_axes)
                                if errors:
                                    report.setdefault("hand_contacts", {})[name] = {
                                        "windows": len(errors), "max_target_error_mm": 1000*max(errors)}
                            except ASSET_ERRORS as exc:
                                report["unmapped_tracks"].setdefault(name, []).append(f"拍掌 IK：{exc}")
                        if speed < 0:
                            times = times[0]+times[-1]-times[::-1]
                            samples = [(p, prop, v[::-1]) for p, prop, v in samples]
                        action = write_action(controls, name, source, samples, times, report, facial.get(name))
                        if not face_clip:
                            from bp_garments.kimono_sleeves import bake_equipped
                            bake_equipped(action, controls, bpy.context.scene)
                        try:
                            events = facial_events(path)
                        except ASSET_ERRORS as exc:
                            report["unmapped_tracks"].setdefault(name, []).append(f"表情事件：{exc}")
                        else:
                            for label, start, length in events:
                                for t, suffix in ((start, ""), (start+length, " End")):
                                    seconds = (duration-t if speed < 0 else t) / (abs(speed) or 1.)
                                    action.pose_markers.new(label+suffix).frame = round(1 + fps*seconds)
                            if events:
                                report["events"][name] = [label for label, _, _ in events]
                    else:
                        report["skipped"][name] = "没有可驱动当前骨架的非零通道"
                    pending.remove(name)
            except ASSET_ERRORS as exc:
                if len(batch) == 1:
                    report["skipped"][batch[0]] = str(exc)
    for name in sorted(pending):
        if name in M01_TRANSITIONS:
            try:
                import_creation_transition(name, assets, controls, body, fps, report, skeletons)
            except ASSET_ERRORS as exc:
                report["skipped"][name] = f"本机 M01 过渡动作读取失败：{exc}"
        elif facial.get(name) and len(batch) == 1:
            samples, times = facial[name]
            write_action(controls, name, assets[name][0], samples, times, report)
            report["unmapped_tracks"].setdefault(name, []).append("UModel 未返回可用的骨骼序列，已保留表情曲线")
        elif len(batch) > 1:
            import_batch([name], assets, folder, run, controls, face, body, fps, report, skeletons, facial, grip_axes)
        else:
            report["skipped"].setdefault(name, f"UModel 未返回该序列（退出码 {code}）")


def check_playback(controls, report, family):
    scene = bpy.context.scene
    mesh = scene.objects.get("Character")
    anim = controls.animation_data
    actions = [bpy.data.actions[entry["action"]] for entry in report["actions"]]
    face = next((a for a in actions if a.name.lower().startswith("face · e_close")), None)
    available = {a.name: a for a in actions if a.frame_end > a.frame_start}
    clips = [available[n] for n in standing_order(family) if n in available]
    if mesh is None:
        return

    def positions():
        evaluated = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
        points = np.empty(len(evaluated.vertices)*3, dtype=np.float32)
        evaluated.vertices.foreach_get("co", points)
        return points.reshape(-1, 3)

    before = positions()
    rest = [(p, p.matrix_basis.copy()) for p in controls.pose.bones]
    frame, subframe = scene.frame_current, scene.frame_subframe
    report["playback_check"] = {}
    report["playback_motion"] = {}
    def sample(action, check_motion):
        try:
            anim.action = action
            anim.action_slot = action.slots[0]
            first = None
            displacement = motion = 0.
            for factor in ((0., .37, .72, 1.) if check_motion else (0.,)):
                t = action.frame_start + factor * (action.frame_end - action.frame_start)
                scene.frame_set(int(t), subframe=t-int(t))
                points = positions()
                if first is None:
                    first = points
                displacement = max(displacement, float(np.linalg.norm(points-before, axis=1).max()))
                motion = max(motion, float(np.linalg.norm(points-first, axis=1).max()))
                if motion > 1e-5:
                    break
            report["playback_check"][action.name] = displacement
            if check_motion:
                report["playback_motion"][action.name] = motion
            return motion
        finally:
            anim.action = None
            for pose, matrix in rest:
                pose.matrix_basis = matrix
            scene.frame_set(frame, subframe=subframe)

    if face is not None:
        sample(face, False)
        if report["playback_check"][face.name] < 1e-5:
            warn(f"{face.name} 已写入，但播放抽查没有检测到网格变形")
    for action in clips:
        if sample(action, True) > 1e-5:
            report["preview_action"] = action.name
            break
    else:
        warn("没有可播放的站立待机，已保留初始姿态")
    if not np.allclose(positions(), before, atol=1e-5, rtol=0):
        raise ValueError("表情动作播放检查后未能恢复角色初始姿态")


def activate_preview(controls, report):
    name = report.get("preview_action")
    if not name:
        return
    scene = bpy.context.scene
    action = bpy.data.actions[name]
    controls.animation_data.action = action
    controls.animation_data.action_slot = action.slots[0]
    controls["bp_preview_action"] = name
    scene.frame_start = math.floor(action.frame_start)
    scene.frame_end = math.ceil(action.frame_end)
    scene.frame_set(scene.frame_start)
    bpy.ops.object.select_all(action="DESELECT")
    controls.select_set(True)
    bpy.context.view_layer.objects.active = controls
    print(f"时间轴已绑定 {name}，第 {scene.frame_start}–{scene.frame_end} 帧，按空格播放", flush=True)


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


def motion_tools(exe, cache, pak, report):
    def run(mode, destination, packages_to_open):
        args = [str(exe), mode, "-game=ue4.27", "-path="+str(pak), "-out="+str(destination)]
        if mode == "-export":
            args.append("-psk")
        key = os.getenv("BP_CHARACTER_KEY")
        if key:
            args.append("-aes="+key)
        args += ["-pkg="+p for p in packages_to_open[1:]]
        return run_umodel(args + packages_to_open[:1], destination)

    from functools import lru_cache
    from part_presets import extract

    @lru_cache(maxsize=None)
    def skeletons(name):
        folder = cache / "motion-skeletons"
        folder.mkdir(exist_ok=True)
        try:
            path = extract([name], folder, exe, pak).get(name)
            if path:
                return path, translation_modes(path)
        except ASSET_ERRORS as exc:
            report["skipped"][name] = f"骨架位移重定向：{exc}"
        report["skipped"].setdefault(name, "缺少骨架位移规则，沿用动画位移")
        return None, {}

    return run, skeletons


def add_missing_jump(controls, parts, appearance, cache, exe, pak):
    """Upgrade an older action-enabled .blend in memory, without touching the saved file."""
    family = {0: "M", 1: "F"}.get(appearance.get("gender"))
    if not family:
        return
    missing = []
    if not jump_actions(family, bpy.data.actions):
        missing.extend(jump_sources(family).values())
    gaits = gait_actions(family, bpy.data.actions)
    missing.extend(n for key, n in gait_sources(family).items() if key not in gaits)
    if not missing:
        return
    report = {"actions": [], "skipped": {}, "unmapped_tracks": {}, "events": {}}
    run, skeletons = motion_tools(exe, cache, pak, report)
    scene = bpy.context.scene
    try:
        # Gloves and shoes can supply the only finger and foot tracks.
        from player_parts import SECONDARY_BONE_SLOTS
        refs = {slot: parts[slot] for slot in parts.keys() & SECONDARY_BONE_SLOTS}
        body, axes = body_targets(controls, refs)
        names = [name for name in missing if name not in bpy.data.actions]
        if body and names:
            with tempfile.TemporaryDirectory(prefix="bp-jump-") as temp:
                folder = Path(temp)
                run("-save", folder, names)
                assets = {p.stem: ("/Game/Animations/Player/" + p.parent.name + "/" + p.stem, False, p)
                          for p in folder.rglob("*.uasset") if p.stem in names}
                if assets:
                    import_batch(sorted(assets), assets, folder, run, controls, {}, body,
                                 scene.render.fps / scene.render.fps_base, report, skeletons, {}, axes)
    except ASSET_ERRORS as exc:
        warn(f"无法补充本机移动与跳跃动作：{exc}")
    if not jump_actions(family, bpy.data.actions):
        warn("缺少完整的起跳、下落和落地动作，保留 VRChat 默认跳跃。")


def export_library(controls, parts, packages, appearance, nodes, adjustments, neutral, cache, exe, pak):
    report = {"actions": [], "skipped": {}, "unmapped_tracks": {}, "events": {}}
    controls.animation_data_create()
    face, library = facial_library(controls, packages, appearance, nodes, adjustments, neutral, cache, exe, pak, report) if nodes else ({}, {})
    if not nodes:
        report["skipped"]["face"] = "当前角色没有重建脸部骨架"
    body, grip_axes = body_targets(controls, parts)
    gender = appearance.get("gender")
    family = {0: "M", 1: "F"}.get(gender)
    face_id = re.search(r"_([FM]\d{3})_", parts.get("eye", ""))
    run, skeletons = motion_tools(exe, cache, pak, report)
    scene = bpy.context.scene
    fps = scene.render.fps / scene.render.fps_base
    if family:
        try:
            with tempfile.TemporaryDirectory(prefix="bp-motion-") as temp:
                folder = Path(temp)
                assets = game_packages(folder, family, face_id[1] if face_id else "", run, report)
                # Skip chair overlays before baking. Ground poses use Sit* prefixes.
                names = sorted(n for n in assets if not re.search(r"_EMO_.*_sit$", n, re.I))
                if not any(not face_clip for _, face_clip, _ in assets.values()):
                    report["skipped"]["EMO"] = "游戏包中没有找到可导出的角色表情指令动画"
                if not any(face_clip for _, face_clip, _ in assets.values()):
                    report["skipped"]["Facial/AS_CH"] = "没有找到当前角色的脸部动画序列"
                # FAI clips can consist exclusively of PoseAsset weights. PSA
                # carries bone keys only, so read those weights from the cooked sequence.
                progress("处理 Blender 动作", 0, len(names))
                for first in range(0, len(names), 12):
                    batch = names[first:first+12]
                    print(f"游戏表情动作 {first+1}–{first+len(batch)} / {len(names)}", flush=True)
                    facial = {}
                    for name in batch:
                        if not library:
                            break
                        _, _, asset = assets[name]
                        try:
                            decoded = sequence_curves(asset)
                            if decoded:
                                _, _, speed = sequence_settings(asset)
                                facial[name] = bake_curves(name, decoded, library,
                                                           (nodes, appearance, adjustments, neutral, face), fps, speed, report)
                        except ASSET_ERRORS as exc:
                            report["unmapped_tracks"].setdefault(name, []).append(f"脸部曲线：{exc}")
                    import_batch(batch, assets, folder, run, controls, face, body, fps, report, skeletons, facial, grip_axes)
                    progress("处理 Blender 动作", first + len(batch), len(names))
        except OSError as exc:
            report["skipped"]["UModel"] = str(exc)
    else:
        report["skipped"]["EMO"] = "无法确定当前角色的动作骨架类型"
    progress("检查动作播放")
    check_playback(controls, report, family)
    index = bpy.data.texts.new("游戏表情动作清单")
    index.use_fake_user = True
    if report.get("preview_action"):
        index.write(f"默认站立，打开文件后按空格播放 {report['preview_action']}。\n")
    index.write("选中 Character Pose，在摄影表的动作编辑器中搜索 LOC_Wait 切换站姿，搜索 Dance 选择舞蹈。Face · 开头的是单帧脸部姿势。\n")
    for entry in report["actions"]:
        index.write(f"{entry['action']}    {entry['frames']} 帧    {entry['source']}\n")
    for name, reason in report["skipped"].items():
        index.write(f"未导出    {name}    {reason}\n")
    for name, labels in report["events"].items():
        index.write(f"游戏表情状态事件（动作标记）    {name}    {', '.join(labels)}\n")
    for name, bones in report["unmapped_tracks"].items():
        index.write(f"未绑定轨道    {name}    {', '.join(bones)}\n")
    if report["skipped"] or report["unmapped_tracks"]:
        warn(f"游戏动作库：{len(report['skipped'])} 项未导出或缺少资源，"
             f"{len(report['unmapped_tracks'])} 项含未匹配轨道，详见「游戏表情动作清单」")
    print(f"写入游戏表情动作 {len(report['actions'])} 项", flush=True)
    return report
