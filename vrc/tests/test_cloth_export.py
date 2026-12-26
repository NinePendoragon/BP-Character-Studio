from types import SimpleNamespace
import unittest

import numpy as np

from vrc.cloth_export import active_cloth_modifiers, anchor_detached_panels


class PanelTests(unittest.TestCase):
    def test_exactly_collapsed_corners_do_not_count_as_cloth_faces(self):
        from vrc.cloth_export import collapsed_triangles
        xyz = np.array([[0,0,0], [1,0,0], [0,0,0], [0,1e-9,0], [0,1,0]], np.float32)
        triangles = np.array([[0,1,2], [2,0,1], [1,2,0], [0,1,3], [2,1,4], [4,1,2]])
        np.testing.assert_array_equal(collapsed_triangles(xyz, triangles),
                                      [True, True, True, False, False, False])

    def test_only_free_panels_with_floor_reach_get_individual_pins(self):
        panel = np.array([[0, 0, .3], [1, 0, .2], [0, 0, .1]])
        xyz = np.vstack([panel, panel+[2,0,0], panel+[4,0,.2], panel+[6,0,1]])
        edges = np.array([[i, i+1] for i in range(12) if i%3 != 2])
        d = np.full(12, .8, dtype=np.float32)
        d[0] = 0
        self.assertEqual(anchor_detached_panels(xyz, edges, d), (2, 2))
        np.testing.assert_array_equal(np.flatnonzero(d == 0), [0, 3, 6])
        self.assertEqual(anchor_detached_panels(xyz, edges, d), (0, 0))

    def test_weld_at_uv_seam_keeps_connection_and_duplicate_pins(self):
        xyz = np.array([[0,0,.8], [0,0,.7], [0,0,.7], [0,0,.6], [0,0,.5],
                        [1,0,.7], [1,0,.7], [1,0,.6], [1,0,.5]])
        edges = np.array([[0,1],[2,3],[3,4],[5,7],[6,8]])
        d = np.ones(len(xyz))
        self.assertEqual(anchor_detached_panels(xyz, edges, d), (0, 0))
        d[0] = 0
        self.assertEqual(anchor_detached_panels(xyz, edges, d), (1, 1))
        np.testing.assert_array_equal(np.flatnonzero(d == 0), [0, 5, 6])


class Modifier(dict):
    def __init__(self, kind, visible=True, **properties):
        super().__init__(properties)
        self.type = kind
        self.show_viewport = visible

    def get(self, key, default=None):
        if self.type != "NODES":
            raise TypeError("this type doesn't support IDProperties")
        return super().get(key, default)


class ClothModifierTest(unittest.TestCase):
    def test_role_one_modifier_stack(self):
        skirt = Modifier("NODES", bp_clothing_asset="upper")
        body = SimpleNamespace(modifiers=[
            Modifier("ARMATURE"), skirt, Modifier("NODES"), Modifier("NODES"),
            Modifier("NODES", visible=False, bp_clothing_asset="inactive"),
        ])
        self.assertEqual(active_cloth_modifiers(body), [skirt])

    def test_backstop_and_sparse_contact_follow_cooked_particles(self):
        from vrc.cloth_export import render_constraints, contact_samples
        bindings = [(np.ones(4), np.array([[1,0,0],[.8,.2,0],[0,1,0],[0,0,1]]),
                     np.tile([0,1,2], (4,1)))]
        allowed, stop, owner, support = render_constraints(
            bindings, np.array([0,.2,.3]), np.array([0,.02,-1]))
        np.testing.assert_allclose(allowed, [0,.04,.2,.3])
        np.testing.assert_allclose(stop, [0,.004,.02,-1])
        np.testing.assert_equal(contact_samples(owner, support, np.ones(4,bool), np.array([1,1,0],bool)), [0,2])
        np.testing.assert_equal(render_constraints(bindings, np.ones(3), None)[1], -np.ones(4))

    def test_reopened_file_with_no_modifier_id_properties(self):
        from vrc.cloth_export import solver_object
        def modifier(obj):
            m = Modifier("NODES")
            node = SimpleNamespace(bl_idname="GeometryNodeObjectInfo",
                                   inputs={"Object":SimpleNamespace(default_value=obj)})
            m.node_group = SimpleNamespace(nodes=[node])
            return m
        sim = {"bp_nvcloth_config":"{}", "bp_clothing_asset":"coat"}
        valid = modifier(sim)
        body = SimpleNamespace(modifiers=[modifier(None), modifier({"bp_clothing_asset":"coat"}),
                                         modifier({"bp_nvcloth_config":"{}"}), valid])
        selected = active_cloth_modifiers(body)
        self.assertEqual(len(selected), 1)
        self.assertIs(selected[0], valid)
        self.assertIs(solver_object(valid.node_group), sim)

    def test_skin_without_garment(self):
        self.assertEqual(active_cloth_modifiers(SimpleNamespace(modifiers=[Modifier("ARMATURE")])), [])


class BootColliderTest(unittest.TestCase):
    garment = 'SK_CH_F000_bdu_drs_001_03_Clothing_0'

    def test_ankle_only_on_both_sides_and_reversed_caps(self):
        from vrc.cloth_export import fit_boot_colliders
        for scale in (.7, 1., 1.3):
            for sign, name in ((1, "RightLowerLeg"), (-1, "L_Leg_J__offset")):
                ankle, knee = np.array([[.1*sign,.18,0],[.1*sign,.55,0]]) * scale
                points = np.tile(ankle + np.array([0,.09,.097])*scale, (32,1))
                hull = dict(bone=name, a=knee, b=ankle, ra=.087*scale, rb=.088*scale)
                fit_boot_colliders(self.garment, [hull], points)
                self.assertAlmostEqual(hull['ra'], .087*scale)
                self.assertAlmostEqual(hull['rb'], .088*1.30*scale)

    def test_skip_low_shoes_opposite_foot_thigh_and_other_garments(self):
        from vrc.cloth_export import fit_boot_colliders
        def shaft(x=.1, y=.26, r=.1):
            return np.tile([x,y,r], (32,1))
        for shoes, name, garment in [
            (None, 'RightLowerLeg', self.garment),
            (shaft(y=.1), 'RightLowerLeg', self.garment),
            (shaft(x=-.001, r=.01), 'RightLowerLeg', self.garment),
            (shaft(r=.07), 'RightLowerLeg', self.garment),
            (shaft(), 'R_UpLeg_J', self.garment),
            (shaft(), 'RightLowerLeg', 'other'),
        ]:
            hull = dict(bone=name, a=[.1,.18,0], b=[.1,.55,0], ra=.088, rb=.09)
            fit_boot_colliders(garment, [hull], shoes)
            self.assertEqual((hull['ra'], hull['rb']), (.088,.09))
