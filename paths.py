import os
import shutil
import json
import re
import ntpath
from pathlib import Path

ROOT = Path(__file__).resolve().parent
shared = ROOT.parent / "bp-character" / "character-cache"
CACHE = Path(os.environ.get("BP_ASSET_CACHE", shared if shared.is_dir() else ROOT / "character-cache"))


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
