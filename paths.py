import os
import shutil
from functools import lru_cache
import json
import re
import ntpath
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STUDIO_HOME = Path(os.environ.get("BP_STUDIO_HOME", ROOT))
PAK_DIR = Path(os.environ.get("BP_PAK_DIR", STUDIO_HOME.parent / "BLUEPROTOCOL/Content/Paks"))


def version_cache(base, pak):
    """Include patch/mod packages and the UE package footer (contains the index hash)."""
    import hashlib
    digest = hashlib.sha256()
    packages = sorted(pak.rglob("*.pak"), key=lambda p: p.as_posix())
    if not packages:
        return base  # Preserve explicitly configured offline caches.
    for package in packages:
        stat = package.stat()
        record = [package.relative_to(pak).as_posix(), stat.st_size, stat.st_mtime_ns]
        digest.update(json.dumps(record).encode("utf-8"))
        with package.open("rb") as stream:
            stream.seek(max(0, stat.st_size - 512))
            digest.update(stream.read(512))
    return base / "pak-versions" / digest.hexdigest()[:24]


CACHE = version_cache(Path(os.environ.get("BP_ASSET_CACHE", STUDIO_HOME / "character-cache")), PAK_DIR)

# Blender exports a roster sequentially. Reset these at each character boundary.
mesh_refs = {}
material_dirs = {}
quality_notes = set()


def warn(message):
    if message not in quality_notes:
        quality_notes.add(message)
        print(message, flush=True)


@lru_cache(maxsize=8)
def asset_index(root):
    files = {}
    for directory, subdirs, names in os.walk(root):
        if "pak-versions" in subdirs:
            subdirs.remove("pak-versions")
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


def bind_material(root, material, mesh):
    """Keep Blender's .001 suffix as the instance key, not as part of the UE name."""
    if mesh.parent.name.lower() != "model":
        return
    directory = mesh.parent.parent / "Material"
    name = re.sub(r"\.\d{3,}$", "", material)
    if any((directory / (name + ext)).is_file() for ext in (".props.txt", ".mat")):
        material_dirs[root, material] = directory
        return directory


def material_asset(root, material, extension):
    filename = re.sub(r"\.\d{3,}$", "", material) + extension
    directory = material_dirs.get((root, material))
    if directory is None:
        return unique_asset(root, filename)
    # Never borrow a missing companion file from a different outfit.
    path = directory / filename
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
