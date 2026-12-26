"""Build a BP character from a save or convert a saved Studio .blend for VRChat."""
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from save_input import appearances, character_records
from studio_progress import progress
from paths import (CACHE, MODS, PAK_DIR, STUDIO_HOME, asset_index, bind_material, iris_texture_stem,
                   material_dirs, mesh_file, mesh_refs, quality_notes, run_umodel, selected_texture, umodel, warn)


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


def mod_mesh(asset):
    package = mesh_refs.get(asset.stem, "").partition(".")[0]
    if package.lstrip("/").casefold() in MODS.owners:
        return package


def restore_mod_materials(asset, model, export, hidden_helpers=None):
    """Some MODs reference material instances as Material, which UModel drops."""
    import struct
    from pak_mods import mod_material_candidate, skeletal_materials
    from part_presets import extract
    if not MODS.files or not any(mod_material_candidate(m.get("name", ""))
                                 for m in model.get("materials", ())):
        return {}
    package = mod_mesh(asset)
    if not package:
        return {}
    folder = CACHE / "mod-meshes"
    folder.mkdir(exist_ok=True)
    raw = extract([package], folder, umodel(), PAK_DIR).get(package)
    if not raw:
        return {}
    try:
        slots = skeletal_materials(raw, model)
    except (ValueError, KeyError, IndexError, OSError, struct.error) as exc:
        warn(f"{asset.stem}：无法核对 MOD 原始材质槽，保留原导入结果（{exc}）")
        return {}
    return bind_mod_slots(asset, model, slots, export, hidden_helpers)


def npc_cloth_sections(asset, model, package):
    """Verify a repacked NPC's dummy sections against the original physical mesh."""
    import struct
    from garment_asset import read_clothing
    from garment_binding import helper_sections
    from part_presets import extract
    if package.lstrip("/").casefold() in MODS.owners:
        return set()
    try:
        folder = CACHE / "mod-npc"
        folder.mkdir(exist_ok=True)
        original = extract([package], folder, umodel(), PAK_DIR).get(package)
        garments = read_clothing(original) if original else []
        if garments:
            raw = (asset.parent / model["buffers"][0]["uri"]).read_bytes()
            return helper_sections(model, raw, garments, allow_resize=True)
    except (KeyError, ValueError, IndexError, OSError, struct.error, TypeError) as exc:
        warn(f"{asset.stem}：无法核对 NPC 布料 {package}（{exc}）")
    return set()


def bind_mod_slots(asset, model, slots, export, hidden_helpers=None):
    """Keep the exact UE reference even when only a UModel diffuse map is usable."""
    from materials import diffuse_texture
    bindings = {}
    npc_matches = {}
    sections = model["meshes"][0]["primitives"] if hidden_helpers is not None else ()
    for index, ref in slots.items():
        used = {i for i, p in enumerate(sections) if p.get("material") == index}
        if used and used <= hidden_helpers:
            continue
        target = CACHE / ref.lstrip("/")
        props = target.with_suffix(".props.txt")
        mat = target.with_suffix(".mat")
        if not props.is_file() and not mat.is_file():
            export(ref)
        if not props.is_file():
            # Some cooked materials have a .mat file but no .props.txt. Only
            # accept an unambiguous, available texture from that exact .mat.
            label = f"{asset.stem} [材质槽 {index}] {ref}"
            if mat.is_file():
                try:
                    image = diffuse_texture(mat, CACHE)
                except ValueError as exc:
                    warn(f"{label}：{exc}，保留占位材质")
                    continue
                if not image:
                    warn(f"{label}：已找到 .mat，但无法确定对应的漫反射贴图，保留占位材质")
                    continue
                warn(f"{label}：缺少材质参数，已恢复漫反射贴图 {image.name}，染色和光泽可能有差异")
            else:
                source = MODS.owners.get(ref.lstrip("/").casefold())
                # An NPC costume port can retain its simulation cage as a
                # separate dummy slot. The path only identifies a candidate.
                npc = re.fullmatch(r"/Game/Character/Enpc/([A-Za-z0-9_]+)/Material/material_\d+", ref, re.I)
                if used and npc and not source and not MODS.unindexed:
                    name = npc[1]
                    package = f"/Game/Character/Enpc/{name}/Model/SK_CH_{name}_body"
                    if package not in npc_matches:
                        npc_matches[package] = npc_cloth_sections(asset, model, package)
                    helpers = (used & npc_matches[package]) - hidden_helpers
                    if helpers and len(hidden_helpers | helpers) < len(sections):
                        hidden_helpers.update(helpers)
                        print(f"{label}：与 {package} 原版布料网格一致，排除辅助分区 {sorted(helpers)}", flush=True)
                        if used <= hidden_helpers:
                            continue
                if source:
                    reason = f"MOD 索引已匹配 {source}，但 UModel 未导出材质，请检查资源格式或依赖"
                elif MODS.unindexed:
                    reason = "UModel 未导出材质，部分 MOD 索引不可读，请检查依赖包和加载日志"
                elif used and npc:
                    counts = [model["accessors"][sections[i]["indices"]]["count"] // 3
                              for i in sorted(used - hidden_helpers)]
                    reason = f"未找到 NPC 材质，分区三角面数 {counts}，无法确认是原版布料辅助网格"
                else:
                    reason = "已识别的 MOD 中无此路径，游戏包也未导出该材质，请核对前置包和游戏版本"
                warn(f"{label}：{reason}，保留占位材质")
                continue
        model["materials"][index]["name"] = target.name
        bindings[target.name] = target
        print(f"MOD {asset.stem} [{index}] → {ref}", flush=True)
    return bindings


def import_part(asset, slot, *, rebuilding_face=False, glove_upper=None, glove_mask=0., shoe_mask=0., cuts=None, outer_parts=None,
                mod_bindings=None, export=None):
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
            from pak_mods import disabled_sections
            try:
                hidden_helpers = disabled_sections(package, model)
                if hidden_helpers:
                    print(f"{asset.stem}：排除原版禁用的空材质分区 {sorted(hidden_helpers)}", flush=True)
            except (KeyError, ValueError, IndexError, OSError, struct.error) as exc:
                warn(f"{asset.stem}：无法核对禁用分区：{exc}")
            try:
                garments = read_clothing(package)
                if garments:
                    raw = (asset.parent / model["buffers"][0]["uri"]).read_bytes()
                    hidden_helpers.update(helper_sections(model,raw,garments))
            except (KeyError,ValueError,IndexError,OSError,struct.error) as exc:
                warn(f"{asset.stem}：无法确认布料辅助网格：{exc}")
    recovered = {}
    if export and mod_bindings is not None:
        recovered = restore_mod_materials(asset, model, export, hidden_helpers if slot in COSTUME else None)
    if recovered:
        mod_bindings.update(recovered)
    has_outline = any(m.get("name", "").lower().startswith("m_ch_outline_") for m in model.get("materials", []))
    if slot != "upper":
        glove_mask = 0.
    if slot not in ("upper", "lower"):
        shoe_mask = 0.
    source = (asset.parent / model["buffers"][0]["uri"]).read_bytes() if glove_mask or shoe_mask else None
    accessory = slot.startswith("accessory") or (
        slot == "hair" and mod_mesh(asset)
        and any("_acc_" in m.get("name", "").lower() for m in model.get("materials", [])))
    prepared = (has_outline or glove_upper or accessory) and prepare(
        model, asset.parent, glove_upper, head_back=slot == "head_back", accessory=accessory, export=export)
    if (slot == "upper" and asset.stem == "SK_CH_F000_bdu_gud_001_01" and mod_mesh(asset)
            and not (glove_mask or shoe_mask)):
        from clothing_fit import fit_gacha_costume
        raw = (asset.parent / model["buffers"][0]["uri"]).read_bytes()
        if fit_gacha_costume(model, raw):
            prepared = True
            print("扭蛋娘服装：调整袖口、肩部和腿部内层间距", flush=True)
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
    if not removed and not prepared and not recovered:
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
    rows = character_records(save, save_digest)
    if not rows:
        raise ValueError("存档中没有可导出的角色外观")
    if character is not None and not 1 <= character <= len(rows):
        raise ValueError(f"存档中没有角色 {character}，可选编号为 1–{len(rows)}")
    failures = []
    for appearance, identity in rows:
        index = identity[0]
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
                export_character(appearance, stem, identity=identity)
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
    code = run_umodel(args, cache)
    asset_index.cache_clear()
    return code


def creation_daylight_enabled(portrait, preview_dyes):
    # Portraits and the fitting room render disposable preview scenes.
    return portrait is not None or preview_dyes is not None or os.getenv("BP_CREATION_DAYLIGHT") != "0"


def export_character(appearance, stem, *, portrait=None, preview_dyes=None, identity=None, room_pose=None):
    import bpy
    options = dict(portrait=portrait, preview_dyes=preview_dyes, identity=identity, room_pose=room_pose)
    if bpy.app.background:
        return _build_character(appearance, stem, **options)
    # Resetting a foreground session invalidates the old window context.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        return _build_character(appearance, stem, **options)


def _build_character(appearance, stem, *, portrait, preview_dyes, identity, room_pose):
    import bpy
    from ear_outline import style
    style.cache_clear()
    asset_index.cache_clear()
    mesh_refs.clear()
    material_dirs.clear()
    quality_notes.clear()
    if not MODS.enabled:
        print("MOD 已关闭，使用原版资源", flush=True)
    if MODS.detected:
        print(f"~mods 检测到 {len(MODS.detected)} 个包，跳过纯界面包后有 {len(MODS.files)} 个候选包", flush=True)
        if MODS.files:
            print("MOD 优先级（从低到高）：" + " → ".join(MODS.files), flush=True)
        if MODS.unindexed:
            warn("以下包交由 UModel 读取，无法列出替换内容：" + "、".join(MODS.unindexed))
    mesh_paths = {}
    missing = []
    exe, cache, pak, key = resource_tools()
    from player_parts import ACCESSORY_SLOTS, COSTUME, resolve_parts, torso_slot
    try:
        accessories = os.environ.get("BP_ACCESSORIES") == "1"
        locations, mounts, part_sources = {}, {}, {}
        inferred, bare_foot = {}, {}
        parts, packages = resolve_parts(appearance, cache, exe, pak, inferred=inferred, bare_foot=bare_foot,
                                        accessory_locations=locations if accessories else None,
                                        part_sources=part_sources if MODS.detected else None)
    except (OSError, ValueError) as exc:
        raise CharacterResourceError(f"{stem}：{exc}") from exc
    if accessories:
        missing = [s for s in ACCESSORY_SLOTS if s not in parts and
                   (appearance.get(s) or {}).get("parts_name") not in (None, "", "None")]
    costume_packages = {s: p for s, p in packages.items() if s in COSTUME}
    from clothing_fit import resolve_limb_coverage, underwear_coverage
    occupied_by = {}
    import npc_costumes
    modified = MODS.unindexed or any(
        ref.partition(".")[0].lstrip("/").casefold() in MODS.owners
        for ref in (part_sources.get("upper", ""), mesh_refs.get(parts.get("upper"), "")))
    npc_slots = npc_costumes.replacements(appearance, parts, costume_packages, modified)
    covered_legs = npc_costumes.original(appearance, parts, costume_packages, modified) in npc_costumes.COVERED
    limb_masks = resolve_limb_coverage(parts, costume_packages, cache, occupied_by=occupied_by,
                                       replace=npc_slots)
    limb_cuts = {}
    occupied = sorted((COSTUME & packages.keys()) - costume_packages.keys())
    replacement, omit_inner_mesh = underwear_coverage(costume_packages, cache)
    if "underwear" in npc_slots:
        replacement, omit_inner_mesh = None, False
    # Only mask original skin if that limb isn't being rebuilt from the
    # base body. The replacement receives the same mask during fitting.
    original_glove_mask = limb_masks["gloves"]
    if "gloves" in npc_slots and npc_costumes.outfit(appearance) != npc_costumes.FARM:
        original_glove_mask = 0.
    from wardrobe_fit import detached_tights
    detached = detached_tights(appearance)
    if (detached and replacement and costume_packages.get(detached) == replacement
            and parts.get(detached) == "SK_CH_F000_" + appearance[detached]["parts_name"]
            and "underwear" in parts):
        # The CP owns the inner slot only while its hip shell is worn.
        replacement, omit_inner_mesh = None, False
    else:
        detached = None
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
        run_umodel(args + [asset], cache)
        asset_index.cache_clear()
    if bpy.app.background:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    from toon_lighting import apply_shadow_tables, create_preview_light, link_character_shadows
    room_preview = room_pose is not None
    daylight = room_preview or creation_daylight_enabled(portrait, preview_dyes)
    bpy.context.scene["bp_creation_daylight"] = daylight
    preview_sun = create_preview_light(bpy.context.scene, room_preview=room_preview) if daylight else None
    master = None
    rigs = []
    rebuilding_face = {"upper", "line", "eye", "nose", "mouth", "brow"} <= parts.keys()
    from part_presets import load_part_presets
    material_sets = {}
    dye_packages = costume_packages | {s: packages[s] for s in locations}
    # Keep inferred base pieces out of the saved wardrobe selection.
    layers = appearance | inferred
    presets = load_part_presets(parts, cache, exe, pak, dye_packages, appearance=layers,
                                material_sets=material_sets)
    torso = torso_slot(parts)
    selected_parts = sorted(parts.items(), key=lambda pair: pair[0] != torso)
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
        mod_bindings = {}
        imported = import_part(asset, slot, rebuilding_face=rebuilding_face,
                               mod_bindings=mod_bindings, export=export_texture,
                               glove_mask=original_glove_mask,
                               shoe_mask=0 if "shoes" in npc_slots else limb_masks["shoes"],
                               outer_parts=parts,
                               cuts=limb_cuts.setdefault(slot, {}) if slot in ("upper", "lower") else None,
                               glove_upper=parts.get("upper") if slot == "gloves" else None)
        if not imported:
            parts.pop(slot)
            mesh_paths.pop(slot)
            continue
        objects = set(bpy.data.objects) - before
        rig = next((obj for obj in objects if obj.type == "ARMATURE"), None)
        if rig and mod_mesh(asset):
            from assemble import normalize_mod_root
            normalize_mod_root(rig, objects, asset.stem)
        if slot in locations:
            from accessory_fit import bind_accessory, mount
            anchor, offset, info = mount(packages[slot], locations[slot], appearance, cache, exe, pak)
            selection = appearance[slot]
            if locations[slot] == "AccessoryFinger" and "finger" in selection:
                from wardrobe import finger_anchor
                anchor = info["anchor"] = finger_anchor(selection, anchor)
            owner = next((r for r in rigs if not r["bp_slot"].startswith("accessory")
                          and anchor in r.data.bones), None)
            if owner is None:
                raise CharacterResourceError(f"{stem}：{slot} / {name} 缺少配饰挂点 {anchor}")
            count = bind_accessory(objects, rig, owner, parts[owner["bp_slot"]], anchor, offset)
            if locations[slot] == "AccessoryHeadEar" and selection.get("studio_side") in ("L", "R"):
                from wardrobe_fit import trim_ear
                count = trim_ear(objects, selection["studio_side"])
            if rig is not None:
                rig["bp_mount_scale"] = info["scale"]
            info.update(mesh=name, vertices=count, skinned=rig is not None)
            mounts[slot] = info
            print(f"{slot} {name} → {anchor} ({count} 顶点)", flush=True)
        elif rig is None:
            raise ValueError(f"No skin for {name}")
        elif master is None:
            master = rig
            master["bp_master_rig"] = True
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
                original = re.sub(r"\.\d{3,}$", "", material.name)
                variant = material_sets.get(slot, {}).get(original.lower())
                binding = mod_bindings.get(original)
                if slot == "hair" and "_acc_" in original.lower() and mod_mesh(asset):
                    material["bp_embedded_accessory"] = True
                if variant:
                    target = cache / variant.lstrip("/")
                    if not target.with_suffix(".props.txt").is_file():
                        export_texture(variant)
                    if target.with_suffix(".props.txt").is_file():
                        binding = target
                        original = target.name
                        material["bp_material_variant"] = variant
                    else:
                        warn(f"{material.name}：未找到材质变体 {variant}，保留基础材质")
                directory = bind_material(cache, material.name, asset, variant=binding)
                if material.get("bp_diffuse"):
                    continue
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
    for slot, variants in material_sets.items():
        applied = {mat.get("bp_material_variant") for obj in bpy.context.scene.objects
                   if obj.type == "MESH" and obj.get("bp_slot") == slot
                   for mat in obj.data.materials if mat}
        if variants and not applied.intersection(variants.values()):
            warn(f"{slot}：材质变体与当前网格没有匹配的分区，保留基础材质")
    bpy.context.scene["bp_part_packages"] = json.dumps(packages)
    bpy.context.scene["bp_part_meshes"] = json.dumps(parts)
    if inner_mesh:
        bpy.context.scene["bp_replaced_inner_mesh"] = inner_mesh
    if identity:
        bpy.context.scene["bp_character_slot"], bpy.context.scene["bp_character_name"] = identity
    bpy.context.scene["bp_appearance"] = json.dumps(appearance, ensure_ascii=False)
    bpy.context.scene["bp_unmatched_slots"] = ", ".join(missing)
    if missing:
        print("Missing character slots: " + ", ".join(missing), flush=True)
    from repair_face import apply as rebuild_face
    want_actions = portrait is None and os.environ.get("BP_GAME_ACTIONS") == "1"
    expression_nodes = [] if want_actions or room_pose is not None else None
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
        print("Neutral facial poses: " + ", ".join(sources.values()), flush=True)
        from part_presets import extract
        orbital_cache = cache / "orbital-meshes"
        orbital_cache.mkdir(exist_ok=True)
        weighted_slots = ("eye", "brow", "mouth")
        assets = extract([parts[s] for s in weighted_slots], orbital_cache, exe, pak)
        for s in weighted_slots:
            if parts[s] not in assets:
                warn(f"{parts[s]}：缺少原始蒙皮数据，使用 glTF 权重")
        rebuild_face(parts, adjustments, neutral,
                     {s: assets[parts[s]] for s in weighted_slots if parts[s] in assets}, expression_nodes,
                     store_native=preview_dyes is None)
    else:
        warn("面部组件不完整，已跳过面部重建")
    from functools import lru_cache
    from materials import apply as restore_materials, skin_mask_colorspace
    progress("还原材质与服装")
    selected = prepare_textures(appearance, parts, cache, export_texture)
    @lru_cache(maxsize=None)
    def skin_mask_space(path):
        return skin_mask_colorspace(path, exe, pak)

    from clothing_fit import bind_shoe_stockings
    custom_socks = appearance.get("studio_socks")
    old_trim = npc_costumes.fit(bpy.context.scene, appearance, npc_slots, limb_masks, cache, exe, pak) if npc_slots else 0
    if not covered_legs and (custom_socks or appearance.get("studio_extend_socks")):
        from wardrobe_fit import dress_legs
        if custom_socks:
            bind_shoe_stockings(bpy.context.scene, costume_packages, cache, shoe=parts.get("shoes"))
        old_trim += dress_legs(bpy.context.scene, appearance, cache, exe, pak,
                              inner_replaced=bool(replacement), bare_foot_mesh=bare_foot,
                              detached=detached, shoe_mask=limb_masks["shoes"], limb_cuts=limb_cuts)
    restore_materials(export_texture, skin_mask_space=skin_mask_space)
    from save_colors import apply_colors
    from lash_mask import apply as cut_lashes
    from clothing_fit import covered_leg_skin, covered_stockings, covered_underwear, mask_covered_cloth
    from assemble import add_pose_controls, join_character
    from hair_shader import bind_coordinates
    for obj in bpy.context.scene.objects:
        if obj.type == "MESH" and obj.get("bp_slot") == "hair":
            bind_coordinates(obj)
    from hair_palette import load_hair_tables
    hair_tables = load_hair_tables(cache, exe, pak) if {"hair", "eye", "brow"}.intersection(parts) else {}
    from save_colors import load_game_palette
    eye_rows = load_game_palette(cache, exe, pak)
    apply_colors(layers, presets, hair_tables, eye_rows, parts.get("hair"),
                 meshes=parts, occupied_by=occupied_by, preview_dyes=preview_dyes)
    from makeup import apply as apply_makeup
    makeup_layers = apply_makeup(appearance, cache, export_texture, exe, pak)
    cut_lashes(appearance)
    duplicate_legs = 0
    if "lower" in parts and MODS.owners and any(
            part_sources.get(slot, "").partition(".")[0].casefold() in MODS.owners
            for slot in ("upper", "lower")):
        duplicate_legs = covered_leg_skin(bpy.context.scene)
    covered_socks = covered_stockings(bpy.context.scene, limb_cuts)
    if not custom_socks:
        bind_shoe_stockings(bpy.context.scene, costume_packages, cache, shoe=parts.get("shoes"))
    covered_cloth = covered_underwear(bpy.context.scene, replacement)
    from skin_boundaries import align_face_seams, smooth_body_seams
    smooth_body_seams(bpy.context.scene)
    from character_outline import mark_surfaces, add_outline_switch, count_outline_faces
    from body_post import WEIGHTS as BODY_OUTLINE_UV, composite_body, mark_body_surfaces
    body_ink_materials = mark_body_surfaces(bpy.context.scene)
    apply_shadow_tables(bpy.context.scene, lip_gloss=appearance.get("lip_highlight"),
                        daylight=daylight, room_preview=room_preview)
    mark_surfaces(bpy.context.scene, preserve_lips=room_preview)
    if daylight:
        from toon_lighting import apply_creation_preview
        apply_creation_preview(bpy.context.scene)
    from material_labels import tag_materials
    tag_materials(bpy.context.scene)
    body = join_character()
    align_face_seams(body)
    if daylight:
        link_character_shadows(bpy.context.scene, preview_sun, body)
        from face_lighting import install as install_face_lighting
        install_face_lighting(body, room_preview=room_preview)
    body["bp_covered_inner_cloth_faces"] = int(covered_cloth)
    if duplicate_legs:
        mask_covered_cloth(body, "bp_duplicate_leg_skin", "下装遮挡重复腿部")
        print(f"MOD 下装与上衣内置腿部重合，隐藏 {duplicate_legs} 个重复面", flush=True)
    if old_trim:
        mask_covered_cloth(body, "bp_old_sock_trim", "移除旧袜装饰")
    if covered_socks:
        mask_covered_cloth(body, "bp_covered_sock", "鞋筒遮挡袜子")
        print(f"Shoe-covered stocking faces: {covered_socks}", flush=True)
    if covered_cloth:
        print(f"{replacement} replaces underwear: {covered_cloth} cloth faces hidden", flush=True)
        mask_covered_cloth(body)
    outlines_enabled = os.environ.get("BP_OUTLINE", "0") == "1"
    if body_ink_materials:
        from body_post import bind_face_coverage
        bind_face_coverage(body, bpy.context.view_layer)
    add_outline_switch(body, outlines_enabled, turn_root=body.parent)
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
    if room_pose is not None:
        if room_pose.frame is None:
            from wardrobe_turn import neutral_frame
            room_pose.frame = neutral_frame(body)
        room_pose.bind(parts, packages, expression_nodes, adjustments, neutral, appearance)
    if preview_dyes is not None or room_pose is not None:
        hidden = {target: owner for owner, targets in occupied_by.items() for target in targets}
        if omit_inner_mesh:
            hidden["underwear"] = next(k for k, cp in costume_packages.items() if cp == replacement)
        if covered_legs:
            hidden.update(Sock="upper", sockL="upper", sockR="upper")
        body["bp_room_occupied"] = json.dumps(hidden)
        return body
    controls = add_pose_controls(body)
    from garment_motion import neutral_cloth_transforms
    cloth_shape = neutral_cloth_transforms(body)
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
                print("Character > Modifiers > 角色控制 > 旋转 ° / 启用描边 / 身体描边粗细 / 服装描边粗细", flush=True)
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
            space.shading.use_scene_lights = daylight
            space.shading.use_scene_world = daylight
            space.overlay.show_relationship_lines = False
            space.overlay.show_bones = True
    materials_used = {m.name: json.loads(m["bp_color_record"]) for m in body.data.materials
                      if m and "bp_color_record" in m}
    report = {"creation_daylight": daylight, "pose_controls": controls.name, "pose_bones": len(controls.data.bones),
              "limb_coverage": {"masks": limb_masks, "occupied_slots": occupied,
                                "removed_faces": limb_cuts, "duplicate_leg_faces": duplicate_legs,
                                "stocking_fallback_faces": covered_socks},
              "pak_version": cache.name, "meshes": mesh_paths, "part_packages": packages, "materials": materials_used,
              "outlines": {"enabled": outlines_enabled, "available_faces": outline_faces,
                           "evaluated_faces": visible_outlines, "body_post_enabled": body_post_enabled,
                           "body_post_materials": body_ink_materials},
              "selected_textures": selected, "makeup": makeup_layers,
              "warnings": sorted(quality_notes)}
    if accessories:
        report["accessories"] = mounts
    if actions is not None:
        from character_actions import activate_preview
        activate_preview(controls, actions)
        report["game_actions"] = actions
    progress("准备衣物物理")
    from garment_motion import install as install_garment_motion
    install_garment_motion(body, bake_action=bool(actions and actions.get("preview_action")),
                           cloth_shape=cloth_shape)
    if MODS.detected:
        # Static accessories use synthetic filenames outside Game/.
        sources = [mesh_refs.get(parts[slot], relative) for slot, relative in mesh_paths.items()]
        sources.extend(part_sources.values())
        sources.extend(path.relative_to(cache).as_posix() for (base, _), path in material_dirs.items()
                       if base == cache and path.is_relative_to(cache))
        for image in bpy.data.images:
            if image.source == "FILE" and image.filepath and image.users:
                source = Path(bpy.path.abspath(image.filepath))
                if source.is_relative_to(cache):
                    sources.append(source.relative_to(cache).as_posix())
        mods = report["mods"] = MODS.report(sources)
        print(f"MOD 匹配到 {len(mods['matched'])} 项部件配置、模型、材质或贴图路径", flush=True)
        for resource, owner in sorted(mods["matched"].items()):
            print(f"MOD {owner} → /{resource}", flush=True)
            if providers := mods["conflicts"].get(resource.casefold()):
                warn(f"多个 MOD 替换 /{resource}，优先使用 {providers[-1]}")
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
        result = {"path": str(dest.resolve()), "warnings": report["warnings"],
                  "mod_count": len(report.get("mods", {}).get("matched", {}))}
        print("BP_STUDIO_MODEL " + json.dumps(result, ensure_ascii=True), flush=True)

    if os.environ.get("BP_EXPORT_VRC") == "1":
        package_vrc(dest, want_actions)
    return dest


def package_vrc(model, actions, *, output=None):
    from vrc.studio_export import export_package
    target, notes = export_package(model, actions, output=output)
    if output is not None:
        notes.extend(sorted(quality_notes))
    if os.environ.get("BP_STUDIO_GUI") == "1":
        print("BP_STUDIO_MODEL " + json.dumps({"path": str(target.resolve()), "warnings": notes}), flush=True)


def prepare_blend_references(scene):
    """Restore only the reference data used for facial poses and secondary bones."""
    from player_parts import SECONDARY_BONE_SLOTS
    parts = json.loads(scene["bp_part_meshes"])
    packages = json.loads(scene["bp_part_packages"])
    report = json.loads(scene.get("bp_export_report", "{}"))
    mounts = json.loads(scene.get("bp_accessories", "{}"))
    if not all(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_]+", name)
               for name in (*parts.values(), *packages.values())):
        raise ValueError("角色部件名称无效，请使用 BP Character Studio 导出的 .blend 文件。")
    required = {"upper", "line", "eye", "nose", "mouth", "brow"}
    if not required <= parts.keys() or not {"eye", "brow", "mouth"} <= packages.keys():
        raise ValueError("角色缺少面部部件记录，请从存档重新导出角色。")
    exe, cache, pak, _ = resource_tools()
    mesh_refs.clear()
    asset_index.cache_clear()
    quality_notes.clear()
    if (MODS.files or report.get("mods", {}).get("priority")) and report.get("pak_version") != Path(cache).name:
        warn("当前游戏包或 MOD 与保存模型时不同。转包保留文件内的外观，表情和物理参考可能不匹配。建议从存档重新导出。")
    for slot in sorted((parts.keys() & SECONDARY_BONE_SLOTS) | required):
        if slot.startswith("accessory") and not mounts.get(slot, {}).get("skinned"):
            continue
        name = parts[slot]
        relative = report.get("meshes", {}).get(slot)
        if relative:
            if (not re.fullmatch(r"Game/(?:[A-Za-z0-9_-]+/)+[A-Za-z0-9_]+\.gltf", relative)
                    or Path(relative).stem != name):
                raise ValueError(f"{slot} 的源网格记录无效，请重新导出角色。")
            mesh_refs[name] = "/" + relative.removesuffix(".gltf")
        if mesh_file(name, required=False) is None:
            export_mesh_package(exe, cache, pak, mesh_refs.get(name, name))
            if relative and mesh_file(name, required=False) is None:
                export_mesh_package(exe, cache, pak, name)
            if mesh_file(name, required=False) is None:
                raise ValueError(f"缺少表情或物理参考网格 {name}，请检查游戏版本、UModel 和 Paks 路径。")


def convert_blend(model):
    """Read a saved Studio character in this disposable process. Never save over it."""
    import bpy
    from vrc.studio_export import validate_scene

    if model.suffix.lower() != ".blend" or not model.is_file():
        raise ValueError("请选择已保存的 BP Character Studio 角色 .blend 文件。")
    model = model.resolve()
    progress("读取 Blender 角色")
    result = bpy.ops.wm.open_mainfile(filepath=str(model), load_ui=False, use_scripts=False)
    if "FINISHED" not in result or Path(bpy.data.filepath).resolve() != model:
        raise ValueError("Blender 未能打开所选文件。")
    actions = os.environ.get("BP_GAME_ACTIONS") == "1"
    scene = bpy.context.scene
    validate_scene(scene, bpy.data, actions)
    if bpy.context.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    progress("检查表情与物理资源")
    prepare_blend_references(scene)
    package_vrc(model, actions, output=STUDIO_HOME / "output")


if __name__ == "__main__":
    if os.environ.get("BP_STUDIO_GUI") == "1":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("save", type=Path)
    parser.add_argument("--from-blend", action="store_true")
    parser.add_argument("--character", type=int)
    parser.add_argument("--save-sha256")
    parser.add_argument("--portraits-only", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    if args.portraits_only and not args.save_sha256:
        parser.error("--portraits-only requires --save-sha256")
    try:
        if args.from_blend:
            if args.character is not None or args.save_sha256 or args.portraits_only:
                parser.error("--from-blend cannot be combined with save or portrait options")
            convert_blend(args.save)
        else:
            run(args.save, args.character, args.save_sha256, portraits_only=args.portraits_only)
    finally:
        MODS.close()
