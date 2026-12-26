"""Consistency checks for the Windows UI, portraits and portable build."""
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import character
from bp_character.studio_portrait import portrait_path

ROOT = Path(__file__).resolve().parents[1]


class StudioGuiTests(unittest.TestCase):
    def test_daylight_only_changes_saved_blender_materials(self):
        import os
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(character.creation_daylight_enabled(None, None))
            os.environ["BP_CREATION_DAYLIGHT"] = "0"
            self.assertFalse(character.creation_daylight_enabled(None, None))
            self.assertTrue(character.creation_daylight_enabled(Path("portrait.png"), None))
            self.assertTrue(character.creation_daylight_enabled(None, {}))
            os.environ["BP_CREATION_DAYLIGHT"] = "1"
            self.assertTrue(character.creation_daylight_enabled(None, None))

        layout = (ROOT / "studio.xaml").read_text(encoding="utf-8")
        ui = (ROOT / "studio-ui.ps1").read_text(encoding="utf-8-sig")
        self.assertIn('x:Name="Daylight"', layout)
        self.assertIn("EnvironmentVariables['BP_CREATION_DAYLIGHT'] = if ($ui.Daylight.IsChecked)", ui)
        self.assertIn("$saved.daylight -is [bool]", ui)

    def test_outline_sliders_use_identical_limits_and_distinct_settings(self):
        layout = ElementTree.parse(ROOT / "studio.xaml")
        ui = (ROOT / "studio-ui.ps1").read_text(encoding="utf-8-sig")
        for key in ("Skin", "Cloth"):
            name = key + "OutlineScale"
            slider = next(n for n in layout.iter() if n.get("{http://schemas.microsoft.com/winfx/2006/xaml}Name") == name)
            self.assertEqual([slider.get(k) for k in ("Minimum", "Value", "Maximum")], ["0", "1", "2"])
            self.assertIn(f"EnvironmentVariables['BP_{key.upper()}_OUTLINE_SCALE'] = $ui.{name}.Value", ui)

    def test_all_stages_and_controls_have_three_translations(self):
        strings = json.loads((ROOT / 'studio-text.json').read_text(encoding='utf-8'))
        layout = (ROOT / 'studio.xaml').read_text(encoding='utf-8')
        ElementTree.fromstring(layout)
        ui = (ROOT / 'studio-ui.ps1').read_text(encoding='utf-8-sig')
        keys = set(re.findall(r'DynamicResource T\.(\w+)', layout))
        keys.update(re.findall(r"\bTr '([^']+)'", ui))
        for file in (ROOT / 'release-files.txt').read_text(encoding='utf-8').splitlines():
            if not file.endswith('.py'):
                continue
            keys.update(re.findall(r'progress\("([^"]+)"', (ROOT / file).read_text(encoding='utf-8')))
        self.assertFalse(keys - strings.keys())
        self.assertEqual(len(strings), len({k.lower() for k in strings}))
        for key, row in strings.items():
            self.assertEqual(len(row), 3, key)
            self.assertTrue(all(t.strip() for t in row), key)
            self.assertEqual(len({tuple(sorted(re.findall(r'\{\d+\}', t))) for t in row}), 1, key)

    def test_preview_selection_does_not_export_a_model(self):
        with tempfile.TemporaryDirectory() as folder:
            save = Path(folder) / '角色.json'
            save.write_bytes(b'{"characters":[{"characreate":{"a":1}},{"characreate":{"a":2}}]}')
            digest = hashlib.sha256(save.read_bytes()).hexdigest()
            with patch.object(character, 'export_character') as export, patch.object(character, 'STUDIO_HOME', folder):
                character.run(save, 2, digest.upper(), portraits_only=True)
                export.assert_called_once_with({'a': 2}, '角色-2',
                    portrait=Path(folder) / '.c' / 'p' / (digest + '-2.png'))
                export.reset_mock()
                save.write_bytes(b'{}')
                with self.assertRaises(ValueError):
                    character.run(save, 2, digest, portraits_only=True)
                export.assert_not_called()
            for key, slot in (('../test', 1), (digest, 0), (None, 1)):
                with self.assertRaises(ValueError):
                    portrait_path(folder, key, slot)

    def test_distribution_includes_source_and_license(self):
        files = (ROOT / 'release-files.txt').read_text(encoding='utf-8').splitlines()
        self.assertTrue({'studio-text.json', 'bp_character/studio_portrait.py', 'LICENSE', 'NOTICE.txt',
                         'src/launcher.c'} <= set(files))
        for package in ('bp_actions', 'bp_assets', 'bp_fitting', 'bp_lighting', 'bp_character', 'bp_garments', 'bp_wardrobe'):
            self.assertIn(f'{package}/__init__.py', files)
            for path in (ROOT / package).rglob('*.py'):
                self.assertIn(path.relative_to(ROOT).as_posix(), files)
        self.assertIn('GPL-3.0-only', (ROOT / 'NOTICE.txt').read_text(encoding='utf-8'))
        self.assertFalse(any(f.startswith(('.c/', 'character-cache/', 'output/')) for f in files))


class ExistingBlendTests(unittest.TestCase):
    def test_direct_conversion_uses_saved_scene_without_rebuilding_or_saving(self):
        import os
        import sys
        from unittest.mock import Mock

        with tempfile.TemporaryDirectory() as folder:
            model = Path(folder).resolve() / '角色 精修.blend'
            model.write_bytes(b"source")
            bpy = Mock()
            bpy.context.mode = 'OBJECT'
            bpy.data.filepath = str(model)
            bpy.ops.wm.open_mainfile.return_value = {'FINISHED'}
            with (patch.dict(sys.modules, {'bpy': bpy}),
                  patch.object(character, 'STUDIO_HOME', Path(folder)),
                  patch.object(character, 'export_character') as rebuild,
                  patch('vrc.studio_export.validate_scene') as validate,
                  patch.object(character, 'prepare_blend_references') as references,
                  patch.object(character, 'package_vrc') as package):
                for actions in (False, True):
                    with patch.dict(os.environ, BP_GAME_ACTIONS=str(int(actions))):
                        character.convert_blend(model)
                    bpy.ops.wm.open_mainfile.assert_called_with(filepath=str(model), load_ui=False, use_scripts=False)
                    validate.assert_called_with(bpy.context.scene, bpy.data, actions)
                    references.assert_called_with(bpy.context.scene)
                    package.assert_called_with(model, actions, output=Path(folder)/'output')
                rebuild.assert_not_called()
                bpy.ops.wm.save_as_mainfile.assert_not_called()

    def test_only_missing_reference_meshes_are_requested(self):
        slots = ['upper', 'eye', 'nose', 'line', 'brow', 'mouth', 'accessory1']
        parts = {s: 'SK_CH_' + s for s in slots}
        packages = {s: 'CP_CH_' + s for s in slots}
        meshes = {s: f'Game/Character/Model/{name}.gltf' for s, name in parts.items()}
        meshes['accessory1'] = 'static-packages/other.glb'
        scene = dict(bp_part_meshes=json.dumps(parts), bp_part_packages=json.dumps(packages),
                     bp_export_report=json.dumps(dict(meshes=meshes)))
        with (patch.object(character, 'resource_tools', return_value=('tool', 'cache', 'game', None)),
              patch.object(character, 'mesh_refs', {}),
              patch.object(character, 'mesh_file') as lookup,
              patch.object(character, 'export_mesh_package') as fetch):
            lookup.side_effect = lambda name, required: None if name == parts['eye'] and not fetch.called else name
            character.prepare_blend_references(scene)
            fetch.assert_called_once_with('tool', 'cache', 'game', '/Game/Character/Model/SK_CH_eye')
            self.assertNotIn('SK_CH_accessory1', character.mesh_refs)
            meshes['eye'] = 'Game/../SK_CH_eye.gltf'
            scene['bp_export_report'] = json.dumps(dict(meshes=meshes))
            with self.assertRaisesRegex(ValueError, '源网格'):
                character.prepare_blend_references(scene)


class SavedSceneTests(unittest.TestCase):
    def test_scene_keeps_source_identity_and_inner_mesh_for_reopening(self):
        from bp_character.scene import record_parts

        scene = {}
        appearance = {"gender": 1, "studio_socks": {"L": "长袜", "R": ""}}
        record_parts(scene, {"upper": "Top"}, {"upper": "CP_Top"}, {}, appearance,
                     inner_mesh="Base", identity=(2, "星 星"), missing=["earL", "ring"])
        self.assertEqual((scene["bp_character_slot"], scene["bp_character_name"]), (2, "星 星"))
        self.assertEqual(json.loads(scene["bp_part_meshes"]), {"upper": "Top"})
        self.assertEqual(json.loads(scene["bp_part_packages"]), {"upper": "CP_Top"})
        self.assertEqual(json.loads(scene["bp_appearance"]), appearance)
        self.assertEqual(scene["bp_replaced_inner_mesh"], "Base")
        self.assertEqual(scene["bp_unmatched_slots"], "earL, ring")

    def test_face_rebuild_shares_pose_outputs_and_only_available_weights(self):
        from unittest.mock import Mock
        from bp_character.face import prepare_face

        scene = {}
        blender, repair = Mock(), Mock()
        blender.context.scene = scene
        parts = dict(eye="Eye", brow="Brow", mouth="Mouth")
        nodes = []
        neutral, sources = {"brow": [1]}, {"brow": "Face/B_def"}
        repair.apply.side_effect = lambda *args, **kwargs: args[4].append("pose")
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict("sys.modules", {"bpy": blender, "bp_character.repair_face": repair}), \
                patch("bp_character.eyelid_fit.neutral_poses", return_value=(neutral, sources)), \
                patch("bp_assets.part_presets.extract", return_value={"Eye": "weights"}), \
                patch("bp_character.face.warn") as warn:
            result = prepare_face(parts, {}, {}, Path(folder), None, None, rebuild=True,
                                  expression_nodes=nodes, store_native=False)
        self.assertEqual(result, (None, neutral))
        self.assertEqual(nodes, ["pose"])
        self.assertEqual(json.loads(scene["bp_orbital_poses"]), sources)
        repair.apply.assert_called_once_with(parts, None, neutral, {"eye": "weights"}, nodes, store_native=False)
        self.assertEqual(warn.call_count, 2)

    def test_missing_save_file_is_not_reported_as_success(self):
        from unittest.mock import Mock
        from bp_character.scene import save_model

        blender = Mock()
        blender.ops.wm.save_as_mainfile.return_value = {"FINISHED"}
        with tempfile.TemporaryDirectory() as folder, patch.dict("sys.modules", bpy=blender):
            with self.assertRaisesRegex(RuntimeError, "could not save"):
                save_model(Path(folder), "Test", True, {"warnings": []})
            blender.ops.file.pack_all.assert_called_once_with()
