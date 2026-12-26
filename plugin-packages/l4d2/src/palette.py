"""Bake soft, character-relative toon shading without adding real-time material passes."""


def garment_daylight(mat, palette, base):
    """Reuse the authored colour grading up to the Eevee-only irradiance mix."""
    tree=mat.node_tree
    day=tree.nodes.get('BP creation daylight')
    if not day or not day.node_tree or not palette or not base.is_linked:
        return None
    if not all(day.inputs.get(k) for k in ('Light','Palette','Albedo')):
        return None
    if not day.inputs['Palette'].is_linked or day.inputs['Palette'].links[0].from_node!=palette:
        return None
    group=day.node_tree
    output=next((n for n in group.nodes if n.type=='GROUP_OUTPUT' and n.is_active_output),None)
    if not output or not output.inputs[0].is_linked:
        return None
    final=output.inputs[0].links[0].from_node
    if final.type!='MIX_RGB' or not final.inputs[1].is_linked or not final.inputs[2].is_linked:
        return None
    curve=final.inputs[2].links[0].from_node
    if not any(x.from_node.type=='SHADERTORGB' for socket in curve.inputs for x in socket.links):
        return None
    # Never patch a shared group. Keep the fallback shading intact.
    g=group.copy()
    day.node_tree=g
    g.links.new(g.nodes[final.name].inputs[1].links[0].from_socket,g.nodes[output.name].inputs[0])
    node=tree.nodes.new
    link=tree.links.new
    dot=node('ShaderNodeVectorMath')
    dot.operation='DOT_PRODUCT'
    link(node('ShaderNodeNewGeometry').outputs['Normal'],dot.inputs[0])
    dot.inputs[1].default_value=(.39,-.54,.745)
    ramp=node('ShaderNodeMapRange')
    ramp.interpolation_type='SMOOTHSTEP'
    ramp.clamp=True
    link(dot.outputs['Value'],ramp.inputs['Value'])
    ramp.inputs['From Min'].default_value=-.04
    ramp.inputs['From Max'].default_value=.04
    ramp.inputs['To Min'].default_value=.12
    factor=ramp.outputs[0]
    visibility=tree.nodes.get('BP garment shadow visibility')
    if visibility:
        product=node('ShaderNodeMath')
        product.operation='MULTIPLY'
        link(factor,product.inputs[0])
        link(visibility.outputs[0],product.inputs[1])
        factor=product.outputs[0]
    link(factor,palette.inputs[0])
    link(factor,day.inputs['Light'])
    return day.outputs[0]


def shade(mat, target, palette, hair):
    tree = mat.node_tree
    link = tree.links.new
    node = tree.nodes.new
    labels = {n.label:n for n in tree.nodes if n.label}
    if not target.is_linked:
        return 'constant'
    base = target.links[0].from_socket
    eye = labels.get('Authored eye glint')
    if eye:
        mix = node("ShaderNodeMixRGB")
        link(eye.outputs[0], mix.inputs[0])
        link(base, mix.inputs[1])
        mix.inputs[2].default_value = (1, .98, .95, 1)
        link(mix.outputs[0], target)
        return 'iris'
    if not hair and not palette:
        return 'unshaded'
    face = any(tag in mat.name.lower() for tag in ('_fac_', '_mouth', '_brw_'))
    # The narrow, slightly softened transition keeps form shadows in dark rooms.
    # Reserve most of the range for dynamic light from the Source engine.
    # Older exports lack creation daylight but still have the two dye palettes.
    legacy_fabric=(not hair and not face and '_skin_' not in mat.name.lower()
                   and not tree.nodes.get('BP creation daylight')
                   and tree.nodes.get('BP garment shadow visibility') is not None)
    dot = node('ShaderNodeVectorMath')
    dot.operation = 'DOT_PRODUCT'
    link(node('ShaderNodeNewGeometry').outputs['Normal'], dot.inputs[0])
    dot.inputs[1].default_value = (.39,-.54,.745) if legacy_fabric else (0, -.38, .925)
    ramp = node('ShaderNodeMapRange')
    ramp.interpolation_type = 'SMOOTHSTEP'
    ramp.clamp = True
    link(dot.outputs['Value'], ramp.inputs['Value'])
    ramp.inputs['From Min'].default_value = -.14 if face else -.08
    ramp.inputs['From Max'].default_value = .06 if face else .14
    ramp.inputs['To Min'].default_value = .32 if face else .57
    ramp.inputs['To Max'].default_value = 0
    if legacy_fabric:
        ramp.inputs['From Min'].default_value=-.05
        ramp.inputs['From Max'].default_value=.05
        ramp.inputs['To Min'].default_value=.78
    factor=ramp.outputs[0]
    visibility=tree.nodes.get('BP garment shadow visibility')
    if visibility and not hair and not face:
        # The Studio graph combines the DI channel with vertex colour.
        # Retain authored shadow even on upward-facing trim, without baking
        # the scene lights or crushing an already shaded fold.
        shadow=node('ShaderNodeMapRange')
        shadow.clamp=True
        link(visibility.outputs[0],shadow.inputs['Value'])
        shadow.inputs['To Min'].default_value=.65 if legacy_fabric else .44
        shadow.inputs['To Max'].default_value=0
        combine=node('ShaderNodeMath')
        combine.operation='MAXIMUM'
        link(factor,combine.inputs[0])
        link(shadow.outputs[0],combine.inputs[1])
        factor=combine.outputs[0]
    mix = node('ShaderNodeMixRGB')
    link(factor,mix.inputs[0])
    link(base,mix.inputs[1])
    if hair:
        source = hair.inputs[0].links[0].from_node if hair.inputs[0].is_linked else None
        palette = source if source and source.type == 'MIX_RGB' else None
    if palette and palette.inputs[1].is_linked:
        link(palette.inputs[1].links[0].from_socket,mix.inputs[2])
    else:
        mix.blend_type='MULTIPLY'
        mix.inputs[2].default_value=(.56,.54,.68,1)
    result=mix.outputs[0]
    if hair and 'Hair highlight atlas' in labels:
        # Sample the packed strand highlight at its original UV. A static sheen
        # doesn't require a normal map, a second mesh or a specular shader.
        red=node('ShaderNodeSeparateColor')
        link(labels['Hair highlight atlas'].outputs['Color'],red.inputs[0])
        amount=node('ShaderNodeMath')
        amount.operation='MULTIPLY'
        link(red.outputs[0],amount.inputs[0])
        amount.inputs[1].default_value=.11
        hi=node('ShaderNodeMixRGB')
        hi.blend_type='SCREEN'
        link(amount.outputs[0],hi.inputs[0])
        link(result,hi.inputs[1])
        hi.inputs[2].default_value=(.78,.8,1,1)
        result=hi.outputs[0]
    if not face and not hair and ('_bdu_' in mat.name.lower() or '_bdl_' in mat.name.lower()):
        # Subtle, short-range occlusion for collars, belts and creases.
        # Cycles evaluates it once, using only the export mesh.
        ao=node('ShaderNodeAmbientOcclusion')
        ao.only_local=True
        ao.samples=12
        ao.inputs['Distance'].default_value=.028
        contact=node('ShaderNodeMixRGB')
        contact.blend_type='MULTIPLY'
        contact.inputs[0].default_value=.18
        link(result,contact.inputs[1])
        link(ao.outputs['AO'],contact.inputs[2])
        result=contact.outputs[0]
    if not hair and not face and '_skin_' not in mat.name.lower():
        graded=garment_daylight(mat,palette,target)
        if graded is not None:
            # Mix in linear space before the shared highlight protection.
            mix=node('ShaderNodeMixRGB')
            mix.inputs[0].default_value=.62
            link(result,mix.inputs[1])
            link(graded,mix.inputs[2])
            link(mix.outputs[0],target)
            return 'bp_daylight'
    link(result,target)
    return 'hair' if hair else ('face' if face else ('masked_fabric' if visibility else 'fabric'))


def highlight_rolloff(pixels):
    """Reserve flashlight headroom on the byte atlas, preserving RGB ratios and alpha."""
    import numpy as np
    rgb=pixels.reshape(-1,4)[:,:3]
    peak=rgb.max(axis=1)
    bright=peak>.52
    excess=peak[bright]-.52
    rgb[bright]*=((.52+excess/(1+1.85*excess))/peak[bright])[:,None]


def protect_highlights(pixels,mask):
    """Use the existing coverage bake. Only taper the very brightest skin tones."""
    import numpy as np
    highlight_rolloff(pixels)
    rgb=pixels.reshape(-1,4)[:,:3]
    peak=rgb.max(1)
    skin=np.clip((peak-.62)/.15,0,1)
    hair=np.clip((peak-.26)/.39,0,1)
    amount=np.maximum(mask[1::4]*.05*skin,mask[2::4]*.105*hair)
    rgb*=1-amount[:,None]
