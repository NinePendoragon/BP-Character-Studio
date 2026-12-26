"""Keep opt-in packages, their translations and portable distribution in sync."""
from hashlib import sha256
import json
from pathlib import Path
import re
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]


class PluginPackages(unittest.TestCase):
    def test_bundled_packages(self):
        files = set((ROOT / 'release-files.txt').read_text().splitlines())
        labels = json.loads((ROOT / 'studio-text.json').read_text(encoding='utf-8'))
        self.assertTrue({'ui/studio-plugins.ps1', 'ui/studio-plugin-update.ps1', 'plugin-packages/l4d2-hook.ps1'} <= files)
        self.assertFalse(any(name.startswith('plugins/') for name in files))
        packages = ROOT / 'plugin-packages'
        self.assertIn('plugin-packages/l4d2.json', files)
        self.assertIn('plugin-packages/chillbp.json', files)
        for path in packages.glob('*.json'):
            spec = json.loads(path.read_text(encoding='utf-8'))
            with self.subTest(plugin=path.stem):
                self.assertRegex(path.stem, r'^[a-z][a-z0-9-]*$')
                self.assertEqual(path.stem, spec['id'])
                self.assertIn(spec['title'], labels)
                self.assertIn(spec['description'], labels)
                bundle = path.with_suffix('.zip')
                if path.stem == 'chillbp':
                    self.assertTrue(spec['upstream'])
                    self.assertNotIn('plugin-packages/chillbp.zip', files)
                    self.assertEqual(spec['entry'], 'ChillBP-Launcher.exe')
                    self.assertEqual(set(spec['files']), {spec['entry'], 'README.md'})
                    self.assertTrue(0 < spec['size'] <= 32 * 1024 ** 2)
                    for digest in [spec['sha256'], *spec['files'].values()]:
                        self.assertRegex(digest, r'^[a-f0-9]{64}$')
                    continue
                for p in path, bundle:
                    self.assertIn(p.relative_to(ROOT).as_posix(), files)
                self.assertEqual(sha256(bundle.read_bytes()).hexdigest(), spec['sha256'])
                with ZipFile(bundle) as archive:
                    self.assertIn(spec['entry'], spec['files'])
                    self.assertEqual(set(archive.namelist()), set(spec['files']))
                    self.assertEqual(len({k.casefold() for k in archive.namelist()}), len(archive.namelist()))
                    for name, digest in spec['files'].items():
                        self.assertTrue(all(re.fullmatch(r'[\w][\w. -]*', part) for part in name.split('/')))
                        self.assertEqual(sha256(archive.read(name)).hexdigest(), digest)

    def test_face_adapter_includes_current_sources(self):
        folder = ROOT / 'plugin-packages/bpface'
        with ZipFile(folder.with_suffix('.zip')) as archive:
            for name in ('Studio.cs', 'README.txt', 'package.py'):
                self.assertEqual(archive.read(name), (folder / name).read_bytes(), name)

    def test_plugin_build_comparison_only_ignores_compiler_ids(self):
        from tools.build_plugins import build_identity, check_launcher, read_bundle
        for name in ('bpface', 'l4d2'):
            spec, files = read_bundle(ROOT / 'plugin-packages', name)
            reference = files[spec['entry']]
            timestamp, guid = build_identity(reference)
            rebuilt = bytearray(reference)
            rebuilt[timestamp] ^= 1
            rebuilt[guid + 15] ^= 1
            check_launcher(reference, rebuilt)
            for offset in (timestamp - 1, timestamp + 4, guid - 1, guid + 16, -1):
                changed = rebuilt.copy()
                changed[offset] ^= 1
                with self.subTest(name=name, offset=offset), self.assertRaises(ValueError):
                    check_launcher(reference, changed)

    def test_standard_package_builds_launcher_and_discards_intermediate_files(self):
        import tempfile
        from unittest.mock import patch
        from tools import package_release

        def compile_fixture(root, directory):
            self.assertEqual(root, ROOT)
            (Path(directory) / package_release.LAUNCHER).write_bytes(b'from source')
            (Path(directory) / 'launcher.obj').write_bytes(b'not distributed')

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(package_release, 'build_launcher', compile_fixture):
                archive = package_release.package(ROOT, Path(tmp))
            with ZipFile(archive) as packaged:
                self.assertEqual(packaged.read('bp-character-studio/' + package_release.LAUNCHER), b'from source')
                self.assertFalse(any(name.endswith('.obj') for name in packaged.namelist()))
            with patch.object(package_release, 'build_launcher', side_effect=RuntimeError('compile failed')):
                with self.assertRaises(RuntimeError):
                    package_release.package(ROOT, Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()), [archive])

    def test_portable_candidate_uses_only_named_build_outputs(self):
        import shutil
        import tempfile
        from tools.package_release import package
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for name in ('bpface', 'l4d2'):
                for ext in ('zip', 'json'):
                    shutil.copyfile(ROOT / f'plugin-packages/{name}.{ext}', folder / f'{name}.{ext}')
            launcher = 'BP-Character-Studio.exe'
            (folder / launcher).write_bytes(b'compiled launcher fixture')
            (folder / 'unrelated.exe').write_bytes(b'excluded')
            with ZipFile(package(ROOT, folder, rebuilt=True)) as archive:
                self.assertEqual(archive.read('bp-character-studio/' + launcher), b'compiled launcher fixture')
                self.assertFalse(any('unrelated.exe' in n for n in archive.namelist()))
            (folder / 'bpface.zip').write_bytes(b'corrupt')
            with self.assertRaises(ValueError):
                package(ROOT, folder, rebuilt=True)

    def test_l4d2_sources_match_every_distributed_file(self):
        folder = ROOT / 'plugin-packages/l4d2'
        spec = json.loads(folder.with_suffix('.json').read_bytes())
        with ZipFile(folder.with_suffix('.zip')) as archive:
            for name in spec['files']:
                if name != spec['entry']:
                    self.assertEqual((folder / name).read_bytes(), archive.read(name), name)

    def test_workshop_is_portable_and_source_included(self):
        with ZipFile(ROOT / 'plugin-packages/l4d2.zip') as archive:
            names = set(archive.namelist())
            self.assertTrue({'LICENSE', 'NOTICE.txt', 'launcher/Studio.cs', 'launcher/build.cmd',
                             'TRIAL.md', 'src/build.py', 'src/blend_input.py'} <= names)
            self.assertFalse(any(name.startswith(('work/', 'output/', 'tools/', 'voice/bin/'))
                                 or name.endswith(('.local.json', '.blend', '.vpk', '.pak')) for name in names))
            self.assertNotRegex(archive.read('env.cmd').decode('ascii'), r'(?i)[a-z]:[\\/]')
            hook = (ROOT / 'plugin-packages/l4d2-hook.ps1').read_bytes()
            self.assertIn(b'Select-Blend $env:BP_PLUGIN_BLEND', hook)
            self.assertEqual(archive.read('studio.ps1').count(hook), 1)
