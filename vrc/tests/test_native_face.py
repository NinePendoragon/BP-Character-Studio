import unittest

import numpy as np

from vrc.native_face import face_mapping, recover_opaque_uvs


class NativeFaceTest(unittest.TestCase):
    def test_ids_survive_a_material_split_and_skip_the_body(self):
        neutral = np.array([[0,0,0],[1,0,0],[0,1,0],[0,0,1]], dtype=float)
        axes = np.array([[.8,0,0],[0,0,.8],[0,-.8,0]])
        ids = np.array([0,4,2,3,1,4])
        target = neutral[ids - 1] @ axes + [0,3,-1]
        target[0] = 1000
        selected, source, actual = face_mapping(ids, target, neutral)
        np.testing.assert_array_equal(source, ids[selected]-1)
        np.testing.assert_allclose(actual, axes, atol=1e-9)
        target[-1] += .01
        with self.assertRaises(ValueError):
            face_mapping(ids, target, neutral)

    def test_fit_preserves_an_already_displaced_outline(self):
        neutral = np.array([[0,0,0],[1,0,0],[0,1,0],[0,0,1],[.1,.2,.3]])
        target = neutral.copy()
        target[4,2] += .003
        selected, source, axes = face_mapping(np.arange(1,6), target, neutral,
                                             np.array([False,False,False,False,True]))
        np.testing.assert_equal(source, np.arange(5))
        np.testing.assert_equal(selected, source)
        np.testing.assert_allclose(axes, np.eye(3), atol=1e-9)

    def test_opaque_lid_recovers_inside_its_own_material(self):
        alpha = np.ones((64,64))
        alpha[:32,:32] = 0
        missing = [[.1,.1],[.1,.2],[.11,.15]]
        donor = [[.6,.7],[.8,.7],[.6,.8]]
        atlas = np.array([missing, donor, missing])
        native = np.array([donor, donor, donor])
        new = recover_opaque_uvs(atlas, native, alpha, [np.array([0,1])])
        self.assertTrue(np.all(new[0] >= .6))
        np.testing.assert_equal(new[1:], atlas[1:])

    def test_collapsed_lid_gets_a_disjoint_chart_before_baking(self):
        from vrc.native_face import allocate_face_charts
        uv = np.array([[[.1,.1],[.1,.1],[.1,.1]], [[0.,0.],[1.,0.],[0.,1.]]])
        result = allocate_face_charts(uv, np.array([True,False]), 4096)
        self.assertGreaterEqual(result[0,:,1].min() - result[1,:,1].max(), 4/4096)
        edges = (result[0,1:] - result[0,0])*4096
        self.assertAlmostEqual(abs(np.linalg.det(edges)), 256.)
        self.assertTrue(np.all((0 <= result) & (result <= 1)))

    def test_palette_taps_stay_on_opaque_surface_near_an_island_boundary(self):
        from vrc.native_face import face_corner_palette
        pixels = np.zeros((32,32,4))
        pixels[8:24,8:24,:3] = [.2,.3,.4]
        triangles = np.array([[[.25,.25],[.75,.25],[.25,.75]]])
        expected = np.tile([.2,.3,.4], (1,3,1))
        np.testing.assert_allclose(face_corner_palette(triangles, pixels), expected)
        np.testing.assert_allclose(face_corner_palette(triangles, pixels, byte_srgb=True),
                                   np.tile([.03310477,.07323896,.13286832], (1,3,1)), atol=1e-7)

    def test_rotation_updates_normals_even_at_a_stationary_control_point(self):
        from vrc.native_face import FaceSurface
        surface = FaceSurface.__new__(FaceSurface)
        surface.root = 0
        surface.nodes = [{"name": "brow"}]
        surface.local = surface.inverse = np.eye(4)[None]
        surface.joints = [0]
        surface.indices = np.zeros((1,1), dtype=int)
        surface.weights = np.ones((1,1))
        surface.positions = np.array([[0.,0.,0.,1.]])
        surface.normals = np.array([[1.,0.,0.]])
        turn = np.eye(4)
        turn[:2,:2] = [[0,-1],[1,0]]
        pose = {"brow": turn}
        np.testing.assert_equal(surface.evaluate({}), surface.evaluate(pose))
        np.testing.assert_allclose(surface.posed_normals(pose, np.eye(3)), [[0.,1.,0.]])

    def test_face_skin_uses_extra_influences_and_original_inverse_bind(self):
        from vrc.native_face import FaceSurface
        def translated(x):
            matrix = np.eye(4)
            matrix[0,3] = x
            return matrix
        surface = FaceSurface.__new__(FaceSurface)
        surface.root = 0
        surface.nodes = [{"name":"root", "children":[1]}, {"name":"lip"}]
        surface.local = np.stack([translated(1), translated(2)])
        surface.joints = [0,1]
        surface.inverse = np.stack([translated(-1), translated(-2)])
        surface.positions = np.array([[1.,0,0,1]])
        surface.weights = np.array([[.25,.20,.20,.15,.10,.05,.04,.01]])
        surface.indices = np.array([[0,0,0,0,1,1,1,1]])
        np.testing.assert_allclose(surface.evaluate({}), [[1.2,0,0]])
        np.testing.assert_allclose(surface.evaluate({"lip": translated(2)}), [[1.6,0,0]])
