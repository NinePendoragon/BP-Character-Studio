import json
from pathlib import Path
import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET

from vrc import studio_export as studio


class StudioExportTests(unittest.TestCase):
    def test_launcher_choices_independent(self):
        root = studio.HERE.parent
        layout = ET.parse(root / 'studio.xaml')
        controls = {box.get('{http://schemas.microsoft.com/winfx/2006/xaml}Name')
                    for box in layout.findall('.//{*}CheckBox')}
        self.assertTrue({'GameActions', 'ExportVRC'} <= controls)
        script = (root / 'studio-ui.ps1').read_text(encoding='utf-8-sig')
        for choice, env in [('GameActions', 'BP_GAME_ACTIONS'), ('ExportVRC', 'BP_EXPORT_VRC')]:
            self.assertIn(f"EnvironmentVariables['{env}'] = if ($ui.{choice}.IsChecked)", script)

    def test_catalog_keeps_complete_sequences(self):
        template = studio.read(studio.HERE / 'commands.json')
        names = [t['name'] for t in template['clips']]
        result, skipped = studio.select_commands(template, names, 1)
        self.assertEqual(result, template)
        self.assertEqual(skipped, [])
        cut = next(c['end'] for c in result['commands'] if c.get('end'))
        result, skipped = studio.select_commands(template, set(names) - {cut}, 1)
        self.assertTrue(skipped)
        self.assertFalse(any(cut in c.values() for c in result['commands']))
        self.assertEqual({t['name'] for t in result['clips']},
                         {c[k] for c in result['commands'] for k in ('start','main','end') if c.get(k)})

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
            common = None
            for actions in (False, True):
                catalog = studio.read(studio.HERE / 'commands.json') if actions else None
                studio.prepare_mouth(stage, {'gender': 1, 'voice_id': 3}, {'mouth': 'SK_CH_F100_mou_01_101'}, catalog, 'abcd')
                data = studio.read(stage / 'Editor/MouthPlayback.json')
                self.assertEqual(len(data['takes']), 297 if actions else 0)
                if actions:
                    studio.write(stage / 'Editor/Commands.json', catalog)
                    (stage / 'Editor/Motion01.bytes').write_bytes(b'take')
                target = base / 'test.unitypackage'
                studio.pack_scene(stage, target, '角色一', 'abcd')
                with tarfile.open(target) as archive:
                    paths = {archive.extractfile(n).read().decode(): n.split('/')[0]
                             for n in archive.getnames() if n.endswith('/pathname')}
                self.assertEqual(any(p.endswith('/Commands.json') for p in paths), actions)
                self.assertEqual(any(p.endswith('/Motion01.bytes') for p in paths), actions)
                folder = next(p for p in paths if p.endswith('/Avatar.fbx'))
                self.assertIn('-actions-surface2/' if actions else '-model-surface2/', folder)
                scripts = {p: guid for p, guid in paths.items() if p.endswith(('.shader', '.cs'))}
                if common:
                    self.assertEqual(common, scripts)
                common = scripts
