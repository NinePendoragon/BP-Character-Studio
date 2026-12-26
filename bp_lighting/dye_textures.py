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


def fabric_albedo(base, ink, detail=None):
    """Tint the selected fabric independently of its parent garment's protected regions."""
    out = base.copy()
    out[..., :3] = linear_to_srgb(base[..., :3] * ink)
    if detail is not None:
        out[..., :3] = clothing_detail(out[..., :3], detail)
    return out


def gca_cloak_albedo(base, ink):
    """Recolour the red cloth of GCA ex02 while retaining the painted gold lining and ribbon."""
    # The red panels and their shadows have nearly equal green and blue.
    # Fade the selection at filtered edges rather than tinting adjacent piping.
    red, green, blue = np.moveaxis(base[..., :3], -1, 0)
    chroma = red - np.maximum(green, blue)
    weight = np.clip((chroma - .06) / .14, 0., 1.)
    weight *= np.clip((.24 * red - np.abs(green - blue)) / (.14 * red + 1.e-6), 0., 1.)
    # Normalize against the flat red swatch (about 228/255 sRGB). Multiplying
    # the original red by the selected colour would turn green dyes brown.
    cloth = red[..., None] * (ink / .776)
    out = base.copy()
    out[..., :3] = linear_to_srgb(base[..., :3] + weight[..., None] * (cloth - base[..., :3]))
    return out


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


def resample_uv(data, width, height):
    """Sample at destination texel centers with linear filtering and repeating UVs."""
    for axis, count in ((1, width), (0, height)):
        size = data.shape[axis]
        if size == count:
            continue
        uv = (np.arange(count, dtype=np.float64) + 0.5) * (size / count) - 0.5
        index = np.floor(uv).astype(np.intp)
        shape = [1] * data.ndim
        shape[axis] = count
        weight = (uv - index).astype(np.float32).reshape(shape)
        left = np.take(data, index % size, axis=axis)
        right = np.take(data, (index + 1) % size, axis=axis)
        right -= left
        right *= weight
        left += right
        data = left
    return data


def dye_size(width, height, *, preview=False):
    """Limit only transient wardrobe dye images, retaining non-square UV proportions."""
    if not preview or max(width, height) <= 512:
        return width, height
    scale = 512 / max(width, height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def preview_filter(data, width, height):
    """Average adjacent texels before downsampling so fine trim doesn't alias."""
    while data.shape[0] >= 2 * height and data.shape[1] >= 2 * width:
        if data.shape[0] % 2 or data.shape[1] % 2:
            break
        reduced = data[::2, ::2] + data[::2, 1::2]
        reduced += data[1::2, ::2]
        reduced += data[1::2, 1::2]
        reduced *= .25
        data = reduced
    return data


def bake(mat, maps, inks, *, tint_from_mask=False, gradient=None,
         height_setting=170.0, range_setting=15.0, shadows=None, outfit=False, hair_mesh=None, highlight_uv="",
         switches=(0,0,0,0), iris=False, game_upper=False, vertex_color="", hair_transform=None, pixels_only=False,
         fabric_tint=False, preview=False, skirt=False):
    import bpy
    name = mat.name
    source = bpy.data.images.load(str(maps["Base Color"]),check_existing=True)
    mask_path = maps.get("Dye mask")
    mask_image = bpy.data.images.load(str(mask_path),check_existing=True) if mask_path else None
    detail = None
    if outfit and (mask_image or game_upper) and maps.get("Packed detail"):
        detail = bpy.data.images.load(str(maps["Packed detail"]), check_existing=True)
    images = [image for image in (source, mask_image, detail) if image is not None]
    if iris:
        for role in ("Packed detail", "Specular mask"):
            if maps.get(role):
                images.append(bpy.data.images.load(str(maps[role]), check_existing=True))
    if any(min(image.size) < 1 for image in images):
        return False
    width = max(image.size[0] for image in images)
    height = max(image.size[1] for image in images)
    width, height = dye_size(width, height, preview=preview and not iris)

    def native_pixels(image, raw=False):
        if raw:
            image.alpha_mode = "CHANNEL_PACKED"
            image.colorspace_settings.name = "Non-Color"
        w, h = image.size
        data = np.empty((h, w, 4), np.float32)
        image.pixels.foreach_get(data.ravel())
        if preview:
            data = preview_filter(data, width, height)
        # Blender exposes byte-image pixels as normalized stored bytes.
        # Match GPU sRGB decoding before interpolating; alpha stays linear.
        if not image.is_float and image.colorspace_settings.name == "sRGB":
            data[..., :3] = srgb_to_linear(data[..., :3])
        return data

    def pixels(image, raw=False):
        return resample_uv(native_pixels(image, raw), width, height)

    def configure_hair_image(image, path):
        from bp_lighting.hair_shader import hair_srgb
        image.alpha_mode = "CHANNEL_PACKED"
        image.colorspace_settings.name = "sRGB" if hair_srgb(path) else "Non-Color"

    def hair_image_pixels(image, path):
        configure_hair_image(image, path)
        return native_pixels(image)

    base = hair_image_pixels(source, maps["Base Color"]) if tint_from_mask else native_pixels(source)
    strand_light = None
    if tint_from_mask and shadows is not None:
        from bp_lighting.hair_shader import strand_light_coverage
        strand_light = resample_uv(strand_light_coverage(base[..., 0])[..., None], width, height)[..., 0]
    base = resample_uv(base, width, height)
    if mask_image is None:
        mask = np.zeros_like(base)
    elif tint_from_mask:
        mask = resample_uv(hair_image_pixels(mask_image, mask_path), width, height)
    else:
        mask = pixels(mask_image, True)
    weight = 0.0
    mapping = None
    patterned = False
    if gradient:
        from bp_lighting.hair_gradient import HairGradient
        mapping = HairGradient.from_material(name, height_setting, range_setting)
        patterned = gradient.stem.lower() != "c000_gra_000_mask"
        gradient_image = bpy.data.images.load(str(gradient), check_existing=True)
        if preview and hair_mesh and mask_image and shadows is not None:
            # EEVEE evaluates the height ramp directly from bind coordinates.
            # Only the saved solid-view texture and atlas need its UV projection.
            configure_hair_image(gradient_image, gradient)
        elif hair_mesh:
            from bp_lighting.hair_gradient import height_ramp
            import re
            material = re.sub(r"\.\d{3}$", "", name)
            atlas = hair_image_pixels(gradient_image, gradient)[::-1, :, 0]
            curve = atlas if patterned else atlas[:, 0]
            weight = height_ramp(hair_mesh, material, width, height, mapping, curve,
                                 transform=hair_transform)
        else:
            grad = hair_image_pixels(gradient_image, gradient)
            weight = pattern_weight(resample_uv(grad, width, height)[...,0],height_setting,range_setting)
    if tint_from_mask:
        # Avatar hair DI packs independent channels. Its RGB is not a visible albedo.
        base[..., :3] = 1.0
        mask = hair_dye_weights(mask, switches, weight)
    if iris and mask_image:
        from bp_lighting.iris_material import bake_iris
        return bake_iris(mat, maps, inks, base, mask, pixels, width, height)
    shadow_pixels = None
    if shadows is not None:
        shadow_pixels = composite(base, mask, np.asarray(shadows, dtype=np.float32))
    if fabric_tint and game_upper and maps["Base Color"].stem.lower() == "gca_000_cloak_s_d":
        out = gca_cloak_albedo(base, inks[0])
    elif fabric_tint:
        # The outfit's DI blue channel protects some fixed-color stockings
        # entirely. A separate user-selected stocking owns its own fabric.
        layers = pixels(detail, True) if detail is not None and not game_upper else None
        out = fabric_albedo(base, inks[0], layers)
    elif game_upper and detail is None:
        # A white DiffuseMap on some accessories enables dye over the whole surface.
        out = upper_albedo(base, mask, inks, np.ones((1, 1, 3), dtype=np.float32))
    elif detail is not None:
        detail.alpha_mode = "CHANNEL_PACKED"
        layers = upper_albedo if game_upper else outfit_layers
        out = layers(base, mask, inks, pixels(detail, True))
    else:
        out = composite(base, mask, inks)
        if strand_light is not None:
            # Static texture previews also carry the authored strand pattern.
            dark_rgb = shadow_pixels[..., :3]
            out[..., :3] = dark_rgb + strand_light[..., None] * (out[..., :3] - dark_rgb)
        out[..., :3] = linear_to_srgb(out[..., :3])
    key="BP dye "+name
    image=bpy.data.images.get(key) or bpy.data.images.new(key,width,height,alpha=True)
    if tuple(image.size)!=(width,height):
        image.scale(width,height)
    image.colorspace_settings.name = "sRGB"
    image.pixels.foreach_set(out.ravel())
    image.update()
    if pixels_only:
        return True
    if not preview:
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
        from bp_lighting.materials import upper_matcap, upper_shadow_detail
        if "MatCap" in maps and "Specular mask" in maps:
            upper_matcap(tree, shader, node, maps, name)
        if detail is not None:
            if skirt:
                mat["bp_lace_skirt"] = True
            upper_shadow_detail(tree, maps, name, vertex_color)
        tree.nodes.active = node
    if shadows is not None and shader:
        from bp_lighting.toon_lighting import key_factor
        mix = tree.nodes.new("ShaderNodeMixRGB")
        daylight = bpy.context.scene.get("bp_creation_daylight", True)
        if daylight:
            tree.links.new(key_factor(tree, hair=True), mix.inputs[0])
        from bp_lighting.hair_shader import strand_coverage, surface_palette
        if mask_image and (hair_mesh or gradient is None):
            bright_color, shadow_color = surface_palette(
                tree, mask_image, gradient_image if gradient else None,
                mapping, inks, shadows, switches, patterned)
            # Keep a lighting-independent color for texture baking and VRChat.
            strand = tree.nodes.new("ShaderNodeMixRGB")
            strand.label = "Hair palette with original DI"
            tree.links.new(strand_coverage(tree, source), strand.inputs[0])
            tree.links.new(shadow_color, strand.inputs[1])
            tree.links.new(bright_color, strand.inputs[2])
            bright_color = strand.outputs[0]
            if patterned:
                # Mirrored islands share UV0 but can land on different stars.
                # Use bind-space shading for Principled/Cycles as well as EEVEE.
                tree.links.new(bright_color, shader.inputs["Base Color"])
        else:
            # A gradient without a source mesh can only use the UV-baked palette.
            shade = bpy.data.images.new("BP hair shadow "+name,width,height,alpha=True)
            shade.colorspace_settings.name = "sRGB"
            shadow_pixels[..., :3] = linear_to_srgb(shadow_pixels[..., :3])
            shade.pixels.foreach_set(shadow_pixels.ravel())
            shade.update()
            if not preview:
                shade.pack()
            dark = tree.nodes.new("ShaderNodeTexImage")
            dark.image = shade
            bright_color, shadow_color = node.outputs["Color"], dark.outputs["Color"]
        tree.links.new(shadow_color, mix.inputs[1])
        tree.links.new(bright_color, mix.inputs[2])
        highlight = maps.get("Highlight mask")
        if not daylight:
            # Keep the two dye inputs and HI2 source for Unity without building
            # another surface or a view-dependent highlight in the .blend.
            mix.name = "BP VRChat hair palette"
            if highlight:
                from bp_lighting.materials import material_scalar
                atlas = tree.nodes.new("ShaderNodeTexImage")
                atlas.label = "BP VRChat hair highlight"
                atlas.image = bpy.data.images.load(str(highlight), check_existing=True)
                atlas.image.colorspace_settings.name = "Non-Color"
                atlas.image.alpha_mode = "CHANNEL_PACKED"
                atlas["uv"] = highlight_uv
                for key, param, default in (("exponent", "SpecularExponent", 3.0),
                                           ("fraction", "SpecularBaseReflectFraction", .01),
                                           ("power", "SpecularPower", 15.0),
                                           ("scale", "HighlightScaleDown", 1.0),
                                           ("intensity", "SpecularIntensity", 1.0)):
                    atlas[key] = material_scalar(name, param, default)
            tree.nodes.active = node
            return True
        # The two LUTs describe hair reflectance in light and shadow. Treat
        # their blend as albedo so it responds to incident strength and color.
        hair_surface = tree.nodes.new("ShaderNodeBsdfDiffuse")
        hair_surface.label = "Hair palette under scene lighting"
        tree.links.new(mix.outputs[0], hair_surface.inputs["Color"])
        surface = hair_surface.outputs[0]
        if highlight:
            from bp_lighting.hair_highlight import highlight_mask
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
