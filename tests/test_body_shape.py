import unittest

from body_shape import bone_scales


class PectoralBindingTests(unittest.TestCase):
    def test_bust_uses_terminal_skin_bones_on_both_sides(self):
        # Two F100 chest rows affect complementary local axes.
        def row(axis, low, high):
            return dict(BoneID="L_Pectoral_OPT002", ScaleType=axis,
                        MinValue=low, DefaultValue=0.30, MaxValue=high)
        group = dict(GroupName="胸囲", DefaultSliderValue=0.5,
                     PartsList=[row("YZ_Scale", 0.25, 1.5), row("X_Scale", 0.25, 1.6)])
        for value, expected in [(0, [0.25]*3), (0.5, [0.30]*3), (1, [1.6, 1.5, 1.5])]:
            with self.subTest(value=value):
                _, scales = bone_scales([group], [0.5, 0.5, value])
                self.assertEqual(set(scales), {"L_Pectoral_OPT003", "R_Pectoral_OPT003"})
                for factors in scales.values():
                    for actual, target in zip(factors, expected):
                        self.assertAlmostEqual(actual, target)
