"""Package one already-exported character for local conversion in a VCC Avatars project."""
import argparse
import gzip
import hashlib
import io
import json
import tarfile
import uuid
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

ROOT = "Assets/BPCharacterStudio/Character1Preview"
HERE = Path(__file__).resolve().parent
DAYLIGHT_ASSETS = ("BPNativeOutline.shader", "BPGlasses.shader", "BPSurface.cginc",
                   "BPDaylight.lilcontainer", "lilCustomShaderDatas.lilblock")
STUDIO_NOTICES = {"LICENSE.txt": HERE.parent / "LICENSE", "NOTICE.txt": HERE.parent / "NOTICE.txt"}
LILTOON_FILES = {"lilToon-2.4.1.bytes": HERE / "jp.lilxyzw.liltoon-2.4.1.zip",
                 "lilToon-NOTICE.txt": HERE / "lilToon-NOTICE.txt"}
VERSION = "0.1.1-preview.27"

# The old character preview runs Blender from a standalone Unity scratch folder.
# Keep the converter self-contained for prepared pose and garment recipes.
CONVERTER_SUPPORT = (
    "bp_actions/__init__", "bp_actions/game_motion", "bp_actions/hand_contact",
    "bp_assets/__init__", "bp_assets/gltf_arrays", "bp_assets/pak_mods",
    "bp_assets/part_presets", "bp_assets/paths", "bp_assets/player_parts",
    "bp_character/__init__", "bp_character/assemble", "bp_character/body_shape",
    "bp_character/ear_post", "bp_character/face_shape",
    "bp_garments/__init__", "bp_garments/garment_motion",
    "bp_lighting/__init__", "bp_lighting/blender_nodes", "bp_lighting/daylight",
    "bp_lighting/materials", "bp_lighting/preview", "bp_lighting/toon_lighting",
)


def package(model, target, face_poses=None, garment_chains=None, emotes=None, commands=None):
    files = {
        "Editor/Character1.bytes": model,
        "Editor/ChainConverter.txt": HERE / "garment_chains.py",
        "Editor/BPGarmentChains.cs": HERE / "Editor/BPGarmentChains.cs",
        "Editor/BPMouthPlayback.cs": HERE / "Editor/BPMouthPlayback.cs",
        "Editor/BPFaceNormals.cs": HERE / "Editor/BPFaceNormals.cs",
        "Editor/BPFaceMenu.cs": HERE / "Editor/BPFaceMenu.cs",
        "Editor/FaceConverter.txt": HERE / "face_poses.py",
        "Editor/NativeSkin.txt": HERE / "native_face.py",
        "Editor/EmoteConverter.txt": HERE / "emotes.py",
        "Editor/BPCommandLibrary.cs": HERE / "Editor/BPCommandLibrary.cs",
        "Editor/BPGameEmotes.cs": HERE / "Editor/BPGameEmotes.cs",
        "Editor/BPStances.cs": HERE / "Editor/BPStances.cs",
        "Editor/BPGroundMotion.cs": HERE / "Editor/BPGroundMotion.cs",
        "Editor/SurfaceInk.txt": HERE / "surface_ink.py",
        "Editor/ClothConverter.txt": HERE / "cloth_export.py",
        "Editor/BPGarmentPhysics.cs": HERE / "Editor/BPGarmentPhysics.cs",
        "Editor/BPWinterHem.cs": HERE / "Editor/BPWinterHem.cs",
        "Editor/Converter.txt": HERE / "export.py",
        **{f"Editor/Support/{name}.txt": HERE.parent / f"{name}.py" for name in CONVERTER_SUPPORT},
        **{f"Editor/{name}.txt": HERE / f"{name}.py"
           for name in ("rig_export", "atlas_mesh", "atlas_bake")},
        "Editor/BPCharacterOneTryOn.cs": HERE / "Editor/BPCharacterOneTryOn.cs",
        "Editor/BPHandPoseCheck.cs": HERE / "Editor/BPHandPoseCheck.cs",
        "Editor/BPAvatarBuilder.cs": HERE / "Editor/BPAvatarBuilder.cs",
        "Editor/BPExportPicker.cs": HERE / "Editor/BPExportPicker.cs",
        "Editor/BPOutlineWindow.cs": HERE / "Editor/BPOutlineWindow.cs",
        "Editor/BPStableGaze.cs": HERE / "Editor/BPStableGaze.cs",
        **{name: HERE / name for name in DAYLIGHT_ASSETS},
    }
    with model.open("rb") as stream:
        if stream.read(7) != b"BLENDER":
            raise ValueError("Expected an uncompressed Studio .blend")
    with model.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() == "772123515fcdfd7baa6226b98ef6e3625ae5438aeb8e461d3143333c53a78ddb":
            for name in ("WeddingGloveLit.png", "WeddingGloveShade.png"):
                files[name] = HERE / "legacy_role1" / name
    if face_poses:
        recipe = json.loads(face_poses.read_text(encoding="utf-8"))
        with model.open("rb") as stream:
            if recipe["modelDigest"] != hashlib.file_digest(stream, "sha256").hexdigest():
                raise ValueError("The facial poses belong to a different .blend")
        if not all(recipe["poses"].get(label, {}).get("deltas") for label in ("E_close_01", "M_open_01")):
            raise ValueError("The facial poses must include a blink and an open mouth")
        files["Editor/NativeFacePoses.json"] = face_poses
    if garment_chains:
        chains = json.loads(garment_chains.read_text(encoding="utf-8"))
        with model.open("rb") as stream:
            if chains["modelDigest"] != hashlib.file_digest(stream, "sha256").hexdigest():
                raise ValueError("The garment chains belong to a different .blend")
        files["Editor/NativeGarmentChains.json"] = garment_chains
    if emotes:
        motion = json.loads(emotes.read_text(encoding="utf-8"))
        with model.open("rb") as stream:
            if motion["modelDigest"] != hashlib.file_digest(stream,"sha256").hexdigest():
                raise ValueError("The emotes belong to a different .blend")
        files["Editor/NativeEmotes.json"] = emotes
    if commands:
        catalog = json.loads((commands / "Commands.json").read_text())
        with model.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if catalog["modelDigest"] != digest:
            raise ValueError("动作库与角色不匹配")
        files["Editor/Commands.json"] = commands / "Commands.json"
        mouth = HERE / "legacy_role1" / "MouthPlayback.json"
        if json.loads(mouth.read_text())["modelDigest"] == digest:
            files["Editor/MouthPlayback.json"] = mouth
        for fbx in sorted(commands.glob("Motion*.fbx")):
            files["Editor/" + fbx.stem + ".bytes"] = fbx
    write_package(files, target)


def write_package(files, target):
    write_assets({ROOT + "/" + path: source for path, source in files.items()}, target)


def write_assets(files, target):
    daylight = ROOT + "/BPDaylight.lilcontainer" in files
    if daylight or any(name.endswith((".cs", ".shader")) for name in files):
        # Keep the dependency inert to avoid GUID conflicts. Its notices are
        # readable in the Editor even if the user skips offline installation.
        editor = {**STUDIO_NOTICES, **LILTOON_FILES} if daylight else STUDIO_NOTICES
        files = {**files, **{ROOT + "/Editor/" + name: path for name, path in editor.items()}}
    folders = sorted({parent.as_posix() for path in files for parent in Path(path).parents
                      if parent.as_posix() not in (".", "Assets")})

    packed_at = int(time.time())

    def write(archive, path, data):
        info = tarfile.TarInfo(path)
        info.mtime = packed_at
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))

    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        # Unity 2022 unpacks the gzip member by filename before opening the tar.
        with temp.open("wb") as raw, gzip.GzipFile(filename="archtemp.tar", fileobj=raw, mode="wb", compresslevel=4, mtime=0) as gz:
            with tarfile.open(fileobj=gz, mode="w|", format=tarfile.USTAR_FORMAT) as archive:
                for path, source in [*((p, None) for p in folders), *files.items()]:
                    guid = uuid.uuid5(uuid.NAMESPACE_URL, "bp-character-studio/" + path).hex
                    folder = tarfile.TarInfo(guid)
                    folder.mtime = packed_at
                    folder.type = tarfile.DIRTYPE
                    folder.mode = 0o755
                    archive.addfile(folder)
                    meta = f"fileFormatVersion: 2\nguid: {guid}\n"
                    if source is None:
                        meta += "folderAsset: yes\nDefaultImporter:\n  externalObjects: {}\n"
                    else:
                        if path.endswith(".cs"):
                            meta += ("MonoImporter:\n  externalObjects: {}\n  serializedVersion: 2\n"
                                     "  defaultReferences: []\n  executionOrder: 0\n  icon: {instanceID: 0}\n")
                        elif path.lower().endswith((".png", ".tga", ".jpg", ".jpeg", ".tif", ".tiff")):
                            meta += ("TextureImporter:\n  serializedVersion: 12\n  mipmaps:\n    enableMipMap: 1\n"
                                     "    sRGBTexture: 1\n  streamingMipmaps: 1\n  streamingMipmapsPriority: 0\n  maxTextureSize: 2048\n  textureSettings:\n"
                                     "    filterMode: 2\n    aniso: 8\n  alphaUsage: 1\n  alphaIsTransparency: 0\n")
                        elif path.lower().endswith(".fbx"):
                            meta += "ModelImporter:\n  serializedVersion: 22200\n  externalObjects: {}\n"
                        else:
                            # Let Unity choose the importer for optional lilToon assets.
                            # Hard-coding a ScriptedImporter GUID would require lilToon on every PC.
                            importer = {".shader": "ShaderImporter", ".cginc": "ShaderIncludeImporter",
                                        ".lilcontainer": "DefaultImporter", ".lilblock": "DefaultImporter"}.get(
                                            Path(path).suffix, "TextScriptImporter")
                            meta += f"{importer}:\n  externalObjects: {{}}\n"
                        with source.open("rb") as stream:
                            entry = tarfile.TarInfo(guid + "/asset")
                            # Unity's incremental asset scan uses size and modification time.
                            entry.mtime = int(source.stat().st_mtime) or packed_at
                            entry.size = source.stat().st_size
                            archive.addfile(entry, stream)
                    write(archive, guid + "/asset.meta", meta.encode())
                    write(archive, guid + "/pathname", path.encode())
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("output", type=Path, nargs="?", default=Path(f"BP-Character1-PC-TryOn-{VERSION}.unitypackage"))
    parser.add_argument("--face-poses", type=Path)
    parser.add_argument("--garment-chains", type=Path)
    parser.add_argument("--emotes", type=Path)
    parser.add_argument("--commands", type=Path)
    args = parser.parse_args()
    package(args.model, args.output, args.face_poses, args.garment_chains, args.emotes, args.commands)
