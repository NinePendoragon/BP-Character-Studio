"""Export a BP save in Blender, optionally selecting a numbered character."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from save_input import appearances
from studio_progress import progress
from paths import (CACHE, PAK_DIR, STUDIO_HOME, asset_index, bind_material, iris_texture_stem,
                   material_dirs, mesh_file, mesh_refs, quality_notes, selected_texture, umodel, warn)


def resolve(a):
    """Shared entry for standalone mesh repair scripts."""
    from player_parts import resolve_parts
    parts, _ = resolve_parts(a, CACHE, umodel(), PAK_DIR)
    return parts, []


def static_accessory(cache, name, export):
    """Also accept a previously converted GLB, e.g. from FModel."""
    def find_mesh():
        for suffix in (".glb", ".gltf"):
            for path in cache.rglob(name + suffix):
                try:
                    if suffix == ".glb":
                        with path.open("rb") as stream:
                            header = stream.read(12)
                        if header[:8] == b"glTF\x02\x00\x00\x00" and int.from_bytes(header[8:], "little") == path.stat().st_size:
                            return path
                    else:
                        doc = json.loads(path.read_bytes())
                        if doc.get("meshes") and doc.get("buffers") and all(
                            (path.parent / buf["uri"]).stat().st_size >= buf["byteLength"]
                            for buf in doc["buffers"]
                        ):
                            return path
                except (OSError, KeyError, ValueError, TypeError):
                    continue
        return None

    asset = find_mesh()
    if asset is None and export() == 0:
        asset = find_mesh()
    return asset


def import_part(asset, slot, *, rebuilding_face=False, glove_upper=None, glove_mask=0., shoe_mask=0., cuts=None, outer_parts=None):
    """Return False only when equipment coverage removes the entire part."""
    import bpy
    replaced = rebuilding_face and slot in {"line", "eye", "nose", "mouth", "brow"}
    if slot.startswith("accessory") and asset.name.endswith("-sections.glb"):
        from static_mesh import import_static
        import_static(asset)
        return True
    if asset.suffix.lower() != ".gltf" or replaced:
        bpy.ops.import_scene.gltf(filepath=str(asset))
        return True
    import tempfile
    model = json.loads(asset.read_text(encoding="utf-8"))
    from ear_outline import prepare
    from player_parts import COSTUME
    hidden_helpers = set()
    if (slot in COSTUME and model.get("accessors") and len(model["meshes"])==1
            and any(m.get("name","").startswith("dummy_material_") for m in model.get("materials",[]))):
        from garment_binding import helper_sections
        from garment_asset import read_clothing
        from part_presets import extract
        from paths import CACHE, PAK_DIR, umodel, warn
        import struct
        folder = CACHE / "garment-physics"
        folder.mkdir(parents=True,exist_ok=True)
        package = extract([asset.stem],folder,umodel(),PAK_DIR).get(asset.stem)
        if package:
            try:
                garments = read_clothing(package)
                if garments:
                    raw = (asset.parent / model["buffers"][0]["uri"]).read_bytes()
                    hidden_helpers = helper_sections(model,raw,garments)
            except (KeyError,ValueError,IndexError,OSError,struct.error) as exc:
                warn(f"{asset.stem}：无法确认布料辅助网格：{exc}")
    has_outline = any(m.get("name", "").lower().startswith("m_ch_outline_") for m in model.get("materials", []))
    if slot != "upper":
        glove_mask = 0.
    if slot not in ("upper", "lower"):
        shoe_mask = 0.
    source = (asset.parent / model["buffers"][0]["uri"]).read_bytes() if glove_mask or shoe_mask else None
    prepared = (has_outline or glove_upper) and prepare(model, asset.parent, glove_upper, head_back=slot == "head_back")
    if slot == "shoes" and outer_parts and asset.stem == "SK_CH_F000_sho_cmn_002":
        from clothing_fit import fit_boot_buckle
        raw = (asset.parent / model["buffers"][0]["uri"]).read_bytes()
        prepared = fit_boot_buckle(model, raw, outer_parts.get("lower")) or prepared
    empty_sections = set()
    if source is not None:
        from clothing_fit import filter_limb_faces
        removed_faces, empty_sections = filter_limb_faces(
            model, source, glove_mask=glove_mask, shoe_mask=shoe_mask, cuts=cuts, outer_parts=outer_parts)
        hidden_helpers.update(empty_sections)
        if removed_faces:
            prepared = True
            print(f"{slot} 遮挡分区（手套 {glove_mask:g}，鞋靴 {shoe_mask:g}），移除 {removed_faces} 个内层面", flush=True)
    if slot in COSTUME:
        from garment_binding import tag_render_vertices
        prepared = tag_render_vertices(model,slot) or prepared
    restored = any(m.get("name", "").startswith("BP outline ") for m in model.get("materials", []))
    outlines = {i for i, mat in enumerate(model.get("materials", []))
                if mat.get("name", "").lower().startswith("m_ch_outline_")
                and mat["name"].lower() != "m_ch_outline_nose_c000"}
    excluded = outlines.copy()
    removed = 0
    for mesh in model["meshes"]:
        primitives = mesh["primitives"]
        surface = [p for j,p in enumerate(primitives) if p.get("material") not in excluded and j not in hidden_helpers]
        if not surface and empty_sections:
            print(f"{slot} 已完全被装备覆盖，跳过 {asset.stem}", flush=True)
            return False
        if surface:
            removed += len(primitives) - len(surface)
            mesh["primitives"] = surface
    if not removed and not prepared:
        bpy.ops.import_scene.gltf(filepath=str(asset))
        return True
    # The glTF's relative buffer URIs must resolve next to the original.
    with tempfile.NamedTemporaryFile(dir=asset.parent, suffix=".gltf", delete=False) as file:
        temporary = Path(file.name)
    try:
        temporary.write_text(json.dumps(model), encoding="utf-8")
        bpy.ops.import_scene.gltf(filepath=str(temporary))
    finally:
        temporary.unlink(missing_ok=True)
    if restored:
        print(f"Restored game outline from {asset.stem}", flush=True)
    if removed:
        print(f"Excluded {removed} mesh section(s) from {slot} ({asset.stem})", flush=True)
    return True


def prepare_textures(appearance, parts, cache, export):
    from lash_mask import asset_name as eyelash_asset
    lash = eyelash_asset(appearance)
    requests = []
    if lash:
        requests.append((lash, "Eyelash", "睫毛遮罩"))
    for eye, side in (("eye_left", "左眼"), ("eye_right", "右眼")):
        iris = re.fullmatch(r"[fm]_Iris_(\d+)", appearance.get(eye, {}).get("parts_name", ""), re.I)
        if iris:
            for suffix in ("D", "ID"):
                requests.append((f"{iris_texture_stem(iris[1])}_{suffix}", "Eye", side + "虹膜"))
    grad = re.fullmatch(r"[fm]_hairgradation_(\d+)", appearance.get("hair_gradation_parts_name", ""), re.I)
    if grad and "hair" in parts:
        requests.append((f"C000_gra_{grad[1]}_MASK", "Hair", "头发渐变"))
    attempted = set()
    selected = {}
    for name, category, label in requests:
        path = selected_texture(cache, name, category)
        if path is None and name not in attempted:
            attempted.add(name)
            ref = f"/Game/Character/Common/Material/{category}/Texture/{name}"
            export(ref)
            if not selected_texture(cache, name, category):
                export(name)
            path = selected_texture(cache, name, category)
        if path:
            selected[name] = path.relative_to(cache).as_posix()
        else:
            warn(f"缺少{label}贴图：{name}.tga")
    return selected


class CharacterResourceError(ValueError):
    pass


def run(save, character=None, save_digest=None, *, portraits_only=False):
    rows = appearances(save, save_digest)
    if not rows:
        raise ValueError("存档中没有可导出的角色外观")
    if character is not None and not 1 <= character <= len(rows):
        raise ValueError(f"存档中没有角色 {character}，可选编号为 1–{len(rows)}")
    failures = []
    for index, appearance in enumerate(rows, 1):
        if character is not None and index != character:
            continue
        progress("匹配角色资源", character=index)
        stem = f"{save.stem}-{index}" if len(rows) > 1 else save.stem
        try:
            if portraits_only:
                from studio_portrait import portrait_path
                target = portrait_path(STUDIO_HOME, save_digest, index)
                export_character(appearance, stem, portrait=target)
                print(f"BP_STUDIO_PORTRAIT {index}", flush=True)
            else:
                export_character(appearance, stem)
        except CharacterResourceError as exc:
            failures.append(str(exc))
            print(exc, flush=True)
    if failures:
        raise CharacterResourceError("\n".join(failures))


def resource_tools():
    """Shared Studio resource setup for normal export and local cache checks."""
    exe = umodel()
    cache = CACHE
    cache.mkdir(parents=True, exist_ok=True)
    pak = PAK_DIR
    from paths import pak_key
    key = pak_key(pak.resolve())
    if key:
        os.environ["BP_CHARACTER_KEY"] = key
    return exe, cache, pak, key


def export_mesh_package(exe, cache, pak, package):
    args = [str(exe), "-export", "-gltf", "-game=ue4.27", "-path="+str(pak),
            "-out="+str(cache), *(["-aes="+os.environ["BP_CHARACTER_KEY"]] if os.environ.get("BP_CHARACTER_KEY") else []), package]
    code = subprocess.run(args, cwd=cache, stdout=subprocess.DEVNULL).returncode
    asset_index.cache_clear()
    return code


def export_character(appearance, stem, *, portrait=None):
    import bpy
    from ear_outline import style
    style.cache_clear()
    asset_index.cache_clear()
    mesh_refs.clear()
    material_dirs.clear()
    quality_notes.clear()
    mesh_paths = {}
    missing = []
    exe, cache, pak, key = resource_tools()
    from player_parts import ACCESSORY_SLOTS, COSTUME, resolve_parts
    try:
        accessories = os.environ.get("BP_ACCESSORIES") == "1"
        locations, mounts = {}, {}
        parts, packages = resolve_parts(appearance, cache, exe, pak,
                                        accessory_locations=locations if accessories else None)
    except (OSError, ValueError) as exc:
        raise CharacterResourceError(f"{stem}：{exc}") from exc
    if accessories:
        missing = [s for s in ACCESSORY_SLOTS if s not in parts and
                   (appearance.get(s) or {}).get("parts_name") not in (None, "", "None")]
    costume_packages = {s: p for s, p in packages.items() if s in COSTUME}
    from clothing_fit import resolve_limb_coverage, underwear_coverage
    limb_masks = resolve_limb_coverage(parts, costume_packages, cache)
    limb_cuts = {}
    occupied = sorted((COSTUME & packages.keys()) - costume_packages.keys())
    replacement, omit_inner_mesh = underwear_coverage(costume_packages, cache)
    inner_mesh = None
    if omit_inner_mesh:
        inner_mesh = parts.pop("underwear", None)
        print(f"Equipped clothing occupies the underwear slot: skipping {inner_mesh or costume_packages['underwear']} including its skin", flush=True)
    if not parts:
        raise ValueError("No matching meshes")
    def export_texture(asset):
        args = [str(exe), "-export", "-game=ue4.27", "-path="+str(pak), "-out="+str(cache)]
        if key:
            args.append("-aes="+key)
        subprocess.run(args + [asset], cwd=cache, stdout=subprocess.DEVNULL, check=False)
        asset_index.cache_clear()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    from toon_lighting import apply_shadow_tables, create_preview_light, link_character_shadows
    preview_sun = create_preview_light(bpy.context.scene)
    master = None
    rigs = []
    rebuilding_face = {"upper", "line", "eye", "nose", "mouth", "brow"} <= parts.keys()
    selected_parts = list(parts.items())
    for completed, (slot, name) in enumerate(selected_parts):
        progress("装配模型部件", completed, len(selected_parts))
        def export_mesh(package=mesh_refs.get(name, name).split(".", 1)[0]):
            return export_mesh_package(exe, cache, pak, package)

        asset = None
        if slot in locations:
            from static_mesh import recover
            # Read the cooked object type. A few static headpieces have SK_ names.
            asset = recover(cache, name, exe, pak, export_texture)
            if asset is None and name.startswith("SM_"):
                asset = static_accessory(cache, name, export_mesh)
                if asset is None:
                    raise CharacterResourceError(f"{stem}：{slot} 缺少配饰网格 {name}")
        if asset is None:
            asset = mesh_file(name, required=False)
            if asset is None:
                export_mesh()
                if name in mesh_refs and mesh_file(name, required=False) is None:
                    # Older UModel builds search by basename. Verify the full output path below.
                    export_mesh(name)
                asset = mesh_file(name, required=False)
                if asset is None:
                    raise CharacterResourceError(
                        f"{stem}：{slot} / {packages[slot]} 缺少游戏网格或 UModel 未能导出 {mesh_refs[name]}")
        mesh_paths[slot] = asset.relative_to(cache).as_posix()
        before = set(bpy.data.objects)
        imported = import_part(asset, slot, rebuilding_face=rebuilding_face,
                               glove_mask=limb_masks["gloves"], shoe_mask=limb_masks["shoes"],
                               outer_parts=parts,
                               cuts=limb_cuts.setdefault(slot, {}) if slot in ("upper", "lower") else None,
                               glove_upper=parts.get("upper") if slot == "gloves" else None)
        if not imported:
            parts.pop(slot)
            mesh_paths.pop(slot)
            continue
        objects = set(bpy.data.objects) - before
        rig = next((obj for obj in objects if obj.type == "ARMATURE"), None)
        if slot in locations:
            from accessory_fit import bind_accessory, mount
            anchor, offset, info = mount(packages[slot], locations[slot], appearance, cache, exe, pak)
            owner = next((r for r in rigs if not r["bp_slot"].startswith("accessory")
                          and anchor in r.data.bones), None)
            if owner is None:
                raise CharacterResourceError(f"{stem}：{slot} / {name} 缺少配饰挂点 {anchor}")
            count = bind_accessory(objects, rig, owner, parts[owner["bp_slot"]], anchor, offset)
            info.update(mesh=name, vertices=count, skinned=rig is not None)
            mounts[slot] = info
            print(f"{slot} {name} → {anchor} ({count} 顶点)", flush=True)
        elif rig is None:
            raise ValueError(f"No skin for {name}")
        elif master is None:
            master = rig
        else:
            # Keep each skin's inverse bind matrices and its part-specific bones.
            for bone in rig.pose.bones:
                if bone.name in master.pose.bones:
                    link = bone.constraints.new("COPY_TRANSFORMS")
                    link.target = master
                    link.subtarget = bone.name
                    link.owner_space = link.target_space = "LOCAL"
        if rig is not None:
            rigs.append(rig)
        for obj in objects:
            obj["bp_slot"] = slot
        # UModel records the diffuse source per material. A clothing mesh
        # commonly has separate skin and fabric materials.
        for obj in objects:
            if obj.type != "MESH":
                continue
            for material in obj.data.materials:
                if not material:
                    continue
                directory = bind_material(cache, material.name, asset)
                if material.get("bp_diffuse"):
                    continue
                original = re.sub(r"\.\d{3,}$", "", material.name)
                definitions = asset_index(cache).get(os.path.normcase(original + ".mat"), ())
                if directory:
                    definitions = [p for p in definitions if p.parent == directory]
                diffuse = {line.partition("=")[2].strip()
                           for definition in definitions
                           for line in definition.read_text(errors="replace").splitlines()
                           if line.startswith("Diffuse=")}
                if len(diffuse) != 1:
                    continue
                paths = asset_index(cache).get(os.path.normcase(diffuse.pop() + ".tga"), ())
                if len(paths) != 1:
                    continue
                material.use_nodes = True
                tree = material.node_tree
                shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if shader:
                    tex = tree.nodes.new("ShaderNodeTexImage")
                    tex.image = bpy.data.images.load(str(paths[0]), check_existing=True)
                    tree.links.new(tex.outputs["Color"], shader.inputs["Base Color"])
                    material["bp_diffuse"] = paths[0].stem
    progress("装配模型部件", len(selected_parts), len(selected_parts))
    progress("重建面部与骨骼")
    bpy.context.scene["bp_part_packages"] = json.dumps(packages)
    bpy.context.scene["bp_part_meshes"] = json.dumps(parts)
    if inner_mesh:
        bpy.context.scene["bp_replaced_inner_mesh"] = inner_mesh
    bpy.context.scene["bp_appearance"] = json.dumps(appearance, ensure_ascii=False)
    bpy.context.scene["bp_unmatched_slots"] = ", ".join(missing)
    if missing:
        print("Missing character slots: " + ", ".join(missing), flush=True)
    from repair_face import apply as rebuild_face
    want_actions = portrait is None and os.environ.get("BP_GAME_ACTIONS") == "1"
    expression_nodes = [] if want_actions else None
    adjustments, neutral = None, {}
    if rebuilding_face:
        from face_shape import pose_asset, read_poses
        if appearance.get("eye_angle") or appearance.get("eyebrow_angle"):
            asset = pose_asset(packages.get("face"), cache, exe, pak)
            if asset:
                adjustments = read_poses(asset)
                bpy.context.scene["bp_face_shape_source"] = asset.stem
            else:
                print("Face angles: selected face has no FacialPoseAssetDfm", flush=True)
        from eyelid_fit import neutral_poses
        neutral, sources = neutral_poses(packages, cache, exe, pak)
        bpy.context.scene["bp_orbital_poses"] = json.dumps(sources)
        print("Neutral eye and brow: " + ", ".join(sources.values()), flush=True)
        from part_presets import extract
        orbital_cache = cache / "orbital-meshes"
        orbital_cache.mkdir(exist_ok=True)
        weighted_slots = ("eye", "brow", "mouth")
        assets = extract([parts[s] for s in weighted_slots], orbital_cache, exe, pak)
        for s in weighted_slots:
            if parts[s] not in assets:
                warn(f"{parts[s]}：缺少原始蒙皮数据，使用 glTF 权重")
        rebuild_face(parts, adjustments, neutral,
                     {s: assets[parts[s]] for s in weighted_slots if parts[s] in assets}, expression_nodes)
    else:
        warn("面部组件不完整，已跳过面部重建")
    from functools import lru_cache
    from materials import apply as restore_materials, skin_mask_colorspace
    progress("还原材质与服装")
    selected = prepare_textures(appearance, parts, cache, export_texture)
    @lru_cache(maxsize=None)
    def skin_mask_space(path):
        return skin_mask_colorspace(path, exe, pak)

    restore_materials(export_texture, skin_mask_space=skin_mask_space)
    from save_colors import apply_colors
    from lash_mask import apply as cut_lashes
    from clothing_fit import bind_shoe_stockings, covered_stockings, covered_underwear, mask_covered_cloth
    from assemble import add_pose_controls, join_character
    from part_presets import load_part_presets
    from hair_shader import bind_coordinates
    for obj in bpy.context.scene.objects:
        if obj.type == "MESH" and obj.get("bp_slot") == "hair":
            bind_coordinates(obj)
    presets = load_part_presets(parts, cache, exe, pak, costume_packages |
                                {s: packages[s] for s in mounts})
    from hair_palette import load_hair_tables
    hair_tables = load_hair_tables(cache, exe, pak) if {"hair", "eye", "brow"}.intersection(parts) else {}
    from save_colors import load_game_palette
    eye_rows = load_game_palette(cache, exe, pak)
    apply_colors(appearance, presets, hair_tables, eye_rows, parts.get("hair"))
    from makeup import apply as apply_makeup
    apply_makeup(appearance, cache, export_texture, exe, pak)
    cut_lashes(appearance)
    covered_socks = covered_stockings(bpy.context.scene, limb_cuts)
    bind_shoe_stockings(bpy.context.scene, costume_packages, cache)
    covered_cloth = covered_underwear(bpy.context.scene, replacement)
    from skin_boundaries import smooth_body_seams
    smooth_body_seams(bpy.context.scene)
    from character_outline import mark_surfaces, add_outline_switch, count_outline_faces
    from body_post import WEIGHTS as BODY_OUTLINE_UV, composite_body, mark_body_surfaces
    body_ink_materials = mark_body_surfaces(bpy.context.scene)
    apply_shadow_tables(bpy.context.scene)
    mark_surfaces(bpy.context.scene)
    body = join_character()
    link_character_shadows(bpy.context.scene, preview_sun, body)
    body["bp_covered_inner_cloth_faces"] = int(covered_cloth)
    if covered_socks:
        mask_covered_cloth(body, "bp_covered_sock", "鞋筒遮挡袜子")
        print(f"Shoe-covered stocking faces: {covered_socks}", flush=True)
    if covered_cloth:
        print(f"{replacement} replaces underwear: {covered_cloth} cloth faces hidden", flush=True)
        mask_covered_cloth(body)
    outlines_enabled = os.environ.get("BP_OUTLINE", "0") == "1"
    add_outline_switch(body, outlines_enabled)
    from ear_post import CONTROL, composite_ears
    ear_pass = bpy.context.view_layer.aovs.get(CONTROL) is not None
    if ear_pass:
        ear_style = style("M_CH_Outline_bd_C000")
        if ear_style:
            composite_ears(bpy.context.scene, bpy.context.view_layer,
                           ear_style[0]["pbrMetallicRoughness"]["baseColorFactor"][:3])
    if body_ink_materials:
        composite_body(bpy.context.scene, bpy.context.view_layer)
    from body_shape import apply_shape
    apply_shape(body, appearance, parts, cache, exe, pak)
    if portrait is not None:
        from studio_portrait import render_portrait
        progress("生成角色头像")
        bpy.context.scene.render.use_high_quality_normals = True
        render_portrait(body, portrait)
        return
    controls = add_pose_controls(body)
    if mounts:
        from garment_bones import linked_profile
        for slot, info in mounts.items():
            if not info["skinned"]:
                continue
            blueprint, profiles, _ = linked_profile(packages[slot], parts[slot])
            info.update(blueprint=blueprint, chains=sorted(profiles))
            if profiles:
                info["planes"] = sum(len(p.get("planes", [])) for p in profiles.values())
                info["capsules"] = sum(1 for p in profiles.values() for _, a, b, r in p["colliders"]
                                       if r > 0 and a != b)
                print(f"{slot} {blueprint} 配饰物理骨链：{', '.join(profiles)}", flush=True)
            elif any("Acce" in b.name and "OPT" in b.name for r in rigs if r["bp_slot"] == slot
                     for b in r.data.bones):
                warn(f"{slot} {parts[slot]} 未能匹配配饰物理骨链")
    actions = None
    if want_actions:
        from character_actions import export_library
        progress("读取游戏动作库")
        actions = export_library(controls, parts, packages, appearance, expression_nodes,
                                 adjustments, neutral, cache, exe, pak)
        for slot, info in mounts.items():
            if info.get("chains"):
                count = sum(1 for a in bpy.data.actions if a.get("bp_clothing_bones_"+slot))
                info["baked_actions"] = count
                if not count:
                    warn(f"{slot} 没有烘焙出配饰物理动作，请检查动作库和骨链")
    if mounts:
        bpy.context.scene["bp_accessories"] = json.dumps(mounts)
    # Keep the authored face normals at higher precision in EEVEE close-ups.
    bpy.context.scene.render.use_high_quality_normals = True
    eevee = bpy.context.scene.eevee
    eevee.shadow_ray_count = max(eevee.shadow_ray_count, 4)
    eevee.shadow_step_count = max(eevee.shadow_step_count, 12)
    eevee.use_shadow_jitter_viewport = True
    if bpy.context.scene.world:
        bpy.context.scene.world.use_sun_shadow_jitter = True
    for light in bpy.data.lights:
        if light.use_shadow:
            light.use_shadow_jitter = True
    eevee.taa_render_samples = max(eevee.taa_render_samples, 128)
    if 0 < eevee.taa_samples < 64:
        eevee.taa_samples = 64
    # Store a character-sized view in the startup workspace.
    from mathutils import Vector, Euler
    import math
    visible_body = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
    outline_faces = count_outline_faces(body.data)
    visible_outlines = count_outline_faces(visible_body.data)
    if outlines_enabled and visible_outlines == 0 and not body_ink_materials:
        warn("已选择描边，但最终网格没有可显示的游戏描边面")
    elif not outlines_enabled and visible_outlines:
        warn("描边已关闭，但求值后的网格仍有描边面")
    print(f"Native outline faces: {visible_outlines} enabled / {outline_faces} available", flush=True)
    body_post_enabled = visible_body.data.attributes.get(BODY_OUTLINE_UV) is not None
    if body_ink_materials:
        if body_post_enabled != outlines_enabled:
            warn("身体描边权重与最终修改器开关状态不一致")
        print(f"身体屏幕空间描边：{'开启' if body_post_enabled else '关闭'}，"
              f"{len(body_ink_materials)} 个材质", flush=True)
    corners = [visible_body.matrix_world @ Vector(v) for v in visible_body.bound_box]
    center = sum(corners, Vector((0, 0, 0))) / 8
    height = max(p.z for p in corners) - min(p.z for p in corners)
    screen = bpy.context.window.screen if bpy.context.window else bpy.context.screen
    if screen is None:
        screen = bpy.data.screens.get("Layout")
    for area in screen.areas if screen else ():
        if area.type == "PROPERTIES":
            try:
                area.spaces.active.context = "MODIFIER"
            except (TypeError, RuntimeError):
                # Background export can lack the UI context for switching tabs.
                print("Outline control: Character > Modifiers > 角色描边 > 启用描边", flush=True)
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.region_3d.view_location = center
            space.region_3d.view_distance = max(height * 1.65, 0.1)
            space.region_3d.view_rotation = Euler((math.radians(84), 0, math.radians(-8))).to_quaternion()
            space.shading.type = ("SOLID" if os.getenv("BP_PREVIEW", "").lower() == "solid"
                                  else "MATERIAL")
            # Workbench uses viewport culling for the reverse-wound outline shells.
            if outline_faces:
                space.shading.show_backface_culling = True
            if ear_pass or body_ink_materials:
                space.shading.use_compositor = "ALWAYS"
            space.shading.use_scene_lights = True
            space.shading.use_scene_world = True
            space.overlay.show_relationship_lines = False
            space.overlay.show_bones = True
    materials_used = {m.name: json.loads(m["bp_color_record"]) for m in body.data.materials
                      if m and "bp_color_record" in m}
    report = {"pose_controls": controls.name, "pose_bones": len(controls.data.bones),
              "limb_coverage": {"masks": limb_masks, "occupied_slots": occupied,
                                "removed_faces": limb_cuts, "stocking_fallback_faces": covered_socks},
              "pak_version": cache.name, "meshes": mesh_paths, "part_packages": packages, "materials": materials_used,
              "outlines": {"enabled": outlines_enabled, "available_faces": outline_faces,
                           "evaluated_faces": visible_outlines, "body_post_enabled": body_post_enabled,
                           "body_post_materials": body_ink_materials},
              "selected_textures": selected,
              "warnings": sorted(quality_notes)}
    if accessories:
        report["accessories"] = mounts
    if actions is not None:
        from character_actions import activate_preview
        activate_preview(controls, actions)
        report["game_actions"] = actions
    progress("准备衣物物理")
    from garment_motion import install as install_garment_motion
    install_garment_motion(body, bake_action=bool(actions and actions.get("preview_action")))
    report["warnings"] = sorted(quality_notes)
    bpy.context.scene["bp_export_report"] = json.dumps(report, ensure_ascii=False, sort_keys=True)
    progress("打包贴图并保存 Blender 模型")
    bpy.ops.file.pack_all()
    import datetime
    folder = STUDIO_HOME / "output"
    folder.mkdir(exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    outline_label = "outline-on" if outlines_enabled else "outline-off"
    dest = folder / f"{stem}-{timestamp}-{outline_label}.blend"
    saved = bpy.ops.wm.save_as_mainfile(filepath=str(dest))
    if "FINISHED" not in saved or not dest.is_file():
        raise RuntimeError(f"Blender could not save {dest}")
    if os.environ.get("BP_STUDIO_GUI") == "1":
        print("BP_STUDIO_MODEL " + json.dumps({"path": str(dest.resolve()), "warnings": report["warnings"]}, ensure_ascii=True), flush=True)

    if os.environ.get("BP_EXPORT_VRC") == "1":
        from vrc.studio_export import export_package
        target, notes = export_package(dest, want_actions)
        if os.environ.get("BP_STUDIO_GUI") == "1":
            print("BP_STUDIO_MODEL " + json.dumps({"path": str(target.resolve()), "warnings": notes}), flush=True)


if __name__ == "__main__":
    if os.environ.get("BP_STUDIO_GUI") == "1":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("save", type=Path)
    parser.add_argument("--character", type=int)
    parser.add_argument("--save-sha256")
    parser.add_argument("--portraits-only", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    if args.portraits_only and not args.save_sha256:
        parser.error("--portraits-only requires --save-sha256")
    run(args.save, args.character, args.save_sha256, portraits_only=args.portraits_only)
