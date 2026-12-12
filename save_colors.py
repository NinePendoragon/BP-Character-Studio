"""Resolve saved color selections against the game's shared linear RGB tables."""
import colorsys
import json
import re
import struct
from paths import iris_texture_stem, ROOT, CACHE, selected_texture, material_asset, warn
from materials import textures

PALETTE = json.loads((ROOT / "game-palette.json").read_text())


def load_game_palette(cache, exe, pak):
    from part_presets import extract, fname, names_from_header
    folder = cache / "part-presets"
    folder.mkdir(exist_ok=True)
    name = "BP_CharaCreateColorManager"
    asset = extract([name],folder,exe,pak).get(name)
    if asset is None:
        raise ValueError("Game character creation color manager unavailable")
    names = names_from_header(asset.read_bytes())
    data = asset.with_suffix(".uexp").read_bytes()
    tag = (fname(names,"BaseColor")+fname(names,"StructProperty")+struct.pack("<ii",16,0)
           +fname(names,"LinearColor")+bytes(17))
    result = {}
    for group in ("skin","eye","hair","costume"):
        field = group.title()+"ColorTable"
        start = data.index(fname(names,field)+fname(names,"ArrayProperty"))
        size, = struct.unpack_from("<i",data,start+16)
        row = data[start+33:start+33+size]
        count, = struct.unpack_from("<i",row)
        colors = [struct.unpack_from("<3f",row,m.end()) for m in re.finditer(re.escape(tag),row)]
        if not colors or len(colors)!=count:
            raise ValueError(f"Unsupported {field} encoding in {asset.name}")
        result[group] = {str(i):rgb for i,rgb in enumerate(colors)}
    PALETTE.update(result)
    from makeup import color_rows
    return color_rows(asset)


def tint(part, group, field="parts_color"):
    key = str(part.get(field + "_id"))
    color = PALETTE[group].get(key)
    if color is None:
        return None
    h, s, v = colorsys.rgb_to_hsv(*color)
    clamp = lambda x: max(0, min(1, x))
    return colorsys.hsv_to_rgb(h, clamp(s + part.get(field+"_s", 0)/10),
                                 clamp(v + part.get(field+"_v", 0)/10))


CHANNELS = ("Black","Red","Green","Blue")
VECTOR = re.compile(r"Name=BaseColor_(Black|Red|Green|Blue)\s*\}\s*ParameterValue\s*=\s*"
                    r"\{\s*R=([\d.eE+-]+),\s*G=([\d.eE+-]+),\s*B=([\d.eE+-]+)")


def skin_rgb(part):
    # Nine hue rows of seven brightness swatches, followed by a reserved entry.
    hue = part.get("parts_color_id")
    value = part.get("parts_color_v", 0)
    if isinstance(hue, int) and isinstance(value, int) and 0 <= hue < 9 and 0 <= value < 7:
        return PALETTE["skin"].get(str(hue * 7 + value))
    return None


def authored_colors(name):
    props = material_asset(CACHE, name, ".props.txt")
    if props is None:
        return {}
    return {key:tuple(map(float,rgb)) for key,*rgb in VECTOR.findall(props.read_text(errors="replace"))}


def costume_inks(part, authored, preset, primary, ranges=()):
    if (part.get("parts_color_id")==0 and not part.get("parts_color_s")
            and not part.get("parts_color_v") and all(k in authored for k in CHANNELS)):
        return [authored[k] for k in CHANNELS]
    if primary and preset:
        # UE preset slots 1..4 correspond to black, blue, green, red mask regions.
        black, blue, green, red = preset
        color_id = part.get("parts_color_id")
        brightness = part.get("parts_color_v",0)
        if brightness and isinstance(color_id,int) and 0 <= color_id < len(ranges) and -4 <= brightness <= 4:
            low, high = ranges[color_id]
            hue, saturation, _ = colorsys.rgb_to_hsv(*black)
            black = colorsys.hsv_to_rgb(hue, saturation, low+(high-low)*(brightness+4)/8)
        return [black, red, green, blue]
    main = tint(part, "costume")
    use_defaults = part.get("parts_color_id")==0 or not primary
    return [authored.get(k, main) if use_defaults or k!="Black" else main for k in CHANNELS]


def apply_colors(a, presets, hair_tables, eye_rows, hair_mesh=None):
    import bpy
    import numpy as np
    from dye_textures import bake
    from part_presets import costume_ranges
    ranges = costume_ranges(CACHE)
    ear_materials = {mat: obj for obj in bpy.context.scene.objects
                     if obj.type == "MESH" and obj.get("bp_slot") == "head_back"
                     for mat in obj.data.materials if mat}
    for obj in bpy.context.scene.objects:
        slot = obj.get("bp_slot")
        if obj.type != "MESH" or not slot:
            continue
        for mat in obj.data.materials:
            if not mat or mat.get("bp_saved_tint"):
                continue
            name = mat.name
            lower = re.sub(r"\.\d{3}$", "", name).lower()
            if "outline" in lower:
                continue
            maps = textures(name)
            part = a.get(slot, {})
            eye = re.search(r"_eye_([lr])_", lower)
            shadow = None
            source = "save palette (approximate)"
            if eye:
                part = a["eye_left" if eye[1]=="l" else "eye_right"]
                iris = re.fullmatch(r"[fm]_Iris_(\d+)", part["parts_name"], re.I)
                if iris:
                    for role, suffix in (("Base Color","D"),("Dye mask","ID")):
                        path = selected_texture(CACHE, f"{iris_texture_stem(iris[1])}_{suffix}", "Eye")
                        if path:
                            maps[role] = path
                source = "saved iris HSV, game mask order Black/Blue/Green/Red"
                from iris_material import iris_inks
                inks = iris_inks(part, eye_rows)
            elif slot == "face_surface" and ("eyelash" in lower or "_brw_" in lower):
                from lash_mask import feature_color
                feature = "eyelash" if "eyelash" in lower else "eyebrow"
                rgb = feature_color(a, feature, hair_tables)
                inks = [rgb] * 4
                source = feature + " saved hair channel and independent brightness"
            elif "skin" in lower:
                base = skin_rgb(a["skin"])
                source = "skin hue/brightness table"
                authored = authored_colors(name)
                inks = [base] + [authored.get(k,base) for k in CHANNELS[1:]]
            elif slot == "hair":
                from hair_palette import hair_channels
                inks = [tint(part,"hair",f"parts_color_{i}") for i in (1,2,3,1)]
                if hair_tables:
                    base = hair_channels(hair_tables,part,"HairBaseColorLUT")
                    shadow = hair_channels(hair_tables,part,"HairShadowColorLUT")
                    if base and shadow:
                        inks = base
                        for channel, color in zip(CHANNELS,shadow):
                            mat[f"bp_hair_shadow_{channel}"] = list(color)
                        source = "game hair LUT and channel adjustments"
            elif slot in {"upper","lower","gloves","shoes","underwear","hat"} or slot.startswith("accessory"):
                part_name = part.get("parts_name","").lower()
                primary = bool(part_name) and (lower.endswith("_" + part_name) or
                    (slot.startswith("accessory") and ("_" + part_name + "_") in lower))
                color_id = part.get("parts_color_id")
                label = "Default" if color_id == 0 else f"Color{color_id}"
                preset = presets.get(slot,{}).get(label)
                authored = authored_colors(name)
                if (color_id == 0 and not part.get("parts_color_s") and not part.get("parts_color_v")
                        and all(k in authored for k in CHANNELS)):
                    source = "authored undyed material"
                elif primary and preset:
                    source = f"part preset {label}"
                    if part.get("parts_color_s") or part.get("parts_color_v"):
                        source += " (dye adjustments unverified)"
                elif authored and (color_id == 0 or not primary):
                    source = "authored material channels"
                inks = costume_inks(part, authored, preset, primary, ranges)
                # A separate stocking material may share only the garment's red dye region.
                mask = maps.get("Dye mask")
                if (slot == "lower" and part_name and lower.endswith("_"+part_name+"_socks")
                        and mask and mask.stem.lower() == "default_red_id" and preset and color_id != 0):
                    inks[1] = preset[3]
                    source = f"stocking red mask: part preset {label}"
            else:
                continue
            if inks[0] is None:
                warn(f"{name}：无法解析存档选定的配色")
                continue
            if "approximate" in source:
                warn(f"{name}：使用近似配色")
            elif "unverified" in source:
                warn(f"{name}：染色饱和度和明度调整尚未验证")
            rgb = (*inks[0], 1)
            mat.diffuse_color = rgb
            if "Base Color" in maps:
                hair_mask = (slot == "hair" and "Dye mask" in maps
                             and maps["Base Color"].stem.upper().endswith("_DI"))
                grad_name = re.fullmatch(r"[fm]_hairgradation_(\d+)",a.get("hair_gradation_parts_name",""),re.I) if hair_mask else None
                gradient = selected_texture(CACHE, f"C000_gra_{grad_name[1]}_MASK", "Hair") if grad_name else None
                offset = 0.0
                if gradient:
                    props = material_asset(CACHE, name, ".props.txt")
                    if props:
                        setting = re.search(r"Name=BundleHairGradationHeightOffset\s*\}\s*ParameterValue\s*=\s*([-\d.]+)", props.read_text(errors="replace"))
                        if setting:
                            offset = float(setting[1])
                from materials import has_upper_shader
                outfit = (slot in {"upper", "lower", "gloves", "shoes"} or slot.startswith("accessory")) and "skin" not in lower
                game_upper = outfit and {"Dye mask", "Packed detail"} <= maps.keys() and has_upper_shader(name)
                baked = bake(mat,maps,np.asarray([v or inks[0] for v in inks],dtype=np.float32),
                     tint_from_mask=hair_mask, gradient=gradient, hair_mesh=hair_mesh, hair_offset=offset,
                     highlight_uv=(obj.data.uv_layers[1].name if hair_mask and len(obj.data.uv_layers)>1 else ""),
                     height_setting=a.get("hair_gradation_height",0),
                     range_setting=a.get("hair_gradation_range",0),
                     shadows=shadow if hair_mask else None,
                     switches=a.get("hair_mesh_switch", (0,0,0,0)), iris=bool(eye),
                     game_upper=game_upper,
                     vertex_color=(obj.data.color_attributes[0].name if game_upper and obj.data.color_attributes else ""),
                     outfit=outfit)
                if not baked:
                    warn(f"{name}：未能烘焙染色贴图")
                elif game_upper:
                    mat["bp_albedo_method"] = "Game D × lerp(white, ID dye, DI blue)"
                elif outfit and {"Dye mask", "Packed detail"} <= maps.keys():
                    warn(f"{name}：服装细节使用近似混合强度 37%")
            else:
                mat.use_nodes = True
                shader = next((n for n in mat.node_tree.nodes if n.type=="BSDF_PRINCIPLED"),None)
                if shader:
                    shader.inputs["Base Color"].default_value = rgb
            if (slot in {"face_surface", "head_back", "face"} or mat in ear_materials) and "_skin_" in lower:
                from materials import apply_face_detail
                apply_face_detail(mat, maps, ear=ear_materials.get(mat))
            mat["bp_color_record"] = json.dumps({
                "source": source, "colors": [[float(value) for value in ink] if ink is not None else None for ink in inks],
                "maps": {role: path.relative_to(CACHE).as_posix() for role, path in maps.items()}
            }, sort_keys=True)
            mat["bp_color_source"] = source
            mat["bp_saved_tint"] = True
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.shading.color_type = "TEXTURE"
                area.spaces.active.overlay.show_bones = False
