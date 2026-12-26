"""Discover cooked game clips and load their skeleton translation policies."""
import configparser
import os
from pathlib import Path
import re
import struct

from bp_actions.stance import idle_sources
from bp_actions.game_motion import translation_modes
from bp_assets.paths import run_umodel
from vrc.emotes import gait_sources, jump_sources

ASSET_ERRORS = (OSError, ValueError, KeyError, IndexError, struct.error, configparser.Error)


def game_packages(folder, family, face_type, run, report):
    sex = "Female" if family == "F" else "Male"
    patterns = [f"AS_AN_Creation_Face*_{sex}*", "AS_C*_EMO_*", f"AS_{family}*_EMO_*", f"AS_CH_{family}000_fai_*",
                "SM_Em*", "SM_Qem*", "BS_EMO_*", "BS_FEMO_*", "AST_C000_HoldHand"]
    gaits = set(gait_sources(family).values())
    if family == "M":
        gaits.update(n.replace("AS_C000_", "AS_M000_") for n in gait_sources(family).values())
    gaits.update(jump_sources(family).values())
    gaits.update(idle_sources(family))
    patterns.extend(sorted(gaits))
    if face_type:
        patterns.append(f"AS_CH_{face_type}_fac_*")
    code = run("-save", folder, patterns)
    if code:
        report["skipped"]["游戏动作索引"] = f"UModel 搜索退出码 {code}"
    # Blend spaces and command states can reference player clips outside the
    # EMO naming convention. Follow their cooked package imports as well.
    from bp_assets.part_presets import names_from_header
    from bp_character.body_shape import import_name
    refs = set()
    for path in folder.rglob("*.uasset"):
        if path.parent.name.lower() != "emote" or "StateMachine" not in path.parts:
            continue
        try:
            header = path.read_bytes()
            names = names_from_header(header)
            length, = struct.unpack_from("<i", header, 28)
            summary = 36 + abs(length) * (2 if length < 0 else 1)
            count, = struct.unpack_from("<i", header, summary+24)
            for i in range(count):
                ref = import_name(header, names, -i-1)
                if re.fullmatch(rf"/Game/Animations/Player/(?:C000|{family}000)/AS_\w+", ref):
                    refs.add(ref)
        except ASSET_ERRORS as exc:
            report["skipped"][path.stem] = str(exc)
    existing = {path.stem for path in folder.rglob("*.uasset")}
    missing = sorted(ref for ref in refs if Path(ref).name not in existing)
    for start in range(0, len(missing), 32):
        run("-save", folder, missing[start:start+32])
    assets = {}
    for path in folder.rglob("*.uasset"):
        parts = path.relative_to(folder).parts
        if "Game" not in parts:
            continue
        package = "/" + "/".join(parts[parts.index("Game"):])[:-7]
        body = re.fullmatch(rf"/Game/Animations/Player/(?:C000|{family}000)/AS_(?:C|{family})\d{{3}}_\w+_EMO_\w+", package, re.I)
        face = re.fullmatch(rf"/Game/Facial/(?:{family}000|{face_type})/AS_CH_(?:{family}000_fai|{face_type}_fac)_\d+", package, re.I)
        preview = re.fullmatch(rf"/Game/Character/Common/Skeleton/AS_AN_Creation_Face\w+_{sex}", package)
        if body or face or preview or package in refs or path.stem in gaits:
            assets[path.stem] = (package, bool(face), path)
    for ref in refs:
        if Path(ref).name not in assets:
            report["skipped"][ref] = "没有提取到指令引用的动画包"
    return assets


def motion_tools(exe, cache, pak, report):
    def run(mode, destination, packages_to_open):
        args = [str(exe), mode, "-game=ue4.27", "-path="+str(pak), "-out="+str(destination)]
        if mode == "-export":
            args.append("-psk")
        key = os.getenv("BP_CHARACTER_KEY")
        if key:
            args.append("-aes="+key)
        args += ["-pkg="+p for p in packages_to_open[1:]]
        return run_umodel(args + packages_to_open[:1], destination)

    from functools import lru_cache
    from bp_assets.part_presets import extract

    @lru_cache(maxsize=None)
    def skeletons(name):
        folder = cache / "motion-skeletons"
        folder.mkdir(exist_ok=True)
        try:
            path = extract([name], folder, exe, pak).get(name)
            if path:
                return path, translation_modes(path)
        except ASSET_ERRORS as exc:
            report["skipped"][name] = f"骨架位移重定向：{exc}"
        report["skipped"].setdefault(name, "缺少骨架位移规则，沿用动画位移")
        return None, {}

    return run, skeletons
