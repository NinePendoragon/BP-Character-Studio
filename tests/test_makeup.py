import unittest
from unittest.mock import MagicMock, patch

from bp_character.makeup import layers, swatch_index
from bp_character.makeup_mapping import Mapping, MakeupRow
from bp_lighting.toon_lighting import lip_highlight


class MakeupTests(unittest.TestCase):
    def setUp(self):
        self.scar = {"parts_name": "f_cnd_01_003", "parts_color_id": 0, "parts_color_v": 6}
        self.table = {"f_cnd_01_003": MakeupRow("/Game/Condition", Mapping(True, .045))}
        self.colors = [((i/64, .5, .25), {}) for i in range(64)]

    def test_condition_only_uses_own_swatch_and_projection(self):
        appearance = {"makeup_condition": self.scar, "skin": {"parts_color_id": 6}}
        self.assertEqual(list(layers(appearance, [], self.table, self.colors)),
                         [("Condition", "/Game/Condition", self.colors[6][0], False, Mapping(True, .045))])
        self.assertEqual(swatch_index({"parts_color_id": 8, "parts_color_v": 6}), 62)
        self.assertIsNone(swatch_index({"parts_color_id": 9}))
        self.assertIsNone(swatch_index({"parts_color_id": 0, "parts_color_v": 7}))

    def test_uv_scar_mirror_and_layer_order(self):
        s = dict(self.scar, parts_name="M_CND_01_009", parts_mirror=1)
        a = {"makeup_condition": s}
        db = {"m_cnd_01_009": MakeupRow("/Game/Scar", Mapping())}
        for slot in ("paint1", "paint2", "lip"):
            a["makeup_"+slot] = {"parts_name": slot, "parts_color_id": 0}
            db[slot] = MakeupRow("/Game/"+slot, Mapping())
        with patch("bp_character.makeup.row_color", return_value=(1,0,0)) as eye:
            result = list(layers(a, [], db, self.colors))
        self.assertEqual([r[0] for r in result], ["Condition","Paint1","Paint2","Lip"])
        self.assertEqual(result[0][3:], (True, Mapping()))
        self.assertEqual(eye.call_count, 3)

    def test_defaults_and_missing_scar_palette(self):
        with patch("bp_character.makeup.warn") as warning:
            self.assertEqual(list(layers({"makeup_condition":{"parts_name":"cnd_def"}}, [], {})), [])
            warning.assert_not_called()
            self.assertEqual(list(layers({"makeup_condition":self.scar}, [], self.table)), [])
            warning.assert_called_once()

    def test_lip_gloss_switch_uses_existing_face_mask_only(self):
        from collections import defaultdict
        tree, shader = MagicMock(), MagicMock()
        shader.inputs = defaultdict(MagicMock)
        mask = MagicMock(type="TEX_IMAGE", label="BP Specular mask")
        tree.nodes.__iter__.return_value = [mask]
        strength = shader.inputs["Emission Strength"]
        strength.is_linked = False
        level = shader.inputs["Specular IOR Level"]
        mask.image.name = "F001_body_upper_SP.tga"
        lip_highlight(tree, shader, False)
        tree.links.remove.assert_not_called()
        mask.image.name = "F000_fac_00_SP.tga"
        lip_highlight(tree, shader, True)
        tree.links.new.assert_called_once_with(level.links[0].from_socket, strength)
        lip_highlight(tree, shader, False)
        tree.links.remove.assert_called_once_with(level.links[0])
        self.assertEqual(level.default_value, 0)
