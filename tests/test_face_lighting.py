"""Exercise Blender's armature and geometry nodes on an animated three-vertex face."""
import importlib.util
import math
import unittest


@unittest.skipUnless(importlib.util.find_spec("bpy"), "Blender required")
class FaceLightingTests(unittest.TestCase):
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
