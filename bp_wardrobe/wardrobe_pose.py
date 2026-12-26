"""Photo poses. Index package names, then sample only the requested local take."""
import json
import math
import re
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np

from vrc.emotes import gait_sources

ROOT = Path(__file__).resolve().parents[1]
FACE_NAMES = {
    "Laugh": ("大笑", "笑い"),
    "Happy": ("欢喜", "喜び"),
    "Smile": ("微笑", "微笑み"),
    "Tease": ("调皮", "からかい"),
    "Anger": ("生气", "怒り"),
    "Sad": ("难过", "悲しみ"),
    "Surprised": ("惊讶", "驚き"),
    "Serious": ("认真", "真剣"),
    "Doubt": ("疑惑", "疑問"),
    "Fear": ("害怕", "恐れ"),
    "Rushed": ("慌张", "焦り"),
    "Hate": ("嫌弃", "嫌悪"),
    "Flattering": ("讨好", "お世辞"),
    "Hopeless": ("绝望", "絶望"),
    "Endure": ("忍耐", "我慢"),
    "Pinched": ("为难", "困惑"),
    "Hustle": ("振奋", "奮起"),
    "Attack": ("进攻", "攻撃"),
    "Plot": ("坏笑", "企み"),
}


# The creation screen previews the teeth with a wide open mouth. Keep
# this override independent from the command's authored eyes and brows.
MOUTH_NAMES = {
    "M_shout_03": ("张嘴 · 露齿", "開口・歯を見せる", "Open · teeth"),
    "M_def": ("闭嘴", "閉じる", "Closed"),
    "M_smile_01": ("微笑", "微笑み", "Smile"),
    "M_smile_05": ("露齿笑", "歯を見せて笑う", "Grin"),
    "M_laugh_02": ("开口笑", "笑い", "Laugh"),
    "M_open_03": ("张嘴", "開口", "Open"),
    "M_shout_05": ("喊叫", "叫ぶ", "Shout"),
}


def with_mouth(values, mouth):
    if not mouth:
        return values
    if mouth not in MOUTH_NAMES:
        raise ValueError("未知的嘴型")
    return [w for w in values if not w["shape"].startswith("M_")] + [{"shape": mouth, "value": 100.}]


def mouth_override(weights, face, mouth):
    if not mouth:
        return face
    key = face + "/" + mouth
    weights[key] = with_mouth(weights.get(face, ()), mouth)
    return key


def command_table(name):
    return json.loads((ROOT / "vrc" / (name + ".json")).read_text(encoding="utf8"))


def expressions(language):
    weights = {}
    for clip in command_table("commands")["clips"]:
        for event in clip["events"]:
            weights.setdefault(event["kind"], event["weights"])
    labels = {k: (*names, k)[language] for k, names in FACE_NAMES.items() if k in weights}
    return labels, weights


def motion_names(lines, family):
    pattern = re.compile(rf"/Game/Animations/Player/(?:C|{family})000/(AS_[C{family}]\d{{3}}_\w+)\.uasset", re.I)
    return {m[1]: path[:-7] for line in lines
            if (m := pattern.fullmatch(path := line.strip().replace("\\", "/")))}


def motion_menu(names, gender, language):
    from bp_actions.commands import select_commands
    from bp_actions.stance import idle_sources
    family = "F" if gender == 1 else "M"
    commands, _ = select_commands(command_table("commands"), names, gender,
                                  command_table("extra_commands"), allow_empty=True)
    result = {}
    for i, name in enumerate(idle_sources(family)):
        if name in names:
            result[name] = ("站立", "立ち姿", "Idle")[language] + f" {i+1}"
    for key, name in gait_sources(family).items():
        if name in names:
            result[name] = key
    phases = (("main", ""), ("start", ("起手", "開始", "Start")[language]),
              ("end", ("收尾", "終了", "End")[language]))
    for cmd in commands["commands"]:
        for phase, suffix in phases:
            name = cmd.get(phase)
            if name:
                title = cmd["label"] if language == 0 else name.split("_EMO_")[-1]
                result.setdefault(name, (title + " " + suffix).strip())
    return result


def motion_index(gender, language):
    import character
    from bp_assets.paths import run_umodel
    exe, cache, pak, key = character.resource_tools()
    family = "F" if gender == 1 else "M"
    index = cache / ("wardrobe-motions-" + family + ".json")
    if index.is_file():
        try:
            # Revalidate cached names as package identifiers before using them.
            paths = json.loads(index.read_text(encoding="utf8"))
            names = motion_names([p + ".uasset" for p in paths], family)
            if names and (menu := motion_menu(names, gender, language)):
                return menu, names
        except (OSError, ValueError, TypeError):
            pass
    args = [str(exe), "-game=ue4.27", "-path="+str(pak), "-list"]
    if key:
        args.append("-aes="+key)
    with tempfile.TemporaryDirectory(prefix="bp-index-") as tmp, tempfile.TemporaryFile() as out:
        patterns = [f"AS_{f}000_*_{kind}_*" for f in ("C", family) for kind in ("EMO", "LOC")]
        run_umodel(args + ["-pkg="+p for p in patterns[1:]] + patterns[:1], Path(tmp), stdout=out)
        out.seek(0)
        names = motion_names((line.decode("utf8", "replace") for line in out), family)
    menu = motion_menu(names, gender, language)
    if menu:
        index.write_text(json.dumps(list(names.values())), encoding="utf8")
    return menu, names


@lru_cache(maxsize=3)
def load_take(package):
    """Only raw tracks are reusable across outfit rebuilds. Never cache Blender objects here."""
    import character
    from bp_actions.character_actions import motion_tools
    from bp_actions.game_motion import facial_events, read_psa, sequence_settings
    from bp_assets.part_presets import extract
    exe, cache, pak, _ = character.resource_tools()
    run, skeletons = motion_tools(exe, cache, pak, {"skipped": {}})
    folder = cache / "room-takes"
    folder.mkdir(exist_ok=True)
    asset = extract([package], folder, exe, pak).get(package)
    if not asset:
        raise ValueError(f"缺少动作 {package}")
    skeleton, duration, speed = sequence_settings(asset)
    policies = skeletons(skeleton)[1] if skeleton else {}
    with tempfile.TemporaryDirectory(prefix="bp-take-") as tmp:
        run("-export", Path(tmp), [package])
        for path in Path(tmp).rglob("*.psa"):
            for name, count, rate, tracks in read_psa(path):
                if name.casefold() == Path(package).name.casefold():
                    if not speed or count < 1:
                        raise ValueError("动作时长无效")
                    fps = (count-1)/duration if duration > 0 and count > 1 else rate or 60.
                    return count, tracks, speed, policies, fps, facial_events(asset)
    raise ValueError(f"无法读取动作 {package}")


# Match the same locomotion clips as the menu. Dedicated M000 clips in
# older rigs use the names of their C000 counterparts.
_PHOTO_GAITS = frozenset(name for family in ("F", "C") for name in gait_sources(family).values())


def is_photo_gait(package):
    name = Path(package).name.replace("AS_M000_", "AS_C000_", 1)
    return name in _PHOTO_GAITS


def photo_tracks(package, tracks):
    """Lock travel in fitting-room walks and runs only. Source tracks are cached and Y-up."""
    if not is_photo_gait(package):
        return tracks
    xyz, rotation = tracks.get("Root_J", (None, None))
    if xyz is None:
        return tracks
    stationary = xyz.copy()
    stationary[:, (0, 2)] = xyz[0, (0, 2)]
    return {**tracks, "Root_J": (stationary, rotation)}


def sample_frame(count, percent, speed):
    if not 0 <= percent <= 100 or count < 1:
        raise ValueError("动作进度无效")
    frame = round((count - 1) * percent / 100)
    return count - 1 - frame if speed < 0 else frame


AIM_LIMITS = (65, 40, 35, 15, 10)
CENTER = (0.,) * 5


def aim_values(values):
    values = tuple(map(float, values))
    if len(values) != len(AIM_LIMITS) or any(not -limit <= v <= limit for v, limit in zip(values, AIM_LIMITS)):
        raise ValueError("头部或视线角度超出范围")
    return values


class PhotoPose:
    def __init__(self):
        self.frame = None
        self.controls = None
        self.targets = self.face = None
        self.state = ("", "", "")
        self.index = 0
        self.count = self.source_count = 1
        self.rate = 60.
        self.action = None
        self.faces = {}
        self.current = {}
        self.events = []
        self.aim = CENTER
        self.look_targets = []

    def set_aim(self, body, values):
        """Layer local rotations after authored keys, including during frame_set."""
        values = aim_values(values)
        if self.aim == values:
            return False
        import bpy
        from mathutils import Quaternion
        from bp_character.assemble import add_pose_controls, head_rig

        if not self.look_targets:
            if self.controls is None:
                self.controls = add_pose_controls(body)
            scene = bpy.context.scene
            face = next((o for o in scene.objects if o.type == 'ARMATURE'
                         and o.get('bp_slot') == 'face_surface'), None)
            for rig, name in ((head_rig(scene), "Head_J"), (face, "eye_L"), (face, "eye_R")):
                # Other parts may have unweighted duplicates of the eye chain.
                source = rig.pose.bones.get(name) if rig else None
                if not source:
                    continue
                link = next((c for c in source.constraints if c.type == "COPY_TRANSFORMS"
                             and c.target == self.controls), None)
                if link is None:
                    continue
                bone = self.controls.pose.bones[link.subtarget]
                target = bpy.data.objects.new("Room " + name, None)
                target.rotation_mode = "QUATERNION"
                target.hide_render = True
                scene.collection.objects.link(target)
                rotation = bone.constraints.new("COPY_ROTATION")
                rotation.owner_space = 'LOCAL'
                rotation.target_space = 'WORLD'
                rotation.mix_mode = 'AFTER'
                rotation.target = target
                self.look_targets.append((name, target, bone.bone.matrix_local.to_quaternion()))
        yaw, pitch, roll, horizontal, vertical = map(math.radians, values)
        def offset(x, y, tilt=0.):
            return (Quaternion((0, 0, 1), x) @ Quaternion((1, 0, 0), -y)
                    @ Quaternion((0, -1, 0), tilt))
        head, eyes = offset(yaw, pitch, roll), offset(horizontal, vertical)
        for name, target, basis in self.look_targets:
            target.rotation_quaternion = basis.inverted() @ (head if name == "Head_J" else eyes) @ basis
        self.aim = values
        bpy.context.view_layer.update()
        return True

    def bind(self, parts, packages, nodes, adjustments, neutral, appearance):
        self.parts, self.packages = parts, packages
        self.face_args = (nodes, appearance, adjustments, neutral)

    def expression(self, weights):
        import bpy
        import character
        from copy import deepcopy
        from bp_actions.character_actions import POSE_FIELDS, target_bones, pose_channels
        from bp_character.face_shape import apply_poses, pose_asset, read_poses
        from bp_character.eyelid_fit import orbital_layers
        nodes, appearance, adjustments, neutral = self.face_args
        if not nodes:
            raise ValueError("缺少角色脸部骨架")
        if self.face is None:
            exe, cache, pak, _ = character.resource_tools()
            rig = next(r for r in bpy.context.scene.objects if r.type == "ARMATURE" and r.get("bp_slot") == "face_surface")
            rest = deepcopy(nodes)
            apply_poses(rest, appearance, adjustments, neutral)
            self.face = target_bones(rig, self.controls, rest)
            self.library = {}
            for slot, field in POSE_FIELDS.items():
                asset = pose_asset(self.packages.get(slot), cache, exe, pak, field)
                if asset:
                    for label, track in read_poses(asset).items():
                        self.library[label] = slot, track
        weighted = []
        for weight in weights:
            if weight["shape"].startswith("M_") and weight["shape"] not in self.library:
                raise ValueError("当前角色没有这个嘴型 " + weight["shape"])
            if weight["shape"] in self.library:
                slot, track = self.library[weight["shape"]]
                branch = next(orbital_layers(nodes, {slot: track}))
                weighted.append((slot, branch, weight["value"] / 100))
        if not weighted:
            raise ValueError("当前脸型没有对应的表情数据")
        return pose_channels(*self.face_args, self.face, weighted)

    def face_pose(self, weights):
        from bp_actions.commands import facial_anchor
        key = tuple((v["shape"], v["value"]) for v in weights)
        if key not in self.faces:
            self.faces[key] = {(bone.name, prop): value[0] for bone, prop, value in self.expression(weights)
                               if not facial_anchor(bone.name)}
        return self.faces[key]

    def set_body(self, package, weights):
        import bpy
        from bp_actions.character_actions import body_targets, skeletal_channels, write_action
        from bp_garments.kimono_sleeves import bake
        from bp_assets.player_parts import SECONDARY_BONE_SLOTS
        from mathutils import Matrix

        if self.action:
            self.controls.animation_data_clear()
            bpy.data.actions.remove(self.action)
            self.action = None
        for bone in self.controls.pose.bones:
            bone.matrix_basis = Matrix.Identity(4)
        self.current = {}
        self.events = []
        if not package:
            return
        if self.targets is None:
            self.targets, _ = body_targets(self.controls, self.parts)
        count, tracks, speed, policies, fps, raw = load_take(package)
        self.rate = fps * abs(speed)
        if not math.isfinite(self.rate) or self.rate <= 0:
            raise ValueError("动作帧率无效")
        tracks = photo_tracks(package, tracks)
        channels = skeletal_channels(package, tracks, self.targets, policies, {"unmapped_tracks": {}})
        if not channels:
            raise ValueError("动作骨架与角色不匹配")
        if speed < 0:
            channels = [(b, k, v[::-1]) for b, k, v in channels]
        self.source_count = count
        self.events = face_events(Path(package).name, raw, weights, (count-1)/fps, speed)
        if is_photo_gait(package) and count >= 5:
            channels = gait_cycle(channels)
            self.count = self.source_count = count - 1
        else:
            channels, self.count = close_loop(channels, count, self.rate)
        times = np.arange(1, len(channels[0][2])+1)
        self.action = write_action(self.controls, "Room", package, channels, times, {"actions": []})
        scene = bpy.context.scene
        for source in scene.objects:
            if source.type == "ARMATURE" and source.get("bp_slot") in SECONDARY_BONE_SLOTS:
                bake(self.action, self.controls, source, self.rate, cyclic=True)
        data = self.controls.animation_data_create()
        data.action = self.action
        data.action_slot = self.action.slots[0]

    def configure(self, body, state, weights, frame):
        package, face, mouth = state
        if not package and face == "@motion":
            face = ""
            state = package, face, mouth
        if state != self.state:
            if self.controls is None:
                from bp_character.assemble import add_pose_controls
                self.controls = add_pose_controls(body)
            if package != self.state[0]:
                self.set_body(package, weights)
            if not package:
                # A manual facial preset has no authored clock.
                self.count = self.source_count = 120 if face else 1
                self.rate = 60.

            def resolve(values):
                values = with_mouth(values, mouth)
                return self.face_pose(values) if values else {}

            self.neutral = resolve([])
            self.base = resolve(weights.get(face, []))
            self.timeline = [(start, end, resolve(values)) for start, end, values in self.events
                             if face == "@motion"]
            self.state = state
            self.index = -1
        return self.seek(frame)

    def face_at(self, frame):
        if self.timeline:
            time = frame/self.rate
            return next((value for start, end, value in reversed(self.timeline)
                         if start <= time < end), self.base)
        return self.base

    def image_key(self, frame):
        # A standalone expression holds its peak, eases out and retraces
        # the same poses on return. Authored motion always uses real frames.
        if self.action or self.count == 1:
            return frame
        phase = min(frame, self.count-frame)/self.count
        return smooth((.46-phase)/.29)

    def seek(self, frame):
        frame = max(0, min(self.count-1, frame))
        if frame == self.index:
            return False
        import bpy
        if self.action:
            bpy.context.scene.frame_set(frame+1)
        pose = self.face_at(frame)
        if not self.action and self.count > 1:
            pose = blend_faces(self.neutral, self.base, self.image_key(frame))
        elif self.timeline:
            # Smooth short event changes, including clips ending on a different face.
            fade = max(1, round(.075*self.rate))
            if frame >= self.source_count:
                t = (frame-self.source_count+1)/(self.count-self.source_count+1)
                pose = blend_faces(self.face_at(self.source_count-1), self.face_at(0), smooth(t))
            else:
                for offset in range(1, fade+1):
                    old = self.face_at((frame-offset) % self.source_count)
                    if old is not pose:
                        if offset > frame and self.count > self.source_count:
                            break
                        pose = blend_faces(old, pose, smooth(offset/(fade+1)))
                        break
        if self.current is not pose:
            for name, prop in self.current.keys() | pose.keys():
                setattr(self.controls.pose.bones[name], prop, pose.get((name, prop), DEFAULTS[prop]))
            self.current = pose
            bpy.context.view_layer.update()
        elif not self.action:
            bpy.context.view_layer.update()
        self.index = frame
        return True

    def apply(self, body, state, weights):
        """Compatibility for single stills requested by percentage."""
        package, face, percent = state
        count = load_take(package)[0] if package else 1
        self.configure(body, (package, face, ""), weights, sample_frame(count, percent, 1))


DEFAULTS = {"rotation_quaternion": (1., 0., 0., 0.), "location": (0., 0., 0.), "scale": (1., 1., 1.)}


def smooth(t):
    t = min(max(t, 0.), 1.)
    return t*t*(3-2*t)


def blend_faces(a, b, t):
    if t <= 0 or t >= 1:
        return a if t <= 0 else b
    result = {}
    for key in a.keys() | b.keys():
        default = DEFAULTS[key[1]]
        x, y = np.asarray(a.get(key, default)), np.asarray(b.get(key, default))
        if len(default) == 4 and x @ y < 0:
            y = -y
        v = x*(1-t) + y*t
        result[key] = v/np.linalg.norm(v) if len(default) == 4 else v
    return result


@lru_cache(maxsize=1)
def clip_events():
    return {clip["name"].casefold(): clip for table in ("extra_commands", "commands")
            for clip in command_table(table)["clips"] if clip["events"]}


def face_events(name, raw, weights, duration, speed):
    # Some takes store SetFacial on the montage only. Use the exact take,
    # including Start/End and character family, never a label match.
    clip = clip_events().get(name.casefold())
    if clip:
        scale = duration/clip["seconds"]
        events = [(e["start"]*scale, e["end"]*scale, e["weights"]) for e in clip["events"]]
    else:
        events = [(start, start+length, weights[kind]) for kind, start, length in raw if kind in weights]
    if speed < 0:
        events = [(duration-end, duration-start, v) for start, end, v in events]
    return sorted(((start/abs(speed), end/abs(speed), v) for start, end, v in events),
                  key=lambda e: e[0])


def gait_cycle(channels):
    """Fit one periodic boundary pose without inserting a return step."""
    result = []
    for bone, prop, samples in channels:
        # The first and last keys represent the same instant. Reconstruct
        # that instant from the two neighbouring strides on either side.
        around = samples[[-3, -2, 1, 2]]
        rotation = prop == "rotation_quaternion"
        if rotation:
            around[around @ around[1] < 0] *= -1
        mid = (9 * (around[1] + around[2]) - around[0] - around[3]) / 16
        if rotation:
            mid /= np.linalg.norm(mid)
        values = samples.copy()
        values[0] = -mid if rotation and mid @ samples[1] < 0 else mid
        # Keep the duplicate endpoint for the secondary bone solver only.
        values[-1] = mid
        result.append((bone, prop, values))
    return result


def close_loop(channels, count, rate):
    """Keep every source sample. Append a short return only for open clips.
    Include a final closure key for the physics solver, never play it twice.
    """
    if count <= 1:
        return channels, count
    distance = 0.
    for _, prop, v in channels:
        if prop == "rotation_quaternion":
            step = min(np.linalg.norm(v[-1]-v[0]), np.linalg.norm(v[-1]+v[0]))
        else:
            step = np.linalg.norm(v[-1]-v[0])*10
        distance = max(distance, step)
    if distance < 1e-4:
        return channels, count-1
    intervals = max(1, round(rate*min(.45, .8*distance)))
    u = np.linspace(0., 1., intervals+1)[1:, None]
    t = u*u*(3-2*u)
    result = []
    for bone, prop, v in channels:
        a, b = v[-1], v[0]
        if prop == "rotation_quaternion" and a @ b < 0:
            b = -b
        bridge = (1-t)*a + t*b
        if prop == "rotation_quaternion":
            bridge /= np.linalg.norm(bridge, axis=1, keepdims=True)
        result.append((bone, prop, np.concatenate((v, bridge))))
    return result, count+intervals-1
