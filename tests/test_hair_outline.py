import copy
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from bp_character.ear_outline import PREFIX, prepare_shells
from bp_character.face_surface import array
from bp_character.hair_outline import WEIGHTS, read_profile


class HairOutlineTests(unittest.TestCase):
    def test_wig_uses_authored_hair_only_for_solid_hair_surfaces(self):
        from pathlib import Path
        from bp_lighting.save_colors import authored_colors, authored_hat_hair
        parent = "Parent = MaterialInstanceConstant'/Game/Character/Material/MI_CH_AvatarHair.MI_CH_AvatarHair'"
        shade = "Name=ShadowColor_Black } ParameterValue = { R=0.1, G=0.2, B=0.3 }"
        color = "Name=BaseColor_Black } ParameterValue = { R=0.4, G=0.5, B=0.6 }"
        maps = {"Base Color": Path("wig_DI.tga"), "Dye mask": Path("Default_ID.tga")}
        layers = [color, parent + "\n" + shade + "\n" + color.replace("0.4", "0.9")]
        with patch("bp_lighting.save_colors.clothing_layers", return_value=layers):
            self.assertEqual(authored_hat_hair("hair", maps), ((.4, .5, .6), (.1, .2, .3)))
            self.assertEqual(authored_colors("hair"), {"Black": (.4, .5, .6)})
            for role, filename in (("Base Color", "band_D.tga"), ("Dye mask", "streaks_ID.tga")):
                self.assertIsNone(authored_hat_hair("hair", maps | {role: Path(filename)}))
        for layers in ([color, parent], [color, shade, parent.replace("AvatarHair", "Costume")]):
            with patch("bp_lighting.save_colors.clothing_layers", return_value=layers):
                self.assertIsNone(authored_hat_hair("band", maps))

    def test_wig_inherits_saved_hair_luts_and_uses_hat_bind_positions(self):
        from pathlib import Path
        import sys
        from bp_lighting import save_colors as colors
        from bp_lighting.save_colors import gradient_height
        class Material(dict):
            name = "M_CH_F000_har_crf_001_01"
            __hash__ = object.__hash__
        mat = Material(bp_slot="hat")
        obj = MagicMock(type="MESH")
        obj.get.return_value = "hat"
        obj.data.materials = [mat]
        obj.data.uv_layers = []
        bpy = SimpleNamespace(context=SimpleNamespace(scene=SimpleNamespace(objects=[obj])),
                              data=SimpleNamespace(screens=[]))
        hair = {"parts_color_1_id": 1, "parts_color_2_id": 2}
        saved = dict(gender=1, hair=hair, hat={"parts_color_id": 8}, hair_gradation_height=170,
                     hair_gradation_range=15, hair_gradation_parts_name="f_hairgradation_004",
                     hair_mesh_switch=[0, 1, 0, 0])
        maps = {"Base Color": colors.CACHE / "wig_DI.tga", "Dye mask": colors.CACHE / "Default_ID.tga"}
        ink = [(1., 0., 0.)] * 3 + [(0., 0., 1.)]
        shade = [(.5, 0., 0.)] * 3 + [(0., 0., .5)]
        with patch.dict(sys.modules, bpy=bpy), patch.object(colors, "textures", return_value=maps), \
                patch.object(colors, "authored_hat_hair", return_value=((.1,)*3, (.05,)*3)), \
                patch("bp_assets.part_presets.costume_ranges", return_value=[]), \
                patch.object(colors, "selected_texture", return_value=Path("curve.tga")), \
                patch("bp_lighting.hair_palette.hair_channels", side_effect=[ink, shade]) as lut, \
                patch("bp_lighting.dye_textures.bake", return_value=True) as bake:
            colors.apply_colors(saved, {}, {"table": True}, {}, meshes={"hat": "wig"})
        self.assertIs(lut.call_args.args[1], hair)
        np.testing.assert_allclose(bake.call_args.args[2], ink)
        args = bake.call_args.kwargs
        self.assertEqual(args["hair_mesh"], "wig")
        self.assertEqual(args["gradient"], Path("curve.tga"))
        self.assertEqual(args["shadows"], shade)
        self.assertEqual(args["switches"], saved["hair_mesh_switch"])
        self.assertEqual((args["height_setting"], args["range_setting"]), (163, 15))
        self.assertEqual(gradient_height(dict(saved, gender=0)), 170)
        self.assertTrue(mat["bp_wig"])

    def test_hair_bake_keeps_alternating_texels_at_native_width(self):
        from bp_lighting.dye_textures import bake

        size = (2048, 2)
        source = MagicMock(size=size, is_float=True)
        source.pixels.foreach_get.side_effect = lambda dst: dst.fill(1)
        mask = MagicMock(size=size)
        values = np.zeros((2, 2048, 4), dtype=np.float32)
        values[:, 1::2, 0] = 1
        mask.pixels.foreach_get.side_effect = lambda dst: np.copyto(dst, values.ravel())
        images = MagicMock()
        images.load.side_effect = [source, mask]
        images.get.return_value = None
        output = MagicMock(size=size)
        images.new.return_value = output
        mat = MagicMock()
        mat.name = "hair"
        inks = np.array([[0,0,0], [1,1,1], [0,0,0], [0,0,0]], dtype=np.float32)
        bpy = SimpleNamespace(data=SimpleNamespace(images=images))
        with patch.dict("sys.modules", bpy=bpy):
            self.assertTrue(bake(mat, {"Base Color": "DI", "Dye mask": "ID"}, inks,
                                 tint_from_mask=True, switches=(1,0,0,0)))
        images.new.assert_called_once_with("BP dye hair", *size, alpha=True)
        result = output.pixels.foreach_set.call_args.args[0].reshape(2, 2048, 4)
        np.testing.assert_allclose(result[..., 0], values[..., 0], atol=1e-6)

    def test_dye_bake_keeps_both_axes_of_rectangular_sources(self):
        from bp_lighting.dye_textures import bake, linear_to_srgb

        source = MagicMock(size=(1, 3), is_float=True)
        source.pixels.foreach_get.side_effect = lambda buf: np.copyto(
            buf.reshape(3, 4), np.float32([[.2, .2, .2, 1], [.4, .4, .4, 1], [.8, .8, .8, 1]]))
        mask = MagicMock(size=(2048, 1))
        def stripes(buf):
            buf.fill(0)
            buf.reshape(2048, 4)[1::2, 0] = 1
        mask.pixels.foreach_get.side_effect = stripes
        images = MagicMock()
        images.load.side_effect = [source, mask]
        images.get.return_value = None
        image = MagicMock(size=(2048, 3))
        images.new.return_value = image
        mat = MagicMock()
        mat.name = "dye"
        inks = np.array([[0, 0, 0], [1, 1, 1], [0, 0, 0], [0, 0, 0]], dtype=np.float32)
        with patch.dict("sys.modules", bpy=SimpleNamespace(data=SimpleNamespace(images=images))):
            bake(mat, {"Base Color": "D", "Dye mask": "ID"}, inks)
        images.new.assert_called_once_with("BP dye dye", 2048, 3, alpha=True)
        rgb = image.pixels.foreach_set.call_args.args[0].reshape(3, 2048, 4)
        np.testing.assert_array_equal(rgb[:, ::2, 0], 0)
        expected = linear_to_srgb(np.float32([.2, .4, .8]))
        np.testing.assert_allclose(rgb[:, 1::2, 0], np.tile(expected[:, None], (1, 1024)))

    def test_strands_use_di_red_and_saved_shadow_palette(self):
        from bp_lighting.dye_textures import bake, linear_to_srgb

        di = np.array([[0, 1, 1, 1], [linear_to_srgb(.55), 0, 1, 1], [1, 0, 0, 1]], dtype=np.float32)
        source = MagicMock(size=(3, 1), is_float=False)
        source.pixels.foreach_get.side_effect = lambda buf: np.copyto(buf, di.ravel())
        mask = MagicMock(size=(3, 1))
        mask.pixels.foreach_get.side_effect = lambda buf: buf.fill(0)
        images = MagicMock()
        images.load.side_effect = [source, mask]
        images.get.return_value = None
        output = MagicMock(size=(3, 1))
        images.new.return_value = output
        mat = MagicMock()
        mat.name = "hair"
        lit = np.tile([.8, .6, .4], (4, 1)).astype(np.float32)
        shade = np.tile([.2, .12, .15], (4, 1)).astype(np.float32)
        with patch.dict("sys.modules", bpy=SimpleNamespace(data=SimpleNamespace(images=images))):
            self.assertTrue(bake(mat, {"Base Color": "hair_DI.tga", "Dye mask": "hair_ID.tga"}, lit,
                                 tint_from_mask=True, shadows=shade))
        got = output.pixels.foreach_set.call_args.args[0].reshape(3, 4)
        np.testing.assert_allclose(got[:, :3], linear_to_srgb([shade[0], (shade[0]+lit[0])/2, lit[0]]),
                                   atol=1e-6)
        np.testing.assert_array_equal(got[:, 3], 1)
        self.assertEqual(source.colorspace_settings.name, "sRGB")
        self.assertEqual(source.alpha_mode, "CHANNEL_PACKED")
        self.assertEqual(mask.colorspace_settings.name, "Non-Color")

    def test_live_strands_sample_native_di_before_the_clamped_ramp(self):
        from bp_lighting.hair_shader import STRAND_TAPS, strand_coverage

        tree = MagicMock()
        nodes = {}
        def make_node(kind):
            node = MagicMock()
            node.inputs = {key: MagicMock() for key in (0, 1, 2, "Vector")}
            node.outputs = {key: MagicMock() for key in (0, "UV", "Color", "Red")}
            nodes.setdefault(kind, []).append(node)
            return node
        tree.nodes.new.side_effect = make_node
        source = MagicMock(size=(2048, 1024))
        result = strand_coverage(tree, source)
        ramps = [node for node in nodes["ShaderNodeMath"] if node.operation == "MULTIPLY_ADD"]
        self.assertEqual(len(ramps), len(STRAND_TAPS))
        for (x, y), offset, tex, red, ramp in zip(STRAND_TAPS, nodes["ShaderNodeVectorMath"],
                nodes["ShaderNodeTexImage"], nodes["ShaderNodeSeparateColor"], ramps):
            self.assertEqual(offset.inputs[1].default_value, (x / 2048, y / 1024, 0))
            self.assertIs(tex.image, source)
            self.assertEqual(tex.interpolation, "Linear")
            tree.links.new.assert_any_call(offset.outputs[0], tex.inputs["Vector"])
            tree.links.new.assert_any_call(tex.outputs["Color"], red.inputs[0])
            tree.links.new.assert_any_call(red.outputs["Red"], ramp.inputs[0])
            self.assertTrue(ramp.use_clamp)
            self.assertEqual((ramp.inputs[1].default_value, ramp.inputs[2].default_value), (10, -5))
        mean = nodes["ShaderNodeMath"][-1]
        self.assertEqual(mean.operation, "MULTIPLY")
        self.assertEqual(mean.inputs[1].default_value, 1 / len(STRAND_TAPS))
        self.assertIs(result, mean.outputs[0])

    def test_bake_filters_packed_channels_at_wrapped_texel_centers(self):
        from bp_lighting.dye_textures import resample_uv

        pixels = np.float32([[[0, 1], [1, 0]]])
        expected = np.float32([.25, .25, .75, .75])
        resized = resample_uv(pixels, 4, 3)
        np.testing.assert_allclose(resized[..., 0], np.tile(expected, (3, 1)))
        np.testing.assert_allclose(resized[..., 1], 1 - resized[..., 0])
        np.testing.assert_array_equal(pixels, [[[0, 1], [1, 0]]])

    def test_cooked_hair_color_spaces_and_explicit_texture_override(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from bp_lighting.hair_shader import hair_srgb

        with TemporaryDirectory() as folder:
            root = Path(folder)
            for asset in ("F000_har_mid_000_00_DI", "M000_har_pony_003_00_ID", "C000_gra_004_MASK"):
                self.assertTrue(hair_srgb(root / (asset + ".tga")))
            for asset in ("F000_har_mid_000_00_ID", "C000_gra_000_MASK", "F000_har_mid_000_00_HI2"):
                self.assertFalse(hair_srgb(root / (asset + ".tga")))
            (root / "custom_DI.props.txt").write_text("SRGB = false\n")
            self.assertFalse(hair_srgb(root / "custom_DI.tga"))

    def test_highlight_checks_alpha_of_the_two_filtered_samples(self):
        from bp_lighting.hair_highlight import highlight_mask
        from collections import defaultdict

        tree = MagicMock()
        created = []
        def make_node(kind):
            n = SimpleNamespace(kind=kind, inputs=defaultdict(MagicMock), outputs=defaultdict(MagicMock))
            created.append(n)
            return n
        tree.nodes.new.side_effect = make_node
        image = SimpleNamespace(size=(1024, 1024), colorspace_settings=SimpleNamespace())
        with patch("bp_lighting.materials.material_scalar", side_effect=lambda name, key, default: default):
            highlight_mask(tree, image, "UV1", "mid")
        start, end = [n for n in created if n.kind == "ShaderNodeTexImage"]
        self.assertEqual((start.interpolation, end.interpolation), ("Linear", "Linear"))
        same = next(n for n in created if getattr(n, "operation", "") == "COMPARE")
        tree.links.new.assert_any_call(start.outputs["Alpha"], same.inputs[0])
        tree.links.new.assert_any_call(end.outputs["Alpha"], same.inputs[1])
        self.assertEqual(same.inputs[2].default_value, 0)

    def test_sloping_strand_edges_have_smaller_steps_without_shifting_the_strand(self):
        from bp_lighting.hair_shader import strand_light_coverage

        y, x = np.indices((96, 128))
        for slope in (0.25, -0.25):
            red = (x > 64 + slope * (y - 48)).astype(np.float32)
            filtered = strand_light_coverage(red)
            # Integrated coverage gives the fractional edge position per row.
            before, after = (a[5:-5].sum(axis=1) for a in (red, filtered))
            self.assertLess(np.std(np.diff(after)), .7 * np.std(np.diff(before)))
            self.assertLess(abs((after - before).mean()), .05)
        for line in (x == 64, x == y, x % 2 == 0):
            np.testing.assert_array_equal(strand_light_coverage(line.astype(np.float32))[2:-2, 2:-2],
                                          line[2:-2, 2:-2])

    def test_multiline_master_highlight_parameter_and_instance_precedence(self):
        from bp_lighting.materials import material_scalar

        master = "{\n Value = 0.01\n Name = SpecularBaseReflectFraction\n Group = None\n}"
        instance = "ParameterInfo = { Name=SpecularBaseReflectFraction }\nParameterValue = 0.2"
        with patch("bp_lighting.materials.material_chain", return_value=[master]):
            self.assertEqual(material_scalar("hair", "SpecularBaseReflectFraction", None), .01)
        with patch("bp_lighting.materials.material_chain", return_value=[instance, master]):
            self.assertEqual(material_scalar("hair", "SpecularBaseReflectFraction", None), .2)

    def test_game_parameters_in_metres(self):
        values = dict(DistanceNear=0.5, DistanceMiddle=400, DistanceFar=1000,
                      WeightNear=0.07, WeightMiddle=0.4, WeightFar=0.5,
                      VertexPower=1.0, Z_Shift=-4.5)
        with patch("bp_character.hair_outline.material_scalar", side_effect=lambda _, key, default: values.get(key, default)):
            profile = read_profile("instance")
            self.assertEqual(profile.distances, (0.005, 4, 10))
            np.testing.assert_allclose(profile.widths, (0.0007, 0.004, 0.005))
            self.assertEqual(profile.depth_shift, -0.045)
            values["DistanceMiddle"] = values["DistanceNear"]
            self.assertIsNone(read_profile("instance"))
            del values["Z_Shift"]
            self.assertIsNone(read_profile("instance"))

    def test_shell_keeps_independent_width_and_depth_channels(self):
        name = "M_CH_Outline_har_C000"
        data = bytearray()
        model = dict(materials=[{"name": name}, {"name": "hair"}], bufferViews=[], accessors=[])

        def accessor(values, dtype, component, kind):
            a = np.array(values, dtype=dtype)
            model["accessors"].append(dict(bufferView=len(model["bufferViews"]), type=kind,
                                           componentType=component, count=len(a)))
            model["bufferViews"].append(dict(byteOffset=len(data), byteLength=a.nbytes))
            data.extend(a.tobytes())
            return len(model["accessors"]) - 1

        pos = accessor([[0, 0, 0], [1, 0, 0], [0, 1, 0]], "<f4", 5126, "VEC3")
        norm = accessor([[0, 0, 1]] * 3, "<f4", 5126, "VEC3")
        colors = [[0, 102, 255, 255], [127, 255, 0, 255], [127, 178, 6, 255]]
        color = accessor(colors, "u1", 5121, "VEC4")
        indices = accessor([0, 2, 1], "<u2", 5123, "SCALAR")
        shell = dict(material=0, attributes=dict(POSITION=pos, NORMAL=norm, COLOR_0=color), indices=indices)
        surface = dict(material=1, attributes=shell["attributes"].copy(), indices=indices)
        original = copy.deepcopy(surface)
        model["meshes"] = [dict(primitives=[surface, shell])]
        with patch("bp_character.ear_outline.style", return_value=({"name": PREFIX + name}, .0007, 1)):
            baked = prepare_shells(model, bytes(data))
        self.assertEqual(surface, original)
        self.assertEqual(shell["indices"], indices)
        self.assertEqual(shell["attributes"]["NORMAL"], norm)
        self.assertNotIn("COLOR_0", shell["attributes"])
        rgb = array(model, baked, shell["attributes"][WEIGHTS])
        np.testing.assert_allclose(rgb, np.asarray(colors)[:, :3] / 255)
        xyz = array(model, baked, shell["attributes"]["POSITION"])
        np.testing.assert_allclose(xyz[:, 2], -.0007 * rgb[:, 0])
        np.testing.assert_array_equal(array(model, baked, pos)[:, 2], 0)
