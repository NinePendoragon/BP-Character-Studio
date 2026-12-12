"""Restore exported BP textures after all replacement meshes have been created."""
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
from paths import CACHE, unique_asset, warn
PARAM = re.compile(r"ParameterInfo\s*=\s*\{\s*Name=([^ }]+)\s*\}\s*ParameterValue\s*=\s*Texture2D'(/Game/[^']+)'")
ROLES = {"BaseColorTexture": "Base Color", "DiffuseMap": "Diffuse fallback", "IdMask": "Dye mask", "HighlightTexture": "Highlight mask", "SpecularMap": "Specular mask"}


def textures(name, fetch_missing=None):
    refs = {}
    props = unique_asset(CACHE, name + ".props.txt")
    if props:
        for key, asset in PARAM.findall(props.read_text(errors="replace")):
            if key in ROLES or (key == "MatCap" and material_switch(name, "EnableMatCap")):
                path = CACHE / (asset.split(".", 1)[0].lstrip("/") + ".tga")
                if fetch_missing and not path.is_file():
                    fetch_missing(asset.split(".", 1)[0], path)
                if path.is_file():
                    refs.setdefault(ROLES.get(key, key), set()).add(path)
                else:
                    warn(f"{name} 缺少 {key} 贴图：{path.relative_to(CACHE).as_posix()}")
    result = {role: paths.pop() for role, paths in refs.items() if len(paths) == 1}
    fallback = result.pop("Diffuse fallback", None)
    if (fallback and fallback.stem.upper().endswith("_DI") and "Base Color" in result
            and fallback != result["Base Color"]):
        result["Packed detail"] = fallback
    if fallback and "Base Color" not in result:
        result["Base Color"] = fallback
    if "Base Color" not in result:
        matches = set()
        mat = unique_asset(CACHE, name + ".mat")
        if mat:
            for line in mat.read_text(errors="replace").splitlines():
                if line.startswith("Diffuse="):
                    image = unique_asset(CACHE, line[8:].strip() + ".tga")
                    if image:
                        matches.add(image)
        if len(matches) == 1:
            result["Base Color"] = matches.pop()
    return result


def material_chain(material):
    name = re.sub(r"\.\d{3}$", "", material)
    seen = set()
    path = unique_asset(CACHE, name + ".props.txt")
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


def has_upper_shader(name):
    families = [match[1] for props in material_chain(name)
                if (match := re.search(r"^Parent = [^']+'/Game/Character/Material/MI_CH_Avatar(\w+)\.", props, re.M))]
    # Keep the established armor variants. For the newly verified Costume
    # shader, exclude specializations with their own compiled pass.
    return bool(families and families[0] == "Costume") or any(
        family in {"Armor", "ArmorOuter", "Outer"} for family in families)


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


def upper_shadow_detail(tree, maps, material, vertex_color):
    """Use AO and diffuse visibility as inputs to the character shadow table."""
    import bpy
    from toon_lighting import DETAIL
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
    threshold = material_scalar(material, "AOThreshold", 0.5)
    gate = tree.nodes.new("ShaderNodeMapRange")
    gate.clamp = True
    gate.inputs["From Min"].default_value = threshold - 0.5 / 255
    gate.inputs["From Max"].default_value = threshold + 0.5 / 255
    tree.links.new(ao, gate.inputs["Value"])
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
    ink = None
    if maps["Base Color"].stem.casefold() == "default_white_d":
        from face_outline import outline_material
        ink = outline_material("M_CH_Outline_nose_C000", material_chain("M_CH_Outline_nose_C000"))
        if ink is not None:
            # Blender has no BP toon composition pass. Use the native face ink
            # for the crease on the detached lid only; respect authored diffuse maps.
            fold = tree.nodes.new("ShaderNodeMixRGB")
            fold.label = "Upper lid · facial ink / skin"
            fold.inputs[1].default_value = ink["pbrMetallicRoughness"]["baseColorFactor"]
            tree.links.new(channels.outputs["Green"], fold.inputs[0])
            tree.links.new(dyed, fold.inputs[2])
            lid = tree.nodes.new("ShaderNodeAttribute")
            lid.attribute_name = "bp_upper_lid"
            local = tree.nodes.new("ShaderNodeMixRGB")
            local.label = "Upper lid · original eye island"
            tree.links.new(lid.outputs["Fac"], local.inputs[0])
            tree.links.new(base, local.inputs[1])
            tree.links.new(fold.outputs[0], local.inputs[2])
            base = local.outputs[0]
    tree.links.new(base, mix.inputs[1])
    tree.links.new(dyed, mix.inputs[2])
    result = mix.outputs[0]
    if ink is not None:
        # AvatarFace writes DI.a > .5 to the post-outline keep channel.
        # Composite the crease locally in Blender without altering coverage.
        brow = tree.nodes.new("ShaderNodeAttribute")
        brow.attribute_name = "bp_inner_brow"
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
        tree.links.new(brow.outputs["Fac"], local.inputs[0])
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
                export_texture(expected.stem)

    costumes = {m for o in bpy.context.scene.objects if o.type == "MESH"
                and (o.get("bp_slot") in {"upper","lower","shoes","gloves","underwear","hat"}
                     or o.get("bp_slot","").startswith("accessory"))
                for m in o.data.materials if m and "_skin_" not in m.name.lower()}
    used = {m for o in bpy.context.scene.objects if o.type == "MESH" and o.get("bp_slot")
            for m in o.data.materials if m}
    for mat in used:
        name = re.sub(r"\.\d{3}$", "", mat.name)
        if "outline" in name.lower():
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
                        image.colorspace_settings.name = skin_mask_space(path)
                    attach_specular(tree, shader, node, name, costume=mat in costumes)
                node.location = (-600, -300 if role == "Dye mask" else -600)
        if visible_texture is not None:
            mat.node_tree.nodes.active = visible_texture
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
