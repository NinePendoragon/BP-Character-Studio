import unittest
from types import SimpleNamespace

import numpy as np

from vrc.native_face import face_mapping, recover_opaque_uvs
from vrc.surface_ink import atlas_opaque, continuous_leg_uv, outline_topology, skin_specular


class SkinSpecularTest(unittest.TestCase):
    def test_gate_follows_skin_graph_and_reuses_the_map(self):
        node = SimpleNamespace
        class Image:
            colorspace_settings = node(name="sRGB")

        def branch(operation, value):
            math = node(type="MATH", operation=operation,
                        inputs=[None, node(is_linked=False, default_value=value)])
            return node(links=[node(from_node=math)])

        image = Image()
        mask = node(type="TEX_IMAGE", label="BP Specular mask", image=image)
        gate = node(type="MIX_RGB", label="AvatarSkin · specular threshold",
                    inputs=[branch("LESS_THAN", .55), branch("MULTIPLY", 1.75)])
        mat = node(name="M_CH_skin_F000_bdu_000.001", node_tree=node(nodes=[mask, gate]),
                   get=lambda key: None)
        cache = {}
        def write(source, dest, stem):
            self.assertIs(source, image)
            return stem + ".tga"
        data = skin_specular(mat, None, write, cache)
        self.assertEqual(data, dict(bodySkin=True, skinSP="BP_Skin_SP_0.tga", skinSRGB=True,
                                    skinThreshold=.55, skinGain=1.75))
        gate.inputs[1].links.clear()
        self.assertEqual(skin_specular(mat, None, None, cache), dict(data, skinGain=1.0))
        mat.node_tree.nodes.remove(gate)
        self.assertEqual(skin_specular(mat, None, None, {}), {"bodySkin": True})
        mat.get = {"bp_vrc_skin_threshold": .55, "bp_vrc_skin_gain": 1.75}.get
        self.assertEqual(skin_specular(mat, None, None, cache), data)

    def test_plain_hair_retains_highlight_map_and_game_values(self):
        from unittest.mock import patch
        import sys
        with patch.dict(sys.modules, {"bpy": SimpleNamespace()}):
            from vrc import export

        class Atlas(dict):
            label = "BP VRChat hair highlight"
            image = object()

        params = dict(exponent=3., fraction=.01, power=15., scale=1.5, intensity=.5)
        tree = SimpleNamespace(nodes=[Atlas(uv="UV1", **params)])
        with patch.object(export, "write_native_map", return_value="highlight.tga") as write:
            lit, (info, uv) = export.native_hair(tree, "base", None, 0, "UV0")
        self.assertEqual((lit, uv), ("base", "UV1"))
        write.assert_called_once_with(Atlas.image, None, "BP_Hair_0_HI2")
        self.assertEqual(info, dict(params, slot="BP_Hair_0", di="", diSRGB=True, hi="highlight.tga"))

    def test_excludes_costume_socks_and_facial_skin(self):
        for name in ("M_CH_F000_bdu_mdn_001_05", "M_CH_skin_F000_bdl_000_socks",
                     "M_CH_skin_F000_fac_000"):
            self.assertEqual(skin_specular(SimpleNamespace(name=name), None, None, {}), {})
        sock = SimpleNamespace(name="M_CH_skin_M000_bdl_000", get=lambda key: "dye")
        self.assertEqual(skin_specular(sock, None, None, {}), {})


class AtlasCoverageTest(unittest.TestCase):
    def test_leg_uv_joins_the_projected_seam_with_the_same_area(self):
        native = np.array([[[0., 0.], [1., 0.], [0., 1.]],
                           [[0., 1.], [1., 0.], [1., 1.]]])
        split = native * .25
        split[1] += .5
        chart = continuous_leg_uv(native, split)
        np.testing.assert_array_equal(chart[0, [1, 2]], chart[1, [1, 0]])
        np.testing.assert_allclose(chart[0, 1] - chart[0, 0], [.25, 0])
        np.testing.assert_allclose(chart[1, 2] - chart[1, 0], [.25, 0])

    def test_leg_uv_keeps_projection_for_tiled_or_collapsed_maps(self):
        projected = np.array([[[0., 0.], [1., 0.], [0., 1.]]])
        for invalid in [projected * 2, projected - 1, projected * 0, projected * np.nan]:
            self.assertIsNone(continuous_leg_uv(invalid, projected))
        self.assertIsNone(continuous_leg_uv(projected, projected * np.nan))

    def test_only_explicit_opaque_surfaces_bypass_atlas_cutout(self):
        alpha = SimpleNamespace(is_linked=False, default_value=1.0)
        bsdf = SimpleNamespace(type="BSDF_PRINCIPLED", inputs={"Alpha": alpha}, label="")
        tree = SimpleNamespace(nodes=[bsdf])
        self.assertTrue(atlas_opaque(tree, None, 1.0))
        self.assertFalse(atlas_opaque(tree, object(), 1.0))
        self.assertFalse(atlas_opaque(tree, None, .9))
        alpha.is_linked = True
        self.assertFalse(atlas_opaque(tree, None, 1.0))
        alpha.is_linked = False
        for extra in (SimpleNamespace(type="BSDF_TRANSPARENT", label=""),
                      SimpleNamespace(type="TEX_IMAGE", label="Filtered eyelash coverage"), bsdf):
            self.assertFalse(atlas_opaque(SimpleNamespace(nodes=[bsdf, extra]), None, 1.0))
        self.assertFalse(atlas_opaque(SimpleNamespace(nodes=[]), None, 1.0))


class OutlineTopologyTest(unittest.TestCase):
    def test_only_exact_coincident_corners_count_per_material(self):
        entries = [{"slot": "hair"}, {"slot": "mouth", "depthShift": -0.035}]
        points = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 0],
                           [0, 1e-8, 0], [0.5, 0, 0]], dtype=np.float32)
        # Two distinct points at a seam, a narrow triangle and three distinct
        # collinear points. Only the seam has an exactly zero-length edge.
        triangles = np.array([[0, 1, 2], [0, 1, 3], [0, 1, 4], [0, 1, 5]])
        result = outline_topology(entries, points, triangles, np.array([0, 1, 1, 0]))
        self.assertEqual(result, {"topologyVersion": 1, "faceCount": 4, "materials": [
            {"slot": "hair", "triangleCount": 2, "collapsedCount": 0},
            {"slot": "mouth", "depthShift": -0.035, "triangleCount": 2, "collapsedCount": 1}]})

    def test_invalid_outline_data_cannot_authorize_dropped_faces(self):
        triangle = np.array([[0, 1, 2]])
        points = np.eye(3)
        for ids in (np.array([-1]), np.array([1]), np.array([], dtype=int)):
            with self.assertRaises(ValueError):
                outline_topology([{"slot": "mouth"}], points, triangle, ids)
        points[1, 2] = np.nan
        with self.assertRaises(ValueError):
            outline_topology([{"slot": "mouth"}], points, triangle, np.array([0]))


class NativeFaceTest(unittest.TestCase):
    def test_inner_brow_requires_detached_skin_width_and_matching_bones(self):
        import json
        import struct
        from gltf_arrays import brow_ink_uvs

        data = bytearray()
        doc = {"accessors": [], "bufferViews": [], "skins": [{"joints": [0, 1, 2]}],
               "nodes": [{"name": n} for n in ("Head_J", "R_eyeblow_inner", "R_eyelid_up1")],
               "materials": [{"name": "M_CH_skin_F100_fac_01"}, {"name": "M_CH_brw_000"}]}

        def add(rows, kind):
            values = np.array(rows, dtype="<f4" if kind != "SCALAR" else "<u2")
            idx = len(doc["accessors"])
            doc["accessors"].append({"bufferView": idx, "count": len(values), "type": kind,
                                     "componentType": 5126 if kind != "SCALAR" else 5123})
            doc["bufferViews"].append({"byteOffset": len(data)})
            data.extend(values.tobytes())
            return idx

        points = np.arange(12 * 3).reshape(-1, 3)
        points[9] = points[6]  # seam to a mixed eye triangle
        joints = [[1, 0, 0, 0]] * 11 + [[2, 0, 0, 0]]
        attrs = {"POSITION": add(points, "VEC3"), "TEXCOORD_0": add([[.25,.875]]*12, "VEC2"),
                 "TEXCOORD_1": add([[1,0]]*3 + [[0,0]]*3 + [[1,0]]*6, "VEC2"),
                 "JOINTS_0": add(joints, "VEC4"), "WEIGHTS_0": add([[.9,.1,0,0]]*12, "VEC4")}
        doc["meshes"] = [{"primitives": [{"indices": add(range(12), "SCALAR"), "material": m,
                                           "attributes": attrs} for m in (1, 0)]}]
        meta = json.dumps(doc).encode()
        glb = bytes(12) + struct.pack("<I", len(meta)) + b"JSON" + meta + bytes(8) + bytes(data)
        self.assertEqual(brow_ink_uvs(glb), {j: (.25,.125) for j in (12,13,14)})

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

    def test_unity_shape_normals_preserve_uv_splits_and_static_frames(self):
        from hashlib import sha256
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from vrc.native_face import write_face_normals

        def node(tag, *props, children=()):
            return SimpleNamespace(id=tag, props=props, elems=children)

        mesh = node(b"Geometry", 1, b"Body", b"Mesh", children=[
            node(b"Vertices", [1., 2., 3., 0., 0., 0., 0., 1., 0.]),
            node(b"PolygonVertexIndex", [0, 1, -3, 1, 2, -1]),
            node(b"LayerElementUV", children=[
                node(b"UV", [0., 0., 1., 0., 1., 1., .5, .25]),
                node(b"UVIndex", [0, 1, 2, 1, 2, 3])])])
        opening = node(b"Geometry", 4, b"M_open_03\0\1Geometry", b"Shape", children=[
            node(b"Indexes", [0, 1]), node(b"Normals", [0.] * 6)])
        blinking = node(b"Geometry", 5, b"E_close_01", b"Shape", children=[
            node(b"Indexes", [0]), node(b"Normals", [.25, -.5, .125])])
        tree = node(b"", children=[
            node(b"Objects", children=[mesh, opening, blinking]),
            node(b"Connections", children=[node(b"C", b"OO", i, j)
                 for i, j in ((4, 3), (5, 6), (6, 2), (3, 2), (2, 1))])])
        with TemporaryDirectory() as tmp:
            fbx = Path(tmp) / "Avatar.fbx"
            fbx.write_bytes(b"trial")
            target = Path(tmp) / "FaceNormals.json"
            write_face_normals(tree, fbx, target)
            bake = json.loads(target.read_text())
            self.assertEqual(bake["sha256"], sha256(b"trial").hexdigest())
            self.assertEqual(bake["points"], [{"position": {"x": -1., "y": 2., "z": 3.},
                                               "uv": [{"x": 0., "y": 0.}, {"x": .5, "y": .25}]}])
            self.assertEqual(bake["frames"][0], {"name": "M_open_03", "indices": [], "normals": []})
            self.assertEqual(bake["frames"][1], {"name": "E_close_01", "indices": [0],
                                                  "normals": [{"x": -.25, "y": -.5, "z": .125}]})
            write_face_normals(tree, fbx, target, brow_uv={0: (.2,.4), 2: (.1,.7)},
                               brow_material={"di": "face.tga", "color": [.1,.2,.3]})
            ink = json.loads((target.parent / "BrowInk.json").read_text())
            self.assertEqual(ink["sha256"], bake["sha256"])
            self.assertEqual(ink["points"][0]["uv"], bake["points"][0]["uv"])
            self.assertEqual(ink["points"][1]["native"], {"x": .1, "y": .7})
            self.assertEqual(bake["frames"], json.loads(target.read_text())["frames"])
            blinking.elems[1].props[0][0] = float('nan')
            with self.assertRaisesRegex(ValueError, "E_close_01"):
                write_face_normals(tree, fbx, target)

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
