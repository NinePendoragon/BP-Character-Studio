import unittest

import numpy as np

from eyelid_fit import upper_lid_shading
from face_seams import match_nose_patch_rim


class NosePatchShadingTest(unittest.TestCase):
    def test_only_the_backed_patch_rim_inherits_skin_normals(self):
        points = np.float32([[0, 0, 0], [.02, 0, 0], [0, .02, 0],
                             [.002, .002, .0005], [.008, .002, .0005],
                             [.002, .008, .0005], [.004, .004, .0006]])
        faces = np.array([[0, 1, 2], [3, 4, 6], [4, 5, 6], [5, 3, 6]])
        normals = np.float32([[0, 0, 1]] * 3 + [[0, .6, .8]] * 4)
        colors = np.ones((7, 4), np.float32)
        colors[3:, 2] = 0
        for gap, expected in ((0, 3), (.01, 0)):
            verts = points.copy()
            verts[6, 2] += gap
            work = normals.copy()
            self.assertEqual(match_nose_patch_rim(
                {"POSITION": verts, "NORMAL": work, "_BP_FACE_COLOR": colors}, faces), expected)
            np.testing.assert_array_equal(work[:3], normals[:3])
            np.testing.assert_array_equal(work[6], normals[6])
            np.testing.assert_array_equal(work[3:6], normals[:3] if expected else normals[3:6])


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
