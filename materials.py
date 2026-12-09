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
            if key in ROLES:
                path = CACHE / (asset.split(".", 1)[0].lstrip("/") + ".tga")
                if fetch_missing and not path.is_file():
                    fetch_missing(asset.split(".", 1)[0], path)
                if path.is_file():
                    refs.setdefault(ROLES[key], set()).add(path)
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


SCALAR = re.compile(r"Name=(Roughness|SpecularIntensity)\s*\}\s*ParameterValue\s*=\s*([-+\d.eE]+)")


def attach_specular(tree, shader, node, material_name, *, costume=False):
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(node.outputs["Color"], channels.inputs[0])
    signal = channels.outputs["Green"]
    if costume:
        # Clothing instances often inherit the specular intensity from their master.
        intensity = material_scalar(material_name, "SpecularIntensity", 1.0)
    else:
        props = unique_asset(CACHE, material_name + ".props.txt")
        params = dict(SCALAR.findall(props.read_text(errors="replace"))) if props else {}
        if "Roughness" in params:
            shader.inputs["Roughness"].default_value = float(params["Roughness"])
        intensity = float(params.get("SpecularIntensity", 1.0))
    if intensity != 1.0:
        gain = tree.nodes.new("ShaderNodeMath")
        gain.operation = "MULTIPLY"
        gain.use_clamp = True
        tree.links.new(signal, gain.inputs[0])
        gain.inputs[1].default_value = intensity
        signal = gain.outputs[0]
    tree.links.new(signal, shader.inputs["Specular IOR Level"])


def apply_face_detail(mat, maps):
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
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(packed.outputs["Color"], channels.inputs[0])
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.label = "Face DI blue - tint coverage"
    tree.links.new(channels.outputs["Blue"], mix.inputs[0])
    tree.links.new(sample(maps["Base Color"]).outputs["Color"], mix.inputs[1])
    tree.links.new(dyed, mix.inputs[2])
    tree.links.new(mix.outputs[0], target)



def apply(export_texture=None):
    import bpy
    attempted = set()
    def fetch_missing(ref, expected):
        if export_texture and ref not in attempted:
            attempted.add(ref)
            export_texture(ref)
            if not expected.is_file():
                export_texture(expected.stem)

    costumes = {m for o in bpy.context.scene.objects if o.type == "MESH"
                and o.get("bp_slot") in {"upper","lower","shoes","gloves","underwear","hat"}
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
