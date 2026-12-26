"""Resolve accessory meshes, repair MOD material slots and import character parts."""
import json
import re
from pathlib import Path

from bp_assets.paths import (CACHE, MODS, PAK_DIR, iris_texture_stem, mesh_refs, selected_texture,
                   umodel, warn)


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
    from bp_assets.pak_mods import mod_material_candidate, skeletal_materials
    from bp_assets.part_presets import extract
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
    from bp_garments.garment_asset import read_clothing
    from bp_garments.garment_binding import helper_sections
    from bp_assets.part_presets import extract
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
    from bp_lighting.materials import diffuse_texture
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
        from bp_character.static_mesh import import_static
        import_static(asset)
        return True
    if asset.suffix.lower() != ".gltf" or replaced:
        bpy.ops.import_scene.gltf(filepath=str(asset))
        return True
    import tempfile
    model = json.loads(asset.read_text(encoding="utf-8"))
    from bp_character.ear_outline import prepare
    from bp_assets.player_parts import COSTUME
    hidden_helpers = set()
    if (slot in COSTUME and model.get("accessors") and len(model["meshes"])==1
            and any(m.get("name","").startswith("dummy_material_") for m in model.get("materials",[]))):
        from bp_garments.garment_binding import helper_sections
        from bp_garments.garment_asset import read_clothing
        from bp_assets.part_presets import extract
        from bp_assets.paths import CACHE, PAK_DIR, umodel, warn
        import struct
        folder = CACHE / "garment-physics"
        folder.mkdir(parents=True,exist_ok=True)
        package = extract([asset.stem],folder,umodel(),PAK_DIR).get(asset.stem)
        if package:
            from bp_assets.pak_mods import disabled_sections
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
        from bp_fitting.clothing_fit import fit_gacha_costume
        raw = (asset.parent / model["buffers"][0]["uri"]).read_bytes()
        if fit_gacha_costume(model, raw):
            prepared = True
            print("扭蛋娘服装：调整袖口、肩部和腿部内层间距", flush=True)
    if slot == "shoes" and outer_parts and asset.stem == "SK_CH_F000_sho_cmn_002":
        from bp_fitting.clothing_fit import fit_boot_buckle
        raw = (asset.parent / model["buffers"][0]["uri"]).read_bytes()
        prepared = fit_boot_buckle(model, raw, outer_parts.get("lower")) or prepared
    empty_sections = set()
    if source is not None:
        from bp_fitting.clothing_fit import filter_limb_faces
        removed_faces, empty_sections = filter_limb_faces(
            model, source, glove_mask=glove_mask, shoe_mask=shoe_mask, cuts=cuts, outer_parts=outer_parts)
        hidden_helpers.update(empty_sections)
        if removed_faces:
            prepared = True
            print(f"{slot} 遮挡分区（手套 {glove_mask:g}，鞋靴 {shoe_mask:g}），移除 {removed_faces} 个内层面", flush=True)
    if slot in COSTUME:
        from bp_garments.garment_binding import tag_render_vertices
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
    from bp_character.lash_mask import asset_name as eyelash_asset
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
    if grad and ("hair" in parts or "hat" in parts):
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
