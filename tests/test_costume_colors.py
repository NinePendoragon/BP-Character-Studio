"""Costume color regression tests with synthetic UE4 rows and material instances."""
import colorsys
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from bp_lighting import materials
from bp_assets import paths
from bp_assets.part_presets import _palette, _color_list, _variant_ref, fname, load_part_presets
from bp_lighting.save_colors import authored_colors, costume_inks, garment_region


WHITE = (1., 1., 1.)
INKS = [(0.5, 0.25, 0.25), (0., 0., 1.), (0., 1., 0.), (1., 0., 0.)]
NAMES = ["None", "ColorList", "Name", "StrProperty", "StructProperty", "IsValid",
         "BoolProperty", "LinearColor", "BaseColor1", "BaseColor2", "BaseColor3", "BaseColor4"]


def color_fields(rows):
    def tag(name, kind, data, extra=b""):
        return (fname(NAMES, name) + fname(NAMES, kind) + struct.pack("<ii", len(data), 0)
                + extra + b"\0" + data)

    payload = bytearray()
    for label, valid, colors in rows:
        payload.extend(tag("IsValid", "BoolProperty", b"", bytes([valid])))
        if label is not None:
            raw = label.encode() + b"\0" if label else b""
            payload.extend(tag("Name", "StrProperty", struct.pack("<i", len(raw)) + raw))
        for index, rgb in enumerate(colors, 1):
            payload.extend(tag("BaseColor" + str(index), "StructProperty", struct.pack("<4f", *rgb, 1.),
                               fname(NAMES, "LinearColor") + bytes(16)))
        payload.extend(fname(NAMES, "None"))
    data = struct.pack("<i", len(rows)) + tag("ColorList", "StructProperty", payload, bytes(24))
    return {"ColorList": ("ArrayProperty", data)}


class CostumeColors(unittest.TestCase):
    def test_empty_fstrings_keep_their_index_across_disabled_and_incomplete_rows(self):
        fields = color_fields([("", True, [WHITE]*4), ("", True, INKS), ("", False, INKS),
                               (None, True, INKS), ("", True, INKS[:3]), ("Extra1", True, INKS)])
        result = _palette(NAMES, fields)
        self.assertEqual(result, {"Default": [WHITE]*4, "Color1": INKS, "Color3": INKS, "Extra1": INKS})

    def test_external_indexed_colors_replace_legacy_named_colors(self):
        local = color_fields([("Default", True, INKS), ("Color1", True, [WHITE]*4)])
        local["ColorListAsset"] = ("ObjectProperty", struct.pack("<i", -1))
        remote = color_fields([("", True, [WHITE]*4), ("", True, INKS)])
        with tempfile.TemporaryDirectory() as folder, patch("bp_assets.part_presets.extract",
                side_effect=[{"CP": "cp"}, {"CL": "cl"}]), patch("bp_character.body_shape.import_name", return_value="CL"), \
                patch("bp_assets.part_presets._asset_fields", side_effect=[(None, NAMES, local), (None, NAMES, remote)]):
            data = load_part_presets({}, Path(folder), "", None, {"upper": "CP"})
        self.assertEqual(data["upper"]["Color1"], INKS)

    def test_material_id_selects_matching_color_list_and_material_set(self):
        names = ["None", "/Game/Character/ColorList/CL_Alt.CL_Alt", "/Game/Character/Material/MS_Alt.MS_Alt"]
        fields = {"ColorListAsset": ("ObjectProperty", struct.pack("<i", -1))}
        for i, key in enumerate(("MaterialColorListAsset", "MaterialSetList"), 1):
            fields[key] = ("ArrayProperty", struct.pack("<i", 2) + bytes(12) + fname(names, names[i]) + bytes(4))
        with patch("bp_character.body_shape.import_name", return_value="CL_Base"):
            self.assertEqual(_color_list(None, names, fields, 0), "CL_Base")
            self.assertEqual(_color_list(None, names, fields, 1), "CL_Alt")
        self.assertEqual(_variant_ref(names, fields, "MaterialSetList", 1), names[2].split(".")[0])
        with self.assertRaises(ValueError):
            _variant_ref(names, fields, "MaterialSetList", -1)

    def test_adjustments_independent_zero_unchanged_and_trim_preserved(self):
        ranges = [(0., 0., 0., 0.), (0.1, 0.7, 0.2, 0.9)]
        for s, v, expected in [(0, 0, (0.5, 0.5)), (-4, 0, (0.1, 0.5)), (0, 4, (0.5, 0.9)),
                               (2, -4, (0.55, 0.2)), (4, 4, (0.7, 0.9))]:
            result = costume_inks(dict(parts_color_id=1, parts_color_s=s, parts_color_v=v),
                                  {}, INKS, True, ranges)
            _, sat, val = colorsys.rgb_to_hsv(*result[0])
            self.assertAlmostEqual(sat, expected[0])
            self.assertAlmostEqual(val, expected[1])
            self.assertEqual(result[1:], INKS[:0:-1])

    def test_variant_binding_inherits_only_missing_properties_and_is_scoped(self):
        with tempfile.TemporaryDirectory() as folder, patch("bp_lighting.materials.CACHE", Path(folder)):
            root = Path(folder)
            self.addCleanup(paths.material_dirs.clear)
            mesh = root / "Model/garment.gltf"
            parent = root / "Game/Character/Creation/F000/Upper/Base.props.txt"
            parent.parent.mkdir(parents=True)
            variant = root / "Alt"
            def props(red, tex):
                return (f"Name=BaseColor_Black }} ParameterValue = {{ R={red}, G=0, B=0 }}\n"
                        f"ParameterInfo = {{ Name={tex} }} ParameterValue = Texture2D'/Game/{tex}.{tex}'\n")
            for key in ("BaseColorTexture", "IdMask"):
                (root / "Game" / (key + ".tga")).touch()
            parent.write_text(props(1, "IdMask") + "Name=BaseColor_Red } ParameterValue = { R=0, G=1, B=0 }")
            variant.with_suffix(".props.txt").write_text(
                "Parent = MaterialInstanceConstant'/Game/Character/Creation/F000/Upper/Base.Base'\n" +
                props(0.5, "BaseColorTexture"))
            paths.bind_material(root, "Fabric.001", mesh, variant=variant)
            self.assertEqual(set(materials.textures("Fabric.001")), {"Base Color", "Dye mask"})
            self.assertEqual(authored_colors("Fabric.001"), {"Black": (0.5, 0, 0), "Red": (0, 1, 0)})
            self.assertIsNone(paths.material_asset(root, "Fabric", ".props.txt"))

    def test_edel_outer_panel_uses_the_selected_upper_dye(self):
        part = "bdu_pkt_001_06"
        mesh = "SK_CH_F000_bdu_pkt_001_06"
        outer = "M_CH_F000_bdu_pkt_001_076_out"
        for name in (outer, outer + ".001", "M_CH_F000_bdu_pkt_001_06"):
            self.assertEqual(garment_region("upper", name, part, mesh), "main")
        self.assertIsNone(garment_region("upper", outer, "bdu_pkt_001_05", mesh))
        self.assertIsNone(garment_region("upper", outer, part, mesh.replace("F000", "M000")))
        self.assertIsNone(garment_region("lower", outer, part, mesh))
        self.assertIsNone(garment_region("upper", outer.replace("076", "086"), part, mesh))

    def test_dye_only_owned_garment_panels(self):
        for suffix in ("", "_out", "_outer.001", "_A", "_B.002"):
            self.assertEqual(garment_region("upper", "M_CH_F000_bdu_test" + suffix, "bdu_test"), "main")
        for region, prefix in (("lower", "bdl"), ("gloves", "glv"), ("shoes", "sho")):
            name = "M_CH_F000_" + prefix + "_test_out"
            self.assertIsNone(garment_region("upper", name, "bdu_test"))
            self.assertEqual(garment_region("upper", name, "bdu_test", occupied={region}), "main")
        self.assertEqual(garment_region("lower", "M_CH_F000_bdl_test_socks", "bdl_test"), "stocking")
        self.assertEqual(garment_region("shoes", "M_CH_F000_sho_test_hl_", "sho_test"), "main")
        self.assertIsNone(garment_region("lower", "M_CH_F000_bdl_test_spats", "bdl_test"))
        self.assertEqual(costume_inks({"parts_color_id": 1}, {"Red": INKS[3]}, INKS, False),
                         [WHITE, INKS[3], WHITE, WHITE])
