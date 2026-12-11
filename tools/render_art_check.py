"""Render fixed reference views from an exported Studio blend, without saving it.

blender -b character.blend --python-exit-code 1 -P tools/render_art_check.py -- output-dir
"""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import math
import re
import sys

import bpy
from mathutils import Vector


def eye_landmarks(mesh_object):
    """Locate each eye on the evaluated, posed character using its iris material."""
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


@contextmanager
def fixed_mix_factor(tree, mix, factor):
    socket = mix.inputs[0]
    old_value = socket.default_value
    old_input = socket.links[0].from_socket if socket.is_linked else None
    if old_input:
        tree.links.remove(socket.links[0])
    socket.default_value = factor
    try:
        yield
    finally:
        socket.default_value = old_value
        if old_input:
            tree.links.new(old_input, socket)


@contextmanager
def hair_palette_only(tree, diffuse):
    """Isolate EEVEE diffuse illumination while retaining DI, LUTs and painted glints."""
    color = diffuse.inputs["Color"].links[0].from_socket
    targets = [link.to_socket for link in diffuse.outputs[0].links]
    emission = tree.nodes.new("ShaderNodeEmission")
    try:
        tree.links.new(color, emission.inputs["Color"])
        for target in targets:
            tree.links.new(emission.outputs[0], target)
        yield
    finally:
        for target in targets:
            tree.links.new(diffuse.outputs[0], target)
        tree.nodes.remove(emission)


def render(directory):
    scene = bpy.context.scene
    character = next(obj for obj in scene.objects if obj.get("bp_slot") == "character")
    evaluated = character.evaluated_get(bpy.context.evaluated_depsgraph_get())
    center, separation = eye_landmarks(evaluated)
    if separation <= 0:
        raise ValueError("Overlapping iris centers")
    # Always write to a new folder, so before/after images remain comparable.
    directory.mkdir(parents=True, exist_ok=False)
    camera = bpy.data.cameras.new("Art comparison")
    obj = bpy.data.objects.new(camera.name, camera)
    scene.collection.objects.link(obj)
    scene.camera = obj
    camera.type = "ORTHO"
    scene.render.resolution_x = scene.render.resolution_y = 1024
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"

    def shot(name, yaw, width, drop):
        angle = math.radians(yaw)
        target = center + Vector((0, 0, -drop * separation))
        obj.location = target + Vector((math.sin(angle), -math.cos(angle), 0)) * (12 * separation)
        obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()
        camera.ortho_scale = width * separation
        scene.render.filepath = str(directory / (name + ".png"))
        bpy.ops.render.render(write_still=True)

    shot("01-face", 0, 4.5, 0)
    shot("02-ear", 72, 4.5, 0)
    shot("03-costume", 12, 10, 2.5)
    with ExitStack() as controls:
        has_hair = False
        for mat in set(character.data.materials):
            if mat and mat.use_nodes:
                tree = mat.node_tree
                diffuse = next((n for n in tree.nodes if n.type == "BSDF_DIFFUSE"
                                and n.label == "Hair palette under scene lighting"), None)
                if diffuse and diffuse.inputs["Color"].is_linked and diffuse.outputs[0].is_linked:
                    controls.enter_context(hair_palette_only(tree, diffuse))
                    has_hair = True
        if has_hair:
            shot("07-face-hair-palette", 0, 4.5, 0)
    # Keep the same model, camera, pose and light for both controls.
    # Each control bypasses exactly one part of the saved shader graph.
    if scene.world and scene.world.use_nodes:
        tree = scene.world.node_tree
        backdrop = next((n for n in tree.nodes if n.label == "Studio background"), None)
        if backdrop:
            with fixed_mix_factor(tree, backdrop, 1):
                shot("05-costume-uniform-sky", 12, 10, 2.5)
    with ExitStack() as controls:
        gates = 0
        for mat in set(character.data.materials):
            if mat and mat.use_nodes:
                for n in mat.node_tree.nodes:
                    if n.label == "AvatarSkin · specular threshold":
                        controls.enter_context(fixed_mix_factor(mat.node_tree, n, 0))
                        gates += 1
        if gates:
            shot("06-costume-without-specular-threshold", 12, 10, 2.5)
    sun = next((o for o in scene.objects if o.type == "LIGHT" and o.name == "BP 捏脸场景主光"), None)
    if sun:
        sun.rotation_euler.z += math.radians(90)
        bpy.context.view_layer.update()
        shot("04-face-key-plus-90", 0, 4.5, 0)


if __name__ == "__main__":
    render(Path(sys.argv[sys.argv.index("--") + 1]).resolve())
