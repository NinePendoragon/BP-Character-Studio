from types import SimpleNamespace
import unittest

import numpy as np

from vrc.cloth_export import active_cloth_modifiers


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

    def test_skin_without_garment(self):
        self.assertEqual(active_cloth_modifiers(SimpleNamespace(modifiers=[Modifier("ARMATURE")])), [])
