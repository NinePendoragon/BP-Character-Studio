import hashlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from vrc import studio_export as studio
from vrc.emotes import gait_actions, gait_sources, jump_actions, jump_sources


@unittest.skipUnless(importlib.util.find_spec("mathutils"), "Blender mathutils required")
class PalmMotionTests(unittest.TestCase):
    def test_palm_basis_composes_in_wrist_space_once(self):
        import numpy as np
        from mathutils import Matrix, Quaternion
        from vrc.emotes import fold_palms

        wrist, palm = "L_Wrist_J", "L_Hand_J"
        bones = {wrist: object()}
        bones[palm] = SimpleNamespace(parent=bones[wrist])
        basis = Quaternion((1, 0, 0), .3)
        rest = {wrist: Matrix.Identity(4), palm: basis.to_matrix().to_4x4()}
        a, b = Quaternion((0, 1, 0), .7), Quaternion((0, 0, 1), -.5)
        data = {wrist: {"rotation_quaternion": np.array([a])},
                palm: {"rotation_quaternion": np.array([b])}}
        fold_palms(data, rest, bones)
        fold_palms(data, rest, bones)
        self.assertNotIn("rotation_quaternion", data[palm])
        actual = Quaternion(data[wrist]["rotation_quaternion"][0]) @ basis
        self.assertAlmostEqual(abs(actual.dot(a @ basis @ b)), 1., places=5)

    def test_finger_helper_orientation_reaches_each_branch_once(self):
        import numpy as np
        from mathutils import Quaternion
        from vrc.emotes import fold_finger_helpers

        bones, rest, data = {}, {}, {}
        def joint(part, parent, angle):
            name = f"L_{part}_J"
            bones[name] = SimpleNamespace(name=name, children=[])
            if parent:
                bones[parent].children.append(bones[name])
            basis = Quaternion((0, 1, 0), angle / 2)
            rest[name] = basis.to_matrix().to_4x4()
            rest[name].translation.x = .01
            q = Quaternion((1, 0, 0), angle)
            data[name] = {"rotation_quaternion": np.array([q])}
            return name, basis @ q

        base, a = joint("FingerBase", None, .5)
        middle, b = joint("Middle", base, -.2)
        ring, c = joint("Ring", middle, .4)
        digit, d = joint("Middle1", middle, .6)
        other, e = joint("Ring1", ring, -.3)
        fold_finger_helpers(data, rest, bones)
        fold_finger_helpers(data, rest, bones)
        for helper in (base, middle, ring):
            self.assertNotIn("rotation_quaternion", data[helper])
        for chain, expected in [([base, middle, digit], a @ b @ d),
                                ([base, middle, ring, other], a @ b @ c @ e)]:
            actual = Quaternion()
            for n in chain:
                actual = actual @ rest[n].to_quaternion()
            actual = actual @ Quaternion(data[chain[-1]]["rotation_quaternion"][0])
            self.assertAlmostEqual(abs(actual.dot(expected)), 1., places=5)

    def test_growth_moves_only_close_hands_and_preserves_wrist_orientation(self):
        import numpy as np
        from mathutils import Matrix, Quaternion
        from vrc.emotes import fit_growth_palms

        bones, rest, data = {}, {}, {}

        def joint(name, parent, offset):
            bones[name] = SimpleNamespace(name=name, parent=bones.get(parent))
            rest[name] = Matrix.Translation(offset)
            return name

        root = joint("Root_J", None, (0, 0, 0))
        for side, sign in (("L", 1), ("R", -1)):
            arm = joint(side+"_Arm_J", root, (.1*sign, 0, 0))
            fore = joint(side+"_ForeArm_J", arm, (.06*sign, .14, 0))
            wrist = joint(side+"_Wrist_J", fore, (-.17*sign, .08, 0))
            for digit in ("Thumb", "Index", "Middle", "Ring", "Pinky"):
                parent = wrist
                for i in range(1, 4):
                    parent = joint(f"{side}_{digit}{i}_J", parent, (0, .05 if i == 1 else .02, 0))
            data[arm] = {"rotation_quaternion": np.array([Quaternion(), Quaternion((0, 0, 1), -sign * 1.2)])}
        fit_growth_palms(data, rest, bones, 2)
        for side, sign in (("L", 1), ("R", -1)):
            pose = Matrix.Identity(4)
            for joint_name in ("Arm", "ForeArm", "Wrist"):
                name = f"{side}_{joint_name}_J"
                q = data[name]["rotation_quaternion"]
                pose = pose @ rest[name] @ Quaternion(q[0]).to_matrix().to_4x4()
                expected = Quaternion((0, 0, 1), -sign * 1.2) if joint_name == "Arm" else Quaternion()
                np.testing.assert_allclose(q[1], expected, atol=1e-6)
            self.assertGreater(sign * pose.translation.x, .015)
            self.assertAlmostEqual(abs(pose.to_quaternion().w), 1., places=5)


class StudioExportTests(unittest.TestCase):
    def test_export_identity_is_shared_by_package_manifest_and_unity_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage = root / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            studio.write(stage / "Editor/Commands.json", {"commands": []})
            model = root / "private-save-2-20261214-194927-058300-outline-on.blend"
            scene = {"bp_character_name": " 小蓝 /星海 ", "bp_character_slot": 2}
            digest = "a1b2c3d4e5f6" * 5
            identity = studio.export_identity(scene, model, digest, True, True)
            self.assertEqual(identity["name"], "02-小蓝_星海_261214-194927-a1b2c3-Actions-Fixed")
            target = studio.package_path(root, identity)
            studio.pack_scene(stage, target, model.stem, digest, identity=identity, fixed_gaze=True)
            self.assertIn(identity["name"], target.name)
            with tarfile.open(target) as archive:
                paths = {archive.extractfile(n).read().decode(): n.split("/")[0]
                         for n in archive.getnames() if n.endswith("/pathname")}
                self.assertTrue(any(k.endswith("/Editor/BPExportPicker.cs") for k in paths))
                key = next(k for k in paths if k.endswith("/StudioExport.json"))
                self.assertIn("/02-小蓝_星海_261214-194927-a1b2c3d4e5f6-mat-lil-actions-fixed-", key)
                manifest = json.load(archive.extractfile(paths[key] + "/asset"))
                self.assertNotIn("private-save", str(manifest))
                self.assertEqual(manifest["name"], identity["name"])
                self.assertEqual(manifest["modelTime"], "20261214-194927")
                self.assertEqual(manifest["modelCode"], "a1b2c3")
                self.assertFalse(manifest["outlines"])
                self.assertTrue(manifest["fixedGaze"] and manifest["actions"])
            self.assertNotEqual(studio.package_path(root, identity), target)

    def test_slot_same_second_modes_and_legacy_names(self):
        model = Path("personal_new-2-20261214-194927-000005-outline-off.blend")
        def label(slot=1, digest="123456", actions=False, fixed=False):
            return studio.export_identity({"bp_character_name": "青", "bp_character_slot": slot},
                                          model, digest, actions, fixed)["name"]
        self.assertEqual(len({label(), label(2), label(digest="987654"), label(actions=True), label(fixed=True)}), 5)
        old = studio.export_identity({}, model, "123456", False, False)
        self.assertEqual(old["displayName"], "personal_new-2")
        self.assertTrue(old["name"].endswith("-Model"))
        with tempfile.TemporaryDirectory() as tmp:
            renamed = Path(tmp) / "renamed.blend"
            renamed.touch()
            scene = {"bp_character_name": '../\\<>:*?|# ' + '月' * 60, "bp_character_slot": 22}
            name = studio.export_identity(scene, renamed, "123456", True, True)["name"]
            self.assertRegex(name, r"^22-[\w-]{1,65}$")

    def test_jump_variants_and_common_skeleton(self):
        female, common = jump_sources("F"), jump_sources("M")
        self.assertEqual(female["Jump"], "AS_F000_FFF_AIR_Jump_N")
        self.assertEqual(common["LandingToWait"], "AS_C000_FFF_LOC_LandingToWait_N")
        pool = {name: name for name in [*female.values(), *common.values(), "AS_F000_FFF_EMO_Jump"]}
        self.assertEqual(jump_actions("F", pool), female)
        self.assertEqual(jump_actions("M", pool), common)
        del pool[female["FallF"]]
        self.assertEqual(jump_actions("F", pool)["FallF"], common["FallF"])
        self.assertFalse(jump_actions("M", {n: n for n in female.values()}))

    def test_jump_needs_all_three_phases_but_not_sprint(self):
        names = jump_sources("F")
        pool = {names[key]: key for key in ("Jump", "Fall", "LandingToWait")}
        self.assertEqual(set(jump_actions("F", pool)), set(pool.values()))
        for name in pool:
            partial = {k: v for k, v in pool.items() if k != name}
            partial["AS_F000_FFF_EMO_Jump"] = "Jump"
            self.assertFalse(jump_actions("F", partial))

    def test_jump_rebuilds_desktop_controller_on_existing_character(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            studio.write(stage / "Atlas.json", {"continuousLegUV": ["socks"]})
            target = Path(tmp) / "jump.unitypackage"
            for jump, palms, version in ((False, False, 18), (True, False, 24), (True, True, 24), (False, True, 21)):
                studio.write(stage / "Editor/Commands.json", {"commands": [], "palmMotion": int(palms)})
                clips = [{"gait": "Run"}]
                if jump:
                    clips += [{"jump": k} for k in jump_sources("F")]
                studio.write(stage / "Emotes.json", {"clips": clips})
                studio.pack_scene(stage, target, "Winter", "1234")
                with tarfile.open(target) as archive:
                    paths = [archive.extractfile(n).read().decode() for n in archive.getnames()
                             if n.endswith("/pathname")]
                self.assertTrue(any(p.endswith(f"-actions-surface{version}/Emotes.json") for p in paths))

            studio.write(stage / "SurfaceInk.json", {"materials": [{"bodySkin": True}]})
            studio.write(stage / "Emotes.json", {"clips": [{"jump": k} for k in jump_sources("F")]})
            studio.pack_scene(stage, target, "Winter", "1234", fixed_gaze=True)
            with tarfile.open(target) as archive:
                self.assertTrue(any(archive.extractfile(n).read().endswith(b"-actions-fixed-surface24/Emotes.json")
                                    for n in archive.getnames() if n.endswith("/pathname")))

    def test_leg_atlas_rebuilds_saved_scene_with_or_without_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            studio.write(stage / "AccessorySurfaces.json", {"materials": []})
            target = Path(tmp) / "leg.unitypackage"
            for mode in ("model", "actions"):
                if mode == "actions":
                    studio.write(stage / "Editor/Commands.json", {"commands": []})
                for legs, version in (([], 16), (["M_CH_F000_bdl_wnt_001_05_socks"], 18)):
                    studio.write(stage / "Atlas.json", {"continuousLegUV": legs})
                    studio.pack_scene(stage, target, "Winter", "1234", fixed_gaze=True)
                    with tarfile.open(target) as archive:
                        paths = [archive.extractfile(n).read().decode() for n in archive.getnames()
                                 if n.endswith("/pathname")]
                    self.assertTrue(any(p.endswith(f"-{mode}-fixed-surface{version}/Atlas.json") for p in paths))

    def test_everyday_dress_rebuilds_cloth_even_with_actions_and_socks(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            studio.write(stage / "Atlas.json", {"continuousLegUV": ["socks"]})
            target = Path(tmp) / "dress.unitypackage"
            for mode, fallback in (("model", 18), ("actions", 21)):
                if mode == "actions":
                    studio.write(stage / "Editor/Commands.json", {"palmMotion": 1})
                for variant, version in (("02", 22), ("05", 22), ("03", fallback)):
                    asset = f"SK_CH_F000_bdu_mdn_001_{variant}_Clothing_1"
                    studio.write(stage / "Garments.json", {"garments": [{"asset": asset}]})
                    studio.pack_scene(stage, target, "Dress", "abcd", fixed_gaze=True)
                    with tarfile.open(target) as archive:
                        paths = [archive.extractfile(n).read().decode() for n in archive.getnames()
                                 if n.endswith("/pathname")]
                    self.assertTrue(any(p.endswith(f"-{mode}-fixed-surface{version}/Garments.json")
                                        for p in paths), asset)

    def test_lined_edel_panels_rebuild_even_with_accessories(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            (stage / "Avatar.fbx").write_bytes(b"model")
            studio.write(stage / "AccessorySurfaces.json", {"materials": []})
            target = Path(tmp) / "test.unitypackage"
            for mode in ("model", "actions"):
                if mode == "actions":
                    studio.write(stage / "Editor/Commands.json", {"commands": []})
                for asset, version in (("F000_bdu_pkt_001_01_Clothing_1", 17),
                                       ("M000_bdu_pkt_001_01_Clothing_0", 17),
                                       ("F000_bdu_pkt_001_03_Clothing_0", 16)):
                    studio.write(stage / "Garments.json", {"garments": [{"asset": "SK_CH_" + asset}]})
                    studio.pack_scene(stage, target, "Edel", "1234", fixed_gaze=True)
                    with tarfile.open(target) as archive:
                        paths = [archive.extractfile(n).read().decode() for n in archive.getnames()
                                 if n.endswith("/pathname")]
                    self.assertTrue(any(p.endswith(f"-{mode}-fixed-surface{version}/Avatar.fbx")
                                        for p in paths), asset)

    def test_panel_pins_force_new_cloth_for_both_modes_with_accessories(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "skirt.unitypackage"
            studio.write(stage / "Garments.json", {"garments":[{"anchoredPanels":6, "addedPins":114}]})
            studio.write(stage / "GarmentChains.json", {"chains":[{"slot":"accessory1",
                         "colliders":[{"radius":.1, "a":[0,0,0], "b":[0,1,0]}]}]})
            for mode in ("model", "actions"):
                if mode == "actions":
                    studio.write(stage / "Editor/Commands.json", {"commands":[]})
                studio.pack_scene(stage, target, "Test", "abc")
                with tarfile.open(target) as archive:
                    paths = [archive.extractfile(n).read().decode() for n in archive.getnames()
                             if n.endswith("/pathname")]
                self.assertTrue(any(p.endswith(f"-{mode}-surface14/Garments.json") for p in paths))

    def test_only_accessory_capsules_force_a_fresh_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            hull = dict(a=[0,0,0], b=[0,.32,0], radius=.197)
            row = dict(slot="accessory1", bones=["accessory1_L"], colliders=[hull])
            mounts = {"accessory1":dict(chains=["L"], capsules=1)}
            for actions in (False, True):
                if actions:
                    studio.write(stage / "Editor/Commands.json", {"commands":[]})
                for change, fresh in [({}, True), (dict(slot="hair"), False),
                                      (dict(colliders=[dict(hull, b=hull["a"])]), False),
                                      (dict(colliders=[dict(hull, plane=True)]), False)]:
                    studio.write(stage / "GarmentChains.json", {"chains":[row | change]})
                    notes = studio.package_accessories(stage, mounts)
                    self.assertEqual(any("胶囊" in msg for msg in notes), not fresh)
                    studio.pack_scene(stage, target, "Test", "abc")
                    with tarfile.open(target) as archive:
                        paths = [archive.extractfile(n).read() for n in archive.getnames() if n.endswith("/pathname")]
                    self.assertEqual(any(p.endswith(b"-surface13/Accessories.json") for p in paths), fresh)

    @unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender required")
    def test_atlas_masks_keep_red_channel_and_unconnected_defaults(self):
        import bpy
        from vrc.export import wire_atlas_masks

        tree = bpy.data.node_groups.new("Mask packing", "ShaderNodeTree")
        try:
            color = tree.nodes.new("ShaderNodeEmission").inputs[0]
            rgb = tree.nodes.new("ShaderNodeRGB").outputs[0]
            value = tree.nodes.new("ShaderNodeValue").outputs[0]
            for alpha, visibility in ((rgb, value), (value, rgb), (None, None)):
                wire_atlas_masks(tree, color, alpha, .375, visibility)
                channels = color.links[0].from_node
                self.assertEqual(channels.mode, "RGB")
                for i, source in enumerate((alpha, visibility)):
                    socket = channels.inputs[i]
                    if source is None:
                        self.assertFalse(socket.is_linked)
                        self.assertEqual(socket.default_value, (.375, 1.0)[i])
                    elif source == rgb:
                        split = socket.links[0].from_node
                        self.assertEqual(socket.links[0].from_socket, split.outputs[0])
                        self.assertEqual(split.inputs[0].links[0].from_socket, rgb)
                    else:
                        self.assertEqual(socket.links[0].from_socket, value)
        finally:
            bpy.data.node_groups.remove(tree)

    def test_face_ink_preserves_unmarked_outline_widths_and_legacy_materials(self):
        shader = (studio.HERE / "BPNativeOutline.shader").read_text()
        self.assertIn('_FaceTint ("Face skin tint", Vector) = (0,0,0,0)', shader)
        self.assertIn('if (_FaceTint.w > .5 && width > 1.5)', shader)
        self.assertIn('width -= mouth ? 4 : 2;', shader)
        self.assertIn('dot(ramp,_Profile.xy) * width * _Profile.z', shader)
        self.assertIn('UnityObjectToWorldDir(v.tangent.xyz)', shader)
        self.assertNotIn('UnityObjectToWorldDir(v.normal)', shader)
        normals = (studio.HERE / "Editor/BPFaceNormals.cs").read_text()
        self.assertIn('mat.GetVector("_FaceTint").w < .5f', normals)
        self.assertIn('BindFaceInk(copy, materials);', normals)

    def test_daylight_notices_are_readable_without_installing_liltoon(self):
        from vrc.package_tryon import ROOT, write_assets
        root = studio.HERE.parent
        notice = studio.HERE / "lilToon-NOTICE.txt"
        self.assertIn("vrc/lilToon-NOTICE.txt", (root / "release-files.txt").read_text().splitlines())
        content = notice.read_text(encoding="utf-8")
        with zipfile.ZipFile(studio.HERE / "jp.lilxyzw.liltoon-2.4.1.zip") as package:
            self.assertEqual(json.loads(package.read("package.json"))["license"], "MIT")
            for path in ("LICENSE", "Third Party Notices.md", "Shader/Includes/VRC Light Volumes/license.txt"):
                original = package.read(path).decode("utf-8-sig").replace("\r\n", "\n").rstrip("\n")
                self.assertIn(original, content, path)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "daylight.unitypackage"
            shader = "BPDaylight.lilcontainer"
            write_assets({ROOT + "/" + shader: studio.HERE / shader}, target)
            with tarfile.open(target) as archive:
                paths = {archive.extractfile(n).read().decode(): n.split("/")[0]
                         for n in archive.getnames() if n.endswith("/pathname")}
                for name, source in (("LICENSE.txt", root / "LICENSE"), ("NOTICE.txt", root / "NOTICE.txt"),
                                     (notice.name, notice)):
                    key = paths[ROOT + "/Editor/" + name]
                    self.assertEqual(archive.extractfile(key + "/asset").read(), source.read_bytes())

    def test_blender_converter_modules_ship_together(self):
        release = (studio.HERE.parent / "release-files.txt").read_text().splitlines()
        from unittest.mock import patch
        from vrc import package_tryon

        # The old preview copies text assets to an isolated Blender process.
        with tempfile.TemporaryDirectory() as tmp, patch.object(package_tryon, "write_package") as write:
            model = Path(tmp) / "model.blend"
            model.write_bytes(b"BLENDER")
            package_tryon.package(model, Path(tmp) / "preview.unitypackage")
            assets, _ = write.call_args.args

        expected = {"Editor/Converter.txt": "vrc/export.py"}
        for name in ("rig_export", "atlas_mesh", "atlas_bake"):
            expected[f"Editor/{name}.txt"] = f"vrc/{name}.py"
        for name in package_tryon.CONVERTER_SUPPORT:
            expected[f"Editor/Support/{name}.txt"] = f"{name}.py"
        for key, path in expected.items():
            self.assertIn(path, release)
            self.assertEqual(assets[key], studio.HERE.parent / path)
            self.assertTrue(assets[key].is_file())

    def test_daylight_extension_is_complete_in_both_package_modes(self):
        from vrc.package_tryon import ROOT
        release = (studio.HERE.parent / "release-files.txt").read_text().splitlines()
        files = ("Editor/BPOutlineWindow.cs", "BPNativeOutline.shader", "BPGlasses.shader", "BPSurface.cginc", "BPDaylight.lilcontainer", "lilCustomShaderDatas.lilblock")
        self.assertNotIn("vrc/BPToon.shader", release)
        self.assertIn("vrc/jp.lilxyzw.liltoon-2.4.1.zip", release)
        for name in files:
            self.assertIn("vrc/" + name, release)
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            studio.write(stage / "Outline.json", {"materials": []})
            for actions in (False, True):
                if actions:
                    studio.write(stage / "Editor/Commands.json", {"commands": []})
                studio.pack_scene(stage, target, "Daylight", "abc")
                with tarfile.open(target) as archive:
                    paths = {archive.extractfile(n).read().decode(): n.rsplit("/", 1)[0]
                             for n in archive.getnames() if n.endswith("/pathname")}
                    mode = "actions" if actions else "model"
                    self.assertTrue(any(f"-face-lil-{mode}-" in name and name.endswith("/StudioExport.json")
                                        for name in paths))
                    self.assertFalse(any(p.endswith("/BPToon.shader") for p in paths))
                    for name in files:
                        key = paths[ROOT + "/" + name]
                        self.assertEqual(archive.extractfile(key + "/asset").read(),
                                         (studio.HERE / name).read_bytes())
                    # The dependency stays inert in Editor until the user chooses to install it.
                    self.assertFalse(any("/lilToon/" in name or "/jp.lilxyzw.liltoon/" in name for name in paths))
                    key = paths[ROOT + "/Editor/lilToon-2.4.1.bytes"]
                    payload = archive.extractfile(key + "/asset").read()
                    builder = archive.extractfile(paths[ROOT + "/Editor/BPAvatarBuilder.cs"] + "/asset").read().decode()
                    self.assertIn(hashlib.sha256(payload).hexdigest(), builder)
                    self.assertIn("lilToon-NOTICE.txt", builder)
                    notice = paths[ROOT + "/Editor/lilToon-NOTICE.txt"]
                    self.assertEqual(archive.extractfile(notice + "/asset").read(),
                                     (studio.HERE / "lilToon-NOTICE.txt").read_bytes())
                    self.assertIn("new Material(daylight)", builder)
                    self.assertIn(paths[ROOT + "/BPDaylight.lilcontainer"], builder)
                    self.assertNotIn("LoadPcShader", builder)
                    self.assertNotIn("着色/PC Toon", builder)
                    with zipfile.ZipFile(io.BytesIO(payload)) as dependency:
                        self.assertIsNone(dependency.testzip())
                        meta = json.loads(dependency.read("package.json"))
                        self.assertEqual((meta["name"], meta["version"]), ("jp.lilxyzw.liltoon", "2.4.1"))
                        for name in ("LICENSE", "Third Party Notices.md", "Editor/lilShaderContainerImporter.cs",
                                     "Shader/lts.shader", "Shader/Includes/lil_pass_forward.hlsl"):
                            self.assertIn(name, dependency.namelist())

    def test_hair_ramp_segments_match_blender_daylight(self):
        from bp_lighting.toon_lighting import DAYLIGHT_CURVES

        source = (studio.HERE / "BPSurface.cginc").read_text(encoding="utf-8")
        hair = source.split("float3 bpHair(float3 x)", 1)[1].split("}", 1)[0]
        points = [(float(x), float(y)) for x, y in re.findall(
            r"float2\(([.0-9]+),\s*([.0-9]+)\)", hair)]
        knots = [(0., 0.), *DAYLIGHT_CURVES["Hair"]]
        self.assertEqual(points[::2], knots[:-1])
        self.assertEqual(points[1::2], knots[1:])

    def test_costume_ramp_matches_the_fabric_group(self):
        from bp_lighting.toon_lighting import DAYLIGHT_CURVES

        source = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        body = source.split("float3 bpCostume(float3 x)", 1)[1].split("}", 1)[0]
        points = [(float(x), float(y)) for x, y in re.findall(
            r"float2\(([.0-9]+),\s*([.0-9]+)\)", body)]
        knots = [(0., 0.), *DAYLIGHT_CURVES["Fabric"]]
        self.assertEqual(points[::2], knots[:-1])
        self.assertEqual(points[1::2], knots[1:])
        self.assertTrue(all(a[1] < b[1] for a, b in zip(knots, knots[1:])))

    def test_eye_ramps_match_blender_and_keep_glint_separate(self):
        from bp_lighting.toon_lighting import DAYLIGHT_CURVES

        source = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        for role in ("Iris", "IrisLight", "Lash"):
            with self.subTest(role=role):
                body = source.split(f"float3 bp{role}(float3 x)", 1)[1].split("}", 1)[0]
                knots = [(0., 0.), *DAYLIGHT_CURVES[role]]
                points = [(float(x), float(y)) for x, y in re.findall(
                    r"float2\(([.0-9]+),\s*([.0-9]+)\)", body)]
                self.assertEqual(points[::2], knots[:-1])
                self.assertEqual(points[1::2], knots[1:])
                self.assertLess(source.index(f"bp{role}(lit)"), source.index("col += tex2D(_IrisSpec"))
        self.assertIn("col.a = tex2D(_LashCoverage", source)

    def test_chin_wrap_and_atlas_sharpening_stay_on_the_face(self):
        source = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        sample, light = source.split("float3 bpLight(", 1)
        skin = sample.split("#elif defined(BP_FACE_ATLAS)")[-1].split("#else", 1)[0]
        self.assertIn("if (clearSkin) shade.a = 1;", skin)
        self.assertIn("else shade.a = lerp(smoothstep(.045,.955,shade.a),shade.a,fade)", skin)
        face = light.split("#elif defined(BP_FACE_ATLAS)", 1)[1].split("#elif", 1)[0]
        self.assertIn("float fill = .14 * saturate(1-3*n.y);", face)
        self.assertNotIn("fill +=", face)
        self.assertIn(".5 * fill * smoothstep(.25,.75,key.y)", face)

    def test_pale_fabric_keeps_dye_and_saturated_stage_lighting(self):
        source = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        light = source.split("float3 bpLight(", 1)[1].split("col *= lightColor * _Color.rgb;", 1)[0]
        fabric = light.rsplit("if (_UseCostumeShadowDetail > .5) {", 1)[1].split("} else", 1)[0]
        self.assertIn("smoothstep(.49,.82,min(lit.r,min(lit.g,lit.b)))", fabric)
        self.assertIn("float3(1.058,1.058,1.058),pale)", fabric)
        self.assertIn("bpCostume(baseColor)*lerp(float3(.50,.555,.67),upper,h)", fabric)
        self.assertIn("pale*(1-smoothstep(.20,.40,saturation))", fabric)
        self.assertIn("dot(lightColor,float3(.2126,.7152,.0722))", fabric)
        self.assertIn("lightColor = lerp(lightColor,luminance.xxx,neutral)", fabric)
        self.assertEqual(light.count("lightColor ="), 1)

    def test_cloth_bounce_and_sky_use_the_same_linear_albedo(self):
        source = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        fabric = source.split("col = bpCostume(baseColor)", 1)[1].split("} else", 1)[0]
        self.assertIn("float reflectance = dot(lit,float3(.2126,.7152,.0722));", fabric)
        self.assertIn("float bounce = saturate((reflectance-.14)/.68)*.32*h*h;", fabric)
        self.assertIn("float sky = smoothstep(0,.11,reflectance)", fabric)
        self.assertIn("lit,bounce),col,weight)", fabric)
        self.assertNotIn("lilLuminance(lit)", fabric)

    def test_cloth_backlight_distinguishes_folds_and_respects_lining_clearance(self):
        source = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        cloth = source.split("col = bpCostume(baseColor)", 1)[1].split("} else", 1)[0]
        self.assertIn("smoothstep(.27,.91,-dot(key.xz,view.xz)/max(length(key.xz),.32))", cloth)
        self.assertIn("back*(1-shade.a)", cloth)
        contour = source.split("ContourData contourVert", 1)[1].split("half4 contourFrag", 1)[0]
        self.assertIn("_UseCostumeShadowDetail > .5 && _BPLaceSkirt < .5", contour)
        self.assertIn("_AccessoryMatCapIntensity <= 0 && depth == 0", contour)
        self.assertIn("min(clearance*_BPHeight, 4.5*width*pixelSize)", contour)

    def test_accessory_contour_uses_spare_uv_without_replacing_shading_normals(self):
        import numpy as np
        from vrc.surface_ink import oct_encode

        editor = (studio.HERE / "Editor/BPFaceNormals.cs").read_text()
        self.assertIn("BindAccessoryInk(copy, materials);", editor)
        binder = editor.split("static void BindAccessoryInk(", 1)[1].split("static void SaveCopy", 1)[0]
        self.assertIn('mat.IsKeywordEnabled("BP_SURFACE_INK")', binder)
        self.assertIn("uv[index].sqrMagnitude != 0f", binder)
        self.assertIn("uv[index] = oct - new Vector2(0, 3)", binder)
        self.assertNotIn("mesh.normals =", binder)
        self.assertNotIn("mesh.tangents =", binder)
        shader = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        vert = shader.split("ContourData contourVert", 1)[1].split("half4 contourFrag", 1)[0]
        self.assertIn("_AccessoryMatCapIntensity > 0 && v.texcoord1.y < -1.5", vert)
        self.assertIn("earNormal(v.texcoord1.xy + float2(0,3))", vert)
        self.assertIn("float4(contourNormal, 0)", vert)

        # Hard edge with opposite tangent signs. Both copies of the same
        # position must expand in the same direction after UV compression.
        frames = np.array([[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                           [[0, 0, 1], [0, 1, 0], [1, 0, 0]]], dtype=float)
        for direction in ([1., .1, .3], [-.7, .1, -.2], [0., 0., -1.]):
            axis = direction / np.linalg.norm(direction)
            packed = (oct_encode(frames @ axis) - [0, 3]).astype(np.float16).astype(float)
            self.assertTrue((packed[:, 1] < -1.5).all())
            xy = packed + [0, 3]
            z = 1 - np.abs(xy).sum(axis=1, keepdims=True)
            xy += np.where(xy >= 0, -1., 1.) * np.clip(-z, 0, 1)
            decoded = np.hstack((xy, z))
            decoded /= np.linalg.norm(decoded, axis=1, keepdims=True)
            np.testing.assert_allclose(np.einsum("bij,bi->bj", frames, decoded),
                                       np.tile(axis, (2, 1)), atol=.004)

    def test_close_clothing_contour_is_bounded_and_opt_in(self):
        shader = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        builder = (studio.HERE / "Editor/BPAvatarBuilder.cs").read_text()
        self.assertIn('_BPClothContour ("Clothing contour", Float) = 0', shader)
        self.assertIn("source.shadowDetail && !source.bodySkin && !source.accessoryInk", builder)
        self.assertIn("!source.laceSkirt && !source.punchThrough && !string.IsNullOrEmpty(source.bodyDI)", builder)
        self.assertIn('material.SetFloat("_BPClothContour", 1)', builder)
        vert = shader.split("ContourData contourVert", 1)[1].split("half4 contourFrag", 1)[0]
        self.assertIn("_BPClothContour * smoothstep(700,1400", vert)
        self.assertIn(".00425 + .00175*closeView", vert)
        self.assertLess(vert.index("pixels *= unity_StereoScaleOffset"), vert.index("float pixelSize"))
        self.assertLess(vert.index("width += min(.55,.45*width)*closeView"), vert.index("o.pos.xy += direction"))
        self.assertLess(vert.index("o.pos.xy += direction"), vert.index("o.widthDistance ="))
        for height, weight, expected in [(350, 1., 1.), (700, .5, .5), (1050, 1., 1.225),
                                          (1400, 0., 0.), (1500, 2., 2.55)]:
            t = min(1., max(0., (height - 700) / 700))
            self.assertAlmostEqual(weight + min(.55, .45*weight)*t*t*(3-2*t), expected)

    def test_cloth_light_precedes_occlusion_and_does_not_recolor_the_atlas(self):
        source = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        surface = (studio.HERE / "BPSurface.cginc").read_text()
        band = source.index("border -= .21 + fill*slope*sky;")
        cloth = source[source.index("float slope = clamp(-n.y,0,.4);"):band]
        self.assertIn("float sky = max(0,key.y);", cloth)
        self.assertIn("float fill = lerp(.275,.105,smoothstep(.81,.96,sky));", cloth)
        self.assertLess(band, source.index("float sun = lilTooningScale"))
        self.assertLess(source.index("weight *= shade.a"), source.index("float sky = smoothstep"))
        self.assertIn("lerp(float3(.010,.013,.019),float3(.022,.025,.026),weight)", source)
        ink = surface.split("float3 bodyInk(", 1)[1].split("}", 1)[0]
        self.assertIn("if (_UseCostumeShadowDetail > .5)", ink)
        self.assertIn("min(pigment.r,min(pigment.g,pigment.b))", ink)
        self.assertIn("float tint = .9 * (1 - _BPLaceSkirt * smoothstep(.4,.8,white))", ink)
        self.assertIn("lerp(pigment,float3(.16,.16,.215),tint)", ink)
        self.assertIn('_BPLaceSkirt (', source.split("SubShader")[0])
        self.assertNotIn("bodyInk(", source.split("float4 bpSample(", 1)[1].split("float3 bpLight(", 1)[0])

    def test_daylight_uses_liltoon_and_retains_native_shader_contract(self):
        source = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        self.assertNotIn("UsePass", source)
        self.assertNotIn("PC Toon", source)
        for uniform in ("_MainTex", "_ShadowTex", "_BodyOutlineScale", "_Cutoff", "_AtlasOpaque",
                        "_UseShadowPalette", "_UseCostumeShadowDetail", "_NativeCostumeUV", "_BrowDI"):
            self.assertIn(uniform + ' ("', source.split("SubShader")[0])
        self.assertIn('_lilToonVersion ("Version", Int) = 0', source)
        self.assertIn('#include "Includes/lil_pass_forward.hlsl"', source)
        for name in ("BODY_CONTOUR", "SHADOWCASTER"):
            self.assertEqual(source.count('Name "' + name + '"'), 1)

    @unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender required")
    def test_accessory_reflection_is_removed_from_both_bakes_only_after_export(self):
        import bpy
        from vrc.surface_ink import accessory_matcap

        tree = bpy.data.node_groups.new("Accessory atlas", "ShaderNodeTree")
        cap = bpy.data.images.new("Test reflection", 1, 1)
        mask = bpy.data.images.new("Test SP", 1, 1)
        try:
            node, link = tree.nodes.new, tree.links.new
            pigment = node("ShaderNodeRGB")
            sp, tex = node("ShaderNodeTexImage"), node("ShaderNodeTexImage")
            sp.image = mask
            gain = node("ShaderNodeVectorMath")
            gain.operation = "SCALE"
            gain.inputs["Scale"].default_value = 1.25
            link(tex.outputs[0], gain.inputs[0])
            mix = node("ShaderNodeMixRGB")
            mix.label = "Game armor MatCap · SP red"
            link(sp.outputs[0], mix.inputs[0])
            link(pigment.outputs[0], mix.inputs[1])
            link(gain.outputs[0], mix.inputs[2])
            targets = [node("ShaderNodeEmission").inputs[0] for _ in range(2)]
            for target in targets:
                link(mix.outputs[0], target)
            surface = {"slot": "Pin", "accessoryMask": "existing_SP.tga"}
            writes = []

            def write(image, dest, name):
                writes.append(image)
                return name + ".tga"

            accessory_matcap(tree, targets[0], surface, None, write)
            self.assertFalse(writes)
            self.assertTrue(all(s.links[0].from_node == mix for s in targets))
            tex.image = cap
            accessory_matcap(tree, targets[0], surface, None, write)
            self.assertEqual(writes, [cap])
            self.assertEqual(surface["matCapIntensity"], 1.25)
            self.assertEqual(surface["accessoryMatCap"], "Pin_MatCap.tga")
            self.assertTrue(all(s.links[0].from_node == pigment for s in targets))
        finally:
            bpy.data.node_groups.remove(tree)
            for image in (cap, mask):
                bpy.data.images.remove(image)

    @unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender required")
    def test_priority_distance_uses_only_the_same_reflective_slot(self):
        import bpy
        import numpy as np
        from vrc.surface_ink import accessory_edges

        mesh = bpy.data.meshes.new("Accessory seam")
        try:
            # The third triangle coincides with the trim but belongs to another slot.
            mesh.from_pydata([(0, 0, 0), (.01, 0, 0), (0, .01, 0),
                              (0, 0, .002), (.01, 0, .002), (0, .01, .002)],
                             [], [(0, 1, 2), (3, 4, 5), (5, 4, 3)])
            mesh.polygons[2].material_index = 1
            weights = np.ones((9, 2), np.float32)
            weights[3:6, 1] = 0
            uv = np.full_like(weights, .25)
            slots = [({"accessoryMatCap": "Copper.tga"}, "original"), None]
            accessory_edges(mesh, slots, weights, uv)
            np.testing.assert_allclose(uv[:3], 0)
            np.testing.assert_allclose(uv[3:6], [[2, 1]] * 3, atol=1e-5)
            np.testing.assert_allclose(uv[6:], .25)
            weights[:] = 0
            accessory_edges(mesh, slots, weights, uv)
            np.testing.assert_allclose(uv[:6], 0)
        finally:
            bpy.data.meshes.remove(mesh)

    def test_new_di_channels_get_a_fresh_scene_even_with_reflections(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            studio.write(stage / "SurfaceInk.json", {"materials": [
                {"accessoryMatCap": "metal.tga"}, {"nativeChannels": True, "detailAO": 0.0}]})
            studio.pack_scene(stage, target, "Test", "abc")
            with tarfile.open(target) as archive:
                self.assertTrue(any(archive.extractfile(n).read().decode().endswith(
                    "-surface28/SurfaceInk.json") for n in archive.getnames() if n.endswith("/pathname")))

    def test_face_mesh_cleanup_gets_a_fresh_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            studio.write(stage / "SurfaceInk.json", {"materials": [{"nativeChannels": True}]})
            studio.write(stage / "FaceNormals.json", {"version": 1})
            studio.pack_scene(stage, target, "Test", "abc")
            with tarfile.open(target) as archive:
                self.assertTrue(any(archive.extractfile(n).read().decode().endswith(
                    "-surface29/SurfaceInk.json") for n in archive.getnames() if n.endswith("/pathname")))

    def test_atlas_guard_keeps_hair_detail_and_fabric_filtering_independent(self):
        shader = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        sample = shader.split("float4 bpSample(", 1)[1].split("float3 bpLight(", 1)[0]
        self.assertIn("centroid float2 bpAtlasUV", shader)
        self.assertIn("if (_NativeCostumeUV > .5) uv = uv23.xy;", sample)
        self.assertIn("else if (_AtlasOpaque > .5 && (_UseCostumeShadowDetail < .5 || _AccessoryMatCapIntensity > 0))", sample)
        self.assertIn("#elif defined(BP_NATIVE_HAIR)", sample)
        self.assertNotIn("_HairDI", sample)
        self.assertLess(sample.index("ddx(uv)"), sample.index("coveredUV - uv01.xy"))
        self.assertIn("LIL_SAMPLE_2D_GRAD(_MainTex,sampler_MainTex,tap,dx,dy)", sample)
        self.assertIn("tex2Dgrad(_ShadowTex,tap,dx,dy)", sample)

    def test_rebuilt_ruffles_and_collapsed_faces_get_fresh_tryon_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            stage.mkdir()
            studio.write(stage / "FaceNormals.json", {})
            studio.write(stage / "SurfaceInk.json", {"materials": [{"nativeChannels": True}]})
            for garment, version in (({"collapsedFaces": 2}, 30),
                                     ({"asset": "SK_CH_F000_bdu_R01_001_01_Clothing_0"}, 30),
                                     ({"collapsedFaces": 0}, 29)):
                studio.write(stage / "Garments.json", {"garments": [garment]})
                target = Path(tmp) / "test.unitypackage"
                studio.pack_scene(stage, target, "Test", "abc")
                with tarfile.open(target) as archive:
                    self.assertTrue(any(archive.extractfile(n).read().decode().endswith(
                        f"-surface{version}/Garments.json") for n in archive.getnames() if n.endswith("/pathname")))

    def test_native_ink_and_cloth_constraints_use_separate_channels(self):
        builder = (studio.HERE / "Editor/BPAvatarBuilder.cs").read_text()
        physics = (studio.HERE / "Editor/BPGarmentPhysics.cs").read_text()
        shader = (studio.HERE / "BPDaylight.lilcontainer").read_text()
        self.assertIn("TextureImporterSwizzle.A", builder)
        self.assertIn("TextureImporterFormat.RG16", builder)
        self.assertIn("garment.limitUV == 0 || garment.limitUV == 2", physics)
        self.assertIn("if (garment.limitUV == 5) mesh.GetUVs(4, values)", physics)
        self.assertIn("if (_BPDetailAO >= 0 && uv23.w >= -.5)", shader)
        self.assertIn("tex2D(_BodyInkDI,uv23.xy).r * saturate(uv01.w)", shader)
        self.assertIn("shade.a *= visible", shader)
        self.assertIn("saturate(-3*dot(view,L))", shader)
        self.assertIn("fwidth(ao)", shader)

    def test_reflection_requires_a_fresh_scene_even_with_npc_ink(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            studio.write(stage / "SurfaceInk.json", {"materials": [
                {"accessoryInk": True, "accessoryMatCap": "metal.tga"}, {"npcCostumeInk": True}]})
            studio.pack_scene(stage, target, "Test", "abc")
            with tarfile.open(target) as archive:
                self.assertTrue(any(archive.extractfile(n).read().decode().endswith(
                    "-surface27/SurfaceInk.json") for n in archive.getnames() if n.endswith("/pathname")))

    def test_npc_ink_invalidates_old_accessory_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            studio.write(stage / "SurfaceInk.json", {"materials": [
                {"accessoryInk": True}, {"npcCostumeInk": True, "bodyDI": "cloak.tga"}]})
            studio.pack_scene(stage, target, "Test", "abc")
            with tarfile.open(target) as archive:
                self.assertTrue(any(archive.extractfile(n).read().decode().endswith(
                    "-surface26/SurfaceInk.json") for n in archive.getnames() if n.endswith("/pathname")))

    def test_accessory_ink_rebuilds_atlas_even_with_jump_and_skin(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            studio.write(stage / "SurfaceInk.json", {"materials": [
                {"bodySkin": True}, {"accessoryInk": True, "bodyDI": "ornament.tga"}]})
            for mode in ("model", "actions"):
                if mode == "actions":
                    studio.write(stage / "Editor/Commands.json", {"commands": []})
                    studio.write(stage / "Emotes.json", {"clips": [{"jump": "Jump"}]})
                studio.pack_scene(stage, target, "Test", "abc", fixed_gaze=True)
                with tarfile.open(target) as archive:
                    self.assertTrue(any(archive.extractfile(n).read().decode().endswith(
                        mode + "-fixed-surface25/SurfaceInk.json") for n in archive.getnames()
                        if n.endswith("/pathname")))

    @unittest.skipUnless(shutil.which("cpp"), "shader variant checks need cpp")
    def test_opaque_accessories_use_ink_uv_for_emission(self):
        source = (studio.HERE / "BPDaylight.lilcontainer").read_text(encoding="utf-8")
        source = re.sub(r"^ *#include.*$", "", source, flags=re.M)
        code = subprocess.check_output(["cpp", "-P", "-DBP_SURFACE_INK"], input=source, text=True)
        self.assertIn("bpAccessoryEmission(uv23.xy)", code)
        self.assertIn("bpSurfaceInk(", code)
        self.assertNotIn("bpAccessoryEmission(uv01.zw)", code)

    def test_skin_map_rebuilds_old_tryon_scenes(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            studio.write(stage / "SurfaceInk.json", {"materials": [{"bodySkin": True, "skinSP": "sp.tga"}]})
            (stage / "sp.tga").write_bytes(b"source")
            for mode in ("model", "actions"):
                if mode == "actions":
                    studio.write(stage / "Editor/Commands.json", {"commands": []})
                studio.pack_scene(stage, target, "Test", "abc")
                with tarfile.open(target) as archive:
                    paths = [archive.extractfile(n).read().decode() for n in archive.getnames()
                             if n.endswith("/pathname")]
                    self.assertTrue(any(p.endswith(mode + "-surface23/sp.tga") for p in paths))

    def test_coverage_manifest_round_trips_in_both_package_modes(self):
        coverage = {"masks": {"shoes": .6}, "removed_faces": {"lower": {"socks": 808}}}
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            for actions in (False, True):
                if actions:
                    studio.write(stage / "Editor/Commands.json", {"commands": []})
                studio.pack_scene(stage, target, "Test", "abc", limb_coverage=coverage)
                with tarfile.open(target) as archive:
                    marker, = [n for n in archive.getnames() if n.endswith("/pathname")
                               and archive.extractfile(n).read().endswith(b"/StudioExport.json")]
                    manifest = json.loads(archive.extractfile(marker.rsplit("/", 1)[0] + "/asset").read())
                    self.assertEqual(manifest, {"name": "Test", "limbCoverage": coverage})

    @unittest.skipUnless(shutil.which("cpp"), "shader variant checks need cpp")
    def test_native_iris_coverage_is_independent_of_atlas_in_both_passes(self):
        shader = (studio.HERE / "BPDaylight.lilcontainer").read_text(encoding="utf-8")
        source = re.sub(r"^ *#include.*$", "", shader, flags=re.M)
        for variant in ("BP_NATIVE_IRIS", "BP_NATIVE_LASH", "BP_NATIVE_HAIR", "BP_SURFACE_INK", "DEFAULT"):
            with self.subTest(variant=variant):
                code = subprocess.check_output(["cpp", "-P", "-D" + variant], input=source, text=True)
                forward = code.split("float4 bpSample(")[1].split("ENDHLSL")[0]
                shadow = code.split("float4 shadowFrag(")[1].split("ENDCG")[0]
                contour = code.split("half4 contourFrag(")[1].split("ENDCG")[0]
                if variant in {"BP_NATIVE_HAIR", "BP_SURFACE_INK"}:
                    self.assertIn("if (_AtlasOpaque > .5) col.a = 1", forward)
                    self.assertIn("if (_AtlasOpaque < .5) {", contour)
                    self.assertIn("(pigment.a - _Cutoff) / max(fwidth(pigment.a)", contour)
                    self.assertIn("clip(coverage - .0001)", contour)
                    self.assertIn("half4(ink, coverage)", contour)
                    self.assertIn("if (_AtlasOpaque < .5 && i.paletteTag", shadow)
                else:
                    self.assertNotIn("_AtlasOpaque", forward)
                if variant == "DEFAULT":
                    self.assertIn("tex2Dbias(_BrowDI", forward)
                    self.assertIn("alpha <= .5", forward)
                    self.assertNotIn("_BrowDI", shadow)
                else:
                    self.assertNotIn("tex2Dbias(_BrowDI", forward)
                if variant == "BP_NATIVE_IRIS":
                    self.assertIn("float4(tex2D(_IrisDiffuse,uv01.zw).rgb,1)", forward)
                    self.assertIn("tex2D(_IrisSpec", forward)
                    self.assertNotIn("clip(", shadow)
                    self.assertNotIn("tex2D(_MainTex", shadow)
                else:
                    self.assertIn("clip(", shadow)
                    if variant == "BP_NATIVE_LASH":
                        self.assertIn("col.a = tex2D(_LashCoverage", forward)
                        self.assertIn("tex2D(_LashCoverage", shadow)

    def test_opaque_material_forces_fresh_unity_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            (stage / "Avatar.fbx").write_bytes(b"model")
            target = Path(tmp) / "test.unitypackage"
            for name, mode in (("Hair", "model"), ("SurfaceInk", "actions")):
                if mode == "actions":
                    studio.write(stage / "Editor/Commands.json", {"commands": []})
                material = {"slot": "example", "atlasOpaque": True}
                studio.write(stage / (name + ".json"), {"materials": [material]})
                studio.pack_scene(stage, target, "Test", "abc")
                with tarfile.open(target) as archive:
                    paths = [archive.extractfile(n).read().decode() for n in archive.getnames()
                             if n.endswith("/pathname")]
                self.assertTrue(any(p.endswith(f"-{mode}-surface12/Avatar.fbx") for p in paths))
                (stage / (name + ".json")).unlink()

    def test_lenses_have_shader_and_force_a_fresh_scene(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            studio.write(stage / "Eyes.json", {"materials": [{"slot": "BP_Lens_0", "lensTint": [0, 0, 0, .3]}]})
            studio.write(stage / "Garments.json", {"garments":[{"anchoredPanels":6}]})
            studio.pack_scene(stage, target, "Test", "abc", fixed_gaze=True)
            with tarfile.open(target) as archive:
                paths = [archive.extractfile(n).read().decode() for n in archive.getnames()
                         if n.endswith("/pathname")]
            self.assertTrue(any(p.endswith("/BPGlasses.shader") for p in paths))
            self.assertTrue(any(p.endswith("-fixed-surface15/Eyes.json") for p in paths))

    def test_launcher_choices_independent(self):
        root = studio.HERE.parent
        layout = ET.parse(root / 'studio.xaml')
        controls = {box.get('{http://schemas.microsoft.com/winfx/2006/xaml}Name')
                    for box in layout.findall('.//{*}CheckBox')}
        self.assertTrue({'GameActions', 'BlendActions', 'ExportVRC', 'FixedGaze'} <= controls)
        script = (root / 'studio-ui.ps1').read_text(encoding='utf-8-sig')
        for choice in ('GameActions', 'BlendActions'):
            self.assertIn(f"$actions = $ui.{choice}.IsChecked", script)
        self.assertIn("EnvironmentVariables['BP_GAME_ACTIONS'] = if ($actions)", script)
        self.assertIn(" --from-blend", script)
        self.assertIn("--disable-autoexec", script)
        for choice, env in [('ExportVRC', 'BP_EXPORT_VRC'),
                            ('FixedGaze', 'BP_FIXED_GAZE')]:
            self.assertIn(f"EnvironmentVariables['{env}'] = if ($ui.{choice}.IsChecked)", script)

    def test_fixed_gaze_uses_separate_scene_and_keeps_surface_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            (stage / "Editor").mkdir(parents=True)
            target = Path(tmp) / "test.unitypackage"
            studio.write(stage / "Garments.json", {"garments":[{"anchoredPanels":6}]})
            for mode in ("model", "actions"):
                if mode == "actions":
                    studio.write(stage / "Editor/Commands.json", {"commands":[]})
                for fixed in (True, False):
                    studio.pack_scene(stage, target, "test", "abcd", fixed_gaze=fixed)
                    with tarfile.open(target) as archive:
                        assets = {archive.extractfile(n).read().decode(): n.split("/")[0]
                                  for n in archive.getnames() if n.endswith("/pathname")}
                        self.assertTrue(any(p.endswith("/Editor/BPStableGaze.cs") for p in assets))
                        folder = mode + ("-fixed" if fixed else "") + "-surface14"
                        key = next(v for k,v in assets.items() if k.endswith(folder + "/StudioExport.json"))
                        manifest = json.load(archive.extractfile(key + "/asset"))
                        self.assertEqual(manifest.get("fixedGaze", False), fixed)

    def test_catalog_keeps_complete_sequences(self):
        template = studio.read(studio.HERE / 'commands.json')
        names = [t['name'] for t in template['clips']]
        result, skipped = studio.select_commands(template, names, 1)
        seated = [c for c in result['commands'] if c['group'] == '坐姿']
        self.assertEqual([c['id'] for c in seated],
                         [42,54,55,56,57,58,74,105,106,107,108,158,163,164,182,185])
        self.assertEqual(len(result['commands']), 136)
        self.assertEqual(len(result['clips']), 288)
        self.assertFalse(any(t['name'].lower().endswith('_sit') for t in result['clips']))
        standing = {c['source'].lower() for c in result['commands'] if c['group'] == '站姿'}
        for c in template['commands']:
            if c not in result['commands']:
                self.assertEqual(c['group'], '坐姿')
                self.assertIn(c['source'][:-4].lower(), standing)
        male, missing = studio.select_commands(template, [n.replace('AS_F000_', 'AS_M000_') for n in names], 0)
        self.assertFalse(missing)
        self.assertEqual([c['id'] for c in male['commands']], [c['id'] for c in result['commands']])
        self.assertEqual(skipped, [])
        cut = next(c['end'] for c in result['commands'] if c.get('end'))
        result, skipped = studio.select_commands(template, set(names) - {cut}, 1)
        self.assertTrue(skipped)
        self.assertFalse(any(cut in c.values() for c in result['commands']))
        self.assertEqual({t['name'] for t in result['clips']},
                         {c[k] for c in result['commands'] for k in ('start','main','end') if c.get(k)})

    def test_common_body_library_includes_stretch_and_full_male_sequences(self):
        template = studio.read(studio.HERE / "commands.json")
        extras = studio.read(studio.HERE / "extra_commands.json")
        available = {t["name"].replace("AS_F000_", "AS_C000_").replace("SitKakaEnd", "SitKakaeEnd")
                     for t in template["clips"] + extras["clips"]}
        for gender in (0, 1):
            result, missed = studio.select_commands(template, available, gender, extras)
            self.assertFalse(missed)
            by_id = {c["id"]: c for c in result["commands"]}
            self.assertEqual(len(by_id), 179)
            self.assertEqual(len({t["name"] for t in result["clips"]}), 346)
            self.assertEqual(by_id[65]["main"], "AS_C000_FFF_EMO_Stretch")
            self.assertEqual(by_id[55]["end"], "AS_C000_FFF_EMO_SitKakaeEnd")
            self.assertNotIn(66, by_id)  # Requires a chair in the game.
            self.assertFalse(next(t["events"] for t in result["clips"]
                                  if t["name"] == by_id[38]["main"]))

        available.add("AS_M000_FFF_EMO_Applause")
        result, missed = studio.select_commands(template, available, 0)
        self.assertFalse(missed)
        clap = next(c for c in result["commands"] if c["id"] == 38)
        for phase in ("start", "main", "end"):
            self.assertTrue(clap[phase].startswith("AS_C000_"))

    def test_gaits_prefer_matching_family_and_fall_back_to_common(self):
        common = gait_sources("C")
        self.assertEqual(len(common), 10)
        available = {n: n for n in common.values()}
        self.assertEqual(gait_actions("M", available), common)
        self.assertEqual(gait_actions("F", available), common)
        for family in ("M", "F"):
            names = {k: n.replace("AS_C000_", f"AS_{family}000_") for k, n in common.items()}
            available.update({n: n for n in names.values()})
            self.assertEqual(gait_actions(family, available), names)
        self.assertEqual(gait_actions("M", {}), {})

    def test_m01_requires_both_local_transitions_and_is_independent_of_f01(self):
        template = studio.read(studio.HERE / "commands.json")
        self.assertNotIn("vrc/creation_transitions.json",
                         (studio.HERE.parent / "release-files.txt").read_text(encoding="utf-8").splitlines())
        poses = {c["id"]: c for c in template["commands"] if c["id"] in (87, 91)}
        clips = {c[k] for c in poses.values() for k in ("start", "main", "end")}
        for gender in (0, 1):
            catalog, _ = studio.select_commands(template, clips, gender)
            self.assertEqual([c["id"] for c in catalog["commands"]], [87, 91])
            for phase in ("start", "end"):
                catalog, missed = studio.select_commands(template, clips - {poses[87][phase]}, gender)
                self.assertIn(poses[87]["label"], missed)
                self.assertEqual([c["id"] for c in catalog["commands"]], [91])
                self.assertEqual({t["name"] for t in catalog["clips"]},
                                 {poses[91][k] for k in ("start", "main", "end")})

    def test_extra_menu_sequences_keep_original_ids_and_face_phases(self):
        template = studio.read(studio.HERE / "commands.json")
        extras = studio.read(studio.HERE / "extra_commands.json")
        for gender in (0, 1):
            names = {t["name"] for t in template["clips"] + extras["clips"]}
            if gender == 0:
                names = {n.replace("AS_F000_", "AS_M000_") for n in names}
            old, _ = studio.select_commands(template, names, gender)
            result, missed = studio.select_commands(template, names, gender, extras)
            self.assertFalse(missed)
            for key in ("commands", "clips"):
                self.assertEqual(old[key], result[key][:len(old[key])])
            ids = [row["id"] for row in result["commands"]]
            self.assertEqual(len(set(ids)), 179)
            self.assertTrue(all(0 < n <= 255 for n in ids))
            commands = result["commands"][len(old["commands"]):]
            self.assertEqual(len(commands), 43)
            self.assertTrue(all(c["group"] == "未实装" for c in commands))
            self.assertEqual([sum(c["section"] == key for c in commands)
                              for key in ("独立动作", "结算待机", "任务动作")], [7, 3, 33])
            takes = result["clips"][len(old["clips"]):]
            used = [c[k] for c in commands for k in ("start", "main", "end") if k in c]
            self.assertEqual(len(set(used)), 58)
            self.assertEqual([t["name"] for t in takes], used)
            self.assertFalse(any(n.lower().endswith("_sit") for n in used))
            self.assertTrue(all(t["seconds"] > 0 for t in takes))
            events = [(t, e) for t in takes for e in t["events"]]
            self.assertEqual(len(events), 36)
            self.assertTrue(all(0 <= e["start"] < e["end"] <= t["seconds"] + .001 for t, e in events))
            self.assertTrue(all(c.get("ground") for c in commands if c["label"] in ("蹲下", "伏地致歉")))
            self.assertIn("AS_F000_QST_EMO_Talk000" if gender else "AS_C000_QST_EMO_Talk00", used)
            self.assertTrue(all(c["loop"] for c in commands if c.get("start")))
            self.assertTrue(all("female" not in c for c in commands))

    def test_extra_selection_falls_back_as_a_unit_and_skips_missing_exit(self):
        extras = studio.read(studio.HERE / "extra_commands.json")
        names = {t["name"] for t in extras["clips"]}
        names.remove("AS_F000_QST_EMO_ApplauseEnd")
        names.remove("AS_C000_FFF_EMO_Dance01End")
        result, missed = studio.select_commands({"commands": [], "clips": []}, names, 1, extras)
        self.assertEqual(missed, ["未实装·舞蹈 01"])
        used = {t["name"] for t in result["clips"]}
        self.assertFalse(any("Dance01" in n or n.startswith("AS_F000_QST_EMO_Applause") for n in used))
        self.assertTrue(all("AS_C000_QST_EMO_Applause" + suffix in used for suffix in ("Start", "", "End")))

    def test_non_emissive_veil_keeps_native_alpha_map_in_tryon(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            stage.mkdir()
            name = "BP_Accessory_0_SP.tga"
            mask = bytes(range(256))
            (stage / name).write_bytes(mask)
            veil = dict(slot="BP_Accessory_0", blend=True, punchThrough=True, opacity=.7,
                        glow=[0]*3, glow2=[0]*3, accessoryMask=name)
            studio.write(stage / "AccessorySurfaces.json", {"materials": [veil]})
            target = Path(tmp) / "veil.unitypackage"
            studio.pack_scene(stage, target, "veil", "abcd")
            with tarfile.open(target) as archive:
                files = {Path(archive.extractfile(n).read().decode()).name: n.split("/")[0] + "/asset"
                         for n in archive.getnames() if n.endswith("/pathname")}
                saved = json.load(archive.extractfile(files["AccessorySurfaces.json"]))["materials"]
                self.assertEqual(saved, [veil])
                self.assertEqual(archive.extractfile(files[saved[0]["accessoryMask"]]).read(), mask)
                self.assertIn("BPDaylight.lilcontainer", files)
                self.assertNotIn("BPToon.shader", files)

    def test_accessory_manifest_and_plane_survive_model_only_package(self):
        mounts = {"accessory1":{"anchor":"Head_J"}, "accessory8":{"chains":["tip"], "planes":1}}
        chain = {"slot":"accessory8", "bones":["accessory8_tip"],
                 "colliders":[{"plane":True, "bone":"accessory8_Root_J"}]}
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            stage.mkdir()
            studio.write(stage / "GarmentChains.json", {"chains":[chain]})
            self.assertEqual(studio.package_accessories(stage, mounts), [])
            surfaces = {"materials": [{"slot": "BP_Accessory_0", "opacity": .5}]}
            studio.write(stage / "AccessorySurfaces.json", surfaces)
            target = Path(tmp) / "tail.unitypackage"
            studio.pack_scene(stage, target, "test", "abcd")
            with tarfile.open(target) as archive:
                files = {Path(archive.extractfile(n).read().decode()).name: n.split("/")[0] + "/asset"
                         for n in archive.getnames() if n.endswith("/pathname")}
                self.assertEqual(json.load(archive.extractfile(files["Accessories.json"])), mounts)
                self.assertEqual(json.load(archive.extractfile(files["AccessorySurfaces.json"])), surfaces)
                self.assertTrue(any(archive.extractfile(n).read().endswith(b"-surface16/Accessories.json")
                                    for n in archive.getnames() if n.endswith("/pathname")))
                self.assertEqual(json.load(archive.extractfile(files["GarmentChains.json"]))["chains"], [chain])
                self.assertIn("BPGarmentChains.cs", files)
            chain.update(bones=["accessory1_tip"], colliders=[])
            studio.write(stage / "GarmentChains.json", {"chains":[chain]})
            self.assertEqual(len(studio.package_accessories(stage, mounts)), 2)

    def test_cloth_update_uses_fresh_scene_with_shared_editor_scripts(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "Avatar"
            stage.mkdir()
            (stage / "Avatar.fbx").write_bytes(b"model")
            target = Path(tmp) / "coat.unitypackage"
            studio.write(stage / "Garments.json", {"garments": [{"coefficientVersion": 3, "linearDrag": .4}]})
            studio.pack_scene(stage, target, "冬装", "abcd")
            with tarfile.open(target) as archive:
                paths = {archive.extractfile(n).read().decode(): n.split("/")[0]
                         for n in archive.getnames() if n.endswith("/pathname")}
                directory = "Assets/BPCharacterStudio/Exports/冬装-abcd-lil-model-surface4/"
                self.assertIn(directory + "Avatar.fbx", paths)
                payload = archive.extractfile(paths[directory + "Garments.json"] + "/asset")
                self.assertEqual(json.load(payload)["garments"][0]["linearDrag"], .4)
                self.assertTrue(any(p.endswith("/Editor/BPGarmentPhysics.cs") for p in paths))

            studio.write(stage / "Garments.json", {"garments": [{"asset": "SK_CH_F000_bdu_wnt_001_02_Clothing_0"}]})
            studio.pack_scene(stage, target, "冬装", "abcd")
            with tarfile.open(target) as archive:
                paths = [archive.extractfile(n).read().decode() for n in archive.getnames() if n.endswith("/pathname")]
                self.assertIn(directory.replace("surface4", "surface11") + "Avatar.fbx", paths)
                self.assertTrue(any(p.endswith("/Editor/BPWinterHem.cs") for p in paths))

            studio.write(stage / "BrowInk.json", {"points": []})
            studio.write(stage / "FaceNormals.json", {"version": 1})
            for mode in ("model", "actions"):
                if mode == "actions":
                    (stage / "Editor").mkdir(exist_ok=True)
                    studio.write(stage / "Editor/Commands.json", {"commands": []})
                studio.pack_scene(stage, target, "冬装", "abcd")
                with tarfile.open(target) as archive:
                    paths = [archive.extractfile(n).read().decode() for n in archive.getnames()
                             if n.endswith("/pathname")]
                self.assertIn(directory.replace("model-surface4", mode + "-surface11") + "Avatar.fbx", paths)

    def test_native_mouth_rest_removes_only_the_legacy_idle_correction(self):
        reference = studio.read(studio.HERE / "legacy_role1/MouthPlayback.json")["idle"]["lanes"]
        shapes = {c["shape"] for lane in reference for c in lane["curves"]} | {"M_open_01"}
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            studio.write(stage / "FaceShapes.json", {"shapes": [{"name": s} for s in shapes]})
            for variant in ("100", "101", "102"):
                parts = {"mouth": "SK_CH_F100_mou_01_" + variant}
                for native in (False, True):
                    studio.prepare_mouth(stage, {}, parts, None, "abcd", native_rest=native)
                    idle = studio.read(stage / "Editor/MouthPlayback.json")["idle"]["lanes"]
                    self.assertEqual(idle[1:], reference[1:])
                    curves = {c["shape"] for c in idle[0]["curves"]}
                    expected = {"M_ang_04", "M_smile_01"} if variant == "101" else {"M_ang_04"}
                    self.assertEqual(curves, set() if native else expected)

    def test_model_and_action_assets_are_isolated(self):
        reference = studio.read(studio.HERE / 'legacy_role1/MouthPlayback.json')
        shapes = {c['shape'] for take in [reference['idle'], *reference['takes']]
                  for lane in take['lanes'] for c in lane['curves']} | {'M_open_01'}
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            stage = base / 'Avatar'
            stage.mkdir()
            studio.write(stage / 'FaceShapes.json', {'shapes': [{'name': s} for s in shapes]})
            (stage / 'Avatar.fbx').write_bytes(b'model')
            studio.write(stage / 'FaceNormals.json', {'version': 1})
            studio.write(stage / "BrowInk.json", {"points": []})
            common = None
            for actions in (False, True):
                template = studio.read(studio.HERE / 'commands.json')
                extras = studio.read(studio.HERE / 'extra_commands.json')
                names = [t['name'] for t in template['clips'] + extras['clips']]
                catalog = studio.select_commands(template, names, 1, extras)[0] if actions else None
                studio.prepare_mouth(stage, {'gender': 1, 'voice_id': 3}, {'mouth': 'SK_CH_F100_mou_01_101'}, catalog, 'abcd')
                data = studio.read(stage / 'Editor/MouthPlayback.json')
                self.assertEqual(len(data['takes']), 229 if actions else 0)
                if actions:
                    studio.write(stage / 'Editor/Commands.json', catalog | {"commandRevision": 2})
                    (stage / 'Editor/Motion01.bytes').write_bytes(b'take')
                target = base / 'test.unitypackage'
                studio.pack_scene(stage, target, '角色一', 'abcd')
                with tarfile.open(target) as archive:
                    paths = {archive.extractfile(n).read().decode(): n.split('/')[0]
                             for n in archive.getnames() if n.endswith('/pathname')}
                for name in ('LICENSE.txt', 'NOTICE.txt'):
                    self.assertTrue(any(p.endswith('/Editor/' + name) for p in paths))
                self.assertEqual(any(p.endswith('/Commands.json') for p in paths), actions)
                self.assertEqual(any(p.endswith('/Motion01.bytes') for p in paths), actions)
                folder = next(p for p in paths if p.endswith('/Avatar.fbx'))
                self.assertIn('-cmd2-lil-actions-surface10/' if actions else '-model-surface7/', folder)
                scripts = {p: guid for p, guid in paths.items() if p.endswith(('.shader', '.cs'))}
                self.assertTrue(any(p.endswith('/Editor/BPGroundMotion.cs') for p in scripts))
                self.assertTrue(any(p.endswith('/Editor/BPStances.cs') for p in scripts))
                self.assertIn(folder.replace('/Avatar.fbx', '/FaceNormals.json'), paths)
                self.assertIn(folder.replace('/Avatar.fbx', '/BrowInk.json'), paths)
                self.assertTrue(any(p.endswith('/Editor/BPFaceNormals.cs') for p in scripts))
                if common:
                    self.assertEqual(common, scripts)
                common = scripts


class SavedSceneChecks(unittest.TestCase):
    def test_saved_model_needs_rig_face_ids_and_optional_actions(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        scene = MagicMock()
        body = MagicMock()
        body.type = 'MESH'
        body.get.side_effect = {'bp_slot': 'character', 'bp_pose_controls': 'Pose'}.get
        body.modifiers = [SimpleNamespace(type='ARMATURE', object=object())]
        body.data.attributes = {'bp_face_vertex_id': object()}
        scene.objects = {'Character': body, 'Pose': SimpleNamespace(type='ARMATURE')}
        fields = dict(bp_appearance='{"gender":1}', bp_part_packages='{}', bp_part_meshes='{}',
                      bp_native_face_skin='native')
        scene.get.side_effect = fields.get
        scene.__getitem__.side_effect = fields.__getitem__
        data = SimpleNamespace(texts={'native': 'text'}, actions=[])
        studio.validate_scene(scene, data, False)
        with self.assertRaisesRegex(ValueError, "取消勾选"):
            studio.validate_scene(scene, data, True)
        body.data.attributes.clear()
        with self.assertRaisesRegex(ValueError, "顶点编号"):
            studio.validate_scene(scene, data, False)
        scene.objects.pop('Pose')
        with self.assertRaisesRegex(ValueError, "姿态骨架"):
            studio.validate_scene(scene, data, False)
        scene.objects.clear()
        with self.assertRaisesRegex(ValueError, "角色网格"):
            studio.validate_scene(scene, data, False)
