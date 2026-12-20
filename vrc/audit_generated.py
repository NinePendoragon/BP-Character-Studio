"""Inspect the serialized Unity PC avatar without opening the Editor."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import re


def guid(path):
    match = re.search(r"^guid: ([0-9a-f]{32})$", Path(str(path) + ".meta").read_text(encoding="utf-8-sig"), re.M)
    if not match:
        raise ValueError(f"Missing Unity GUID for {path}")
    return match[1]


def referenced_files(folder, stem, suffix, references):
    # GenerateUniqueAssetPath appends " 1", " 2", etc. after a failed build.
    # Never trust an older file just because it has the unsuffixed name.
    label = r"(?:[\w-]{1,20}__)?" if suffix == ".mat" else ""
    return [p for p in folder.glob(f"*{suffix}")
            if re.fullmatch(label + re.escape(stem) + r"(?: \d+)?", p.stem) and guid(p) in references]


def menu_commands(folder, root):
    assets = {guid(p): p for p in folder.glob("*.asset")}
    seen, pending, ids, missing = set(), [root], [], []
    while pending:
        key = pending.pop()
        if key in seen:
            continue
        seen.add(key)
        if key not in assets:
            missing.append(key)
            continue
        text = assets[key].read_text(encoding="utf-8-sig")
        pending.extend(re.findall(r"subMenu: \{fileID: 11400000, guid: (\w+)", text))
        ids.extend(int(x) for x in re.findall(r"parameter:\s+name: BPCommand\s+value: (\d+)\s", text))
    return ids, missing


def audit_commands(folder, prefab, controllers):
    source = folder / "Editor/Commands.json"
    if not source.is_file():
        return None
    catalog = json.loads(source.read_text(encoding="utf-8-sig"))
    root = re.search(r"expressionsMenu: \{fileID: 11400000, guid: (\w+)", prefab)
    ids, missing = menu_commands(folder, root[1] if root else "")
    commands, clips = catalog["commands"], catalog["clips"]
    expected = {c["id"] for c in commands}
    action = next((p for p in controllers if " Action" in p.stem), None)
    fx = next((p for p in controllers if " FX" in p.stem), None)
    transitions = set()
    if action:
        transitions.update(map(int, re.findall(r"m_ConditionMode: 6\s+m_ConditionEvent: BPCommand\s+"
                                                r"m_EventTreshold: (\d+)\s+- m_ConditionMode: 2\s+m_ConditionEvent: AFK",
                                                action.read_text(encoding="utf-8-sig"))))
    # Read only AnimatorState names. An embedded clip with the same name
    # can survive after its state is removed from the controller.
    states = set()
    if fx:
        with fx.open(encoding="utf-8-sig") as stream:
            state = False
            for line in stream:
                if line.startswith("--- !u!"):
                    state = line.startswith("--- !u!1102 ")
                elif state and line.startswith("  m_Name: "):
                    states.add(line[10:].strip())
                    state = False
    required = {f"{group}-{c['name']}" for c in clips if c["events"] for group in ("eye", "mouth", "brow")}
    ground = {c[k] for c in commands if c["group"] == "坐姿" or c.get("ground")
              for k in ("start", "main", "end") if c.get(k)}
    check = folder / "GroundPoseCheck.json"
    samples = json.loads(check.read_text(encoding="utf-8-sig"))["clips"] if check.exists() else []
    checked = {c["name"] for c in samples if c["samples"] > 0 and c["afterMm"] >= 0}
    return {"categories": dict(Counter(c["group"] for c in commands)), "clips": len(clips),
            "groundSamples": sum(c["samples"] for c in samples),
            "minimumGroundMm": min((c["afterMm"] for c in samples), default=None),
            "missingOrFailedGroundClips": sorted(ground - checked),
            "missingSubmenus": missing, "missingMenuCommands": sorted(expected - set(ids)),
            "unexpectedMenuCommands": sorted(set(ids) - expected),
            "duplicateMenuCommands": sorted(k for k, n in Counter(ids).items() if n > 1),
            "missingActionConditions": sorted(expected - transitions),
            "expectedFacialStates": len(required), "missingFacialStates": sorted(required - states)}


def assigned_shaders(folder, assignments):
    """Group materials referenced by the prefab, including retries with a numeric suffix."""
    sources = {}
    assets = next((p for p in folder.parents if p.name == "Assets"), None)
    if assets:
        for root in (assets, assets / "BPCharacterStudio/Character1Preview"):
            for name in ("BPDaylight.lilcontainer", "BPNativeOutline.shader", "BPGlasses.shader"):
                if (root / (name + ".meta")).is_file():
                    sources[guid(root / name)] = name
    result = {}
    for path in sorted(folder.glob("*.mat")):
        if guid(path) not in assignments:
            continue
        text = path.read_text(encoding="utf-8-sig")
        ref = re.search(r"^  m_Shader: \{[^}]*guid: (\w+)", text, re.M)
        shader = sources.get(ref[1], ref[1]) if ref else "missing"
        result.setdefault(shader, []).append(path.name)
    return result


def desktop_jump_tracking(controllers):
    """Follow each state's behaviour references, ignoring the SDK's own jump controls."""
    base = next((p for p in controllers if p.stem.startswith("BP Desktop Locomotion")), None)
    expected = {"Standing": 1, "Jump": 2, "Fall": 2, "Land": 2}  # Tracking, Animation
    heads = {}
    if base:
        text = base.read_text(encoding="utf-8-sig")
        blocks = re.split(r"^--- !u!(\d+) &(-?\d+)\s*$", text, flags=re.M)
        objects = list(zip(blocks[1::3], blocks[2::3], blocks[3::3]))
        controls = {key: int(m[1]) for kind, key, body in objects if kind == "114"
                    and (m := re.search(r"^  trackingHead: (\d+)", body, re.M))}
        for kind, _, body in objects:
            if kind != "1102":
                continue
            state = re.search(r"^  m_Name: BP Desktop (\w+)$", body, re.M)
            if state and state[1] in expected:
                refs = re.search(r"^  m_StateMachineBehaviours:\n((?:  - .*\n)+)", body, re.M)
                keys = re.findall(r"fileID: (-?\d+)", refs[1]) if refs else []
                heads[state[1]] = [controls[k] for k in keys if k in controls]
    return {"controller": base.name if base else None, "trackingHead": heads,
            "missingOrInvalid": [s for s, mode in expected.items() if heads.get(s) != [mode]]}


def outline_parameters(text, source):
    vectors = {"_Ink": source["color"][:3]}
    if source.get("distances"):
        vectors["_Distances"] = source["distances"]
        vectors["_Profile"] = source["widthSteps"] + [source["normalScale"], source["depthShift"]]
    for prop, expected in vectors.items():
        row = re.search(r"- " + prop + r": \{([^}]+)\}", text)
        if not row:
            return False
        values = [float(pair.split(":")[1]) for pair in row[1].split(",")]
        if len(values) < len(expected) or any(not math.isclose(x, y, rel_tol=1e-5, abs_tol=1e-8)
                                             for x, y in zip(values, expected)):
            return False
    return True


def hand_reference(imported, emotes, samples):
    # Use the same proximal-intermediate-distal angle as BPGameEmotes.
    # Joint positions are parent-local, so rotate the second segment into
    # the first segment's space before comparing the two directions.
    joints = {}
    for name, pos, rot in re.findall(r"    - name: (\w+)\s+parentName: [^\n]+\s+"
                                     r"position: \{([^}]+)\}\s+rotation: \{([^}]+)\}", imported):
        joints[name] = [[float(pair.split(":")[1]) for pair in text.split(",")] for text in (pos, rot)]
    fingers = [s + f for s in ("Left", "Right") for f in ("Thumb", "Index", "Middle", "Ring", "Little")]
    angles = {}
    for finger in fingers:
        middle = joints.get(finger + "Intermediate")
        tip = joints.get(finger + "Distal")
        if not middle or not tip:
            continue
        a, (x, y, z, w) = middle
        u, v, t = tip[0]
        dx, dy, dz = 2*(y*t-z*v), 2*(z*u-x*t), 2*(x*v-y*u)
        b = (u+w*dx+y*dz-z*dy, v+w*dy+z*dx-x*dz, t+w*dz+x*dy-y*dx)
        length = math.hypot(*a) * math.hypot(*b)
        if length:
            cosine = sum(p*q for p, q in zip(a, b)) / length
            angles[finger] = math.degrees(math.acos(max(-1, min(1, cosine))))
    result = {"referenceBendDegrees": angles, "fingerWarnings": [], "invalidPalmSamples": []}
    for take in emotes:
        if take.get("state") == "stand_clap_loop" and len(angles) == 10:
            frame = take.get("referenceFingerBendDegrees") or []
            if len(frame) >= 10:
                result["firstClapMaxDifferenceDegrees"] = max(abs(angles[f]-v) for f, v in zip(fingers, frame))
    for take in samples:
        if take.get("state") == "stand_clap_loop" and not any(take.get("palmVertexGapMm") or []):
            result["invalidPalmSamples"].append(take["clip"])
        for finger, error in zip(fingers, take.get("maxFingerBendErrorDegrees") or []):
            if error > 25:
                result["fingerWarnings"].append({"clip": take["clip"], "finger": finger, "degrees": error})
    return result


def audit(folder, cache=None):
    manifest = folder / "StudioExport.json"
    info = json.loads(manifest.read_text(encoding="utf-8-sig")) if manifest.is_file() else {}
    name = info.get("name")
    named = info.get("displayName") and isinstance(name, str) and re.fullmatch(r"[\w-]{1,72}", name)
    scene_file = f"TryOn-{name}.unity" if named else "TryOn.unity"
    scene = (folder / scene_file).read_text(encoding="utf-8-sig")
    links = set(re.findall(r"m_SourcePrefab: \{fileID: 100100000, guid: (\w+)", scene))
    prefabs = referenced_files(folder, "BP-" + name if named else "BP Character 1", ".prefab", links)
    if len(prefabs) != 1:
        raise ValueError(f"Expected one BP avatar prefab referenced by {scene_file}, got {prefabs}")
    prefab = prefabs[0].read_text(encoding="utf-8-sig")
    controller_guids = set(re.findall(r"animatorController: \{fileID: 9100000, guid: (\w+)", prefab))
    controllers = sorted(p for p in folder.glob("*.controller") if guid(p) in controller_guids)
    imported = (folder / "Avatar.fbx.meta").read_text(encoding="utf-8-sig")
    assignments = set(re.findall(r"propertyPath: m_Materials\.Array\.data\[\d+\]\s+value:[^\n]*\n"
                                 r"\s+objectReference: \{fileID: 2100000, guid: ([a-f0-9]{32})", prefab))
    fingers = set(re.findall(r"^\s*humanName: ((?:Left|Right) (?:Thumb|Index|Middle|Ring|Little) "
                             r"(?:Proximal|Intermediate|Distal))\s*$", imported, re.M))
    report = {"directory": folder.name, "prefab": prefabs[0].name, "mappedFingerJoints": len(fingers),
              "materials": {}, "assignedShaders": assigned_shaders(folder, assignments),
              "controllers": [p.name for p in controllers],
              "commands": audit_commands(folder, prefab, controllers)}
    view = re.search(r"^  ViewPosition: \{([^}]+)\}", prefab, re.M)
    report["viewPosition"] = [float(pair.split(":")[1]) for pair in view[1].split(",")] if view else None
    originals = {}
    if cache:
        for p in cache.rglob("*.tga"):
            originals.setdefault(p.stat().st_size, []).append(p)
    matched = {}
    for manifest_name in ("Hair", "Eyes", "Outline", "SurfaceInk", "BrowInk", "AccessorySurfaces"):
        file = folder / (manifest_name + ".json")
        if not file.exists():
            report["materials"][manifest_name] = {"manifestPresent": False}
            continue
        manifest = json.loads(file.read_text(encoding="utf-8-sig"))
        entries = []
        sources = ([{"slot": "BP Face Ink", "browDI": manifest["di"]}]
                   if manifest_name == "BrowInk" else manifest["materials"])
        for source in sources:
            active = referenced_files(folder, source["slot"], ".mat", assignments)
            entry = {"slot": source["slot"], "assignedInPrefab": len(active) == 1,
                     "materialFiles": [p.name for p in active]}
            text = active[0].read_text(encoding="utf-8-sig") if len(active) == 1 else ""
            if manifest_name == "Outline":
                entry["parametersMatch"] = outline_parameters(text, source)
            if "atlasOpaque" in source:
                flag = re.search(r"- _AtlasOpaque: (\S+)", text)
                entry["atlasOpaque"] = bool(flag and float(flag[1]) > .5)
                entry["atlasOpacityMatches"] = bool(text) and entry["atlasOpaque"] == source["atlasOpaque"]
            if manifest_name != "Outline" and "lensTint" not in source and (folder / "AvatarShadow.png").exists():
                # Legacy wedding previews use separate glove palettes on native UVs.
                if re.search(r"- _NativeCostumeUV: 1$", text, re.M):
                    source = dict(source, main="../WeddingGloveLit.png", shadow="../WeddingGloveShade.png")
                else:
                    source = dict(source, main="Avatar.png", shadow="AvatarShadow.png")
                entry["paletteEnabled"] = bool(re.search(r"- _UseShadowPalette: 1$", text, re.M))
            for field, prop in {"di": "_HairDI", "hi": "_HairHI", "iris": "_IrisDiffuse",
                                "lash": "_LashCoverage", "spec": "_IrisSpec", "lensMask": "_LensTexture",
                                "accessoryMask": "_AccessoryMask", "accessoryMatCap": "_AccessoryMatCap",
                                "main": "_MainTex", "shadow": "_ShadowTex", "browDI": "_BrowDI",
                                "earDI": "_EarInkDI", "bodyDI": "_BodyInkDI"}.items():
                if not source.get(field):
                    continue
                texture = folder / source[field]
                expected = guid(texture) if texture.is_file() and Path(str(texture) + ".meta").is_file() else None
                match = re.search(r"- " + prop + r":\s+m_Texture: \{[^}]*guid: ([0-9a-f]{32})", text)
                entry[field] = {"file": texture.name, "connected": bool(match and match[1] == expected)}
                if cache and expected and texture.suffix.lower() == ".tga":
                    if texture not in matched:
                        digest = hashlib.sha256(texture.read_bytes()).digest()
                        matched[texture] = sorted({p.name for p in originals.get(texture.stat().st_size, [])
                                                   if hashlib.sha256(p.read_bytes()).digest() == digest})
                    entry[field]["matchingSourceFiles"] = matched[texture]
            entries.append(entry)
        report["materials"][manifest_name] = {"manifestPresent": True, "entries": entries}
        if "faceCount" in manifest:
            report["materials"][manifest_name]["exportedFaces"] = manifest["faceCount"]
    for field in ("enableEyeLook", "customExpressions", "customizeAnimationLayers", "lipSync"):
        match = re.search(r"^  " + field + r": (\d+)\s*$", prefab, re.M)
        report[field] = int(match[1]) if match else None
    def renderer_id(field):
        match = re.search(r"^\s*" + field + r": \{fileID: (-?\d+)", prefab, re.M)
        return int(match[1]) if match else 0

    mouth = re.search(r"^  MouthOpenBlendShapeName: ([^\n]*)", prefab, re.M)
    blink = re.search(r"^    eyelidsBlendshapes: *([0-9a-fA-F]{24}) *$", prefab, re.M)
    face_manifest = folder / "FaceShapes.json"
    report["faceShapes"] = {
        "exported": json.loads(face_manifest.read_text(encoding="utf-8-sig"))["shapes"] if face_manifest.exists() else [],
        "mouthRenderer": renderer_id("VisemeSkinnedMesh"),
        "mouthShape": mouth[1].strip() if mouth else None,
        "eyelidRenderer": renderer_id("eyelidsSkinnedMesh"),
        "eyelidIndices": [int.from_bytes(bytes.fromhex(blink[1][i:i+8]), "little", signed=True)
                          for i in (0, 8, 16)] if blink else [],
    }
    menu_check = folder / "FaceMenuCheck.json"
    report["faceMenu"] = {
        "unitySamples": json.loads(menu_check.read_text(encoding="utf-8-sig")) if menu_check.is_file() else None,
        "referencedAssets": [f.name for pattern in ("BP * FX*.controller", "BP Face Parameters*.asset", "角色菜单*.asset")
                             for f in folder.glob(pattern) if guid(f) in prefab],
    }
    root = re.search(r"^    - name: BP Skeleton\n(?:(?!^    - name:)[\s\S])*?^      scale: \{([^}]+)\}", imported, re.M)
    report["skeletonScale"] = [float(pair.split(":")[1]) for pair in root[1].split(",")] if root else None
    hand_path = folder / "HandPoseCheck.json"
    report["sdkHandCheck"] = json.loads(hand_path.read_text(encoding="utf-8-sig")) if hand_path.is_file() else None
    garment_check = folder / "GarmentCheck.json"
    report["cloth"] = {
        "componentsInPrefab": len(re.findall(r"^--- !u!183 ", prefab, re.M)),
        "bindingCheck": json.loads(garment_check.read_text(encoding="utf-8-sig")) if garment_check.is_file() else None,
    }
    chain_check = folder / "GarmentChainCheck.json"
    manifests = folder / "GarmentChains.json"
    components = re.split(r"^--- !u!\d+ [^\n]*$", prefab, flags=re.M)
    report["secondaryBones"] = {
        "exported": [row["bones"] for row in json.loads(manifests.read_text(encoding="utf-8-sig"))["chains"]]
                    if manifests.is_file() else [],
        "physBonesInPrefab": sum("  endpointPosition:" in c and "  rootTransform:" in c and
                                  "  pull:" in c and "  immobile:" in c for c in components),
        "bindingCheck": json.loads(chain_check.read_text(encoding="utf-8-sig")) if chain_check.is_file() else None,
    }
    emote_check = folder / "EmoteCheck.json"
    emote_data = folder / "Emotes.json"
    emotes = json.loads(emote_data.read_text(encoding="utf-8-sig"))["clips"] if emote_data.is_file() else []
    samples = json.loads(emote_check.read_text(encoding="utf-8-sig")) if emote_check.is_file() else None
    report["gameEmotes"] = {
        "takes": [clip["take"] for clip in emotes],
        "unityMeasurements": samples,
        "hands": hand_reference(imported, emotes, samples["clips"] if samples else []),
        "referencedActionControllers": [f.name for f in controllers if " Action" in f.stem],
    }
    if {"Jump", "Fall", "LandingToWait"} <= {clip.get("jump") for clip in emotes}:
        report["gameEmotes"]["desktopJump"] = desktop_jump_tracking(controllers)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("generated", type=Path)
    parser.add_argument("--cache", type=Path, help="Compare original texture bytes in this game cache")
    args = parser.parse_args()
    print(json.dumps(audit(args.generated, args.cache), indent=2, ensure_ascii=False))
