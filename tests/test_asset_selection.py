"""Resource selection checks that run without Blender or game data."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import paths
from character import prepare_textures
from makeup import mask_path
from materials import textures


class AssetSelectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        paths.asset_index.cache_clear()
        paths.mesh_refs.clear()
        paths.quality_notes.clear()

    def write(self, relative, data=b'test'):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_patch_footer_and_mods_select_new_cache(self):
        pak = self.write('paks/base.pak')
        paks = pak.parent
        base = self.root / 'cache'
        original = paths.version_cache(base, paks)
        self.assertEqual(original, paths.version_cache(base, paks))
        timestamp = pak.stat().st_mtime_ns
        pak.write_bytes(b'edit')
        os.utime(pak, ns=(timestamp, timestamp))
        updated = paths.version_cache(base, paks)
        self.assertNotEqual(original, updated)
        self.write('paks/~mods/a.pak')
        self.assertNotEqual(updated, paths.version_cache(base, paks))
        self.write('cache/Game/old.gltf')
        self.assertIsNone(paths.unique_asset(updated, 'old.gltf'))

    def test_same_name_uses_full_reference_or_reports_ambiguity(self):
        a = self.write('Game/First/Mesh.gltf')
        self.write('Game/Second/Mesh.gltf')
        with patch.object(paths, 'CACHE', self.root):
            with self.assertRaisesRegex(ValueError, 'Game/First/Mesh.gltf'):
                paths.mesh_file('Mesh')
            paths.mesh_refs['Mesh'] = '/Game/First/Mesh'
            self.assertEqual(paths.mesh_file('Mesh'), a)
            a.unlink()
            self.assertIsNone(paths.mesh_file('Mesh', required=False))
        self.write('Game/Other/Makeup.tga')
        self.assertIsNone(mask_path(self.root, '/Game/Expected/Makeup'))

    def test_material_fetch_uses_game_reference_despite_duplicate_texture(self):
        self.write('Game/Material/Coat.props.txt',
                   b"ParameterInfo = { Name=BaseColorTexture } ParameterValue = Texture2D'/Game/Clothes/Cloth.Cloth'")
        self.write('Game/Unrelated/Cloth.tga')
        calls = []
        def extract(ref, path):
            calls.append(ref)
            self.write(path.relative_to(self.root))
        with patch('materials.CACHE', self.root):
            cold = textures('Coat', extract)
            warm = textures('Coat', extract)
        self.assertEqual(calls, ['/Game/Clothes/Cloth'])
        self.assertEqual(cold, warm)
        self.assertEqual(cold['Base Color'], self.root / 'Game/Clothes/Cloth.tga')

    def test_missing_eye_is_reported_for_both_sides_once_each(self):
        eye = {'parts_name': 'f_Iris_003'}
        save = {'eye_left': eye, 'eye_right': eye}
        self.write('Game/Wrong/cmn_C000_eye_03_D.tga')
        calls = []
        def export(ref):
            calls.append(ref)
            if ref.startswith('/Game/') and ref.endswith('_ID'):
                self.write(ref.lstrip('/') + '.tga')
        prepare_textures(save, {}, self.root, export)
        self.assertEqual(paths.quality_notes, {
            '缺少左眼虹膜贴图：cmn_C000_eye_03_D.tga', '缺少右眼虹膜贴图：cmn_C000_eye_03_D.tga'})
        self.assertEqual(calls.count('cmn_C000_eye_03_D'), 1)
        self.write('Game/Character/Common/Material/Eye/Texture/cmn_C000_eye_03_D.tga')
        paths.quality_notes.clear()
        prepare_textures(save, {}, self.root, lambda _: self.fail('unexpected warm-cache export'))
        self.assertFalse(paths.quality_notes)


if __name__ == '__main__':
    unittest.main()
