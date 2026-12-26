"""Check the import environment used by Blender without inheriting the developer's paths."""
import ast
import shutil
import tempfile
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ModuleLayoutTests(unittest.TestCase):
    def test_portable_sources_have_literal_git_exceptions(self):
        from tools.sync_release_files import synced_ignore, portable_rules

        self.assertEqual((ROOT / ".gitignore").read_text(encoding="utf-8"), synced_ignore(ROOT),
                         "Run python tools/sync_release_files.py after editing release-files.txt")
        self.assertEqual(portable_rules(["BP-Character-Studio.exe", "bp_actions/commands.py"]),
                         "!/bp_actions/\n!/bp_actions/commands.py\n")
        for name in ("*.json", "ui/../private", "ui/*.ps1", "ui/[ab].cs", "ui//file", "/foo.py"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                portable_rules([name])

    def test_only_blender_entry_points_are_flat(self):
        files = (ROOT / "release-files.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual({f for f in files if f.endswith(".py") and "/" not in f},
                         {"character.py", "wardrobe.py"})
        for name in ("bp_actions/commands.py", "bp_actions/stance.py", "bp_assets/paths.py"):
            self.assertIn(name, files)
        for name in ("bp_commands.py", "bp_stance.py"):
            self.assertFalse((ROOT / name).exists())

    def test_entry_modules_leave_import_paths_alone(self):
        # Blender's executable does not accept CPython's -I and -c switches.
        if 'bpy' in sys.modules:
            self.skipTest("Run with the offline Python suite")
        subprocess.run([sys.executable, '-I', '-c', """
import sys
sys.path.insert(0, sys.argv[1])
paths = sys.path.copy()
import character, wardrobe
from bp_fitting import tail_fit
from vrc import studio_export, garment_chains
from tools import audit_accessories, skirt_meshes
assert sys.path == paths
""", str(ROOT)], check=True, cwd=ROOT.parent)

    def test_vrc_siblings_are_always_imported_by_package(self):
        # Bare imports create a second module when an export already loaded vrc.<name>.
        folder = ROOT / 'vrc'
        siblings = {p.stem for p in folder.glob('*.py')}
        for path in folder.glob('*.py'):
            for node in ast.walk(ast.parse(path.read_bytes())):
                if isinstance(node, ast.ImportFrom) and not node.level:
                    self.assertNotIn(node.module, siblings, f"{path.name}:{node.lineno}")
                if isinstance(node, ast.Import):
                    for name in node.names:
                        self.assertNotIn(name.name, siblings, f"{path.name}:{node.lineno}")

    def test_portable_modules_do_not_depend_on_old_flat_paths(self):
        files = set((ROOT / 'release-files.txt').read_text().splitlines())
        modules = {Path(f).stem for f in files if f.startswith('bp_') and '/' in f and f.endswith('.py')}
        modules.discard('__init__')
        modules.update(('bp_commands', 'bp_stance'))
        for name in modules:
            self.assertNotIn(name + '.py', files)
        for filename in files:
            if not filename.endswith('.py'):
                continue
            for node in ast.walk(ast.parse((ROOT / filename).read_bytes())):
                if isinstance(node, ast.ImportFrom) and not node.level:
                    imports = [node.module]
                elif isinstance(node, ast.Import):
                    imports = [item.name for item in node.names]
                else:
                    continue
                for name in imports:
                    where = f'{filename}:{node.lineno}'
                    self.assertNotIn(name, modules, where)
                    if name.startswith(('bp_', 'vrc.')) and '.' in name:
                        self.assertIn(name.replace('.', '/') + '.py', files, where)

    def test_offline_dependencies_match_legacy_pip_install(self):
        import tomllib
        config = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
        requirements = (ROOT / 'requirements-dev.txt').read_text(encoding='utf-8')
        packages = [s.strip() for s in requirements.splitlines() if s.strip() and not s.startswith('#')]
        self.assertEqual(config['dependency-groups']['test'], packages)

    def test_standalone_material_readers_do_not_load_scene_builders(self):
        from vrc.package_tryon import CONVERTER_SUPPORT

        if "bpy" in sys.modules:
            self.skipTest("Run with the offline Python suite")
        with tempfile.TemporaryDirectory() as folder:
            for name in CONVERTER_SUPPORT:
                relative = name + ".py"
                target = Path(folder) / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, target)
            subprocess.run([sys.executable, "-I", "-c", """
import os, sys
os.environ.update(BP_STUDIO_HOME=os.getcwd(), BP_PAK_DIR=os.path.join(os.getcwd(), "Paks"))
sys.path.insert(0, os.getcwd())
from bp_lighting.materials import material_chain, material_scalar
assert "bp_lighting.material_nodes" not in sys.modules
"""], check=True, cwd=folder)
