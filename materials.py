"""Restore exported BP textures after all replacement meshes have been created."""
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
from paths import CACHE, material_asset, unique_asset, warn
PARAM = re.compile(r"ParameterInfo\s*=\s*\{\s*Name=([^ }]+)\s*\}\s*ParameterValue\s*=\s*Texture2D'(/Game/[^']+)'")
ROLES = {"BaseColorTexture": "Base Color", "DiffuseMap": "Diffuse fallback", "IdMask": "Dye mask", "HighlightTexture": "Highlight mask", "SpecularMap": "Specular mask"}


def clothing_layers(name, fetch_missing=None):
    """Follow garment instance overrides only, stopping before shared shader defaults."""
    for props in material_chain(name):
        yield props
        npc = re.search(r"^Parent = [^']+'(/Game/Character/Enpc/[\w-]+/Material/[\w-]+)[.']", props, re.M)
        if npc:
            # An NPC variant may only override a swatch. Its parent owns the maps.
            path = CACHE / (npc[1].lstrip("/") + ".props.txt")
            if fetch_missing and not path.is_file():
                fetch_missing(npc[1], path)
        elif not re.search(r"^Parent = [^']+'/Game/Character/Creation/[^/]+/"
                           r"(?:Upper|Lower|Gloves|Shoes|Hat|Underwear|Accessory)/", props, re.M):
            break


def hair_extension(name):
    """Only HairExte surfaces follow hair colors. Buckles and ribbons keep their own palette."""
    return any(re.search(r"^Parent = [^']+'/Game/Character/Material/MI_CH_AvatarHairExte\.", p, re.M)
               for p in clothing_layers(name))


def textures(name, fetch_missing=None):
    refs = {}
    seen = set()
    for props in clothing_layers(name, fetch_missing):
        entries = PARAM.findall(props)
        for key, asset in entries:
            if key in seen:
                continue
            if key in ROLES or (key == "MatCap" and material_switch(name, "EnableMatCap")):
                path = CACHE / (asset.split(".", 1)[0].lstrip("/") + ".tga")
                if fetch_missing and not path.is_file():
                    fetch_missing(asset.split(".", 1)[0], path)
                if path.is_file():
                    refs.setdefault(ROLES.get(key, key), set()).add(path)
                else:
                    warn(f"{name} 缺少 {key} 贴图：{path.relative_to(CACHE).as_posix()}")
        seen.update(key for key, _ in entries)
    result = {role: paths.pop() for role, paths in refs.items() if len(paths) == 1}
    fallback = result.pop("Diffuse fallback", None)
    if (fallback and fallback.stem.upper().endswith("_DI") and "Base Color" in result
            and fallback != result["Base Color"]):
        result["Packed detail"] = fallback
    if fallback and "Base Color" not in result:
        result["Base Color"] = fallback
    if "Base Color" not in result:
        mat = material_asset(CACHE, name, ".mat")
        if mat and (image := diffuse_texture(mat, CACHE)):
            result["Base Color"] = image
    return result


def diffuse_texture(mat, root):
    """Resolve a UModel diffuse texture without guessing between duplicate filenames."""
    matches = set()
    for line in mat.read_text(errors="replace").splitlines():
        if line.startswith("Diffuse="):
            image = unique_asset(root, line[8:].strip() + ".tga")
            if image:
                matches.add(image)
    return matches.pop() if len(matches) == 1 else None


def material_chain(material):
    seen = set()
    path = material_asset(CACHE, material, ".props.txt")
    while path and path.is_file() and path not in seen:
        seen.add(path)
        props = path.read_text(errors="replace")
        yield props
        parent = re.search(r"^Parent = [^']+'([^']+)'", props, re.M)
        if not parent:
            break
        package = parent[1].split(".", 1)[0]
        if package.startswith(("/Game/", "/Engine/")):
            path = CACHE / (package.lstrip("/") + ".props.txt")
        else:
            path = unique_asset(CACHE, parent[1].rsplit(".", 1)[-1] + ".props.txt")


def material_switch(name, key):
    for props in material_chain(name):
        for block in re.findall(r"StaticSwitchParameters\[\d+\]\s*=\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}", props):
            if (re.search(r"Name=" + re.escape(key) + r"(?=\s|})", block)
                    and re.search(r"bOverride\s*=\s*true", block)):
                return bool(re.search(r"Value\s*=\s*true", block))
    return False


def npc_garment(name):
    source = material_asset(CACHE, name, ".props.txt") or material_asset(CACHE, name, ".mat")
    return bool(source and source.is_relative_to(CACHE / "Game/Character/Enpc")
                and re.search(r"_(?:bdu|bdl|cloak|hair_hat)_", source.name, re.I)
                and "_skin_" not in source.name.lower())


def npc_dye_channel(name, maps):
    """Only repurposed NPC clothing with a real ID texture uses its own dye regions."""
    if not {"Base Color", "Dye mask"} <= maps.keys() or not npc_garment(name):
        return None
    # Default solid masks have no black region. Otherwise black is the main fabric.
    return {"default_red_id": 1, "default_green_id": 2, "default_blue_id": 3}.get(
        Path(maps["Dye mask"]).stem.lower(), 0)


def npc_fabric_base(name, maps, authored=None):
    """ENPC armor with no usable dye regions stores its colors in the D texture."""
    if "Base Color" not in maps:
        return False
    # GCA ex02 binds a black placeholder ID and an all-zero DI blue channel.
    # The painted S_D texture is the only source of colour in this case.
    placeholder = ("Dye mask" in maps and Path(maps["Dye mask"]).stem.lower() == "default_id"
                   and Path(maps["Base Color"]).stem.lower().endswith("_s_d"))
    if "Dye mask" in maps and not placeholder:
        return False
    for props in clothing_layers(name):
        if not placeholder and any(key == "IdMask" for key, _ in PARAM.findall(props)):
            return False  # A missing texture file is not a fixed-color material.
        if re.search(r"^Parent = [^']+'/Game/Character/Material/MI_CH_Enpc(?:Armor(?:Outer)?|CostumeP?)\.",
                     props, re.M):
            return True
    # A diffuse-only NPC export has no swatch. Costume 0 would multiply it by grey.
    return not placeholder and authored == {} and npc_garment(name)


def has_upper_shader(name):
    families = [match[1] for props in material_chain(name)
                if (match := re.search(r"^Parent = [^']+'/Game/Character/Material/MI_CH_Avatar(\w+)\.", props, re.M))]
    # Repacked NPC apparel sometimes uses AvatarSkin with CustomBaseColor.
    # Restrict this to explicit NPC instances. Player skin, eyes and lashes
    # share ancestors but need their own color and lighting paths.
    if families and families[0] == "Skin":
        source = material_asset(CACHE, name, ".props.txt")
        return bool(source and source.is_relative_to(CACHE / "Game/Character/Enpc")
                    and material_switch(name, "CustomBaseColor"))
    # Keep the established armor variants. For the newly verified Costume
    # shader, exclude specializations with their own compiled pass.
    return bool(families and families[0] == "Costume") or any(
        family in {"Armor", "ArmorOuter", "Outer", "OuterP"} for family in families)


def upper_matcap(tree, shader, base, maps, material):
    """Camera-space overlay from the AvatarArmor variant, masked by SP red."""
    import bpy

    def sample(role):
        image = bpy.data.images.load(str(maps[role]), check_existing=True)
        tex = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.image == image), None)
        if tex is None:
            tex = tree.nodes.new("ShaderNodeTexImage")
            tex.image = image
        return tex

    def gamma(color, power):
        node = tree.nodes.new("ShaderNodeGamma")
        node.inputs["Gamma"].default_value = power
        tree.links.new(color, node.inputs["Color"])
        return node.outputs[0]

    normal = tree.nodes.new("ShaderNodeVectorTransform")
    normal.vector_type = "NORMAL"
    normal.convert_from = "WORLD"
    normal.convert_to = "CAMERA"
    geometry = tree.nodes.new("ShaderNodeNewGeometry")
    tree.links.new(geometry.outputs["Normal"], normal.inputs[0])
    uv = tree.nodes.new("ShaderNodeVectorMath")
    uv.operation = "MULTIPLY_ADD"
    uv.inputs[1].default_value = (0.5, 0.5, 0)
    uv.inputs[2].default_value = (0.5, 0.5, 0)
    tree.links.new(normal.outputs[0], uv.inputs[0])
    cap = sample("MatCap")
    cap.extension = "EXTEND"
    tree.links.new(uv.outputs[0], cap.inputs["Vector"])
    gain = tree.nodes.new("ShaderNodeVectorMath")
    gain.operation = "SCALE"
    gain.inputs["Scale"].default_value = material_scalar(material, "MatCapIntensity", 1.0)
    tree.links.new(cap.outputs["Color"], gain.inputs[0])
    overlay = tree.nodes.new("ShaderNodeMixRGB")
    overlay.blend_type = "OVERLAY"
    overlay.inputs[0].default_value = 1
    tree.links.new(gamma(base.outputs["Color"], 1 / 2.2), overlay.inputs[1])
    tree.links.new(gamma(gain.outputs[0], 1 / 2.2), overlay.inputs[2])
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(sample("Specular mask").outputs["Color"], channels.inputs[0])
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.label = "Game armor MatCap · SP red"
    tree.links.new(channels.outputs["Red"], mix.inputs[0])
    tree.links.new(base.outputs["Color"], mix.inputs[1])
    tree.links.new(gamma(overlay.outputs[0], 2.2), mix.inputs[2])
    tree.links.new(mix.outputs[0], shader.inputs["Base Color"])


def wedding_skirt(mesh, mat, maps):
    """Distinguish the long skirt from the shoulder frills sharing its material name."""
    if not re.fullmatch(r"M_CH_F000_bdu_jun_000_0[14]_outer(?:\.\d+)?", mat.name, re.I):
        return False
    detail = maps.get("Packed detail")
    if not detail or detail.stem.lower() != "f000_jun_000_01_upper_di":
        return False
    # Both LOD0 dresses have 12,585 skirt triangles and 10,834 shoulder
    # triangles. Slot order and Blender's material suffix are not stable.
    indices = {i for i, m in enumerate(mesh.materials) if m == mat}
    return sum(p.material_index in indices for p in mesh.polygons) == 12585


def upper_shadow_detail(tree, maps, material, vertex_color):
    """Build the material's light mask for both EEVEE and the VRChat atlas."""
    import bpy
    from toon_lighting import DETAIL, avatar_family
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(maps["Packed detail"]), check_existing=True)
    tex.image.colorspace_settings.name = "Non-Color"
    tex.image.alpha_mode = "CHANNEL_PACKED"
    packed = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(tex.outputs["Color"], packed.inputs[0])
    ao = packed.outputs["Red"]
    if vertex_color:
        vertex = tree.nodes.new("ShaderNodeVertexColor")
        vertex.layer_name = vertex_color
        channels = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(vertex.outputs["Color"], channels.inputs[0])
        product = tree.nodes.new("ShaderNodeMath")
        product.operation = "MULTIPLY"
        tree.links.new(ao, product.inputs[0])
        tree.links.new(channels.outputs["Blue"], product.inputs[1])
        ao = product.outputs[0]
    # Plain tights bake the original skirt's underside into DI. When a
    # pair is worn alone, keep dynamic lighting and release just that AO.
    base = maps.get("Base Color")
    instance = bpy.data.materials.get(material) if "_socks" in material.lower() else None
    if instance and instance.get("bp_sock_side") and base and base.stem.lower() == "default_white_d":
        waist = tree.nodes.new("ShaderNodeAttribute")
        waist.attribute_name = "bp_stocking_waist"
        visible = tree.nodes.new("ShaderNodeMath")
        visible.operation = "MAXIMUM"
        tree.links.new(ao, visible.inputs[0])
        tree.links.new(waist.outputs["Fac"], visible.inputs[1])
        ao = visible.outputs[0]
    threshold = material_scalar(material, "AOThreshold", 0.5)
    gate = tree.nodes.new("ShaderNodeMapRange")
    gate.clamp = True
    gate.inputs["From Min"].default_value = threshold - 0.5 / 255
    gate.inputs["From Max"].default_value = threshold + 0.5 / 255
    tree.links.new(ao, gate.inputs["Value"])
    # These SM5 material families write the occlusion test to o3.w and
    # the distance-scaled green channel separately to o5.y. Feeding green
    # into the palette weight darkens even fully sunlit cloth.
    if avatar_family(material) in {"Armor", "ArmorOuter", "Costume", "Outer", "OuterP", "Stockings"}:
        gate.name = DETAIL
        gate.label = "Fabric occlusion · DI red × vertex blue"
        return
    # Preserve the existing path for other shaders, including blended accessories.
    visibility = tree.nodes.new("ShaderNodeMath")
    visibility.operation = "MULTIPLY"
    tree.links.new(gate.outputs[0], visibility.inputs[0])
    tree.links.new(packed.outputs["Green"], visibility.inputs[1])
    visibility.name = DETAIL


def material_double_sided(material, fallback):
    for props in material_chain(material):
        override = re.search(r"^\s*bOverride_TwoSided = (true|false)$", props, re.M)
        if override and override[1] == "false":
            continue
        value = re.search(r"^\s*TwoSided = (true|false)$", props, re.M)
        if value:
            return value[1] == "true"
    return fallback


def material_scalar(material, key, fallback):
    number = r"([-+.\deE]+)"
    for props in material_chain(material):
        override = re.search(r"Name="+key+r"\s*\}\s*ParameterValue\s*=\s*"+number, props)
        default = re.search(r"Value\s*=\s*"+number+r"(?:,\s*|\s+)Name\s*=\s*"+re.escape(key)+r"(?=,|\s|})", props)
        if override or default:
            return float((override or default)[1])
    return fallback


def glasses_parameters(name):
    """Read the game's translucent lens instance, including clear lenses inheriting A=0."""
    chain = list(material_chain(name))
    if not any(re.search(r"^Parent = [^']+'/Game/Character/Material/M_CH_Glasses\.M_CH_Glasses'", p, re.M)
               for p in chain):
        return None
    blend = next((m[1] for p in chain if (m := re.search(r"\bBlendMode\s*=\s*(\w+)", p))), None)
    if blend != "BLEND_Translucent":
        return None
    vector = r"\{\s*R=([-+.\deE]+),\s*G=([-+.\deE]+),\s*B=([-+.\deE]+),\s*A=([-+.\deE]+)\s*\}"
    tint = None
    mask = None
    for props in chain:
        if tint is None:
            match = (re.search(r"Name=BaseColor_Black\s*\}\s*ParameterValue\s*=\s*" + vector, props)
                     or re.search(r"Value\s*=\s*" + vector + r"\s*Name\s*=\s*BaseColor_Black\b", props))
            if match:
                tint = tuple(map(float, match.groups()))
        if mask is None:
            mask = next((ref for key, ref in PARAM.findall(props) if key == "LensTexture"), None)
            default = re.search(r"Texture\s*=\s*Texture2D'(/Game/[^']+)'\s*Name\s*=\s*LensTexture\b", props)
            if not mask and default:
                mask = default[1]
    if tint is None:
        # The common clear instance doesn't override the parent's transparent black.
        tint = (0., 0., 0., 0.)
    return dict(tint=tint, mask=mask, scale=material_scalar(name, "LensScale", 0.5),
                offset=material_scalar(name, "LensOffset", -0.5),
                intensity=material_scalar(name, "SpecularIntensity", 1.),
                power=material_scalar(name, "SpecularPower", 10.))


def apply_glasses(mat, lens, fetch_missing):
    """Preserve the lens surface and its separate reflection mask without darkening the frame."""
    import bpy
    import json
    import math
    mat.use_nodes = True
    tree = mat.node_tree
    shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    mat.surface_render_method = "BLENDED"
    mat.use_backface_culling = not material_double_sided(mat.name, False)
    mat.use_backface_culling_shadow = mat.use_backface_culling
    mat.show_transparent_back = False
    mat.diffuse_color = lens["tint"]
    # Convert the authored specular exponent to an approximate microfacet width.
    roughness = math.sqrt(2 / (2 + max(0., lens["power"])))
    for key, value in (("Base Color", lens["tint"]), ("Alpha", lens["tint"][3]),
                       ("Metallic", 0.), ("Roughness", roughness),
                       ("Specular IOR Level", lens["intensity"])):
        socket = shader.inputs[key]
        for link in list(socket.links):
            tree.links.remove(link)
        socket.default_value = value
    mat["bp_glasses"] = json.dumps(lens)
    if not lens["mask"]:
        return
    ref = lens["mask"].split(".", 1)[0]
    path = CACHE / (ref.lstrip("/") + ".tga")
    if not path.is_file():
        fetch_missing(ref, path)
    if not path.is_file():
        warn(f"{mat.name}：缺少镜片反光贴图，沿用半透明底色")
        return

    # Cooked materials expose the texture and controls but not the expression graph.
    # Approximate its horizontal sweep using the camera-space reflection azimuth.
    def node(kind, x, y):
        n = tree.nodes.new("ShaderNode" + kind)
        n.location = (x, y)
        return n
    link = tree.links.new
    coords = node("TexCoord", -1500, -340)
    camera = node("VectorTransform", -1300, -340)
    camera.vector_type = "VECTOR"
    camera.convert_from, camera.convert_to = "WORLD", "CAMERA"
    link(coords.outputs["Reflection"], camera.inputs[0])
    xyz = node("SeparateXYZ", -1100, -340)
    link(camera.outputs[0], xyz.inputs[0])
    angle = node("Math", -910, -340)
    angle.operation = "ARCTAN2"
    link(xyz.outputs["X"], angle.inputs[0])
    link(xyz.outputs["Z"], angle.inputs[1])
    sweep = node("Math", -720, -340)
    sweep.operation = "MULTIPLY_ADD"
    link(angle.outputs[0], sweep.inputs[0])
    sweep.inputs[1].default_value = lens["scale"] * 1.8 / math.tau
    sweep.inputs[2].default_value = lens["offset"]
    mask = node("TexImage", -520, -340)
    mask.label = "BP LensTexture"
    mask.image = bpy.data.images.load(str(path), check_existing=True)
    mask.image.colorspace_settings.name = "Non-Color"
    link(sweep.outputs[0], mask.inputs["Vector"])
    # Keep the reflection visible on fully clear lenses too.
    glint = node("Emission", -200, -450)
    glint.inputs["Strength"].default_value = 0.16 * lens["intensity"]
    link(mask.outputs["Color"], glint.inputs["Color"])
    add = node("AddShader", 180, 150)
    link(shader.outputs[0], add.inputs[0])
    link(glint.outputs[0], add.inputs[1])
    out = tree.get_output_node("ALL")
    out.location = (400, 150)
    link(add.outputs[0], out.inputs["Surface"])


def skin_mask_colorspace(path, exe, pak):
    """Read Texture2D's sRGB override from the same cooked package as the mask."""
    from part_presets import extract, names_from_header
    from player_parts import properties
    import struct

    folder = CACHE / "texture-settings"
    folder.mkdir(exist_ok=True)
    package = "/" + path.relative_to(CACHE).with_suffix("").as_posix()
    try:
        asset = extract([package], folder, exe, pak).get(package)
        if asset:
            names = names_from_header(asset.read_bytes())
            fields, _ = properties(names, asset.with_suffix(".uexp").read_bytes())
            # UE Texture2D inherits sRGB=true when the serialized tag is absent.
            value = fields.get("SRGB", ("BoolProperty", b"\x01"))
            if value in (("BoolProperty", b"\x00"), ("BoolProperty", b"\x01")):
                return "sRGB" if value[1][0] else "Non-Color"
    except (OSError, ValueError, IndexError, struct.error) as exc:
        warn(f"{path.name}：无法读取游戏高光贴图设置（{exc}）")
    warn(f"{path.name}：缺少高光贴图颜色空间，沿用线性采样")
    return "Non-Color"


def attach_specular(tree, shader, node, material_name, *, costume=False):
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(node.outputs["Color"], channels.inputs[0])
    signal = channels.outputs["Green"]
    if not costume:
        roughness = material_scalar(material_name, "Roughness", None)
        if roughness is not None:
            shader.inputs["Roughness"].default_value = roughness
    intensity = material_scalar(material_name, "SpecularIntensity", 1.0)
    if intensity != 1.0:
        gain = tree.nodes.new("ShaderNodeMath")
        gain.operation = "MULTIPLY"
        gain.use_clamp = True
        tree.links.new(signal, gain.inputs[0])
        gain.inputs[1].default_value = intensity
        signal = gain.outputs[0]
    tree.links.new(signal, shader.inputs["Specular IOR Level"])


def apply_outer_cutout(mat, shader):
    """AvatarOuterP uses the SP alpha test before the opaque fabric pass."""
    tree = mat.node_tree
    mask = next((n for n in tree.nodes if n.label == "BP Specular mask" and n.image), None)
    if not mask or not material_switch(mat.name, "PunchThrough"):
        return
    threshold = material_scalar(mat.name, "PunchThroughThreshold", .8)
    mat["bp_outer_cutoff"] = threshold
    below = tree.nodes.new("ShaderNodeMath")
    below.operation = "LESS_THAN"
    below.label = "SP alpha below PunchThroughThreshold"
    below.inputs[1].default_value = threshold
    tree.links.new(mask.outputs["Alpha"], below.inputs[0])
    coverage = tree.nodes.new("ShaderNodeMath")
    coverage.operation = "SUBTRACT"
    coverage.inputs[0].default_value = 1.
    tree.links.new(below.outputs[0], coverage.inputs[1])
    tree.links.new(coverage.outputs[0], shader.inputs["Alpha"])


def accessory_effects(name, family):
    from bp_lighting.iris_material import emission_color
    blend = family in {"CostumeBlend", "WeaponBlend"}
    opacity = material_scalar(name, "Opacity", 1.) if blend else 1.
    def glow(key):
        strength = max(0., material_scalar(name, key + "Strength", 1.))
        return [v * strength for v in emission_color(name, key + "Color")]
    return dict(blend=blend, opacity=min(1., max(0., opacity)),
                glow=glow("Emissive"), glow2=glow("Emissive2"))


def apply_accessory_effects(mat, shader, family):
    import json
    effects = accessory_effects(mat.name, family)
    if effects["blend"]:
        mat.surface_render_method = "BLENDED"
        mat.show_transparent_back = False
        alpha = shader.inputs["Alpha"]
        for link in list(alpha.links):
            mat.node_tree.links.remove(link)
        alpha.default_value = effects["opacity"]
    tree = mat.node_tree
    mask = next((n for n in tree.nodes if n.label == "BP Specular mask"), None)
    # Face veils and bridal lace share the same shader, even in different
    # wardrobe slots. Their opaque trim may share the exact same SP map.
    if (family == "CostumeBlend" and mask and mask.image
            and material_switch(mat.name, "PunchThrough")):
        coverage = tree.nodes.new("ShaderNodeMath")
        coverage.label = "Fabric coverage · SP alpha × opacity"
        coverage.operation = "MULTIPLY"
        coverage.use_clamp = True
        tree.links.new(mask.outputs["Alpha"], coverage.inputs[0])
        coverage.inputs[1].default_value = effects["opacity"]
        tree.links.new(coverage.outputs[0], shader.inputs["Alpha"])
        mat.use_backface_culling = True
        effects["punchThrough"] = True
    if mask and (any(effects["glow"]) or any(effects["glow2"])):
        # SP red/green drive MatCap/specular. Keep the two emissive masks independent.
        separate = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(mask.outputs["Color"], separate.inputs[0])
        total = tree.nodes.new("ShaderNodeVectorMath")
        total.operation = "ADD"
        total.label = "Accessory emission"
        for i, (key, signal) in enumerate((("glow", separate.outputs["Blue"]), ("glow2", mask.outputs["Alpha"]))):
            tint = tree.nodes.new("ShaderNodeVectorMath")
            tint.operation = "SCALE"
            tint.inputs[0].default_value = effects[key]
            tree.links.new(signal, tint.inputs["Scale"])
            tree.links.new(tint.outputs[0], total.inputs[i])
        tree.links.new(total.outputs[0], shader.inputs["Emission Color"])
        shader.inputs["Emission Strength"].default_value = 1.
    elif not effects["blend"]:
        return
    mat["bp_accessory_effects"] = json.dumps(effects)


def apply_face_detail(mat, maps, *, ear=None):
    """The face shader's DI blue channel controls where skin tint replaces base D."""
    import bpy
    detail = maps.get("Packed detail")
    if not detail or not maps.get("Base Color"):
        return
    tree = mat.node_tree
    shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    target = shader.inputs["Base Color"]
    if not target.links:
        return
    dyed = target.links[0].from_socket
    def sample(path):
        image = bpy.data.images.load(str(path), check_existing=True)
        tex = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.image == image), None)
        if tex is None:
            tex = tree.nodes.new("ShaderNodeTexImage")
            tex.image = image
        return tex
    packed = sample(detail)
    packed.image.alpha_mode = "CHANNEL_PACKED"
    packed.image.colorspace_settings.name = "Non-Color"
    if ear is not None:
        from ear_post import ear_outputs
        ear_outputs(mat, ear, packed)
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(packed.outputs["Color"], channels.inputs[0])
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.label = "Face DI blue - tint coverage"
    tree.links.new(channels.outputs["Blue"], mix.inputs[0])
    base = sample(maps["Base Color"]).outputs["Color"]
    # A face with a painted base still needs the nose island. Only the
    # eyelid and eyebrow ink fallback depends on the white placeholder.
    white = maps["Base Color"].stem.casefold() == "default_white_d"
    if ear is None or white:
        regions = tree.nodes.new("ShaderNodeAttribute")
        regions.attribute_name = "bp_face_regions"
        masks = tree.nodes.new("ShaderNodeSeparateXYZ")
        masks.name = "BP facial patches"
        tree.links.new(regions.outputs["Vector"], masks.inputs[0])
    ink = None
    if white:
        from bp_character.face_outline import outline_material
        ink = outline_material("M_CH_Outline_nose_C000", material_chain("M_CH_Outline_nose_C000"))
        if ink is not None:
            # Blender has no BP toon composition pass. Use the native face ink
            # for the crease on the detached lid only; respect authored diffuse maps.
            fold = tree.nodes.new("ShaderNodeMixRGB")
            fold.label = "Upper lid · facial ink / skin"
            fold.inputs[1].default_value = ink["pbrMetallicRoughness"]["baseColorFactor"]
            tree.links.new(channels.outputs["Green"], fold.inputs[0])
            tree.links.new(dyed, fold.inputs[2])
            local = tree.nodes.new("ShaderNodeMixRGB")
            local.label = "Upper lid · original eye island"
            tree.links.new(masks.outputs["X"], local.inputs[0])
            tree.links.new(base, local.inputs[1])
            tree.links.new(fold.outputs[0], local.inputs[2])
            base = local.outputs[0]
    tree.links.new(base, mix.inputs[1])
    tree.links.new(dyed, mix.inputs[2])
    result = mix.outputs[0]
    if ink is not None:
        # AvatarFace writes DI.a > .5 to the post-outline keep channel.
        # Composite the crease locally in Blender without altering coverage.
        keep = tree.nodes.new("ShaderNodeMath")
        keep.operation = "GREATER_THAN"
        tree.links.new(packed.outputs["Alpha"], keep.inputs[0])
        keep.inputs[1].default_value = .5
        line = tree.nodes.new("ShaderNodeMixRGB")
        line.label = "Inner brow · DI keep"
        line.inputs[1].default_value = fold.inputs[1].default_value
        tree.links.new(keep.outputs[0], line.inputs[0])
        tree.links.new(result, line.inputs[2])
        local = tree.nodes.new("ShaderNodeMixRGB")
        tree.links.new(masks.outputs["Z"], local.inputs[0])
        tree.links.new(result, local.inputs[1])
        tree.links.new(line.outputs[0], local.inputs[2])
        result = local.outputs[0]
    tree.links.new(result, target)


def apply(export_texture=None, *, skin_mask_space=None):
    import bpy
    attempted = set()
    def fetch_missing(ref, expected):
        if export_texture and ref not in attempted:
            attempted.add(ref)
            export_texture(ref)
            if not expected.is_file():
                export_texture(expected.stem.removesuffix(".props"))

    accessories = {m for o in bpy.context.scene.objects if o.type == "MESH"
                   for m in o.data.materials if m and
                   (o.get("bp_slot", "").startswith("accessory") or m.get("bp_embedded_accessory"))}
    costumes = {m for o in bpy.context.scene.objects if o.type == "MESH"
                and (o.get("bp_slot") in {"upper","lower","shoes","gloves","underwear","underwear_upper","hat"}
                     or o.get("bp_slot","").startswith("accessory"))
                for m in o.data.materials if m and "_skin_" not in m.name.lower()}
    costumes.update(m for m in accessories if m.get("bp_embedded_accessory") and "_skin_" not in m.name.lower())
    used = {m for o in bpy.context.scene.objects if o.type == "MESH" and o.get("bp_slot")
            for m in o.data.materials if m}
    # Image color space belongs to the shared Texture2D. A costume can
    # reference the same SP as skin and the set below has no fixed order.
    skin_spaces = {}
    for mat in used:
        name = mat.name
        if "outline" in name.lower():
            continue
        if mat in accessories:
            lens = glasses_parameters(name)
            if lens:
                apply_glasses(mat, lens, fetch_missing)
                continue
        visible_texture = None
        maps = textures(name, fetch_missing)
        if not maps:
            continue
        mat.use_nodes = True
        tree = mat.node_tree
        shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if shader is None:
            continue
        if mat in costumes:
            roughness = material_scalar(name, "Roughness", 0.5)
            for socket, value in (("Metallic", 0.0), ("Roughness", roughness),
                                  ("Specular IOR Level", 0.5)):
                target = shader.inputs[socket]
                for link in list(target.links):
                    tree.links.remove(link)
                target.default_value = value
        for role, path in maps.items():
            if role == "MatCap":
                continue  # The armor surface creates this color sampler after the dye bake.
            image = bpy.data.images.load(str(path), check_existing=True)
            node = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.image == image), None)
            if node is None:
                node = tree.nodes.new("ShaderNodeTexImage")
                node.image = image
            node.label = "BP " + role
            if role == "Base Color":
                visible_texture = node
                tree.links.new(node.outputs["Color"], shader.inputs["Base Color"])
            else:
                image.colorspace_settings.name = "Non-Color"
                if role == "Specular mask" and (mat in costumes or "_skin_" in name.lower()):
                    image.alpha_mode = "CHANNEL_PACKED"
                    if skin_mask_space and "_skin_" in name.lower():
                        skin_spaces[image] = skin_mask_space(path)
                    attach_specular(tree, shader, node, name, costume=mat in costumes)
                node.location = (-600, -300 if role == "Dye mask" else -600)
        if visible_texture is not None:
            mat.node_tree.nodes.active = visible_texture
        if mat in accessories or mat in costumes:
            from toon_lighting import avatar_family
            family = avatar_family(name)
            if family == "OuterP":
                apply_outer_cutout(mat, shader)
            if family == "CostumeBlend" or (mat in accessories and family in {
                    "Costume", "Armor", "Outer", "CostumeP", "WeaponBlend"}):
                mat["bp_accessory_family"] = family
                apply_accessory_effects(mat, shader, family)
    for image, space in skin_spaces.items():
        image.colorspace_settings.name = space
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                area.spaces.active.shading.type = "SOLID"


if __name__ == "__main__":
    import bpy
    from datetime import datetime
    apply()
    bpy.ops.file.pack_all()
    path = Path(bpy.data.filepath)
    bpy.ops.wm.save_as_mainfile(filepath=str(path.with_stem(path.stem + "-materials-" + datetime.now().strftime("%H%M%S%f"))))
