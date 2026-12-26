"""Resource selection checks that run without Blender or game data."""
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bp_assets import paths
from bp_assets.part_presets import fname
from bp_assets.player_parts import Part, outfit_mesh, read_part, read_part_table, saved_packages
from character import prepare_textures
from bp_character.makeup import mask_path
from bp_lighting.materials import textures


class AssetSelectionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        paths.asset_index.cache_clear()
        paths.mesh_refs.clear()
        paths.material_dirs.clear()
        paths.quality_notes.clear()

    def write(self, relative, data=b'test'):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_base_torso_uses_saved_top_then_matching_pair_then_common(self):
        from bp_assets.player_parts import base_layers, torso_slot
        bare = dict(gender=1, upper=dict(parts_name="bdu_naked"),
                    underwear=dict(parts_name="udp_vst_001_01", color=7))
        pair, fallback = "udu_vst_001_01", "udu_cmn_000_00"
        rows = {name: ("UnderwearUpper", {"F000": "CP_" + name}) for name in (pair, fallback)}
        selected = base_layers(bare, rows)
        self.assertEqual(selected["underwear_upper"], dict(parts_name=pair, color=7))
        self.assertNotIn("underwear_upper", bare)
        self.assertEqual(bare["underwear"]["parts_name"], "udp_vst_001_01")
        self.assertIs(base_layers(selected, rows), selected)
        for other in (dict(bare, gender=0), dict(bare, upper=dict(parts_name="bdu_jun_000_01")),
                      dict(bare, underwear_upper=dict(parts_name="udu_custom"))):
            self.assertIs(base_layers(other, rows), other)
        legacy = base_layers(dict(bare, underwear={"parts_name": pair}), rows)
        self.assertEqual(legacy["underwear"], {})
        self.assertEqual(legacy["underwear_upper"]["parts_name"], pair)
        rows[pair] = ("UnderwearUpper", {"M000": "CP_M000"})
        self.assertEqual(base_layers(bare, rows)["underwear_upper"], dict(parts_name=fallback))
        rows[pair] = ("Lower", {})
        self.assertEqual(base_layers(bare, rows)["underwear_upper"], dict(parts_name=fallback))
        self.assertIs(base_layers(bare, {}), bare)
        meshes = {"upper": "SK_CH_F000_bdu_naked", "underwear_upper": "SK_CH_F000_udu_vst_001_01"}
        self.assertEqual(torso_slot(meshes), "underwear_upper")
        self.assertEqual(torso_slot(dict(meshes, upper="SK_CH_F000_bdu_wnt_001_05")), "upper")

    def test_default_inner_set_fills_hip_mesh_without_changing_save(self):
        from copy import deepcopy
        from bp_assets.player_parts import base_layers
        rows = {"udu_cmn_000_00": ("UnderwearUpper", {"F000": "top"}),
                "udp_cmn_000_00": ("Underwear", {"F000": "hips"}),
                "bdl_naked": ("Lower", {"F000": "legs"})}
        for suffix in ("naked", "aaa_naked"):
            bare = dict(gender=1, body_type=8, upper=dict(parts_name="bdu_" + suffix),
                        lower=dict(parts_name="bdl_" + suffix))
            for fields in ({}, {"underwear": None}, {"underwear": {}},
                           {"underwear": {"parts_name": ""}}, {"underwear": {"parts_name": "None"}}):
                source = dict(bare, **fields)
                original = deepcopy(source)
                layers = base_layers(source, rows)
                self.assertEqual(source, original)
                self.assertEqual(saved_packages(rows, layers, ["underwear", "underwear_upper"]),
                                 {"underwear": "hips", "underwear_upper": "top"})
                self.assertIs(base_layers(layers, rows), layers)
        bare.pop("lower")
        self.assertEqual(base_layers(bare, rows)["lower"]["parts_name"], "bdl_naked")

    def test_inner_top_alone_restores_matching_bottom_and_dye(self):
        from bp_assets.player_parts import base_layers
        rows = {"udu_vst_001_01": ("UnderwearUpper", {"F000": "upper"}),
                "udp_vst_001_01": ("Underwear", {"F000": "bottom"}),
                "udp_cmn_000_00": ("Underwear", {"F000": "default"})}
        top = dict(parts_name="udu_vst_001_01", parts_color_id=3, parts_material_id=1)
        bare = dict(gender=1, upper=dict(parts_name="bdu_naked"), lower=dict(parts_name="bdl_naked"))
        for field in ("underwear", "underwear_upper"):
            layers = base_layers(dict(bare, **{field: top}), rows)
            self.assertEqual(layers["underwear_upper"], top)
            self.assertEqual(layers["underwear"], dict(top, parts_name="udp_vst_001_01"))
        rows["udp_vst_001_01"] = ("Underwear", {"M000": "unavailable"})
        self.assertEqual(base_layers(dict(bare, underwear_upper=top), rows)["underwear"],
                         {"parts_name": "udp_cmn_000_00"})

    def test_default_hip_fallback_preserves_other_outfits_and_selected_bottom(self):
        from bp_assets.player_parts import base_layers
        rows = {"udp_cmn_000_00": ("Underwear", {"F000": "hips"})}
        bare = dict(gender=1, upper=dict(parts_name="bdu_naked"), lower=dict(parts_name="bdl_naked"),
                    underwear_upper=dict(parts_name="udu_cmn_000_00"))
        for fields in (dict(gender=0), dict(upper=dict(parts_name="bdu_spf_002_03")),
                       dict(lower=dict(parts_name="bdl_wnt_001_05")),
                       dict(underwear=dict(parts_name="udp_vst_001_01")),
                       dict(underwear=dict(parts_name="udw_vst_001_01"))):
            source = dict(bare, **fields)
            self.assertIs(base_layers(source, rows), source)

    def test_selected_character_keeps_its_number_and_skips_other_exports(self):
        import hashlib
        import json
        from unittest.mock import call
        from character import run

        first, second = {"gender": 0}, {"gender": 1}
        data = {"characters": [{"characreate": first}, {}, {"characreate": second}]}
        path = self.write("双角色.json", json.dumps(data).encode())
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with patch("character.export_character") as export:
            run(path, 2, digest)
            export.assert_called_once_with(second, "双角色-2", identity=(2, ""))
            export.reset_mock()
            run(path)
            self.assertEqual(export.call_args_list, [call(first, "双角色-1", identity=(1, "")),
                                                     call(second, "双角色-2", identity=(2, ""))])
            export.reset_mock()
            for index in (0, 3):
                with self.assertRaises(ValueError):
                    run(path, index)
            path.write_text(json.dumps({"characreate": first}))
            with self.assertRaisesRegex(ValueError, "已更改"):
                run(path, 1, digest)
            export.assert_not_called()
            run(path, 1)
            export.assert_called_once_with(first, "双角色", identity=(1, ""))
            export.reset_mock()
            direct = {"gender": 1, "face_type": 2}
            path.write_text(json.dumps(direct))
            run(path, 1)
            export.assert_called_once_with(direct, "双角色", identity=(1, ""))

    def test_save_and_wardrobe_share_filtered_character_identity(self):
        import json
        from character import run
        from bp_assets.save_input import appearances
        from wardrobe import read_character
        records = {"name": "account", "characters": [
            {"name": "A", "characreate": {"gender": 0}}, {}, {"name": " 星海 ", "characreate": {"gender": 1}}]}
        path = self.write("roster.json", json.dumps(records).encode())
        self.assertEqual(appearances(path), [{"gender": 0}, {"gender": 1}])
        self.assertEqual(read_character(path, 2, None), ({"gender": 1}, (2, "星海")))
        with patch("character.export_character") as export:
            run(path, 2)
            export.assert_called_once_with({"gender": 1}, "roster-2", identity=(2, "星海"))

    def test_unverified_dummy_sections_are_preserved(self):
        import json
        import sys
        from types import SimpleNamespace
        from character import import_part

        imported = []
        def read_import(filepath):
            model = json.loads(Path(filepath).read_bytes())
            imported.append([p["material"] for p in model["meshes"][0]["primitives"]])

        bpy = SimpleNamespace(ops=SimpleNamespace(import_scene=SimpleNamespace(gltf=read_import)))
        model = {"materials": [{"name": n} for n in ("skirt", "dummy_material_6", "socks", "dummy_material_2")],
                 "meshes": [{"primitives": [{"material": i} for i in range(4)]}]}
        with patch.dict(sys.modules, bpy=bpy):
            for stem, slot, expected in (
                ("SK_CH_F000_bdu_jpn_001_04", "upper", [0, 1, 2, 3]),
                ("SK_CH_F000_bdu_jun_000_01", "upper", [0, 1, 2, 3]),
                ("SK_CH_F000_bdu_jpn_001_05", "upper", [0, 1, 2, 3]),
                ("SK_CH_F000_bdu_jpn_001_04", "lower", [0, 1, 2, 3]),
            ):
                with self.subTest(stem=stem, slot=slot):
                    asset = self.write(stem + ".gltf", json.dumps(model).encode())
                    import_part(asset, slot)
                    self.assertEqual(imported[-1], expected)
                    self.assertEqual(json.loads(asset.read_bytes()), model)

    def test_wedding_skirt_uses_the_render_section_not_the_material_suffix(self):
        from types import SimpleNamespace
        from bp_lighting.materials import wedding_skirt

        maps = {"Packed detail": Path("F000_jun_000_01_upper_DI.tga")}
        for variant, suffix in (("01", ".001"), ("04", "")):
            name = f"M_CH_F000_bdu_jun_000_{variant}_outer"
            skirt = SimpleNamespace(name=name + suffix)
            shoulder = SimpleNamespace(name=name + ("" if suffix else ".003"))
            mesh = SimpleNamespace(materials=[skirt, shoulder], polygons=(
                [SimpleNamespace(material_index=1)] * 10834 +
                [SimpleNamespace(material_index=0)] * 12585))
            self.assertTrue(wedding_skirt(mesh, skirt, maps))
            self.assertFalse(wedding_skirt(mesh, shoulder, maps))
            self.assertFalse(wedding_skirt(mesh, skirt, {}))
            self.assertFalse(wedding_skirt(mesh, skirt, {"Packed detail": Path("alternate_DI.tga")}))
            skirt.name = "M_CH_F000_bdu_jun_000_03_outer"
            self.assertFalse(wedding_skirt(mesh, skirt, maps))
            skirt.name = name
            mesh.polygons.pop()
            self.assertFalse(wedding_skirt(mesh, skirt, maps))

    def test_wedding_upper_uses_the_equipped_glove_mask(self):
        import base64
        import json
        import numpy as np
        from bp_fitting.clothing_fit import filter_gloved_arms, glove_opacity_mask
        from bp_character.face_surface import array

        source = paths.mesh_file("SK_CH_F000_bdu_jun_000_01", required=False)
        if source is None:
            self.skipTest("requires the local wedding top")
        for glove, count in (("jun_000_01", 854), ("drs_001_03", 208), ("naked", 0)):
            with self.subTest(glove=glove):
                package = "CP_CH_F000_glv_" + glove
                if paths.unique_asset(paths.CACHE / "part-presets", package + ".uasset") is None:
                    self.skipTest("requires the local glove part definition")
                mask = glove_opacity_mask(package, paths.CACHE)
                doc = json.loads(source.read_bytes())
                buf = (source.parent / doc["buffers"][0]["uri"]).read_bytes()
                sections = doc["meshes"][0]["primitives"]
                before = [p["indices"] for p in sections]
                removed, empty = filter_gloved_arms(doc, buf, mask)
                self.assertEqual((removed, empty), (count, set()))
                changed = [i for i,p in enumerate(sections) if p["indices"] != before[i]]
                self.assertEqual(changed, [5] if count else [])
                if count:
                    skin = sections[5]
                    old = array(doc, buf, before[5]).reshape(-1,3)
                    stream = base64.b64decode(doc["buffers"][-1]["uri"].split(",")[1])
                    new = array(doc, stream, skin["indices"]).reshape(-1,3)
                    alpha = array(doc, buf, skin["attributes"]["COLOR_0"])[:,3]
                    np.testing.assert_array_equal(new, old[(alpha[old] > round(mask*255)).any(1)])

    def test_foot_mesh_follows_visible_hosiery(self):
        foot = "/Game/Shoes/SK_CH_F000_sho_naked"
        socks = "/Game/Shoes/SK_CH_F000_sho_socks"
        shoes = Part((foot, socks), (), 0, -1, -1, [("Upper", None, 1), ("Lower", None, 1)])
        long_socks = Part(("legs",), (), 0, -1, -1, [], uses_socks=True)
        full_dress = Part(("dress",), (), 0, -1, -1, [], covers_lower=True)
        locations = {"Upper": "CP_Dress", "Lower": "CP_Legs"}
        self.assertEqual(outfit_mesh("shoes", shoes, {}, {}, False), foot)
        self.assertEqual(outfit_mesh("shoes", shoes, {"lower":long_socks}, locations, False), socks)
        self.assertEqual(outfit_mesh("shoes", shoes, {"upper":full_dress, "lower":long_socks},
                                     locations, False), foot)
        full_dress.uses_socks = True
        self.assertEqual(outfit_mesh("shoes", shoes, {"upper":full_dress}, locations, False), socks)

    def test_winter_tights_continue_to_the_bare_foot_despite_missing_cp_flag(self):
        from bp_assets.player_parts import uses_stocking_foot
        for code in ("02", "05"):
            self.assertTrue(uses_stocking_foot("CP_CH_F000_bdl_wnt_001_" + code, {}))
        self.assertFalse(uses_stocking_foot("CP_CH_F000_bdl_wnt_001_03", {}))

    def test_only_verified_heel_variants_switch_and_explicit_rules_win(self):
        lower = Part(("legs",), (), 0, -1, -1, [], uses_socks=True)
        for code in ("02", "05", "99"):
            base = "/Game/Shoes/SK_CH_F000_sho_mdn_001_" + code + "_hl_"
            shoes = Part((base, base+"A"), (), 0, -1, -1, [])
            self.assertEqual(outfit_mesh("shoes", shoes, {}, {}, False), base)
            self.assertEqual(outfit_mesh("shoes", shoes, {"lower":lower}, {}, False),
                             base if code == "99" else base+"A")
            shoes.coordinates = [("Lower", "CP_Override", 0)]
            self.assertEqual(outfit_mesh("shoes", shoes, {"lower":lower},
                                         {"Lower":"CP_Override"}, False), base)

    def test_single_stocking_uses_the_bare_companion_only_on_the_other_side(self):
        foot = "/Game/Shoes/SK_CH_F000_sho_"
        for name, suffix in (("naked", "socks"), ("mnq", "mnq_socks"),
                             ("mdn_001_05_hl_", "mdn_001_05_hl_A"),
                             ("spf_002_06", "spf_002_06_A"),
                             ("jul_001_04", "jul_001_04_A"), ("jpn_003_04", "jpn_003_04_A")):
            shoe = Part((foot+name, foot+suffix), (), 0, -1, -1, [])
            if name in ("naked", "mnq"):
                shoe.coordinates = [("Upper", None, 1)]
            empty, long = {"parts_name": ""}, {"parts_name": "bdl_mdn_001_03"}
            native = Part(("legs",), (), 0, -1, -1, [], uses_socks=True)
            for equipped, custom, side in (({}, {"sockR": long}, "L"),
                                            ({"lower": native}, {"sockR": empty}, "R"),
                                            ({"lower": native}, {}, None),
                                            ({}, {"sockL": long, "sockR": long}, None)):
                bare = {}
                chosen = outfit_mesh("shoes", shoe, equipped, {}, False, custom, bare_foot=bare)
                self.assertEqual(chosen, foot+suffix)
                self.assertEqual(bare, {side: foot+name} if side else {})
            self.assertEqual(outfit_mesh("shoes", shoe, {}, {}, False), foot+name)
            self.assertEqual(outfit_mesh("shoes", shoe, {"lower": native}, {}, False,
                                         {"sockL": empty, "sockR": empty}), foot+name)
            shoe.coordinates = [("Lower", "CP_Override", 0)]
            bare = {}
            self.assertEqual(outfit_mesh("shoes", shoe, {}, {"Lower": "CP_Override"}, False,
                                         {"sockR": long}, bare_foot=bare), foot+name)
            self.assertFalse(bare)

    def test_shoe_sock_sections_follow_only_an_enabled_garment_material(self):
        from types import SimpleNamespace
        from bp_fitting.clothing_fit import bind_shoe_stockings

        class MeshObject(dict):
            type = "MESH"

            def __init__(self, slot, materials):
                super().__init__(bp_slot=slot)
                self.data = SimpleNamespace(materials=materials)

        names = ["bIsUsingSocksMaterial", "BoolProperty", "None"]
        package = self.write("part-presets/dress.uasset")
        stocking, foot, second_foot, leather = [SimpleNamespace(name=name) for name in (
            "M_CH_F000_bdl_jun_000_01_socks", "M_CH_F000_sho_socks",
            "M_CH_F000_sho_socks.001", "M_CH_F000_sho_jun_000_01")]
        for enabled in (False, True):
            package.with_suffix(".uexp").write_bytes(fname(names, names[0]) + fname(names, names[1])
                + bytes(8) + bytes((enabled, 0)) + fname(names, "None"))
            shoe = MeshObject("shoes", [foot, leather, second_foot])
            scene = SimpleNamespace(objects=[shoe, MeshObject("upper", [stocking])])
            with patch("bp_assets.part_presets.names_from_header", return_value=names):
                bind_shoe_stockings(scene, {"upper": "dress"}, self.root)
            self.assertEqual(shoe.data.materials,
                             [stocking if enabled else foot, leather, stocking if enabled else second_foot])

        # Bare Spring Light sandals still have a sho_socks slot. Reuse the
        # exact leg instance including its saved tint instead of the tan default.
        skin = SimpleNamespace(name="M_CH_skin_F000_bdl_000.002")
        other = SimpleNamespace(name="M_CH_skin_M000_bdl_000")
        trim = SimpleNamespace(name="M_CH_F000_bdl_twn_001_01_socks")
        shoe = MeshObject("shoes", [foot, leather, second_foot, trim])
        scene = SimpleNamespace(objects=[shoe, MeshObject("lower", [other, skin])])
        bind_shoe_stockings(scene, {}, self.root)
        self.assertEqual(shoe.data.materials, [skin, leather, skin, trim])

        shoe = MeshObject("shoes", [foot])
        scene = SimpleNamespace(objects=[shoe, MeshObject("underwear", [skin, trim])])
        bind_shoe_stockings(scene, {}, self.root)
        self.assertEqual(shoe.data.materials, [skin])

        # The socked Komachi 04 foot is labelled as skin in the source.
        for asset in ("SK_CH_F000_sho_jpn_003_04", "SK_CH_F000_sho_jpn_003_04_A"):
            shoe = MeshObject("shoes", [skin, leather])
            scene = SimpleNamespace(objects=[shoe, MeshObject("upper", [stocking])])
            with patch("bp_assets.part_presets.names_from_header", return_value=names):
                bind_shoe_stockings(scene, {"upper": "dress"}, self.root, shoe=asset)
            self.assertEqual(shoe.data.materials, [stocking if asset.endswith("_A") else skin, leather])

    def test_numbered_creation_row_and_body_specific_import(self):
        names = ["None", "mou_0", "bForceAddCharaCreateViewerList", "BoolProperty",
                 "F000", "F300", "ObjectProperty", "CP_Fallback", "CP_Mouth",
                 "PartsLocation", "EnumProperty", "Loc", "Loc::Mouth"]
        header = bytearray(136)
        struct.pack_into("<ii", header, 60, 2, 80)
        struct.pack_into("<ii", header, 100, names.index("CP_Fallback"), 0)
        struct.pack_into("<ii", header, 128, names.index("CP_Mouth"), 502)
        table = self.write("Parts.uasset", header)
        row = struct.pack("<ii", names.index("mou_0"), 502)
        row += fname(names, names[2]) + fname(names, "BoolProperty") + bytes(10)
        for field, ref in [("F000", -1), ("F300", -2)]:
            row += fname(names, field) + fname(names, "ObjectProperty")
            row += struct.pack("<iiBi", 4, 0, 0, ref)
        row += fname(names, "PartsLocation") + fname(names, "EnumProperty")
        row += struct.pack("<ii", 8, 0) + fname(names, "Loc") + bytes(1) + fname(names, "Loc::Mouth")
        self.write("Parts.uexp", fname(names, "None") + struct.pack("<ii", 0, 1) + row + fname(names, "None"))
        save = {"gender": 1, "body_type": 10, "mouth": {"parts_name": "mou_0_501"}}
        with patch("bp_assets.player_parts.names_from_header", return_value=names):
            self.assertEqual(saved_packages(read_part_table(table), save, ["mouth"]), {"mouth": "CP_Mouth_501"})
            save["body_type"] = 2
            self.assertEqual(saved_packages(read_part_table(table), save, ["mouth"]), {"mouth": "CP_Fallback"})
            save["mouth"]["parts_name"] = "mou_0_0501"
            with self.assertRaisesRegex(ValueError, "mou_0_0501"):
                saved_packages(read_part_table(table), save, ["mouth"])

    def test_mirrored_list_and_numbered_mesh_reference(self):
        base = "/Game/Model/SK_CH_mou_501"
        flipped = "/Game/Model/SK_CH_flip"
        names = ["MeshList", "MeshMirrorList", "ArrayProperty", "SoftObjectProperty",
                 base + ".SK_CH_mou", flipped + ".SK_CH_flip", "None"]
        def mesh_list(field, index, number):
            tag = fname(names, field) + fname(names, "ArrayProperty")
            payload = struct.pack("<iiii", 1, index, number, 0)
            return (tag + struct.pack("<ii", len(payload), 0)
                    + fname(names, "SoftObjectProperty") + bytes(1) + payload)
        cp = self.write("Part.uasset")
        regular = mesh_list("MeshList", 4, 502)
        self.write("Part.uexp", regular + mesh_list("MeshMirrorList", 5, 0) + fname(names, "None"))
        with patch("bp_assets.player_parts.names_from_header", return_value=names):
            self.assertEqual(read_part(cp).meshes, (base,))
            self.assertEqual(read_part(cp).mirrored, (flipped,))
            self.write("Part.uexp", regular + fname(names, "None"))
            self.assertEqual(outfit_mesh("hair", read_part(cp), {}, {}, True), base)

    def test_hat_changes_mirrored_hair_and_line_changes_beard(self):
        hair = Part(("base", "cap"), ("flip", "cap_flip"), 0, -1, -1, [])
        hat = Part(("hat",), (), 0, 1, -1, [])
        beard = Part(("round", "long"), (), 0, -1, -1, [("Line", "CP_Long", 1)])
        self.assertEqual(outfit_mesh("hair", hair, {"hat": hat}, {}, True), "cap_flip")
        self.assertEqual(outfit_mesh("beard", beard, {}, {"Line": "CP_Long"}, False), "long")
        self.assertEqual(outfit_mesh("beard", beard, {}, {"Line": "CP_Other"}, False), "round")

    def test_hair_uses_last_override_in_equipment_order_then_coordinate(self):
        hair = Part(("base", "A", "B"), (), 0, 2, -1, [("Upper", "coat", 1)])
        hat = Part(("hat",), (), 0, 2, -1, [])
        upper = Part(("coat",), (), 0, 1, -1, [])
        equipped = dict(upper=upper, hair=hair, hat=hat)
        self.assertEqual(outfit_mesh("hair", hair, equipped, {}, False), "A")
        upper.hair_type = -1
        self.assertEqual(outfit_mesh("hair", hair, equipped, {}, False), "B")
        for override in (0, 9):
            upper.hair_type = override
            self.assertEqual(outfit_mesh("hair", hair, equipped, {}, False), "base")
            self.assertEqual(outfit_mesh("hair", hair, equipped, {"Upper": "coat"}, False), "A")

    def test_hood_hides_hat_before_hair_and_accessory_selection(self):
        from bp_assets import player_parts as parts
        rows = {"bhd_000": "BackOfHead", "wig": "Hat", "hair": "Hair", "hood": "Upper"}
        tables = {parts.MAIN_TABLE: {k: (loc, {"F000": k}) for k, loc in rows.items()},
                  parts.ACCESSORY_TABLE: {"ear": ("AccessoryHeadEar", {"F000": "ear"})}}
        presets = {k: Part((k,), (), 0, -1, -1, []) for k in (*rows, "ear")}
        presets["hair"] = Part(("base", "A", "B"), ("flip", "A_flip", "B_flip"), 0, -1, -1, [])
        presets["wig"].occupied = frozenset({"Hair", "BackOfHead", "AccessoryHeadEar"})
        presets["hood"].occupied = frozenset({"Hat"})
        presets["hood"].hair_type = 2
        saved = dict(gender=1, hair_mirror=True, hat=dict(parts_name="wig"),
                     hair=dict(parts_name="hair"), accessory1=dict(parts_name="ear"))

        def select(**changes):
            sockets, hidden = {}, {}
            meshes, packages = parts.resolve_parts(dict(saved, **changes), self.root, None, None,
                                                    accessory_locations=sockets, hidden_head=hidden)
            self.assertEqual(meshes.keys(), packages.keys())
            return meshes, sockets, hidden

        with patch.object(parts, "extract", lambda names, *_: {k: k for k in names}), \
                patch.object(parts, "read_part_table", tables.__getitem__), \
                patch.object(parts, "read_part", lambda k, **_: presets[k]):
            meshes, sockets, hidden = select()
            self.assertEqual(meshes, {"hat": "wig"})
            self.assertEqual(sockets, {})
            self.assertEqual(hidden, dict(hair="hat", head_back="hat", accessory1="hat"))
            meshes, sockets, hidden = select(upper=dict(parts_name="hood"))
            self.assertEqual(hidden, {"hat": "upper"})
            self.assertEqual(meshes, dict(upper="hood", hair="B_flip", head_back="bhd_000", accessory1="ear"))
            self.assertEqual(sockets, {"accessory1": "AccessoryHeadEar"})
            self.assertEqual(select(hat=None)[0]["hair"], "flip")
            self.assertEqual(select()[0], {"hat": "wig"})

    def test_coordinate_hidden_hat_does_not_claim_hair(self):
        from bp_assets.player_parts import LOCATIONS, head_coverage
        hat = Part(("cap", None), (), 0, 1, -1, [("Upper", "coat", 1)], occupied=frozenset({"Hair"}))
        part = Part(("base",), (), 0, -1, -1, [])
        equipped = dict(upper=part, hair=part, hat=hat)
        self.assertEqual(head_coverage(equipped, LOCATIONS, {"Upper": "coat"}), {"hat": "upper"})
        self.assertEqual(head_coverage(equipped, LOCATIONS, {"Upper": "shirt"}), {"hair": "hat"})

    def test_absent_body_variant_cannot_borrow_other_gender_or_slot(self):
        rows = {"test": ("Upper", {"M000": "CP_Male"})}
        save = {"gender": 1, "body_type": 10, "upper": {"parts_name": "test"}}
        with self.assertRaisesRegex(ValueError, "F300"):
            saved_packages(rows, save, ["upper"])
        save["hat"] = save["upper"]
        with self.assertRaisesRegex(ValueError, "hat=test"):
            saved_packages(rows, save, ["hat"])

    def test_package_and_export_object_can_have_different_names(self):
        paths.mesh_refs["SK_Alternate"] = "/Game/Hat/SK_Package.SK_Alternate"
        path = self.write("Game/Hat/SK_Alternate.gltf")
        with patch.object(paths, "CACHE", self.root):
            self.assertEqual(paths.mesh_file("SK_Alternate"), path)

    def test_null_mesh_entry_and_empty_beard_are_visible_slot_choices(self):
        hat = Part(("cap", None), (), 0, -1, -1, [("Upper", "CP_Hood", 1)])
        self.assertIsNone(outfit_mesh("hat", hat, {}, {"Upper": "CP_Hood"}, False))
        beard = Part((), (), 0, -1, -1, [])
        self.assertIsNone(outfit_mesh("beard", beard, {}, {}, False))

    def test_upper_shader_preserves_base_and_prioritizes_red_last(self):
        import numpy as np
        from bp_lighting.dye_textures import upper_albedo, srgb_to_linear
        base = np.array([[[.25, .4, .6, .8]] * 3], dtype=np.float32)
        mask = np.array([[[1, 1, 1], [0, 0, 1], [.5, .5, .5]]])
        detail = np.array([[[0, 0, 0], [1, 1, 1], [.2, .8, .5]]])
        inks = np.array([[.1, .1, .1], [1, 0, 0], [0, 1, 0], [0, 0, 1]])
        result = upper_albedo(base, mask, inks, detail)
        last = .5 * inks[1] + .25 * inks[2] + .125 * (inks[0] + inks[3])
        expected = base[..., :3] * np.array([[1, 1, 1], inks[3], .5 + .5 * last])
        np.testing.assert_allclose(srgb_to_linear(result[..., :3]), expected, atol=1e-6)
        np.testing.assert_array_equal(result[..., 3], base[..., 3])

    def test_armor_switch_requires_active_override(self):
        from bp_lighting.materials import material_switch
        switch = "StaticSwitchParameters[0] = { Value = true ParameterInfo = { Name=EnableMatCap } bOverride = true }"
        disabled = switch.replace("Value = true", "Value = false")
        with patch("bp_lighting.materials.material_chain", return_value=[disabled, switch]):
            self.assertFalse(material_switch("coat", "EnableMatCap"))
        with patch("bp_lighting.materials.material_chain", return_value=[disabled.replace("bOverride = true", "bOverride = false"), switch]):
            self.assertTrue(material_switch("coat", "EnableMatCap"))

    def test_cache_uses_compact_path_and_reuses_legacy_and_offline_data(self):
        import base64
        pak = self.write('packages/base.pak').parent
        base = self.root / "character-cache"
        short = self.root / ".c"
        target = paths.version_cache(base, pak, compact=short)
        self.assertEqual(target.parent, short)
        self.assertEqual(len(target.name), 20)
        old_key = base64.b32decode(target.name.upper() + '====').hex()
        old = base / "pak-versions" / old_key
        self.assertEqual(len(str(old)) - len(str(target)), 30)
        self.write(old / 'Game/mesh.gltf')
        self.assertEqual(paths.version_cache(base, pak, compact=short), old)
        custom = self.root / 'custom'
        isolated = paths.version_cache(custom, pak)
        self.assertEqual(isolated.parent, custom / '.v')
        self.write(isolated / 'Game/mesh.gltf')
        self.assertEqual(paths.version_cache(custom, self.root / 'offline'), custom)
        self.assertIsNone(paths.unique_asset(custom, 'mesh.gltf'))
        self.assertIsNone(paths.unique_asset(base, 'mesh.gltf'))

    def test_deep_umodel_paths_retain_relative_files_and_reject_failed_output(self):
        from types import SimpleNamespace
        cache = self.root / ('中文路径' * 16)
        mesh = Path('Game/Model/Body.gltf')
        def fake(args, *, cwd, **kwargs):
            self.assertIn('-out=' + str(cwd), args)
            self.assertNotEqual(cwd, cache)
            self.write(cwd / mesh, args[-1].encode())
            self.write(cwd / mesh.with_suffix('.bin'), b'buffer')
            return SimpleNamespace(returncode=int(args[-1] == 'failed'))
        with patch("bp_assets.paths.subprocess.run", side_effect=fake):
            for asset, code in [('ok', 0), ('failed', 1)]:
                args = ['umodel', '-out=' + str(cache), asset]
                self.assertEqual(paths.run_umodel(args, cache), code)
                self.assertEqual((cache / mesh).read_bytes(), b'ok')
                self.assertEqual((cache / mesh.with_suffix('.bin')).read_bytes(), b'buffer')

    def test_patch_footer_and_mods_select_new_cache(self):
        pak = self.write('paks/base.pak')
        paks = pak.parent
        base = self.root / 'cache'
        original = paths.version_cache(base, paks)
        self.assertEqual(original, paths.version_cache(base, paks))
        timestamp = pak.stat().st_mtime_ns
        pak.write_bytes(b'edit')
        os.utime(pak, ns=(timestamp, timestamp))
        updated = paths.version_cache(base, paks)
        self.assertNotEqual(original, updated)
        self.write('paks/~mods/a.pak')
        self.assertNotEqual(updated, paths.version_cache(base, paks))
        self.write('cache/Game/old.gltf')
        self.assertIsNone(paths.unique_asset(updated, 'old.gltf'))

    def test_same_name_uses_full_reference_or_reports_ambiguity(self):
        a = self.write('Game/First/Mesh.gltf')
        self.write('Game/Second/Mesh.gltf')
        with patch.object(paths, 'CACHE', self.root):
            with self.assertRaisesRegex(ValueError, 'Game/First/Mesh.gltf'):
                paths.mesh_file('Mesh')
            paths.mesh_refs['Mesh'] = '/Game/First/Mesh'
            self.assertEqual(paths.mesh_file('Mesh'), a)
            a.unlink()
            self.assertIsNone(paths.mesh_file('Mesh', required=False))
        self.write('Game/Other/Makeup.tga')
        self.assertIsNone(mask_path(self.root, '/Game/Expected/Makeup'))

    def test_same_material_name_is_scoped_to_each_imported_mesh(self):
        from bp_lighting.materials import material_chain
        from bp_lighting.save_colors import authored_colors

        name = "M_CH_F000_bdl_mdn_001_03_out"
        parts = ("Upper/F000_bdu_mdn_001_02", "Lower/F000_bdl_mdn_001_03")
        for index, part in enumerate(parts):
            folder = f"Game/Character/Creation/F000/{part}"
            mesh = self.write(f"{folder}/Model/part.gltf")
            self.write(f"{folder}/Material/{name}.props.txt", (
                f"ParameterInfo = {{ Name=BaseColorTexture }} ParameterValue = Texture2D'/Game/D{index}.D{index}'\n"
                f"Name=BaseColor_Black }} ParameterValue = {{ R={index}, G=0, B=0, A=1 }}").encode())
            self.write(f"Game/D{index}.tga")
            self.write(f"{folder}/Material/{name}.mat", f"Diffuse=D{index}".encode())
            paths.bind_material(self.root, name if not index else name + ".001", mesh)
        with patch("bp_lighting.materials.CACHE", self.root), patch("bp_lighting.save_colors.CACHE", self.root):
            for index, instance in enumerate((name, name + ".001")):
                self.assertEqual(textures(instance)["Base Color"], self.root / f"Game/D{index}.tga")
                self.assertIn(f"/Game/D{index}.", next(material_chain(instance)))
                self.assertEqual(authored_colors(instance)["Black"], (index, 0, 0))
                self.assertEqual(paths.material_asset(self.root, instance, ".mat").read_text(), f"Diffuse=D{index}")
            paths.material_dirs.clear()
            with self.assertRaisesRegex(ValueError, "游戏资源重名"):
                textures(name)

    def test_missing_local_material_metadata_does_not_mix_outfits(self):
        mesh = self.write("Game/Lower/Model/part.gltf")
        self.write("Game/Lower/Material/Fabric.mat", b"Diffuse=Lower")
        image = self.write("Game/Lower/Texture/Lower.tga")
        self.write("Game/Upper/Material/Fabric.props.txt",
                   b"ParameterInfo = { Name=BaseColorTexture } ParameterValue = Texture2D'/Game/Upper/D.D'")
        self.write("Game/Upper/D.tga")
        paths.bind_material(self.root, "Fabric", mesh)
        with patch("bp_lighting.materials.CACHE", self.root):
            self.assertEqual(textures("Fabric"), {"Base Color": image})

    def test_material_fetch_uses_game_reference_despite_duplicate_texture(self):
        self.write('Game/Material/Coat.props.txt',
                   b"ParameterInfo = { Name=BaseColorTexture } ParameterValue = Texture2D'/Game/Clothes/Cloth.Cloth'")
        self.write('Game/Unrelated/Cloth.tga')
        calls = []
        def extract(ref, path):
            calls.append(ref)
            self.write(path.relative_to(self.root))
        with patch('bp_lighting.materials.CACHE', self.root):
            cold = textures('Coat', extract)
            warm = textures('Coat', extract)
        self.assertEqual(calls, ['/Game/Clothes/Cloth'])
        self.assertEqual(cold, warm)
        self.assertEqual(cold['Base Color'], self.root / 'Game/Clothes/Cloth.tga')

    def test_wig_loads_gradient_when_no_separate_hair_mesh_is_equipped(self):
        def export(ref):
            self.write(ref.lstrip("/") + ".tga")
        selected = prepare_textures({"hair_gradation_parts_name": "f_hairgradation_004"},
                                    {"hat": "wig"}, self.root, export)
        self.assertIn("C000_gra_004_MASK", selected)

    def test_missing_eye_is_reported_for_both_sides_once_each(self):
        eye = {'parts_name': 'f_Iris_003'}
        save = {'eye_left': eye, 'eye_right': eye}
        self.write('Game/Wrong/cmn_C000_eye_03_D.tga')
        calls = []
        def export(ref):
            calls.append(ref)
            if ref.startswith('/Game/') and ref.endswith('_ID'):
                self.write(ref.lstrip('/') + '.tga')
        prepare_textures(save, {}, self.root, export)
        self.assertEqual(paths.quality_notes, {
            '缺少左眼虹膜贴图：cmn_C000_eye_03_D.tga', '缺少右眼虹膜贴图：cmn_C000_eye_03_D.tga'})
        self.assertEqual(calls.count('cmn_C000_eye_03_D'), 1)
        self.write('Game/Character/Common/Material/Eye/Texture/cmn_C000_eye_03_D.tga')
        paths.quality_notes.clear()
        prepare_textures(save, {}, self.root, lambda _: self.fail('unexpected warm-cache export'))
        self.assertFalse(paths.quality_notes)


if __name__ == '__main__':
    unittest.main()
