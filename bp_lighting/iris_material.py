"""Rebuild the avatar iris dye and the eye mesh's separate emissive glints."""
import re
import numpy as np

from bp_lighting.dye_textures import linear_to_srgb
from bp_lighting.materials import material_chain, material_scalar


def iris_inks(part, rows):
    from bp_character.makeup import row_color
    # EyeLeft/RightColor1..4 are sent to Black, Blue, Green, Red.
    # The material setter applies the row's signed step and clamps the resulting HSV.
    return [row_color(part, rows, f"parts_color_{i}", limit_steps=False) for i in (1, 4, 3, 2)]


def iris_diffuse(base, mask, inks, coverage):
    # AvatarEye layers Blue, Green, then Red over Black. Their masks overlap.
    color = inks[0]
    for index in (2, 1, 0):
        color = color + mask[..., index:index+1] * (inks[index+1] - color)
    return base[..., :3] * (1 + coverage * (color - 1))


def emission_color(material, key="Emissive2Color"):
    rgb = r"\{\s*R=([-+.\deE]+),\s*G=([-+.\deE]+),\s*B=([-+.\deE]+)"
    for props in material_chain(material):
        match = re.search(r"Name="+key+r"\s*\}\s*ParameterValue\s*=\s*"+rgb, props)
        if not match:
            match = re.search(r"Value\s*=\s*"+rgb+r",[^}]+\}\s*Name = "+key+r"\b", props)
        if match:
            return tuple(map(float, match.groups()))
    return (0, 0, 0)


def bake_iris(mat, maps, inks, base, mask, pixels, width, height):
    import bpy
    detail = maps.get("Packed detail")
    coverage = 1
    if detail:
        image = bpy.data.images.load(str(detail), check_existing=True)
        coverage = pixels(image, True)[..., 2:3]
    diffuse = iris_diffuse(base, mask, inks, coverage)
    mat.use_nodes = True
    tree = mat.node_tree
    shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
    def baked_node(label, rgb):
        image = bpy.data.images.new(label+" "+mat.name, width, height, alpha=True)
        rgba = base.copy()
        rgba[..., :3] = linear_to_srgb(rgb)
        image.colorspace_settings.name = "sRGB"
        image.pixels.foreach_set(rgba.ravel())
        image.update()
        image.pack()
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        node.label = label
        return node
    color = baked_node("BP iris diffuse", diffuse)
    tree.links.new(color.outputs["Color"], shader.inputs["Base Color"])
    spec = maps.get("Specular mask")
    if spec:
        sp = bpy.data.images.load(str(spec), check_existing=True)
        sp.alpha_mode = "CHANNEL_PACKED"
        packed = pixels(sp, True)
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = sp
        separate = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(tex.outputs["Color"], separate.inputs[0])
        tree.links.new(separate.outputs["Green"], shader.inputs["Specular IOR Level"])
        tint = emission_color(mat.name)
        strength = material_scalar(mat.name, "Emissive2Strength", 0)
        shader.inputs["Emission Color"].default_value = (*tint, 1)
        gain = tree.nodes.new("ShaderNodeMath")
        gain.label = "Authored eye glint"
        gain.operation = "MULTIPLY"
        tree.links.new(tex.outputs["Alpha"], gain.inputs[0])
        gain.inputs[1].default_value = strength
        tree.links.new(gain.outputs[0], shader.inputs["Emission Strength"])
        preview = diffuse + packed[..., 3:4] * np.asarray(tint) * strength
        tree.nodes.active = baked_node("BP dye", preview)
    else:
        tree.nodes.active = color
    return True
