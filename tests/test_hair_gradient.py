import math
import unittest
from unittest.mock import patch

import numpy as np

from bp_lighting.hair_gradient import HairGradient, height_ramp


class HairGradientTests(unittest.TestCase):
    def test_material_chain_overrides_repeat_phase_and_bundle_height(self):
        master = "{ Value=4, Name=HairPatternRepeat, Group=None }"
        parent = "ParameterInfo = { Name=HairPatternOffset }\nParameterValue = -0.125"
        instance = ("ParameterInfo = { Name=HairPatternRepeat }\nParameterValue = 2\n"
                    "ParameterInfo = { Name=BundleHairGradationHeightOffset }\nParameterValue = -2.5")
        with patch("bp_lighting.materials.material_chain", return_value=[instance, parent, master]) as chain:
            mapping = HairGradient.from_material("bundle.001", 167, 19.5)
            self.assertEqual(mapping, HairGradient(167, 19.5, -2.5, 2, -.125))
            chain.assert_called_with("bundle.001")
        with patch("bp_lighting.materials.material_chain", return_value=[]):
            self.assertEqual(HairGradient.from_material("main", 170, 15), HairGradient(170, 15))

    def test_pattern_repeats_clockwise_with_phase_applied_after_scaling(self):
        # One bright texel centred at U=1/8 in each copy of the mask.
        mask = np.array([[1., 0., 0., 0.]])
        for repeat in (2, 4, 8):
            angles = np.arange(4 * repeat) * (math.tau / (4 * repeat))
            plane = np.column_stack((np.sin(angles), np.cos(angles)))
            mapping = HairGradient(170, 15, repeat=repeat, offset=.375)
            values = mapping.sample(mask, np.full(len(plane), 170.), plane)
            np.testing.assert_allclose(values, np.tile([0, 1, 0, 0], repeat), atol=1e-12)

    def test_angle_cut_and_vertical_clamp(self):
        plane = np.array([[1e-9, -1], [-1e-9, -1], [0, 1], [0, 1]])
        mask = np.array([[0., .2], [.6, 1.]])
        result = HairGradient(170, 15).sample(mask, np.array([170, 170, 200, 140]), plane)
        np.testing.assert_allclose(result, [.45, .45, .1, .8])

    def test_height_moves_center_and_range_only_changes_width(self):
        curve = np.array([0., 1.])
        for height, span, offset in ((170, 15, 0), (165, 9, 0), (171.5, 19.5, -2.5)):
            mapping = HairGradient(height, span, offset)
            z = height + offset + np.array([-.25, 0, .25]) * span
            expected = [1, .5, 0]
            np.testing.assert_allclose(mapping.sample(curve, z), expected)
            np.testing.assert_allclose(mapping.sample(curve[:, None], z, np.ones((3, 2))), expected)
        np.testing.assert_allclose(HairGradient(170, 0).sample(curve, np.array([169, 171])), [1, 0])

    def test_baked_negative_uv_island_wraps_and_preserves_zero_coverage(self):
        prim = dict(material=0, attributes={"POSITION": 0, "TEXCOORD_0": 1}, indices=2)
        doc = dict(meshes=[dict(primitives=[prim])], materials=[dict(name="hair")])
        arrays = [np.array([[0., 1.6, .1], [0., 1.6, .1], [0., 1.8, .1], [0., 1.8, .1]]),
                  np.array([[-.75, 1.], [-.25, 1.], [-.25, 0.], [-.75, 0.]]),
                  np.array([0, 1, 2, 0, 2, 3])]
        with patch("bp_character.face_surface.load", return_value=(doc, None)), patch(
                "bp_character.face_surface.array", side_effect=lambda d, b, i: arrays[i]):
            baked = height_ramp("mesh", "hair", 8, 4, HairGradient(170, 10), np.array([[0.], [1.]]))
        np.testing.assert_allclose(baked[:2, 1:7], 1, atol=1e-6)
        np.testing.assert_allclose(baked[2:], 0, atol=1e-6)
        np.testing.assert_array_equal(baked[:, [0, 7]], 0)


if __name__ == "__main__":
    unittest.main()
