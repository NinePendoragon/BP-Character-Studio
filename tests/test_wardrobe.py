"""Fitting room state must round-trip without changing the source save."""
import json
import re
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from xml.etree import ElementTree

from wardrobe import ITEM_TABLE, local_items, read_items, wardrobe_items
from wardrobe import FINGERS, SIDES, compose, dye_changes, equipped, finger_anchor, item, mod_owners, outfit_sock

ROOT = Path(__file__).resolve().parents[1]


class WardrobeTest(unittest.TestCase):
    def setUp(self):
        self.original = {"accessory4": item("ear"), "upper": item("dress"), "hair": item("bob")}
        self.categories = {"ear": "ear", "other": "ear", "band": "ring", "dress": "upper"}
        self.allowed = {("earL", "other", 0), ("earR", "other", 0), ("ring", "band", 0),
                        ("upper", "dress", 0), ("hair", "long", 0),
                        ("sockL", "stocking", 0), ("sockR", "stocking", 0)}

    def apply(self, changes, base=None):
        return compose(self.original if base is None else base, changes, self.categories, self.allowed)

    def test_single_ear_keeps_other_and_reloads(self):
        a = self.apply({"earL": item("other", 2)})
        worn = equipped(a, self.categories)
        self.assertEqual(worn["earL"]["parts_name"], "other")
        self.assertEqual(worn["earR"]["parts_name"], "ear")
        b = self.apply({"earR": item("")}, a)
        self.assertNotIn("earR", equipped(b, self.categories))
        self.assertEqual(equipped(b, self.categories)["earL"]["parts_color_id"], 2)
        self.assertEqual(self.original["accessory4"], item("ear"))
        self.assertEqual(self.apply({}), self.original)

    def test_full_slots(self):
        a = {f"accessory{i}": item("keep") for i in range(1, 10)}
        a["accessory4"] = item("ear")
        with self.assertRaises(ValueError):
            self.apply({"earR": item("other")}, a)
        b = self.apply({"ring": item("band"), "earL": item(""), "earR": item("")}, a)
        self.assertEqual(b["accessory4"]["parts_name"], "band")
        self.assertEqual(b["accessory8"], item("keep"))

    def test_finger_binding(self):
        for hand in SIDES:
            for finger in FINGERS:
                worn = self.apply({"ring": dict(item("band"), hand=hand, finger=finger)})
                ring = equipped(worn, self.categories)["ring"]
                self.assertEqual(finger_anchor(ring, "R_Ring1_J"), f"{hand}_{finger}1_J")
                self.assertEqual(finger_anchor(ring, "R_Index2_J"), f"{hand}_{finger}2_J")

    def test_side_dyes_and_rebuild(self):
        a = self.apply({"sockL": item("stocking", 2), "sockR": item("stocking", 4)})
        b = self.apply({"sockR": item("stocking", 7)}, a)
        self.assertEqual(equipped(b, self.categories)["sockL"]["parts_color_id"], 2)
        self.assertEqual(dye_changes(a, b), {"sockR"})
        self.assertFalse(dye_changes(a, self.apply({"sockL": item("")}, b)))
        self.assertFalse(dye_changes(a, self.apply({"hair": item("long")}, b)))
        self.assertFalse(dye_changes(a, self.apply({"ring": item("band")}, b)))
        self.assertEqual(dye_changes(a, self.apply({"upper": item("dress", 4)}, b)), {"upper", "sockR"})

    def test_dye_worn_sock_skips_covered_garments(self):
        a = dict(self.original, lower=item("skirt"))
        options = {("sockL", "skirt", 0), ("sockL", "dress", 0)}
        self.assertEqual(outfit_sock(a, {}, options), item("skirt"))
        self.assertEqual(outfit_sock(a, {"lower": "upper"}, options), item("dress"))
        self.assertIsNone(outfit_sock(a, {}, set()))

    def test_turntable_uses_veil_sp_coverage_only_on_blended_material(self):
        from types import SimpleNamespace as NS
        from wardrobe_turn import _texture

        def texture(name, label, values):
            def read(dst):
                dst[:] = [x for a in values for x in (1., 1., 1., a)]
            img = NS(name=name, size=(1, len(values)), pixels=NS(foreach_get=read))
            return NS(type="TEX_IMAGE", name=name, label=label, image=img)

        nodes = [texture("BP dyed texture", "", [0.]),
                 texture("SP", "BP Specular mask", [1., .5])]
        mat = NS(use_nodes=True, node_tree=NS(nodes=nodes))
        self.assertEqual(_texture(mat, {})[:, 0, 3].tolist(), [255])
        self.assertEqual(_texture(mat, {"opacity":.5})[:, 0, 3].tolist(), [127])
        veil = _texture(mat, {"opacity":.5, "punchThrough":True})
        self.assertEqual(veil[:, 0, 3].tolist(), [63, 127])
        self.assertEqual(_texture(mat, {}, cutoff=.8)[:, 0, 3].tolist(), [0, 255])
        self.assertEqual(_texture(mat, {}, cutoff=.5)[:, 0, 3].tolist(), [255, 255])

    def test_independent_sock_ignores_outfit_dye_exclusion(self):
        import numpy as np
        from dye_textures import fabric_albedo, upper_albedo
        from save_colors import fabric_inks
        fabric = np.array([[[.8, .8, .8, .75]]])
        mask = np.zeros_like(fabric)
        inks, override = fabric_inks(item("stocking", 1), {}, {}, False, [], False, True, True, {})
        self.assertTrue(override)
        fixed = upper_albedo(fabric, mask, np.array(inks), mask)
        self.assertEqual(fixed[0, 0, 0], fixed[0, 0, 1])
        dyed = fabric_albedo(fabric, inks[0])
        self.assertGreater(dyed[0, 0, 0], dyed[0, 0, 1])
        self.assertEqual(dyed[0, 0, 3], .75)
        _, override = fabric_inks(item("stocking", 0), {}, {}, False, [], False, True, True, {})
        self.assertFalse(override)

    def test_sock_catalogue_separates_worn_pairs_from_independent_sources(self):
        from wardrobe import sock_kind
        self.assertEqual(sock_kind("upper", "bdu_drs_001_03", "F100", False), "attached")
        self.assertEqual(sock_kind("lower", "bdl_mdn_001_03", "F100", False), "separate")
        for key in ("bdl_drs_004_06", "bdl_wnt_001_05", "bdl_idd_001_04"):
            self.assertIsNone(sock_kind("lower", key, "F200", False))
            self.assertEqual(sock_kind("lower", key, "F200", True), "separate")
        self.assertIsNone(sock_kind("upper", "bdu_drs_002_02", "F000", False))
        self.assertIsNone(sock_kind("shoes", "sho_socks", "F000", False))

    def test_stocking_extension_requires_saved_opt_in(self):
        from wardrobe_fit import extend_stockings
        for value in (None, False, "false", 1, "true"):
            self.assertFalse(extend_stockings({"studio_extend_socks": value}))
        self.assertFalse(extend_stockings(self.original))
        enabled = dict(self.original, studio_extend_socks=True)
        self.assertTrue(extend_stockings(self.apply({"sockL": item("stocking", 3)}, enabled)))
        self.assertFalse(dye_changes(enabled, dict(enabled, studio_extend_socks=False)))

    def test_transferred_hem_keeps_both_triangles_of_a_ring_together(self):
        from types import SimpleNamespace
        from wardrobe_fit import _within_hem
        a = SimpleNamespace(z=.636)
        b = SimpleNamespace(z=.673)
        for top, expected in ((.6537, False), (.656, True)):
            self.assertEqual(_within_hem([a, a, b], top), expected)
            self.assertEqual(_within_hem([a, b, b], top), expected)

    def test_only_transverse_uv_splits_require_plain_cuff_transfer(self):
        from types import SimpleNamespace
        from wardrobe_fit import _split_cuff

        class V(tuple):
            z = property(lambda self: self[2])
            length = property(lambda self: sum(n*n for n in self)**.5)

            def __sub__(self, other):
                return V(a-b for a,b in zip(self, other))

        a, b, c, d = (V(p) for p in ((0,0,.75), (.05,0,.75), (0,0,.72), (.05,0,.79)))
        sock = SimpleNamespace(vertices=[a,b,c,b,a,d], faces=[[0,1,2], [3,4,5]],
                               uv=[V((0,0))] * 6)
        self.assertFalse(_split_cuff(sock))
        sock.uv[3:] = [V((0,.5))] * 3
        self.assertTrue(_split_cuff(sock))
        sock.vertices = [a,c,b,c,a,d]  # The seam runs down the leg.
        self.assertFalse(_split_cuff(sock))

    def test_short_sock_replaces_the_old_raised_thigh_hem_before_local_fitting(self):
        from types import SimpleNamespace as NS
        from wardrobe_fit import _cuff_patch
        sock, skin = NS(top=.493), NS()
        owner = NS(find_armature=lambda: True)
        with patch("wardrobe_fit._split_cuff", return_value=True), \
             patch("wardrobe_fit.surface", return_value=skin), \
             patch("wardrobe_fit._match_cuff", return_value=object()) as match, \
             patch("wardrobe_fit._install_cuff", return_value={4, 5}):
            ids = _cuff_patch(None, owner, [], {0:"sock"}, 1, sock, None, "L", None, .755)
            self.assertEqual(ids, {4, 5})
            self.assertEqual(match.call_count, 1)
            self.assertGreater(sock.top + match.call_args.args[5], .755)
            match.reset_mock()
            match.side_effect = [None, object()]
            _cuff_patch(None, owner, [], {0:"sock"}, 1, sock, None, "L", None, .755)
            self.assertEqual(match.call_count, 2)
            self.assertLess(sock.top + match.call_args.args[5], .755)

    def test_short_sock_stripe_keeps_native_faces_and_animated_boundaries(self):
        try:
            from mathutils import Vector
            from mathutils.kdtree import KDTree
        except ImportError:
            self.skipTest("Requires Blender")
        from types import SimpleNamespace as NS
        from wardrobe_fit import LegSurface, _match_cuff, _split_cuff

        # One coarse strip on the leg, three on the sock and one above
        # the cuff. The stripe shares positions but has its own UV island.
        def ring(z):
            return [Vector((x, y, z)) for x, y in ((.06, 0), (.12, 0), (.09, .05))]

        faces = [(i, (i+1)%3, i+3) for i in range(3)]
        faces += [((i+1)%3, (i+1)%3+3, i+3) for i in range(3)]

        def section(levels):
            points, triangles, uv = [], [], []
            for j, (low, high) in enumerate(zip(levels, levels[1:])):
                points.extend(ring(low) + ring(high))
                triangles.extend([[6*j+i for i in f] for f in faces])
                uv.extend([Vector((0, .3*j, 0))] * 6)
            return LegSurface("test", None, triangles, points, uv, [Vector((0,1,0))]*len(points),
                              uv, [[("calf", 1.)]]*len(points), levels[-1], [(1,1,1,1)]*len(points))

        sock = section([.44, .475, .485, .49])
        skin = section([.4902, .53])
        self.assertTrue(_split_cuff(sock, sock.top-.06))
        self.assertFalse(_split_cuff(sock))
        world = ring(.4402) + ring(.5302)
        mesh = NS(polygons=[NS(vertices=f, material_index=0) for f in faces],
                  vertices=[NS(groups=[NS(group=0, weight=1.)]) for _ in world])
        owner = NS(data=mesh, vertex_groups=[NS(name="leg")],
                   find_armature=lambda: NS(data=NS(bones={"leg", "calf"})))

        def fit(sign=1):
            return _match_cuff(owner, world, {0:"skin"}, sign, (sock, skin), .06, .001)

        old, (fabric, knee), groups = fit()
        self.assertEqual([len(old), *map(len, groups)], [6, 18, 6])
        self.assertEqual(fabric.vertices[:3], world[:3])
        self.assertEqual(knee.vertices[-3:], world[-3:])
        self.assertEqual(fabric.vertices[-3:], knee.vertices[:3])
        self.assertEqual(fabric.weights[0], [("leg", 1.)])
        self.assertEqual(fabric.weights[6], [("calf", 1.)])
        self.assertEqual(fabric.uv, sock.uv)
        self.assertNotEqual(sock.vertices[0], world[0])
        self.assertIsNone(fit(-1))
        # Taking the sock off uses only the skin and retains the same seams.
        bare = section([.44, .49, .53])
        _, (leg,), _ = _match_cuff(owner, world, {0:"sock"}, 1, (bare,), .09, .001,
                                    exposed_top=.49)
        self.assertEqual(leg.vertices[:3], world[:3])
        self.assertEqual(leg.vertices[-3:], world[-3:])
        self.assertIsNone(_match_cuff(owner, world, {0:"sock"}, 1, (bare._replace(colors=[]),),
                                      .09, .001, exposed_top=.49))
        world[0].x += .02
        self.assertIsNone(fit())
        world[0].x -= .02
        mesh.polygons.pop()
        self.assertIsNone(fit())

    def test_lower_native_stocking_extends_only_on_its_long_side(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock
        from wardrobe_fit import dress_legs

        class Identity:
            def __matmul__(self, point):
                return point

        class Point(tuple):
            x = property(lambda self: self[0])
            z = property(lambda self: self[2])

        # One long side with an angular shorts seam and one ankle sock.
        verts, faces = [], []
        for sign, top in [(1, .816), (-1, .303)]:
            for mat, heights in [(0, (.2, top, top)), (1, (top, .914, .967))]:
                start = len(verts)
                verts.extend(NS(co=Point((sign * x, 0., z))) for x, z in zip((.06, .09, .11), heights))
                faces.append(NS(index=len(faces), material_index=mat,
                                vertices=range(start, start+3), loop_indices=range(start, start+3)))
        mesh = NS(vertices=verts, polygons=faces, uv_layers=NS(active=NS(data=[])),
                  materials=[NS(name="pair"), NS(name="skin")], update=Mock())
        obj = NS(type="MESH", matrix_world=Identity(), data=mesh, get={"bp_slot": "lower"}.get)
        app = {"lower": item("bdl_off_008_03"), "studio_extend_socks": False}
        with patch.dict("sys.modules", bpy=Mock()), patch("wardrobe_fit._sections", return_value={0:"sock", 1:"skin"}), \
                patch("wardrobe_fit.donor", return_value="pair"), \
                patch("wardrobe_fit.surface", return_value=NS(material="pair", top=.816)), \
                patch("wardrobe_fit._project") as project:
            dress_legs(NS(objects=[obj]), app, None, None, None)
            self.assertEqual([f.material_index for f in faces], [0, 1, 0, 1])
            app["studio_extend_socks"] = True
            dress_legs(NS(objects=[obj]), app, None, None, None)
            self.assertEqual([f.material_index for f in faces], [0, 0, 0, 1])
            project.assert_called_once()
            self.assertTrue(project.call_args.kwargs["fill"])

    def test_extension_follows_thigh_to_shorts_without_coloring_waist(self):
        from wardrobe_fit import _leg_panels
        a, b = (.05, 0, .755), (.08, 0, .812)
        c, d = (.08, .03, .914), (.12, .04, .967)
        panels = {0: (a, b, c), 1: (b, c, d), 2: (c, d, (.13, .05, 1.063)),
                  3: ((.1, 0, .92), (.1, .03, .91), (.12, .04, .99))}
        self.assertEqual(_leg_panels(panels), {0, 1})
        self.assertEqual(_leg_panels({}), set())

    def test_thigh_insert_requires_matching_leg_edge(self):
        from wardrobe_fit import _leg_panels
        a, b = (.06, .02, .863), (.11, 0, .884)
        panels = {0: (a, b, (.1, .02, .92)), 1: (b, (.1, .02, .92), (.11, 0, 1.014))}
        self.assertEqual(_leg_panels(panels, {a, b}), {0, 1})
        self.assertEqual(_leg_panels(panels, {b}), set())
        self.assertEqual(_leg_panels(panels, {(-.06, .02, .863), (-.11, 0, .884)}), set())

    def test_hem_extension_only_applies_to_long_stockings(self):
        from wardrobe_fit import stocking_height
        self.assertEqual(stocking_height(.508, True), .508)
        self.assertEqual(stocking_height(.755, False), .755)
        self.assertGreaterEqual(stocking_height(.755, True), .8845)
        self.assertEqual(stocking_height(.962, True), .962)
        self.assertFalse(dye_changes(self.original, dict(self.original, studio_extend_socks=True)))

    def test_wardrobe_foot_variant_respects_each_side(self):
        from player_parts import Part, stocking_mesh
        options = ("SK_CH_F000_sho_naked", "SK_CH_F000_sho_socks")
        native = {"upper": Part(("dress",), (), 0, -1, -1, [], uses_socks=True)}
        self.assertIsNone(stocking_mesh(options, native, {"sockL": item(""), "sockR": item("")}))
        self.assertEqual(stocking_mesh(options, native, {"sockL": item("")}), 1)
        self.assertEqual(stocking_mesh(options, {}, {"sockR": item("stocking")}), 1)
        self.assertIsNone(stocking_mesh(options, {}, {"sockR": item("")}))

    def test_validate(self):
        for invalid in ({"upper": item("other")}, {"ring": dict(item("band"), finger="wrist")},
                        {"ring": dict(item("band"), hand="left")}, {"sockL": item("stocking", -1)},
                        {"upper": item("dress", 1, 3)}, {"upper": dict(item("dress"), parts_color_s=5)},
                        {"earR": item("../asset")}, {"hair": item("")}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.apply(invalid)

    def test_mod_paths_match_component_boundaries(self):
        owners = {"/game/f000_bdu_001/texture/t": "tex", "/game/cp_ch_f000_bdu_001": "cp",
                  "/game/sk_ch_f000_bdu_001_hl_": "model", "/game/f000_bdu_001_02/t": "other"}
        self.assertEqual(mod_owners("CP_CH_F000_bdu_001", owners), ["cp", "model", "tex"])

    def test_preview_dye_budget_does_not_affect_exports(self):
        from dye_textures import dye_size
        for size, expected in (((2048, 2048), (512, 512)), ((1024, 2048), (256, 512)),
                               ((256, 128), (256, 128)), ((4096, 1), (512, 1))):
            self.assertEqual(dye_size(*size, preview=True), expected)
            self.assertEqual(dye_size(*size), size)

    def test_preview_filter_preserves_mask_coverage_and_source(self):
        import numpy as np
        from dye_textures import preview_filter
        data = np.zeros((2048, 1024, 4), np.float32)
        data[::2, ::2, 0] = 1
        data[:, ::2, 3] = 1
        reduced = preview_filter(data, 256, 512)
        self.assertEqual(reduced.shape, (512, 256, 4))
        np.testing.assert_equal(reduced[..., 0], .25)
        np.testing.assert_equal(reduced[..., 3], .5)
        self.assertEqual(data[0, 0, 0], 1)
        self.assertEqual(data[0, 1, 3], 0)

    def test_resources(self):
        labels = json.loads((ROOT/"studio-text.json").read_text())
        layout = (ROOT/"wardrobe.xaml").read_text()
        ElementTree.fromstring(layout)
        script = (ROOT/"wardrobe.ps1").read_text(encoding="utf-8-sig")
        keys = set(re.findall(r"DynamicResource T\.(\w+)", layout))
        keys.update(re.findall(r"\bTr '([^']+)'", script))
        self.assertFalse(keys - labels.keys())
        files = set((ROOT/"release-files.txt").read_text().splitlines())
        self.assertTrue({"wardrobe.xaml", "wardrobe.ps1", "wardrobe.py", "wardrobe_fit.py",
                         "wardrobe_turn.py", "WardrobeTurn.cs"} <= files)


class WardrobeMetadataTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pack = self.root / "独立安装" / "data" / "pack"
        self.save = self.pack.parent / "state" / "test.json"
        self.paks = self.root / "game" / "Content" / "Paks"
        self.row = dict(equipable_gender=3, costume_parts_name="skirt", name=7, id=21,
                        icon_name="UI_Icon_21", protector_category=4)
        self.write(ITEM_TABLE, [None, {}, dict(self.row, equipable_gender=2), self.row])
        self.write("zh_texts.json", [{"name": "costume_text", "texts": [{"id": "7", "text": "短裙"}]}])

    def write(self, name, rows):
        path = self.pack / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows), encoding="utf-8-sig")

    def test_pack_beside_save_and_manual_root(self):
        with patch.dict("os.environ", {"BP_WARDROBE_PACK": str(self.root / "gone")}):
            rows, folder = local_items(self.paks, 1, 0, self.save)
        self.assertEqual(folder, str(self.pack))
        self.assertEqual(rows, [("skirt", "短裙", "", 0, 0, [])])
        for path in (self.pack, self.pack.parent, self.pack.parent.parent):
            self.assertEqual(local_items(self.paks, 1, 0, explicit=path), (rows, folder))
        self.assertEqual(local_items(self.paks, 1, 0, self.save, self.paks), ([], ""))
        with patch.dict("os.environ", {"BP_WARDROBE_PACK": folder}):
            self.assertEqual(local_items(self.paks, 1, 0), (rows, folder))

    def test_text_and_icon_fallbacks_are_independent(self):
        self.write("ja_texts.json", [{"name": "costume_text", "texts": 1},
                                     {"name": "costume_text", "texts": [{"id": 8, "text": "別"}]}])
        icon = self.pack / "item_icons/UI/Icon/Costume/Lower/UI_Icon_21.png"
        icon.parent.mkdir(parents=True)
        icon.touch()
        for index in (None, {"3:21": "lost.png"}, []):
            if index is not None:
                self.write("item_icons/index.json", index)
            self.assertEqual(read_items(self.pack, 1, 1)[0][1:3], ("短裙", str(icon.resolve())))
        (self.pack / "zh_texts.json").unlink()
        self.assertEqual(read_items(self.pack, 1, 0)[0][1:3], ("", str(icon.resolve())))
        icon.unlink()
        (self.pack / "outside.png").touch()
        self.write("item_icons/index.json", {"3:21": r"..\outside.png"})
        self.assertEqual(read_items(self.pack, 1, 0)[0][2], "")
        self.assertEqual(local_items(self.paks, 1, 0, explicit=self.pack), ([], ""))

    def test_socks_display_garment_without_equipping_it(self):
        for language, badge in enumerate(("袜子", "靴下", "Socks")):
            items, attached = wardrobe_items(
                {"skirt": "CP_CH_Skirt", "dress": "CP_CH_Dress"},
                {"skirt": "lower", "dress": "upper"},
                [("SKIRT", "短裙", "skirt.png", 0, 0, ["Shoes"])],
                "F100", {"skirt", "dress"}, {}, language)
            self.assertCountEqual(attached, ["skirt", "dress"])
            socks = [r for r in items if r["slot"].startswith("sock")]
            self.assertEqual([r["slot"] for r in socks], ["sockL", "sockR"])
            for row in socks:
                self.assertEqual((row["key"], row["sourceName"], row["name"], row["icon"], row["occupies"]),
                                 ("skirt", "短裙", badge + " · 短裙", "skirt.png", []))

    def test_alias_uses_same_variant_and_preserves_real_ids(self):
        items, _ = wardrobe_items(
            {"a": "winter", "b": "winter", "udp_c": "pants", "udu_c": "top", "none": "missing"},
            {"a": "lower", "b": "lower", "udp_c": "underwear", "udu_c": "underwear_upper", "none": "hat"},
            [("a", "染色", "red.png", 2, 5, []), ("b", "", "", 2, 5, []),
             ("a", "冬装", "winter.png", 0, 0, []), ("udw_c", "内搭", "set.png", 0, 0, [])],
            "F100", set(), {}, 0)
        rows = {(i["key"], i["color"], i["material"]): (i["name"], i["icon"]) for i in items}
        self.assertEqual(rows["b", 0, 0], ("冬装", "winter.png"))
        self.assertEqual(rows["b", 2, 5], ("染色", "red.png"))
        self.assertEqual(rows["udu_c", 0, 0], ("内搭", "set.png"))
        self.assertEqual(rows["none", 0, 0], ("帽子 001", ""))


class WardrobeMeshTest(unittest.TestCase):
    def test_exact_packages_and_alternative_meshes(self):
        from wardrobe import listed_packages, missing_meshes
        lines = [b"Loading package: /Game/Lower/SK_CH_missing.uasset Ver: 522",
                 b"/Game/Elsewhere/SK_CH_missing.uasset\r\n",
                 b"\\Game\\Lower\\SK_CH_other.uasset", b"0 100 400 SkeletalMesh SK_CH_wrong"]
        inventory = {"sk_ch_": listed_packages(lines, "sk_ch_"), "sm_ch_": set()}
        self.assertEqual(inventory["sk_ch_"], {"/game/elsewhere/sk_ch_missing", "/game/lower/sk_ch_other"})
        missing = "/Game/Lower/SK_CH_missing"
        other = "/Game/Lower/SK_CH_other.SK_CH_shared"
        definitions = {"CP_absent": (missing,), "CP_choice": (missing, None, other),
                       "CP_alias": (other,), "CP_accessory": ("/Game/SM_CH_missing",),
                       "CP_mod": ("/Game/MOD/SK_custom",), "CP_hidden": (None,)}
        self.assertEqual(missing_meshes(definitions, inventory), {"CP_absent": [missing.lower()]})
        self.assertEqual(missing_meshes(definitions, {}), {})

    def test_inventory_failure_does_not_hide_or_cache(self):
        from wardrobe import unavailable_parts
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            with patch("wardrobe.scan_meshes", side_effect=[None, {"cp": ["/game/sk_ch_x"]}]) as scan:
                def check():
                    return unavailable_parts(__file__, root, root, {}, {"key": "CP"})
                self.assertEqual(check(), {})
                self.assertEqual(check(), {"key": "CP"})
                self.assertEqual(check(), {"key": "CP"})
                self.assertEqual(scan.call_count, 2)
                with patch.dict("paths.MODS.owners", {"game/sk_ch_x": "replacement.pak"}):
                    self.assertEqual(check(), {})
                (root / "game").mkdir()
                (root / "game/sk_ch_x.gltf").touch()
                self.assertEqual(check(), {})

    def test_same_key_different_body_uses_its_own_model(self):
        from wardrobe import unavailable_parts
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            with patch("wardrobe.scan_meshes", return_value={"cp_f": ["/game/sk_ch_absent"]}):
                for cp in ("CP_F", "CP_M"):
                    unavailable = unavailable_parts(__file__, root, root, {}, {"pants": cp})
                    self.assertEqual(bool(unavailable), cp == "CP_F")
