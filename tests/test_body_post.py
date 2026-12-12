import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from body_post import PARENT, WEIGHTS, body_weights, mark_body_surfaces


class BodyOutlineTests(unittest.TestCase):
    def test_uv_priority_round_trip_preserves_zero_width_and_corner_splits(self):
        weights = body_weights(np.array([[0., 1.], [1., .75], [.75, .25], [1., 0.]]))
        np.testing.assert_allclose(weights, [[0., 0., 0.], [1., .25, 0.],
                                             [.75, .75, 0.], [1., 1., 0.]])

    def test_source_material_families(self):
        def parent(name):
            return bool(PARENT.search(f"Parent = MaterialInstanceConstant'/Game/Character/Material/{name}.{name}'"))
        for family in ("Skin", "Armor", "ArmorOuter", "Outer", "Stockings", "Costume", "CostumeP"):
            self.assertTrue(parent("MI_CH_Avatar" + family))
        for name in ("MI_CH_AvatarSkin_Imagine", "MI_CH_AvatarHair", "MI_CH_AvatarFace", "M_CH_Outline"):
            self.assertFalse(parent(name))

    def test_shared_stocking_material_keeps_per_mesh_weights(self):
        stocking = Mock(use_nodes=True, surface_render_method="DITHERED")
        stocking.name = "M_stocking.003"
        def part(slot, uv):
            obj = Mock(type="MESH")
            obj.get.return_value = slot
            mesh = obj.data
            mesh.polygons = [SimpleNamespace(material_index=0)]
            mesh.materials = [stocking]
            mesh.loops = range(3)
            mesh.uv_layers = [Mock(), Mock()]
            mesh.uv_layers[1].uv.foreach_get.side_effect = lambda _, dest: dest.__setitem__(slice(None), uv * 3)
            return obj
        shoe = part("shoes", [.75, .2])
        leg = part("lower", [1., .4])
        head = part("head_back", [1., .9])
        scene = SimpleNamespace(objects=[shoe, leg, head])
        props = "Parent = MaterialInstanceConstant'/Game/Character/Material/MI_CH_AvatarStockings.MI_CH_AvatarStockings'"
        with patch("body_post.material_chain", return_value=[props]), \
             patch("body_post.textures", return_value={"Packed detail": "original_DI"}) as tex, \
             patch("body_post.bind_material", return_value=True) as bind:
            self.assertEqual(mark_body_surfaces(scene), [stocking.name])
            bind.assert_called_once_with(stocking, "original_DI")
            tex.assert_called_once_with(stocking.name)  # Preserve the owning mesh until lookup.
        head.data.attributes.new.assert_not_called()
        for obj, expected in ((shoe, [.75, .8, 0.]), (leg, [1., .6, 0.])):
            obj.data.attributes.new.assert_called_once_with(WEIGHTS, "FLOAT_VECTOR", "CORNER")
            _, data = obj.data.attributes.new.return_value.data.foreach_set.call_args.args
            np.testing.assert_allclose(data.reshape(3, 3), [expected] * 3)
