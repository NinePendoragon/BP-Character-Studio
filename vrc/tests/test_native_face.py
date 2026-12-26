import importlib.util
import unittest
from types import SimpleNamespace

import numpy as np

from vrc.native_face import face_mapping, recover_opaque_uvs
from vrc.surface_ink import atlas_opaque, continuous_leg_uv, ink_material, outline_topology, skin_specular


class EarInkTest(unittest.TestCase):
    def test_shading_without_ink_does_not_export_ear_outline_maps(self):
        class RegionData:
            def __len__(self):
                return 2

            def foreach_get(self, key, out):
                assert key == "vector"
                out[:] = [0, 1, 1, 0, 0, 0]

        tree = SimpleNamespace(nodes=[SimpleNamespace(bl_idname="ShaderNodeOutputAOV",
                                                     aov_name="BP Ear Outline")])
        for attrs in ({}, {"_BP_EAR_REGION": SimpleNamespace(data=RegionData())}):
            mesh = SimpleNamespace(attributes=attrs)
            self.assertIsNone(ink_material(tree, mesh, None, 0, None, {}))


class SkinSpecularTest(unittest.TestCase):
    def test_native_uv2_carries_only_body_and_fabric_channels(self):
        from vrc.surface_ink import detail_channels

        node = SimpleNamespace
        class Data(list):
            def foreach_get(self, key, out):
                out[:] = np.asarray(self).ravel()

        colors = Data([[.25, 0, .75, 1], [.125, 1, .5, 0], [1, 0, .875, 0]])
        mesh = node(color_attributes={"Color": node(domain="POINT", data=colors)},
                    loops=Data([2, 0, 1] * 4), polygons=[
                        node(material_index=i, loop_start=3*i, loop_total=3) for i in range(4)])
        slots = [({"nativeChannels": True}, ""), ({"nativeChannels": True, "detailVertex": False}, ""),
                 ({"nativeChannels": True}, ""), ({"accessoryInk": True}, "")]
        uv = np.full((12, 2), .375, np.float32)
        ears = np.zeros(12, bool)
        ears[6:9] = True
        detail_channels(mesh, slots, uv, ears)
        np.testing.assert_allclose(uv[:3], [[1, .875], [.25, .75], [.125, .5]])
        np.testing.assert_allclose(uv[3:6], 1.)
        np.testing.assert_allclose(uv[6:], .375)
        mesh.color_attributes.clear()
        detail_channels(mesh, slots, uv, ears)
        np.testing.assert_allclose(uv[:6], 1.)

    @unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender required")
    def test_native_di_requires_matching_mask_and_supported_threshold(self):
        import bpy
        from bp_lighting.toon_lighting import _skin_visibility
        from vrc.surface_ink import native_detail

        tree = bpy.data.node_groups.new("AvatarSkin visibility", "ShaderNodeTree")
        key = bpy.data.node_groups.new("AvatarSkin light", "ShaderNodeTree")
        image = bpy.data.images.new("DI", 2, 2)
        try:
            key.interface.new_socket(name="Vertex Red", in_out="INPUT", socket_type="NodeSocketFloat")
            key.interface.new_socket(name="Skin Light", in_out="OUTPUT", socket_type="NodeSocketFloat")
            light = tree.nodes.new("ShaderNodeGroup")
            light.node_tree = key
            tex = tree.nodes.new("ShaderNodeTexImage")
            tex.label, tex.image = "BP Packed detail", image
            split = tree.nodes.new("ShaderNodeSeparateColor")
            vertex = tree.nodes.new("ShaderNodeVertexColor")
            vertex.layer_name = "Color"
            tree.links.new(vertex.outputs[0], split.inputs[0])
            tree.links.new(split.outputs["Red"], light.inputs[0])
            gate = _skin_visibility(tree, light.outputs[0], .42)
            maps = {image: "di.tga"}
            result = native_detail(gate, "di.tga", maps)
            self.assertTrue(result["nativeChannels"] and result["detailVertex"])
            self.assertAlmostEqual(result["detailAO"], .42)
            self.assertFalse(native_detail(gate, "other.tga", maps))
            vertex.layer_name = "Other"
            self.assertFalse(native_detail(gate, "di.tga", maps))
            vertex.layer_name = "Color"
            product = gate.inputs[0].links[0].from_node
            tree.links.new(split.outputs["Green"], product.inputs[1])
            self.assertFalse(native_detail(gate, "di.tga", maps))
            tree.links.new(split.outputs["Blue"], product.inputs[1])
            gate.inputs["From Min"].default_value = .1
            self.assertFalse(native_detail(gate, "di.tga", maps))
        finally:
            bpy.data.node_groups.remove(tree)
            bpy.data.node_groups.remove(key)
            bpy.data.images.remove(image)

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
            from vrc import atlas_mesh, export

        class Atlas(dict):
            label = "BP VRChat hair highlight"
            image = object()

        params = dict(exponent=3., fraction=.01, power=15., scale=1.5, intensity=.5)
        tree = SimpleNamespace(nodes=[Atlas(uv="UV1", **params)])
        self.assertIs(export.native_hair, atlas_mesh.native_hair)
        with patch.object(atlas_mesh, "write_native_map", return_value="highlight.tga") as write:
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
    @unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender required")
    def test_pack_leg_rectangle_with_and_without_sync(self):
        import bpy
        from vrc.export import pack_atlas, select

        settings = bpy.context.scene.tool_settings
        original_sync = settings.use_uv_select_sync
        for sync in (False, True):
            with self.subTest(sync=sync):
                mesh = bpy.data.meshes.new("Leg packing")
                obj = bpy.data.objects.new(mesh.name, mesh)
                bpy.context.collection.objects.link(obj)
                materials = [bpy.data.materials.new(name) for name in ("M_CH_skin_M000_bdl_000", "Top")]
                try:
                    settings.use_uv_select_sync = sync
                    mesh.from_pydata([(x, y, 0) for x in (0, 1, 3, 4) for y in (0, 1)], [],
                                     [(0, 1, 2), (1, 3, 2), (4, 5, 6), (5, 7, 6)])
                    for mat in materials:
                        mesh.materials.append(mat)
                    mesh.polygons[2].material_index = mesh.polygons[3].material_index = 1
                    uv = mesh.uv_layers.new(name="Original")
                    panel = np.array([(.02, .02), (.42, .02), (.02, .42),
                                      (.42, .02), (.42, .42), (.02, .42)], np.float32)
                    uv.uv.foreach_set("vector", np.vstack((panel, panel + .5)).ravel())
                    mesh.uv_layers.active = mesh.uv_layers.new(name="Atlas")
                    select(obj)
                    bpy.ops.object.mode_set(mode="EDIT")
                    bpy.ops.mesh.select_all(action="SELECT")
                    self.assertEqual(pack_atlas(mesh, "Original", "Atlas", 4096), [materials[0].name])
                    bpy.ops.object.mode_set(mode="OBJECT")
                    packed = np.empty((12, 2), np.float32)
                    mesh.uv_layers["Atlas"].uv.foreach_get("vector", packed.ravel())
                    leg, top = packed[:6], packed[6:]
                    self.assertTrue(np.all((packed >= -1e-4) & (packed <= 1.0001)))
                    self.assertTrue(np.all(np.ptp(leg, axis=0) > .2))
                    self.assertTrue(np.any((leg.max(0) < top.min(0)) | (top.max(0) < leg.min(0))))
                finally:
                    if obj.mode == "EDIT":
                        bpy.ops.object.mode_set(mode="OBJECT")
                    bpy.data.objects.remove(obj, do_unlink=True)
                    bpy.data.meshes.remove(mesh)
                    for mat in materials:
                        bpy.data.materials.remove(mat)
                    settings.use_uv_select_sync = original_sync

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
        from bp_assets.gltf_arrays import brow_ink_uvs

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

    def test_solid_wig_avoids_opaque_neighbor_and_keeps_custom_dyes(self):
        from vrc.native_face import wig_coverage
        rgba = np.ones((64, 64, 4))
        rgba[:32, :32, 1] = 0
        donor = [[.6, .7], [.8, .7], [.6, .8]]
        missing = [[.1, .1], [.1, .2], [.11, .15]]
        uv = np.array([missing] + [donor] * 100)
        mask = wig_coverage(uv, rgba, [(1.,)*3])
        self.assertFalse(mask[8, 8])
        fixed = recover_opaque_uvs(uv, uv, mask, [np.arange(len(uv))])
        self.assertTrue(np.all(fixed[0] >= .6))
        np.testing.assert_equal(fixed[1:], uv[1:])
        self.assertIsNone(wig_coverage(uv[:2], rgba, [(1.,)*3]))
        gradient = wig_coverage(uv, rgba, [(1., 0., 1.), (1., 1., 1.)], byte_srgb=True)
        self.assertTrue(gradient.all())
        no_donor = recover_opaque_uvs(uv, uv, mask, [np.array([0])], required=False)
        np.testing.assert_equal(no_donor, uv)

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

    def test_face_palette_preserves_jaw_and_never_interpolates_between_tags(self):
        from vrc.native_face import face_palette_tags

        # A quad and a clean triangle share an edge. Only the first half
        # of the quad touches the seam, but both halves need its tag.
        triangles = np.array([[0, 1, 2], [1, 3, 2], [1, 4, 3]])
        polygons = np.array([8, 8, 13])
        blue = np.array([[0., .2, .9], [.2, 1., .9], [.2, .3, 1.]])
        jaw = np.array([.01, 0., 0., 0., 0.])
        encoded = face_palette_tags(blue, jaw, triangles, polygons)
        clear = encoded < -5.5
        np.testing.assert_array_equal(clear, [[False]*3, [False]*3, [True]*3])
        self.assertTrue((encoded >= -7).all() and (encoded <= -4).all())
        np.testing.assert_allclose(np.where(clear, -6., -4.) - encoded, blue)
        np.testing.assert_allclose(face_palette_tags(blue, jaw*0, triangles, polygons), -6. - blue)

    def test_nape_threshold_keeps_lit_cheeks_off_the_shadow_atlas(self):
        from vrc.native_face import face_palette_tags

        triangles = np.array([[0, 1, 2], [1, 3, 2], [1, 4, 3]])
        jaw = np.array([.5, .486, .3, .2, .6])
        starts = np.array([.486, .486, .8])
        blue = np.zeros((3, 3))
        tags = face_palette_tags(blue, jaw, triangles, np.arange(3), starts)
        np.testing.assert_array_equal(tags, [[-4]*3, [-6]*3, [-6]*3])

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

    def test_ear_normals_only_redirect_selected_fbx_corners(self):
        from vrc.native_face import _set_ear_normals

        def node(name, value=None, children=()):
            return SimpleNamespace(id=name, props=[value], elems=children)

        corners = node(b"PolygonVertexIndex", [0, 1, ~2, 2, 3, ~0])
        normals = node(b"Normals", [1., 0., 0., 0., 1., 0.])
        indices = node(b"NormalsIndex", [0, 0, 0, 1, 1, 1])
        layer = node(b"LayerElementNormal", children=(normals, indices))
        mesh = node(b"Geometry", children=(corners, layer))
        _set_ear_normals(mesh, 4, np.array([2]), np.array([[0., 0., 1.]]))
        np.testing.assert_array_equal(indices.props[0], [0, 0, 2, 2, 1, 1])
        np.testing.assert_array_equal(normals.props[0].reshape(-1, 3), np.eye(3))

    def test_local_lighting_roundtrips_mixed_binds_and_follows_expression(self):
        from vrc.native_face import FaceSurface

        surface = FaceSurface.__new__(FaceSurface)
        surface.indices = np.array([[0, 1], [0, 1]])
        surface.weights = np.array([[.3, .7], [.6, .4]])
        surface.normals = np.array([[0., 1., 0.], [0., 1., 0.]])
        axes = np.array([[0., -2., 0.], [2., 0., 0.], [0., 0., 2.]])
        bind = np.array([np.eye(4), np.diag([1., 2., .8, 1.])])
        turn = np.eye(4)
        turn[:2, :2] = [[0., -1.], [1., 0.]]
        surface.skin_matrices = lambda pose: turn @ bind if pose else bind
        target = np.array([[.6, 0., -.8]])
        surface.set_neutral_normals(np.array([0]), target, axes)
        np.testing.assert_allclose(surface.posed_normals({}, axes)[0], target[0])
        np.testing.assert_allclose(surface.posed_normals({"turn": True}, axes)[0], [0., .6, -.8])
        np.testing.assert_equal(surface.normals[1], [0., 1., 0.])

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
