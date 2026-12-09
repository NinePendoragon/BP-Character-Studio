import copy
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

from ear_outline import PREFIX, prepare_shells
from face_surface import array
from hair_outline import WEIGHTS, read_profile


class HairOutlineTests(unittest.TestCase):
    def test_hair_bake_keeps_alternating_texels_at_native_width(self):
        from dye_textures import bake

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

    def test_strands_use_di_red_and_saved_shadow_palette(self):
        from dye_textures import bake, linear_to_srgb

        di = np.array([[0, 1, 1, 1], [.55, 0, 1, 1], [1, 0, 0, 1]], dtype=np.float32)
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
            self.assertTrue(bake(mat, {"Base Color": "DI", "Dye mask": "ID"}, lit,
                                 tint_from_mask=True, shadows=shade))
        got = output.pixels.foreach_set.call_args.args[0].reshape(3, 4)
        np.testing.assert_allclose(got[:, :3], linear_to_srgb([shade[0], (shade[0]+lit[0])/2, lit[0]]),
                                   atol=1e-6)
        np.testing.assert_array_equal(got[:, 3], 1)
        self.assertEqual(source.colorspace_settings.name, "Non-Color")

    def test_strand_coverage_is_filtered_after_converting_native_texels(self):
        from hair_shader import strand_coverage
        source = MagicMock(size=(3, 1))
        source.name = "hair_DI"
        di = np.float32([[.45, 0, 0, 1], [.55, 0, 0, 1], [.75, 0, 0, 1]])
        source.pixels.foreach_get.side_effect = lambda buf: np.copyto(buf, di.ravel())
        images = MagicMock()
        images.get.return_value = None
        with patch.dict("sys.modules", bpy=SimpleNamespace(data=SimpleNamespace(images=images))):
            strand_coverage(MagicMock(), source)
        images.new.assert_called_once_with("BP strand coverage hair_DI", 3, 1, alpha=False)
        coverage = images.new.return_value.pixels.foreach_set.call_args.args[0].reshape(3, 4)
        np.testing.assert_allclose(coverage[:, 0], [0, .5, 1], atol=1e-6)
        images.new.return_value.pack.assert_called_once()

    def test_multiline_master_highlight_parameter_and_instance_precedence(self):
        from materials import material_scalar

        master = "{\n Value = 0.01\n Name = SpecularBaseReflectFraction\n Group = None\n}"
        instance = "ParameterInfo = { Name=SpecularBaseReflectFraction }\nParameterValue = 0.2"
        with patch("materials.material_chain", return_value=[master]):
            self.assertEqual(material_scalar("hair", "SpecularBaseReflectFraction", None), .01)
        with patch("materials.material_chain", return_value=[instance, master]):
            self.assertEqual(material_scalar("hair", "SpecularBaseReflectFraction", None), .2)

    def test_game_parameters_in_metres(self):
        values = dict(DistanceNear=0.5, DistanceMiddle=400, DistanceFar=1000,
                      WeightNear=0.07, WeightMiddle=0.4, WeightFar=0.5,
                      VertexPower=1.0, Z_Shift=-4.5)
        with patch("hair_outline.material_scalar", side_effect=lambda _, key, default: values.get(key, default)):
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
        with patch("ear_outline.style", return_value=({"name": PREFIX + name}, .0007, 1)):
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
