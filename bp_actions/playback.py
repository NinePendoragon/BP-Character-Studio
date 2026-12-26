"""Verify mesh motion and bind the selected idle action to the saved timeline."""
import math

import bpy
import numpy as np

from bp_actions.stance import standing_order
from bp_assets.paths import warn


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
