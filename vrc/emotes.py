"""Retarget authored Studio body actions from the shaped A-pose to the exported T-pose."""
import hashlib
import json
import math
from pathlib import Path
import re

import numpy as np

# Default standing states in the SDK Action layer, also available to desktop users.
STATES = {"Applause": "stand_clap_loop", "WaveHands": "stand_wave", "Dance": "dance_loop"}
FORWARD_GAITS = ("Walk", "Run", "WalkL", "WalkR", "RunL", "RunR")
ARCHER_GAITS = ("AimRunTL", "AimRunTR", "AimWalkBC", "AimRunBC")
GAITS = FORWARD_GAITS + ARCHER_GAITS
CHANNELS = {"location": (0, 0, 0), "rotation_quaternion": (1, 0, 0, 0), "scale": (1, 1, 1)}
PATH = re.compile(r'pose\.bones\["([^"]+)"\]\.(location|rotation_quaternion|scale)$')


# Airborne locomotion is separate from the EMO_Jump menu command.
AIR_PHASES = ("Jump", "JumpF", "JumpDashF", "Fall", "FallF", "FallDashF")
LANDING = "LandingToWait"


def gait_sources(family):
    # The game uses the common C000 locomotion set for male characters.
    prefix = "AS_F000_" if family == "F" else "AS_C000_"
    return {key: prefix + (f"BLS_LOC_{key}_B" if key in ARCHER_GAITS else f"FFF_LOC_{key}_N")
            for key in GAITS}


def gait_actions(family, available):
    result = {}
    common = gait_sources("C")
    for key, source in gait_sources(family).items():
        # Also accept older/custom male rigs with dedicated M000 clips.
        preferred = source.replace("AS_C000_", "AS_M000_") if family == "M" else source
        for name in (preferred, source, common[key]):
            if name in available:
                result[key] = available[name]
                break
    return result


def jump_sources(family):
    # The common C000 set supplies the standard rig. F000 has its own overrides.
    prefix = "AS_F000_FFF_" if family == "F" else "AS_C000_FFF_"
    return {**{phase: prefix + "AIR_" + phase + "_N" for phase in AIR_PHASES},
            LANDING: prefix + "LOC_" + LANDING + "_N"}


def jump_actions(family, available):
    """Only install a usable set. A missing fast variant can use the slower one."""
    sources = jump_sources(family)
    common = jump_sources("C")
    result = {}
    for phase, preferred in sources.items():
        for name in (preferred, common[phase]):
            if name in available:
                result[phase] = available[name]
                break
    return result if {"Jump", "Fall", LANDING} <= result.keys() else {}


def read_library(controls, human_names, selected=None, *, arrays=False):
    import bpy
    linear = bpy.types.Keyframe.bl_rna.properties["interpolation"].enum_items["LINEAR"].value
    wanted = {b.name for b in controls.data.bones if b.name in human_names}
    for name in list(wanted):
        wanted.update(b.name for b in controls.data.bones[name].parent_recursive)
    result = {}
    actions = selected
    if actions is None:
        gender = json.loads(bpy.context.scene.get("bp_appearance", "{}")).get("gender")
        family = {0: "M", 1: "F"}.get(gender)
        actions = {key: bpy.data.actions.get("AS_C000_FFF_EMO_" + key) for key in STATES}
        if family:
            available = {a.name: a for a in bpy.data.actions if a.layers and a.frame_end > a.frame_start}
            actions.update(gait_actions(family, available))
            actions.update(jump_actions(family, available))
    for key, action in actions.items():
        if not action or not action.layers:
            continue
        tracks = {}
        for bag in action.layers[0].strips[0].channelbags:
            for curve in bag.fcurves:
                match = PATH.fullmatch(curve.data_path)
                if not match or match[1] not in wanted:
                    continue
                values = np.empty((len(curve.keyframe_points),2),np.float32)
                curve.keyframe_points.foreach_get("co",values.ravel())
                if not len(values):
                    continue
                interpolation = np.empty(len(values), np.int32)
                curve.keyframe_points.foreach_get("interpolation", interpolation)
                if np.any(interpolation != linear):
                    frames = np.linspace(action.frame_start, action.frame_end,
                                         math.ceil(action.frame_end-action.frame_start)+1)
                    values = np.column_stack((frames,[curve.evaluate(t) for t in frames]))
                tracks.setdefault(match[1],{}).setdefault(match[2],{})[str(curve.array_index)] = values if arrays else values.tolist()
        if tracks:
            result[key] = dict(source=action.name, start=action.frame_start, end=action.frame_end, tracks=tracks)
    scene = bpy.context.scene
    rest = {}
    for name in sorted(wanted):
        b = controls.data.bones[name]
        local = b.parent.matrix_local.inverted() @ b.matrix_local if b.parent else b.matrix_local
        rest[name] = np.array(local).tolist()
    return dict(rest=rest, clips=result, fps=scene.render.fps/scene.render.fps_base)


def sample(tracks, frames):
    result = {}
    for bone, props in tracks.items():
        result[bone] = {}
        for prop, curves in props.items():
            values = np.tile(np.array(CHANNELS[prop],dtype=float),(len(frames),1))
            for axis, curve in curves.items():
                times, data = np.array(curve).T
                values[:,int(axis)] = np.interp(frames,times,data)
            result[bone][prop] = values
    return result


def fold_palms(sampled, rest, bones):
    """Mecanim drops the palm helper between the human wrist and knuckles."""
    from mathutils import Quaternion

    for side in ("L", "R"):
        wrist, palm = side + "_Wrist_J", side + "_Hand_J"
        rotations = sampled.get(palm, {}).get("rotation_quaternion")
        if rotations is None or wrist not in rest or bones[palm].parent != bones[wrist]:
            continue
        # Only a co-located pivot can be collapsed without translating the fingers.
        bind = rest[palm]
        if bind.translation.length > 1e-5:
            continue
        basis = bind.to_quaternion()
        inverse = basis.inverted()
        channels = sampled.setdefault(wrist, {})
        previous = channels.get("rotation_quaternion")
        out = np.empty_like(rotations)
        for i, row in enumerate(rotations):
            q = Quaternion(previous[i]).normalized() if previous is not None else Quaternion()
            out[i] = q @ basis @ Quaternion(row).normalized() @ inverse
        channels["rotation_quaternion"] = out
        del sampled[palm]["rotation_quaternion"]


def fold_finger_helpers(sampled, rest, bones):
    """Preserve finger orientations when Mecanim discards metacarpal rotation."""
    from mathutils import Quaternion

    for side in ("L", "R"):
        # These pivots branch off one another. Propagate down the actual
        # hierarchy before clearing each track, keeping knuckles at bind offsets.
        for part in ("FingerBase", "Middle", "Ring", "Pinky"):
            name = f"{side}_{part}_J"
            rotations = sampled.get(name, {}).get("rotation_quaternion")
            if rotations is None or name not in rest:
                continue
            children = [child.name for child in bones[name].children if child.name in rest]
            if not children:
                continue
            for child in children:
                basis = rest[child].to_quaternion()
                inverse = basis.inverted()
                channels = sampled.setdefault(child, {})
                previous = channels.get("rotation_quaternion")
                out = np.empty_like(rotations)
                for i, row in enumerate(rotations):
                    q = inverse @ Quaternion(row).normalized() @ basis
                    out[i] = q @ Quaternion(previous[i]).normalized() if previous is not None else q
                channels["rotation_quaternion"] = out
            del sampled[name]["rotation_quaternion"]


def fit_growth_palms(sampled, rest, bones, count):
    """Keep the two facing palms on their own sides during Growth's closing beat."""
    from mathutils import Matrix, Quaternion, Vector
    from bp_actions.hand_contact import arm_turns

    sides = ("L", "R")
    chains = [[side + "_" + part + "_J" for part in ("Arm", "ForeArm", "Wrist")] for side in sides]
    digits = [[f"{side}_{digit}{i}_J" for digit in ("Thumb", "Index", "Middle", "Ring", "Pinky")
               for i in (1, 2, 3)] for side in sides]
    if any(n not in rest for group in chains + digits for n in group):
        return
    for arm, fore, wrist in chains:
        if bones[fore].parent != bones[arm] or bones[wrist].parent != bones[fore]:
            return
    frames = {}
    shifts = np.zeros(count + 2)
    for i in range(count):
        matrices = {}

        def world(n):
            if n not in matrices:
                channels = sampled.get(n, {})
                loc, q, scale = (channels[k][i] if k in channels else d for k, d in CHANNELS.items())
                m = rest[n] @ Matrix.LocRotScale(Vector(loc), Quaternion(q).normalized(), Vector(scale))
                parent = bones[n].parent
                matrices[n] = world(parent.name) @ m if parent else m
            return matrices[n]

        joints = [[world(n).translation for n in chain] for chain in chains]
        axis = (joints[0][0] - joints[1][0]).normalized()
        wrists = [row[2] for row in joints]
        size = sum((world(row[6]).translation - w).length for row, w in zip(digits, wrists)) / 2
        if size < 1e-6 or (wrists[0] - wrists[1]).length > 3 * size:
            continue
        # Use the actual pose and hand size. Distal joints need clearance for
        # tips, and the wrist carries more flesh than the phalanges.
        def extent(side):
            sign = 1 if side == 0 else -1
            points = [wrists[side]] + [world(n).translation for n in digits[side]]
            return min(sign * axis.dot(p) - size * radius for p, radius in
                       zip(points, [0.32] + [0.22, 0.18, 0.19] * 5))

        frames[i] = (matrices, joints, axis, size)
        shifts[i+1] = max(0., -(extent(0) + extent(1)) / 2)

    for i, (matrices, joints, axis, size) in frames.items():
        # Unity interpolates between baked keys. Reserve a little extra room
        # on rapid approach/release, without holding the hands apart at rest.
        before, shift, after = shifts[i:i+3]
        travel = max(abs(shift - before), abs(shift - after))
        shift += min(0.11 * size, 0.20 * travel)
        if shift <= 0:
            continue
        for side, (chain, points) in enumerate(zip(chains, joints)):
            goal = points[2] + axis * (shift if side == 0 else -shift)
            first, second = arm_turns(*(np.asarray(p) for p in (*points, goal)))
            upper, lower = [Quaternion(np.roll(q, 1)) for q in (first, second)]
            # Counter-rotate the wrist to preserve the authored palm orientation.
            parent_world = matrices[bones[chain[0]].parent.name].to_quaternion()
            for n, turn in zip(chain, (upper, lower @ upper, Quaternion())):
                target = turn @ matrices[n].to_quaternion()
                local = rest[n].to_quaternion().inverted() @ parent_world.inverted() @ target
                channels = sampled.setdefault(n, {})
                if "rotation_quaternion" not in channels:
                    channels["rotation_quaternion"] = np.tile(np.array(CHANNELS["rotation_quaternion"], float), (count, 1))
                channels["rotation_quaternion"][i] = local.normalized()
                parent_world = target


def attach_action(rig, action, slot, strip_name, frame):
    track = rig.animation_data_create().nla_tracks.new()
    track.name = action.name
    strip = track.strips.new(strip_name, max(frame+10,10), action)
    strip.name = strip_name
    strip.action_slot = slot
    strip.extrapolation = 'NOTHING'
    return strip


def install(body, rig, rename, stage, command_actions=None, extra_clips=None, command_recipe=None):
    import bpy
    from mathutils import Matrix, Quaternion, Vector
    scene = bpy.context.scene
    controls = bpy.data.objects[body["bp_pose_controls"]]
    portable = Path(__file__).with_name("NativeEmotes.json")
    commands = command_actions is not None or command_recipe is not None
    if command_recipe is not None:
        recipe = command_recipe
    elif command_actions is not None:
        recipe = read_library(controls, rename, command_actions)
        recipe["clips"].update(extra_clips or {})
    elif portable.exists():
        recipe = json.loads(portable.read_text(encoding="utf-8"))
        with Path(bpy.data.filepath).open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest() != recipe["modelDigest"]:
                raise ValueError("动作库与角色文件不匹配")
    else:
        recipe = read_library(controls,rename)
    if not recipe["clips"]:
        return False
    rest = {}
    for name, matrix in recipe["rest"].items():
        b = controls.data.bones.get(name)
        if not b or rename.get(name,name) not in rig.data.bones:
            raise ValueError("动作所需骨骼缺失：" + name)
        local = b.parent.matrix_local.inverted() @ b.matrix_local if b.parent else b.matrix_local
        if not np.allclose(matrix,local,atol=1e-5,rtol=0):
            raise ValueError("动作库与角色初始姿势不匹配：" + name)
        rest[name] = Matrix(matrix)
    clips = []
    for key, record in recipe["clips"].items():
        length = record["end"] - record["start"]
        if length <= 0:
            raise ValueError("Empty emote: " + key)
        fps = scene.render.fps/scene.render.fps_base
        seconds = length/recipe["fps"]
        steps = max(1,math.ceil(seconds*fps-1e-5))
        frames = np.linspace(record["start"],record["end"],steps+1)
        sampled = sample(record["tracks"],frames)
        fold_palms(sampled, rest, controls.data.bones)
        if record["source"].endswith("_QST_EMO_Growth"):
            fit_growth_palms(sampled, rest, controls.data.bones, steps + 1)
        fold_finger_helpers(sampled, rest, controls.data.bones)
        airborne = key in AIR_PHASES or key == LANDING
        if key in GAITS or airborne:
            # VRChat drives displacement. Keep pelvis motion relative to the root.
            root_location = sampled.get("Root_J", {}).get("location")
            if root_location is not None:
                root_location[:] = root_location[0]
        action = bpy.data.actions.new("BP_Game_"+key)
        slot = action.slots.new('OBJECT',rig.name)
        curves = action.layers.new("Game").strips.new(type='KEYFRAME').channelbags.new(slot).fcurves
        for name, src_rest in rest.items():
            target = rig.data.bones[rename.get(name,name)]
            parent = controls.data.bones[name].parent
            if (target.parent.name if target.parent else None) != (rename.get(parent.name,parent.name) if parent else None):
                raise ValueError("动作骨骼父级不匹配：" + name)
            target_rest = target.parent.matrix_local.inverted() @ target.matrix_local if target.parent else target.matrix_local
            correction = target_rest.inverted() @ src_rest
            channels = sampled.get(name,{})
            if not channels and np.allclose(correction, np.eye(4),atol=1e-6):
                continue
            pose = rig.pose.bones[target.name]
            pose.rotation_mode = "QUATERNION"
            rows = {k:[] for k in CHANNELS}
            for i in range(steps+1):
                loc, rot, scale = [channels[k][i] if k in channels else default for k,default in CHANNELS.items()]
                q = Quaternion(rot); q.normalize()
                basis = correction @ Matrix.LocRotScale(Vector(loc),q,Vector(scale))
                loc, rot, scale = basis.decompose()
                if i and rot.dot(previous)<0:
                    rot.negate()
                previous = rot
                for k,v in zip(rows,(loc,rot,scale)):
                    rows[k].append(tuple(v))
            for prop, values in rows.items():
                values = np.array(values)
                for axis, column in enumerate(values.T):
                    if np.allclose(column,CHANNELS[prop][axis],atol=1e-7,rtol=0):
                        continue
                    static = np.ptp(column) < 1e-7
                    times = [1,1+steps] if static else np.arange(1,steps+2)
                    data = [column[0],column[-1]] if static else column
                    f = curves.new(pose.path_from_id(prop),index=axis)
                    f.keyframe_points.add(len(times))
                    f.keyframe_points.foreach_set("co",np.column_stack((times,data)).astype(np.float32).ravel())
                    f.keyframe_points.foreach_set("interpolation",np.ones(len(times),np.int32))
                    f.update()
        # Keep the scene at neutral while exporting the bind mesh. Blender's FBX
        # exporter isolates each NLA strip into its own take starting at time zero.
        action.use_frame_range = True
        action.frame_end = steps+1
        action.frame_start = 1
        strip = attach_action(rig, action, slot, key if commands else action.name, scene.frame_current)
        if commands:
            action["bp_command_take"] = key
            clips.append(key)
            continue
        # Compare the imported clip against joints evaluated on the source rig.
        reference = []
        bends = []
        fingers = [[controls.data.bones[f"{side}_{finger}{segment}_J"] for segment in (1, 2, 3)]
                   for side in ("L", "R") for finger in ("Thumb", "Index", "Middle", "Ring", "Pinky")]
        for i in range(steps+1):
            matrices = {}

            def world(joint):
                if joint.name not in matrices:
                    channels = sampled.get(joint.name, {})
                    loc, rot, scale = [channels[k][i] if k in channels else default for k, default in CHANNELS.items()]
                    q = Quaternion(rot)
                    q.normalize()
                    parent = world(joint.parent) if joint.parent else controls.matrix_world
                    matrices[joint.name] = parent @ rest[joint.name] @ Matrix.LocRotScale(Vector(loc), q, Vector(scale))
                return matrices[joint.name]

            left, right = (world(fingers[n][0]).translation for n in (1, 6))
            reference.append((left-right).length*1000)
            for chain in fingers:
                a, b, c = [world(joint).translation for joint in chain]
                bends.append(math.degrees((b-a).angle(c-b)))
        clips.append(dict(referenceIndexGapMm=reference, referenceFingerBendDegrees=bends,
                          take=strip.name, state=STATES.get(key, ""), gait=key if key in GAITS else "", source=record["source"],
                          jump=key if airborne else "", seconds=seconds, frames=steps+1,
                          loop=key in GAITS or key in ("Applause", "Dance", "Fall", "FallF", "FallDashF")))
    if commands:
        return clips
    (stage/"Emotes.json").write_text(json.dumps({"clips":clips}),encoding="utf-8")
    return bool(clips)

if __name__ == "__main__":
    # Blender --background <Studio action library.blend> --python emotes.py -- <target.blend> <recipe.json>
    import bpy
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from vrc.export import human_names
    model, destination = map(Path,sys.argv[sys.argv.index("--")+1:])
    body = bpy.data.objects["Character"]
    recipe = read_library(bpy.data.objects[body["bp_pose_controls"]],human_names())
    if not recipe["clips"]:
        raise ValueError("源文件没有可用的站姿动作")
    with model.open("rb") as stream:
        recipe["modelDigest"] = hashlib.file_digest(stream,"sha256").hexdigest()
    destination.write_text(json.dumps(recipe,separators=(",",":")),encoding="utf-8")
