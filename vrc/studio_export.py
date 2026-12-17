"""Build a self-contained PC avatar package from a saved Studio scene."""
import hashlib
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from studio_progress import progress

HERE = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def select_commands(template, available, gender, extras=None):
    """Resolve complete command sequences against this character's actual action names."""
    names = {n.casefold(): n for n in available}
    # Male players use the shared C000 takes for many commands. Prefer
    # dedicated variants only when every phase of the command is present.
    resolved = {}
    families = ("M", "C") if gender == 0 else ("F", "C")

    def variant(name, family):
        if family == "C" and name == "AS_F000_FFF_EMO_SitKakaEnd":
            return "AS_C000_FFF_EMO_SitKakaeEnd"
        return name.replace("AS_F000_", f"AS_{family}000_", 1)

    commands, used, skipped = [], set(), []
    for command in template["commands"]:
        # Chair overlays assume a seated lower body supplied by the game.
        # Match the terminal suffix only, never SitAgura, SitSide, etc.
        if (command["group"] == "坐姿" and command["source"].casefold().endswith("_sit")
                and command["main"].casefold().endswith("_sit")):
            continue
        phases = {k: command[k] for k in ("start", "main", "end") if command.get(k)}
        for family in families:
            takes = {n: names.get(variant(n, family).casefold()) for n in phases.values()}
            if all(takes.values()):
                resolved.update(takes)
                break
        else:
            skipped.append(command["label"])
            continue
        commands.append(command | {k: resolved[n] for k, n in phases.items()})
        used.update(phases.values())
    clips = []
    for t in template["clips"]:
        if t["name"] not in used:
            continue
        name = resolved[t["name"]]
        # The female notify table only describes these exact source sequences.
        clips.append(t | {"name": name, "events": t["events"] if name.lower() == t["name"].lower() else []})
    if extras:
        # Keep the original command IDs and facial phase order. Resolve each
        # extra as a whole so a missing exit never mixes two body variants.
        takes = {t["name"]: t for t in extras["clips"]}
        for row in extras["commands"]:
            command = row.copy()
            female = command.pop("female", None)
            common = {k: command[k] for k in ("start", "main", "end") if k in command}
            variants = (female, common) if female and gender == 1 else (common,)
            phases = next((v for v in variants if all(n.casefold() in names for n in v.values())), None)
            if not phases:
                skipped.append("未实装·" + command["label"])
                continue
            commands.append(command | {k: names[n.casefold()] for k, n in phases.items()})
            for n in phases.values():
                clips.append(takes[n] | {"name": names[n.casefold()]})
    if not commands:
        raise ValueError("所选角色的 Blender 动作与游戏指令清单没有可播放的组合。")
    return {"commands": commands, "clips": clips}, skipped


def motion_context(controls, rig, rename, rest, scene):
    import bpy
    from vrc.motion_cache import signature

    def matrix(m):
        return [list(row) for row in m]

    # Command files contain the humanoid chains and all their parents.
    # Outfit bones only appear in Avatar.fbx and do not invalidate these files.
    chains = []
    for name in sorted(rest):
        source = controls.data.bones[name]
        target = rig.data.bones[rename.get(name, name)]
        local = target.parent.matrix_local.inverted() @ target.matrix_local if target.parent else target.matrix_local
        chains.append((name, source.parent.name if source.parent else None, rest[name],
                       target.name, target.parent.name if target.parent else None, matrix(local)))
    code = [hashlib.sha256((HERE / name).read_bytes()).hexdigest()
            for name in ("studio_export.py", "emotes.py", "motion_cache.py", "../hand_contact.py")]
    humanoid = signature(code, str(bpy.app.build_hash), bpy.app.version, scene.render.fps,
                         scene.render.fps_base, chains)
    bones = [(b.name, b.parent.name if b.parent else None, matrix(b.matrix_local), b.length,
              b.use_connect, b.use_deform, b.inherit_scale, b.use_inherit_rotation,
              b.use_local_location, matrix(rig.pose.bones[b.name].matrix_basis))
             for b in rig.data.bones if b.use_deform]
    return humanoid, signature(rig.name, rig.data.name, matrix(rig.matrix_world), bones)


def load_motion_actions(path, expected, rig, frame):
    import bpy
    from emotes import attach_action

    loaded = []
    try:
        with bpy.data.libraries.load(str(path), link=False) as (source, dest):
            dest.actions = list(source.actions)
        loaded = list(dest.actions)
        indexed = {a.get("bp_command_take"): a for a in loaded if a and len(a.slots) == 1}
        if set(indexed) != expected or len(loaded) != len(expected):
            raise ValueError("缓存动作与当前批次不符")
        for name in sorted(indexed):
            action = indexed[name]
            attach_action(rig, action, action.slots[0], name, frame)
        return True
    except (RuntimeError, OSError, ValueError) as exc:
        rig.animation_data_clear()
        for action in loaded:
            if action:
                bpy.data.actions.remove(action)
        print(f"无法复用已转换的动作曲线，将重新转换：{exc}", flush=True)
        return False


def export_motion_batch(body, rig, rename, stage, cache, output, label, recipe, humanoid, skeleton):
    import bpy
    from emotes import install
    from vrc.motion_cache import batch_signature, restore, signature, store

    expected = set(recipe["clips"])
    key = batch_signature((humanoid, recipe["fps"]), recipe["clips"])
    actions_entry = cache / "curves" / key
    fbx_entry = cache / "fbx" / signature(key, skeleton)
    file = output.with_suffix(".fbx")
    if restore(fbx_entry, output):
        print(f"{label}：已复用动作文件", flush=True)
        return "fbx"
    # Stage outside the package, so temporary action libraries cannot ship.
    with TemporaryDirectory(dir=stage.parent) as scratch:
        library = Path(scratch) / "Commands.blend"
        cached = (restore(actions_entry, library)
                  and load_motion_actions(library, expected, rig, bpy.context.scene.frame_current))
        if cached:
            print(f"{label}：已复用身体曲线，正在匹配本套骨架", flush=True)
        else:
            print(f"{label}：正在转换游戏动作", flush=True)
            install(body, rig, rename, stage, command_recipe=recipe)
        generated = [strip.action for track in rig.animation_data.nla_tracks for strip in track.strips]
        try:
            result = bpy.ops.export_scene.fbx(filepath=str(file), use_selection=True,
                object_types={'ARMATURE'}, add_leaf_bones=False, use_armature_deform_only=True, bake_anim=True,
                bake_anim_use_nla_strips=True, bake_anim_use_all_actions=False,
                bake_anim_use_all_bones=True, bake_anim_force_startend_keying=True,
                bake_anim_simplify_factor=.1, apply_scale_options="FBX_SCALE_UNITS",
                axis_forward="-Z", axis_up="Y")
            if "FINISHED" not in result:
                raise RuntimeError(f"无法生成动作 {file.name}")
            file.rename(output)
            store(fbx_entry, output)
            if not cached:
                try:
                    bpy.data.libraries.write(str(library), set(generated), fake_user=True, compress=True)
                    store(actions_entry, library)
                except (OSError, RuntimeError) as exc:
                    print(f"无法保存身体曲线缓存，本次导出继续：{exc}", flush=True)
        finally:
            rig.animation_data_clear()
            for action in generated:
                bpy.data.actions.remove(action)
            # Leave exactly the same neutral pose whether this batch was
            # generated, re-exported or skipped on a cache hit.
            from mathutils import Matrix
            identity = Matrix.Identity(4)
            for bone in rig.pose.bones:
                bone.matrix_basis = identity
            bpy.context.view_layer.update()
    return "curves" if cached else "new"


def export_commands(body, rig, stage):
    import bpy
    from emotes import read_library
    from paths import CACHE
    from export import human_names, select

    original = bpy.context.scene
    appearance = json.loads(original["bp_appearance"])
    available = {a.name: a for a in bpy.data.actions if a.layers and a.name.startswith("AS_")}
    fps = original.render.fps / original.render.fps_base
    controls = bpy.data.objects[body["bp_pose_controls"]]
    catalog, skipped = select_commands(read(HERE / "commands.json"), available.keys(),
                                       appearance.get("gender"), read(HERE / "extra_commands.json"))
    extras = sum(c["group"] == "未实装" for c in catalog["commands"])
    print(f"VRChat 动作包共 {len(catalog['commands'])} 项，其中未实装分类 {extras} 项。", flush=True)
    for take in catalog["clips"]:
        name = take["name"]
        action = available[name]
        duration = (action.frame_end - action.frame_start) / fps
        if duration > 0 and not take["events"]:
            take["seconds"] = duration
    folder = stage / "Editor"
    folder.mkdir()
    # Frame stepping the separate animation files must not simulate the original
    # outfit or drive shape keys on the exported mesh.
    animation_scene = bpy.data.scenes.new("BP Command Export")
    animation_scene.render.fps = original.render.fps
    animation_scene.render.fps_base = original.render.fps_base
    animation_scene.collection.objects.link(rig)
    window = bpy.context.window
    cache = CACHE / "vrc-command-cache"
    hits = {"fbx": 0, "curves": 0, "new": 0}
    deform = {b.name: b.use_deform for b in rig.data.bones}
    try:
        window.scene = animation_scene
        select(rig)
        rename = human_names()
        rest = read_library(controls, rename, {})["rest"]
        # Only the separate command files use this subset. FBX includes
        # parents of selected bones, so the complete Humanoid chains remain.
        animated = {rename.get(n, n) for n in rest}
        for bone in rig.data.bones:
            bone.use_deform = bone.name in animated
        print(f"动作骨架 {len(animated)} / {len(deform)}", flush=True)
        humanoid, skeleton = motion_context(controls, rig, rename, rest, animation_scene)
        for name in rest:
            rig.pose.bones[rename.get(name, name)].rotation_mode = "QUATERNION"
        progress("转换 VRChat 动作", 0, len(catalog["clips"]))
        for first in range(0, len(catalog["clips"]), 8):
            takes = catalog["clips"][first:first+8]
            expected = {t["name"] for t in takes}
            batch = {n: available[n] for n in sorted(expected)}
            recipe = read_library(controls, rename, batch, arrays=True)
            if set(recipe["clips"]) != expected:
                raise ValueError(f"缺少可重定向的人形轨道：{expected - recipe['clips'].keys()}")
            label = f"VRChat 动作 {first+1}–{first+len(takes)} / {len(catalog['clips'])}"
            output = folder / f"Motion{first//8+1:02}.bytes"
            mode = export_motion_batch(body, rig, rename, stage, cache, output, label, recipe, humanoid, skeleton)
            hits[mode] += 1
            progress("转换 VRChat 动作", first + len(takes), len(catalog["clips"]))
        print(f"VRChat 动作批次：复用文件 {hits['fbx']}，复用曲线 {hits['curves']}，"
              f"新转换 {hits['new']}", flush=True)
    finally:
        for bone in rig.data.bones:
            bone.use_deform = deform[bone.name]
        window.scene = original
        bpy.data.scenes.remove(animation_scene)
    from mathutils import Matrix
    for bone in rig.pose.bones:
        bone.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    progress("写入 VRChat 模型与动作")
    catalog["palmMotion"] = 1
    catalog["commandRevision"] = 2
    write(folder / "Commands.json", catalog)
    if skipped:
        write(stage / "SkippedCommands.json", skipped)


def prepare_mouth(stage, appearance, parts, catalog, digest, *, native_rest=False):
    shapes = {s["name"] for s in read(stage / "FaceShapes.json")["shapes"]}
    reference = read(HERE / "legacy_role1" / "MouthPlayback.json")
    same_mouth = parts.get("mouth") == "SK_CH_F100_mou_01_101"
    idle = reference["idle"]
    if native_rest:
        # M_def is already in the mesh. With no voice input the controller
        # writes zero for every mouth blend shape. Keep both speaking lanes.
        idle["lanes"][0]["curves"] = []
    elif not same_mouth:
        idle["lanes"][0]["curves"] = [c for c in idle["lanes"][0]["curves"] if c["shape"] != "M_smile_01"]
    def supported(t):
        return all(c["shape"] in shapes for lane in t["lanes"] for c in lane["curves"])
    if "M_open_01" not in shapes or not supported(idle):
        return ["该嘴型未提供待机口型所需的全部形态键，使用当前角色的原生口型。"]
    takes, notes = [], []
    if catalog:
        names = {t["name"] for t in catalog["clips"]}
        if appearance.get("gender") == 1 and appearance.get("voice_id") == 3 and same_mouth:
            takes = [t for t in reference["takes"] if t["name"] in names and supported(t)]
        else:
            notes.append("所选嘴型或音色与角色 1 不同，动作使用游戏表情事件，未套用角色 1 的语音开合曲线。")
    editor = stage / "Editor"
    editor.mkdir(exist_ok=True)
    write(editor / "MouthPlayback.json", {"modelDigest": digest, "idle": idle, "takes": takes})
    return notes


def is_capsule(hull):
    return not hull.get("plane") and hull.get("radius", 0) > 0 and hull.get("a") != hull.get("b")


def export_identity(scene, model, digest, actions, fixed_gaze):
    """Use the source model time so converting the same blend reuses its Unity folder."""
    from datetime import datetime

    stem = model.stem
    match = re.search(r"-(\d{8}-\d{6})-\d{6}-outline-(on|off)$", stem)
    stamp = match[1] if match else datetime.fromtimestamp(model.stat().st_mtime).strftime("%Y%m%d-%H%M%S")
    slot = scene.get("bp_character_slot")
    name = scene.get("bp_character_name")
    # Older blends only have a filename. Preserve its trailing role number.
    if not isinstance(name, str) or not name.strip():
        name = stem[:match.start()] if match else stem
        if isinstance(slot, int) and slot:
            name = name.removesuffix(f"-{slot}")
    # Unity's .NET path check works on UTF-16 code units.
    name = re.sub(r"[^\w-]+", "_", "".join(c for c in name if ord(c) <= 0xffff)).strip("_-") or "Avatar"
    prefix = f"{slot:02d}-" if type(slot) is int and 0 < slot <= 9999 else ""
    short = name if len(name) <= 14 else name[:9] + "_" + name[-4:]
    label = prefix + short + "_" + stamp[2:]
    mode = "Actions" if actions else "Model"
    if fixed_gaze:
        mode += "-Fixed"
    return {"name": f"{label}-{digest[:6]}-{mode}", "displayName": prefix + name[:48],
            "modelTime": stamp, "actions": actions, "label": label}


def package_path(folder, identity):
    # Conversions of a read-only source must never overwrite earlier output.
    base = "BP-" + identity["name"] + "-VRC"
    path = folder / (base + ".unitypackage")
    n = 1
    while path.exists():
        n += 1
        path = folder / f"{base}-{n}.unitypackage"
    return path


def pack_scene(stage, target, model_name, digest, *, limb_coverage=None, fixed_gaze=False, identity=None):
    from vrc.package_tryon import ROOT, write_assets
    # Use the same script GUIDs as the earlier trial, with independent model data.
    assets = {ROOT + "/Editor/" + p.name: p for p in (HERE / "Editor").glob("*.cs")
              if p.name not in {"BPCharacterOneTryOn.cs", "BPRefreshLegacyAssets.cs"}}
    for pattern in ("*.shader", "*.cginc", "*.lilcontainer", "*.lilblock"):
        assets.update({ROOT + "/" + p.name: p for p in HERE.glob(pattern)})
    label = identity["label"] if identity else "".join(c if c.isalnum() or c in "-_" else "_" for c in model_name[:22])
    mode = "actions" if (stage / "Editor/Commands.json").exists() else "model"
    # Unity reopens an existing TryOn scene without rebuilding its mesh or Cloth.
    surface = "surface3"
    garments = read(stage / "Garments.json")["garments"] if (stage / "Garments.json").is_file() else []
    chains = read(stage / "GarmentChains.json")["chains"] if (stage / "GarmentChains.json").is_file() else []
    ink = read(stage / "SurfaceInk.json")["materials"] if (stage / "SurfaceInk.json").is_file() else []
    if any(row.get("npcCostumeInk") for row in ink):
        # Older TryOn scenes have no separate NPC costume slots or outline UVs.
        surface = "surface26"
    elif any(row.get("accessoryInk") for row in ink):
        # Existing Unity scenes have the accessory merged into the atlas without ink UVs.
        surface = "surface25"
    elif mode == "actions" and (stage / "Emotes.json").is_file() and any(
            take.get("jump") for take in read(stage / "Emotes.json")["clips"]):
        # Rebuild the Base layer even for scenes with skin maps or fitted palm poses.
        # Older jump states left the head under desktop IK.
        surface = "surface24"
    elif any(row.get("bodySkin") for row in ink):
        # Existing scenes have no binding for the native body specular map.
        surface = "surface23"
    elif any(g.get("asset") in {"SK_CH_F000_bdu_mdn_001_02_Clothing_1",
                              "SK_CH_F000_bdu_mdn_001_05_Clothing_1"} for g in garments):
        # Existing TryOn scenes keep the previous world-space Cloth inertia.
        surface = "surface22"
    elif mode == "actions" and read(stage / "Editor/Commands.json").get("palmMotion"):
        # Rebuild the posture menus, Base layer and ground-fitted wrist poses.
        surface = "surface21"
    elif (stage / "Atlas.json").is_file() and read(stage / "Atlas.json").get("continuousLegUV"):
        # Unity may otherwise reuse a saved scene with the old UVs and palettes.
        surface = "surface18"
    elif any(g.get("asset") in {"SK_CH_F000_bdu_pkt_001_01_Clothing_1",
                              "SK_CH_M000_bdu_pkt_001_01_Clothing_0"} for g in garments):
        # The lined Edel panels need a new Cloth binding and their own contour material.
        surface = "surface17"
    elif (stage / "AccessorySurfaces.json").is_file():
        surface = "surface16"
    elif (stage / "Eyes.json").is_file() and any(row.get("lensTint") for row in read(stage / "Eyes.json")["materials"]):
        # Rebuild old scenes whose opaque atlas included the lenses.
        surface = "surface15"
    elif any(g.get("anchoredPanels", 0) > 0 for g in garments):
        # Previously built scenes retain their original Cloth coefficients.
        surface = "surface14"
    elif any(c["slot"].startswith("accessory") and is_capsule(h)
           for c in chains for h in c.get("colliders", [])):
        # Existing TryOn scenes retain the SDK's old segment collisions.
        surface = "surface13"
    elif any(row.get("atlasOpaque") for name in ("Hair.json", "SurfaceInk.json")
           if (stage / name).is_file() for row in read(stage / name)["materials"]):
        # Existing scenes have no per-material atlas coverage setting.
        surface = "surface12"
    elif any(g.get("asset") == "SK_CH_F000_bdu_wnt_001_02_Clothing_0" for g in garments):
        # R3 replaces the generated skinned mesh, including in model-only scenes.
        surface = "surface11"
    elif mode == "actions":
        # Old action scenes used the first animated frame as the Humanoid hand pose.
        surface = "surface10"
    elif (stage / "BrowInk.json").is_file():
        surface = "surface7"
    elif (stage / "FaceNormals.json").is_file():
        surface = "surface6"
    elif (stage / "Garments.json").is_file():
        surface = "surface4"
    # A previously saved TryOn scene would keep its original eye rotations.
    if fixed_gaze:
        surface = "fixed-" + surface
    # A previously generated PC Toon scene skips material creation on reopen.
    # Keep pre-label TryOn scenes intact when reconverting the same .blend.
    revision = "-mat" if identity else ""
    if mode == "actions" and read(stage / "Editor/Commands.json").get("commandRevision") == 2:
        # Avoid reopening a scene with old command menus and locomotion.
        revision += "-cmd2"
    folder = f"Assets/BPCharacterStudio/Exports/{label}-{digest[:12]}{revision}-lil-{mode}-{surface}"
    manifest = {"name": model_name}
    if identity:
        manifest = {k: v for k, v in identity.items() if k != "label"}
        manifest.update(modelCode=digest[:6], outlines=bool(ink or (stage / "Outline.json").is_file()))
    if fixed_gaze:
        manifest["fixedGaze"] = True
    if limb_coverage:
        manifest["limbCoverage"] = limb_coverage
    write(stage / "StudioExport.json", manifest)
    assets.update({folder + "/" + p.relative_to(stage).as_posix(): p for p in stage.rglob("*") if p.is_file()})
    write_assets(assets, target)


def package_accessories(stage, mounts):
    """Check actual exported chains, including the driver of each collision plane."""
    report = read(stage / "GarmentChains.json")
    notes = []
    for slot, mount in mounts.items():
        chains = [row for row in report["chains"] if row["slot"] == slot]
        roots = sorted(row["bones"][0] for row in chains)
        expected = sorted(f"{slot}_{root}" for root in mount.get("chains", []))
        if roots != expected:
            notes.append(f"{slot} 配饰物理骨链不完整，预期 {expected}，实际 {roots}")
        planes = sum(1 for row in chains for hull in row["colliders"] if hull.get("plane"))
        if planes != mount.get("planes", 0):
            notes.append(f"{slot} 配饰碰撞平面数量不符，请检查 GarmentChains.json")
        capsules = sum(is_capsule(h) for row in chains for h in row["colliders"])
        if capsules != mount.get("capsules", capsules):
            notes.append(f"{slot} 配饰碰撞胶囊数量不符，请检查 GarmentChains.json")
    write(stage / "Accessories.json", mounts)
    return notes


def validate_scene(scene, data, actions):
    """Reject incompatible files before spending time on texture baking."""
    body = scene.objects.get("Character")
    if not body or body.type != "MESH" or body.get("bp_slot") != "character":
        raise ValueError("请打开 BP Character Studio 导出的角色场景，并保留原名为 Character 的角色网格。")
    controls = scene.objects.get(body.get("bp_pose_controls", ""))
    if not controls or controls.type != "ARMATURE" or not any(
            m.type == "ARMATURE" and m.object for m in body.modifiers):
        raise ValueError("角色缺少姿态骨架或蒙皮绑定，请保留 Character Pose 和角色的骨架修改器。")
    for key in ("bp_appearance", "bp_part_meshes", "bp_part_packages"):
        if not scene.get(key) or not isinstance(json.loads(scene[key]), dict):
            raise ValueError(f"缺少角色数据 {key}，请用新版导出器重新生成 .blend 文件。")
    if (not data.texts.get(scene.get("bp_native_face_skin", ""))
            or "bp_face_vertex_id" not in body.data.attributes):
        raise ValueError("原始面部数据不完整，请保留面部顶点编号和 BP native facial skin，或重新导出角色。")
    if actions:
        names = [a.name for a in data.actions if a.name.startswith("AS_") and a.layers]
        try:
            select_commands(read(HERE / "commands.json"), names, json.loads(scene["bp_appearance"]).get("gender"),
                            read(HERE / "extra_commands.json"))
        except ValueError as exc:
            raise ValueError("此 .blend 缺少可用游戏动作。请取消勾选动作包，或先从存档导出含动作的角色。") from exc


def export_package(model, actions, *, output=None):
    import bpy
    from vrc.export import main

    progress("生成 VRChat 模型与人形绑定")
    print("正在生成 VRChat PC 模型、原始贴图和人形绑定…", flush=True)
    scene = bpy.context.scene
    appearance = json.loads(scene["bp_appearance"])
    parts = json.loads(scene["bp_part_meshes"])
    if actions and output is not None:
        from character_actions import add_missing_jump
        from paths import CACHE, PAK_DIR, umodel
        controls = scene.objects[scene.objects["Character"]["bp_pose_controls"]]
        add_missing_jump(controls, parts, appearance, CACHE, umodel(), PAK_DIR)
    with model.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    # Pre-label Studio blends still carry the original UE identifiers.
    from material_labels import material_label
    for mat in scene.objects["Character"].data.materials:
        if mat and not mat.get("bp_material_label"):
            mat["bp_material_label"] = material_label(mat.name, "", lens=mat.get("bp_glasses"),
                                                       embedded=mat.get("bp_embedded_accessory"))
    fixed_gaze = os.environ.get("BP_FIXED_GAZE") == "1"
    identity = export_identity(scene, model, digest, actions, fixed_gaze)
    folder = output if output is not None else model.parent
    folder.mkdir(exist_ok=True, parents=True)
    target = package_path(folder, identity)
    with TemporaryDirectory(dir=target.parent, prefix=".bp-vrc-") as temp:
        stage = Path(temp) / "Avatar"
        main(destination=stage, command_pack=actions)
        (stage / "SourceDigest.txt").write_text(digest, encoding="ascii")
        catalog = None
        if actions:
            if not (stage / "Emotes.json").exists():
                raise RuntimeError("未生成角色的基础人形动作，无法安装动作控制器。")
            file = stage / "Editor/Commands.json"
            catalog = read(file)
            catalog["modelDigest"] = digest
            write(file, catalog)
        if not (stage / "FaceShapes.json").exists():
            raise RuntimeError("当前角色缺少可导出的面部形态键。")
        neutral = json.loads(scene.get("bp_orbital_poses", "{}"))
        notes = prepare_mouth(stage, appearance, parts, catalog, digest,
                              native_rest=neutral.get("mouth", "").endswith("/M_def"))
        if scene.get("bp_accessories"):
            notes.extend(package_accessories(stage, json.loads(scene["bp_accessories"])))
        if (stage / "SkippedCommands.json").exists():
            notes.append("当前骨架未导出的动作指令：" + "、".join(read(stage / "SkippedCommands.json")))
        progress("封装 Unity 试穿包")
        report = json.loads(scene.get("bp_export_report", "{}"))
        pack_scene(stage, target, model.stem, digest, limb_coverage=report.get("limb_coverage"),
                   fixed_gaze=fixed_gaze, identity=identity)
    print("已保存 VRChat PC 试穿包：" + str(target), flush=True)
    return target, notes
