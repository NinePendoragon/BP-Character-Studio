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
from paths import iris_texture_stem, CACHE, umodel


def resolve(a):
    names = set(json.loads((HERE / "mesh-names.json").read_text()))
    sex = {0: "M", 1: "F"}[a["gender"]]
    face = a["face_type"]
    selected = {}
    missing = []
    for slot in ("upper", "lower", "gloves", "shoes", "face", "line", "eye", "nose",
                 "mouth", "brow", "hair", "hat", "underwear", "beard"):
        part = a.get(slot, {}).get("parts_name")
        if not part or part == "None":
            continue
        prefix = sex + "000"
        if slot in {"line", "eye", "nose", "mouth", "brow"}:
            prefix = f"{sex}{face}00"
            part = re.sub(r"_(\d)_", r"_0\1_", part)
        if part == "face_root":
            part = f"fac_{face:03}"
        if slot == "hair":
            part = part.replace("har_f_", "har_").replace("har_m_", "har_")
            for short, full in (("pny","pony"), ("twn","twin"), ("sht","short")):
                part = part.replace(f"har_{short}_", f"har_{full}_")
            if a.get("hair_mirror"):
                part += "_FLP"
        if slot == "underwear":
            part = part.replace("udw_", "udp_", 1)
        mesh = f"SK_CH_{prefix}_{part}"
        if slot == "shoes" and mesh not in names and mesh + "_hl_" in names:
            mesh += "_hl_"
        if slot.startswith("accessory") and mesh not in names:
            mesh = f"SK_CH_C000_{part}"
        if slot.startswith("accessory") and mesh not in names:
            mesh = f"SM_CH_C000_{part}"
        if mesh in names:
            selected[slot] = mesh
        else:
            missing.append(slot)
    head_back = f"SK_CH_{sex}000_hdb_001"
    if head_back in names:
        selected["head_back"] = head_back
    return selected, missing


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


def import_part(asset, slot, *, rebuilding_face=False):
    import bpy
    replaced = rebuilding_face and slot in {"line", "eye", "nose", "mouth", "brow"}
    if asset.suffix.lower() != ".gltf" or slot.startswith("accessory") or replaced:
        bpy.ops.import_scene.gltf(filepath=str(asset))
        return
    import tempfile
    model = json.loads(asset.read_text(encoding="utf-8"))
    from ear_outline import prepare
    has_outline = any(m.get("name", "").lower().startswith("m_ch_outline_") for m in model.get("materials", []))
    restored = has_outline and prepare(model, asset.parent)
    outlines = {i for i, mat in enumerate(model.get("materials", []))
                if mat.get("name", "").lower().startswith("m_ch_outline_")
                and mat["name"].lower() != "m_ch_outline_nose_c000"}
    removed = 0
    for mesh in model["meshes"]:
        primitives = mesh["primitives"]
        surface = [p for p in primitives if p.get("material") not in outlines]
        if surface:
            removed += len(primitives) - len(surface)
            mesh["primitives"] = surface
    if not removed and not restored:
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
        print(f"Excluded {removed} outline section(s) from {slot} ({asset.stem})", flush=True)


def run(save):
    import bpy
    rows = appearances(save)
    if not rows:
        raise ValueError("Expected one character with appearance data in the save")
    if len(rows) > 1:
        import tempfile
        for index, row in enumerate(rows, 1):
            with tempfile.TemporaryDirectory() as folder:
                single = Path(folder) / f"{save.stem}-{index}.json"
                single.write_text(json.dumps({"characreate": row}))
                run(single)
        return
    appearance = rows[0]
    parts, missing = resolve(appearance)
    exe = umodel()
    cache = CACHE
    cache.mkdir(exist_ok=True)
    pak = Path(os.environ.get("BP_PAK_DIR", HERE.parent / "BLUEPROTOCOL/Content/Paks"))
    from paths import pak_key
    key = pak_key(pak.resolve())
    if key:
        os.environ["BP_CHARACTER_KEY"] = key
    from player_parts import resolve_costume
    costume_packages = resolve_costume(appearance, parts, missing, cache, exe, pak)
    from clothing_fit import underwear_coverage
    replacement, omit_inner_mesh = underwear_coverage(costume_packages, cache)
    inner_mesh = None
    if omit_inner_mesh:
        inner_mesh = parts.pop("underwear", None)
        if "underwear" in missing:
            missing.remove("underwear")
        print(f"Equipped clothing occupies the underwear slot: skipping {inner_mesh or costume_packages['underwear']} including its skin", flush=True)
    required_missing = [slot for slot in missing if not slot.startswith("accessory")]
    if required_missing:
        raise ValueError("Unresolved character parts: " + ", ".join(required_missing))
    if not parts:
        raise ValueError("No matching meshes")
    from lash_mask import asset_name as eyelash_asset
    lash = eyelash_asset(appearance)
    if lash and not next(cache.rglob(lash+".tga"), None):
        result = subprocess.run([str(exe), "-export", "-game=ue4.27", "-path="+str(pak),
                                 "-out="+str(cache), *(["-aes="+os.environ["BP_CHARACTER_KEY"]] if os.environ.get("BP_CHARACTER_KEY") else []), lash],
                                cwd=cache, stdout=subprocess.DEVNULL)
        if result.returncode:
            print("Missing eyelash mask:", lash, flush=True)
    for eye in ("eye_left","eye_right"):
        iris = re.fullmatch(r"[fm]_Iris_(\d+)", appearance.get(eye,{}).get("parts_name",""), re.I)
        if iris:
            for suffix in ("D","ID"):
                asset_name = f"{iris_texture_stem(iris[1])}_{suffix}"
                if not next(cache.rglob(asset_name+".tga"),None):
                    result = subprocess.run([str(exe), "-export", "-game=ue4.27", "-path="+str(pak),
                                             "-out="+str(cache), *(["-aes="+os.environ["BP_CHARACTER_KEY"]] if os.environ.get("BP_CHARACTER_KEY") else []), asset_name],
                                            cwd=cache,stdout=subprocess.DEVNULL)
                    if result.returncode:
                        print("Missing iris texture:",asset_name,flush=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    master = None
    rigs = []
    rebuilding_face = {"upper", "line", "eye", "nose", "mouth", "brow"} <= parts.keys()
    for slot, name in parts.items():
        def export_mesh():
            args = [str(exe), "-export", "-gltf", "-game=ue4.27", "-path="+str(pak),
                    "-out="+str(cache), *(["-aes="+os.environ["BP_CHARACTER_KEY"]] if os.environ.get("BP_CHARACTER_KEY") else []), name]
            return subprocess.run(args, cwd=cache, stdout=subprocess.DEVNULL).returncode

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
            asset = next(cache.rglob(name + ".gltf"), None)
            if asset is None:
                if export_mesh():
                    raise RuntimeError("UModel failed on " + slot)
                asset = next(cache.rglob(name + ".gltf"))
        before = set(bpy.data.objects)
        import_part(asset, slot, rebuilding_face=rebuilding_face)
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
                definitions = list(cache.rglob(original + ".mat"))
                diffuse = {line.partition("=")[2].strip()
                           for definition in definitions
                           for line in definition.read_text(errors="replace").splitlines()
                           if line.startswith("Diffuse=")}
                if len(diffuse) != 1:
                    continue
                paths = list(cache.rglob(diffuse.pop() + ".tga"))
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
            asset = pose_asset(appearance, cache, exe, pak)
            if asset:
                adjustments = read_poses(asset)
                bpy.context.scene["bp_face_shape_source"] = asset.stem
            else:
                print("Face angles: selected face has no FacialPoseAssetDfm", flush=True)
        rebuild_face(parts, adjustments)
    else:
        print("Facial rebuild skipped: required source meshes unavailable", flush=True)
    from materials import apply as restore_materials
    restore_materials()
    from save_colors import apply_colors
    from lash_mask import apply as cut_lashes
    from clothing_fit import covered_underwear, mask_covered_cloth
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
    def export_makeup(asset):
        args = [str(exe), "-export", "-game=ue4.27", "-path="+str(pak), "-out="+str(cache)]
        if key:
            args.append("-aes="+key)
        subprocess.run(args+[asset],cwd=cache,stdout=subprocess.DEVNULL,check=False)
    apply_makeup(appearance, cache, export_makeup, exe, pak)
    cut_lashes(appearance)
    covered_cloth = covered_underwear(bpy.context.scene, replacement)
    from skin_boundaries import smooth_body_seams
    smooth_body_seams(bpy.context.scene)
    from character_outline import mark_surfaces, add_outline_switch
    mark_surfaces(bpy.context.scene)
    body = join_character()
    from eyelid_fit import mask_face_overlays
    mask_face_overlays(body)
    body["bp_covered_inner_cloth_faces"] = int(covered_cloth)
    if covered_cloth:
        print(f"{replacement} replaces underwear: {covered_cloth} cloth faces hidden", flush=True)
        mask_covered_cloth(body)
    outlines_enabled = os.environ.get("BP_OUTLINE", "0") == "1"
    add_outline_switch(body, outlines_enabled)
    from body_shape import apply_shape
    apply_shape(body, appearance, parts, cache, exe, pak)
    eevee = bpy.context.scene.eevee
    if 0 < eevee.taa_samples < 64:
        eevee.taa_samples = 64
    # Store a character-sized view in the startup workspace.
    from mathutils import Vector, Euler
    import math
    visible_body = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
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
    bpy.ops.file.pack_all()
    import datetime
    folder = HERE / "output"
    folder.mkdir(exist_ok=True)
    timestamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    outline_label = "outline-on" if outlines_enabled else "outline-off"
    dest = folder / f"{save.stem}-{timestamp}-{outline_label}.blend"
    saved = bpy.ops.wm.save_as_mainfile(filepath=str(dest))
    if "FINISHED" not in saved or not dest.is_file():
        raise RuntimeError(f"Blender could not save {dest}")
    if os.environ.get("BP_STUDIO_GUI") == "1":
        print("BP_STUDIO_MODEL " + json.dumps(str(dest.resolve()), ensure_ascii=True), flush=True)


if __name__ == "__main__":
    if os.environ.get("BP_STUDIO_GUI") == "1":
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
    run(Path(sys.argv[sys.argv.index("--")+1]))
