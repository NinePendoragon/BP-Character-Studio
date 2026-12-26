import unittest

import numpy as np

from bp_character.eyelid_fit import upper_lid_shading
from bp_character.face_seams import match_nose_patch_rim


class NosePatchShadingTest(unittest.TestCase):
    def test_only_the_backed_patch_rim_inherits_skin_normals(self):
        points = np.float32([[0, 0, 0], [.02, 0, 0], [0, .02, 0],
                             [.002, .002, .0005], [.008, .002, .0005],
                             [.002, .008, .0005], [.004, .004, .0006]])
        faces = np.array([[0, 1, 2], [3, 4, 6], [4, 5, 6], [5, 3, 6]])
        normals = np.float32([[0, 0, 1]] * 3 + [[0, .6, .8]] * 4)
        colors = np.ones((7, 4), np.float32)
        colors[3:, 2] = 0
        for rim, center, expected in ((.0005, .0006, 3), (-.000029, .0006, 3),
                                      (-.0001, .0006, 0), (.0005, -.000029, 0),
                                      (.0005, .0106, 0)):
            verts = points.copy()
            verts[3, 2] = rim
            verts[6, 2] = center
            work = normals.copy()
            coverage = np.zeros(len(work), np.float32)
            self.assertEqual(match_nose_patch_rim(
                {"POSITION": verts, "NORMAL": work, "_BP_FACE_COLOR": colors}, faces, coverage=coverage), expected)
            np.testing.assert_array_equal(coverage[:3], 0)
            np.testing.assert_array_equal(coverage[3:], 1 if expected else 0)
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

    def test_uv_split_lid_touching_skin_at_a_single_position(self):
        # One lash control per half. Only the full shared edge should bring
        # those controls together, even with separate UV vertices.
        points = np.float32([[0, 0, 0], [.01, 0, 0], [0, .01, 0],
                             [0, 0, 0], [.002, 0, .001], [0, .002, .001],
                             [0, .002, .001], [.002, 0, .001], [.002, .002, .001]])
        for bone in ("L_eyeblow_c", "L_eyelid_side2", "L_eyelash_up1", "L_iris",
                     "L_eye_highlight1", "R_iris", "L_cheek"):
            with self.subTest(bone=bone):
                names = ["L_eyelid_down1", "L_eyerush_root", "L_eyerush_mid", bone]
                values = {
                    "POSITION": points.copy(),
                    "NORMAL": np.float32([[0, 0, 1]] * 3 + [[1, 0, 0]] * 6),
                    "JOINTS_0": np.repeat(np.arange(3), 3)[:, None],
                    "WEIGHTS_0": np.full((9, 1), 254),
                    "JOINTS_1": np.full((9, 1), 3),
                    "WEIGHTS_1": np.ones((9, 1)),
                }
                mask = upper_lid_shading(values, np.arange(9), names)
                accepted = bone not in ("R_iris", "L_cheek")
                np.testing.assert_array_equal(mask, [0]*3 + [int(accepted)]*6)
                np.testing.assert_array_equal(values["POSITION"], points)
                expected = [0, 0, 1] if accepted else [1, 0, 0]
                np.testing.assert_array_equal(values["NORMAL"][3:], [expected]*6)
