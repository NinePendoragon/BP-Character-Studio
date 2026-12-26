"""Local fitting room. Only game-table keys, never arbitrary asset paths, cross the UI boundary."""
import json
import os
import re
import sys
from copy import deepcopy
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__" and sys.path[:1] != [str(HERE)]:
    sys.path.insert(0, str(HERE))

# Retain the original import surface for callers of the standalone wardrobe script.
from bp_wardrobe.catalogue import (
    ACCESSORIES, BARE, DEFAULT, FINGERS, JOINED_SOCKS, NO_SOCK_SURFACE, SIDES, SLOTS,
    catalogue, equipped, item, listed_packages, missing_meshes, mod_owners, scan_meshes,
    sock_kind, sock_sources, unavailable_parts, wardrobe_items,
)
from bp_wardrobe.metadata import ICON_FOLDERS, ITEM_TABLE, item_icon, local_items, optional_json, pack_candidates, read_items


def compose(original, changes, categories, allowed):
    """Rebuild from the immutable original on every request, including resets."""
    from bp_assets.player_parts import ACCESSORY_SLOTS
    a = deepcopy(original)
    updates = {}
    for slot, spec in changes.items():
        key = spec["parts_name"]
        valid = (slot, key, spec.get("parts_material_id", 0)) in allowed
        if key and not valid:
            raise ValueError(f"{slot}: {key} 不在本机衣橱中")
        if not key and slot not in (*ACCESSORIES, "sockL", "sockR", *BARE):
            raise ValueError("该部位不可留空")
        part = item(key or BARE.get(slot, ""))
        for k, limit in (("parts_color_id", (0, 13)), ("parts_color_s", (-4, 4)),
                         ("parts_color_v", (-4, 4)), ("parts_material_id", (0, 255))):
            val = spec.get(k, 0)
            if type(val) is not int or not limit[0] <= val <= limit[1]:
                raise ValueError(f"{slot}: {k} 超出范围")
            part[k] = val
        if slot == "ring":
            side, finger = spec.get("hand", "R"), spec.get("finger", "Ring")
            if side not in SIDES or finger not in FINGERS:
                raise ValueError("戒指挂点无效")
            part.update(hand=side, finger=finger)
        if spec.get("studio_tint"):
            part["studio_tint"] = True
        if slot in ("sockL", "sockR"):
            a.setdefault("studio_socks", {})[slot] = part
        elif slot in ACCESSORIES:
            updates[slot] = part
        elif slot == "hair":
            a[slot] = dict(a[slot], parts_name=key)
        else:
            a[slot] = part
    from bp_fitting.npc_costumes import ARMS, BOOTS, outfit
    for slot, suits in (("shoes", BOOTS), ("gloves", ARMS)):
        if slot in changes and outfit(a) in suits:
            a[slot]["studio_replace"] = True
    if "underwear" in changes:
        # Discard stale overrides from older split selections. base_layers
        # derives the top from the set only when the outfit needs its torso.
        a.pop("underwear_upper", None)
    if not updates:
        return a
    # Preserve unrelated accessories, including their slot numbers and cloth chains.
    previous = equipped(original, categories)
    if any(k.startswith("ear") for k in updates):
        for side in SIDES:
            slot = "ear"+side
            updates.setdefault(slot, deepcopy(previous.get(slot, item(""))))
            updates[slot]["studio_side"] = side
    reusable = {}
    for slot in ACCESSORY_SLOTS:
        category = categories.get((a.get(slot) or {}).get("parts_name"))
        if category in updates or (category == "ear" and "earL" in updates):
            reusable.setdefault(category, []).append(slot)
            a.pop(slot)
    # Claim the previous locations first. Empty/removed items then free their
    # slots for other accessories even when all nine were originally used.
    pending = []
    for slot in ACCESSORIES:
        part = updates.get(slot)
        if not part or not part["parts_name"]:
            continue
        pool = reusable.get("ear" if slot.startswith("ear") else slot)
        if pool:
            a[pool.pop(0)] = part
        else:
            pending.append(part)
    for part in pending:
        dest = next((k for k in ACCESSORY_SLOTS if (a.get(k) or {}).get("parts_name") in (None, "", "None")), None)
        if not dest:
            raise ValueError("配饰槽位已满，请先移除一件配饰")
        a[dest] = part
    return a


def finger_anchor(part, original):
    side, finger = part["hand"], part["finger"]
    if side not in SIDES or finger not in FINGERS:
        raise ValueError("戒指挂点无效")
    segment = "2" if original.endswith("2_J") else "1"
    return f"{side}_{finger}{segment}_J"


def read_character(source, index, digest):
    if source.suffix.lower() == ".json":
        from bp_assets.save_input import character_records
        rows = character_records(source, digest)
        if not 1 <= index <= len(rows):
            raise ValueError("请选择单个角色")
        return rows[index-1]
    import bpy
    from vrc.studio_export import validate_scene
    if source.suffix.lower() != ".blend" or not source.is_file():
        raise ValueError("请选择 Studio 角色 .blend 或 JSON 存档")
    bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    validate_scene(bpy.context.scene, bpy.data, False)
    scene = bpy.context.scene
    identity = (scene.get("bp_character_slot", 0), scene.get("bp_character_name", ""))
    return json.loads(scene["bp_appearance"]), identity


# Relative key energy and RGB response for the fitting room's five display conditions.
LIGHTS = ((.56, (.50, .70, 1.36)), (.81, (1., .78, 1.06)), (1., (1., 1., 1.)),
          (.98, (1.15, .81, .75)), (.89, (.65, 1.02, 1.36)))


def turn_sun(scene, yaw):
    import math
    from bp_lighting.toon_lighting import ROOM_SUN
    # Rotate the sun in actor space. The linked stage lamp shares its
    # parent's transform and must not receive the same rotation twice.
    for lamp in scene.objects:
        if lamp.type == "LIGHT" and lamp.data.type == "SUN":
            if lamp.parent is not None and lamp.parent.data == lamp.data:
                continue
            if "bp_room_yaw" not in lamp:
                lamp["bp_room_yaw"] = lamp.rotation_euler.z
            lamp.rotation_euler.z = lamp["bp_room_yaw"] - math.radians(yaw)
            if ROOM_SUN in scene:
                scene[ROOM_SUN] = list(lamp.rotation_euler.to_matrix().col[2])
                # Custom properties alone do not refresh the evaluated scene.
                scene.update_tag()


def set_light(scene, light, yaw=0):
    power, rgb = LIGHTS[light]
    turn_sun(scene, yaw)
    for lamp in scene.objects:
        if lamp.type == "LIGHT" and lamp.data.type == "SUN":
            lamp.data.energy = 4.5 * power
    settings = scene.view_settings
    settings.use_curve_mapping = light != 2
    if light != 2:
        settings.curve_mapping.white_level = tuple(1/(v*power) for v in rgb)
        settings.curve_mapping.update()


def preview(body, dest, light, angle, *, zoom=1, pan=(0, 0), scale=1, frame=None, pitch=0, heading=0,
            aspect="", resolution=None):
    import bpy
    from bp_wardrobe.wardrobe_turn import camera_distance, neutral_frame, orbit, photo_dimensions, turn_angles
    scene = bpy.context.scene
    if scene.render.engine not in {'BLENDER_EEVEE', 'BLENDER_EEVEE_NEXT'}:
        scene.render.engine = 'BLENDER_EEVEE' if bpy.app.version >= (5, 0, 0) else 'BLENDER_EEVEE_NEXT'
    camera = scene.camera
    if camera is None:
        camera = bpy.data.objects.new("Fitting", bpy.data.cameras.new("Fitting"))
        scene.collection.objects.link(camera)
        scene.camera = camera
    width, height = photo_dimensions(aspect, scale, resolution)
    camera.data.type = "ORTHO"
    camera.data.sensor_fit = "VERTICAL"
    camera.data.shift_x = camera.data.shift_y = 0
    if not (.5 <= zoom <= 5 and all(-2 <= v <= 2 for v in pan) and -180 <= angle <= 180
            and -180 <= heading <= 180 and -87 <= pitch <= 82):
        raise ValueError("相机参数超出范围")
    frame = frame or neutral_frame(body)
    view, yaw = turn_angles(angle, heading)
    target, axes, span = orbit(frame, view, zoom, pan, pitch)
    camera.data.ortho_scale = span
    camera.matrix_world = axes.to_4x4()
    camera.location = target + axes.col[2] * camera_distance(frame[3], span)
    set_light(scene, light, yaw)
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.film_transparent = True
    scene.render.resolution_percentage = 100
    scene.render.pixel_aspect_x = scene.render.pixel_aspect_y = 1
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.eevee.taa_render_samples = {1: 4, 2: 8, 3: 16}[scale]
    scene.render.use_high_quality_normals = True
    scene.render.filepath = str(dest)
    if 'FINISHED' not in bpy.ops.render.render(write_still=True):
        raise RuntimeError("EEVEE 预览失败")


def event(kind, **payload):
    print("BP_ROOM " + json.dumps(dict(type=kind, **payload), ensure_ascii=True), flush=True)


def outfit_sock(appearance, hidden, allowed):
    """Match the lower-first order of bind_shoe_stockings, ignoring covered garments."""
    for slot in ("lower", "upper"):
        key = (appearance.get(slot) or {}).get("parts_name")
        if slot not in hidden and ("sockL", key, 0) in allowed:
            return item(key)
    return None


def dye_changes(before, after):
    """Any geometry, placement, variant, or occupancy change requires rebuilding the outfit."""
    def flatten(a):
        return {**{k: v for k, v in a.items() if k != "studio_socks"}, **a.get("studio_socks", {})}
    if before is None:
        return set()
    old, new = flatten(before), flatten(after)
    if old.keys() != new.keys():
        return set()
    changes = set()
    for key, val in new.items():
        prev = old[key]
        if prev == val:
            continue
        if not isinstance(prev, dict) or not isinstance(val, dict):
            return set()
        different = {k for k in prev.keys() | val.keys() if prev.get(k) != val.get(k)}
        if different - {"parts_color_id", "parts_color_s", "parts_color_v", "studio_tint"}:
            return set()
        changes.add(key)
    return changes


def window_context():
    from contextlib import nullcontext
    if not os.environ.get("BP_ROOM_VIEW"):
        return nullcontext()
    import bpy
    return bpy.context.temp_override(window=bpy.context.window_manager.windows[0])


def worker(source, folder, index, digest, language, live=None):
    import character
    import traceback
    from bp_assets.paths import STUDIO_HOME, quality_notes
    from bp_character.studio_progress import progress
    os.environ.update(BP_ACCESSORIES="1", BP_EXPORT_VRC="0", BP_GAME_ACTIONS="0")
    from bp_lighting.save_colors import refresh_fabric
    from bp_wardrobe.wardrobe_pose import PhotoPose, expressions, motion_index, MOUTH_NAMES
    from bp_wardrobe.wardrobe_turn import FORMATS
    faces, weights = expressions(language)
    motions, packages = {}, {}
    recipes = {}
    original, identity = read_character(source, index, digest)

    def load_catalog(explicit=None):
        data, categories = catalogue(original, language, source, explicit)
        if explicit and not data["pack"]:
            return None
        allowed = {(i["slot"], i["key"], i["material"]) for i in data["items"]}
        allowed.update(("sock"+side, key, 0) for side in SIDES for key in data["attached"])
        allowed.update((k, v["parts_name"], v.get("parts_material_id", 0)) for k, v in data["current"].items())
        data["formats"] = [dict(name=k, width=w, height=h) for k, (w, h) in FORMATS.items()]
        data["faces"] = faces
        data["mouths"] = {key: names[language] for key, names in MOUTH_NAMES.items()}
        (folder/"catalog.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
        return data, categories, allowed

    info, categories, allowed = load_catalog()
    event("ready")
    last, body, full_quality = None, None, False
    frame = None  # Shared across costume rebuilds, poses and HD photos for this character.
    for line in live.commands() if live else sys.stdin:
        try:
            request = json.loads(line)
            action = request["action"]
            if action == "close":
                return
            if action == "motions":
                try:
                    motions, packages = motion_index(original.get("gender"), language)
                except (OSError, ValueError):
                    traceback.print_exc()
                    motions, packages = {}, {}
                event("motions", items=motions)
                continue
            if action == "metadata":
                from urllib.parse import unquote
                updated = load_catalog(unquote(request["folder"]))
                if updated:
                    info, categories, choices = updated
                    allowed.update(choices)  # Keep already tried-on variants selectable.
                event("metadata", loaded=bool(updated))
                continue
            appearance = compose(original, request["changes"], categories, allowed)
            appearance["studio_extend_socks"] = request.get("extend", info["extend"]) is True
            base = source.stem.split("-wardrobe")[0].split("-outline")[0]
            stem = re.sub(r"[^\w-]", "_", base[:24]).rstrip("-") + "-wardrobe"
            if action in ("preview", "photo"):
                os.environ["BP_GAME_ACTIONS"] = "0"
                take, face = request.get("take", ""), request.get("face", "")
                if (take and take not in motions) or (face and face != "@motion" and face not in faces):
                    raise ValueError("动作或表情不在当前列表")
                mouth = request.get("mouth", "")
                if mouth and mouth not in MOUTH_NAMES:
                    raise ValueError("未知的嘴型")
                state = (packages[take] if take else "", face, mouth)
                camera = {k: float(request[k]) for k in ("pitch", "heading") if k in request}
                camera["aspect"] = request.get("aspect", "")
                photo = action == "photo"
                if photo and "resolution" in request:
                    camera["resolution"] = request["resolution"]
                hd = photo and request.get("hd", True)
                # Keep the full-resolution scene between shutter presses, including
                # camera changes and new poses. Dye recipes only belong to fast previews.
                rebuilt = appearance != last or (hd and not full_quality)
                if rebuilt:
                    changed = dye_changes(last, appearance)
                    last = None
                    if not hd and refresh_fabric(appearance, changed, recipes):
                        print("Updated dye images:", sorted(changed), flush=True)
                    else:
                        recipes.clear()
                        if live:
                            live.reset()
                        full_quality = hd
                        pose = PhotoPose()
                        pose.frame = frame
                        body = character.export_character(appearance, stem, room_pose=pose,
                                                          preview_dyes=None if hd else recipes)
                        frame = pose.frame
                    last = appearance
                with window_context():
                    posed = pose.configure(body, state, weights, int(request.get("frame", 0)))
                    if "aim" in request:
                        posed = pose.set_aim(body, request["aim"]) or posed
                progress("RoomRendering" if action != "preview" else "生成角色头像")
                with window_context():
                    if photo:
                        # Blender 4.4 invalidates viewport GPU state during
                        # still renders. Keep the scene and discard its buffers.
                        if live:
                            live.release_buffers()
                            live.keys.pop("light", None)
                        preview(body, folder/"photo.png", int(request["light"]), float(request["angle"]),
                                zoom=request["zoom"], pan=request["pan"], scale=3 if hd else 2, frame=frame, **camera)
                    if live and not live.failed and (rebuilt or posed or live.body is None):
                        try:
                            live.pose = pose
                            live.bind(body, frame)
                        except Exception:
                            traceback.print_exc()
                            live.failed = True
                    if not photo and (not live or live.failed):
                        preview(body, folder/"preview.png", int(request["light"]), float(request["angle"]),
                                zoom=request.get("zoom", 1), pan=request.get("pan", (0, 0)), frame=frame, **camera)
                if photo:
                    event("photo", live=bool(live and not live.failed), warnings=sorted(quality_notes))
                else:
                    hidden = json.loads(body["bp_room_occupied"])
                    event("preview", live=bool(live and not live.failed),
                          frames=pose.count, rate=pose.rate, sourceFrames=pose.source_count,
                          anchors=list(live.targets) if live else [], warnings=sorted(quality_notes),
                          hidden=hidden, sock=outfit_sock(appearance, hidden, allowed))
            elif action in ("blend", "vrc"):
                last, body = None, None
                if live:
                    live.reset()
                recipes.clear()
                actions = request.get("actions") is True
                os.environ["BP_GAME_ACTIONS"] = "1" if actions else "0"
                model = character.export_character(appearance, stem, identity=identity)
                notes = sorted(quality_notes)
                if action == "vrc":
                    from vrc.studio_export import export_package
                    with window_context():
                        model, extra = export_package(model, actions, output=STUDIO_HOME/"output")
                    notes.extend(extra)
                event("saved", path=str(model), warnings=notes)
            else:
                raise ValueError(action)
        except Exception as exc:
            last, body = None, None
            traceback.print_exc()
            event("error", message=str(exc))


if __name__ == "__main__":
    import traceback
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
    try:
        src, folder, index, digest, language = sys.argv[sys.argv.index("--")+1:]
        live = None
        if os.environ.get("BP_ROOM_VIEW"):
            from bp_wardrobe.wardrobe_turn import LiveView, hide_window
            hide_window()
            live = LiveView(os.environ["BP_ROOM_VIEW"])
        try:
            worker(Path(src).resolve(), Path(folder).resolve(), int(index), digest or None, int(language), live)
        finally:
            if live:
                live.close()
                import bpy
                with window_context():
                    bpy.context.preferences.edit.undo_steps = 0
                    bpy.ops.wm.quit_blender()
    except Exception as exc:
        traceback.print_exc()
        event("error", message=str(exc))
        raise
