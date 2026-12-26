"""Character-creation lighting and the client's AWorldSettings toon shadow tables."""
import re

from bp_lighting import DETAIL, KEY_GROUP, ROOM_SUN, SKIN_LIGHT_HEIGHT, TOON_THRESHOLD, _connect
from bp_lighting.daylight import (DAYLIGHT_CURVES, IRRADIANCE, _curve, _daylight_group,
                                  _preview_material)
from bp_lighting.preview import (character_creation_sky, create_preview_light, link_character_shadows,
                                 _fabric_direction, _sun_direction, _warm_key)
from bp_lighting.materials import material_chain, material_scalar

# FToonShadowHSV uses hue offsets in degrees and S/V offsets in percent.
# The three slots in WorldSettings are distinct even when a material is undyed.
HUE_KNOTS = (0, 17, 27, 37, 48.5, 60, 86.5, 113, 139, 165, 173,
             181, 191.5, 202, 230.5, 259, 284.5, 310, 325.5, 341, 360)
TABLES = (
    ((0, -5, -10, -10, 10, 10, 8, 4, 4, 4),
     (15, 10, 10, 10, 10, 7.5, 5, 5), (-5, -10, -15, -20, -30, -35, -35, -35)),
    ((0, -15, -12.5, -10, 10, 10, 8, 4, 4, 0),
     (1, 2, 3, 3, 4, 4, 5, 5), (-3,) * 8),
    ((0, -2.5, -5, -7.5, 10, 10, 8, 4, 4, 4),
     (1, 2, 3, 3, 4, 4, 5, 5), (-3,) * 8),
)
AVATAR_PARENT = re.compile(r"^Parent = [^']+'/Game/Character/Material/MI_CH_Avatar(\w+)\.", re.M)
SURFACES = {"Skin", "Face", "Costume", "CostumeP", "Armor", "ArmorOuter", "Outer", "OuterP", "Stockings"}


def avatar_family(name):
    # Eye and Eyelash inherit AvatarSkin farther up the same material chain.
    for props in material_chain(name):
        parent = AVATAR_PARENT.search(props)
        if parent:
            return parent[1]
    return None


def key_factor(tree, *, hair=False, skin=False, vertex_color=""):
    import bpy
    group = tree.nodes.new("ShaderNodeGroup")
    group.node_tree = bpy.data.node_groups[KEY_GROUP]
    if vertex_color:
        vertex = tree.nodes.new("ShaderNodeVertexColor")
        vertex.layer_name = vertex_color
        split = tree.nodes.new("ShaderNodeSeparateColor")
        tree.links.new(vertex.outputs["Color"], split.inputs[0])
        tree.links.new(split.outputs["Red"], group.inputs["Vertex Red"])
    if not hair and not skin and tree.nodes.get(DETAIL):
        return group.outputs["Fabric Light"]
    return group.outputs["Hair Light" if hair else "Skin Light" if skin else "Light"]


def shadow_stops(index):
    hues, saturation, value = TABLES[index]
    offsets = []
    for i, hue in enumerate(hues):
        offsets.extend((hue, (hue + hues[(i + 1) % len(hues)]) / 2))
    offsets.append(hues[0])
    # Color ramps store normalized channels, including our signed offsets.
    hue_stops = [(degree / 360, (.5 + delta / 360,) * 3)
                 for degree, delta in zip(HUE_KNOTS, offsets)]
    sv_stops = [((2 + i) / 10, (.5 + s / 100, .5 + v / 100, 0))
                for i, (s, v) in enumerate(zip(saturation, value))]
    return hue_stops, sv_stops


def shadow_group(index):
    import bpy
    name = f"BP 游戏阴影色表 {index}"
    if group := bpy.data.node_groups.get(name):
        return group
    group = bpy.data.node_groups.new(name, "ShaderNodeTree")
    group.interface.new_socket(name="Base", in_out="INPUT", socket_type="NodeSocketColor")
    group.interface.new_socket(name="Shadow", in_out="OUTPUT", socket_type="NodeSocketColor")
    new, link = group.nodes.new, group.links.new
    base = new("NodeGroupInput").outputs[0]
    hsv = new("ShaderNodeSeparateColor")
    hsv.mode = "HSV"
    link(base, hsv.inputs[0])

    def ramp(source, stops):
        node = new("ShaderNodeValToRGB")
        link(source, node.inputs["Fac"])
        elements = node.color_ramp.elements
        elements.remove(elements[1])
        for i, (pos, color) in enumerate(stops):
            el = elements.new(pos) if i else elements[0]
            el.position = pos
            el.color = (*color, 1)
        return node.outputs[0]

    hue_stops, sv_stops = shadow_stops(index)
    hue = ramp(hsv.outputs[0], hue_stops)
    luma = new("ShaderNodeVectorMath")
    luma.operation = "DOT_PRODUCT"
    link(base, luma.inputs[0])
    luma.inputs[1].default_value = (.30, .59, .11)
    sv = ramp(luma.outputs["Value"], sv_stops)
    split = new("ShaderNodeSeparateColor")
    link(sv, split.inputs[0])
    result = new("ShaderNodeCombineColor")
    result.mode = "HSV"
    for i, delta in enumerate((hue, split.outputs[0], split.outputs[1])):
        signed = new("ShaderNodeMath")
        signed.operation = "SUBTRACT"
        link(delta, signed.inputs[0])
        signed.inputs[1].default_value = .5
        add = new("ShaderNodeMath")
        add.operation = "ADD"
        link(hsv.outputs[i], add.inputs[0])
        link(signed.outputs[0], add.inputs[1])
        add.use_clamp = i != 0
        channel = add.outputs[0]
        if i == 0:
            wrap = new("ShaderNodeMath")
            wrap.operation = "FRACT"
            link(channel, wrap.inputs[0])
            channel = wrap.outputs[0]
        if i == 1:
            # CalcToonShadowColor leaves achromatic input achromatic.
            chromatic = new("ShaderNodeMath")
            chromatic.operation = "GREATER_THAN"
            link(hsv.outputs[1], chromatic.inputs[0])
            chromatic.inputs[1].default_value = 0
            masked = new("ShaderNodeMath")
            masked.operation = "MULTIPLY"
            link(channel, masked.inputs[0])
            link(chromatic.outputs[0], masked.inputs[1])
            channel = masked.outputs[0]
        link(channel, result.inputs[i])
    link(result.outputs[0], new("NodeGroupOutput").inputs[0])
    return group


def skin_specular_gate(tree, shader, key, threshold):
    """AvatarSkin base pass gates the dielectric specular term per pixel."""
    target = shader.inputs["Specular IOR Level"]
    mask = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.label == "BP Specular mask"), None)
    if mask is None or not target.is_linked or threshold <= 0:
        return
    strength = target.links[0].from_socket
    new, link = tree.nodes.new, tree.links.new
    geo = new("ShaderNodeNewGeometry")

    def vector(op, a, b=None):
        node = new("ShaderNodeVectorMath")
        node.operation = op
        link(a, node.inputs[0])
        if b is not None:
            link(b, node.inputs[1])
        return node.outputs["Value" if op == "DOT_PRODUCT" else "Vector"]

    def scalar(op, a, b, clamp=False):
        node = new("ShaderNodeMath")
        node.operation = op
        link(a, node.inputs[0])
        if isinstance(b, (int, float)):
            node.inputs[1].default_value = b
        else:
            link(b, node.inputs[1])
        node.use_clamp = clamp
        return node.outputs[0]

    channels = new("ShaderNodeSeparateColor")
    link(mask.outputs["Color"], channels.inputs[0])
    normal = geo.outputs["Normal"]
    half_vector = vector("NORMALIZE", vector("ADD", geo.outputs["Incoming"], key))
    # Compiled AvatarSkin PS: saturate(N.L) * pow(saturate(N.H + SP.r), exponent).
    # The exponent is a shader literal, independent of the instance roughness.
    ndoth = vector("DOT_PRODUCT", normal, half_vector)
    base = scalar("ADD", ndoth, channels.outputs["Red"], clamp=True)
    lobe = scalar("POWER", base, 207.93658447265625)
    ndotl = scalar("MAXIMUM", vector("DOT_PRODUCT", normal, key), 0, clamp=True)
    below = scalar("LESS_THAN", scalar("MULTIPLY", ndotl, lobe), threshold)
    gated = new("ShaderNodeMixRGB")
    gated.label = "AvatarSkin · specular threshold"
    link(below, gated.inputs[0])
    link(strength, gated.inputs[1])
    gated.inputs[2].default_value = (0, 0, 0, 1)
    link(gated.outputs[0], target)


def lip_highlight(tree, shader, enabled):
    # The female face SP green channel only covers the narrow lower-lip glint.
    # Preserve its existing light/view gate. A regular dielectric reflection
    # alone can disappear entirely under Blender's diffuse preview sky.
    mask = next((n for n in tree.nodes if n.type == "TEX_IMAGE" and n.label == "BP Specular mask"), None)
    level = shader.inputs["Specular IOR Level"]
    if not (mask and mask.image and mask.image.name.split(".")[0].lower() == "f000_fac_00_sp"
            and level.is_linked):
        return
    if not enabled:
        tree.links.remove(level.links[0])
        level.default_value = 0
    elif not shader.inputs["Emission Strength"].is_linked:
        shader.inputs["Emission Color"].default_value = (1, 1, 1, 1)
        tree.links.new(level.links[0].from_socket, shader.inputs["Emission Strength"])


def ear_folds(tree, palette):
    """Tint the inner ear in both palettes, independently of DI alpha ink."""
    from bp_character.ear_outline import EAR_REGION
    from bp_character.ear_post import CONTROL

    # The back of the head and the ear share a material. Only ear islands
    # use the dark red-channel shapes as a recessed skin mask.
    if not any(n.bl_idname == "ShaderNodeOutputAOV" and n.aov_name == CONTROL
               for n in tree.nodes):
        return
    tint = next((n for n in tree.nodes if n.label == "Face DI blue - tint coverage"), None)
    if not tint or not tint.inputs[0].is_linked:
        return
    channels = tint.inputs[0].links[0].from_node
    if channels.bl_idname != "ShaderNodeSeparateColor":
        return
    link = tree.links.new
    region = tree.nodes.new("ShaderNodeAttribute")
    region.attribute_name = EAR_REGION
    # X is switched off with outline ink. Y remains valid for shading.
    split = tree.nodes.new("ShaderNodeSeparateXYZ")
    link(region.outputs["Vector"], split.inputs[0])
    fold = tree.nodes.new("ShaderNodeMath")
    fold.operation = "SUBTRACT"
    fold.inputs[0].default_value = 1.
    link(channels.outputs["Red"], fold.inputs[1])
    mask = tree.nodes.new("ShaderNodeMath")
    mask.operation = "MULTIPLY"
    mask.label = "Ear folds · DI red"
    link(fold.outputs[0], mask.inputs[0])
    link(split.outputs["Y"], mask.inputs[1])
    _shade_patch(tree, palette, mask.outputs[0], "Ear folds", (.61, .64, .66), (.77, .73, .77))


def _shade_patch(tree, palette, coverage, label, shadow, sunlight):
    """Include local occlusion in both the live and baked palettes."""
    link = tree.links.new
    for index, color in ((1, shadow), (2, sunlight)):
        target = palette.inputs[index]
        tint = tree.nodes.new("ShaderNodeMixRGB")
        tint.blend_type = "MULTIPLY"
        tint.label = label + (" · shadow" if index == 1 else " · sun")
        link(coverage, tint.inputs[0])
        _connect(tree, target, tint.inputs[1])
        tint.inputs[2].default_value = (*color, 1.)
        link(tint.outputs[0], target)


def _skin_visibility(tree, light, threshold):
    """AvatarSkin SM5 writes DI.r * COLOR0.b >= AOThreshold separately from N.L."""
    tex = next((n for n in tree.nodes if n.type == 'TEX_IMAGE'
                and n.label == "BP Packed detail" and n.image), None)
    if tex is None:
        return None
    tex.image.colorspace_settings.name = "Non-Color"
    tex.image.alpha_mode = "CHANNEL_PACKED"
    packed = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(tex.outputs["Color"], packed.inputs[0])
    signal = packed.outputs["Red"]
    # Both vertex channels must come from the same layer, resolved before join.
    red = light.node.inputs["Vertex Red"]
    if red.is_linked:
        blue = red.links[0].from_node.outputs["Blue"]
        product = tree.nodes.new("ShaderNodeMath")
        product.operation = "MULTIPLY"
        tree.links.new(signal, product.inputs[0])
        tree.links.new(blue, product.inputs[1])
        signal = product.outputs[0]
    gate = tree.nodes.new("ShaderNodeMapRange")
    gate.name = "BP skin visibility"
    gate.label = "Skin occlusion · DI red × vertex blue"
    gate.clamp = True
    gate.inputs["From Min"].default_value = threshold - .5/255
    gate.inputs["From Max"].default_value = threshold + .5/255
    tree.links.new(signal, gate.inputs["Value"])
    return gate


def apply_shadow_tables(scene, *, lip_gloss=None, daylight=True, room_preview=False):
    from bp_assets.paths import warn
    # Resolve before joining. A layer on another part must never make a
    # colorless part read zero, or switch facial skin to the clothing layer.
    materials = {m: obj.data for obj in scene.objects if obj.type == "MESH" and obj.get("bp_slot")
                 for m in obj.data.materials if m and m.use_nodes}
    for mat, mesh in materials.items():
        family = avatar_family(mat.name)
        if family not in SURFACES and not mat.get("bp_accessory_family"):
            continue
        index = material_scalar(mat.name, "ShadowColorTable", 0)
        if index not in range(len(TABLES)):
            warn(f"{mat.name}：未识别的游戏阴影色表 {index}")
            continue
        tree = mat.node_tree
        shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if shader is None:
            continue
        if not daylight:
            # Only store the numbers needed to construct Unity's shadow atlas
            # later. Leave the editable Principled graph untouched.
            mat["bp_vrc_shadow_table"] = int(index)
            if family == "Skin":
                mat["bp_vrc_skin_ao"] = material_scalar(mat.name, "AOThreshold", .5)
            if family in {"Skin", "Face"}:
                threshold = material_scalar(mat.name, "SpecularThreshold", None)
                if threshold is not None and threshold > 0:
                    mat["bp_vrc_skin_threshold"] = threshold
                    mat["bp_vrc_skin_gain"] = material_scalar(mat.name, "SpecularIntensity", 1.0)
            continue
        if family in {"Skin", "Face"}:
            # AvatarSkin writes zero metallic to GBuffer B.r. UModel's glTF
            # placeholder (0.1) otherwise leaves a colored reflection even
            # where the native dielectric specular mask is completely black.
            metallic = shader.inputs["Metallic"]
            for link in list(metallic.links):
                tree.links.remove(link)
            metallic.default_value = 0.0
        base = shader.inputs["Base Color"]
        shadow = tree.nodes.new("ShaderNodeGroup")
        shadow.node_tree = shadow_group(int(index))
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.name = "BP lit and shadow palettes"
        for target in (shadow.inputs[0], mix.inputs[2]):
            if base.is_linked:
                tree.links.new(base.links[0].from_socket, target)
            else:
                target.default_value = base.default_value
        colors = mesh.color_attributes
        layer = colors.get("_BP_FACE_COLOR") or colors.get("Color")
        weight = key_factor(tree, skin=family in {"Skin", "Face"},
                            vertex_color=layer.name if layer else "")
        if family in {"Skin", "Face"}:
            threshold = material_scalar(mat.name, "SpecularThreshold", None)
            if threshold is not None:
                skin_specular_gate(tree, shader, weight.node.outputs["Direction"], threshold)
            if family == "Face" and lip_gloss in (0, 1):
                lip_highlight(tree, shader, lip_gloss)
        detail = tree.nodes.get(DETAIL)
        color = mix.outputs[0]
        if family == "Skin" and ("_skin_" in mat.name.lower() or mat.name.split(".")[0].endswith("_mouth")):
            detail = _skin_visibility(tree, weight, material_scalar(mat.name, "AOThreshold", .5))
            if detail is not None:
                # Keep the authored crease visible even inside the shadow palette.
                amount = tree.nodes.new("ShaderNodeMath")
                amount.operation = "SUBTRACT"
                amount.inputs[0].default_value = 1.
                tree.links.new(detail.outputs[0], amount.inputs[1])
                strength = tree.nodes.new("ShaderNodeMath")
                strength.operation = "MULTIPLY"
                tree.links.new(amount.outputs[0], strength.inputs[0])
                tree.links.new(weight.node.outputs["Skin Backlight"], strength.inputs[1])
                tint = tree.nodes.new("ShaderNodeMixRGB")
                tint.label, tint.blend_type = "Skin occlusion in backlight", "MULTIPLY"
                tree.links.new(strength.outputs[0], tint.inputs[0])
                tree.links.new(color, tint.inputs[1])
                tint.inputs[2].default_value = (.7, .7, .7, 1.)
                color = tint.outputs[0]
        if detail is not None:
            gate = tree.nodes.new("ShaderNodeMath")
            gate.operation = "MULTIPLY"
            tree.links.new(weight, gate.inputs[0])
            tree.links.new(detail.outputs[0], gate.inputs[1])
            weight = gate.outputs[0]
        tree.links.new(weight, mix.inputs[0])
        tree.links.new(shadow.outputs[0], mix.inputs[1])
        tree.links.new(color, base)
        if family == "Face":
            ear_folds(tree, mix)
            if patches := tree.nodes.get("BP facial patches"):
                # Nose and jaw masks occupy disjoint regions of the same
                # channel. Split the signs explicitly before mixing colors.
                for sign, label, dark, lit in (
                    (1, "Nose tip", (.67, .735, .74), (.855, .795, .84)),
                    (-1, "Jaw falloff", (.95, .924, .924), (.919, .865, .86)),
                ):
                    mask = tree.nodes.new("ShaderNodeMath")
                    mask.operation, mask.use_clamp = "MULTIPLY", True
                    mask.inputs[1].default_value = sign
                    tree.links.new(patches.outputs["Y"], mask.inputs[0])
                    coverage = mask.outputs[0]
                    if room_preview and sign < 0:
                        # Interpolate the jaw profile across the triangle
                        # before easing. Keep the tint neutral in both palettes.
                        fade = tree.nodes.new("ShaderNodeMapRange")
                        fade.label = "Jaw profile"
                        fade.interpolation_type = "SMOOTHSTEP"
                        fade.clamp = True
                        fade.inputs["From Min"].default_value = .26
                        fade.inputs["From Max"].default_value = .97
                        tree.links.new(coverage, fade.inputs["Value"])
                        coverage = fade.outputs[0]
                        dark = lit = (.95, .95, .95)
                    _shade_patch(tree, mix, coverage, label, dark, lit)
        mat["bp_shadow_color_table"] = int(index)


def apply_creation_preview(scene):
    materials = {m for obj in scene.objects if obj.type == "MESH" and obj.get("bp_slot")
                 for m in obj.data.materials if m and m.use_nodes}
    for mat in materials:
        tree = mat.node_tree
        if tree.nodes.get("BP creation daylight"):
            continue
        labels = {n.label: n for n in tree.nodes if n.label}
        shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if shader is None or mat.get("bp_glasses"):
            continue
        active = tree.nodes.active
        if hair := labels.get("Hair palette under scene lighting"):
            highlight = next((n.inputs["Color"] for n in tree.nodes
                              if n.bl_idname in {"ShaderNodeBsdfGlossy", "ShaderNodeBsdfAnisotropic"}
                              and n.inputs["Color"].is_linked), None)
            _preview_material(tree, shader, "Hair", hair.inputs[0], highlight)
        elif palette := tree.nodes.get("BP lit and shadow palettes"):
            name = mat.name.lower().split(".")[0]
            if "_brw_" in name:
                _preview_material(tree, shader, "Brow", shader.inputs["Base Color"])
            elif name.endswith("_mouth"):
                _preview_material(tree, shader, "Mouth", shader.inputs["Base Color"])
            else:
                role = "Skin" if "_skin_" in name else "Costume"
                _preview_material(tree, shader, role, shader.inputs["Base Color"], palette.inputs[0])
                # In EEVEE 5.1.2 the blended pass darkens Shader to RGB on
                # lace. Keep its alpha socket and use stochastic coverage.
                if mat.get("bp_accessory_family") == "CostumeBlend" and shader.inputs["Alpha"].is_linked:
                    import bpy
                    if bpy.app.version == (5, 1, 2):
                        mat.surface_render_method = "DITHERED"
        elif "BP iris diffuse" in labels or "Filtered eyelash coverage" in labels:
            role = "Iris" if "BP iris diffuse" in labels else "Lash"
            _preview_material(tree, shader, role, shader.inputs["Base Color"])
        tree.nodes.active = active
