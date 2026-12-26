"""Blender node graphs for costume details, glasses and facial ink.

The standalone Unity converter only uses the material readers. Keep Blender
graph construction behind the entry points in materials.py.
"""


def upper_matcap(tree, shader, base, maps, material, *, material_scalar):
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


def upper_shadow_detail(tree, maps, material, vertex_color, *, material_scalar):
    """Build the material's light mask for both EEVEE and the VRChat atlas."""
    import bpy
    from bp_lighting.toon_lighting import DETAIL, avatar_family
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


def apply_glasses(mat, lens, fetch_missing, *, material_double_sided, cache, warn):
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
    path = cache / (ref.lstrip("/") + ".tga")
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


def apply_face_detail(mat, maps, *, ear=None, material_chain):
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
        from bp_character.ear_post import ear_outputs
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
