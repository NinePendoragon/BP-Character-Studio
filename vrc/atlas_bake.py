"""Bake lit and shaded material atlases for the Unity shaders."""
import json

import bpy
import numpy as np

from .atlas_mesh import (finish_atlas_mesh, native_eye_material, native_hair,
                         pack_atlas, wire_atlas_masks, write_native_map)
from .rig_export import select


def bake(obj, dest):
    mesh = obj.data
    size = 4096
    original = next(u.name for u in mesh.uv_layers if u.active_render)
    # Leaving Edit Mode can rebuild the mesh's UV layers. Keep only the name
    # across mode changes and bake operators, never a borrowed layer reference.
    atlas_name = mesh.uv_layers.new(name="BP_VRC_Atlas").name
    mesh.uv_layers.active = mesh.uv_layers[atlas_name]
    select(obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    # Keep the unwrap and repack with a pixel-sized gutter. With thousands of
    # islands a percentage-sized gap consumed most of the old 4K texture.
    bpy.ops.uv.smart_project(island_margin=0)
    leg_materials = pack_atlas(mesh, original, atlas_name, size)
    if leg_materials:
        print("VRChat continuous leg UVs: " + ", ".join(leg_materials), flush=True)
        (dest / "Atlas.json").write_text(json.dumps({"continuousLegUV": leg_materials}), encoding="utf-8")
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh.calc_loop_triangles()
    coords = np.empty(len(mesh.loops) * 2, dtype=np.float32)
    mesh.uv_layers[atlas_name].uv.foreach_get("vector", coords)
    indices = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("loops", indices)
    triangles = coords.reshape(-1, 2)[indices.reshape(-1, 3)]
    face_points = mesh.attributes.get("bp_makeup_bind_cm")
    if face_points is not None:
        from vrc.native_face import allocate_face_charts, recover_opaque_uvs
        points = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        face_points.data.foreach_get("vector", points.ravel())
        verts = np.empty(len(mesh.loop_triangles)*3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", verts)
        face_mask = (points[verts.reshape(-1,3)] != 0).any(axis=2).all(axis=1)
        triangles = allocate_face_charts(triangles, face_mask, size)
        coords.reshape(-1,2)[indices.reshape(-1,3)] = triangles
        mesh.uv_layers[atlas_name].uv.foreach_set("vector", coords)
    a, b = triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
    area_fraction = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum() / 2
    print(f"Atlas triangle coverage: {area_fraction:.2%} at {size} px", flush=True)
    mesh.uv_layers[original].active_render = True
    bpy.context.scene.render.engine = "CYCLES"
    bpy.context.scene.cycles.samples = 1
    mats = {s.material for s in obj.material_slots if s.material}
    image = bpy.data.images.new("BP avatar color", size, size, alpha=True)
    image.alpha_mode = "CHANNEL_PACKED"
    outputs = []
    shadow_sockets = []
    garment_visibility = {}
    jaw_start = {}
    used = {obj.material_slots[p.material_index].material for p in mesh.polygons}
    hair_materials = {}
    accessories = {}
    eyes = {}
    opaque_face = set()
    from vrc.surface_ink import accessory_matcap, atlas_opaque, ink_material, skin_specular, native_detail
    ink, ink_maps, skin_maps = {}, {}, {}
    face_skin = set()
    if face_points is not None:
        material_ids = np.array([tri.material_index for tri in mesh.loop_triangles])
        face_skin = {obj.material_slots[i].material for i in np.unique(material_ids[face_mask])}
    brow_image = None
    brow_color = None
    for mat in sorted(mats, key=lambda m: m.name):
        mat.use_nodes = True
        tree = mat.node_tree
        # A bake may switch the render UV to the destination layer. Keep
        # every original texture lookup tied to its authored coordinates.
        uv = tree.nodes.new("ShaderNodeUVMap")
        uv.uv_map = original
        for node in list(tree.nodes):
            if node.type == "TEX_IMAGE" and not node.inputs["Vector"].is_linked:
                tree.links.new(uv.outputs[0], node.inputs["Vector"])
            if node.type == "TEX_COORD":
                for link in list(node.outputs["UV"].links):
                    tree.links.new(uv.outputs[0], link.to_socket)
        out = tree.get_output_node("CYCLES")
        if not out:
            out = tree.nodes.new("ShaderNodeOutputMaterial")
        shader = next((n for n in tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        em = tree.nodes.new("ShaderNodeEmission")
        tree.links.new(em.outputs[0], out.inputs["Surface"])
        color = em.inputs[0]
        color.default_value = mat.diffuse_color
        alpha = None
        opacity = 1.0
        if shader:
            src = shader.inputs["Base Color"]
            color.default_value = src.default_value
            # Export the undisturbed albedo. Unity supplies its own lighting.
            palette = tree.nodes.get("BP lit and shadow palettes")
            # The daylight preview adds a view-dependent tint after the palette.
            # Never bake the current camera or light into either Unity atlas.
            if src.is_linked and src.links[0].from_node.label == "Skin occlusion in backlight":
                tint = src.links[0].from_node
                if tint.inputs[1].is_linked and tint.inputs[1].links[0].from_node == palette:
                    src = tint.inputs[1]
            if palette is not None and src.is_linked and src.links[0].from_node == palette:
                shadow_sockets.append((tree, color, palette.inputs[1]))
                src = palette.inputs[2]
                color.default_value = src.default_value
            elif "bp_vrc_shadow_table" in mat:
                # Plain .blend files have no daylight graph. Build just the shadow
                # lookup on this disposable copy, using the current edited base color.
                from bp_lighting.toon_lighting import shadow_group
                lookup = tree.nodes.new("ShaderNodeGroup")
                lookup.node_tree = shadow_group(mat["bp_vrc_shadow_table"])
                if src.is_linked:
                    tree.links.new(src.links[0].from_socket, lookup.inputs[0])
                else:
                    lookup.inputs[0].default_value = src.default_value
                shadow_sockets.append((tree, color, lookup.outputs[0]))
            if src.is_linked:
                tree.links.new(src.links[0].from_socket, color)
            a = shader.inputs["Alpha"]
            opacity = a.default_value
            alpha = a.links[0].from_socket if a.is_linked else None
        if alpha is None and opacity >= 1 and ("_skin_" in mat.name.lower()
                or "_brw_" in mat.name.lower() or mat.name.split(".")[0].lower().endswith("_mouth")):
            opaque_face.add(mat)
            if mat in face_skin and "_skin_" in mat.name.lower():
                # Follow the very same packed texture as the facial tint node.
                tint = next((n for n in tree.nodes if n.label == "Face DI blue - tint coverage"), None)
                fold = next((n for n in tree.nodes if n.label == "Upper lid · facial ink / skin"), None)
                if tint and fold and tint.inputs[0].is_linked:
                    split = tint.inputs[0].links[0].from_node
                    if split.inputs[0].is_linked and split.inputs[0].links[0].from_node.type == "TEX_IMAGE":
                        brow_image = split.inputs[0].links[0].from_node.image
                        brow_color = list(fold.inputs[1].default_value[:3])
        if mat in used:
            # Both sides of the neck seam need the same atlas visibility.
            # The ear and jaw have their own materials, separate from body DI.
            jaw = tree.nodes.get("BP jaw visibility")
            if jaw is not None:
                garment_visibility[tree] = jaw.outputs[0]
                if jaw.inputs[1].is_linked:
                    band = jaw.inputs[1].links[0].from_node
                    if band.type == "MAP_RANGE" and band.label == "Nape shadow":
                        jaw_start[mat] = band.inputs["From Min"].default_value
            surface = ink_material(tree, mesh, dest, f"BP_Post_{len(ink)}", write_native_map, ink_maps)
            if surface and mat.get("bp_enpc_ink"):
                surface["npcCostumeInk"] = True
            if surface and mat.get("bp_accessory_family"):
                surface["accessoryInk"] = True
            if mat.get("bp_accessory_effects"):
                effects = json.loads(mat["bp_accessory_effects"])
                effects["slot"] = surface["slot"] if surface else f"BP_Accessory_{len(accessories)}"
                mask = next((n.image for n in tree.nodes if n.label == "BP Specular mask"), None)
                if effects.get("punchThrough"):
                    if not mask:
                        raise ValueError(f"{mat.name} 缺少镂空面料的 SP 贴图")
                    effects["shadowDetail"] = tree.nodes.get("BP garment shadow visibility") is not None
                if mask and (effects.get("punchThrough") or any(effects["glow"]) or any(effects["glow2"])):
                    effects["accessoryMask"] = write_native_map(mask, dest, effects["slot"] + "_SP")
                if surface:
                    # An opaque luminous ornament has one FBX slot for both ink and SP emission.
                    surface.update(effects)
                else:
                    accessories[mat] = effects
                    # The dedicated pass controls coverage for translucent accessories.
                    alpha, opacity = None, 1.
            if mat.get("bp_accessory_family"):
                if surface and "bodyDI" in surface:
                    accessory_matcap(tree, color, surface, dest, write_native_map)
                detail = tree.nodes.get("BP garment shadow visibility")
                if detail is not None:
                    garment_visibility[tree] = detail.outputs[0]
            if mat.get("bp_glasses"):
                lens = json.loads(mat["bp_glasses"])
                slot = f"BP_Lens_{len(eyes)}"
                mask = next((n.image for n in tree.nodes if n.label == "BP LensTexture"), None)
                # Keep the dedicated submesh. The shared atlas clips translucent pixels.
                eye = {"slot": slot, "lensTint": lens["tint"], "scale": lens["scale"],
                       "lensOffset": lens["offset"], "intensity": lens["intensity"], "power": lens["power"]}
                if mask:
                    eye["lensMask"] = write_native_map(mask, dest, slot + "_Mask")
            else:
                eye = native_eye_material(tree, shader, dest, len(eyes))
            if eye:
                eyes[mat] = eye
            if surface:
                detail = tree.nodes.get("BP garment shadow visibility")
                if detail is not None and "bodyDI" in surface:
                    garment_visibility[tree] = detail.outputs[0]
                    surface["shadowDetail"] = True
                    if not surface.get("accessoryInk"):
                        surface.update(native_detail(detail, surface["bodyDI"], ink_maps))
                    if mat.get("bp_lace_skirt"):
                        surface["laceSkirt"] = True
                elif "bodyDI" in surface:
                    surface.update(skin_specular(mat, dest, write_native_map, skin_maps))
                    if surface.get("bodySkin"):
                        gate = tree.nodes.get("BP skin visibility")
                        if gate:
                            surface.update(native_detail(gate, surface["bodyDI"], ink_maps))
                        else:
                            # Older and plain blends still carry the original DI for ink.
                            surface.update(nativeChannels=True, detailAO=mat.get("bp_vrc_skin_ao", .5))
                ink[mat] = surface
        hair = next((n for n in tree.nodes if n.label == "Hair palette under scene lighting"), None)
        palette = hair.inputs[0].links[0].from_node if hair else tree.nodes.get("BP VRChat hair palette")
        if palette and mat in used:
            shadow_sockets.append((tree, color, palette.inputs[1]))
            lit, native = native_hair(tree, palette.inputs[2], dest, len(hair_materials), original)
            if native:
                hair_materials[mat] = native
            if lit.is_linked:
                tree.links.new(lit.links[0].from_socket, color)
            else:
                for link in list(color.links):
                    tree.links.remove(link)
                color.default_value = lit.default_value
        for n in list(tree.nodes):
            if n.label == "BP dye" and any(t.label == "BP iris diffuse" for t in tree.nodes):
                tree.links.new(n.outputs["Color"], color)
            if n.label == "Filtered eyelash coverage":
                alpha = n.outputs["Color"]
        # Empty atlas padding can be transparent even on a fully opaque mesh.
        # Decide per source material before merging it into the shared atlas.
        if mat in ink or mat in hair_materials:
            opaque = atlas_opaque(tree, alpha, opacity)
            if mat in ink:
                ink[mat]["atlasOpaque"] = opaque
            if mat in hair_materials:
                hair_materials[mat][0]["atlasOpaque"] = opaque
        tex = tree.nodes.new("ShaderNodeTexImage")
        tex.image = image
        tree.nodes.active = tex
        outputs.append((tree, color, alpha, opacity, tex))
    def emit():
        result = bpy.ops.object.bake(type="EMIT", uv_layer=atlas_name, margin=4, use_clear=True)
        if "FINISHED" not in result:
            raise RuntimeError("Atlas baking failed")
    emit()
    rgba = np.empty(size * size * 4, dtype=np.float32)
    image.pixels.foreach_get(rgba)
    shadow_image = bpy.data.images.new("BP avatar shadow palette", size, size, alpha=bool(garment_visibility))
    shadow_image.alpha_mode = "CHANNEL_PACKED"
    for tree, color, socket in shadow_sockets:
        for link in list(color.links):
            tree.links.remove(link)
        if socket.is_output:
            tree.links.new(socket, color)
            continue
        color.default_value = socket.default_value
        if socket.is_linked:
            tree.links.new(socket.links[0].from_socket, color)
    for _, _, _, _, tex in outputs:
        tex.image = shadow_image
    emit()
    # Both masks use the same UV, sampling and dilation. Bake them once into
    # linear R/G channels. Preserve the former red-channel read for RGB inputs
    # (including filtered lashes) instead of converting them to luminance.
    mask = bpy.data.images.new("Coverage and shadow visibility", size, size, is_data=True)
    for tree, color, alpha, opacity, tex in outputs:
        tex.image = mask
        wire_atlas_masks(tree, color, alpha, opacity, garment_visibility.get(tree))
        tree.nodes.active = tex
    emit()
    masks = np.empty_like(rgba)
    mask.pixels.foreach_get(masks)
    rgba[3::4] = masks[::4]
    if garment_visibility:
        shadow_rgba = np.empty_like(rgba)
        shadow_image.pixels.foreach_get(shadow_rgba)
        shadow_rgba[3::4] = masks[1::4]
        shadow_image.pixels.foreach_set(shadow_rgba)
        shadow_image.update()
        del shadow_rgba
    del masks
    bpy.data.images.remove(mask)
    shadow_image.filepath_raw = str(dest / "AvatarShadow.png")
    shadow_image.file_format = "PNG"
    shadow_image.save()
    image.pixels.foreach_set(rgba)
    image.update()
    image.filepath_raw = str(dest / "Avatar.png")
    image.file_format = "PNG"
    image.save()
    # Repair only fully opaque game materials. Lashes and cutout clothing keep
    # their native coverage. UV0 drives both the lit and shadow atlas.
    face_palette = None
    if face_points is not None:
        groups = []
        for slot_index, slot in enumerate(obj.material_slots):
            mat = slot.material
            if mat in opaque_face:
                groups.append(np.flatnonzero(face_mask & (material_ids == slot_index)))
        native = np.empty_like(coords)
        mesh.uv_layers[original].uv.foreach_get("vector", native)
        corners = indices.reshape(-1,3)
        fixed = recover_opaque_uvs(triangles, native.reshape(-1,2)[corners],
                                   rgba[3::4].reshape(size, size), groups)
        changed = np.any(fixed != triangles, axis=(1,2))
        if changed.any():
            coords.reshape(-1,2)[corners[changed]] = fixed[changed]
            mesh.uv_layers[atlas_name].uv.foreach_set("vector", coords)
            print(f"Restored opaque face atlas coverage on {changed.sum()} triangles", flush=True)
        # Only the ordinary opaque face shader has spare UV channels here.
        protected = [np.flatnonzero(face_mask & (material_ids == i)) for i, slot in enumerate(obj.material_slots)
                     if slot.material in opaque_face and slot.material not in (ink.keys() | eyes.keys() | hair_materials.keys())]
        ids = np.concatenate(protected) if protected else []
        if len(ids):
            from vrc.native_face import face_corner_palette, face_palette_tags
            shadows = np.empty_like(rgba)
            shadow_image.pixels.foreach_get(shadows)
            lit = face_corner_palette(fixed[ids], rgba.reshape(size, size, 4), byte_srgb=not image.is_float)
            shade = face_corner_palette(fixed[ids], shadows.reshape(size, size, 4), byte_srgb=not shadow_image.is_float)
            jaw = mesh.attributes.get("bp_jaw_shadow")
            if jaw is not None:
                occlusion = np.empty(len(mesh.vertices), dtype=np.float32)
                jaw.data.foreach_get("value", occlusion)
                polygons = np.empty(len(mesh.loop_triangles), dtype=np.int32)
                mesh.loop_triangles.foreach_get("polygon_index", polygons)
                starts = np.array([jaw_start.get(slot.material, 0.) for slot in obj.material_slots], dtype=np.float32)
                shade[:, :, 2] = face_palette_tags(shade[:, :, 2], occlusion, verts.reshape(-1, 3)[ids],
                                                   polygons[ids], starts[material_ids[ids]])
            else:
                # Older blends have no vertex mask. Preserve their baked visibility.
                shade[:, :, 2] = -4 - shade[:, :, 2]
            face_palette = corners[ids].ravel(), lit.reshape(-1, 3), shade.reshape(-1, 3)
    # Very thin braids can sample a neighboring island even with opaque alpha.
    # Repair only the dye UV. Native DI and highlights keep their original UVs.
    for slot_index, slot in enumerate(obj.material_slots):
        mat = slot.material
        if mat not in hair_materials or not hair_materials[mat][0]["atlasOpaque"] or not mat.get("bp_wig"):
            continue
        from vrc.native_face import recover_opaque_uvs, wig_coverage
        ids = [t.index for t in mesh.loop_triangles if t.material_index == slot_index]
        if not ids:
            continue
        uv = triangles[ids]
        colors = json.loads(mat["bp_color_record"])["colors"]
        coverage = wig_coverage(uv, rgba.reshape(size, size, 4), colors, byte_srgb=not image.is_float)
        if coverage is None:
            continue
        native = np.empty_like(coords)
        mesh.uv_layers[original].uv.foreach_get("vector", native)
        corners = indices.reshape(-1, 3)[ids]
        fixed = recover_opaque_uvs(uv, native.reshape(-1, 2)[corners], coverage, [np.arange(len(ids))],
                                   required=False)
        changed = np.any(fixed != uv, axis=(1, 2))
        if changed.any():
            coords.reshape(-1, 2)[corners[changed]] = fixed[changed]
            mesh.uv_layers[atlas_name].uv.foreach_set("vector", coords)
            print(f"Restored wig atlas coverage on {changed.sum()} triangles", flush=True)
    finish_atlas_mesh(obj, atlas_name, original, hair_materials, dest, eyes, ink, accessories)
    if face_palette is not None:
        loops, lit, shade = face_palette
        values = np.column_stack((lit, shade))
        for channel in range(3):
            if len(mesh.uv_layers) <= channel + 1:
                mesh.uv_layers.new(name=f"BP_Palette_{channel}", do_init=False)
            layer = mesh.uv_layers[channel + 1]
            uv = np.empty((len(mesh.loops),2), np.float32)
            layer.uv.foreach_get("vector", uv.ravel())
            uv[loops] = values[:,2*channel:2*channel+2]
            layer.uv.foreach_set("vector", uv.ravel())
        mesh.uv_layers.active = mesh.uv_layers[atlas_name]
        mesh.uv_layers[atlas_name].active_render = True

    if brow_image is not None:
        path = ink_maps.get(brow_image) or write_native_map(brow_image, dest, "BP_Brow_DI")
        return {"di": path, "color": brow_color}
