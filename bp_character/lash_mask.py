"""Apply the game eyelash punch-through mask on the skinned face."""
import re


def asset_name(appearance):
    match = re.fullmatch(r"([fm])_eyelash_(\d+)", appearance.get("eyelash_parts_name",""),re.I)
    if match:
        return f"cmn_{match[1].upper()}000_eyelash_{int(match[2]):02d}_SP"


def feature_color(appearance, feature, tables):
    from bp_lighting.hair_palette import lookup
    rows = tables.get("HairBaseColorLUT", [])
    selector = appearance.get(feature+"_color_index", 0)
    if not rows:
        return None
    hue = (appearance.get("hair", {}).get(f"parts_color_{selector+1}_id", 0)
           if selector in (0, 1, 2) else 0)
    value = appearance.get(feature+"_color_value", 0)
    row = min(max(hue, 0), len(rows)-1)
    if not rows[row]:
        return None
    value = min(max(value, 0), len(rows[row])-1)
    return lookup(rows, {"parts_color_1_id":row, "parts_color_1_v":value}, 1)


def cutout_coverage(alpha, threshold, samples=4):
    """Integrate the thresholded bilinear mask over each source texel footprint."""
    import numpy as np
    alpha = np.asarray(alpha, dtype=np.float32)
    coverage = np.zeros_like(alpha)
    for row in range(samples):
        dy = (row + 0.5) / samples - 0.5
        neighbour = np.roll(alpha, -1 if dy > 0 else 1, axis=0)
        vertical = alpha + abs(dy) * (neighbour - alpha)
        for column in range(samples):
            dx = (column + 0.5) / samples - 0.5
            adjacent = np.roll(vertical, -1 if dx > 0 else 1, axis=1)
            coverage += (vertical + abs(dx) * (adjacent - vertical)) >= threshold
    return coverage / (samples * samples)


def mask_image(source, threshold):
    import bpy
    import numpy as np
    key = f"BP lash coverage {source.name} {threshold:g}"
    cached = bpy.data.images.get(key)
    if cached is not None:
        return cached
    width, height = source.size
    pixels = np.empty((height, width, 4), np.float32)
    source.pixels.foreach_get(pixels.ravel())
    coverage = cutout_coverage(pixels[..., 3], threshold)
    result = bpy.data.images.new(key, width, height, alpha=False)
    result.colorspace_settings.name = "Non-Color"
    pixels[..., :3] = coverage[..., None]
    pixels[..., 3] = 1
    result.pixels.foreach_set(pixels.ravel())
    result.update()
    result.pack()
    return result


def apply(appearance):
    import bpy
    from bp_assets.paths import CACHE, selected_texture
    from bp_lighting.materials import material_scalar, textures
    name = asset_name(appearance)
    saved_path = selected_texture(CACHE, name, "Eyelash") if name else None
    if name and not saved_path:
        print("Missing eyelash mask:", name)
    materials = {m for obj in bpy.context.scene.objects if obj.type == "MESH"
                 and obj.get("bp_slot") == "face_surface" for m in obj.data.materials
                 if m and "eyelash" in m.name.lower()}
    for mat in materials:
        path = saved_path or textures(mat.name).get("Specular mask")
        if not path:
            continue
        image = bpy.data.images.load(str(path), check_existing=True)
        image.alpha_mode = "CHANNEL_PACKED"
        image.colorspace_settings.name = "Non-Color"
        mat.use_nodes = True
        tree = mat.node_tree
        shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.label = "Saved eyelash pattern"
        tex.image = image
        tex.interpolation = "Linear"
        threshold = material_scalar(mat.name, "AlphaThreshold", 0.5)
        atlas = tree.nodes.new("ShaderNodeTexImage")
        atlas.image = mask_image(image, threshold)
        atlas.label = "Filtered eyelash coverage"
        atlas.interpolation = "Linear"
        coverage = atlas.outputs["Color"]
        if mat.use_backface_culling:
            geometry = tree.nodes.new("ShaderNodeNewGeometry")
            front = tree.nodes.new("ShaderNodeMath")
            front.operation = "SUBTRACT"
            front.inputs[0].default_value = 1
            tree.links.new(geometry.outputs["Backfacing"], front.inputs[1])
            multiply = tree.nodes.new("ShaderNodeMath")
            multiply.operation = "MULTIPLY"
            tree.links.new(front.outputs[0], multiply.inputs[0])
            tree.links.new(coverage, multiply.inputs[1])
            coverage = multiply.outputs[0]
        tree.links.new(coverage, shader.inputs["Alpha"])
        mat.surface_render_method = "DITHERED"
        shader.inputs["Roughness"].default_value = material_scalar(mat.name, "Roughness", 0.5)
        channels = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(tex.outputs["Color"], channels.inputs[0])
        tree.links.new(channels.outputs["Green"], shader.inputs["Specular IOR Level"])
