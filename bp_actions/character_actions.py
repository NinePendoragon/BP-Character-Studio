"""Build selectable game actions on the same armature that drives the saved character."""
from pathlib import Path
import re
import tempfile

import bpy
import numpy as np

# The wardrobe and diagnostic scripts also use this module as their action API.
from bp_actions.channels import (body_targets, joint_matrices, local_channels, quaternion,
                                 skeletal_channels, target_bones, write_action)
from bp_actions.facial import POSE_FIELDS, bake_curves, facial_library, pose_channels
from bp_actions.playback import activate_preview, check_playback
from bp_actions.sources import ASSET_ERRORS, game_packages, motion_tools
from bp_actions.commands import facial_anchor
from bp_actions.game_motion import (M01_TRANSITIONS, creation_transition, facial_events, read_psa,
                         sequence_curves, sequence_settings)
from bp_assets.paths import warn
from bp_character.studio_progress import progress
from vrc.emotes import gait_actions, gait_sources, jump_actions, jump_sources


def bake_clap(controls, samples, times, fps, speed, path, skeleton, body, grip_axes):
    from bp_actions.hand_contact import bake_contacts, contact_windows, socket_points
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
        from bp_assets.player_parts import SECONDARY_BONE_SLOTS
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
