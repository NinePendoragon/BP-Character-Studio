"""Extract the inputs of Studio's ear and body compositor passes for the PC surface shader."""
from collections import deque

import numpy as np


def continuous_leg_uv(native, projected):
    """Match the area budget of the smart projection. Reject tiled or collapsed UVs."""
    def area(uv):
        a, b = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
        return np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0])

    if (not len(native) or not np.isfinite(native).all() or not np.isfinite(projected).all()
            or native.min() < 0 or native.max() > 1):
        return None
    src, dst = area(native), area(projected)
    if np.any((src < 1e-12) & (dst > 1e-10)) or src.sum() < 1e-10 or dst.sum() < 1e-10:
        return None
    scale = np.sqrt(dst.sum() / src.sum())
    return (native - .5) * scale + .5


def atlas_opaque(tree, alpha, opacity):
    """Only bypass atlas alpha for a known opaque surface, never a cutout."""
    if alpha is not None or opacity != 1.0:
        return False
    principled = 0
    for node in tree.nodes:
        if node.type in {"BSDF_TRANSPARENT", "HOLDOUT"} or node.label == "Filtered eyelash coverage":
            return False
        if node.type == "BSDF_PRINCIPLED":
            principled += 1
            if node.inputs["Alpha"].is_linked or node.inputs["Alpha"].default_value != 1.0:
                return False
    return principled == 1


def outline_topology(entries, positions, triangles, material_ids):
    """Record triangles Unity may discard when two corners coincide at rest."""
    if len(triangles) != len(material_ids) or np.any(material_ids < 0) or np.any(material_ids >= len(entries)):
        raise ValueError("Invalid outline triangle material mapping")
    corners = np.asarray(positions, dtype=np.float32)[triangles]
    if not np.isfinite(corners).all():
        raise ValueError("Non-finite outline vertex")
    # Exact equality, including across a split seam. Never use an area threshold
    # here: many real mouth and eyelid triangles are extremely small.
    collapsed = (corners == np.roll(corners, 1, axis=1)).all(axis=2).any(axis=1)
    counts = np.bincount(material_ids, minlength=len(entries))
    duplicates = np.bincount(material_ids[collapsed], minlength=len(entries))
    materials = [dict(item, triangleCount=int(counts[i]), collapsedCount=int(duplicates[i]))
                 for i, item in enumerate(entries)]
    return {"topologyVersion": 1, "materials": materials, "faceCount": len(triangles)}


def upstream(socket):
    """Walk only the nodes feeding a particular output."""
    pending = deque(link.from_node for link in socket.links)
    seen = set()
    while pending:
        node = pending.popleft()
        if node not in seen:
            seen.add(node)
            yield node
            pending.extend(link.from_node for s in node.inputs for link in s.links)


def accessory_matcap(tree, color, surface, dest, write_map):
    """Move the generated camera-space overlay out of both temporary atlas bakes."""
    mix = next((n for n in upstream(color) if n.type == "MIX_RGB"
                and n.label == "Game armor MatCap · SP red" and not n.mute), None)
    if not mix or not mix.inputs[1].is_linked:
        return
    sp = next((n.image for n in upstream(mix.inputs[0]) if n.type == "TEX_IMAGE"), None)
    gain = next((n for n in upstream(mix.inputs[2]) if n.bl_idname == "ShaderNodeVectorMath"
                 and n.operation == "SCALE" and not n.inputs["Scale"].is_linked), None)
    if not sp or not gain or not gain.inputs[0].is_linked:
        return
    cap = gain.inputs[0].links[0].from_node
    power = gain.inputs["Scale"].default_value
    if cap.type != "TEX_IMAGE" or not cap.image or power <= 0:
        return
    slot = surface["slot"]
    if not surface.get("accessoryMask"):
        surface["accessoryMask"] = write_map(sp, dest, slot + "_SP")
    surface["accessoryMatCap"] = write_map(cap.image, dest, slot + "_MatCap")
    surface["matCapIntensity"] = power
    base = mix.inputs[1].links[0].from_socket
    for link in list(mix.outputs[0].links):
        tree.links.new(base, link.to_socket)


def skin_specular(mat, dest, write_map, cache):
    """Keep AvatarSkin's view-dependent SP input out of the diffuse atlas."""
    name = mat.name.lower()
    if ("_skin_" not in name or not ("_bdu_" in name or "_bdl_" in name)
            or "_sock" in name or mat.get("bp_sock_dye")):
        return {}
    nodes = mat.node_tree.nodes
    mask = next((n.image for n in nodes if n.type == "TEX_IMAGE" and n.label == "BP Specular mask"), None)
    result = {"bodySkin": True}
    if not mask:
        return result

    # Follow the two branches built by toon_lighting.skin_specular_gate.
    # Do not pick an unrelated multiply/threshold from a dye or shadow graph.
    gate = next((n for n in nodes if n.type == "MIX_RGB" and n.label == "AvatarSkin · specular threshold"), None)

    def scalar(socket, operation, default):
        for link in socket.links:
            node = link.from_node
            if node.type == "MATH" and node.operation == operation and not node.inputs[1].is_linked:
                return node.inputs[1].default_value
        return default

    threshold = scalar(gate.inputs[0], "LESS_THAN", None) if gate else mat.get("bp_vrc_skin_threshold")
    if threshold is None:
        return result
    gain = scalar(gate.inputs[1], "MULTIPLY", 1.0) if gate else mat.get("bp_vrc_skin_gain")
    if mask not in cache:
        cache[mask] = write_map(mask, dest, "BP_Skin_SP_" + str(len(cache)))
    result.update(skinSP=cache[mask], skinSRGB=mask.colorspace_settings.name == "sRGB",
                  skinThreshold=threshold, skinGain=gain if gain is not None else 1.0)
    return result


def ink_material(tree, mesh, dest, slot, write_map, cache):
    found = {}
    for aov in tree.nodes:
        if aov.bl_idname != "ShaderNodeOutputAOV":
            continue
        kind = {"BP Ear Outline": "ear", "BP Body Outline": "body"}.get(aov.aov_name)
        if not kind or mesh.attributes.get("_BP_EAR_REGION" if kind == "ear" else "_BP_BODY_OUTLINE_UV") is None:
            continue
        if kind == "ear":
            # Legacy blends remove the attribute entirely. Newer ones retain
            # Y for the albedo bake even when the outline channel is zero.
            region = mesh.attributes["_BP_EAR_REGION"]
            data = np.empty((len(region.data), 3), np.float32)
            region.data.foreach_get("vector", data.ravel())
            if not np.any(data[:, 0] > .5):
                continue
        nodes = list(upstream(aov.inputs["Color"]))
        for node in nodes:
            if node.type == "MATH" and node.operation == "GREATER_THAN" and node.inputs[0].is_linked:
                link = node.inputs[0].links[0]
                if link.from_node.type == "TEX_IMAGE" and link.from_socket.name == "Alpha":
                    found[kind] = link.from_node.image
                    break
        if kind not in found:
            raise ValueError("Missing DI alpha input for " + aov.aov_name)
        if kind == "ear":
            ramps = sorted((n for n in nodes if n.type == "MAP_RANGE"),
                           key=lambda n: n.inputs["From Min"].default_value)
            near, far = ramps
            distances = [near.inputs["From Min"].default_value, near.inputs["From Max"].default_value,
                         far.inputs["From Max"].default_value]
            widths = [near.inputs["To Min"].default_value, near.inputs["To Max"].default_value]
            widths.append(widths[1] + far.inputs["To Max"].default_value)
    if not found:
        return None
    result = {"slot":slot}
    if "body" in found:
        scale = next((n for n in tree.nodes if n.type == "MATH"
                      and n.get("bp_outline_part") in {"skin", "cloth"}), None)
        if scale is not None:
            result.update(outlineGroup=scale["bp_outline_part"], outlineScale=scale.inputs[1].default_value)
    for kind, image in found.items():
        if image not in cache:
            cache[image] = write_map(image, dest, "BP_Post_DI_" + str(len(cache)))
        result[kind + "DI"] = cache[image]
    if "ear" in found:
        result.update(earDistances=distances, earWidths=widths)
    return result


def oct_encode(v):
    scale = np.maximum(np.abs(v).sum(axis=1, keepdims=True), 1e-20)
    p = v[:, :2] / scale
    folded = (1 - np.abs(p[:, ::-1])) * np.where(p < 0, -1, 1)
    return np.where(v[:, 2:3] < 0, folded, p)


def accessory_edges(mesh, slots, weights, uv2):
    """Store distances across a priority seam in the spare UV2 of reflective surfaces.

    Derivatives cannot see the adjacent triangle across a hard split. The
    original map UV stays in UV3. Only consider neighbours in the same slot.
    """
    from mathutils.bvhtree import BVHTree

    for index, entry in enumerate(slots):
        if not entry or not entry[0].get("accessoryMatCap"):
            continue
        faces = [p for p in mesh.polygons if p.material_index == index]
        raised, trim = [], []
        for face in faces:
            corners = list(face.loop_indices)
            uv2[corners] = 0
            priority = weights[corners, 1]
            if np.all(priority >= .5):
                raised.append(tuple(face.vertices))
            elif np.all(priority == 0):
                trim.extend(corners)
        if not raised or not trim:
            continue
        xyz = [v.co[:] for v in mesh.vertices]
        surface = BVHTree.FromPolygons(xyz, raised)
        distances = {}
        for corner in trim:
            vertex = mesh.loops[corner].vertex_index
            if vertex not in distances:
                distances[vertex] = surface.find_nearest(xyz[vertex])[-1]
            if distances[vertex] is not None:
                # Millimetres retain precision in half-float UV streams.
                uv2[corner] = (distances[vertex] * 1000, 1)


def native_detail(gate, file, maps):
    """Only replace the baked mask when it is the original DI threshold."""
    if gate.type != "MAP_RANGE" or gate.mute or not gate.clamp or gate.interpolation_type != "LINEAR":
        return {}
    inputs = gate.inputs
    low, high = (inputs[k] for k in ("From Min", "From Max"))
    if low.is_linked or high.is_linked or abs(high.default_value - low.default_value - 1/255) > 1e-5:
        return {}
    if any(inputs[k].is_linked or inputs[k].default_value != value
           for k, value in (("To Min", 0.), ("To Max", 1.))):
        return {}

    def channel(socket, name):
        if not socket.is_linked:
            return None
        link = socket.links[0]
        split = link.from_node
        if (split.type == "SEPARATE_COLOR" and split.mode == "RGB" and not split.mute
                and link.from_socket.name == name and split.inputs[0].is_linked):
            return split.inputs[0].links[0].from_node

    signal = inputs["Value"]
    if not signal.is_linked:
        return {}
    product = signal.links[0].from_node
    has_vertex = product.type == "MATH"
    if has_vertex:
        if product.operation != "MULTIPLY" or product.mute:
            return {}
        vertex = channel(product.inputs[1], "Blue")
        if not vertex or vertex.type != "VERTEX_COLOR" or vertex.layer_name != "Color":
            return {}
        signal = product.inputs[0]
    tex = channel(signal, "Red")
    if not tex or tex.type != "TEX_IMAGE" or maps.get(tex.image) != file:
        return {}
    return dict(nativeChannels=True, detailAO=(low.default_value + high.default_value) * .5,
                detailVertex=has_vertex)


def detail_channels(mesh, slots, uv2, ears):
    """Body and cloth textures use UV3. Carry linear vertex R and B in their spare UV2."""
    if not any(entry and entry[0].get("nativeChannels") for entry in slots):
        return
    layer = mesh.color_attributes.get("Color")
    values = None
    if layer is not None:
        rgba = np.empty((len(layer.data), 4), np.float32)
        layer.data.foreach_get("color", rgba.ravel())
        values = rgba[:, (0, 2)]
        if layer.domain == "POINT":
            index = np.empty(len(uv2), np.int32)
            mesh.loops.foreach_get("vertex_index", index)
            values = values[index]
    for face in mesh.polygons:
        entry = slots[face.material_index]
        if entry and entry[0].get("nativeChannels"):
            corners = slice(face.loop_start, face.loop_start + face.loop_total)
            if ears[corners].any():
                continue
            if values is None or not entry[0].get("detailVertex", True):
                uv2[corners] = 1.
            else:
                uv2[corners] = values[corners]


def streams(mesh, slots, atlas, source_width):
    """UV4 stores width and priority. A negative priority selects the ear profile.
    UV2 on ear corners stores the physical normal in the final atlas tangent frame.
    """
    vertices = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", vertices)
    def attribute(name):
        attr = mesh.attributes.get(name)
        if attr is None:
            return np.zeros((len(vertices),3), np.float32)
        data = np.empty((len(attr.data),3), np.float32)
        attr.data.foreach_get("vector", data.ravel())
        return data[vertices] if attr.domain == "POINT" else data
    body = attribute("_BP_BODY_OUTLINE_UV")
    region = attribute("_BP_EAR_REGION")[:,0]
    weights = np.zeros((len(vertices),2), np.float32)
    is_ear = np.zeros(len(vertices), bool)
    for face in mesh.polygons:
        entry = slots[face.material_index]
        if not entry:
            continue
        item, _ = entry
        corners = slice(face.loop_start,face.loop_start+face.loop_total)
        if item.get("earDI") and np.all(region[corners] > .5):
            weights[corners,0] = source_width[corners]
            weights[corners,1] = -1
            is_ear[corners] = True
        elif item.get("bodyDI"):
            weights[corners] = body[corners,:2]
    encoded = np.zeros_like(weights)
    if is_ear.any():
        mesh.calc_loop_triangles()
        triangles = np.array([t.loops[:] for t in mesh.loop_triangles], dtype=np.int32)
        corners = triangles[is_ear[triangles].all(axis=1)]
        xyz = np.empty((len(mesh.vertices),3), np.float32)
        mesh.vertices.foreach_get("co",xyz.ravel())
        from bp_character.ear_post import ear_geometry_normals
        normals = ear_geometry_normals(xyz, vertices[corners])
        mesh.calc_tangents(uvmap=atlas)
        loops = np.flatnonzero(is_ear)
        tangent = np.empty((len(vertices),3), np.float32)
        signs = np.empty(len(vertices), np.float32)
        normal = np.empty_like(tangent)
        mesh.loops.foreach_get("tangent", tangent.ravel())
        mesh.loops.foreach_get("bitangent_sign", signs)
        mesh.corner_normals.foreach_get("vector", normal.ravel())
        bitangent = np.cross(normal[loops], tangent[loops]) * signs[loops,None]
        basis = np.stack((tangent[loops], bitangent, normal[loops]),axis=1)
        encoded[loops] = oct_encode(np.einsum("lij,lj->li",basis,normals[vertices[loops]]))
        mesh.free_tangents()
    return weights, encoded, is_ear
