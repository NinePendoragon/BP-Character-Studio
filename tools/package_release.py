"""Build the Windows portable release from its distribution file list."""
import argparse
import os
from pathlib import Path
import re
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]


def package(root, destination, *, rebuilt=False):
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    number = r"(?:0|[1-9][0-9]{0,7})"
    if not re.fullmatch(rf"v{number}\.{number}\.{number}(?:-(alpha|beta|rc)\.{number})?", version):
        raise ValueError(f"Invalid VERSION: {version}")
    names = (root / "release-files.txt").read_text(encoding="utf-8").splitlines()
    if len(names) != len(set(names)) or not {"VERSION", "release-files.txt", "studio-update.ps1"} <= set(names):
        raise ValueError("Invalid distribution file list")
    replacements = {}
    if rebuilt:
        if __package__:
            from .build_plugins import compare
        else:
            from build_plugins import compare
        replacements['BP-Character-Studio.exe'] = 'BP-Character-Studio.exe'
        for plugin in ('bpface', 'l4d2'):
            compare(destination, plugin)
            for suffix in ('zip', 'json'):
                entry = f'{plugin}.{suffix}'
                replacements['plugin-packages/' + entry] = entry
        if not replacements.keys() <= set(names):
            raise ValueError('Missing rebuilt component in distribution list')
    result = destination / f"BP-Character-Studio-{version}.zip"
    with tempfile.NamedTemporaryFile(dir=destination, delete=False) as f:
        temporary = Path(f.name)
    try:
        with ZipFile(temporary, "w", ZIP_DEFLATED, compresslevel=9) as archive:
            for name in names:
                base = destination if name in replacements else root
                source = replacements.get(name, name)
                path = (base / source).resolve()
                if path.relative_to(base.resolve()).as_posix() != source:
                    raise ValueError(f"Invalid distribution path: {name}")
                archive.write(path, f"bp-character-studio/{name}")
        with ZipFile(temporary) as archive:
            if damaged := archive.testzip():
                raise ValueError(f"Damaged archive member: {damaged}")
        os.replace(temporary, result)
    finally:
        temporary.unlink(missing_ok=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rebuilt', type=Path, help='Use freshly compiled launchers and write a candidate here')
    args = parser.parse_args()
    print(package(ROOT, args.rebuilt or ROOT.parent, rebuilt=args.rebuilt is not None))
