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
from studio_portrait import portrait_path

ROOT = Path(__file__).resolve().parents[1]


class StudioGuiTests(unittest.TestCase):
    def test_all_stages_and_controls_have_three_translations(self):
        strings = json.loads((ROOT / 'studio-text.json').read_text(encoding='utf-8'))
        layout = (ROOT / 'studio.xaml').read_text(encoding='utf-8')
        ElementTree.fromstring(layout)
        ui = (ROOT / 'studio-ui.ps1').read_text(encoding='utf-8-sig')
        keys = set(re.findall(r'DynamicResource T\.(\w+)', layout))
        keys.update(re.findall(r"\bTr '([^']+)'", ui))
        for file in ('character.py', 'character_actions.py', 'vrc/studio_export.py'):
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
                    portrait=Path(folder) / 'character-cache' / 'portraits' / (digest + '-2.png'))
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
        self.assertTrue({'studio-text.json', 'studio_portrait.py', 'LICENSE', 'NOTICE.txt',
                         'src/launcher.c'} <= set(files))
        self.assertIn('GPL-3.0-only', (ROOT / 'NOTICE.txt').read_text(encoding='utf-8'))
        self.assertFalse(any(f.startswith(('character-cache/', 'output/')) for f in files))
