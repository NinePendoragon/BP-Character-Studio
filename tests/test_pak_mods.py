"""Offline MOD tests. Fixtures contain no game data."""
import hashlib
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

import paths
from pak_mods import ModSet, package_names
from studio_portrait import portrait_path


def string(value):
    payload = value.encode() + b"\0"
    return struct.pack("<i", len(payload)) + payload


def section(blob, offset=0):
    return struct.pack("<qq20s", offset, len(blob), hashlib.sha1(blob).digest())


def make_index(file, *entries, version=3, compressed=False):
    file.parent.mkdir(parents=True, exist_ok=True)
    header = string("../../../BLUEPROTOCOL/Content/") + struct.pack("<I", len(entries))
    if version == 11:
        directory = struct.pack("<I", 1) + string("Character/") + struct.pack("<I", len(entries))
        directory += b"".join(string(name) + bytes(4) for name in entries)
        index = header + struct.pack("<QII", 0, 0, 1) + section(directory)
        prefix = directory
    else:
        index = header
        for name in entries:
            index += string(name) + struct.pack("<qqqI20s", 0, 0, 0, int(compressed), bytes(20))
            if compressed:
                index += struct.pack("<iqq", 1, 0, 8)
            index += bytes(5)
        prefix = b""
    footer = struct.pack("<II", 0x5a6f12e1, version) + section(index, len(prefix))
    file.write_bytes(prefix + index + (b"\0" if version >= 4 else b"") + footer)
    return file


class PakModTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pak = Path(temp.name) / "Paks"
        self.mods = self.pak / "~mods"
        self.cache = self.pak.parent / "cache"
        self.base = make_index(self.pak/"game.pak", "Character/Hair.uasset")

    def test_mounted_content_and_directory_indices(self):
        for version in (3, 8, 11):
            with self.subTest(version=version):
                stem = ("Character/" if version != 11 else "") + "Face/Eye"
                mod = make_index(self.mods/"one.pak", stem+".uasset", stem+".uexp",
                                 version=version, compressed=True)
                self.assertEqual(package_names(mod), ["Game/Character/Face/Eye"])

    def test_exact_replacement_scope_and_priority(self):
        for name in ("衣服_10_P.pak", "sub/a_2_P.PAK", "B.pak", "a.pak"):
            make_index(self.mods/name, "Character/Hair.uasset", "Character/Hair.ubulk")
        make_index(self.mods/"skip.pak.bak", "Character/Hair.uasset")
        make_index(self.mods/"menu.pak", "UI/menu.uasset")
        make_index(self.pak/"patch_99_P.pak", "Character/Hair.uasset")
        mods = ModSet(self.pak)
        order = ["a.pak", "B.pak", "sub/a_2_P.PAK", "衣服_10_P.pak"]
        self.assertEqual(list(mods.files), order)
        self.assertEqual(len(mods.detected), 5)
        report = mods.report(["Game/Other/Hair.gltf", "/game/Character/Hair.tga"])
        self.assertEqual(report["matched"], {"game/Character/Hair": order[-1]})
        self.assertEqual(report["conflicts"], {"game/character/hair": order})

    def test_content_digest_and_removal(self):
        original = paths.version_cache(self.cache, self.pak)
        mod = make_index(self.mods/"texture.pak", "Character/Body.ubulk")
        mod.write_bytes(bytes(1024) + mod.read_bytes())
        old = paths.version_cache(self.cache, self.pak)
        stamp = mod.stat().st_mtime_ns
        with mod.open("r+b") as stream:
            stream.write(b"x")
        os.utime(mod, ns=(stamp, stamp))
        self.assertNotEqual(old, paths.version_cache(self.cache, self.pak))
        mod.unlink()
        self.assertEqual(original, paths.version_cache(self.cache, self.pak))

    def test_unreadable_index_and_mid_export_change(self):
        mod = make_index(self.mods/"broken.pak", "Character/Body.uasset")
        mod.write_bytes(b"bad")
        mods = ModSet(self.pak)
        self.assertEqual(mods.unindexed, ["broken.pak"])
        mod.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "broken.pak"):
            mods.view(["umodel"])
        self.assertIsNone(mods._temp)

    def test_check_before_writing_and_reuse_for_all_export_modes(self):
        first = make_index(self.mods/"a.pak", "Character/Hair.ubulk")
        mods = ModSet(self.pak)
        self.addCleanup(mods.close)
        output = b"Pak root/base/game.pak: 9 files\nPak root/bpmod000000.pak: 1 file\n"
        for bad in (b"", output.splitlines()[0], b"\n".join(reversed(output.splitlines()))):
            with self.assertRaises(ValueError):
                mods._check_order(bad)
        with patch.object(paths, "MODS", mods), patch("subprocess.run", return_value=SimpleNamespace(
                stdout=output, returncode=0)) as call:
            for flag in ("-export", "-save"):
                paths.run_umodel(["umodel", flag, "-path="+str(self.pak), "Hair"], self.cache)
                view = Path(mods._temp.name)
                self.assertIn("-path="+str(view), call.call_args.args[0])
                self.assertEqual((view/"bpmod000000.pak").read_bytes(), first.read_bytes())
                self.assertTrue((view/"base"/"game.pak").samefile(self.base))
            self.assertEqual(call.call_count, 3)
        mods.close()
        self.assertFalse(view.exists())
        self.assertTrue(first.is_file() and self.base.is_file())

    def test_disabled_uses_base_cache_and_skips_mod_index(self):
        original = paths.version_cache(self.cache, self.pak)
        mod = make_index(self.mods/"sub/replace.pak", "Character/Hair.uasset")
        self.assertNotEqual(original, paths.version_cache(self.cache, self.pak))
        with patch("pak_mods.package_names", side_effect=AssertionError("read disabled mod")):
            disabled = ModSet(self.pak, enabled=False)
            self.assertEqual(disabled.files, {})
            self.assertEqual(disabled.report(["Game/Character/Hair.gltf"])["matched"], {})
            self.assertEqual(original, paths.version_cache(self.cache, self.pak, mods=disabled))
            mod.write_bytes(b"changed")
            self.assertEqual(original, paths.version_cache(self.cache, self.pak, mods=disabled))
        with patch.dict(os.environ, BP_USE_MODS="0", BP_PREVIEW_MOD_SUFFIX="-0123456789abcdef"):
            self.assertEqual(portrait_path(self.cache, "a"*64, 2).name, "a"*64+"-2.png")

    def test_disabled_checks_base_priority_before_export(self):
        make_index(self.mods/"a.pak", "Character/Hair.uasset")
        disabled = ModSet(self.pak, enabled=False)
        a = b"Pak root/game.pak: 9 files\n"
        b = b"Pak root\\~Mods\\a.pak: 1 file\n"
        result = SimpleNamespace(stdout=a+b, returncode=0)
        args = ["umodel", "-export", "-path="+str(self.pak), "Hair"]
        with patch.object(paths, "MODS", disabled), patch("subprocess.run", return_value=result) as call:
            with self.assertRaises(ValueError):
                paths.run_umodel(args, self.cache)
            self.assertEqual(call.call_count, 1)
            result.stdout = b+a
            for _ in range(2):
                paths.run_umodel(args, self.cache)
                self.assertEqual(call.call_args.args[0], args)
            self.assertEqual(call.call_count, 4)
            self.assertIsNone(disabled._temp)

    def test_isolated_preview(self):
        with patch.dict(os.environ, BP_PREVIEW_MOD_SUFFIX="-0123456789abcdef"):
            target = portrait_path(self.cache, "a"*64, 1)
            self.assertTrue(target.name.endswith("-1-0123456789abcdef.png"))
        with patch.dict(os.environ, BP_PREVIEW_MOD_SUFFIX="/../"):
            with self.assertRaises(ValueError):
                portrait_path(self.cache, "a"*64, 1)


class ModMeshTests(unittest.TestCase):
    def fixture(self, tmp, *, last=1, index=0):
        # Slot order, object-import order and glTF indices intentionally differ.
        asset = Path(tmp) / "SK_Test.uasset"
        asset.write_bytes(b"fixture")
        asset.with_suffix(".uexp").write_bytes(b"")
        data = struct.pack("<iiiH28xI", 0, 0, 0, 1, 2)
        data += struct.pack("<i36xi36x", -2, -1)
        data += struct.pack("<IHHII", 2, 1, 1, 0, 10)
        data += struct.pack("<HHII", 1, 0, 30, last)
        model = dict(meshes=[dict(primitives=[dict(material=1, indices=0), dict(material=index, indices=1)])],
                     materials=[dict(name="dummy_material_0"), dict(name="dummy_material_1")],
                     accessors=[dict(count=30), dict(count=3)])
        return asset, data, model

    def resolve(self, asset, data, model, path="/Game/Shared/M_Flower"):
        from pak_mods import skeletal_materials
        refs = {-1: ("/Game/Hair/M_Hair", "M_Hair"), -2: (path, "M_Flower")}
        with patch("part_presets.names_from_header", return_value=["None"]), \
             patch("garment_asset.package_exports", return_value={1: ("SkeletalMesh", asset.stem, data)}), \
             patch("garment_asset.override_reference", side_effect=lambda h, n, r: refs[r]):
            return skeletal_materials(asset, model)

    def test_recover_external_slot_by_render_section(self):
        with tempfile.TemporaryDirectory() as tmp:
            asset, data, model = self.fixture(tmp)
            self.assertEqual(self.resolve(asset, data, model), {0:"/Game/Shared/M_Flower", 1:"/Game/Hair/M_Hair"})
            model["materials"][1]["name"] = "Existing"
            self.assertEqual(self.resolve(asset, data, model), {0:"/Game/Shared/M_Flower"})

    def test_reject_unverified_slots_and_unsafe_reference(self):
        with tempfile.TemporaryDirectory() as tmp:
            for options in (dict(last=7), dict(index=1)):
                with self.assertRaises(ValueError):
                    self.resolve(*self.fixture(tmp, **options))
            with self.assertRaises(ValueError):
                self.resolve(*self.fixture(tmp), path="/Game/../M_Flower")
