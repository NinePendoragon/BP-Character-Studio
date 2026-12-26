import importlib.util
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from bp_character.ear_post import ear_geometry_normals
from bp_lighting.hair_shader import strand_light_coverage
from bp_lighting.toon_lighting import SURFACES, avatar_family, shadow_stops, skin_specular_gate


@unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender required")
class HairPreviewTests(unittest.TestCase):
    def test_pattern_filters_each_hemisphere_before_selecting_the_color(self):
        import bpy
        from bp_lighting.hair_gradient import HairGradient
        from bp_lighting.hair_shader import surface_palette

        ramp = bpy.data.images.new("Hair test pattern", width=32, height=32)
        self.addCleanup(bpy.data.images.remove, ramp)
        colors = [(1, 1, 1)] * 4
        for patterned, repeat in ((False, 4), (True, 1), (True, 2), (True, 4), (True, 1.5)):
            with self.subTest(patterned=patterned, repeat=repeat):
                tree = bpy.data.node_groups.new("Hair test", "ShaderNodeTree")
                self.addCleanup(bpy.data.node_groups.remove, tree)
                mapping = HairGradient(170, 15, repeat=repeat, offset=.125)
                surface_palette(tree, ramp, ramp, mapping, colors, colors, (0,)*4, patterned)
                textures = [n for n in tree.nodes if n.label == "Game gradient curve"]
                if not patterned or repeat % 1:
                    self.assertEqual(len(textures), 1)
                    continue
                self.assertEqual(len(textures), 2)
                red = next(n for n in tree.nodes if n.label == "Gradient red")
                mix = red.inputs[0].links[0].from_node
                self.assertEqual(mix.inputs[0].links[0].from_node.operation, "GREATER_THAN")
                for i, texture in enumerate(textures, 1):
                    self.assertEqual(mix.inputs[i].links[0].from_node, texture)
                    self.assertEqual(texture.extension, "REPEAT")
                front, rear = [n.inputs["Vector"].links[0].from_node for n in textures]
                self.assertEqual(front.inputs["Y"].links[0].from_socket, rear.inputs["Y"].links[0].from_socket)
                unwrap = rear.inputs["X"].links[0].from_node
                self.assertEqual(unwrap.operation, "SUBTRACT")
                self.assertEqual(unwrap.inputs[0].links[0].from_socket, front.inputs["X"].links[0].from_socket)
                shift = unwrap.inputs[1].links[0].from_node
                self.assertEqual(shift.inputs[1].default_value, repeat)
                self.assertEqual(shift.inputs[0].links[0].from_node.operation, "LESS_THAN")

    def test_iris_preview_keeps_authored_glint_and_pupil_contrast(self):
        import bpy
        from bp_lighting.toon_lighting import _preview_material

        mat = bpy.data.materials.new("Iris preview test")
        try:
            mat.use_nodes = True
            tree = mat.node_tree
            shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
            power = shader.inputs["Emission Strength"]
            mask = tree.nodes.new("ShaderNodeValue").outputs[0]
            tree.links.new(mask, power)
            _preview_material(tree, shader, "Iris", shader.inputs["Base Color"])
            self.assertEqual(power.links[0].from_socket, mask)
            self.assertEqual(tree.get_output_node("CYCLES").inputs[0].links[0].from_node, shader)
            add = tree.get_output_node("EEVEE").inputs[0].links[0].from_node
            self.assertEqual(add.type, "ADD_SHADER")
            glow = add.inputs[1].links[0].from_node
            gain = glow.inputs["Strength"].links[0].from_node
            self.assertEqual(gain.operation, "MULTIPLY")
            self.assertEqual(gain.inputs[0].links[0].from_socket, mask)
            self.assertAlmostEqual(gain.inputs[1].default_value, .82)
            group = tree.nodes["BP creation daylight"].node_tree
            nodes = {n.label: n for n in group.nodes}
            fill = nodes["Iris sky fill"]
            self.assertLess(max(fill.inputs[2].default_value[:3]), .004)
            blend = fill.inputs[1].links[0].from_node
            mask = blend.inputs[0].links[0].from_node
            self.assertEqual(mask.interpolation_type, "SMOOTHSTEP")
            self.assertAlmostEqual(mask.inputs["From Min"].default_value, .055)
            self.assertAlmostEqual(mask.inputs["From Max"].default_value, .14)
            minimum = mask.inputs[0].links[0].from_node
            pair = minimum.inputs[0].links[0].from_node
            self.assertEqual((minimum.operation, pair.operation), ("MINIMUM", "MINIMUM"))
            rgb = [i.links[0].from_socket for i in (*pair.inputs[:2], minimum.inputs[1])]
            self.assertEqual([x.name for x in rgb], ["Red", "Green", "Blue"])
            self.assertTrue(all(x.node.inputs[0].links[0].from_socket.name == "Palette" for x in rgb))
            chroma = blend.inputs[2].links[0].from_node
            self.assertAlmostEqual(chroma.inputs["Saturation"].default_value, 1.15)
            bright = chroma.inputs["Color"].links[0].from_node.mapping
            self.assertGreater(bright.evaluate(bright.curves[3], .25), .26)
            response = nodes["Daylight response"].mapping
            curve = response.curves[3]
            self.assertLess(response.evaluate(curve, .06), .014)
            self.assertGreater(response.evaluate(curve, .56), .5)
        finally:
            bpy.data.materials.remove(mat)

    def test_skin_balances_cool_illumination_without_desaturating_the_palette(self):
        from bp_lighting.toon_lighting import _daylight_group

        nodes = {n.label: n for n in _daylight_group("Skin").nodes}
        sky = nodes["Scene light"].inputs[2].links[0].from_node
        self.assertEqual(sky, nodes["Sky balance"])
        light = nodes["Scene illumination"]
        self.assertEqual(sky.inputs[1].links[0].from_node, light)
        luma = sky.inputs[2].links[0].from_node
        self.assertEqual(luma.type, "RGBTOBW")
        self.assertEqual(luma.inputs[0].links[0].from_node, light)
        neutral = sky.inputs[0].links[0].from_node
        self.assertEqual(neutral, nodes["Neutral sky"])
        self.assertAlmostEqual(neutral.inputs["To Max"].default_value, 0.)

    def test_balance_is_independent_of_dye_detail_and_body_region(self):
        from bp_lighting.toon_lighting import _daylight_group

        for role, fabric in (("Skin", False), ("Costume", False), ("Costume", True), ("Hair", False)):
            nodes = {n.label: n for n in _daylight_group(role, fabric=fabric).nodes}
            sky = nodes["Scene light"].inputs[2].links[0].from_node
            self.assertEqual(sky, nodes["Sky balance"])
            self.assertEqual(sky.inputs[0].links[0].from_node, nodes["Neutral sky"])
            saturation = nodes["Neutral sky"].inputs[0].links[0].from_socket
            self.assertEqual(saturation.node.mode, "HSV")
            self.assertEqual(saturation, saturation.node.outputs[1])
            self.assertEqual(saturation.node.inputs[0].links[0].from_node, nodes["Scene illumination"])
            for label in ("Height tint", "Sky fill", "Cloth sky tint", "Fabric ambient",
                          "Cloth backlight", "Occluded folds"):
                if label in nodes:
                    for socket in nodes[label].inputs[1:3]:
                        if not socket.is_linked:
                            self.assertEqual(len(set(socket.default_value[:3])), 1, label)

    def test_warm_key_follows_lamp_data_without_script_execution(self):
        import bpy
        from bp_lighting.toon_lighting import _warm_key

        sun = bpy.data.lights.new("Hair key test", "SUN")
        group = bpy.data.node_groups.new("Lamp test", "ShaderNodeTree")
        try:
            strength = _warm_key(group, sun)
            self.assertEqual(strength.node.operation, "MULTIPLY")
            paths = set()
            for curve in group.animation_data.drivers:
                driver = curve.driver
                self.assertEqual(driver.type, "AVERAGE")
                target = driver.variables[0].targets[0]
                self.assertEqual(target.id, sun)
                paths.add(target.data_path)
            self.assertEqual(paths, {"energy", "color[0]", "color[1]", "color[2]"})
        finally:
            bpy.data.node_groups.remove(group)
            bpy.data.lights.remove(sun)

    def test_room_sun_matches_export_driver_at_each_heading(self):
        import bpy
        from bp_lighting.toon_lighting import ROOM_SUN, _sun_direction
        from wardrobe import turn_sun

        scene = bpy.data.scenes.new("Room yaw")
        light = bpy.data.lights.new("Room key", "SUN")
        lamp = bpy.data.objects.new("Room key", light)
        scene.collection.objects.link(lamp)
        lamp.rotation_euler = (.74, 0., 1.17)
        room = bpy.data.node_groups.new("Room light", "ShaderNodeTree")
        saved = bpy.data.node_groups.new("Export light", "ShaderNodeTree")
        try:
            driver = _sun_direction(scene, saved, lamp, False)
            self.assertEqual(driver.node.type, "VECTOR_ROTATE")
            self.assertEqual(len(saved.animation_data.drivers), 3)
            self.assertNotIn(ROOM_SUN, scene)
            vector = _sun_direction(scene, room, lamp, True)
            self.assertEqual(vector.node.attribute_type, "VIEW_LAYER")
            self.assertEqual(vector.node.attribute_name, ROOM_SUN)
            self.assertIsNone(room.animation_data)
            initial = tuple(scene[ROOM_SUN])
            for yaw in (90, -179, 180, -61, 0):
                turn_sun(scene, yaw)
                np.testing.assert_allclose(scene[ROOM_SUN], lamp.rotation_euler.to_matrix().col[2], atol=1e-6)
            np.testing.assert_allclose(scene[ROOM_SUN], initial, atol=1e-6)
        finally:
            for group in (room, saved):
                bpy.data.node_groups.remove(group)
            bpy.data.objects.remove(lamp, do_unlink=True)
            bpy.data.lights.remove(light)
            bpy.data.scenes.remove(scene)

    def test_hair_transition_keeps_center_in_daylight_and_warm_fill(self):
        import bpy
        from bp_lighting.toon_lighting import create_preview_light

        scene = bpy.data.scenes.new("Hair transition test")
        old_groups = set(bpy.data.node_groups)
        try:
            lamp = create_preview_light(scene)
            world, sun = scene.world, lamp.data
            group, = (g for g in bpy.data.node_groups if g not in old_groups
                      and any(n.label == "Hair Light" for n in g.nodes))
            output = next(n for n in group.nodes if n.type == "GROUP_OUTPUT")
            warmth = output.inputs["Warm Key"].links[0].from_socket
            band = output.inputs["Hair Light"].links[0].from_node
            for socket, sign in (("From Min", -1), ("From Max", 1)):
                limit = band.inputs[socket].links[0].from_node
                self.assertEqual(limit.operation, "MULTIPLY_ADD")
                self.assertEqual(limit.inputs[0].links[0].from_socket, warmth)
                for fill, width in ((0, .004), (.5, .00725), (1, .0105)):
                    value = fill * limit.inputs[1].default_value + limit.inputs[2].default_value
                    self.assertAlmostEqual(value, -.328 + sign * width)
            back = output.inputs["Fabric Backlight"].links[0].from_node
            self.assertEqual(back.interpolation_type, "SMOOTHSTEP")
            self.assertAlmostEqual(back.inputs["From Min"].default_value, .27)
            self.assertAlmostEqual(back.inputs["From Max"].default_value, .91)
            skin = output.inputs["Skin Light"].links[0].from_node
            margin = skin.inputs["Value"].links[0].from_node
            self.assertEqual(margin.operation, "MULTIPLY_ADD")
            self.assertAlmostEqual(margin.inputs[2].default_value, -.6)
            factor = margin.inputs[1].links[0].from_node
            self.assertEqual(factor.operation, "MULTIPLY_ADD")
            self.assertEqual(factor.inputs[0].links[0].from_socket.name, "Vertex Red")
            self.assertEqual(group.interface.items_tree["Vertex Red"].default_value, 1.)
            self.assertAlmostEqual(factor.inputs[1].default_value, .7)
            self.assertAlmostEqual(factor.inputs[2].default_value, .3)
            add = margin.inputs[0].links[0].from_node
            self.assertEqual(add.operation, "ADD")
            self.assertAlmostEqual(add.inputs[1].default_value, 1.)
            dot = add.inputs[0].links[0].from_node
            self.assertEqual(dot.operation, "DOT_PRODUCT")
            norm = dot.inputs[1].links[0].from_node
            self.assertEqual(norm.operation, "NORMALIZE")
            backlight = output.inputs["Skin Backlight"].links[0].from_node
            self.assertEqual(backlight.operation, "MULTIPLY")
            self.assertTrue(backlight.use_clamp)
            self.assertEqual(backlight.inputs[1].default_value, -3.)
            view = backlight.inputs[0].links[0].from_node
            self.assertEqual(view.operation, "DOT_PRODUCT")
            self.assertEqual(view.inputs[0].links[0].from_socket.name, "Incoming")
            self.assertEqual(view.inputs[1].links[0].from_node, norm)
            scale = norm.inputs[0].links[0].from_node
            self.assertEqual(scale.operation, "MULTIPLY")
            self.assertEqual(tuple(scale.inputs[1].default_value), (1., 1., .5))
            cloth = output.inputs["Fabric Light"].links[0].from_node
            cloth_margin = cloth.inputs[0].links[0].from_node
            self.assertEqual(cloth_margin.inputs[1].links[0].from_node, factor)
            offset = cloth_margin.inputs[0].links[0].from_node
            self.assertAlmostEqual(offset.inputs[1].default_value, 1.02)
            wrapped = offset.inputs[0].links[0].from_node
            self.assertEqual(wrapped.operation, "ADD")
            gain = wrapped.inputs[1].links[0].from_node
            self.assertEqual(gain.operation, "MULTIPLY")
            fill = gain.inputs[1].links[0].from_node
            self.assertEqual(fill.interpolation_type, "SMOOTHSTEP")
            for key, value in (("From Min", .81), ("From Max", .96), ("To Min", .55), ("To Max", .21)):
                self.assertAlmostEqual(fill.inputs[key].default_value, value)
            sky = gain.inputs[0].links[0].from_node.inputs[1].links[0].from_socket
            self.assertEqual(fill.inputs["Value"].links[0].from_socket, sky)
            self.assertEqual(sky.node.operation, "MAXIMUM")
            self.assertAlmostEqual(cloth.inputs["From Min"].default_value, -.014)
            self.assertAlmostEqual(cloth.inputs["From Max"].default_value, .014)
            for label in ("Light", "Skin Light", "Fabric Light"):
                other = output.inputs[label].links[0].from_node
                self.assertFalse(other.inputs["From Min"].is_linked)
                self.assertFalse(other.inputs["From Max"].is_linked)
        finally:
            bpy.data.scenes.remove(scene)
            for group in set(bpy.data.node_groups) - old_groups:
                bpy.data.node_groups.remove(group)
            if "lamp" in locals():
                bpy.data.objects.remove(lamp, do_unlink=True)
                bpy.data.lights.remove(sun)
                bpy.data.worlds.remove(world)

    def test_skin_visibility_uses_di_red_and_the_same_vertex_layer(self):
        import bpy
        from bp_lighting.toon_lighting import _skin_visibility

        tree = bpy.data.node_groups.new("Skin detail test", "ShaderNodeTree")
        key = bpy.data.node_groups.new("Skin key test", "ShaderNodeTree")
        image = bpy.data.images.new("Packed skin input", 2, 2)
        try:
            key.interface.new_socket(name="Vertex Red", in_out="INPUT", socket_type="NodeSocketFloat")
            key.interface.new_socket(name="Skin Light", in_out="OUTPUT", socket_type="NodeSocketFloat")
            light = tree.nodes.new("ShaderNodeGroup")
            light.node_tree = key
            tex = tree.nodes.new("ShaderNodeTexImage")
            tex.label = "BP Packed detail"
            self.assertIsNone(_skin_visibility(tree, light.outputs[0], .5))
            tex.image = image
            fallback = _skin_visibility(tree, light.outputs[0], .5)
            self.assertEqual(fallback.inputs[0].links[0].from_socket.name, "Red")
            split = tree.nodes.new("ShaderNodeSeparateColor")
            tree.links.new(split.outputs["Red"], light.inputs["Vertex Red"])
            gate = _skin_visibility(tree, light.outputs[0], .4)
            self.assertEqual(image.colorspace_settings.name, "Non-Color")
            self.assertEqual(image.alpha_mode, "CHANNEL_PACKED")
            self.assertTrue(gate.clamp)
            self.assertAlmostEqual(gate.inputs["From Min"].default_value, .4 - .5/255)
            self.assertAlmostEqual(gate.inputs["From Max"].default_value, .4 + .5/255)
            product = gate.inputs["Value"].links[0].from_node
            self.assertEqual(product.operation, "MULTIPLY")
            self.assertEqual(product.inputs[1].links[0].from_socket, split.outputs["Blue"])
            channel = product.inputs[0].links[0].from_socket
            self.assertEqual(channel.name, "Red")
            self.assertEqual(channel.node.inputs[0].links[0].from_node, tex)
            self.assertFalse(channel.node.outputs["Green"].is_linked)
        finally:
            bpy.data.node_groups.remove(tree)
            bpy.data.node_groups.remove(key)
            bpy.data.images.remove(image)

    def test_masked_outer_keeps_fabric_shading_and_clips_sp_alpha(self):
        import bpy
        from bp_lighting.materials import apply_outer_cutout
        from bp_lighting.toon_lighting import apply_shadow_tables, apply_creation_preview
        from types import SimpleNamespace

        mat = bpy.data.materials.new("Masked skirt")
        image = bpy.data.images.new("Skirt SP", 2, 2, alpha=True)
        old_groups = set(bpy.data.node_groups)
        try:
            mat.use_nodes = True
            tree = mat.node_tree
            shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
            mask = tree.nodes.new("ShaderNodeTexImage")
            mask.image, mask.label = image, "BP Specular mask"
            mesh = SimpleNamespace(materials=[mat], color_attributes={})
            obj = MagicMock(type="MESH", data=mesh)
            obj.get.return_value = "lower"
            scene = SimpleNamespace(objects=[obj])
            with patch("bp_lighting.materials.material_switch", return_value=False):
                apply_outer_cutout(mat, shader)
                self.assertFalse(shader.inputs["Alpha"].is_linked)
            with patch("bp_lighting.materials.material_switch", return_value=True), \
                    patch("bp_lighting.materials.material_scalar", return_value=.67):
                apply_outer_cutout(mat, shader)
            self.assertAlmostEqual(mat["bp_outer_cutoff"], .67)
            inverse = shader.inputs["Alpha"].links[0].from_node
            below = inverse.inputs[1].links[0].from_node
            self.assertEqual((inverse.operation, below.operation), ("SUBTRACT", "LESS_THAN"))
            self.assertEqual(below.inputs[0].links[0].from_socket, mask.outputs["Alpha"])
            self.assertAlmostEqual(below.inputs[1].default_value, .67)
            light = tree.nodes.new("ShaderNodeValue").outputs[0]
            with patch("bp_lighting.toon_lighting.key_factor", return_value=light), \
                    patch("bp_lighting.toon_lighting.avatar_family", return_value="OuterP"), \
                    patch("bp_lighting.toon_lighting.material_scalar", return_value=0):
                apply_shadow_tables(scene, daylight=False)
                self.assertEqual(mat["bp_vrc_shadow_table"], 0)
                apply_shadow_tables(scene)
                apply_creation_preview(scene)
            self.assertIn("BP lit and shadow palettes", tree.nodes)
            self.assertIn("BP creation daylight", tree.nodes)
            self.assertEqual(tree.get_output_node("EEVEE").inputs[0].links[0].from_node.type, "MIX_SHADER")
        finally:
            bpy.data.materials.remove(mat)
            bpy.data.images.remove(image)
            for group in set(bpy.data.node_groups) - old_groups:
                bpy.data.node_groups.remove(group)

    def test_cloth_visibility_keeps_occlusion_separate_from_di_green(self):
        import bpy
        import tempfile
        from pathlib import Path
        from bp_lighting.materials import upper_shadow_detail
        from bp_lighting.toon_lighting import DETAIL

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample_DI.png"
            image = bpy.data.images.new("Packed cloth input", 2, 2)
            image.filepath_raw = str(path)
            image.file_format = "PNG"
            image.save()
            bpy.data.images.remove(image)
            loaded = bpy.data.images.load(str(path))
            try:
                for family in ("Armor", "ArmorOuter", "Costume", "Outer", "OuterP", "Stockings",
                               "CostumeBlend", "Skin", None):
                    with self.subTest(family=family), patch("bp_lighting.toon_lighting.avatar_family", return_value=family), \
                            patch("bp_lighting.materials.material_scalar", return_value=.36):
                        tree = bpy.data.node_groups.new("Cloth visibility test", "ShaderNodeTree")
                        try:
                            upper_shadow_detail(tree, {"Packed detail": path}, "sample", "Col")
                            mask = tree.nodes[DETAIL]
                            if family in ("CostumeBlend", "Skin", None):
                                self.assertEqual(mask.inputs[1].links[0].from_socket.name, "Green")
                                mask = mask.inputs[0].links[0].from_node
                            else:
                                self.assertEqual(mask.type, "MAP_RANGE")
                            self.assertAlmostEqual(mask.inputs["From Min"].default_value, .36 - .5/255)
                            product = mask.inputs["Value"].links[0].from_node
                            self.assertEqual(product.operation, "MULTIPLY")
                            self.assertEqual([i.links[0].from_socket.name for i in product.inputs[:2]],
                                             ["Red", "Blue"])
                        finally:
                            bpy.data.node_groups.remove(tree)
                mat = bpy.data.materials.new("sample_socks")
                mat["bp_sock_side"] = "sockL"
                mat.use_nodes = True
                try:
                    with patch("bp_lighting.toon_lighting.avatar_family", return_value="Stockings"), \
                            patch("bp_lighting.materials.material_scalar", return_value=.5):
                        upper_shadow_detail(mat.node_tree, {"Packed detail": path,
                                            "Base Color": Path("Default_white_D.tga")}, mat.name, "Col")
                    mask = mat.node_tree.nodes[DETAIL].inputs[0].links[0].from_node
                    self.assertEqual(mask.operation, "MAXIMUM")
                    self.assertEqual(mask.inputs[1].links[0].from_node.attribute_name, "bp_stocking_waist")
                finally:
                    bpy.data.materials.remove(mat)
            finally:
                bpy.data.images.remove(loaded)

    def test_mouth_keeps_tongue_midtones_and_dark_cavity_separate_from_cloth(self):
        from bp_lighting.toon_lighting import _daylight_group
        mouth = _daylight_group("Mouth")
        self.assertNotEqual(mouth, _daylight_group("Costume"))
        curve = next(n for n in mouth.nodes if n.label == "Daylight response")
        sample = lambda x: curve.mapping.evaluate(curve.mapping.curves[3], x)
        self.assertTrue(.009 < sample(.05) < .024)
        self.assertTrue(.11 < sample(.205) < .15)
        self.assertTrue(.30 < sample(.35) < .35)
        self.assertTrue(.72 < sample(.86) < .78)

    def test_cloth_sky_fill_is_independent_of_legacy_and_skin_groups(self):
        from bp_lighting.toon_lighting import _daylight_group

        legacy = _daylight_group("Costume")
        cloth = _daylight_group("Costume", fabric=True)
        self.assertNotEqual(legacy, cloth)
        self.assertEqual(cloth, _daylight_group("Costume", fabric=True))
        for group in (legacy, _daylight_group("Skin"), _daylight_group("Hair")):
            self.assertFalse(any(n.label == "Cloth sky fill" for n in group.nodes))
        nodes = {n.label: n for n in cloth.nodes}
        chain = ("Cloth sky fill", "Cloth indirect light", "Cloth backlight", "Occluded folds", "Scene light")
        for before, after in zip(chain, chain[1:]):
            self.assertEqual(nodes[after].inputs[1].links[0].from_node, nodes[before])
        crease = nodes["Occluded folds"].inputs[0].links[0].from_node
        self.assertEqual(crease.inputs[1].links[0].from_socket.name, "Occlusion")
        back = nodes["Cloth backlight"].inputs[0].links[0].from_node
        self.assertEqual(crease.inputs[0].links[0].from_node, back)
        self.assertEqual(back.inputs[1].links[0].from_socket.name, "Backlight")
        tint = nodes["Cloth sky tint"]
        self.assertEqual(tint.inputs[0].links[0].from_socket.name, "Light")
        np.testing.assert_allclose(tint.inputs[1].default_value[:3], (.013,)*3)
        np.testing.assert_allclose(tint.inputs[2].default_value[:3], (.0245,)*3)
        limits = [(n.inputs["From Min"].default_value, n.inputs["From Max"].default_value,
                   n.inputs["To Min"].default_value, n.inputs["To Max"].default_value)
                  for n in cloth.nodes if n.type == "MAP_RANGE" and n.interpolation_type == "SMOOTHSTEP"
                  and n.inputs[0].links[0].from_socket.name == "Albedo"]
        np.testing.assert_allclose(sorted(limits), [(0., .11, 0., 1.), (.14, .30, 0., 1.), (.17, .49, 1., 0.)])

    def test_painted_face_keeps_nose_mask_without_white_lid_fallback(self):
        import bpy
        import tempfile
        from pathlib import Path
        from bp_lighting.materials import apply_face_detail

        mat = bpy.data.materials.new("Painted face")
        mat.use_nodes = True
        images = set(bpy.data.images)
        try:
            tree = mat.node_tree
            shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
            tree.links.new(tree.nodes.new("ShaderNodeRGB").outputs[0], shader.inputs["Base Color"])
            with tempfile.TemporaryDirectory() as directory:
                maps = {}
                for role, name in (("Packed detail", "Face_DI"), ("Base Color", "Face_D")):
                    path = Path(directory) / (name + ".png")
                    image = bpy.data.images.new(name, width=2, height=2)
                    image.filepath_raw = str(path)
                    image.file_format = "PNG"
                    image.save()
                    maps[role] = path
                apply_face_detail(mat, maps)
            split = tree.nodes["BP facial patches"]
            self.assertEqual(split.inputs[0].links[0].from_node.attribute_name, "bp_face_regions")
            self.assertNotIn("Upper lid · facial ink / skin", {n.label for n in tree.nodes})
            self.assertEqual(shader.inputs["Base Color"].links[0].from_node.label, "Face DI blue - tint coverage")
        finally:
            bpy.data.materials.remove(mat)
            for image in set(bpy.data.images) - images:
                bpy.data.images.remove(image)

    def test_ear_shading_preserves_both_palettes_when_outlines_are_disabled(self):
        import bpy
        from bp_character.ear_outline import EAR_REGION
        from bp_character.ear_post import CONTROL
        from bp_lighting.toon_lighting import ear_folds

        mat = bpy.data.materials.new("Ear DI")
        mat.use_nodes = True
        try:
            tree = mat.node_tree
            split = tree.nodes.new("ShaderNodeSeparateColor")
            tint = tree.nodes.new("ShaderNodeMixRGB")
            tint.label = "Face DI blue - tint coverage"
            tree.links.new(split.outputs["Blue"], tint.inputs[0])
            palette = tree.nodes.new("ShaderNodeMixRGB")
            tree.links.new(tint.outputs[0], palette.inputs[2])
            shadow = tuple(palette.inputs[1].default_value)
            # An ordinary face uses the same DI layout without an ear island.
            ear_folds(tree, palette)
            self.assertFalse(palette.inputs[1].is_linked)
            self.assertEqual(palette.inputs[2].links[0].from_node, tint)
            tree.nodes.new("ShaderNodeOutputAOV").aov_name = CONTROL
            ear_folds(tree, palette)
            dark, light = (palette.inputs[i].links[0].from_node for i in (1, 2))
            self.assertEqual(tuple(dark.inputs[1].default_value), shadow)
            self.assertEqual(light.inputs[1].links[0].from_node, tint)
            self.assertLess(dark.inputs[2].default_value[0], light.inputs[2].default_value[0])
            mask = dark.inputs[0].links[0].from_node
            self.assertEqual(light.inputs[0].links[0].from_node, mask)
            region = mask.inputs[1].links[0]
            self.assertEqual(region.from_socket.name, "Y")
            self.assertEqual(region.from_node.inputs[0].links[0].from_node.attribute_name, EAR_REGION)
            invert = mask.inputs[0].links[0].from_node
            self.assertEqual(invert.operation, "SUBTRACT")
            self.assertEqual(invert.inputs[1].links[0].from_socket, split.outputs["Red"])
        finally:
            bpy.data.materials.remove(mat)

    def test_preview_reuses_di_without_replacing_the_export_palettes(self):
        import bpy
        from bp_lighting.toon_lighting import _preview_material

        mat = bpy.data.materials.new("Test native hair")
        mat.use_nodes = True
        try:
            tree = mat.node_tree
            shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
            hair = tree.nodes.new("ShaderNodeBsdfDiffuse")
            strand = tree.nodes.new("ShaderNodeMixRGB")
            strand.label = "Hair palette with original DI"
            sun, coverage, shade, lit = [tree.nodes.new("ShaderNodeValue").outputs[0] for _ in range(4)]
            palette = tree.nodes.new("ShaderNodeMixRGB")
            for node, sources in ((strand, (coverage, shade, lit)), (palette, (sun, shade, strand.outputs[0]))):
                for dest, source in zip(node.inputs, sources):
                    tree.links.new(source, dest)
            tree.links.new(palette.outputs[0], hair.inputs[0])
            out = tree.nodes.new("ShaderNodeOutputMaterial")
            out.target = "EEVEE"
            out.is_active_output = True
            tree.links.new(hair.outputs[0], out.inputs[0])
            _preview_material(tree, shader, "Hair", hair.inputs[0])
            group = tree.nodes["BP creation daylight"]
            self.assertIn("Hair indirect tint", {n.label for n in group.node_tree.nodes})
            self.assertEqual(group.inputs["Warm Key"].default_value, 0.)
            self.assertFalse(group.inputs["Warm Key"].is_linked)
            self.assertEqual(group.inputs["Light"].links[0].from_socket, sun)
            self.assertEqual(group.inputs["Strands"].links[0].from_socket, coverage)
            self.assertEqual(palette.inputs[1].links[0].from_socket, shade)
            self.assertEqual(strand.inputs[2].links[0].from_socket, lit)
        finally:
            bpy.data.materials.remove(mat)


class ShadowTableTests(unittest.TestCase):
    def test_plain_material_records_unity_inputs_without_touching_shader(self):
        from types import SimpleNamespace
        from bp_lighting.toon_lighting import apply_shadow_tables

        mat = MagicMock()
        mat.name = "M_CH_skin_F000_bdu_000"
        shader = MagicMock(type="BSDF_PRINCIPLED")
        tree = mat.node_tree
        tree.nodes.__iter__.return_value = [shader]
        mesh = MagicMock(type="MESH")
        mesh.data.materials = [mat]
        props = {}
        mat.__setitem__.side_effect = props.__setitem__
        values = {"ShadowColorTable": 0, "SpecularThreshold": .6, "SpecularIntensity": 1.75, "AOThreshold": .42}
        with patch("bp_lighting.toon_lighting.avatar_family", return_value="Skin"), patch(
                "bp_lighting.toon_lighting.material_scalar", side_effect=lambda name, key, default: values[key]):
            apply_shadow_tables(SimpleNamespace(objects=[mesh]), daylight=False)
        tree.nodes.new.assert_not_called()
        tree.links.new.assert_not_called()
        shader.inputs.__getitem__.assert_not_called()
        self.assertEqual(props, {"bp_vrc_shadow_table": 0, "bp_vrc_skin_threshold": .6,
                                 "bp_vrc_skin_gain": 1.75, "bp_vrc_skin_ao": .42})

    def test_daylight_tone_curves_have_a_smooth_ordered_range(self):
        from bp_lighting.toon_lighting import DAYLIGHT_CURVES, IRRADIANCE

        for knots in (*DAYLIGHT_CURVES.values(), IRRADIANCE):
            samples = np.array(((0., 0.), *knots))
            self.assertTrue(np.all(np.diff(samples, axis=0) > 0))
            self.assertEqual(samples[-1, 0], 1.)
            self.assertLessEqual(samples[-1, 1], 1.)
        self.assertEqual(IRRADIANCE[-1], (1., 1.))

    def test_preview_routes_only_supported_materials_and_preserves_active_texture(self):
        from types import SimpleNamespace
        from bp_lighting.toon_lighting import apply_creation_preview

        for name, special, palette, role in (
            ("M_CH_skin_F000_fac_000.002", "", True, "Skin"),
            ("M_CH_F000_bdu_test", "", True, "Costume"),
            ("M_CH_F000_udp_vst_001_01.001", "", True, "Costume"),
            ("M_CH_F000_udu_vst_001_01", "", True, "Costume"),
            ("M_CH_cmn_brw_000.001", "", True, "Brow"),
            ("M_CH_F000_mouth.002", "", True, "Mouth"),
            ("Iris", "BP iris diffuse", False, "Iris"),
            ("Lashes", "Filtered eyelash coverage", False, "Lash"),
            ("Pony", "Hair palette under scene lighting", False, "Hair"),
            ("Unknown", "", False, None),
            ("Lens", "", True, None),
            ("Already graded", "", True, None),
        ):
            with self.subTest(name=name):
                mat = MagicMock()
                mat.name = name
                mat.get.return_value = name == "Lens"
                tree = mat.node_tree
                shader = MagicMock(type="BSDF_PRINCIPLED", label="")
                tex = MagicMock(type="TEX_IMAGE", label=special)
                tree.nodes.active = tex
                tree.nodes.__iter__.return_value = [shader, tex]
                mix = MagicMock()
                tree.nodes.get.side_effect = {
                    "BP lit and shadow palettes": mix if palette else None,
                    "BP creation daylight": name == "Already graded",
                }.get
                mesh = MagicMock(type="MESH")
                mesh.data.materials = [mat, mat]
                with patch("bp_lighting.toon_lighting._preview_material") as output:
                    output.side_effect = lambda *args, **kwargs: setattr(tree.nodes, "active", shader)
                    apply_creation_preview(SimpleNamespace(objects=[mesh]))
                    if role is None:
                        output.assert_not_called()
                    else:
                        output.assert_called_once()
                        self.assertEqual(output.call_args.args[2], role)
                        if role in {"Skin", "Costume"}:
                            self.assertIs(output.call_args.args[4], mix.inputs[0])
                            self.assertNotIn("inner", output.call_args.kwargs)
                    self.assertIs(tree.nodes.active, tex)

    def test_lookup_knots_and_achromatic_value_offset(self):
        # Client's linear-RGB conversion. YR is centered at 27 degrees and
        # the first intermediate position is 17 degrees, not 13.5.
        for index, shifts in enumerate(((-2.5, -5), (-7.5, -15), (-1.25, -2.5))):
            hue, sv = shadow_stops(index)
            positions, colors = zip(*hue)
            np.testing.assert_allclose(np.array(positions)[[1, 2]] * 360, [17, 27])
            np.testing.assert_allclose((np.array(colors)[[1, 2], 0] - .5) * 360, shifts)
            self.assertEqual(colors[0], colors[-1])
            positions, colors = zip(*sv)
            delta = np.interp(.55, positions, np.array(colors)[:, 1]) - .5
            self.assertAlmostEqual(.55 + delta, .3 if index == 0 else .52)

    def test_eye_parent_specialization_is_respected(self):
        def parent(family):
            return f"Parent = MaterialInstanceConstant'/Game/Character/Material/MI_CH_Avatar{family}.X'"
        for name, expected in (("Face", True), ("ArmorOuter", True), ("Eye", False),
                               ("Eyelash", False), ("Hair", False)):
            with self.subTest(name=name), patch("bp_lighting.toon_lighting.material_chain",
                                               return_value=[parent(name), parent("Skin")]):
                self.assertEqual(avatar_family("instance.001") in SURFACES, expected)

    def test_imported_skin_metallicity_is_reset_independently_of_specular_threshold(self):
        from bp_lighting.toon_lighting import apply_shadow_tables

        for family, expected in (("Skin", 0), ("Face", 0), ("Armor", .1), ("Eye", .1)):
            with self.subTest(family=family):
                mat = MagicMock()
                tree = mat.node_tree
                shader = MagicMock(type="BSDF_PRINCIPLED")
                tree.nodes.__iter__.return_value = [shader]
                tree.nodes.get.return_value = None
                metallic = shader.inputs["Metallic"]
                metallic.default_value = .1
                old_link = MagicMock()
                metallic.links = [old_link]
                body = MagicMock(type="MESH")
                body.data.materials = [mat]
                scene = MagicMock(objects=[body])
                with patch("bp_lighting.toon_lighting.avatar_family", return_value=family), \
                     patch("bp_lighting.toon_lighting.material_scalar", side_effect=lambda name, key, fallback: fallback), \
                     patch("bp_lighting.toon_lighting.key_factor"), patch("bp_lighting.toon_lighting.shadow_group"):
                    apply_shadow_tables(scene)
                self.assertEqual(metallic.default_value, expected)
                if expected == 0:
                    tree.links.remove.assert_called_once_with(old_link)
                else:
                    tree.links.remove.assert_not_called()

    def test_creation_sky_uses_world_z_with_independent_camera_background(self):
        from collections import defaultdict
        from types import SimpleNamespace
        from bp_lighting.toon_lighting import character_creation_sky

        tree = MagicMock()
        nodes = []
        def node(kind):
            item = SimpleNamespace(kind=kind, inputs=defaultdict(MagicMock), outputs=defaultdict(MagicMock))
            nodes.append(item)
            return item
        tree.nodes.new.side_effect = node
        background = node("background")
        tint = (.47, .78, 1.)
        character_creation_sky(tree, background, tint)
        _, axis, geo, below, sky, visible, path = nodes
        self.assertEqual(below.operation, "LESS_THAN")
        self.assertEqual(below.inputs[1].default_value, 0)
        np.testing.assert_allclose(sky.inputs[1].default_value[:3], np.multiply(tint, .99560546875))
        np.testing.assert_allclose(sky.inputs[2].default_value[:3], np.multiply(tint, [.397728, .445, .436089]))
        self.assertEqual(visible.inputs[2].default_value, (*tint, 1))
        for source, dest in ((geo.outputs["Position"], axis.inputs[0]), (axis.outputs["Z"], below.inputs[0]),
                             (below.outputs[0], sky.inputs[0]), (path.outputs["Is Camera Ray"], visible.inputs[0]),
                             (sky.outputs[0], visible.inputs[1]), (visible.outputs[0], background.inputs["Color"])):
            tree.links.new.assert_any_call(source, dest)
        self.assertEqual(background.inputs["Strength"].default_value, .8)

    def test_shared_specular_texture_keeps_cooked_space_regardless_of_material_order(self):
        from bp_lighting import materials
        from types import SimpleNamespace

        # Assign skin to each of the two set entries in turn. Both nodes
        # receive the very same image through Blender's check_existing.
        first, second = MagicMock(), MagicMock()
        image = MagicMock()
        obj = MagicMock(type="MESH")
        obj.get.return_value = "shoes"
        obj.data.materials = [first, second]
        api = MagicMock()
        api.context.scene.objects = [obj]
        api.data.images.load.return_value = image
        for skin, sock in ((first, second), (second, first)):
            skin.name, sock.name = "M_CH_skin_F000_bdl_000", "M_CH_F000_sho_socks"
            for mat in (skin, sock):
                mat.node_tree.nodes = [MagicMock(type="BSDF_PRINCIPLED"),
                                       SimpleNamespace(type="TEX_IMAGE", image=image)]
            with patch.dict("sys.modules", bpy=api), patch("bp_lighting.materials.attach_specular"), \
                 patch("bp_lighting.materials.material_chain", return_value=()), \
                 patch("bp_lighting.materials.textures", return_value={"Specular mask": "shared.tga"}), \
                 patch("bp_lighting.toon_lighting.avatar_family", return_value="Skin"):
                for expected in ("sRGB", "Non-Color"):
                    materials.apply(skin_mask_space=lambda path: expected)
                    self.assertEqual(image.colorspace_settings.name, expected)

    def test_skin_mask_honors_package_srgb_and_the_texture_default(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from bp_lighting.materials import skin_mask_colorspace
        from bp_assets.part_presets import fname

        names = ["None", "SRGB", "BoolProperty"]
        tag = fname(names, "SRGB") + fname(names, "BoolProperty") + bytes(8)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            asset = root / "texture-settings/Game/Spec.uasset"
            asset.parent.mkdir(parents=True)
            asset.write_bytes(b"header")
            image = root / "Game/Spec.tga"
            with patch("bp_lighting.materials.CACHE", root), patch("bp_assets.part_presets.names_from_header", return_value=names):
                for prop, expected in ((b"", "sRGB"), (tag + bytes([1, 0]), "sRGB"),
                                       (tag + bytes(2), "Non-Color")):
                    asset.with_suffix(".uexp").write_bytes(prop + fname(names, "None"))
                    self.assertEqual(skin_mask_colorspace(image, root / "missing", root), expected)

    def test_skin_highlight_gates_existing_specular_strength_by_direction_and_red_mask(self):
        from collections import defaultdict

        def node(*args, **kwargs):
            n = MagicMock(**kwargs)
            n.inputs = defaultdict(MagicMock)
            n.outputs = defaultdict(MagicMock)
            return n

        tree, shader, key = MagicMock(), node(), MagicMock()
        mask = node(type="TEX_IMAGE", label="BP Specular mask")
        tree.nodes.__iter__.return_value = [mask]
        target = shader.inputs["Specular IOR Level"]
        source = MagicMock()
        target.is_linked = True
        target.links = [MagicMock(from_socket=source)]
        created = []
        def create(kind):
            n = node(kind=kind)
            created.append(n)
            return n
        tree.nodes.new.side_effect = create
        skin_specular_gate(tree, shader, key, 0)
        tree.nodes.new.assert_not_called()
        skin_specular_gate(tree, shader, key, .6)
        geo, add, norm, dot, offset, power, ndotl, clamp, product, below, gate = (
            n for n in created if n.kind != "ShaderNodeSeparateColor")
        channels = next(n for n in created if n.kind == "ShaderNodeSeparateColor")
        self.assertEqual([n.operation for n in (add, norm, dot, offset, power, ndotl, clamp, product, below)],
                         ["ADD", "NORMALIZE", "DOT_PRODUCT", "ADD", "POWER", "DOT_PRODUCT",
                          "MAXIMUM", "MULTIPLY", "LESS_THAN"])
        self.assertEqual(power.inputs[1].default_value, 207.93658447265625)
        self.assertEqual(below.inputs[1].default_value, .6)
        self.assertEqual(gate.inputs[2].default_value, (0, 0, 0, 1))
        self.assertTrue(offset.use_clamp)
        for output, dest in ((mask.outputs["Color"], channels.inputs[0]),
                             (geo.outputs["Incoming"], add.inputs[0]), (key, add.inputs[1]),
                             (geo.outputs["Normal"], dot.inputs[0]), (norm.outputs["Vector"], dot.inputs[1]),
                             (channels.outputs["Red"], offset.inputs[1]), (key, ndotl.inputs[1]),
                             (below.outputs[0], gate.inputs[0]), (source, gate.inputs[1]),
                             (gate.outputs[0], target)):
            tree.links.new.assert_any_call(output, dest)


class SurfaceSamplingTests(unittest.TestCase):
    def test_planar_ear_is_continuous_at_uv_splits(self):
        points = np.float32([[0, 0, 0], [1, 0, 0], [1, 1, 0],
                             [0, 0, 0], [1, 1, 0], [0, 1, 0]])
        normals = ear_geometry_normals(points, np.array([[0, 1, 2], [3, 4, 5]]))
        np.testing.assert_allclose(normals, np.tile([0, 0, 1], (6, 1)))
        points[5, 2] = 1
        normals = ear_geometry_normals(points, np.array([[0, 1, 2], [3, 4, 5]]))
        np.testing.assert_allclose(normals[[0, 2]], normals[[3, 4]])
        self.assertGreater(normals[3, 0], 0)
        self.assertEqual(normals[1, 2], 1)

    def test_hair_filter_preserves_uniform_regions_and_wraps_the_uv_seam(self):
        for red, expected in ((.2, 0), (.55, .5), (.9, 1)):
            np.testing.assert_allclose(strand_light_coverage(np.full((4, 6), red)),
                                       expected, atol=1e-6)
        source = np.full((9, 4), .49, np.float32)
        source[:5, -1] = .64
        source[5:, :2] = .70
        filtered = strand_light_coverage(source)
        np.testing.assert_allclose(np.roll(filtered, 1, axis=1),
                                   strand_light_coverage(np.roll(source, 1, axis=1)))


if __name__ == "__main__":
    unittest.main()
