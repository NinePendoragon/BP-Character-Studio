"""Convert a Studio .blend in a disposable background Blender process."""
from pathlib import Path
from tempfile import TemporaryDirectory

import json
import sys

import bpy
import numpy as np

# Blender can execute this file directly or load it through vrc.studio_export.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vrc.atlas_bake import bake
from vrc.atlas_mesh import (finish_atlas_mesh, native_eye_material, native_hair, outline_parameters,
                            pack_atlas, separate_outline, wire_atlas_masks, write_native_map)
from vrc.rig_export import (convert_rig, human_names, reconnect_mod_controls, select, set_t_pose,
                            verify_skin, _ear_lighting)


def matching_face_recipe(recipe_path):
    import hashlib
    with Path(bpy.data.filepath).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    recipe = json.loads(recipe_path.read_text(encoding="utf-8"))
    if recipe.get("modelDigest") != digest:
        raise ValueError("Game facial poses do not match this Studio model")
    return recipe


def face_pose_channels(body, rig):
    """Use the selected face's Blender actions or the same cooked pose in game axes."""
    from mathutils import Matrix

    from face_poses import POSES
    labels = [label for options in POSES.values() for label in options]
    controls = bpy.data.objects[body["bp_pose_controls"]]
    result = {}
    for label in labels:
        action = bpy.data.actions.get("Face · " + label)
        if not action or not action.get("bp_source", "").endswith("/" + label):
            continue
        # Studio face actions store one local quaternion/location/scale sample.
        channels = {}
        for layer in action.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    for curve in bag.fcurves:
                        path = curve.data_path
                        parts = path.split('"')
                        if len(parts) != 3 or parts[0] != "pose.bones[":
                            continue
                        name, field = parts[1], parts[2].removeprefix("].")
                        if name not in rig.pose.bones or field not in {"location", "rotation_quaternion", "scale"}:
                            continue
                        channel = channels.setdefault(name, {})
                        default = {"location": (0, 0, 0), "rotation_quaternion": (1, 0, 0, 0), "scale": (1, 1, 1)}
                        channel.setdefault(field, list(default[field]))[curve.array_index] = curve.evaluate(1.0)
        from mathutils import Quaternion, Vector
        if not channels:
            continue
        result[label] = {name: Matrix.LocRotScale(Vector(c["location"]),
                                                  Quaternion(c["rotation_quaternion"]), Vector(c["scale"]))
                         for name, c in channels.items()}

    recipe_path = Path(__file__).with_name("NativeFacePoses.json")
    if recipe_path.is_file():
        recipe = matching_face_recipe(recipe_path)
    elif Path(__file__).with_name("face_poses.py").is_file():
        folder = Path(__file__).resolve().parent
        sys.path[:0] = [str(folder), str(folder.parent)]
        from face_poses import prepare
        try:
            recipe = prepare(bpy.context.scene)
        except (ImportError, OSError, KeyError, ValueError) as exc:
            print(f"Game facial poses unavailable: {exc}", flush=True)
            return result
    else:
        return result

    face = next(o for o in bpy.context.scene.objects if o.type == "ARMATURE" and o.get("bp_slot") == "face_surface")
    gltf_to_blender = np.array([[1,0,0],[0,0,-1],[0,1,0]])
    axes = {}
    for name, world in recipe["restWorld"].items():
        bone = face.pose.bones.get(name)
        if bone is None:
            continue
        link = next((c for c in bone.constraints if c.type == "COPY_TRANSFORMS" and c.target == controls), None)
        if not link or link.subtarget not in rig.pose.bones:
            continue
        edit = np.asarray(face.matrix_basis @ bone.bone.matrix_local)[:3, :3]
        correction = np.linalg.solve(gltf_to_blender @ np.array(world)[:3, :3], edit)
        axis = Matrix(correction.tolist()).to_quaternion().to_matrix().to_4x4()
        axes[name] = link.subtarget, axis
    for label, pose in recipe["poses"].items():
        if label in result:
            continue
        result[label] = {axes[n][0]: axes[n][1].transposed() @ Matrix(delta) @ axes[n][1]
                         for n, delta in pose["deltas"].items() if n in axes}
    return result


def bake_face_shapes(obj, rig, poses, stage, native=None):
    if not poses:
        return
    deps = bpy.context.evaluated_depsgraph_get()
    def evaluated_positions():
        bpy.context.view_layer.update()
        data = obj.evaluated_get(deps).data
        points = np.empty((len(data.vertices), 3), dtype=np.float32)
        data.vertices.foreach_get("co", points.ravel())
        return points

    rest = evaluated_positions()
    basis = obj.shape_key_add(name="Basis", from_mix=False)
    original = np.empty_like(rest)
    basis.data.foreach_get("co", original.ravel())
    from face_poses import menu_label
    records = []
    for label, channels in poses.items():
        if native:
            surface, selected, source, axes = native
            delta = np.zeros_like(rest)
            delta[selected] = (surface.evaluate(channels["deltas"]) - surface.neutral)[source] @ axes
        else:
            saved = {n: rig.pose.bones[n].matrix_basis.copy() for n in channels}
            try:
                for n, mat in channels.items():
                    rig.pose.bones[n].matrix_basis = mat
                delta = evaluated_positions() - rest
            finally:
                for n, mat in saved.items():
                    rig.pose.bones[n].matrix_basis = mat
                bpy.context.view_layer.update()
        distance = np.linalg.norm(delta, axis=1)
        if not np.isfinite(distance).all() or distance.max() < 1e-5:
            raise ValueError(f"Game facial pose failed to move the exported skin: {label}")
        key = obj.shape_key_add(name=label, from_mix=False)
        key.data.foreach_set("co", (original + delta).ravel())
        key.value = 0
        group, title = menu_label(label)
        records.append({"name": label, "group": group, "title": title, "movingVertices": int(np.count_nonzero(distance > 1e-5)),
                        "maxDisplacement": float(distance.max())})
        print(f"VRChat face {label}: {np.count_nonzero(distance > 1e-5)} moving vertices, "
              f"maximum {distance.max()*1000:.2f} mm", flush=True)
    if not np.allclose(evaluated_positions(), rest, atol=1e-6, rtol=0):
        raise ValueError("Neutral face changed after baking expression shapes")
    (stage / "FaceShapes.json").write_text(json.dumps({"shapes": records}), encoding="utf-8")


def main(destination=None, command_pack=False):
    source = Path(bpy.data.filepath)
    body = bpy.data.objects.get("Character")
    if not body or body.get("bp_slot") != "character":
        raise ValueError("Select a BP Character Studio character .blend")
    rig_only = "--rig-only" in sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else False
    dest = source.with_name(source.stem + ("-VRC-rig" if rig_only else "-VRC"))
    if destination is not None:
        dest = Path(destination)
    if dest.exists():
        raise FileExistsError(f"Output already exists: {dest}")
    recipe = None
    if not rig_only:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from garment_chains import recipe_for, write_bindings
        recipe = recipe_for(bpy.context.scene)
    obj, rig = convert_rig(body, live_cloth=not rig_only, garment_recipe=recipe)
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / dest.name
        stage.mkdir()
        shell = None
        garments = []
        has_emotes = False
        normal_bake = None
        if rig_only:
            for item in list(bpy.context.scene.objects):
                if item not in (rig, obj):
                    bpy.data.objects.remove(item, do_unlink=True)
            select(rig)
            rig.show_in_front = True
            for area in bpy.context.screen.areas if bpy.context.screen else ():
                if area.type == "VIEW_3D":
                    area.spaces.active.overlay.show_bones = True
            bpy.ops.wm.save_as_mainfile(filepath=str(stage / "Rig.blend"), copy=True)
        else:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from cloth_export import footwear_points, move_cloth_sections
            from assemble import facial_placeholders, remove_facial_placeholders
            shell = separate_outline(obj, stage)
            # Older Studio files still contain the origin marker. Detect it
            # before material merging, then keep the existing atlas layout.
            placeholders = facial_placeholders(obj)
            shoe_points = footwear_points(obj)
            brow_material = bake(obj, stage)
            remove_facial_placeholders(obj.data, placeholders)
            brow_uv = {}
            garments = move_cloth_sections(body, obj, rig, stage, select, human_names(), shoe_points)
            write_bindings(recipe, body, rig, human_names(), stage)
            scene = bpy.context.scene
            if scene.get("bp_native_face_skin"):
                import base64
                import zlib
                from native_face import FaceSurface, face_mapping
                from face_poses import prepare
                from gltf_arrays import brow_ink_uvs
                glb = zlib.decompress(base64.b85decode(bpy.data.texts[scene["bp_native_face_skin"]].as_string()))
                surface = FaceSurface(glb)
                if shell is not None:
                    # The game's mouth hull surrounds the moving teeth. A separate
                    # renderer misses SDK-driven blink/viseme weights as well as FX.
                    shell.data.uv_layers[0].name = obj.data.uv_layers[0].name
                    select(obj)
                    shell.select_set(True)
                    bpy.ops.object.join()
                    shell = None
                    manifest = stage / "Outline.json"
                    outline = json.loads(manifest.read_text(encoding="utf-8"))
                    outline["onCharacter"] = True
                    manifest.write_text(json.dumps(outline), encoding="utf-8")
                ids = np.empty(len(obj.data.vertices), dtype=np.int32)
                obj.data.attributes["bp_face_vertex_id"].data.foreach_get("value", ids)
                positions = np.empty((len(ids), 3), dtype=np.float32)
                obj.data.vertices.foreach_get("co", positions.ravel())
                mapping = face_mapping(ids, positions, surface.neutral, surface.outlines)
                ear_normals = _ear_lighting(obj.data, surface, mapping)
                original_uv = brow_ink_uvs(glb)
                brow_uv = {int(i): original_uv[j] for i, j in zip(*mapping[:2]) if j in original_uv}
                recipe_file = Path(__file__).with_name("NativeFacePoses.json")
                recipe = matching_face_recipe(recipe_file) if recipe_file.is_file() else prepare(scene)
                poses = recipe["poses"]
                bake_face_shapes(obj, rig, poses, stage, (surface, *mapping))
                normal_bake = positions, mapping, surface, poses, ear_normals
            else:
                bake_face_shapes(obj, rig, face_pose_channels(body, rig), stage)
            if command_pack:
                from studio_export import export_commands
                export_commands(body, rig, stage)
            from emotes import install
            has_emotes = (destination is None or command_pack) and install(body, rig, human_names(), stage)
            if has_emotes:
                # FBX steps the scene through every take. The original Blender
                # garment simulations and preview rigs have already been converted.
                exported = {rig, obj, shell, *garments}
                for item in list(bpy.context.scene.objects):
                    if item not in exported:
                        bpy.data.objects.remove(item, do_unlink=True)
        select(rig)
        obj.select_set(True)
        for garment in garments:
            garment.select_set(True)
        if shell:
            shell.select_set(True)
        result = bpy.ops.export_scene.fbx(filepath=str(stage / "Avatar.fbx"), use_selection=True,
                                           add_leaf_bones=False, bake_anim=has_emotes, use_mesh_modifiers=False,
                                           bake_anim_use_nla_strips=has_emotes, bake_anim_use_all_actions=False,
                                           # A constant bent finger still needs keys on its stationary rotation axis.
                                           bake_anim_use_all_bones=True, bake_anim_force_startend_keying=True,
                                           bake_anim_simplify_factor=0.1,
                                           apply_scale_options="FBX_SCALE_UNITS", axis_forward="-Z", axis_up="Y")
        if "FINISHED" not in result:
            raise RuntimeError("FBX export failed")
        if normal_bake:
            import importlib
            from native_face import set_fbx_shape_normals, write_face_normals, write_fbx_tree
            addon = next(name.rsplit(".",1)[0] for name in sys.modules if name.endswith("io_scene_fbx.export_fbx_bin"))
            path = stage / "Avatar.fbx"
            tree, version = importlib.import_module(addon + ".parse_fbx").parse(str(path))
            set_fbx_shape_normals(tree, *normal_bake)
            write_fbx_tree(path, tree, version, importlib.import_module(addon + ".encode_bin"))
            write_face_normals(tree, path, stage / "FaceNormals.json",
                               brow_uv=brow_uv, brow_material=brow_material)
        if destination is None and not rig_only and "--unity-import" not in sys.argv:
            from shutil import copy2
            scripts = Path(__file__).parent
            (stage / "Editor").mkdir()
            copy2(scripts / "Editor" / "BPAvatarBuilder.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPExportPicker.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPStableGaze.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPFaceNormals.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPHandPoseCheck.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPGarmentPhysics.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPWinterHem.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPGarmentChains.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPGameEmotes.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPStances.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPGroundMotion.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPFaceMenu.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPCommandLibrary.cs", stage / "Editor")
            copy2(scripts / "Editor" / "BPMouthPlayback.cs", stage / "Editor")
            copy2(scripts / "BPSurface.cginc", stage)
            copy2(scripts / "BPDaylight.lilcontainer", stage)
            from vrc.package_tryon import LILTOON_FILES, STUDIO_NOTICES
            for name, source in {**STUDIO_NOTICES, **LILTOON_FILES}.items():
                copy2(source, stage / "Editor" / name)
            copy2(scripts / "lilCustomShaderDatas.lilblock", stage)
            copy2(scripts / "BPNativeOutline.shader", stage)
            copy2(scripts / "BPGlasses.shader", stage)
        stage.rename(dest)
    print("VRChat export:", dest, flush=True)


if __name__ == "__main__":
    main()
