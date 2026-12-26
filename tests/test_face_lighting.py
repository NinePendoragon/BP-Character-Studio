"""Exercise Blender's armature and geometry nodes on an animated three-vertex face."""
import importlib.util
import math
import unittest


class JawProfileTests(unittest.TestCase):
    def test_room_profile_ignores_hull_sample_spacing_and_depth(self):
        import numpy as np
        from bp_lighting.face_lighting import _jaw_profile
        points = np.array([(-.5, 0, .12), (-.3, 0, 0), (.3, 0, 0), (.5, 0, .12),
                           (-.2, .04, .05), (0, 0, .05), (.15, -.07, .05),
                           (0, 0, 0), (.48, 0, .32), (0, .15, .10)])
        targets = np.array([4, 5, 6, 7, 8])
        for scale in (.1, 1., 3.):
            for jaw in ([0, 1, 2, 3], [0, 1, 2, 3, 7, 9]):
                weights = _jaw_profile(points*scale, jaw, targets)
                np.testing.assert_allclose(weights[:3], 1. - .05/.122, atol=1e-6)
                np.testing.assert_allclose(weights[3:], [1., 0.])
        np.testing.assert_array_equal(_jaw_profile(points, [7], targets), np.zeros(5))


@unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender required")
class FaceLightingTests(unittest.TestCase):
    def test_only_isolated_non_native_face_marker_at_origin_is_removed(self):
        import bpy
        from bp_character.assemble import facial_placeholders, remove_facial_placeholders

        mesh = bpy.data.meshes.new("Facial marker")
        obj = bpy.data.objects.new("Marker test", mesh)
        mat = bpy.data.materials.new("M_CH_skin_F000_fac_000")
        try:
            tri = [(0, 0, -.004), (.003, 0, -.004), (0, .003, -.004)]
            mesh.from_pydata(tri * 5, [(6, 9)], [(i, i+1, i+2) for i in range(0, 15, 3)])
            for face in mesh.polygons:
                mesh.materials.append(mat)
                face.material_index = face.index
            mesh.attributes.new("bp_face_vertex_id", "INT", "POINT")
            bind = mesh.attributes.new("bp_makeup_bind_cm", "FLOAT_VECTOR", "POINT")
            for i in range(12):
                bind.data[i].vector.z = -160
            mesh.attributes["bp_face_vertex_id"].data[3].value = 1
            marked = facial_placeholders(obj)
            # The last two candidates share a loose edge. Preserve both.
            self.assertEqual(marked, [[0, 1, 2], [6, 7, 8], [9, 10, 11]])
            remove_facial_placeholders(mesh, marked)
            self.assertEqual(len(mesh.vertices), 12)
            self.assertEqual([p.material_index for p in mesh.polygons], [1, 2, 3, 4])
            self.assertEqual(mesh.attributes["bp_face_vertex_id"].data[0].value, 1)
        finally:
            bpy.data.objects.remove(obj)
            bpy.data.meshes.remove(mesh)
            bpy.data.materials.remove(mat)

    def test_jaw_transition_preserves_skin_threshold_and_nose(self):
        import bpy
        from bp_lighting.face_lighting import _jaw_transition
        tree = bpy.data.node_groups.new("Jaw transition", "ShaderNodeTree")
        try:
            band = tree.nodes.new("ShaderNodeMapRange")
            band.label = "Skin Light"
            band.inputs["From Max"].default_value = .055
            _jaw_transition(tree)
            width = band.inputs["From Max"].links[0].from_node
            negative = band.inputs["From Min"].links[0].from_node
            self.assertEqual(negative.inputs[0].links[0].from_node, width)
            self.assertEqual(negative.operation, "MULTIPLY")
            self.assertEqual(negative.inputs[1].default_value, -1.)
            self.assertTrue(width.clamp)
            self.assertEqual(width.interpolation_type, "SMOOTHSTEP")
            self.assertLess(width.inputs["From Min"].default_value, 0)
            self.assertEqual(width.inputs["From Max"].default_value, 0)
            self.assertGreater(width.inputs["To Min"].default_value, .055)
            self.assertAlmostEqual(width.inputs["To Max"].default_value, .055)
            mask = width.inputs[0].links[0].from_socket
            self.assertEqual(mask.name, "Y")
            self.assertEqual(mask.node.inputs[0].links[0].from_node.attribute_name, "bp_face_regions")
        finally:
            bpy.data.node_groups.remove(tree)

    def test_high_sun_does_not_relight_downward_chin_normals(self):
        import bpy
        from bp_lighting.face_lighting import _face_incidence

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

    def test_skin_joins_share_only_valid_vectors_and_keep_authored_creases(self):
        import bpy
        import numpy as np
        from bp_lighting.face_lighting import _body_normals
        from bp_fitting.skin_boundaries import _SHADING, share_shading, skin_joins

        mesh = bpy.data.meshes.new("Body crease")
        try:
            mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)],
                             [], [(0, 1, 2), (1, 0, 3)])
            mesh.update()
            vertices, vectors = _body_normals(mesh, {0})
            np.testing.assert_array_equal(vertices, [2, 3])
            np.testing.assert_allclose(vectors, [[0, 0, 1], [0, 1, 0]], atol=1e-6)
            attr = mesh.attributes.new(_SHADING, "INT", "POINT")
            attr.data.foreach_set("value", [1, 1, 1, 0])
            lookup = np.array([6, -2, 2, 8])
            share_shading(mesh, lookup)
            np.testing.assert_array_equal(lookup, [2, -2, 2, 8])
            self.assertNotIn(_SHADING, mesh.attributes)
            points = np.array([v.co[:] for v in mesh.vertices])
            for direction, count in (([0, 1, 0], 0), ([0, 0, 1], 2)):
                smooth = []
                skin_joins([(points[[[0, 1, 2]]], np.tile([0, 0, 1], (1, 3, 1))),
                            (points[[[1, 0, 3]]], np.tile(direction, (1, 3, 1)))], smooth=smooth)
                self.assertEqual(len(smooth), count)
        finally:
            bpy.data.meshes.remove(mesh)

    def test_body_preserves_authored_gradients_on_both_sides(self):
        import bpy
        import numpy as np
        from bp_lighting.face_lighting import _body_normals

        mesh = bpy.data.meshes.new("Mirrored skin with submillimeter folds")
        try:
            points = [(-.0003, 0, 0), (0, 0, 0), (.0003, 0, 0), (0, .01, 0)]
            mesh.from_pydata(points + [(x, y, -.1) for x, y, _ in points], [],
                             [(0, 1, 3), (1, 2, 3), (4, 7, 5), (5, 7, 6)])
            for poly in mesh.polygons:
                poly.use_smooth = True
            front = np.array([[.6, 0, .8], [0, 0, 1], [-.6, 0, .8], [0, 0, 1]])
            authored = np.vstack((front, front * [1, 1, -1]))
            mesh.normals_split_custom_set_from_vertices(authored.tolist())
            mesh.update()
            vertices, vectors = _body_normals(mesh, {0})
            np.testing.assert_array_equal(vertices, np.arange(8))
            np.testing.assert_allclose(vectors, authored, atol=3e-4)
        finally:
            bpy.data.meshes.remove(mesh)

    def test_body_without_a_face_uses_the_same_joint_for_matched_edges(self):
        import bpy
        from bp_lighting.face_lighting import MODIFIER, NORMAL, install
        from bp_fitting.skin_boundaries import _BIND_ANCHOR, _SHADING, _align_bindings, _same_weights

        self.assertFalse(_same_weights([{}, {}]))
        self.assertFalse(_same_weights([{"A": 1.}, {"B": 1.}]))
        self.assertFalse(_same_weights([{"A": .5, "B": .5}, {"A": .51, "B": .49}]))
        self.assertTrue(_same_weights([{"A": .5, "B": .5}, {"A": .502, "B": .498}]))
        bpy.ops.object.armature_add()
        rig = bpy.context.object
        mesh = bpy.data.meshes.new("Separated skin")
        mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0),
                          (0, 0, .00001), (1, 0, 0), (0, -1, 0)], [], [(0, 1, 2), (4, 3, 5)])
        body = bpy.data.objects.new(mesh.name, mesh)
        bpy.context.scene.collection.objects.link(body)
        mat = bpy.data.materials.new("M_CH_skin_alternative")
        mat.use_nodes = True
        mat.node_tree.nodes.new("ShaderNodeGroup").name = "BP creation daylight"
        mesh.materials.append(mat)
        body.vertex_groups.new(name=rig.data.bones[0].name).add([0, 1, 2], 1., 'REPLACE')
        body.vertex_groups.new(name="Separate proxy").add([3, 4, 5], 1., 'REPLACE')
        body.modifiers.new("Armature", "ARMATURE").object = rig
        source = None
        try:
            for name, sign in ((_BIND_ANCHOR, -1), (_SHADING, 1)):
                mesh.attributes.new(name, 'INT', 'POINT').data.foreach_set(
                    "value", [1, 2, 0, sign, sign*2, 0])
            _align_bindings(body)
            install(body)
            group = body.modifiers[MODIFIER].node_group
            source = next(n.inputs["Object"].default_value for n in group.nodes if n.type == 'OBJECT_INFO')
            bone = rig.pose.bones[0]
            bone.rotation_mode = 'XYZ'
            for angle in (0., math.pi/2, math.pi):
                bone.rotation_euler.x = angle
                bone.location.y = angle
                bpy.context.view_layer.update()
                result = body.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
                values = result.attributes[NORMAL].data
                for j in (0, 1):
                    self.assertLess((result.vertices[j].co - result.vertices[j+3].co).length, 1e-6)
                    self.assertLess((values[j].vector - values[j+3].vector).length, 1e-6)
                    self.assertAlmostEqual(values[j].vector.length, 1.)
        finally:
            for obj in (body, source, rig):
                if obj:
                    bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.materials.remove(mat)
            bpy.data.meshes.remove(mesh)

    def test_shared_skin_normals_follow_rotation_but_not_translation(self):
        import bpy
        from bp_lighting.face_lighting import INDEX, NORMAL, MODIFIER, install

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
        from bp_lighting.face_lighting import _jaw_falloff

        points = np.array([(-.5, 0, 0), (.5, 0, 0), (0, 0, 0),
                           (0, .03, 0), (0, .06, 0), (0, .2, 0)], dtype=np.float32)
        jaw, face = np.arange(3), np.arange(2, 6)
        for scale in (.1, 1., 3.):
            np.testing.assert_allclose(_jaw_falloff(points*scale, jaw, face),
                                       [1., .5625, 0., 0.], atol=1e-6)
        np.testing.assert_array_equal(_jaw_falloff(points, jaw[2:], face), np.zeros(4))

    def test_jaw_falloff_rejects_high_cheek_in_either_projection(self):
        import numpy as np
        from bp_lighting.face_lighting import _jaw_falloff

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
        from bp_lighting.face_lighting import _neck_shadow
        from bp_lighting.toon_lighting import _daylight_group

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
        from bp_lighting.face_lighting import _neck_shadow
        from bp_lighting.toon_lighting import _daylight_group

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
        from bp_lighting.face_lighting import _nape_field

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
        from bp_lighting.face_lighting import _nape_field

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
        from bp_lighting.face_lighting import _ear_backs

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
        from bp_lighting.face_lighting import _ear_light_normals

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
