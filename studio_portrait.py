"""Local previews for roster entries without an embedded portrait."""
import re
import os
import tempfile
from pathlib import Path


def eye_landmarks(mesh_object):
    """Locate each eye on the evaluated, posed character using its iris material."""
    from mathutils import Vector
    mesh = mesh_object.data
    sides = {}
    for index, material in enumerate(mesh.materials):
        match = material and re.search(r"_eye_([lr])_", material.name, re.I)
        if match:
            sides[index] = match[1].lower()
    indices = {"r": set(), "l": set()}
    for face in mesh.polygons:
        if face.material_index in sides:
            indices[sides[face.material_index]].update(face.vertices)
    centers = []
    for side in ("r", "l"):
        if not indices[side]:
            raise ValueError(f"Missing iris material or geometry for side {side}")
        points = [mesh_object.matrix_world @ mesh.vertices[i].co for i in indices[side]]
        centers.append(Vector(tuple((max(p[k] for p in points) + min(p[k] for p in points)) / 2
                                    for k in range(3))))
    return (centers[0] + centers[1]) / 2, (centers[1] - centers[0]).length


def portrait_path(home, digest, slot):
    if not re.fullmatch(r"[A-Fa-f0-9]{64}", digest or "") or slot < 1:
        raise ValueError("Invalid portrait key")
    suffix = "" if os.environ.get("BP_USE_MODS") == "0" else os.environ.get("BP_PREVIEW_MOD_SUFFIX", "")
    if not re.fullmatch(r"(?:-[0-9a-f]{16})?", suffix):
        raise ValueError("Invalid mod preview suffix")
    return Path(home) / ".c" / "p" / f"{digest.lower()}-{slot}{suffix}.png"


def render_portrait(body, target):
    """Use a disposable preview scene. Only commit the completed PNG."""
    import bpy
    from mathutils import Vector
    scene = bpy.context.scene
    center, span = eye_landmarks(body.evaluated_get(bpy.context.evaluated_depsgraph_get()))
    if span <= 0:
        raise ValueError("Missing eye separation")
    data = bpy.data.cameras.new("Portrait")
    camera = bpy.data.objects.new("Portrait", data)
    scene.collection.objects.link(camera)
    scene.camera = camera
    data.type = "ORTHO"
    data.ortho_scale = 4.6 * span
    focus = center + Vector((0, 0, 0.22 * span))
    camera.location = focus + Vector((0, -12, .45)) * span
    camera.rotation_euler = (focus - camera.location).to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_x = scene.render.resolution_y = 256
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.film_transparent = True
    scene.eevee.taa_render_samples = 8
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        png = Path(folder) / "face.png"
        scene.render.filepath = str(png)
        if "FINISHED" not in bpy.ops.render.render(write_still=True):
            raise RuntimeError("Portrait render failed")
        os.replace(png, target)
