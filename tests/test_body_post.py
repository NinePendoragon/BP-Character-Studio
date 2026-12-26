import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import numpy as np

from bp_character.body_post import PARENT, WEIGHTS, body_weights, mark_body_surfaces


class BodyOutlineTests(unittest.TestCase):
    def test_uv_priority_round_trip_preserves_zero_width_and_corner_splits(self):
        weights = body_weights(np.array([[0., 1.], [1., .75], [.75, .25], [1., 0.]]))
        np.testing.assert_allclose(weights, [[0., 0., 0.], [1., .25, 0.],
                                             [.75, .75, 0.], [1., 1., 0.]])

    def test_source_material_families(self):
        def parent(name):
            return bool(PARENT.search(f"Parent = MaterialInstanceConstant'/Game/Character/Material/{name}.{name}'"))
        for family in ("Skin", "Armor", "ArmorOuter", "Outer", "OuterP", "Stockings", "Costume", "CostumeP"):
            self.assertTrue(parent("MI_CH_Avatar" + family))
        for family in ("EnpcArmor", "EnpcArmorOuter", "EnpcCostume", "EnpcCostumeP"):
            self.assertTrue(parent("MI_CH_" + family))
        for name in ("MI_CH_EnpcHair", "MI_CH_EnpcEye", "MI_CH_EnpcCostumeBlend", "MI_CH_AvatarSkin_Imagine", "MI_CH_AvatarHair", "MI_CH_AvatarFace", "M_CH_Outline"):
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
        with patch("bp_character.body_post.material_chain", return_value=[props]), \
             patch("bp_character.body_post.textures", return_value={"Packed detail": "original_DI"}) as tex, \
             patch("bp_character.body_post.bind_material", return_value=True) as bind:
            self.assertEqual(mark_body_surfaces(scene), [stocking.name])
            bind.assert_called_once_with(stocking, "original_DI")
            tex.assert_called_once_with(stocking.name)  # Preserve the owning mesh until lookup.
        head.data.attributes.new.assert_not_called()
        for obj, expected in ((shoe, [.75, .8, 0.]), (leg, [1., .6, 0.])):
            obj.data.attributes.new.assert_called_once_with(WEIGHTS, "FLOAT_VECTOR", "CORNER")
            _, data = obj.data.attributes.new.return_value.data.foreach_set.call_args.args
            np.testing.assert_allclose(data.reshape(3, 3), [expected] * 3)

    def accessory(self, slot, materials, *, uv=True, hull=None):
        from bp_character.ear_outline import ACCESSORY_HULL
        obj = Mock(type="MESH")
        obj.get.return_value = slot
        mesh = obj.data
        mesh.materials = materials
        size = len(materials) * 3
        mesh.loops = MagicMock()
        mesh.loops.__len__.return_value = size
        mesh.loops.foreach_get.side_effect = lambda _, dst: np.copyto(dst, np.arange(size, dtype=np.int32))
        mesh.polygons = MagicMock()
        mesh.polygons.__len__.return_value = len(materials)
        def polygons(key, dst):
            dst[:] = 3 if key == "loop_total" else np.arange(len(materials))
        mesh.polygons.foreach_get.side_effect = polygons
        mesh.uv_layers = [Mock(), Mock()] if uv else [Mock()]
        if uv:
            mesh.uv_layers[1].uv.foreach_get.side_effect = lambda _, dst: dst.__setitem__(slice(None), [.75, .2] * size)
        mesh.attributes.get.return_value = None
        if hull is not None:
            attr = Mock(data=MagicMock())
            attr.data.__len__.return_value = size
            attr.data.foreach_get.side_effect = lambda _, dst: np.copyto(dst, np.repeat(hull, 3).astype(np.float32))
            mesh.attributes.get.side_effect = lambda k: attr if k == ACCESSORY_HULL else None
        with patch("bp_character.body_post.textures", return_value={"Packed detail": "original_DI"} if uv else {}), \
             patch("bp_character.body_post.bind_material", return_value=True) as bind:
            bound = mark_body_surfaces(SimpleNamespace(objects=[obj]))
        if not bound:
            mesh.attributes.new.assert_not_called()
            return bound, None, bind
        args = mesh.attributes.new.return_value.data.foreach_set.call_args.args
        return bound, args[1].reshape(-1, 3), bind

    def ornament(self, name, family="Armor", embedded=False, blend=False, lens=False):
        mat = Mock(use_nodes=True, surface_render_method="BLENDED" if blend else "DITHERED")
        mat.name = name
        mat.get.side_effect = {"bp_accessory_family": family, "bp_embedded_accessory": embedded,
                               "bp_glasses": lens}.get
        return mat

    def test_backpack_keeps_opaque_ink_and_skips_translucency_and_lens(self):
        pack = self.ornament("M_CH_C000_acc_bdb_bcp_002_000", "Costume")
        bound, data, bind = self.accessory("accessory2", [
            pack, self.ornament("transparent", blend=True), self.ornament("lens", lens=True),
            self.ornament("glow", "WeaponBlend")])
        self.assertEqual(bound, [pack.name])
        bind.assert_called_once_with(pack, "original_DI")
        np.testing.assert_allclose(data[:3], [[.75, .8, 0.]] * 3)
        self.assertFalse(data[3:].any())

    def test_enpc_costume_uses_its_di_and_width_and_marks_the_unity_slot(self):
        for family, part in (("EnpcArmor", "bdu"), ("EnpcCostumeP", "bdl"), ("EnpcCostumeP", "cloak")):
            mat = MagicMock(use_nodes=True, surface_render_method="DITHERED")
            mat.name = f"M_CH_F000_{part}_gca_000_ex02"
            obj = Mock(type="MESH")
            obj.get.return_value = "upper"
            mesh = obj.data
            mesh.materials = [mat]
            mesh.polygons = [SimpleNamespace(material_index=0)]
            mesh.loops = range(3)
            mesh.uv_layers = [Mock(), Mock()]
            mesh.uv_layers[1].uv.foreach_get.side_effect = lambda _, dst: np.copyto(
                dst, np.array([1., .8, .9, .4, 0., .2], np.float32))
            props = f"Parent = MaterialInstanceConstant'/Game/Character/Material/MI_CH_{family}.MI_CH_{family}'"
            with patch("bp_character.body_post.material_chain", return_value=["variant", props]), \
                 patch("bp_character.body_post.textures", return_value={"Packed detail": part + "_DI"}), \
                 patch("bp_character.body_post.bind_material", return_value=True) as bind:
                self.assertEqual(mark_body_surfaces(SimpleNamespace(objects=[obj])), [mat.name])
                bind.assert_called_once_with(mat, part + "_DI")
                mat.__setitem__.assert_called_once_with("bp_enpc_ink", True)
                data = mesh.attributes.new.return_value.data.foreach_set.call_args.args[1]
                np.testing.assert_allclose(data, [1., .2, 0., .9, .6, 0., 0., .8, 0.])

    def test_enpc_hat_skips_native_hull_and_lenses(self):
        props = "Parent = MaterialInstanceConstant'/Game/Character/Material/MI_CH_EnpcCostume.MI_CH_EnpcCostume'"
        with patch("bp_character.body_post.material_chain", return_value=[props]):
            hat = MagicMock(use_nodes=True, surface_render_method="DITHERED")
            hat.name = "M_CH_F000_hair_hat_gca00_ex02"
            hat.get.return_value = None
            mats = [hat, self.ornament("lens", family=None, lens=True)]
            bound, data, _ = self.accessory("accessory1", mats)
            self.assertEqual(bound, [hat.name])
            self.assertFalse(data[3:].any())
            self.assertFalse(self.accessory("accessory1", [hat], hull=[1,1,1])[0])

    def test_mod_hair_only_binds_embedded_ornaments_without_a_native_shell(self):
        shell = self.ornament("M_CH_C000_acc_hdt_orn_000_000", embedded=True)
        mats = [self.ornament("hair"), self.ornament("horn", embedded=True), shell]
        bound, data, _ = self.accessory("hair", mats, hull=[0,0,0, 1,1,1, 1,0,0])
        self.assertEqual(bound, [shell.name])
        self.assertFalse(data[:6, 0].any())
        np.testing.assert_allclose(data[6:], [[.75, .8, 0.]] * 3)
        self.assertFalse(self.accessory("hair", mats[:1])[0])

    def test_unpainted_port_uses_neutral_ink_and_skips_fully_backed_surfaces(self):
        mat = self.ornament("port")
        _, data, bind = self.accessory("accessory1", [mat], uv=False)
        bind.assert_called_once_with(mat, None)
        np.testing.assert_allclose(data, [[1., .5, 0.]] * 3)
        self.assertFalse(self.accessory("accessory1", [mat], hull=[1,1,1])[0])

    def _coverage_scene(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("Requires Blender")
        from bp_character.body_post import ALBEDO, CONTROL, NORMAL

        scene = bpy.data.scenes.new("Outline coverage test")
        self.addCleanup(bpy.data.scenes.remove, scene)
        window = bpy.context.window
        self.addCleanup(setattr, window, "scene", window.scene)
        window.scene = scene
        layer = scene.view_layers[0]
        for name in (ALBEDO, CONTROL, NORMAL):
            aov = layer.aovs.add()
            aov.name, aov.type = name, "COLOR"
        self.assertIn(scene.render.engine, {"BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"})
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
        return scene, layer

    def test_face_profile_and_body_silhouette_follow_outline_switch(self):
        scene, layer = self._coverage_scene()
        import bpy
        import tempfile
        from pathlib import Path
        from bp_lighting.blender_nodes import scene_compositor, set_modifier_input
        from bp_character.body_post import bind_face_coverage, bind_material, composite_body
        from bp_character.character_outline import add_outline_switch

        scene.eevee.taa_render_samples = 16
        scene.camera.data.type = "ORTHO"
        scene.camera.data.ortho_scale = 2
        mesh = bpy.data.meshes.new("Silhouette")
        self.addCleanup(bpy.data.meshes.remove, mesh)
        # Two half-planes with the same subpixel edge, face above clothing.
        mesh.from_pydata([(x, y + dy, -2) for dy in (0, -1)
                          for x, y in ((-1, 0), (.02, 0), (.02, 1), (-1, 1))],
                         [], [(0, 1, 2, 3), (4, 5, 6, 7)])
        body = bpy.data.objects.new("Silhouette", mesh)
        scene.collection.objects.link(body)
        self.addCleanup(bpy.data.objects.remove, body, do_unlink=True)
        for name in ("M_CH_skin_test_fac", "Coat"):
            mat = bpy.data.materials.new(name)
            self.addCleanup(bpy.data.materials.remove, mat, do_unlink=True)
            mat.use_nodes = True
            mesh.materials.append(mat)
        mesh.polygons[1].material_index = 1
        ids = mesh.attributes.new("bp_face_vertex_id", "INT", "POINT")
        ids.data.foreach_set("value", [1, 2, 3, 4, 0, 0, 0, 0])
        weights = mesh.attributes.new(WEIGHTS, "FLOAT_VECTOR", "CORNER")
        weights.data.foreach_set("vector", [0., 0., 0.] * 4 + [.75, .5, 0.] * 4)
        self.assertTrue(bind_material(mat, None))
        bind_face_coverage(body, layer)
        add_outline_switch(body, True)
        mod = body.modifiers["角色控制"]
        self.addCleanup(bpy.data.node_groups.remove, mod.node_group, do_unlink=True)
        key = mod.node_group.interface.items_tree["启用描边"].identifier
        composite_body(scene, layer)
        tree = scene_compositor(scene)
        group = next(n for n in tree.nodes if n.type == "GROUP")
        self.addCleanup(bpy.data.node_groups.remove, group.node_tree, do_unlink=True)
        # White underlay isolates the actual coverage and depth passes.
        tree.links.remove(group.inputs["Image"].links[0])
        group.inputs["Image"].default_value = (1, 1, 1, 1)
        with tempfile.TemporaryDirectory() as folder:
            for enabled in (True, False):
                set_modifier_input(mod, key, enabled)
                body.update_tag()
                bpy.context.view_layer.update()
                scene.render.filepath = str(Path(folder) / f"rim-{enabled}.exr")
                bpy.ops.render.render(scene=scene.name, write_still=True)
                image = bpy.data.images.load(scene.render.filepath)
                try:
                    red = np.array(image.pixels[:]).reshape(32, 32, 4)[:, :, 0]
                    for y in (8, 24):
                        row = red[y]
                        self.assertAlmostEqual(row[20], 1, places=3)
                        self.assertAlmostEqual(row[10], 1, places=3)
                        if enabled:
                            self.assertLess(row[16], .8)
                            self.assertTrue(.1 < row[17] < .99)
                        else:
                            np.testing.assert_allclose(row[12:20], 1, atol=.001)
                finally:
                    bpy.data.images.remove(image)

    def test_overlap_follows_visible_layer_and_accessory_coverage(self):
        scene, layer = self._coverage_scene()
        import bpy
        import tempfile
        from pathlib import Path
        from bp_lighting.blender_nodes import scene_compositor, set_modifier_input
        from bp_character.body_post import bind_material, composite_body
        from bp_character.character_outline import add_outline_switch

        scene.render.resolution_x = scene.render.resolution_y = 64
        scene.eevee.taa_render_samples = 16
        scene.camera.data.type = "ORTHO"
        scene.camera.data.ortho_scale = 2
        mesh = bpy.data.meshes.new("Occlusion")
        self.addCleanup(bpy.data.meshes.remove, mesh)
        # Bottom: skin over a sloping garment with identical UV priority.
        # Middle: ornament over hair. Top: hair hides the same ornament.
        vertices, faces = [], []

        def plane(xmax, bottom, top, depth, slope=0):
            start = len(vertices)
            faces.append(tuple(range(start, start + 4)))
            vertices.extend((x, y, -depth - slope*x)
                            for x, y in ((-1.1, bottom), (xmax, bottom), (xmax, top), (-1.1, top)))

        plane(1.1, -1.1, -.33, 2.12, .35)
        plane(0, -1.1, -.33, 2)
        plane(1.1, -.33, .33, 2.06)
        plane(0, -.33, .33, 2)
        plane(1.1, .33, 1.1, 2.06)
        plane(0, .33, 1.1, 2)
        mesh.from_pydata(vertices, [], faces)
        body = bpy.data.objects.new("Occlusion", mesh)
        scene.collection.objects.link(body)
        self.addCleanup(bpy.data.objects.remove, body, do_unlink=True)
        for name in ("Coat", "M_CH_skin_F000_bdu_test", "Hair", "M_CH_C000_acc_test"):
            mat = bpy.data.materials.new(name)
            self.addCleanup(bpy.data.materials.remove, mat, do_unlink=True)
            mat.use_nodes = True
            mesh.materials.append(mat)
            if name != "Hair":
                self.assertTrue(bind_material(mat, None))
        mesh.polygons.foreach_set("material_index", [0, 1, 2, 3, 3, 2])
        weights = mesh.attributes.new(WEIGHTS, "FLOAT_VECTOR", "CORNER")
        weights.data.foreach_set("vector", [1., .6, 0.] * len(vertices))
        add_outline_switch(body, True)
        mod = body.modifiers["角色控制"]
        self.addCleanup(bpy.data.node_groups.remove, mod.node_group, do_unlink=True)
        inputs = mod.node_group.interface.items_tree
        composite_body(scene, layer)
        tree = scene_compositor(scene)
        group = next(n for n in tree.nodes if n.type == "GROUP")
        self.addCleanup(bpy.data.node_groups.remove, group.node_tree, do_unlink=True)
        tree.links.remove(group.inputs["Image"].links[0])
        group.inputs["Image"].default_value = (1, 1, 1, 1)
        with tempfile.TemporaryDirectory() as folder:
            for skin, cloth, enabled in ((0., 2., True), (1., 1., True), (1., 0., True),
                                         (2., 1., True), (2., 2., False)):
                for name, value in (("身体描边粗细", skin), ("服装描边粗细", cloth), ("启用描边", enabled)):
                    set_modifier_input(mod, inputs[name].identifier, value)
                body.update_tag()
                bpy.context.view_layer.update()
                scene.render.filepath = str(Path(folder) / "overlap.exr")
                bpy.ops.render.render(scene=scene.name, write_still=True)
                image = bpy.data.images.load(scene.render.filepath)
                try:
                    red = np.array(image.pixels[:]).reshape(64, 64, 4)[:, :, 0]
                    # A sloping plane alone must not trip the step detector.
                    self.assertGreater(red[10, 48], .98)
                    self.assertGreater(red[54, 32:36].min(), .98)
                    self.assertGreater(red[54, 31], .98)
                    if not enabled:
                        self.assertGreater(red[:, 30:35].min(), .98)
                        continue
                    self.assertLess(red[32, 32], .45)
                    if not skin:
                        self.assertGreater(red[10, 30:35].min(), .98)
                    else:
                        self.assertLess(red[10, 32], .60)
                        if skin == 2:
                            self.assertLess(red[10, 33], .55)
                        else:
                            self.assertGreater(red[10, 33], .70)
                finally:
                    bpy.data.images.remove(image)

    def test_partial_body_coverage_does_not_add_ink_at_the_jaw(self):
        scene, layer = self._coverage_scene()
        import bpy
        import tempfile
        from pathlib import Path
        from bp_character.body_post import ALBEDO, CONTROL, NORMAL, composite_body
        composite_body(scene, layer)
        from bp_lighting.blender_nodes import scene_compositor
        tree = scene_compositor(scene)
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
    def test_outline_scale_bounds(self):
        from bp_character.character_outline import _outline_scale
        for raw, expected in (("", 1), ("nan", 1), ("inf", 1), ("-1", 0), ("0", 0), (".55", .55), ("4", 2)):
            with patch.dict("os.environ", BP_SKIN_OUTLINE_SCALE=raw):
                self.assertEqual(_outline_scale("BP_SKIN_OUTLINE_SCALE"), expected)

    def test_outline_widths_drive_separate_materials_and_unity_export(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("Requires Blender")
        from bp_lighting.blender_nodes import set_modifier_input
        from bp_character.body_post import bind_material
        from bp_character.character_outline import add_outline_switch
        from vrc.surface_ink import ink_material

        mesh = bpy.data.meshes.new("Outline control test")
        self.addCleanup(bpy.data.meshes.remove, mesh)
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        mesh.attributes.new(WEIGHTS, "FLOAT_VECTOR", "CORNER")
        obj = bpy.data.objects.new(mesh.name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        self.addCleanup(bpy.data.objects.remove, obj, do_unlink=True)
        for name in ("M_CH_skin_F000_bdu_000", "M_CH_F000_glv_test", "M_CH_skin_F000_fac_000",
                     "M_CH_C000_acc_test", "M_CH_skin_F000_bdl_socks"):
            mat = bpy.data.materials.new(name)
            self.addCleanup(bpy.data.materials.remove, mat, do_unlink=True)
            mat.use_nodes = True
            mesh.materials.append(mat)
            self.assertTrue(bind_material(mat, None))
        with patch.dict("os.environ", BP_SKIN_OUTLINE_SCALE="0", BP_CLOTH_OUTLINE_SCALE="1.75"):
            add_outline_switch(obj, True)
        mod = obj.modifiers["角色控制"]
        self.addCleanup(bpy.data.node_groups.remove, mod.node_group, do_unlink=True)
        inputs = mod.node_group.interface.items_tree

        def check(skin, cloth):
            obj.update_tag()
            bpy.context.view_layer.update()
            for mat, group in zip(mesh.materials, ("skin", "cloth", None, None, "cloth")):
                record = ink_material(mat.node_tree, mesh, None, mat.name, lambda *_: "test", {})
                self.assertEqual(record.get("outlineGroup"), group)
                if group is None:
                    self.assertNotIn("outlineScale", record)
                else:
                    expected = skin if group == "skin" else cloth
                    if expected == 0:
                        self.assertEqual(record["outlineScale"], 0.)
                    else:
                        self.assertAlmostEqual(record["outlineScale"], expected, places=6)

        check(0., 1.75)
        set_modifier_input(mod, inputs["身体描边粗细"].identifier, .5)
        check(.5, 1.75)
        set_modifier_input(mod, inputs["服装描边粗细"].identifier, 0.)
        set_modifier_input(mod, inputs["启用描边"].identifier, False)
        check(.5, 0.)
        set_modifier_input(mod, inputs["启用描边"].identifier, True)
        check(.5, 0.)

    def test_turn_slider_keeps_manual_rotation_and_outline_switch(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("Requires Blender")
        import math
        from bp_character.character_outline import add_outline_switch
        from bp_lighting.blender_nodes import modifier_input_path, set_modifier_input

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
        self.assertEqual(body.path_resolve(modifier_input_path(modifier, angle.identifier)), 0.)
        source = next(n for n in group.nodes if n.type == "GROUP_INPUT")
        self.assertTrue(source.outputs[angle.name].is_linked)
        for value in (90., -90., 180., 0.):
            set_modifier_input(modifier, angle.identifier, value)
            body.update_tag()
            bpy.context.view_layer.update()
            self.assertAlmostEqual(root.delta_rotation_euler.z, math.radians(value), places=5)
            self.assertAlmostEqual(root.rotation_euler.z, .25)
            self.assertFalse(body.path_resolve(modifier_input_path(modifier, inputs["启用描边"].identifier)))
