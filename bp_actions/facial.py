"""Build facial poses and sample mixed expression curves on the character rig."""
from copy import deepcopy

import bpy
from mathutils import Matrix
import numpy as np

from bp_character.eyelid_fit import orbital_layers
from bp_character.face_shape import apply_poses, pose_asset, read_poses, rotation
from bp_actions.game_motion import continuous

from .channels import target_bones, write_action
from .sources import ASSET_ERRORS

POSE_FIELDS = {"eye": "FacialPoseAssetEye", "brow": "FacialPoseAssetBrow", "mouth": "FacialPoseAssetMouth"}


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
