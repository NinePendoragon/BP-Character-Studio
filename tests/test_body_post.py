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

    def test_partial_body_coverage_does_not_add_ink_at_the_jaw(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("Requires Blender")
        import tempfile
        from pathlib import Path
        from body_post import ALBEDO, CONTROL, NORMAL, composite_body

        scene = bpy.data.scenes.new("Outline coverage test")
        self.addCleanup(bpy.data.scenes.remove, scene)
        window = bpy.context.window
        self.addCleanup(setattr, window, "scene", window.scene)
        window.scene = scene
        layer = scene.view_layers[0]
        for name in (ALBEDO, CONTROL, NORMAL):
            aov = layer.aovs.add()
            aov.name, aov.type = name, "COLOR"
        scene.render.engine = "BLENDER_EEVEE_NEXT"
        scene.eevee.taa_render_samples = 1
        scene.render.resolution_x = scene.render.resolution_y = 32
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "OPEN_EXR"
        camera = bpy.data.cameras.new("Coverage")
        self.addCleanup(bpy.data.cameras.remove, camera)
        obj = bpy.data.objects.new("Coverage", camera)
        self.addCleanup(bpy.data.objects.remove, obj, do_unlink=True)
        scene.collection.objects.link(obj)
        scene.camera = obj
        composite_body(scene, layer)
        tree = scene.node_tree
        group = next(n for n in tree.nodes if n.type == "GROUP")
        self.addCleanup(bpy.data.node_groups.remove, group.node_tree, do_unlink=True)
        for socket in group.inputs:
            tree.links.remove(socket.links[0])
        group.inputs["Image"].default_value = (1, 1, 1, 1)
        group.inputs["Shadow"].default_value = (1, 1, 1, 1)
        group.inputs["Depth"].default_value = 1
        with tempfile.TemporaryDirectory() as folder:
            # A face covers 75% of the pixel. The other samples are neck skin.
            for keep in (1, 0):
                group.inputs[CONTROL].default_value = (.25, .2, .25 * keep, .25)
                group.inputs[NORMAL].default_value = (0, 0, .25, .25)
                group.inputs[ALBEDO].default_value = (.15, .1, .1, .25)
                scene.render.filepath = str(Path(folder) / f"coverage-{keep}.exr")
                bpy.ops.render.render(scene=scene.name, write_still=True)
                image = bpy.data.images.load(scene.render.filepath)
                try:
                    red = image.pixels[(16 * 32 + 16) * 4]
                    if keep:
                        self.assertAlmostEqual(red, 1, places=3)
                    else:
                        self.assertLess(red, .5)  # Authored ink still renders.
                finally:
                    bpy.data.images.remove(image)


class CharacterControlTests(unittest.TestCase):
    def test_turn_slider_keeps_manual_rotation_and_outline_switch(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("Requires Blender")
        import math
        from character_outline import add_outline_switch

        mesh = bpy.data.meshes.new("Control test")
        self.addCleanup(bpy.data.meshes.remove, mesh)
        root = bpy.data.objects.new("Control test root", None)
        body = bpy.data.objects.new("Control test mesh", mesh)
        for obj in (root, body):
            bpy.context.scene.collection.objects.link(obj)
            self.addCleanup(bpy.data.objects.remove, obj, do_unlink=True)
        body.parent = root
        root.rotation_euler.z = .25
        add_outline_switch(body, False, turn_root=root)
        modifier = body.modifiers["角色控制"]
        group = modifier.node_group
        self.addCleanup(bpy.data.node_groups.remove, group, do_unlink=True)
        inputs = group.interface.items_tree
        angle = inputs["旋转 °"]
        self.assertEqual((angle.subtype, angle.min_value, angle.max_value), ("FACTOR", -180., 180.))
        self.assertEqual(modifier[angle.identifier], 0.)
        source = next(n for n in group.nodes if n.type == "GROUP_INPUT")
        self.assertTrue(source.outputs[angle.name].is_linked)
        for value in (90., -90., 180., 0.):
            modifier[angle.identifier] = value
            body.update_tag()
            bpy.context.view_layer.update()
            self.assertAlmostEqual(root.delta_rotation_euler.z, math.radians(value), places=5)
            self.assertAlmostEqual(root.rotation_euler.z, .25)
            self.assertFalse(modifier[inputs["启用描边"].identifier])
