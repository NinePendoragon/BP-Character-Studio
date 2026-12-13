"""Transient WPF turntable, using evaluated pose, visible triangles and current dye images."""
import numpy as np


def _texture(mat):
    nodes = mat.node_tree.nodes if mat.use_nodes else ()
    image = next((node.image for node in nodes if node.type == 'TEX_IMAGE' and node.image
                  and (node.name == "BP dyed texture" or node.image.name.startswith("BP iris diffuse"))), None)
    if image is None:
        rgb = np.clip(mat.diffuse_color[:3], 0, 1) ** (1 / 2.2)
        return np.array([[(*reversed(rgb * 255), 255)]], dtype=np.uint8)
    w, h = image.size
    pixels = np.empty((h, w, 4), np.float32)
    image.pixels.foreach_get(pixels.ravel())
    step = max(1, (max(w, h) + 255) // 256)
    pixels = pixels[::-1, :, :][::step, ::step]
    pixels[:, :, 3] = 1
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
    with path.open('wb') as stream:
        for index, mat in enumerate(mesh.materials):
            if not mat or "outline" in mat.name.lower() or mat.get("bp_glasses"):
                continue
            ids = corners[groups == index].ravel()
            if not ids.size:
                continue
            pixels = _texture(mat)
            points = np.column_stack((position[verts[ids]], uv[ids], normals[ids])).astype('<f4')
            stream.write(np.array([len(ids), pixels.shape[1], pixels.shape[0]], '<i4').tobytes())
            stream.write(pixels.tobytes())
            stream.write(points.tobytes())
