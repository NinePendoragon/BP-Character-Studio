import base64
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
import json
import re
import ntpath
from pathlib import Path
from bp_assets.pak_mods import ModSet

ROOT = Path(__file__).resolve().parents[1]
STUDIO_HOME = Path(os.environ.get("BP_STUDIO_HOME", ROOT))
PAK_DIR = Path(os.environ.get("BP_PAK_DIR", STUDIO_HOME.parent / "BLUEPROTOCOL/Content/Paks"))


def version_cache(base, pak, *, compact=None, mods=None):
    """Include patch/mod packages and the UE package footer (contains the index hash)."""
    import hashlib
    digest = hashlib.sha256()
    mods = mods if mods is not None else ModSet(pak)
    packages = []
    for root, dirs, files in os.walk(pak):
        if not mods.enabled and Path(root) == pak:
            dirs[:] = [d for d in dirs if d.casefold() != "~mods"]
        packages.extend(Path(root) / f for f in files if f.lower().endswith(".pak"))
    packages.sort(key=lambda p: p.as_posix())
    if not packages:
        return base  # Preserve explicitly configured offline caches.
    for package in packages:
        stat = package.stat()
        record = [package.relative_to(pak).as_posix(), stat.st_size, stat.st_mtime_ns]
        digest.update(json.dumps(record).encode("utf-8"))
        with package.open("rb") as stream:
            stream.seek(max(0, stat.st_size - 512))
            digest.update(stream.read(512))
    mods.fingerprint(digest)
    # Encode the same 96 bits using case-insensitive, filesystem-safe names.
    legacy = base / "pak-versions" / digest.hexdigest()[:24]
    key = base64.b32encode(digest.digest()[:12]).decode("ascii").rstrip("=").lower()
    target = (compact or base / ".v") / key
    if not target.exists() and legacy.is_dir():
        return legacy  # Do not move live caches or break earlier versions.
    return target


MODS = ModSet(PAK_DIR, enabled=os.environ.get("BP_USE_MODS") != "0")
_override = os.environ.get("BP_ASSET_CACHE")
CACHE = version_cache(Path(_override) if _override else STUDIO_HOME / "character-cache", PAK_DIR,
                      mods=MODS, compact=None if _override else STUDIO_HOME / ".c")


def run_umodel(args, destination, *, stdout=subprocess.DEVNULL):
    """Keep UModel's working directory and output short even in a legacy installation."""
    def invoke(folder):
        command = ["-out=" + str(folder) if arg.startswith("-out=") else arg for arg in args]
        if MODS.files or not MODS.enabled:
            command = ["-path=" + MODS.view(args)
                       if arg.startswith("-path=") and Path(arg[6:]).absolute() == MODS.pak else arg
                       for arg in command]
        return subprocess.run(command, cwd=folder, stdout=stdout, check=False).returncode

    # Leave room for UmodelSaved and nested package paths. UModel has a
    # shorter limit than Python and can silently omit files in deep trees.
    if len(os.fsencode(destination.absolute())) <= 64:
        return invoke(destination)
    with tempfile.TemporaryDirectory(prefix="bp-") as work:
        stage = Path(work)
        result = invoke(stage)
        if result:
            return result
        # Preserve relative glTF links. Publish buffers before their headers,
        # using a sibling temporary file even when TEMP is on another drive.
        files = (p for p in stage.rglob("*") if p.is_file())
        for source in sorted(files, key=lambda p: p.suffix.lower() in {".gltf", ".uasset"}):
            target = destination / source.relative_to(stage)
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.drive and source.drive.lower() == target.drive.lower():
                source.replace(target)
                continue
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                temporary = Path(tmp.name)
            try:
                shutil.copyfile(source, temporary)
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
        return result


# Blender exports a roster sequentially. Reset these at each character boundary.
mesh_refs = {}
material_dirs = {}  # (cache, Blender name) -> qualified UE material path without extension
quality_notes = set()


def warn(message):
    if message not in quality_notes:
        quality_notes.add(message)
        print(message, flush=True)


@lru_cache(maxsize=8)
def asset_index(root):
    files = {}
    for directory, subdirs, names in os.walk(root):
        subdirs[:] = [d for d in subdirs if d not in {"pak-versions", ".v"}]
        for name in names:
            files.setdefault(os.path.normcase(name), []).append(Path(directory) / name)
    return files


def unique_asset(root, filename, *, companion=None):
    paths = asset_index(root).get(os.path.normcase(filename), ())
    matches = [p for p in paths if p.is_file() and (not companion or p.with_suffix(companion).is_file())]
    if len(matches) > 1:
        names = ", ".join(sorted(p.relative_to(root).as_posix() for p in matches))
        raise ValueError(f"游戏资源重名，无法确定 {filename} 对应的路径：{names}")
    return matches[0] if matches else None


def bind_material(root, material, mesh, *, variant=None):
    """Keep Blender's .001 suffix as the instance key, not as part of the UE name."""
    if variant is not None:
        material_dirs[root, material] = variant
        return variant.parent
    if mesh.parent.name.lower() != "model":
        return
    directory = mesh.parent.parent / "Material"
    name = re.sub(r"\.\d{3,}$", "", material)
    if any((directory / (name + ext)).is_file() for ext in (".props.txt", ".mat")):
        material_dirs[root, material] = directory / name
        return directory


def material_asset(root, material, extension):
    filename = re.sub(r"\.\d{3,}$", "", material) + extension
    binding = material_dirs.get((root, material))
    if binding is None:
        return unique_asset(root, filename)
    # Never borrow a missing companion file from a different outfit.
    path = binding.with_name(binding.name + extension)
    return path if path.is_file() else None


def mesh_file(name, *, required=True):
    ref = mesh_refs.get(name)
    if ref:
        package, _, obj = ref.partition(".")
        path = CACHE / (package.lstrip("/") + ".gltf")
        if obj:
            path = path.with_name(obj + ".gltf")
        path = path if path.is_file() else None
    else:
        path = unique_asset(CACHE, name + ".gltf")
    if path is None and required:
        raise FileNotFoundError(f"缺少游戏网格：{ref or name}")
    return path


def selected_texture(cache, name, category):
    folder = cache / "Game/Character/Common/Material" / category / "Texture"
    path = folder / (name + ".tga")
    return path if path.is_file() else None


def umodel():
    configured = os.environ.get("BP_UMODEL") or shutil.which("umodel_64.exe")
    if configured:
        return configured
    return next(Path(ROOT.anchor).glob("BP*/umodel_win32/umodel_64.exe"), ROOT / "umodel_64.exe")

def pak_key(pak, settings=None):
    key = os.environ.get("BP_CHARACTER_KEY")
    if not key:
        settings = settings or Path(os.environ.get("APPDATA", "")) / "FModel/AppSettings.json"
        if settings.is_file():
            try:
                data = json.loads(settings.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                print("无法读取 FModel 配置，将使用其他密钥来源。", flush=True)
                data = {}
            directory = ntpath.normcase(ntpath.normpath(str(pak)))
            for path, entry in data.get("PerDirectory", {}).items():
                if ntpath.normcase(ntpath.normpath(path)) == directory:
                    key = (entry.get("AesKeys") or {}).get("mainKey")
                    break
    if not key and os.environ.pop("BP_DEPENDENCY_PROMPT", None) == "1":
        from getpass import getpass
        print("未找到此 Paks 目录的 FModel 密钥。加密游戏包请粘贴本机使用的 AES 密钥。"
              "已有完整缓存或游戏包未加密时可直接回车。", flush=True)
        try:
            key = getpass("AES key (hidden): ").strip()
        except (EOFError, OSError):
            print("无法从控制台读取密钥。可设置 BP_CHARACTER_KEY，或在 FModel 中配置此游戏目录。", flush=True)
    if not key:
        return None
    if not re.fullmatch(r"(?:0[xX])?[0-9a-fA-F]{64}", key):
        raise ValueError("Invalid BP_CHARACTER_KEY or FModel main key")
    return "0x" + key[-64:]


def iris_texture_stem(number):
    index = int(number)
    digits = 2 if index <= 20 else 3
    return f"cmn_C000_eye_{index:0{digits}d}"
