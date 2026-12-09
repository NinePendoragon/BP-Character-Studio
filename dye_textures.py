"""Bake material color channels into a packed image for Blender solid texture view."""
import numpy as np


def srgb_to_linear(rgb):
    return np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(rgb):
    rgb = np.clip(rgb, 0, 1)
    return np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - 0.055)


def composite(base, mask, colors):
    weights = np.clip(mask[..., :3], 0, 1)
    total = weights.sum(axis=-1, keepdims=True)
    rgb = weights @ colors[1:] / np.maximum(total, 1)
    rgb += np.maximum(1-total, 0) * colors[0]
    result = base.copy()
    result[..., :3] *= rgb
    return result


def clothing_detail(display_rgb, packed):
    # Approximate the tutorial's translucent black detail layer in display space.
    layers = 1 - 0.37 * (1 - np.clip(packed[..., :2], 0, 1))
    return display_rgb * layers.prod(axis=-1, keepdims=True)


def outfit_layers(base, mask, inks, detail):
    # Build the ID color layers in the display space of the painting document.
    flat = np.ones_like(base)
    flat[..., 3] = base[..., 3]
    paint = composite(flat, mask, linear_to_srgb(inks))
    paint[..., :3] = clothing_detail(paint[..., :3], detail)
    # The inverted blue selection restores the original D texture on trim.
    coverage = np.clip(detail[..., 2:3], 0, 1)
    paint[..., :3] = (paint[..., :3] * coverage
                      + linear_to_srgb(base[..., :3]) * (1 - coverage))
    return paint


def upper_albedo(base, mask, inks, detail):
    """Avatar clothing shader's linear albedo before lighting and MatCap."""
    # The original shader lerps black -> blue -> green -> red, in that order.
    # Keeping the three lerps matters on antialiased boundaries with overlapping masks.
    tint = inks[0]
    for channel in (2, 1, 0):
        tint = tint + mask[..., channel:channel + 1] * (inks[channel + 1] - tint)
    out = base.copy()
    out[..., :3] = linear_to_srgb(base[..., :3] * (1 + detail[..., 2:3] * (tint - 1)))
    return out


def hair_dye_weights(mask, switches, gradient):
    channels = np.clip(mask[..., :4], 0, 1)
    if channels.shape[-1] == 3:
        channels = np.concatenate((channels, np.ones_like(channels[..., :1])), axis=-1)
    switches = np.asarray(switches, dtype=channels.dtype)
    if switches.shape != (4,):
        raise ValueError("Expected four RGBA hair streak switches")
    streak = 1 - np.prod(1 - channels * switches, axis=-1)
    return np.stack((streak * (1-gradient), streak * gradient, (1-streak) * gradient), axis=-1)


def pattern_weight(ramp, height, spread):
    center = np.clip(height/255,0,1)
    span = max(1/255, spread/255)
    t = np.clip((ramp-center)/span+0.5,0,1)
    t = t*t*(3-2*t)
    return t


def bake(mat, maps, inks, *, tint_from_mask=False, gradient=None,
         height_setting=0, range_setting=0, shadows=None, outfit=False, hair_mesh=None, hair_offset=0, highlight_uv="",
         switches=(0,0,0,0), iris=False, game_upper=False, vertex_color=""):
    import bpy
    name = mat.name
    source = bpy.data.images.load(str(maps["Base Color"]),check_existing=True)
    mask_path = maps.get("Dye mask")
    mask_image = bpy.data.images.load(str(mask_path),check_existing=True) if mask_path else None
    detail = None
    if outfit and mask_image and maps.get("Packed detail"):
        detail = bpy.data.images.load(str(maps["Packed detail"]), check_existing=True)
    images = [image for image in (source, mask_image, detail) if image is not None]
    size = max((tuple(image.size) for image in images),
               key=lambda dims: (max(dims), dims[0] * dims[1]))
    if min(size)<1:
        return False
    # Keep player hair at the native DI/ID resolution, including rectangular atlases.
    ratio = 1 if tint_from_mask else min(1, (2048 if outfit else 1024) / max(size))
    width,height = [max(1,round(n*ratio)) for n in size]
    def pixels(image, raw=False):
        # Read native pixels and resample without modifying shared source images.
        if raw:
            image.colorspace_settings.name = "Non-Color"
        w,h=image.size
        data=np.empty(w*h*4,np.float32)
        image.pixels.foreach_get(data)
        if (w, h) == (width, height):
            return data.reshape(h, w, 4)
        return data.reshape(h,w,4)[(np.arange(height)*h//height)[:,None],np.arange(width)*w//width]
    base=pixels(source, raw=tint_from_mask)
    if not tint_from_mask and not source.is_float and source.colorspace_settings.name == "sRGB":
        base[..., :3] = srgb_to_linear(base[..., :3])
    if tint_from_mask and mask_image:
        mask_image.alpha_mode = "CHANNEL_PACKED"
    mask=pixels(mask_image,True) if mask_image else np.zeros_like(base)
    weight = 0.0
    if gradient:
        gradient_image = bpy.data.images.load(str(gradient), check_existing=True)
        if hair_mesh:
            from hair_gradient import height_ramp
            import re
            material = re.sub(r"\.\d{3}$", "", name)
            gradient_image.colorspace_settings.name = "Non-Color"
            gw, gh = gradient_image.size
            data = np.empty(gw * gh * 4, np.float32)
            gradient_image.pixels.foreach_get(data)
            # Sample the authored curve with the same texel mapping as the UV bake.
            atlas = data.reshape(gh, gw, 4)[::-1, :, 0]
            curve = atlas[:, 0] if gradient.stem.lower() == "c000_gra_000_mask" else atlas
            weight = height_ramp(hair_mesh,material,width,height,height_setting,
                                 range_setting,curve,hair_offset)
        else:
            weight = pattern_weight(pixels(gradient_image, True)[...,0],height_setting,range_setting)
    strand_light = None
    if tint_from_mask:
        if shadows is not None:
            # Keep the packed DI red value before replacing the albedo carrier.
            strand_light = np.clip((base[..., 0] - 0.5) * 10.0, 0, 1)[..., None]
        # Avatar hair DI packs independent channels. Its RGB is not a visible albedo.
        base[..., :3] = 1.0
        mask = hair_dye_weights(mask, switches, weight)
    if iris and mask_image:
        from iris_material import bake_iris
        return bake_iris(mat, maps, inks, base, mask, pixels, width, height)
    shadow_pixels = None
    if shadows is not None:
        shadow_pixels = composite(base, mask, np.asarray(shadows, dtype=np.float32))
    if detail is not None:
        detail.alpha_mode = "CHANNEL_PACKED"
        layers = upper_albedo if game_upper else outfit_layers
        out = layers(base, mask, inks, pixels(detail, True))
    else:
        out = composite(base, mask, inks)
        if strand_light is not None:
            # Static texture previews also carry the authored strand pattern.
            dark_rgb = shadow_pixels[..., :3]
            out[..., :3] = dark_rgb + strand_light * (out[..., :3] - dark_rgb)
        out[..., :3] = linear_to_srgb(out[..., :3])
    key="BP dye "+name
    image=bpy.data.images.get(key) or bpy.data.images.new(key,width,height,alpha=True)
    if tuple(image.size)!=(width,height):
        image.scale(width,height)
    image.colorspace_settings.name = "sRGB"
    image.pixels.foreach_set(out.ravel())
    image.update()
    image.pack()
    mat.use_nodes=True
    tree=mat.node_tree
    node=tree.nodes.get("BP dyed texture") or tree.nodes.new("ShaderNodeTexImage")
    node.name="BP dyed texture"
    node.image=image
    tree.nodes.active=node
    shader=next((n for n in tree.nodes if n.type=="BSDF_PRINCIPLED"),None)
    if shader:
        tree.links.new(node.outputs["Color"],shader.inputs["Base Color"])
    if shader and game_upper:
        from materials import upper_matcap, upper_shadow_detail
        if "MatCap" in maps and "Specular mask" in maps:
            upper_matcap(tree, shader, node, maps, name)
        upper_shadow_detail(tree, shader, maps, name, vertex_color)
        tree.nodes.active = node
    if shadows is not None and shader:
        shadow_pixels[...,:3] = linear_to_srgb(shadow_pixels[...,:3])
        shade = bpy.data.images.new("BP hair shadow "+name,width,height,alpha=True)
        shade.colorspace_settings.name = "sRGB"
        shade.pixels.foreach_set(shadow_pixels.ravel())
        shade.update()
        shade.pack()
        dark = tree.nodes.new("ShaderNodeTexImage")
        dark.image = shade
        # Eevee evaluates a diffuse closure to drive the two game color palettes.
        diffuse = tree.nodes.new("ShaderNodeBsdfDiffuse")
        diffuse.inputs["Color"].default_value = (1, 1, 1, 1)
        light = tree.nodes.new("ShaderNodeShaderToRGB")
        tree.links.new(diffuse.outputs[0],light.inputs[0])
        mix = tree.nodes.new("ShaderNodeMixRGB")
        tree.links.new(light.outputs["Color"],mix.inputs[0])
        bright_color, shadow_color = node.outputs["Color"], dark.outputs["Color"]
        if hair_mesh and gradient and gradient.stem.lower() == "c000_gra_000_mask" and mask_image:
            from hair_shader import strand_coverage, surface_palette
            bright_color, shadow_color = surface_palette(
                tree, mask_image, bpy.data.images.load(str(gradient),check_existing=True),
                height_setting + hair_offset, range_setting, inks, shadows, switches)
            # The live palette bypasses the baked texture. Gate the light mix once.
            gate = tree.nodes.new("ShaderNodeMath")
            gate.operation = "MULTIPLY"
            gate.use_clamp = True
            gate.label = "Scene light × game strand coverage"
            tree.links.new(light.outputs["Color"], gate.inputs[0])
            tree.links.new(strand_coverage(tree, source), gate.inputs[1])
            tree.links.new(gate.outputs[0], mix.inputs[0])
        tree.links.new(shadow_color,mix.inputs[1])
        tree.links.new(bright_color,mix.inputs[2])
        # The two LUTs describe hair reflectance in light and shadow. Treat
        # their blend as albedo so it responds to incident strength and color.
        hair_surface = tree.nodes.new("ShaderNodeBsdfDiffuse")
        hair_surface.label = "Hair palette under scene lighting"
        tree.links.new(mix.outputs[0], hair_surface.inputs["Color"])
        surface = hair_surface.outputs[0]
        highlight = maps.get("Highlight mask")
        if highlight:
            from hair_highlight import highlight_mask
            texture = bpy.data.images.load(str(highlight),check_existing=True)
            strength = highlight_mask(tree, texture, highlight_uv, name)
            glossy = tree.nodes.new("ShaderNodeBsdfGlossy")
            tree.links.new(strength,glossy.inputs["Color"])
            add = tree.nodes.new("ShaderNodeAddShader")
            tree.links.new(surface,add.inputs[0])
            tree.links.new(glossy.outputs[0],add.inputs[1])
            surface = add.outputs[0]
        output = tree.nodes.new("ShaderNodeOutputMaterial")
        output.target = "EEVEE"
        tree.links.new(surface,output.inputs["Surface"])
        output.is_active_output = True
        tree.nodes.active = node
    return True
