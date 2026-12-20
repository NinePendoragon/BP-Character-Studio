"""Exercise Blender's armature and geometry nodes on an animated three-vertex face."""
import importlib.util
import math
import unittest


@unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender required")
class FaceLightingTests(unittest.TestCase):
    def test_high_sun_does_not_relight_downward_chin_normals(self):
        import bpy
        from face_lighting import _face_incidence

        tree = bpy.data.node_groups.new("Under chin", "ShaderNodeTree")
        try:
            dot = tree.nodes.new("ShaderNodeVectorMath")
            dot.operation = "DOT_PRODUCT"
            for target in dot.inputs[:2]:
                tree.links.new(tree.nodes.new("ShaderNodeCombineXYZ").outputs[0], target)
            result = _face_incidence(tree, dot).node
            self.assertEqual(result.operation, "MULTIPLY_ADD")
            self.assertEqual(result.inputs[2].links[0].from_socket, dot.outputs["Value"])
            wrap = result.inputs[0].links[0].from_node
            self.assertEqual(wrap.type, "MAP_RANGE")
            self.assertTrue(wrap.clamp)
            self.assertAlmostEqual(wrap.inputs["From Min"].default_value, 0.)
            self.assertAlmostEqual(wrap.inputs["To Min"].default_value, .14)
            self.assertEqual(wrap.inputs[0].links[0].from_socket.name, "Z")
        finally:
            bpy.data.node_groups.remove(tree)

    def test_shared_skin_normals_follow_rotation_but_not_translation(self):
        import bpy
        from face_lighting import INDEX, NORMAL, MODIFIER, install

        scene = bpy.context.scene
        bpy.ops.object.armature_add()
        rig = bpy.context.object
        mesh = bpy.data.meshes.new("Test face")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0),
                          (0, 0, 1), (1, 0, 1), (0, 1, 1)], [], [(0, 1, 2), (3, 4, 5)])
        body = bpy.data.objects.new(mesh.name, mesh)
        scene.collection.objects.link(body)
        mat = bpy.data.materials.new("M_CH_skin_test")
        mat.use_nodes = True
        mesh.materials.append(mat)
        group = body.vertex_groups.new(name=rig.data.bones[0].name)
        group.add([0, 1, 2], 1., 'REPLACE')
        body.modifiers.new("Test armature", "ARMATURE").object = rig
        source = None
        try:
            ids = mesh.attributes.new("bp_face_vertex_id", "INT", "POINT")
            ids.data.foreach_set("value", [1, 2, 3, 0, 0, 0])
            install(body)
            self.assertNotIn(INDEX, mesh.attributes)
            mat.node_tree.nodes.new('ShaderNodeGroup').name = "BP creation daylight"
            install(body)
            install(body)
            self.assertEqual(len(body.modifiers), 2)
            nodes = body.modifiers[MODIFIER].node_group.nodes
            source = next(n.inputs["Object"].default_value for n in nodes if n.type == 'OBJECT_INFO')
            self.assertTrue(source.hide_render)
            bone = rig.pose.bones[0]
            bone.rotation_mode = 'XYZ'
            for angle in (0., math.pi/4, -math.pi/2):
                bone.location = (angle, 2., -3.)
                bone.rotation_euler.x = angle
                bpy.context.view_layer.update()
                normal = (bone.matrix @ bone.bone.matrix_local.inverted()).to_3x3().col[2]
                result = body.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
                self.assertEqual(len(result.vertices), 6)
                values = result.attributes[NORMAL].data
                for i in range(3):
                    self.assertLess((values[i].vector - normal).length, 1e-5)
                    self.assertEqual(values[i+3].vector.length, 0)
        finally:
            for obj in (body, source, rig):
                if obj:
                    bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.materials.remove(mat)

    def test_jaw_falloff_is_local_and_scales_with_the_head(self):
        import numpy as np
        from face_lighting import _jaw_falloff

        points = np.array([(-.5, 0, 0), (.5, 0, 0), (0, 0, 0),
                           (0, .03, 0), (0, .06, 0), (0, .2, 0)], dtype=np.float32)
        jaw, face = np.arange(3), np.arange(2, 6)
        for scale in (.1, 1., 3.):
            np.testing.assert_allclose(_jaw_falloff(points*scale, jaw, face),
                                       [1., .5625, 0., 0.], atol=1e-6)
        np.testing.assert_array_equal(_jaw_falloff(points, jaw[2:], face), np.zeros(4))

    def test_jaw_falloff_rejects_high_cheek_in_either_projection(self):
        import numpy as np
        from face_lighting import _jaw_falloff

        # Two segments rise directly above the lower edge in one view only.
        points = np.array([(-.5, -.5, 0), (.5, .5, 0), (0, 0, 0),
                           (0, .2, .12), (.2, 0, .12), (-.2, -.2, .12),
                           (0, 0, .052)], dtype=np.float32)
        weights = _jaw_falloff(points, np.arange(6), np.arange(2, 7))
        np.testing.assert_allclose(weights[:4], [1., 0., 0., 1.], atol=1e-6)
        self.assertAlmostEqual(weights[4], .5 * (1 - (.052 / .06)**2)**2, places=6)

    def test_jaw_visibility_follows_face_size_and_only_gates_upper_skin(self):
        import bpy
        import numpy as np
        from face_lighting import _neck_shadow
        from toon_lighting import _daylight_group

        mat = bpy.data.materials.new("M_CH_skin_F000_bdu_000")
        mat.use_nodes = True
        mesh = bpy.data.meshes.new("Neck")
        try:
            mesh.from_pydata([(0, 0, 0), (2, 0, 0), (0, 1, 0),
                              (0, 0, -.1), (2, 0, -.49), (0, 1, -1),
                              (0, 0, -.01), (2, 0, -.01), (0, 1, -.01)],
                             [], [(3, 4, 5), (6, 7, 8)])
            mesh.materials.append(mat)
            mesh.materials.append(None)
            mesh.polygons[1].material_index = 1
            tree = mat.node_tree
            daylight = tree.nodes.new("ShaderNodeGroup")
            daylight.name = "BP creation daylight"
            daylight.node_tree = _daylight_group("Skin")
            palette = tree.nodes.new("ShaderNodeMixRGB")
            palette.name = "BP lit and shadow palettes"
            tree.links.new(tree.nodes.new("ShaderNodeValue").outputs[0], palette.inputs[0])
            _neck_shadow(mesh, np.arange(3))
            weights = [v.value for v in mesh.attributes["bp_jaw_shadow"].data]
            np.testing.assert_allclose(weights, [0, 0, 0, 1, .5, 0, 0, 0, 0], atol=1e-5)
            self.assertEqual(palette.inputs[0].links[0].from_socket,
                             daylight.inputs["Light"].links[0].from_socket)
            self.assertFalse(any(s.is_linked for s in palette.inputs[1:]))
        finally:
            bpy.data.meshes.remove(mesh)
            bpy.data.materials.remove(mat)

    def test_under_ear_shadow_crosses_split_skin_vertices(self):
        import bpy
        import numpy as np
        from face_lighting import _neck_shadow
        from toon_lighting import _daylight_group

        mesh = bpy.data.meshes.new("Split neck")
        materials = []
        try:
            # Separate islands on the upper body, back of head and face.
            # The two head materials meet at the same point under the ear.
            mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 0, -.6),
                              (0, 0, .00001), (1, 0, 0), (0, 0, .4),
                              (0, 0, 0), (-1, 0, .3), (0, 0, .065)],
                             [], [(0, 1, 2), (3, 4, 5), (6, 7, 8)])
            for i, part in enumerate(("F000_bdu_000", "F000_fac_000", "F100_fac_001")):
                mat = bpy.data.materials.new("M_CH_skin_" + part)
                materials.append(mat)
                mat.use_nodes = True
                mesh.materials.append(mat)
                mesh.polygons[i].material_index = i
                tree = mat.node_tree
                preview = tree.nodes.new("ShaderNodeGroup")
                preview.name = "BP creation daylight"
                preview.node_tree = _daylight_group("Skin")
                palette = tree.nodes.new("ShaderNodeMixRGB")
                palette.name = "BP lit and shadow palettes"
                tree.links.new(tree.nodes.new("ShaderNodeValue").outputs[0], palette.inputs[0])
            _neck_shadow(mesh, np.arange(6, 9))
            values = [p.value for p in mesh.attributes["bp_jaw_shadow"].data]
            np.testing.assert_allclose(values, [1, 1, 0, 1, 1, 0, 1, 0, .5], atol=1e-5)
            for mat in materials:
                nodes = mat.node_tree.nodes
                gate = nodes["BP creation daylight"].inputs["Light"].links[0].from_node
                self.assertEqual(gate.inputs[0].links[0].from_node, nodes["BP jaw visibility"])
        finally:
            bpy.data.meshes.remove(mesh)
            for mat in materials:
                bpy.data.materials.remove(mat)


class NapeShadowTests(unittest.TestCase):
    def test_slope_follows_both_ear_roots_without_reaching_the_cheeks(self):
        import numpy as np
        from face_lighting import _nape_field

        points = np.array([(-.5, -.1, .4), (.5, -.1, .4),
                           (-.4, 0, 0), (.4, 0, 0),
                           (-.26, -.02, 0), (.26, -.02, 0),
                           (-.26, -.12, -.18), (.26, -.12, -.18),
                           (0, -.47, -.18), (.03, .18, .22),
                           (0, -.12, .32), (0, .37, .51)])
        ear = np.zeros(len(points), bool)
        ear[2:4] = True
        face = [0, 1, 4, 5, 6, 7, 8, 10]
        for scale in (.17, 1., 10.):
            field, rear, side = _nape_field(points*scale + [3, 7, 1], ear, face, scale)
            np.testing.assert_allclose(field[4:8], [.039, .039, -.0624, -.0624], atol=1e-6)
            np.testing.assert_array_equal(side[4:8], [-1, 1, -1, 1])
            self.assertLess(field[8], 0)
            self.assertGreater(rear[9], 0)
            self.assertLess(max(field[10], rear[10]), 0)
            self.assertLess(max(field[11], rear[11]), 0)
        ear[2] = False
        self.assertIsNone(_nape_field(points, ear, face, 1.))
        ear[3] = False
        self.assertIsNone(_nape_field(points, ear, face, 1.))

    def test_nape_boundary_tracks_ear_to_chin_in_both_profiles(self):
        import numpy as np
        from face_lighting import _nape_field

        # Samples along the observed edge in face-width coordinates.
        edge = np.array([[.290, -.014, -.032], [.260, -.070, -.105],
                         [.192, -.162, -.186], [.151, -.211, -.221]])
        roots = [[-.5, 0, 0], [.5, 0, 0]]
        for sign in (-1, 1):
            inner = (edge - [.023, 0, 0]) * [sign, 1, 1]
            outer = (edge + [.023, 0, 0]) * [sign, 1, 1]
            points = np.vstack((roots, inner, outer))
            under, _, _ = _nape_field(points, np.arange(len(points)) < 2, [0, 1], 1.)
            self.assertTrue((under[2:6] > .003).all())
            self.assertTrue((under[6:] < -.003).all())

    def test_fold_mask_excludes_back_islands_without_splitting_an_ear(self):
        from types import SimpleNamespace
        import numpy as np
        from face_lighting import _ear_backs

        faces = [SimpleNamespace(vertices=t) for t in
                 [(0, 1, 2), (1, 3, 2), (4, 5, 6), (6, 1, 7)]]
        ear = np.array([True]*7 + [False])
        points = np.array([(0., 0, 0), (0, 0, 1), (1, 0, 0), (1, 0, 1),
                           (2, 0, 0), (3, 0, 0), (2, 0, 1), (2, 0, 3)])
        for sign in (-1, 1):
            np.testing.assert_array_equal(_ear_backs(faces, ear, points, np.full(8, sign)),
                                          [True]*4 + [False]*4)
        self.assertFalse(_ear_backs([], ear, points, np.ones(8)).any())

    def test_ear_light_is_local_symmetric_and_scale_independent(self):
        import numpy as np
        from face_lighting import _ear_light_normals

        points = np.array([(-.5, 0, .4), (.5, 0, .4), (-.29, -.08, -.1), (.29, -.08, -.1),
                           (.02, -.21, -.2), (.25, -.1, .1), (.22, -.4, -.22), (.31, 0, 0)])
        old = np.array([[0., -1., 0.]] * len(points))
        shadow = np.array([.5]*7+[0.])
        for scale in (.19, 1., 12.):
            normals = old.copy()
            mask = _ear_light_normals(points*scale+1, normals, np.ones((2, 3)), scale, shadow)
            np.testing.assert_array_equal(np.flatnonzero(mask), [2, 3])
            np.testing.assert_array_equal(normals[~mask], old[~mask])
            np.testing.assert_allclose(normals[2], normals[3]*[-1, 1, 1])
            np.testing.assert_allclose(np.linalg.norm(normals, axis=1), 1.)
            self.assertLess(normals[2, 2], -.4)
