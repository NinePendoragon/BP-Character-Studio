"""Run inside Blender with the save file as the only positional argument."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from save_input import appearances
from paths import CACHE, PAK_DIR, STUDIO_HOME, asset_index, iris_texture_stem, mesh_file, mesh_refs, quality_notes, selected_texture, unique_asset, umodel, warn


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


def import_part(asset, slot, *, rebuilding_face=False, glove_upper=None):
    import bpy
    replaced = rebuilding_face and slot in {"line", "eye", "nose", "mouth", "brow"}
    if asset.suffix.lower() != ".gltf" or slot.startswith("accessory") or replaced:
        bpy.ops.import_scene.gltf(filepath=str(asset))
        return
    import tempfile
    model = json.loads(asset.read_text(encoding="utf-8"))
    from ear_outline import prepare
    has_outline = any(m.get("name", "").lower().startswith("m_ch_outline_") for m in model.get("materials", []))
    prepared = (has_outline or glove_upper) and prepare(model, asset.parent, glove_upper)
    restored = any(m.get("name", "").startswith("BP outline ") for m in model.get("materials", []))
    outlines = {i for i, mat in enumerate(model.get("materials", []))
                if mat.get("name", "").lower().startswith("m_ch_outline_")
                and mat["name"].lower() != "m_ch_outline_nose_c000"}
    excluded = outlines.copy()
    if asset.stem == "SK_CH_F000_bdu_jun_000_01":
        # The wedding dress includes a plain cone underneath the pleated skirt.
        excluded.update(i for i, mat in enumerate(model["materials"])
                        if mat.get("name") == "dummy_material_6")
    removed = 0
    for mesh in model["meshes"]:
        primitives = mesh["primitives"]
        surface = [p for p in primitives if p.get("material") not in excluded]
        if surface:
            removed += len(primitives) - len(surface)
            mesh["primitives"] = surface
    if not removed and not prepared:
        bpy.ops.import_scene.gltf(filepath=str(asset))
        return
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


def run(save):
    import bpy
    rows = appearances(save)
    if not rows:
        raise ValueError("Expected one character with appearance data in the save")
    if len(rows) > 1:
        import tempfile
        failures = []
        for index, row in enumerate(rows, 1):
            with tempfile.TemporaryDirectory() as folder:
                single = Path(folder) / f"{save.stem}-{index}.json"
                single.write_text(json.dumps({"characreate": row}))
                try:
                    run(single)
                except CharacterResourceError as exc:
                    failures.append(str(exc))
                    print(exc, flush=True)
        if failures:
            raise CharacterResourceError("\n".join(failures))
        return
    from ear_outline import style
    style.cache_clear()
    asset_index.cache_clear()
    mesh_refs.clear()
    quality_notes.clear()
    mesh_paths = {}
    appearance = rows[0]
    missing = []
    exe = umodel()
    cache = CACHE
    cache.mkdir(parents=True, exist_ok=True)
    pak = PAK_DIR
    from paths import pak_key
    key = pak_key(pak.resolve())
    if key:
        os.environ["BP_CHARACTER_KEY"] = key
    from player_parts import COSTUME, resolve_parts
    try:
        parts, packages = resolve_parts(appearance, cache, exe, pak)
    except (OSError, ValueError) as exc:
        raise CharacterResourceError(f"{save.stem}：{exc}") from exc
    costume_packages = {s: p for s, p in packages.items() if s in COSTUME}
    from clothing_fit import underwear_coverage
    from clothing_fit import claims_underwear
    upper_package = costume_packages.get("upper")
    if upper_package and "lower" in parts:
        upper_asset = unique_asset(cache / "part-presets", upper_package + ".uasset", companion=".uexp")
        if upper_asset and claims_underwear(upper_asset, "Lower"):
            print(f"{upper_package} occupies Lower: skipping {parts.pop('lower')}", flush=True)
            costume_packages.pop("lower", None)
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
    master = None
    rigs = []
    rebuilding_face = {"upper", "line", "eye", "nose", "mouth", "brow"} <= parts.keys()
    for slot, name in parts.items():
        def export_mesh(package=mesh_refs.get(name, name).split(".", 1)[0]):
            args = [str(exe), "-export", "-gltf", "-game=ue4.27", "-path="+str(pak),
                    "-out="+str(cache), *(["-aes="+os.environ["BP_CHARACTER_KEY"]] if os.environ.get("BP_CHARACTER_KEY") else []), package]
            code = subprocess.run(args, cwd=cache, stdout=subprocess.DEVNULL).returncode
            asset_index.cache_clear()
            return code

        if slot.startswith("accessory") and name.startswith("SM_"):
            from static_mesh import recover
            asset = static_accessory(cache, name, lambda: 1)
            if asset is None:
                asset = recover(cache,name,exe,pak)
            if asset is None:
                asset = static_accessory(cache, name, export_mesh)
            if asset is None:
                missing.append(slot)
                print(f"Static mesh unavailable: {slot} ({name}); continuing", flush=True)
                continue
        else:
            asset = mesh_file(name, required=False)
            if asset is None:
                export_mesh()
                if name in mesh_refs and mesh_file(name, required=False) is None:
                    # Older UModel builds search by basename. Verify the full output path below.
                    export_mesh(name)
                asset = mesh_file(name, required=False)
                if asset is None:
                    raise CharacterResourceError(
                        f"{save.stem}：{slot} / {packages[slot]} 缺少游戏网格或 UModel 未能导出 {mesh_refs[name]}")
        mesh_paths[slot] = asset.relative_to(cache).as_posix()
        before = set(bpy.data.objects)
        import_part(asset, slot, rebuilding_face=rebuilding_face,
                    glove_upper=parts.get("upper") if slot == "gloves" else None)
        objects = set(bpy.data.objects) - before
        rig = next((obj for obj in objects if obj.type == "ARMATURE"), None)
        if rig is None:
            if not slot.startswith("accessory"):
                raise ValueError(f"No skin for {name}")
            from accessory_fit import accessory_offset, bind_accessory
            anchor = "R_Ring1_J" if "_fng_" in name else "Head_J"
            owner = next((r for r in rigs if anchor in r.data.bones), None)
            if owner:
                source = parts[owner["bp_slot"]]
                variant = source.split("_")[2]
                offset = accessory_offset(name,variant,cache,exe,pak)
                bind_accessory(objects,owner,source,anchor,offset)
            else:
                print(f"No attachment bone {anchor} for {name}", flush=True)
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
                if not material or material.get("bp_diffuse"):
                    continue
                original = re.sub(r"\.\d{3}$", "", material.name)
                definitions = asset_index(cache).get(os.path.normcase(original + ".mat"), ())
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
    bpy.context.scene["bp_part_packages"] = json.dumps(packages)
    bpy.context.scene["bp_part_meshes"] = json.dumps(parts)
    if inner_mesh:
        bpy.context.scene["bp_replaced_inner_mesh"] = inner_mesh
    bpy.context.scene["bp_appearance"] = json.dumps(appearance, ensure_ascii=False)
    bpy.context.scene["bp_unmatched_slots"] = ", ".join(missing)
    if missing:
        print("Missing character slots: " + ", ".join(missing), flush=True)
    from repair_face import apply as rebuild_face
    if rebuilding_face:
        from face_shape import pose_asset, read_poses
        adjustments = None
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
        orbital = extract([parts[s] for s in ("eye", "brow")], orbital_cache, exe, pak)
        rebuild_face(parts, adjustments, neutral, {s: orbital[parts[s]] for s in ("eye", "brow") if parts[s] in orbital})
    else:
        warn("面部组件不完整，已跳过面部重建")
    from materials import apply as restore_materials
    selected = prepare_textures(appearance, parts, cache, export_texture)
    restore_materials(export_texture)
    from save_colors import apply_colors
    from lash_mask import apply as cut_lashes
    from clothing_fit import covered_stockings, covered_underwear, mask_covered_cloth
    from assemble import join_character
    from part_presets import load_part_presets
    from hair_shader import bind_height
    for obj in bpy.context.scene.objects:
        if obj.type == "MESH" and obj.get("bp_slot") == "hair":
            bind_height(obj)
    presets = load_part_presets(parts, cache, exe, pak, costume_packages)
    from hair_palette import load_hair_tables
    hair_tables = load_hair_tables(cache, exe, pak) if {"hair", "eye", "brow"}.intersection(parts) else {}
    from save_colors import load_game_palette
    eye_rows = load_game_palette(cache, exe, pak)
    apply_colors(appearance, presets, hair_tables, eye_rows, parts.get("hair"))
    from makeup import apply as apply_makeup
    apply_makeup(appearance, cache, export_texture, exe, pak)
    cut_lashes(appearance)
    covered_socks = covered_stockings(bpy.context.scene)
    covered_cloth = covered_underwear(bpy.context.scene, replacement)
    from skin_boundaries import smooth_body_seams
    smooth_body_seams(bpy.context.scene)
    from character_outline import mark_surfaces, add_outline_switch, count_outline_faces
    mark_surfaces(bpy.context.scene)
    body = join_character()
    body["bp_covered_inner_cloth_faces"] = int(covered_cloth)
    if covered_socks:
        mask_covered_cloth(body, "bp_covered_sock", "鞋筒遮挡袜子")
        print(f"Shoe-covered stocking faces: {covered_socks}", flush=True)
    if covered_cloth:
        print(f"{replacement} replaces underwear: {covered_cloth} cloth faces hidden", flush=True)
        mask_covered_cloth(body)
    outlines_enabled = os.environ.get("BP_OUTLINE", "0") == "1"
    add_outline_switch(body, outlines_enabled)
    from body_shape import apply_shape
    apply_shape(body, appearance, parts, cache, exe, pak)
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
    if outlines_enabled and visible_outlines == 0:
        warn("已选择描边，但最终网格没有可显示的游戏描边面")
    elif not outlines_enabled and visible_outlines:
        warn("描边已关闭，但求值后的网格仍有描边面")
    print(f"Native outline faces: {visible_outlines} enabled / {outline_faces} available", flush=True)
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
            space.shading.studiolight_intensity = 0.7
            space.overlay.show_relationship_lines = False
    materials_used = {m.name: json.loads(m["bp_color_record"]) for m in body.data.materials
                      if m and "bp_color_record" in m}
    report = {"pak_version": cache.name, "meshes": mesh_paths, "part_packages": packages, "materials": materials_used,
              "outlines": {"enabled": outlines_enabled, "available_faces": outline_faces,
                           "evaluated_faces": visible_outlines},
              "selected_textures": selected,
              "warnings": sorted(quality_notes)}
    bpy.context.scene["bp_export_report"] = json.dumps(report, ensure_ascii=False, sort_keys=True)
    bpy.ops.file.pack_all()
    import datetime
    folder = STUDIO_HOME / "output"
    folder.mkdir(exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    outline_label = "outline-on" if outlines_enabled else "outline-off"
    dest = folder / f"{save.stem}-{timestamp}-{outline_label}.blend"
    saved = bpy.ops.wm.save_as_mainfile(filepath=str(dest))
    if "FINISHED" not in saved or not dest.is_file():
        raise RuntimeError(f"Blender could not save {dest}")
    if os.environ.get("BP_STUDIO_GUI") == "1":
        print("BP_STUDIO_MODEL " + json.dumps({"path": str(dest.resolve()), "warnings": report["warnings"]}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    if os.environ.get("BP_STUDIO_GUI") == "1":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
    run(Path(sys.argv[sys.argv.index("--")+1]))
