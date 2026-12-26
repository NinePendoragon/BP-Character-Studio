"""Build the Windows portable release from its distribution file list."""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = "BP-Character-Studio.exe"


def build_launcher(root, directory):
    """Compile in an isolated folder so an existing local EXE cannot enter the ZIP."""
    source = (root / "src/launcher.c").resolve()
    if os.name == "nt" and shutil.which("cl.exe"):
        command = ["cl.exe", "/nologo", "/O1", "/utf-8", "/GS-", str(source),
                   "/link", "/subsystem:windows", "/entry:studio_start", "/out:" + LAUNCHER,
                   "kernel32.lib", "shell32.lib", "user32.lib"]
    else:
        gcc = shutil.which("x86_64-w64-mingw32-gcc") or shutil.which("x86_64-w64-mingw32-gcc-posix")
        if not gcc:
            raise RuntimeError("Use an x64 Visual Studio developer shell with Windows SDK or install MinGW-w64.")
        command = [gcc, "-Os", "-nostdlib", "-mwindows", "-Wl,--entry,studio_start,--no-insert-timestamp",
                   "-o", LAUNCHER, str(source), "-lkernel32", "-lshell32", "-luser32"]
    subprocess.run(command, cwd=directory, check=True)


def package(root, destination, *, rebuilt=False):
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    number = r"(?:0|[1-9][0-9]{0,7})"
    if not re.fullmatch(rf"v{number}\.{number}\.{number}(?:-(alpha|beta|rc)\.{number})?", version):
        raise ValueError(f"Invalid VERSION: {version}")
    names = (root / "release-files.txt").read_text(encoding="utf-8").splitlines()
    if len(names) != len(set(names)) or not {"VERSION", "release-files.txt", "studio-update.ps1", LAUNCHER} <= set(names):
        raise ValueError("Invalid distribution file list")
    replacements = {}
    if rebuilt:
        if __package__:
            from .build_plugins import compare
        else:
            from build_plugins import compare
        replacements[LAUNCHER] = LAUNCHER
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
                if name == LAUNCHER and not rebuilt:
                    with tempfile.TemporaryDirectory(dir=destination) as folder:
                        build_launcher(root, folder)
                        archive.write(Path(folder) / name, f"bp-character-studio/{name}")
                    continue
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
