"""Resolve saved color selections against the game's shared linear RGB tables."""
import colorsys
import json
import re
import struct
from pathlib import Path
from bp_assets.paths import iris_texture_stem, ROOT, CACHE, selected_texture, warn
from bp_lighting.materials import clothing_layers, hair_extension, npc_dye_channel, npc_fabric_base, textures
from bp_assets.part_presets import color_label

PALETTE = json.loads((ROOT / "game-palette.json").read_text())


def load_game_palette(cache, exe, pak):
    from bp_assets.part_presets import extract, fname, names_from_header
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
    from bp_character.makeup import color_rows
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
VECTOR = re.compile(r"Name=(BaseColor|ShadowColor)_(Black|Red|Green|Blue)\s*\}\s*ParameterValue\s*=\s*"
                    r"\{\s*R=([\d.eE+-]+),\s*G=([\d.eE+-]+),\s*B=([\d.eE+-]+)")


def skin_rgb(part):
    from bp_character.makeup import swatch_index
    index = swatch_index(part)
    return PALETTE["skin"].get(str(index)) if index is not None else None


def authored_colors(name):
    colors = {}
    for props in clothing_layers(name):
        for kind, key, *rgb in VECTOR.findall(props):
            if kind == "BaseColor":
                colors.setdefault(key, tuple(map(float, rgb)))
    return colors


def authored_hat_hair(name, maps):
    """A wig can bring its own hair colors and a separate cloth headband."""
    if not ({"Base Color", "Dye mask"} <= maps.keys()
            and maps["Base Color"].stem.lower().endswith("_di")
            and maps["Dye mask"].stem.lower() == "default_id"):
        return None
    colors = {}
    for props in clothing_layers(name):
        for kind, key, *rgb in VECTOR.findall(props):
            if key == "Black":
                colors.setdefault(kind, tuple(map(float, rgb)))
        if re.search(r"^Parent = [^']+'/Game/Character/Material/MI_CH_AvatarHair\.", props, re.M):
            if "BaseColor" in colors and "ShadowColor" in colors:
                return colors["BaseColor"], colors["ShadowColor"]
            break
    return None


def garment_region(slot, material, part_name, mesh="", occupied=()):
    """Classify the imported material, keeping independent linings and hosiery separate."""
    name = re.sub(r"\.\d{3,}$", "", material.lower())
    part = part_name.lower()
    if not part:
        return None
    if slot.startswith("accessory"):
        # Slots already own their imported materials. Several parts reuse a
        # sibling's mesh or spell 001 as 100 in their material names.
        family = re.fullmatch(r"(acc_[a-z0-9]+_[a-z0-9]+)_\d+_\d+", part)
        if family and "_" + family[1] + "_" in name:
            return "main"
        return "main" if "_" + part + "_" in name + "_" else None
    # The female Edel 06 outer panel is named 076 in the game, but shares
    # the 06 upper D, DI and ID textures. Keep the actual asset name for lookup.
    if (slot == "upper" and part == "bdu_pkt_001_06"
            and name == "m_ch_f000_bdu_pkt_001_076_out"
            and (not mesh or mesh.lower() == "sk_ch_f000_bdu_pkt_001_06")):
        return "main"
    # Use the actual selected mesh as well as the save key (high heels,
    # underwear aliases and alternate body meshes can have different names).
    stems = {part}
    if slot == "underwear_upper" and part.startswith("udu_"):
        # The paired top often uses the lower item's material name.
        stems.add("udp_" + part[4:])
    ref = re.fullmatch(r"sk_ch_[fm]\d{3}_(.+)", mesh.lower())
    if ref:
        stems.add(ref[1])
    stems = {re.sub(r"_hl_*$", "", stem) for stem in stems}
    # A dress can own the skirt, shoes or gloves. Keep separate equipment
    # independent, even if two slots use the same costume family.
    for target, prefix in (("lower", "bdl_"), ("gloves", "glv_"), ("shoes", "sho_")):
        if target in occupied:
            stems.update(prefix + k[4:] for k in tuple(stems) if k.startswith(("bdu_", "bdl_")))
    for stem in stems:
        if name.endswith("_" + stem + "_socks"):
            return "stocking"
        if re.search("_" + re.escape(stem) + r"(?:_hl_*)?(?:_out|_outer|_[ab])?$", name):
            return "main"
    return None


def adjusted_ink(rgb, part, ranges):
    saturation = part.get("parts_color_s", 0)
    value = part.get("parts_color_v", 0)
    if not (saturation or value):
        return rgb
    index = part.get("parts_color_id")
    if not isinstance(index, int) or not 0 <= index < len(ranges):
        warn(f"{part.get('parts_name')}：色号 {index} 缺少染色调整范围，保留预设色")
        return rgb
    lo_s, hi_s, lo_v, hi_v = ranges[index]
    h, s, v = colorsys.rgb_to_hsv(*rgb)
    def slider(step, current, low, high):
        if not step:
            return current
        if not isinstance(step, (int, float)) or not -4 <= step <= 4:
            warn(f"{part.get('parts_name')}：染色档位 {step} 超出范围，保留该项预设值")
            return current
        return low + (high - low) * (step + 4) / 8
    return colorsys.hsv_to_rgb(h, slider(saturation, s, lo_s, hi_s), slider(value, v, lo_v, hi_v))


def wig_colors(authored, part, palette, ranges):
    """The solid black ID selects the first swatch of the hat, including its sliders."""
    index = part.get("parts_color_id", 0)
    preset = palette.get(color_label(index)) if index else None
    if not preset:
        return (*authored, "authored wig base and shadow")
    base, shade = authored
    dye = adjusted_ink(preset[0], part, ranges)
    # The costume table has no hair shadow row. Preserve the authored shading ratio.
    shadow = tuple(d * s / c if c else d for d, s, c in zip(dye, shade, base))
    return dye, shadow, f"wig hat preset {color_label(index)} (relative shadow)"


def undyed_material(part, authored, preset, primary):
    if (not authored or part.get("parts_color_id") != 0 or part.get("parts_color_s")
            or part.get("parts_color_v")):
        return False
    if all(k in authored for k in CHANNELS):
        return True
    # A material may only override channels its ID texture actually uses.
    # The all-white Default row is neutral, even if only one channel is painted.
    return bool(primary and preset and all(tuple(rgb) == (1., 1., 1.) for rgb in preset))


def costume_inks(part, authored, preset, primary, ranges=()):
    if undyed_material(part, authored, preset, primary):
        return [authored.get(k, (1., 1., 1.)) for k in CHANNELS]
    if primary and preset:
        # UE preset slots 1..4 correspond to black, blue, green, red mask regions.
        black, blue, green, red = preset
        # The independent trim swatches have no slider range of their own.
        return [adjusted_ink(black, part, ranges), red, green, blue]
    if not primary and authored:
        return [authored.get(k, (1., 1., 1.)) for k in CHANNELS]
    main = PALETTE["costume"].get(str(part.get("parts_color_id")))
    if main is not None:
        main = adjusted_ink(main, part, ranges)
    use_defaults = part.get("parts_color_id")==0 or not primary
    return [authored.get(k, main) if use_defaults or k!="Black" else main for k in CHANNELS]


def npc_stocking_inks(name, maps, authored, appearance):
    """Approximate the sheer NPC stocking over the saved skin, independently of the coat."""
    mask = maps.get("Dye mask")
    if not mask or mask.stem.lower() != "common02_f_socks_id" or "Red" not in authored:
        return None
    for props in clothing_layers(name):
        if "/Game/Character/Material/MI_CH_AvatarStockings." not in props:
            continue
        opacity = re.search(r"Name=StockingsOpacity\s*\}\s*ParameterValue\s*=\s*([\d.eE+-]+)", props)
        skin = skin_rgb(appearance["skin"]) if appearance.get("skin") else None
        if opacity and skin is not None:
            alpha = max(0., min(1., float(opacity[1])))
            return [tuple(s + (d - s) * alpha for s,d in zip(skin, authored.get(k, skin)))
                    for k in CHANNELS]
    return None


def fabric_inks(part, authored, palette, primary, ranges, stocking, sock, mod_fabric, maps,
                fixed_base=False, npc_channel=None, sheer_inks=None):
    """Identical dye resolution for a full export and a color-only fitting-room refresh."""
    color_id = part.get("parts_color_id", 0)
    if sheer_inks is not None:
        return sheer_inks, False
    # The GCA outfit's single swatch belongs to the cape. Its other painted
    # textures include the white gloves, shoe panels, metalwork and dark suit.
    if fixed_base and not sock and Path(maps["Base Color"]).stem.lower() in {
            "gca_000_upper_s_d", "gca_000_lower_s_d"}:
        return [(1., 1., 1.)] * 4, False
    if npc_channel is not None and not sock:
        # The replaced player's presets describe a different outfit. Keep the NPC's
        # trim and let both saved and preview dyes change only the fabric region.
        inks = [authored.get(key, (1., 1., 1.)) for key in CHANNELS]
        if color_id and (rgb := PALETTE["costume"].get(str(color_id))):
            inks[npc_channel] = adjusted_ink(rgb, part, ranges)
        return inks, False
    if color_id and (sock or (mod_fabric and part.get("studio_tint") and
                              (fixed_base or not primary or "Dye mask" not in maps))):
        rgb = PALETTE["costume"].get(str(color_id))
        if rgb:
            return [adjusted_ink(rgb, part, ranges)] * 4, True
    if fixed_base and not sock:
        # No ID mask means no dye regions, not full coverage of BaseColor_Black.
        return [(1., 1., 1.)] * 4, False
    preset = palette.get(color_label(color_id))
    if sock:
        # An independent sock must not inherit the parent outfit's dye.
        inks = costume_inks(part, authored, None, False, ranges)
    else:
        inks = costume_inks(part, authored, preset, primary, ranges)
        if stocking and preset and color_id:
            inks[1] = preset[3]
    return inks, False


def refresh_fabric(appearance, changed, recipes):
    """Update the image used by both toon passes without replacing nodes or rejoining meshes."""
    import numpy as np
    from bp_lighting.dye_textures import bake
    if not changed or not changed.issubset(recipes):
        return False
    for slot in changed:
        part = appearance["studio_socks"][slot] if slot.startswith("sock") else appearance[slot]
        for mat, args, game_upper in recipes[slot]:
            if mat is None or not mat.node_tree or "BP dyed texture" not in mat.node_tree.nodes:
                return False
            inks, override = fabric_inks(part, **args)
            if inks[0] is None:
                return False
            rgb = np.asarray([v or inks[0] for v in inks], dtype=np.float32)
            if not bake(mat, args["maps"], rgb, game_upper=game_upper, outfit=True, pixels_only=True, preview=True,
                        fabric_tint=override):
                return False
            mat.diffuse_color = (*inks[0], mat.diffuse_color[3])
    return True


def apply_colors(a, presets, hair_tables, eye_rows, hair_mesh=None, *, meshes=None, occupied_by=None, preview_dyes=None):
    import bpy
    import numpy as np
    from bp_lighting.dye_textures import bake
    from bp_assets.part_presets import costume_ranges
    ranges = costume_ranges(CACHE)
    meshes = meshes or {}
    occupied_by = occupied_by or {}
    has_wig = False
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
            if "outline" in lower or lower.startswith("dummy_material_"):
                continue
            if mat.get("bp_glasses"):
                lens = json.loads(mat["bp_glasses"])
                mat["bp_color_source"] = "M_CH_Glasses"
                mat["bp_color_record"] = json.dumps({"source": "M_CH_Glasses", "colors": [lens["tint"][:3]],
                                                     "opacity": lens["tint"][3], "maps": {"LensTexture": lens["mask"]}})
                mat["bp_saved_tint"] = True
                continue
            maps = textures(name)
            embedded = bool(mat.get("bp_embedded_accessory"))
            accessory = embedded or slot.startswith("accessory")
            extension = accessory and hair_extension(name)
            wig = authored_hat_hair(name, maps) if slot == "hat" else None
            hair = (slot == "hair" and not embedded) or extension or wig is not None
            part = a.get(slot, {})
            eye = re.search(r"_eye_([lr])_", lower)
            shadow = None
            source = "save palette (approximate)"
            details = {}
            recipe = None
            fixed_base = False
            if eye:
                part = a["eye_left" if eye[1]=="l" else "eye_right"]
                iris = re.fullmatch(r"[fm]_Iris_(\d+)", part["parts_name"], re.I)
                if iris:
                    for role, suffix in (("Base Color","D"),("Dye mask","ID")):
                        path = selected_texture(CACHE, f"{iris_texture_stem(iris[1])}_{suffix}", "Eye")
                        if path:
                            maps[role] = path
                source = "saved iris HSV, game mask order Black/Blue/Green/Red"
                from bp_lighting.iris_material import iris_inks
                inks = iris_inks(part, eye_rows)
            elif slot == "face_surface" and ("eyelash" in lower or "_brw_" in lower):
                from bp_character.lash_mask import feature_color
                feature = "eyelash" if "eyelash" in lower else "eyebrow"
                rgb = feature_color(a, feature, hair_tables)
                inks = [rgb] * 4
                source = feature + " saved hair channel and independent brightness"
            elif "skin" in lower:
                base = skin_rgb(a["skin"])
                source = "skin hue/brightness table"
                authored = authored_colors(name)
                inks = [base] + [authored.get(k,base) for k in CHANNELS[1:]]
            elif wig:
                # AvatarHair DI channels encode lighting, not fabric RGB.
                # A black default ID has no player streak or gradient regions.
                has_wig = True
                mat["bp_solid_wig"] = True
                base, shade, source = wig_colors(wig, part, presets.get(slot, {}), ranges)
                inks, shadow = [base] * 4, [shade] * 4
                details.update(region="wig", color_id=part.get("parts_color_id", 0),
                               saturation=part.get("parts_color_s", 0), value=part.get("parts_color_v", 0))
            elif hair:
                from bp_lighting.hair_palette import hair_channels
                if extension:
                    from bp_lighting.hair_shader import bind_coordinates
                    if not obj.data.attributes.get("bp_hair_bind_cm"):
                        bind_coordinates(obj)
                    part = a.get("hair", {})
                    details["region"] = "HairExte"
                    # A blank SP is shared by costume surfaces, not a hair highlight atlas.
                    if maps.get("Highlight mask") and maps["Highlight mask"].stem.lower() == "default_sp":
                        maps.pop("Highlight mask")
                inks = [tint(part,"hair",f"parts_color_{i}") for i in (1,2,3,1)]
                if hair_tables:
                    base = hair_channels(hair_tables,part,"HairBaseColorLUT")
                    shadow = hair_channels(hair_tables,part,"HairShadowColorLUT")
                    if base and shadow:
                        inks = base
                        source = "game hair LUT and channel adjustments"
            elif embedded:
                authored = authored_colors(name)
                inks = [authored.get(k, (1., 1., 1.)) for k in CHANNELS]
                source = "embedded accessory material"
                details["region"] = "fixed"
            elif slot in {"upper","lower","gloves","shoes","underwear","underwear_upper","hat"} or slot.startswith("accessory"):
                part_name = part.get("parts_name","").lower()
                region = garment_region(slot, lower, part_name, meshes.get(slot, ""), occupied_by.get(slot, ()))
                primary = region == "main"
                color_id = part.get("parts_color_id")
                label = color_label(color_id)
                details = {"color_id": color_id, "region": region or "independent",
                           "material_id": part.get("parts_material_id", 0),
                           "variant": mat.get("bp_material_variant"),
                           "saturation": part.get("parts_color_s", 0), "value": part.get("parts_color_v", 0)}
                palette = presets.get(slot, {})
                preset = palette.get(label)
                authored = authored_colors(name)
                if slot.startswith("accessory") and authored and (
                        not palette or all(tuple(rgb) == (1., 1., 1.)
                                           for row in palette.values() for rgb in row)):
                    # Fixed-color and material-set-only items have no paint
                    # table or a placeholder table of identical white rows.
                    primary = False
                    details["region"] = "fixed"
                if undyed_material(part, authored, preset, primary):
                    source = "authored undyed material"
                elif primary and preset:
                    source = f"part preset {label}"
                    if part.get("parts_color_s") or part.get("parts_color_v"):
                        source += " (HSV sliders)"
                elif authored and (color_id == 0 or not primary):
                    source = "authored material channels"
                mask = maps.get("Dye mask")
                stocking = bool(region == "stocking" and mask and mask.stem.lower() == "default_red_id")
                if stocking and preset and color_id:
                    source = f"stocking red mask: part preset {label}"
                sock = mat.get("bp_sock_side")
                if sock:
                    part = json.loads(mat["bp_sock_dye"])
                fixed_base = not sock and npc_fabric_base(name, maps, authored)
                npc_channel = None if sock or fixed_base else npc_dye_channel(name, maps)
                sheer = npc_stocking_inks(name, maps, authored, a) if npc_channel is not None else None
                if sheer is not None:
                    # GCA's lower DI belongs to the boots, not the stocking's colour mask.
                    maps.pop("Packed detail", None)
                recipe = dict(authored=authored, palette=palette, primary=primary, ranges=ranges,
                              stocking=stocking, sock=bool(sock), mod_fabric="skin" not in lower,
                              maps=maps, fixed_base=fixed_base, npc_channel=npc_channel, sheer_inks=sheer)
                inks, override = fabric_inks(part, **recipe)
                if sheer is not None:
                    source = "NPC stocking over saved skin (approximate)"
                    details["region"] = "stocking"
                elif npc_channel is not None:
                    source = "NPC masked dye" if color_id else "NPC material channels"
                    details["region"] = CHANNELS[npc_channel]
                if fixed_base:
                    source = "NPC base color texture"
                    details["region"] = "fixed"
                if override or sock:
                    details.update(color_id=part["parts_color_id"], saturation=part["parts_color_s"],
                                   value=part["parts_color_v"], region=sock or "wardrobe")
                    source = "wardrobe fabric tint" if override else "stocking material"
                    if override and fixed_base and maps["Base Color"].stem.lower() == "gca_000_cloak_s_d":
                        source = "GCA cloak red fabric"
                        details["region"] = "cloak"
            else:
                continue
            if shadow:
                for channel, color in zip(CHANNELS, shadow):
                    mat[f"bp_hair_shadow_{channel}"] = list(color)
            if inks[0] is None:
                warn(f"{name}：无法解析存档选定的配色")
                continue
            if "approximate" in source:
                warn(f"{name}：使用近似配色")
            effects = json.loads(mat.get("bp_accessory_effects", "{}"))
            if effects:
                details["effects"] = effects
            rgb = (*inks[0], effects.get("opacity", 1.))
            mat.diffuse_color = rgb
            if "Base Color" in maps:
                strands = maps["Base Color"].stem.upper().endswith("_DI")
                hair_mask = hair and "Dye mask" in maps and (strands or extension)
                grad_name = None
                if hair_mask and strands and not wig:
                    grad_name = re.fullmatch(r"[fm]_hairgradation_(\d+)", a.get("hair_gradation_parts_name", ""), re.I)
                gradient = selected_texture(CACHE, f"C000_gra_{grad_name[1]}_MASK", "Hair") if grad_name else None
                from bp_lighting.materials import has_upper_shader, wedding_skirt
                outfit = (slot in {"upper", "lower", "gloves", "shoes", "hat", "underwear", "underwear_upper"} or accessory) and "skin" not in lower and not hair
                game_upper = outfit and (fixed_base
                                         or (recipe is not None and recipe["npc_channel"] is not None)
                                         or ({"Dye mask", "Packed detail"} <= maps.keys() and has_upper_shader(name))
                                         or mat.get("bp_accessory_family") == "CostumeBlend"
                                         or (accessory and mat.get("bp_accessory_family")))
                baked = bake(mat,maps,np.asarray([v or inks[0] for v in inks],dtype=np.float32),
                     preview=preview_dyes is not None,
                     tint_from_mask=hair_mask, gradient=gradient,
                     hair_mesh=meshes.get(slot) if extension else hair_mesh,
                     hair_transform=np.array(obj.matrix_world) if extension and gradient else None,
                     highlight_uv=(obj.data.uv_layers[1].name if hair_mask and len(obj.data.uv_layers)>1 else ""),
                     height_setting=a.get("hair_gradation_height", 170.0),
                     range_setting=a.get("hair_gradation_range", 15.0),
                     shadows=shadow if hair_mask else None,
                     switches=(0,0,0,0) if wig else a.get("hair_mesh_switch", (0,0,0,0)), iris=bool(eye),
                     game_upper=game_upper, fabric_tint=bool(recipe and override),
                     skirt=slot == "upper" and game_upper and wedding_skirt(obj.data, mat, maps),
                     vertex_color=(obj.data.color_attributes[0].name if game_upper and obj.data.color_attributes else ""),
                     outfit=outfit)
                if preview_dyes is not None and recipe and outfit and baked:
                    dye_slot = sock or slot
                    if slot == "underwear_upper" and a.get("underwear") and part.get("parts_name") == (
                            "udu_" + a["underwear"].get("parts_name", "")[4:]):
                        dye_slot = "underwear"
                    preview_dyes.setdefault(dye_slot, []).append((mat, recipe, game_upper))
                if not baked:
                    warn(f"{name}：未能烘焙染色贴图")
                elif source == "GCA cloak red fabric":
                    mat["bp_albedo_method"] = "NPC D with red cloak recolored"
                elif fixed_base:
                    mat["bp_albedo_method"] = "NPC D × wardrobe tint" if override else "NPC D"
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
                from bp_lighting.materials import apply_face_detail
                apply_face_detail(mat, maps, ear=ear_materials.get(mat))
            mat["bp_color_record"] = json.dumps({
                **details, "source": source, "colors": [[float(value) for value in ink] if ink is not None else None for ink in inks],
                "maps": {role: path.relative_to(CACHE).as_posix() for role, path in maps.items()}
            }, sort_keys=True)
            mat["bp_color_source"] = source
            mat["bp_saved_tint"] = True
    if has_wig and preview_dyes is not None:
        # A fabric-only refresh would update the headband and leave the hair shader stale.
        preview_dyes.pop("hat", None)
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.shading.color_type = "TEXTURE"
                area.spaces.active.overlay.show_bones = False
