"""Prepare material maps, outline geometry and packed UV charts for baking."""
from pathlib import Path
import json

import bpy
import numpy as np

from .rig_export import select


def write_native_map(image, dest, stem):
    # Preserve compressed or channel-packed source bytes, including HI2 island IDs.
    data = (image.packed_file.data if image.packed_file else
            Path(bpy.path.abspath(image.filepath, library=image.library)).read_bytes())
    suffix = ".png" if data.startswith(b"\x89PNG\r\n\x1a\n") else Path(image.filepath).suffix.lower()
    if suffix not in {".tga", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
        raise ValueError(f"Unsupported native texture: {image.name} ({suffix})")
    target = dest / (stem + suffix)
    target.write_bytes(data)
    return target.name


def native_hair(tree, lit, dest, index, original):
    nodes = {node.label: node for node in tree.nodes if node.label}
    strand = nodes.get("Hair palette with original DI")
    highlight = nodes.get("Hair highlight atlas")
    atlas = nodes.get("BP VRChat hair highlight")
    if not strand and not highlight and not atlas:
        return lit, None
    slot = f"BP_Hair_{index}"
    info = {"slot": slot, "di": "", "hi": "", "diSRGB": True}
    uv_hi = original
    if strand:
        source = nodes["Original hair DI · UV0"].image
        info["di"] = write_native_map(source, dest, slot + "_DI")
        info["diSRGB"] = source.colorspace_settings.name == "sRGB"
        lit = strand.inputs[2]  # Only bake the dye. Sample DI once, at native UVs, in Unity.
    if atlas:
        info["hi"] = write_native_map(atlas.image, dest, slot + "_HI2")
        uv_hi = atlas["uv"] or original
        info.update({k: atlas[k] for k in ("exponent", "fraction", "power", "scale", "intensity")})
    elif highlight:
        info["hi"] = write_native_map(highlight.image, dest, slot + "_HI2")
        uv_hi = nodes["Highlight UV"].uv_map or original

        def upstream(node, socket):
            return node.inputs[socket].links[0].from_node

        offset = upstream(nodes["Signed centroid distance in UV"], "X")
        amount = upstream(offset, 1)
        response = upstream(upstream(amount, 0), 1)
        fresnel = upstream(response, 0)
        power = upstream(upstream(fresnel, 1), 1)
        glossy = next(n for n in tree.nodes if n.bl_idname in
                      {"ShaderNodeBsdfGlossy", "ShaderNodeBsdfAnisotropic"} and
                      n.inputs["Color"].is_linked and
                      n.inputs["Color"].links[0].from_node.type == "MATH")
        info.update(exponent=power.inputs[1].default_value, fraction=fresnel.inputs[0].default_value,
                    power=response.inputs[1].default_value, scale=amount.inputs[1].default_value,
                    intensity=upstream(glossy, "Color").inputs[1].default_value)
    return lit, (info, uv_hi)


def native_eye_material(tree, shader, dest, index):
    nodes = {n.label: n for n in tree.nodes if n.label}
    slot = f"BP_Eye_{index}"
    if "Filtered eyelash coverage" in nodes:
        image = nodes["Filtered eyelash coverage"].image
        return {"slot": slot, "lash": write_native_map(image, dest, slot + "_Coverage")}
    if "BP iris diffuse" in nodes:
        image = nodes["BP iris diffuse"].image
        item = {"slot": slot, "iris": write_native_map(image, dest, slot + "_Iris")}
        gain = nodes.get("Authored eye glint")
        if gain:
            source = gain.inputs[0].links[0].from_node.image
            item["spec"] = write_native_map(source, dest, slot + "_SP")
            item["emission"] = list(shader.inputs["Emission Color"].default_value[:3])
            item["strength"] = gain.inputs[1].default_value
        return item


def finish_atlas_mesh(obj, atlas_name, original, hair, dest, eyes=None, ink=None, accessories=None):
    mesh = obj.data
    eyes = eyes or {}
    ink = ink or {}
    accessories = accessories or {}
    surfaces = {**{mat: (item, original) for mat, item in ink.items()}, **hair, **{mat: (item, original) for mat, item in eyes.items()}}
    surfaces.update({mat: (item, original) for mat, item in accessories.items()})
    for mat, (entry, _) in surfaces.items():
        if mat.get("bp_material_label"):
            entry["label"] = mat["bp_material_label"]
    has_accessories = any(slot.material and slot.material.get("bp_accessory_family") for slot in obj.material_slots)
    slots = [surfaces.get(slot.material) for slot in obj.material_slots]
    # Snapshot per-corner coordinates before clearing the source UV layers or materials.
    native_layers = {}
    source_names = {uv for _, uv in hair.values()}
    if surfaces:
        source_names.add(original)
    for name in source_names:
        coords = np.empty(len(mesh.loops) * 2, dtype=np.float32)
        mesh.uv_layers[name].uv.foreach_get("vector", coords)
        native_layers[name] = coords.reshape(-1, 2)
    indices = np.zeros(len(mesh.polygons), dtype=np.int32)
    entries = list(surfaces.values())
    if entries:
        offsets = {item["slot"]: i for i, (item, _) in enumerate(entries, 1)}
        highlight_uv = np.zeros((len(mesh.loops), 2), dtype=np.float32)
        for face in mesh.polygons:
            entry = slots[face.material_index]
            if entry:
                item, uv = entry
                indices[face.index] = offsets[item["slot"]]
                corners = slice(face.loop_start, face.loop_start + face.loop_total)
                highlight_uv[corners] = native_layers[uv][corners]
    if ink:
        from vrc.surface_ink import accessory_edges, detail_channels, streams
        widths = np.ones(len(mesh.loops), np.float32)
        if len(mesh.uv_layers) > 2:
            source_uv = np.empty((len(mesh.loops),2), np.float32)
            mesh.uv_layers[1].uv.foreach_get("vector", source_uv.ravel())
            widths = source_uv[:,0]
        weights, ear_normals, ears = streams(mesh, slots, atlas_name, widths)
        detail_channels(mesh, slots, native_layers[original], ears)
        accessory_edges(mesh, slots, weights, native_layers[original])
        native_layers[original][ears] = ear_normals[ears]
    for name in list(mesh.uv_layers.keys()):
        if name != atlas_name:
            mesh.uv_layers.remove(mesh.uv_layers[name])
    if entries:
        for name, coords in (("BP_Hair_DI", native_layers[original]), ("BP_Hair_HI2", highlight_uv)):
            layer = mesh.uv_layers.new(name=name, do_init=False)
            layer.uv.foreach_set("vector", coords.ravel())
        if ink:
            mesh.uv_layers.new(name="BP_Post_Weight", do_init=False).uv.foreach_set("vector", weights.ravel())
        mesh.uv_layers.active = mesh.uv_layers[atlas_name]
        mesh.uv_layers[atlas_name].active_render = True
    mesh.materials.clear()
    mesh.materials.append(bpy.data.materials.new("BP Avatar"))
    for item, _ in entries:
        placeholder = bpy.data.materials.new(item["slot"])
        mesh.materials.append(placeholder)
        item["slot"] = placeholder.name
    mesh.polygons.foreach_set("material_index", indices)
    if ink:
        from bp_lighting.blender_nodes import scene_compositor
        scene_tree = scene_compositor(bpy.context.scene)
        ear_mix = next((n for n in scene_tree.nodes if n.label == "耳部 · 游戏屏幕空间勾线"), None) if scene_tree else None
        for mat, item in ink.items():
            if item.get("earDI") and ear_mix:
                color = next(s for s in reversed(list(ear_mix.inputs)) if s.enabled and s.type == "RGBA")
                item["earColor"] = list(color.default_value[:3])
        (dest / "SurfaceInk.json").write_text(json.dumps({"materials":list(ink.values()),
            "earCorners":int(ears.sum()), "bodyCorners":int(np.count_nonzero((weights[:,0]>0)&~ears))}),encoding="utf-8")
    if eyes:
        (dest / "Eyes.json").write_text(json.dumps({"materials": list(eyes.values())}), encoding="utf-8")
    if accessories or has_accessories:
        (dest / "AccessorySurfaces.json").write_text(json.dumps({"materials": list(accessories.values())}), encoding="utf-8")
    if hair:
        (dest / "Hair.json").write_text(json.dumps({"materials": [item for item, _ in hair.values()]}),
                                       encoding="utf-8")


def outline_parameters(mat):
    nodes = list(mat.node_tree.nodes)
    info = {"slot": "", "color": list(mat.diffuse_color[:3])}
    ramps = sorted((n for n in nodes if n.label == "距离区间（米）"),
                   key=lambda n: n.inputs["From Min"].default_value)
    if ramps:
        near, far = ramps
        power = next(n for n in nodes if n.label == "沿反向壳法线扩张")
        depth = next(n for n in nodes if n.label == "Z_Shift（米）")
        info.update(distances=[near.inputs["From Min"].default_value, near.inputs["From Max"].default_value,
                               far.inputs["From Max"].default_value],
                    widthSteps=[near.inputs["To Max"].default_value, far.inputs["To Max"].default_value],
                    normalScale=power.inputs[1].default_value, depthShift=depth.inputs[1].default_value)
    return info


def separate_outline(obj, dest):
    import bmesh
    from vrc.surface_ink import outline_topology

    mesh = obj.data
    flags = mesh.attributes.get("bp_native_outline")
    if flags is None:
        return None
    selected = np.empty(len(mesh.polygons), dtype=np.bool_)
    flags.data.foreach_get("value", selected)
    if not selected.any():
        return None
    tint = next((list(mat.diffuse_color[:3]) for mat in mesh.materials
                 if mat and "_skin_" in mat.name.lower() and "_fac_" in mat.name.lower()), None)
    # The near displacement and winding are already present on the game's hull.
    # Keep the hull out of the colour bake. Rejoin it before native facial shapes are built.
    previous = set(bpy.context.scene.objects)
    select(obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.select_all(action="DESELECT")
    edit = bmesh.from_edit_mesh(mesh)
    edit.faces.ensure_lookup_table()
    for index in np.flatnonzero(selected):
        edit.faces[int(index)].select_set(True)
    bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    bpy.ops.mesh.separate(type="SELECTED")
    bpy.ops.object.mode_set(mode="OBJECT")
    shell, = set(bpy.context.scene.objects) - previous
    shell.name = "BP Native Outline"
    mesh = shell.data
    if len(mesh.polygons) != int(selected.sum()):
        raise ValueError("Native outline face count changed during separation")

    indices = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("material_index", indices)
    entries = []
    placeholders = []
    used, remapped = np.unique(indices, return_inverse=True)
    for index in used:
        mat = mesh.materials[int(index)]
        info = outline_parameters(mat)
        if mat.get("bp_material_label"):
            info["label"] = mat["bp_material_label"]
        placeholder = bpy.data.materials.new(f"BP_Ink_{len(entries)}")
        info["slot"] = placeholder.name
        placeholders.append(placeholder)
        entries.append(info)
    weights = np.zeros((len(mesh.loops), 2), dtype=np.float32)
    attr = mesh.attributes.get("_BP_OUTLINE_RGB")
    if any("distances" in item for item in entries):
        if attr is None or attr.domain not in {"POINT", "CORNER"}:
            raise ValueError("Missing original outline weights on exported shell")
        rgb = np.empty((len(attr.data), 3), dtype=np.float32)
        attr.data.foreach_get("vector", rgb.ravel())
        if attr.domain == "POINT":
            vertices = np.empty(len(mesh.loops), dtype=np.int32)
            mesh.loops.foreach_get("vertex_index", vertices)
            rgb = rgb[vertices]
        weights[:] = rgb[:, :2]
        patches = mesh.attributes.get("bp_face_regions")
        if tint is not None and patches and patches.domain == "POINT" and bpy.context.scene.get("bp_native_face_skin"):
            regions = np.empty((len(mesh.vertices), 3), np.float32)
            patches.data.foreach_get("vector", regions.ravel())
            corners = np.empty(len(mesh.loops), np.int32)
            mesh.loops.foreach_get("vertex_index", corners)
            # R is a 0..1 width. Tag whole jaw and mouth triangles in
            # separate UV ranges without changing their displacement.
            region = -regions[corners, 2]
            marked = (region == 1) | (region == 2)
            weights[marked, 0] += 2 * region[marked]
            starts = np.empty(len(mesh.polygons), np.int32)
            mesh.polygons.foreach_get("loop_start", starts)
            for slot in np.unique(remapped.ravel()[marked[starts]]):
                entries[int(slot)]["faceTint"] = tint
    for name in list(mesh.uv_layers.keys()):
        mesh.uv_layers.remove(mesh.uv_layers[name])
    mesh.uv_layers.new(name="BP_Ink_RG", do_init=False).uv.foreach_set("vector", weights.ravel())
    mesh.materials.clear()
    for placeholder in placeholders:
        mesh.materials.append(placeholder)
    mesh.polygons.foreach_set("material_index", remapped.astype(np.int32))
    mesh.calc_loop_triangles()
    triangles = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
    polygons = np.empty(len(triangles), dtype=np.int32)
    positions = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.loop_triangles.foreach_get("vertices", triangles.ravel())
    mesh.loop_triangles.foreach_get("polygon_index", polygons)
    mesh.vertices.foreach_get("co", positions.ravel())
    manifest = outline_topology(entries, positions, triangles, remapped.ravel()[polygons])
    (dest / "Outline.json").write_text(json.dumps(manifest), encoding="utf-8")
    print(f"VRChat native outline: {len(triangles)} triangles, {len(entries)} materials", flush=True)
    select(obj)
    return shell


def pack_atlas(mesh, original, atlas, size):
    """Pack each leg material in one rectangle, even across disconnected mesh rings."""
    import bmesh
    from vrc.surface_ink import continuous_leg_uv
    slots = {i: [] for i, mat in enumerate(mesh.materials) if mat and
             "_bdl_" in mat.name.lower() and ("_socks" in mat.name.lower() or "_skin_" in mat.name.lower())}
    bpy.ops.uv.select_all(action="SELECT")
    bm = bmesh.from_edit_mesh(mesh)
    src, dst = bm.loops.layers.uv[original], bm.loops.layers.uv[atlas]
    if slots:
        for face in bm.faces:
            if face.material_index in slots:
                slots[face.material_index].append(face)
    charts = {}
    remaining_faces = len(bm.faces)
    for index, faces in slots.items():
        if not faces or any(len(f.loops) != 3 for f in faces):
            continue
        loops = [loop for face in faces for loop in face.loops]
        uv = np.array([loop[src].uv for loop in loops]).reshape(-1, 3, 2)
        projected = np.array([loop[dst].uv for loop in loops]).reshape(-1, 3, 2)
        chart = continuous_leg_uv(uv, projected)
        if chart is None:
            continue
        # Packing the original islands separately reintroduces seams at the
        # stock game's mesh section boundaries. Reserve their common UV bounds.
        points = chart.reshape(-1, 2)
        lo, hi = points.min(0), points.max(0)
        quad = bm.faces.new([bm.verts.new((x, y, 0)) for x, y in
                             (lo, (hi[0], lo[1]), hi, (lo[0], hi[1]))])
        quad.select_set(True)
        for loop in quad.loops:
            loop[dst].uv = loop.vert.co.xy
        # Newer Blender versions keep UV selection on the BMesh elements.
        if hasattr(quad, "uv_select_set"):
            quad.uv_select_set(True)
        else:
            for loop in quad.loops:
                loop[dst].select = loop[dst].select_edge = True
        for face in faces:
            face.select = False
        charts[index] = quad, loops, (points - lo) / (hi - lo)
        remaining_faces -= len(faces)
    if charts:
        if hasattr(bm, "uv_select_flush_mode"):
            if bpy.context.scene.tool_settings.use_uv_select_sync:
                bm.uv_select_sync_from_mesh()
            bm.uv_select_flush_mode()
        bmesh.update_edit_mesh(mesh)
    # Blender 4.4 can stall packing a rectangle with a lone triangle in CONVEX mode.
    shape = "AABB" if charts and remaining_faces <= 1 else "CONVEX"
    bpy.ops.uv.pack_islands(rotate=True, margin_method="FRACTION", margin=3 / size,
                            shape_method=shape)
    for quad, loops, local in charts.values():
        origin, u, _, v = np.array([loop[dst].uv for loop in quad.loops])
        for loop, point in zip(loops, origin + local @ np.stack((u - origin, v - origin))):
            loop[dst].uv = point
        bmesh.ops.delete(bm, geom=list(quad.verts), context="VERTS")
    if charts:
        bmesh.update_edit_mesh(mesh)
        bpy.ops.mesh.select_all(action="SELECT")
    return [mesh.materials[i].name for i in charts]


def wire_atlas_masks(tree, color, alpha, opacity, visibility):
    """Connect coverage (R) and shadow visibility (G) to the mask emission."""
    channels = tree.nodes.new("ShaderNodeCombineColor")
    channels.mode = "RGB"
    for i, source in enumerate((alpha, visibility)):
        if source is None:
            channels.inputs[i].default_value = opacity if i == 0 else 1.
            continue
        if source.type in {"RGBA", "VECTOR"}:
            split = tree.nodes.new("ShaderNodeSeparateColor")
            split.mode = "RGB"
            tree.links.new(source, split.inputs[0])
            source = split.outputs[0]
        tree.links.new(source, channels.inputs[i])
    tree.links.new(channels.outputs[0], color)
