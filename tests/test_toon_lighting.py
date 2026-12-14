import unittest
from unittest.mock import MagicMock, patch

import numpy as np

from ear_post import ear_geometry_normals
from hair_shader import strand_light_coverage
from toon_lighting import SURFACES, avatar_family, shadow_stops, skin_specular_gate


class ShadowTableTests(unittest.TestCase):
    def test_plain_material_records_unity_inputs_without_touching_shader(self):
        from types import SimpleNamespace
        from toon_lighting import apply_shadow_tables

        mat = MagicMock()
        mat.name = "M_CH_skin_F000_bdu_000"
        shader = MagicMock(type="BSDF_PRINCIPLED")
        tree = mat.node_tree
        tree.nodes.__iter__.return_value = [shader]
        mesh = MagicMock(type="MESH")
        mesh.data.materials = [mat]
        props = {}
        mat.__setitem__.side_effect = props.__setitem__
        values = {"ShadowColorTable": 0, "SpecularThreshold": .6, "SpecularIntensity": 1.75}
        with patch("toon_lighting.avatar_family", return_value="Skin"), patch(
                "toon_lighting.material_scalar", side_effect=lambda name, key, default: values[key]):
            apply_shadow_tables(SimpleNamespace(objects=[mesh]), daylight=False)
        tree.nodes.new.assert_not_called()
        tree.links.new.assert_not_called()
        shader.inputs.__getitem__.assert_not_called()
        self.assertEqual(props, {"bp_vrc_shadow_table": 0, "bp_vrc_skin_threshold": .6, "bp_vrc_skin_gain": 1.75})

    def test_daylight_tone_curves_have_a_smooth_ordered_range(self):
        from toon_lighting import DAYLIGHT_CURVES, IRRADIANCE

        for knots in (*DAYLIGHT_CURVES.values(), IRRADIANCE):
            samples = np.array(((0., 0.), *knots))
            self.assertTrue(np.all(np.diff(samples, axis=0) > 0))
            self.assertEqual(samples[-1, 0], 1.)
            self.assertLessEqual(samples[-1, 1], 1.)
        self.assertEqual(IRRADIANCE[-1], (1., 1.))

    def test_preview_routes_only_supported_materials_and_preserves_active_texture(self):
        from types import SimpleNamespace
        from toon_lighting import apply_creation_preview

        for name, special, palette, role in (
            ("M_CH_skin_F000_fac_000.002", "", True, "Skin"),
            ("M_CH_F000_bdu_test", "", True, "Costume"),
            ("M_CH_cmn_brw_000.001", "", True, "Ink"),
            ("Iris", "BP iris diffuse", False, "Iris"),
            ("Lashes", "Filtered eyelash coverage", False, "Ink"),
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
                with patch("toon_lighting._preview_material") as output:
                    output.side_effect = lambda *args: setattr(tree.nodes, "active", shader)
                    apply_creation_preview(SimpleNamespace(objects=[mesh]))
                    if role is None:
                        output.assert_not_called()
                    else:
                        output.assert_called_once()
                        self.assertEqual(output.call_args.args[2], role)
                        if role in {"Skin", "Costume"}:
                            self.assertIs(output.call_args.args[4], mix.inputs[0])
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
            with self.subTest(name=name), patch("toon_lighting.material_chain",
                                               return_value=[parent(name), parent("Skin")]):
                self.assertEqual(avatar_family("instance.001") in SURFACES, expected)

    def test_imported_skin_metallicity_is_reset_independently_of_specular_threshold(self):
        from toon_lighting import apply_shadow_tables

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
                with patch("toon_lighting.avatar_family", return_value=family), \
                     patch("toon_lighting.material_scalar", side_effect=lambda name, key, fallback: fallback), \
                     patch("toon_lighting.key_factor"), patch("toon_lighting.shadow_group"):
                    apply_shadow_tables(scene)
                self.assertEqual(metallic.default_value, expected)
                if expected == 0:
                    tree.links.remove.assert_called_once_with(old_link)
                else:
                    tree.links.remove.assert_not_called()

    def test_creation_sky_uses_world_z_with_independent_camera_background(self):
        from collections import defaultdict
        from types import SimpleNamespace
        from toon_lighting import character_creation_sky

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

    def test_skin_mask_honors_package_srgb_and_the_texture_default(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from materials import skin_mask_colorspace
        from part_presets import fname

        names = ["None", "SRGB", "BoolProperty"]
        tag = fname(names, "SRGB") + fname(names, "BoolProperty") + bytes(8)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            asset = root / "texture-settings/Game/Spec.uasset"
            asset.parent.mkdir(parents=True)
            asset.write_bytes(b"header")
            image = root / "Game/Spec.tga"
            with patch("materials.CACHE", root), patch("part_presets.names_from_header", return_value=names):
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
