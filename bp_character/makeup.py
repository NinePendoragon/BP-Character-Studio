"""Build facial layers from the game's makeup database and separate color tables."""
from bp_assets.paths import material_asset, unique_asset, warn
import colorsys
import re
import struct
from bp_assets.part_presets import fname, names_from_header


SLOTS = (("makeup_condition", "Condition"), ("makeup_paint1", "Paint1"),
         ("makeup_paint2", "Paint2"), ("makeup_lip", "Lip"))


def color_rows(asset, field="EyeColorTable"):
    names = names_from_header(asset.read_bytes())
    data = asset.with_suffix(".uexp").read_bytes()
    start = data.index(fname(names,field)+fname(names,"ArrayProperty"))
    size, = struct.unpack_from("<i",data,start+16)
    array = data[start+33:start+33+size]
    count, = struct.unpack_from("<i",array)
    base = (fname(names,"BaseColor")+fname(names,"StructProperty")+struct.pack("<ii",16,0)
            +fname(names,"LinearColor")+bytes(17))
    matches = list(re.finditer(re.escape(base),array))
    if len(matches) != count:
        raise ValueError(f"Incomplete {field}")
    rows = []
    for i, match in enumerate(matches):
        row = array[match.end():matches[i+1].start() if i+1<count else len(array)]
        limits = {}
        for axis in ("Saturation","Value"):
            for suffix in ("Min","Max","Puls","Minus"):
                integral = suffix in ("Min","Max")
                tag = (fname(names,axis+suffix)+fname(names,"IntProperty" if integral else "FloatProperty")
                       +struct.pack("<ii",4,0)+bytes(1))
                limits[axis+suffix], = struct.unpack_from("<i" if integral else "<f",row,row.index(tag)+len(tag))
        rows.append((struct.unpack_from("<3f",row),limits))
    return rows


def row_color(part, rows, field="parts_color", *, limit_steps=True):
    index = part.get(field+"_id")
    if not isinstance(index,int) or not 0 <= index < len(rows):
        return None
    rgb, params = rows[index]
    h,s,v = colorsys.rgb_to_hsv(*rgb)
    def adjust(axis, base, setting):
        step = max(params[axis+"Min"], min(params[axis+"Max"], setting)) if limit_steps else setting
        return max(0,min(1,base + step * params[axis+("Puls" if step >= 0 else "Minus")]))
    return colorsys.hsv_to_rgb(h,adjust("Saturation",s,part.get(field+"_s",0)),
                               adjust("Value",v,part.get(field+"_v",0)))


def swatch_index(part):
    # Skin and scar palettes each have nine hues, seven values and a reserved row.
    hue, value = part.get("parts_color_id"), part.get("parts_color_v", 0)
    if isinstance(hue, int) and isinstance(value, int) and 0 <= hue < 9 and 0 <= value < 7:
        return hue * 7 + value
    return None


def layers(appearance, rows, table, scar_rows=()):
    from bp_character.makeup_mapping import Mapping
    for slot, role in SLOTS:
        part = appearance.get(slot) or {}
        part_name = (part.get("parts_name") or "").casefold()
        if part_name in ("", "none") or part_name.endswith("_def"):
            continue
        if role == "Condition":
            index = swatch_index(part)
            rgb = scar_rows[index][0] if index is not None and index < len(scar_rows) else None
        else:
            rgb = row_color(part, rows)
        if rgb is None:
            warn(f"妆容 {part_name} 无法解析存档配色")
            continue
        row = table.get(part_name)
        if row is not None:
            asset, mapping = row.mask, row.mapping
        else:
            m = re.fullmatch(r"([fm])_(lip|pnt)_(\d{2}|epd)_(\d{3})", part_name)
            if not m:
                warn(f"妆容表缺少 {part_name}，无法确定贴图及投影")
                continue
            sex, kind, family, number = m.groups()
            prefix = sex.upper() if kind == "lip" or family == "02" else "C"
            asset = f"{prefix}000_fmk_{kind}_{family}_{number}_MSK"
            mapping = Mapping()
            warn(f"妆容 {part_name} 缺少投影参数，已使用原始脸部 UV")
        if asset:
            yield role, asset, rgb, bool(part.get("parts_mirror")), mapping
        else:
            warn(f"妆容 {part_name} 未指定遮罩")


def mask_path(cache, asset):
    if asset.startswith("/Game/"):
        path = cache / (asset.lstrip("/") + ".tga")
        return path if path.is_file() else None
    return unique_asset(cache, asset + ".tga")


def apply(appearance, cache, export, exe, pak):
    import bpy
    names = {slot: ((appearance.get(slot) or {}).get("parts_name") or "").lower()
             for slot, _ in SLOTS}
    active = {slot for slot, name in names.items() if name not in ("", "none") and not name.endswith("_def")}
    if not active:
        return {}
    manager = unique_asset(cache / "part-presets", "BP_CharaCreateColorManager.uasset", companion=".uexp")
    if not manager:
        warn("缺少妆容颜色表，未能还原所选妆容")
        return {}
    def palette(field):
        try:
            return color_rows(manager, field)
        except (ValueError, OSError, struct.error) as exc:
            warn(f"妆容颜色表 {field} 无法读取：{exc}")
            return []
    rows = palette("EyeColorTable") if active - {"makeup_condition"} else []
    scar_rows = palette("ScarColorTable") if "makeup_condition" in active else []
    from bp_character.makeup_mapping import bind_coordinates, bind_fade, projection_node, read_table
    from bp_lighting.materials import material_scalar
    from bp_assets.part_presets import extract
    table = {}
    asset = extract(["DT_MakeupDB"], cache/"part-presets", exe, pak).get("DT_MakeupDB")
    if asset:
        try:
            table = read_table(asset)
        except (ValueError, OSError, struct.error) as exc:
            warn(f"妆容投影表无法读取：{exc}")
    selected = []
    for role, asset, rgb, mirror, mapping in layers(appearance, rows, table, scar_rows):
        path = mask_path(cache, asset)
        if path is None:
            export(asset)
            path = mask_path(cache, asset)
            if path is None and asset.startswith("/Game/"):
                export(asset.rsplit("/", 1)[-1])
                path = mask_path(cache, asset)
        if path:
            selected.append((role, path, rgb, mirror, mapping))
            if mapping.projected and role != "Lip":
                print(f"{role} {asset}: head projection, scale={mapping.scale:g}, "
                      f"offset=({mapping.offset_x:g}, {mapping.offset_z:g})", flush=True)
        else:
            warn(f"缺少妆容遮罩：{asset}.tga")
    if not selected:
        return {}
    applied = {}
    scene = bpy.context.scene
    from bp_character.assemble import head_rig
    body = head_rig(scene)
    pivot = (body.matrix_world @ body.data.bones["Head_J"].matrix_local).translation
    faces = [obj for obj in scene.objects if obj.type == "MESH" and
             obj.get("bp_slot") in {"face_surface", "head_back", "face"} and obj.data.uv_layers]
    if any(mapping.projected and role != "Lip" for role, _, _, _, mapping in selected):
        bind_coordinates(faces, pivot)
    mats = {m for obj in faces for m in obj.data.materials if m and m.name.startswith("M_CH_skin_")}
    for mat in mats:
        props = material_asset(cache, mat.name, ".props.txt")
        if not props:
            continue
        definitions = props.read_text(errors="replace")
        tree = mat.node_tree
        shader = next(n for n in tree.nodes if n.type=="BSDF_PRINCIPLED")
        socket = shader.inputs["Base Color"]
        for role, path, rgb, mirror, mapping in selected:
            if f"Name={role}Mask " not in definitions or not socket.links:
                continue
            source = socket.links[0].from_socket
            tex = tree.nodes.new("ShaderNodeTexImage")
            tex.label = role+"Mask"
            tex.image = bpy.data.images.load(str(path),check_existing=True)
            tex.image.colorspace_settings.name = "Non-Color"
            if mapping.projected and role != "Lip":
                height = material_scalar(mat.name, "MakeUpProjHeight", 5)
                radius = material_scalar(mat.name, "MakeUpProjRadius", 10)
                vertical = material_scalar(mat.name, "PaintProjScaleV", 1)
                if radius <= 0:
                    raise ValueError("Invalid face projection radius")
                coords = projection_node(tree, height, radius, vertical, mapping, mirror)
                tex.extension = "CLIP"
                mat["bp_"+role+"UV"] = "head projection"
            else:
                uv = tree.nodes.new("ShaderNodeUVMap")
                uv.uv_map = "UVMap"
                coords = uv.outputs["UV"]
                if mirror:
                    flip = tree.nodes.new("ShaderNodeVectorMath")
                    flip.operation = "MULTIPLY_ADD"
                    flip.inputs[1].default_value = (-1,1,1)
                    flip.inputs[2].default_value = (1,0,0)
                    tree.links.new(coords, flip.inputs[0])
                    coords = flip.outputs[0]
                mat["bp_"+role+"UV"] = uv.uv_map
            tree.links.new(coords, tex.inputs["Vector"])
            mix = tree.nodes.new("ShaderNodeMixRGB")
            mix.label = role+"Color"
            tree.links.new(source,mix.inputs[1])
            weight = tex.outputs["Color"]
            fade = material_scalar(mat.name, role+"Fade", 0) if role != "Lip" else 0
            if fade:
                for obj in faces:
                    if mat in list(obj.data.materials):
                        bind_fade(obj.data)
                attr = tree.nodes.new("ShaderNodeAttribute")
                attr.attribute_name = "bp_makeup_fade"
                strength = tree.nodes.new("ShaderNodeMath")
                strength.operation = "MULTIPLY_ADD"
                tree.links.new(attr.outputs["Fac"], strength.inputs[0])
                strength.inputs[1].default_value = fade
                strength.inputs[2].default_value = 1-fade
                product = tree.nodes.new("ShaderNodeMath")
                product.operation = "MULTIPLY"
                tree.links.new(weight, product.inputs[0])
                tree.links.new(strength.outputs[0], product.inputs[1])
                weight = product.outputs[0]
            tree.links.new(weight,mix.inputs[0])
            mix.inputs[2].default_value = (*rgb,1)
            tree.links.new(mix.outputs[0],socket)
            mat["bp_"+role+"Color"] = list(rgb)
            applied[role] = {"mask": path.relative_to(cache).as_posix(), "color": rgb,
                             "mirror": mirror, "uv": mat["bp_"+role+"UV"]}
    for role, path, *_ in selected:
        if role not in applied:
            warn(f"妆容 {path.stem} 未能绑定到面部材质")
    return applied
