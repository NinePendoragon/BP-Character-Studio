"""Check the import environment used by Blender without inheriting the developer's paths."""
import ast
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ModuleLayoutTests(unittest.TestCase):
    def test_entry_modules_leave_import_paths_alone(self):
        # Blender's executable does not accept CPython's -I and -c switches.
        if 'bpy' in sys.modules:
            self.skipTest("Run with the offline Python suite")
        subprocess.run([sys.executable, '-I', '-c', """
import sys
sys.path.insert(0, sys.argv[1])
paths = sys.path.copy()
import character, wardrobe, tail_fit
from vrc import studio_export, garment_chains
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
