"""Transient WPF turntable, using evaluated pose, visible triangles and current dye images."""
import json

import numpy as np


def _pixels(image):
    w, h = image.size
    pixels = np.empty((h, w, 4), np.float32)
    image.pixels.foreach_get(pixels.ravel())
    return pixels[::-1]


def _texture(mat, effects, cutoff=None):
    nodes = mat.node_tree.nodes if mat.use_nodes else ()
    image = next((node.image for node in nodes if node.type == 'TEX_IMAGE' and node.image
                  and (node.name == "BP dyed texture" or node.image.name.startswith("BP iris diffuse"))), None)
    mask = None
    if cutoff is not None or effects.get("punchThrough"):
        mask = next((n.image for n in nodes if n.label == "BP Specular mask" and n.image), None)
    if image is None:
        rgb = np.clip(mat.diffuse_color[:3], 0, 1) ** (1 / 2.2)
        pixels = np.array([[(*rgb, 1.)]], dtype=np.float32)
    else:
        pixels = _pixels(image)
    h, w = pixels.shape[:2]
    if mask:
        w, h = max(w, mask.size[0]), max(h, mask.size[1])
    step = max(1, (max(w, h) + 255) // 256)

    def sample(data):
        y = np.arange(0, h, step) * data.shape[0] // h
        x = np.arange(0, w, step) * data.shape[1] // w
        return data[y[:, None], x]

    # Dye alpha stores packed data. Masked cloth and veils use different SP tests.
    pixels = sample(pixels)
    pixels[:, :, 3] = effects.get("opacity", 1.)
    if mask:
        alpha = sample(_pixels(mask))[:, :, 3]
        pixels[:, :, 3] *= alpha if cutoff is None else alpha >= cutoff
    return (np.clip(pixels[:, :, [2, 1, 0, 3]], 0, 1) * 255).astype('u1')


def write_turntable(body, path):
    import bpy
    obj = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = obj.data
    def read(collection, field, size, dtype='f4'):
        values = np.empty(len(collection) * size, dtype)
        collection.foreach_get(field, values)
        return values.reshape((-1, size))

    matrix = np.asarray(obj.matrix_world)
    center = np.mean(obj.bound_box, axis=0)
    position = (read(mesh.vertices, "co", 3) - center) @ matrix[:3, :3].T
    height = np.ptp(np.asarray(obj.bound_box) @ matrix[:3, :3].T, axis=0)[2]
    position = position[:, [0, 2, 1]] / (height * 1.12)
    position[:, 2] *= -1
    normals = read(mesh.corner_normals, "vector", 3) @ np.linalg.inv(matrix[:3, :3])
    normals = normals[:, [0, 2, 1]]
    normals[:, 2] *= -1
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1.e-8)
    uv = read(mesh.uv_layers.active.data, "uv", 2)
    uv[:, 1] = 1 - uv[:, 1]
    corners = read(mesh.loop_triangles, "loops", 3, 'i4')
    groups = read(mesh.loop_triangles, "material_index", 1, 'i4').ravel()
    verts = read(mesh.loops, "vertex_index", 1, 'i4').ravel()
    # WPF draws the models in stream order. Draw faces and hair before veils.
    parts = [(index, mat, json.loads(mat.get("bp_accessory_effects", "{}")))
             for index, mat in enumerate(mesh.materials)
             if mat and "outline" not in mat.name.lower() and not mat.get("bp_glasses")]
    with path.open('wb') as stream:
        for index, mat, effects in sorted(parts, key=lambda row: row[2].get("blend", False)):
            ids = corners[groups == index].ravel()
            if not ids.size:
                continue
            pixels = _texture(mat, effects if effects.get("blend") else {}, mat.get("bp_outer_cutoff"))
            points = np.column_stack((position[verts[ids]], uv[ids], normals[ids])).astype('<f4')
            stream.write(np.array([len(ids), pixels.shape[1], pixels.shape[0]], '<i4').tobytes())
            stream.write(pixels.tobytes())
            stream.write(points.tobytes())
