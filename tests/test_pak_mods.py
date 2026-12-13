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


class ModMaterialTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name)
        self.mods = ModSet(self.cache / "Paks")
        self.ref = "/Game/Character/Enpc/Test/Material/material_9"
        self.target = self.cache / self.ref[1:]
        self.target.parent.mkdir(parents=True)
        self.asset = self.cache / "SK_Test.gltf"
        self.model = {"materials": [{"name": "dummy_material_0"}]}
        self.calls = []
        self.notes = []
        self.addCleanup(paths.asset_index.cache_clear)

    def bind(self, export=None, hidden=None):
        import character
        with patch.object(character, "CACHE", self.cache), patch.object(character, "MODS", self.mods), \
             patch.object(character, "warn", self.notes.append):
            return character.bind_mod_slots(self.asset, self.model, {0:self.ref}, export or self.calls.append, hidden)

    def test_mod_mat_only_cold_and_warm(self):
        from materials import textures
        def export(ref):
            self.calls.append(ref)
            self.target.with_suffix(".mat").write_text("Diffuse=Weave\n")
            (self.cache / "Weave.tga").write_bytes(b"texture")
            paths.asset_index.cache_clear()
        self.assertEqual(self.bind(export), {"material_9":self.target})
        self.assertEqual(self.bind(), {"material_9":self.target})
        self.assertEqual(self.calls, [self.ref])
        self.assertEqual(self.model["materials"][0]["name"], "material_9")
        with patch.dict(paths.material_dirs, {(self.cache,"material_9"):self.target}), \
             patch("materials.CACHE", self.cache):
            self.assertEqual(textures("material_9"), {"Base Color":self.cache/"Weave.tga"})
        self.assertIn("Weave.tga", self.notes[0])

    def test_missing_material_distinguishes_index_absence_from_export_failure(self):
        (self.cache / "material_9.props.txt").write_text("unrelated")
        self.assertFalse(self.bind())
        self.assertIn("无此路径", self.notes[-1])
        self.mods.unindexed.append("unknown.pak")
        self.assertFalse(self.bind())
        self.assertIn("不可读", self.notes[-1])
        self.mods.owners[self.ref[1:].lower()] = "test.pak"
        self.assertFalse(self.bind())
        self.assertIn("test.pak", self.notes[-1])
        self.assertEqual(self.model["materials"][0]["name"], "dummy_material_0")

    def test_no_guess_for_missing_or_duplicate_texture(self):
        self.target.with_suffix(".mat").write_text("Diffuse=Weave\n")
        self.assertFalse(self.bind())
        for folder in (self.cache, self.target.parent):
            (folder/"Weave.tga").write_bytes(b"texture")
        paths.asset_index.cache_clear()
        self.assertFalse(self.bind())
        self.assertIn("重名", self.notes[-1])
        self.assertEqual(self.model["materials"][0]["name"], "dummy_material_0")

    def npc_fixture(self):
        import numpy as np
        self.asset.with_suffix(".bin").write_bytes(struct.pack("<9f3H", 0,0,0, 1,0,0, 0,1,0, 0,1,2))
        self.model.update(
            meshes=[dict(primitives=[dict(material=1), dict(material=0, indices=1, attributes={"POSITION":0})])],
            buffers=[dict(uri="SK_Test.bin")],
            bufferViews=[{},dict(byteOffset=36)],
            accessors=[dict(bufferView=0, count=3, componentType=5126, type="VEC3"),
                       dict(bufferView=1, count=3, componentType=5123, type="SCALAR")])
        self.model["materials"].append(dict(name="M_Cape"))
        return SimpleNamespace(xyz=np.array([[0.,0.,0.], [1.,0.,0.], [0.,0.,1.]]), triangles=np.array([[0,1,2]]))

    def test_npc_cloth_requires_matching_vertices_and_faces(self):
        cloth = self.npc_fixture()
        package = "/Game/Character/Enpc/Test/Model/SK_CH_Test_body"
        with patch("part_presets.extract", return_value={package:"body"}) as extract, \
             patch("garment_asset.read_clothing", return_value=[cloth]):
            hidden = set()
            self.bind(hidden=hidden)
            self.assertEqual(extract.call_args.args[0], [package])
            self.assertEqual(hidden, {1})
            self.assertFalse(self.notes)
            cloth.xyz[0,0] += .002
            hidden.clear()
            self.bind(hidden=hidden)
            self.assertFalse(hidden)
            self.assertIn("分区三角面数 [1]", self.notes[-1])
            cloth.xyz[0,0] = 0
            cloth.triangles[0,2] = 0
            self.bind(hidden=hidden)
            self.assertFalse(hidden)
            self.assertEqual(len(self.notes), 2)

    def test_shared_material_keeps_visible_sections_and_warning(self):
        self.npc_fixture()
        with patch("character.npc_cloth_sections", return_value={1}):
            hidden = set()
            self.model["meshes"][0]["primitives"].append(dict(material=0, indices=1))
            self.bind(hidden=hidden)
            self.assertEqual(hidden, {1})
            self.assertEqual(len(self.notes), 1)
            self.bind(hidden={1,2})
            self.assertEqual(len(self.notes), 1)
            self.assertEqual(self.calls, [self.ref])

    def test_npc_real_or_indexed_material_takes_priority(self):
        self.npc_fixture()
        hidden = set()
        with patch("character.npc_cloth_sections") as check:
            self.mods.owners[self.ref[1:].lower()] = "test.pak"
            self.bind(hidden=hidden)
            self.mods.owners.clear()
            self.target.with_suffix(".props.txt").write_text("real")
            self.assertEqual(self.bind(hidden=hidden), {"material_9":self.target})
            check.assert_not_called()
            self.assertFalse(hidden)

    def test_resized_npc_cage_needs_full_correspondence(self):
        import numpy as np
        from garment_binding import helper_sections
        xyz = np.array([[0,0,0],[1,0,0],[0,1,0],[0,0,1],[.3,.2,.1]], dtype="<f4")
        triangles = np.array([[0,1,4],[1,2,4],[2,3,4],[3,0,4]])
        cloth = SimpleNamespace(xyz=xyz, triangles=triangles)
        # Reordered vertices, one duplicated seam, per-axis resize and translation.
        points = xyz[[3,1,2,0,4,4]] * [1.14,1,1.14] + [0,-.001,0]
        faces = np.array([[0,3,5],[2,0,4],[1,2,4],[3,1,5]], dtype="<u2")
        self.npc_fixture()
        self.model["accessors"][0]["count"] = 6
        self.model["accessors"][1]["count"] = 12
        self.model["bufferViews"][1]["byteOffset"] = 72
        def match(resize=True):
            gltf = points[:,[0,2,1]].astype("<f4")
            gltf[:,2] *= -1
            return helper_sections(self.model, gltf.tobytes()+faces.tobytes(), [cloth], allow_resize=resize)
        self.assertFalse(match(False))
        self.assertEqual(match(), {1})
        points[4,1] += .002
        self.assertFalse(match())
        points[4,1] -= .002
        faces[0,0] = 1
        self.assertFalse(match())

    def test_config_only_mod_reports_selected_package(self):
        from player_parts import Part, resolve_parts
        rows = {"top": ("Upper", {"F000":"CP_top"}), "bhd_000": ("BackOfHead", {"F000":"CP_back"})}
        appearance = {"gender":1, "upper":{"parts_name":"top"}}
        self.mods.owners["game/character/upper/cp_top"] = "unlock.pak"
        def extract(names, folder, *args):
            return {name: folder/"UmodelSaved/Game/Character/Upper"/(name+".uasset") for name in names}
        sources = {}
        with patch("player_parts.extract", extract), patch("player_parts.mesh_refs", {}), \
                patch("player_parts.read_part_table", return_value=rows), \
                patch("player_parts.read_part", return_value=Part((), (), 0, -1, -1, [])):
            resolve_parts(appearance, self.cache, None, None, part_sources=sources)
        self.assertEqual(self.mods.report(sources.values())["matched"], {"Game/Character/Upper/CP_top":"unlock.pak"})

    def test_enpc_costume_uses_painted_base_only_when_unmasked(self):
        from materials import npc_fabric_base
        base = {"Base Color": self.cache / "upper_D.tga"}
        parent = "Parent = MaterialInstanceConstant'/Game/Character/Material/MI_CH_{0}.MI_CH_{0}'"
        for family in ("EnpcArmor", "EnpcArmorOuter", "EnpcCostume", "AvatarArmor", "EnpcHair"):
            with self.subTest(family=family), patch("materials.clothing_layers", return_value=[parent.format(family)]):
                self.assertEqual(npc_fabric_base("coat", base), family in {"EnpcArmor", "EnpcArmorOuter", "EnpcCostume"})
                self.assertFalse(npc_fabric_base("coat", base | {"Dye mask": "coat_ID.tga"}))
                self.assertFalse(npc_fabric_base("coat", {}))
        missing_mask = "ParameterInfo = { Name=IdMask } ParameterValue = Texture2D'/Game/coat_ID.coat_ID'"
        with patch("materials.clothing_layers", return_value=[parent.format("EnpcArmor") + "\n" + missing_mask]):
            self.assertFalse(npc_fabric_base("coat", base))

    def test_enpc_black_default_does_not_multiply_painted_colors(self):
        from save_colors import fabric_inks, PALETTE
        from wardrobe import item
        from dye_textures import upper_albedo, linear_to_srgb
        import numpy as np
        authored = {key: (0., 0., 0.) for key in ("Red", "Green", "Blue", "Black")}
        args = (authored, {}, False, (), False, False, True, {"Base Color": "upper_D.tga"})
        base = np.array([[[.3, .04, .25, .75]]])
        for part in (item("coat"), item("coat", 1), dict(item("coat"), studio_tint=True)):
            inks, override = fabric_inks(part, *args, fixed_base=True)
            self.assertFalse(override)
            result = upper_albedo(base, np.zeros_like(base), np.array(inks), np.ones_like(base))
            np.testing.assert_allclose(result[..., :3], linear_to_srgb(base[..., :3]))
            self.assertEqual(result[0, 0, 3], .75)
        inks, override = fabric_inks(dict(item("coat", 1), studio_tint=True), *args, fixed_base=True)
        self.assertTrue(override)
        self.assertEqual(inks, [PALETTE["costume"]["1"]] * 4)
        self.assertEqual(fabric_inks(item("coat"), *args)[0][0], (0., 0., 0.))

    def test_npc_custom_base_color_only_for_direct_skin_instances(self):
        from materials import has_upper_shader
        parent = "Parent = MaterialInstanceConstant'/Game/Character/Material/MI_CH_AvatarSkin.MI_CH_AvatarSkin'"
        switch = 'StaticSwitchParameters[0] = { Value = true ParameterInfo = { Name=CustomBaseColor } bOverride = true }'
        props = self.target.with_suffix(".props.txt")
        with patch("materials.CACHE", self.cache), patch.dict(paths.material_dirs):
            paths.material_dirs[self.cache,"test"] = self.target
            props.write_text(parent + "\n" + switch)
            self.assertTrue(has_upper_shader("test"))
            props.write_text(parent + "\n" + switch.replace("Value = true", "Value = false"))
            self.assertFalse(has_upper_shader("test"))
            props.write_text(parent.replace("AvatarSkin", "AvatarEyelash") + "\n" + switch)
            self.assertFalse(has_upper_shader("test"))
            paths.material_dirs[self.cache,"test"] = self.cache/"player"
            (self.cache/"player.props.txt").write_text(parent + "\n" + switch)
            self.assertFalse(has_upper_shader("test"))


class ModRigTests(unittest.TestCase):
    def test_transplanted_clothing_root(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("Requires Blender")
        from assemble import normalize_mod_root

        target = "SK_CH_F000_bdl_cmn_002"
        source = "SK_CH_F000_bdu_spf_002_06"
        arm = bpy.data.armatures.new("ModRig")
        rig = bpy.data.objects.new("ModRig", arm)
        mesh = bpy.data.meshes.new("ModLower")
        obj = bpy.data.objects.new("ModLower", mesh)
        self.addCleanup(bpy.data.armatures.remove, arm)
        self.addCleanup(bpy.data.meshes.remove, mesh)
        for item in (rig, obj):
            bpy.context.collection.objects.link(item)
            self.addCleanup(bpy.data.objects.remove, item, do_unlink=True)
        mesh.from_pydata([(0, 0, 0)], [], [])
        obj.modifiers.new("skin", "ARMATURE").object = rig
        rig.select_set(True)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            parent = None
            for name in (source, source + "1", "Root_J", "Hip_J"):
                bone = arm.edit_bones.new(name)
                bone.head, bone.tail = (0, 0, 0.2), (0, 0, 0.4)
                bone.parent = parent
                parent = bone
            branch = arm.edit_bones.new("Other")
            branch.tail = (0, 0, 1)
            branch.parent = arm.edit_bones[source]
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
        hip = obj.vertex_groups.new(name="Hip_J")
        hip.add([0], 1.0, "REPLACE")
        bind = arm.bones["Root_J"].matrix_local.copy()
        normalize_mod_root(rig, [obj], target)
        self.assertIn(source, arm.bones)  # branching wrapper
        bpy.ops.object.mode_set(mode="EDIT")
        try:
            arm.edit_bones.remove(arm.edit_bones["Other"])
        finally:
            bpy.ops.object.mode_set(mode="OBJECT")
        wrapper = obj.vertex_groups.new(name=source)
        wrapper.add([0], 0.01, "REPLACE")
        normalize_mod_root(rig, [obj], target)
        self.assertIn(source, arm.bones)  # real skin influence
        wrapper.remove([0])
        arm.bones[source + "1"].name = "Unrelated"
        normalize_mod_root(rig, [obj], target)
        self.assertIn(source, arm.bones)
        arm.bones["Unrelated"].name = source + ".001"
        normalize_mod_root(rig, [obj], target)
        self.assertEqual(set(arm.bones.keys()), {"Root_J", "Hip_J"})
        self.assertIsNone(arm.bones["Root_J"].parent)
        self.assertEqual(arm.bones["Root_J"].matrix_local, bind)
        self.assertEqual(arm.bones["Hip_J"].parent.name, "Root_J")
        self.assertEqual(obj.vertex_groups.keys(), ["Hip_J"])
        self.assertEqual(obj.vertex_groups["Hip_J"].weight(0), 1.0)
