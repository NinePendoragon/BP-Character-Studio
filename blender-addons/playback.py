"""Build an editable Blender action on demand from the VRChat command phases."""
from array import array
from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path
import re

import bpy

from .commands import facial_anchor, select_commands

BASE, EXTRA = json.loads(Path(__file__).with_name("catalog.json").read_text(encoding="utf-8"))
PHASES = ("start", "main", "end")
TITLES = ("起手", "主体", "收尾")
FACE_CLIP = re.compile(r"AS_CH_[FM]\d+_fa[ci]_\d+$", re.I)
PATH = re.compile(r'pose\.bones\["([^"]+)"\]\.(location|rotation_quaternion|scale)$')
NOTIFY = {e["kind"]: e["face"] for table in (BASE, EXTRA)
          for t in table["clips"] for e in t["events"]}
ORIGINAL = {t["name"]: t for table in (BASE, EXTRA) for t in table["clips"]}


def title(cmd):
    return f'#{cmd["id"]:03} ' + " · ".join(filter(None, (cmd["group"], cmd.get("section"), cmd["label"])))


@lru_cache(maxsize=4)
def _resolve(names, gender):
    catalog, skipped = select_commands(BASE, names, gender, EXTRA, allow_empty=True)
    return ({title(c): c for c in catalog["commands"]},
            {c["name"]: c for c in catalog["clips"]}, skipped)


def catalog(sex):
    names = tuple(a.name for a in bpy.data.actions if a.name.startswith("AS_") and
                  len(a.slots) == 1 and a.layers and a.slots[0].target_id_type == 'OBJECT')
    return _resolve(names, int(sex == "F"))


def matches(cmd, query):
    haystack = " ".join([title(cmd), cmd["source"]] + [cmd.get(k, "") for k in PHASES]).casefold()
    return all(s in haystack for s in query.casefold().split())


def curves(action):
    for layer in action.layers:
        for strip in layer.strips:
            bag = strip.channelbag(action.slots[0])
            if bag:
                yield from bag.fcurves


def new_action(r, name):
    a = bpy.data.actions.new(name)
    slot = a.slots.new('OBJECT', r.name)
    strip = a.layers.new("BP").strips.new(type='KEYFRAME')
    return a, strip.channelbags.new(slot).fcurves


def put(dst, key, values, interpolation):
    path, axis = key
    fc = dst.new(path, index=axis)
    n = len(values) // 2
    fc.keyframe_points.add(n)
    fc.keyframe_points.foreach_set("co", values)
    fc.keyframe_points.foreach_set("interpolation", [interpolation] * n)
    fc.update()


def neutral(key):
    path, axis = key
    return float(path.endswith(".scale") or (path.endswith(".rotation_quaternion") and axis == 0))


def face_curves(action, r):
    for fc in curves(action):
        m = PATH.fullmatch(fc.data_path)
        if m and not facial_anchor(m[1]) and m[1] in r.pose.bones:
            yield fc, m[1]


def static_face(a, r):
    return {(fc.data_path, fc.array_index): fc.evaluate(1) for fc, _ in face_curves(a, r)}


def face_samples(r, source, take, sex, cache, missing):
    """Use VRC's last active event at each boundary, in the clip's own time."""
    first, last = source.frame_range
    duration = last - first
    events = []
    if take and take["events"]:
        for e in take["events"]:
            pose = {}
            for w in e["weights"]:
                name = "Face · " + w["shape"]
                a = bpy.data.actions.get(name)
                if not a or not a.slots:
                    missing.add(w["shape"])
                    continue
                if name not in cache:
                    cache[name] = static_face(a, r)
                weight = w["value"] / 100
                for key, v in cache[name].items():
                    base = neutral(key)
                    pose[key] = pose.get(key, base) + weight * (v - base)
            scale = duration / take["seconds"]
            events.append((e["start"]*scale, e["end"]*scale, pose))
    elif source.pose_markers:
        # A shared male take can differ in timing from its female counterpart.
        # Read this action's exported markers and this model's native FAI pose.
        starts = {}
        for mark in sorted(source.pose_markers, key=lambda m: m.frame):
            if not mark.name.endswith(" End"):
                starts[mark.name] = mark.frame - first
                continue
            kind = mark.name[:-4]
            start = starts.pop(kind, None)
            ref = NOTIFY.get(kind.removeprefix("Creation"))
            if start is None or not ref:
                continue
            name = ref.replace("_F000_", f"_{sex}000_")
            a = bpy.data.actions.get(name)
            if a and a.slots:
                if name not in cache:
                    cache[name] = static_face(a, r)
                events.append((start, mark.frame - first, cache[name]))
            else:
                missing.add(name)
    times = sorted({0., duration} | {x for a,b,_ in events for x in (a,b) if 0 < x < duration})
    for t in times:
        sample = t if t < duration else max(0., t - 1e-5)
        yield t, next((v for a,b,v in reversed(events) if a <= sample < b), {})


def body_curves(source):
    result = {}
    for fc in curves(source):
        match = PATH.fullmatch(fc.data_path)
        if not match or not fc.keyframe_points:
            continue
        # Keep the body head track, never an imported face root translation.
        if match[1].startswith(("Head_J.", "Head_J__offset.")):
            continue
        values = array('f', [0.]) * (2*len(fc.keyframe_points))
        fc.keyframe_points.foreach_get("co", values)
        result[fc.data_path, fc.array_index] = values
    return result


def compose(r, cmd, takes, sex, repeats=1, *, sync=True):
    sources = []
    for phase, text in zip(PHASES, TITLES):
        if not cmd.get(phase):
            continue
        count = repeats if phase == "main" and cmd.get("loop") else 1
        a = bpy.data.actions.get(cmd[phase])
        if not a or not a.slots or a.frame_range[1] <= a.frame_range[0]:
            raise ValueError("缺少可播放片段 " + cmd[phase])
        sources.extend((a, text) for _ in range(count))

    # Read each clip once. Channels absent in a neighbour return to rest.
    clips = {a.name: body_curves(a) for a, _ in sources}
    keys = set().union(*(c.keys() for c in clips.values()))
    if not keys:
        raise ValueError("没有可用的身体轨道")
    faces, cache, missing, offsets = {}, {}, set(), []
    start = 1.
    for a, phase in sources:
        first, last = a.frame_range
        offsets.append((a, phase, start, first, last))
        if sync:
            take = takes.get(a.name, ORIGINAL.get(a.name))
            for t, sample in face_samples(r, a, take, sex, cache, missing):
                faces[start+t] = sample
        start += last-first
    result, dest = new_action(r, "BP 动作 · " + cmd["label"])
    try:
        result["bpp_preview"] = True
        result["bpp_label"] = cmd["label"]
        result["bpp_phases"] = json.dumps([a.name for a, _ in sources])
        result.use_frame_range = True
        result.frame_end, result.frame_start = start, 1
        for a, phase, offset, first, last in offsets:
            result.pose_markers.new(phase).frame = round(offset)
        # Keep quaternions on the same hemisphere at phase boundaries.
        signs = defaultdict(dict)
        for path, axis in keys:
            if axis or not path.endswith(".rotation_quaternion"):
                continue
            previous = None
            for idx, (a, _) in enumerate(sources):
                data = clips[a.name]
                lanes = [data.get((path, k), (0., float(k == 0))) for k in range(4)]
                flip = previous and sum(x * lane[1] for x,lane in zip(previous, lanes)) < 0
                sign = -1 if flip else 1
                signs[path][idx] = sign
                previous = [sign*lane[-1] for lane in lanes]
        for key in sorted(keys):
            values = array('f')
            for idx, (a, _, offset, first, last) in enumerate(offsets):
                seq = clips[a.name].get(key, (first, neutral(key)))
                sign = signs.get(key[0], {}).get(idx, 1)
                if values and values[-2] >= offset-1e-4:
                    del values[-2:]
                if seq[0] > first+.0001:
                    values.extend((offset, sign*seq[1]))
                for i in range(0, len(seq), 2):
                    values.extend((offset+seq[i]-first, sign*seq[i+1]))
                # Prevent a constant channel from ramping across the whole clip.
                if seq[-2] < last-1 and idx+1 < len(sources):
                    values.extend((offset+last-first-1, sign*seq[-1]))
            put(dest, key, values, 1)
        for key in sorted(set().union(*(v.keys() for v in faces.values())) - keys):
            values = []
            for t, sample in sorted(faces.items()):
                v = sample.get(key, neutral(key))
                if not values or values[-1] != v:
                    values.extend((t, v))
            if any(abs(v-neutral(key)) > 1e-8 for v in values[1::2]):
                put(dest, key, values, 0)
        return result, missing
    except Exception:
        bpy.data.actions.remove(result)
        raise
