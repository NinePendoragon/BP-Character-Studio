import unittest

import numpy as np

from eyelid_fit import upper_lid_shading


class EyelidShadingTest(unittest.TestCase):
    def test_backed_upper_lid_only(self):
        # Three detached islands with identical projected positions. Only the
        # nearby upper lid is an expression layer backed by continuous skin.
        xy = np.array([[.001, .001], [.002, .001], [.001, .002]])
        points = np.vstack(([[0, 0, 0], [.01, 0, 0], [0, .01, 0]],
                            *(np.column_stack((xy, np.full(3, z))) for z in (.001, .012, .002))))
        values = {
            "POSITION": points.copy(),
            "NORMAL": np.repeat([[1., 0., 0.]], 12, axis=0),
            "JOINTS_0": np.repeat([[1, 2, 0, 0]], 12, axis=0),
            "WEIGHTS_0": np.repeat([[128, 127, 0, 0]], 12, axis=0),
        }
        values["NORMAL"][:3] = [0, 0, 1]
        values["JOINTS_0"][:3, 0] = 0
        values["JOINTS_0"][9:, 0] = 3
        names = ["L_eyelid_down1", "L_eyerush_root", "L_eyerush_mid", "L_cheek"]
        normals = values["NORMAL"].copy()
        mask = upper_lid_shading(values, np.arange(12), names)
        np.testing.assert_array_equal(np.flatnonzero(mask), [3, 4, 5])
        np.testing.assert_array_equal(values["NORMAL"][3:6], [[0, 0, 1]] * 3)
        np.testing.assert_array_equal(values["NORMAL"][mask == 0], normals[mask == 0])
        np.testing.assert_array_equal(values["POSITION"], points)
