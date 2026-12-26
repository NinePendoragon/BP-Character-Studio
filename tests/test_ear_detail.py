import unittest
from unittest.mock import patch

import numpy as np

from bp_character.ear_outline import ACCESSORY_HULL, EAR_REGION, PREFIX, WEIGHTS, append_vectors, ear_region, prepare_shells
from bp_character.face_surface import array


class EarRegionTests(unittest.TestCase):
    def test_accessory_shell_matches_only_indexed_bind_points(self):
        doc = {"bufferViews": [], "accessors": [],
               "materials": [{"name": "ornament"}, {"name": "M_CH_Outline_acc"}]}
        data = bytearray()
        xyz = np.array([[0,0,0], [1,0,0], [0,1,0], [0,0,1]])
        attrs = {"POSITION": append_vectors(doc, data, xyz),
                 "NORMAL": append_vectors(doc, data, np.tile([0,0,1], (4,1)))}
        surface = dict(material=0, attributes=attrs, indices=append_vectors(
            doc, data, np.array([0,1,2, 0,1,3]), indices=True))
        shell = dict(material=1, attributes=attrs.copy(), indices=append_vectors(
            doc, data, np.array([2,1,0]), indices=True))
        doc["meshes"] = [dict(primitives=[surface, shell])]
        with patch("bp_character.ear_outline.style", return_value=({"name": PREFIX + "M_CH_Outline_acc"}, .0003, 1.)):
            binary = prepare_shells(doc, bytes(data), accessory=True)
        np.testing.assert_array_equal(array(doc, binary, attrs[ACCESSORY_HULL])[:, 0], [1,1,1,0])
        np.testing.assert_array_equal(array(doc, binary, attrs["POSITION"]), xyz)
        np.testing.assert_array_equal(array(doc, binary, shell["attributes"][WEIGHTS]), np.ones((4,3)))

    def test_missing_hair_extension_shell_preserves_skin_and_reverses_winding(self):
        doc = {"bufferViews": [], "accessors": [], "materials": [{"name": "extension"}]}
        data = bytearray()
        xyz = np.eye(3)
        attrs = {"POSITION": append_vectors(doc, data, xyz),
                 "NORMAL": append_vectors(doc, data, xyz), "JOINTS_0": 7, "WEIGHTS_0": 8}
        surface = dict(material=0, attributes=attrs, indices=append_vectors(
            doc, data, np.array([0,1,2]), indices=True))
        doc["meshes"] = [dict(primitives=[surface])]
        with patch("bp_character.ear_outline.hair_extension", return_value=True), \
             patch("bp_character.ear_outline.style", return_value=({"name": PREFIX + "M_CH_Outline_har_C000"}, .0007, 1.)):
            binary = prepare_shells(doc, bytes(data), accessory=True)
        original, shell = doc["meshes"][0]["primitives"]
        self.assertIs(original, surface)
        a = shell["attributes"]
        self.assertEqual((a["JOINTS_0"], a["WEIGHTS_0"]), (7,8))
        np.testing.assert_array_equal(array(doc, binary, shell["indices"]).ravel(), [2,1,0])
        np.testing.assert_array_equal(array(doc, binary, a["NORMAL"]), -xyz)
        np.testing.assert_allclose(array(doc, binary, a["POSITION"]), xyz * (1 + .0007*127/255))

    def test_unpainted_accessory_uses_full_width_only_on_native_static_shell(self):
        for material, static, painted in (("M_CH_Outline_acc", True, False),
                                          ("M_CH_Outline_acc", True, True),
                                          ("M_CH_Outline_acc", False, False),
                                          ("M_CH_Outline_bd_C000", True, False)):
            with self.subTest(material=material, static=static, painted=painted):
                data = bytearray()
                doc = {"bufferViews":[], "accessors":[], "materials":[{"name":material}]}
                xyz = np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.]])
                normals = np.tile([0.,0.,-1.], (3,1))
                attrs = {"POSITION":append_vectors(doc, data, xyz),
                         "NORMAL":append_vectors(doc, data, normals)}
                weights = np.tile([.25,.75,1.] if painted else [1.,1.,1.], (3,1))
                if painted:
                    attrs["COLOR_0"] = append_vectors(doc, data, weights)
                shell = {"attributes":attrs, "material":0}
                doc["meshes"] = [{"primitives":[shell]}]
                with patch("bp_character.ear_outline.style", return_value=({"name": PREFIX + material}, .0003, 1.)):
                    binary = prepare_shells(doc, bytes(data), static_accessory=static)
                if static and material == "M_CH_Outline_acc":
                    np.testing.assert_allclose(array(doc,binary,attrs["POSITION"]), xyz-normals*weights[:,:1]*.0003)
                    np.testing.assert_allclose(array(doc,binary,attrs[WEIGHTS]), weights)
                    self.assertEqual(shell["material"], 1)
                else:
                    self.assertNotIn(WEIGHTS, attrs)
                    self.assertEqual(shell["material"], 0)

    def test_follow_shell_across_normal_splits_but_stop_at_scalp_uv_seam(self):
        p = np.asarray([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0],
                        [1, 0, 0], [1, 1, 0], [2, 0, 0], [0, 1, 0]], np.float32)
        uv = np.asarray([[0, 0], [.2, 0], [0, .2], [.2, .2],
                         [.5, .5], [.5, .7], [.7, .5], [0, .2]], np.float32)
        faces = np.array([[0, 1, 2], [1, 3, 7], [4, 6, 5]])
        shell = set(map(tuple, np.c_[p, uv][:3]))
        p[1, 0] += .000002
        np.testing.assert_array_equal(ear_region(p, uv, faces, shell),
                                      [1, 1, 1, 1, 0, 0, 0, 1])

    def test_head_back_mask_and_outline_import_in_either_attribute_order(self):
        data = bytearray()
        model = {"bufferViews": [], "accessors": [], "materials": [
            {"name": "M_CH_skin_test"}, {"name": "M_CH_Outline_bd_C000"}]}

        def accessor(values, kind):
            a = np.asarray(values, dtype="<f4" if kind != "SCALAR" else "<u2")
            i = len(model["accessors"])
            model["bufferViews"].append({"byteOffset": len(data), "byteLength": a.nbytes})
            model["accessors"].append({"bufferView": i, "componentType": 5126 if kind != "SCALAR" else 5123,
                                       "count": len(a), "type": kind})
            data.extend(a.tobytes())
            return i

        xyz = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (3, 0, 0), (4, 0, 0), (3, 1, 0)]
        colors = np.tile(np.float32([.25, .5, 1]), (6, 1))
        attrs = {"POSITION": accessor(xyz, "VEC3"), "NORMAL": accessor([(0, 0, 1)] * 6, "VEC3"),
                 "TEXCOORD_0": accessor([p[:2] for p in xyz], "VEC2"), "COLOR_0": accessor(colors, "VEC3")}
        surface = {"attributes": attrs.copy(), "material": 0, "indices": accessor(range(6), "SCALAR")}
        shell = {"attributes": attrs.copy(), "material": 1, "indices": accessor([2, 1, 0], "SCALAR")}
        model["meshes"] = [{"primitives": [surface, shell]}]
        with patch("bp_character.ear_outline.style", return_value=({"name": PREFIX + "test"}, .001, 1)):
            binary = prepare_shells(model, bytes(data), head_back=True)

        names = (EAR_REGION, WEIGHTS)
        widths = {k: array(model, binary, p["attributes"][k]).shape[1]
                  for k, p in zip(names, (surface, shell))}
        for order in (names, names[::-1]):
            # Blender 4.4.1 allocates by discovery (surface then shell) and appends by set order.
            buffers = [np.empty((0, widths[k])) for k in names]
            for p in (surface, shell):
                used = np.unique(array(model, binary, p["indices"]))
                for i, k in enumerate(order):
                    a = (array(model, binary, p["attributes"][k])[used] if k in p["attributes"]
                         else np.zeros((len(used), widths[k])))
                    buffers[i] = np.concatenate((buffers[i], a))
            imported = dict(zip(order, buffers))
            np.testing.assert_array_equal(imported[EAR_REGION], np.repeat(
                np.array([1, 1, 1, 0, 0, 0, 0, 0, 0])[:, None], 3, axis=1))
            np.testing.assert_array_equal(imported[WEIGHTS], np.vstack([np.zeros((6, 3)), colors[:3]]))

    def test_ear_attachment_stops_extrusion_without_flattening_the_outer_shell(self):
        data = bytearray()
        doc = {"bufferViews": [], "accessors": [], "materials": [
            {"name": "M_CH_skin_head"}, {"name": "M_CH_Outline_bd_C000"}]}
        # The rim has four open edges. Two copies of the interior point
        # simulate a UV split, both of which must retain their painted width.
        points = np.array([[0, 0, 0], [.02, 0, 0], [.02, .02, 0], [0, .02, 0],
                           [.01, .01, .01], [.01, .01, .01]], np.float32)
        faces = np.array([[0, 1, 4], [1, 2, 4], [2, 3, 5], [3, 0, 5]])
        attrs = {"POSITION": append_vectors(doc, data, points),
                 "TEXCOORD_0": append_vectors(doc, data, points)}
        skin = dict(material=0, attributes=attrs, indices=append_vectors(doc, data, faces.ravel(), indices=True))
        shell = dict(material=1, attributes=dict(attrs), indices=append_vectors(
            doc, data, faces[:, ::-1].ravel(), indices=True))
        shell["attributes"].update(
            POSITION=append_vectors(doc, data, points + .000001),
            NORMAL=append_vectors(doc, data, np.tile([0, 0, -1], (6, 1))),
            COLOR_0=append_vectors(doc, data, np.tile([.5, .25, 1], (6, 1))))
        doc["meshes"] = [dict(primitives=[skin, shell])]
        with patch("bp_character.ear_outline.style", return_value=({"name": PREFIX + "test"}, .001, 1)):
            binary = prepare_shells(doc, bytes(data), head_back=True)
        weights = array(doc, binary, shell["attributes"][WEIGHTS])
        np.testing.assert_allclose(weights, [[0, 1, 1]] * 4 + [[.5, .25, 1]] * 2)
        actual = array(doc, binary, shell["attributes"]["POSITION"])
        np.testing.assert_allclose(actual[:, 2] - points[:, 2], [.000001]*4 + [.000501]*2, atol=1e-8)

    def test_only_matching_neck_head_weights_can_share_a_seam_proxy(self):
        from bp_fitting.skin_boundaries import _neck_pair

        for suffix in ("", "__offset"):
            def pair(value):
                return {"Head_J" + suffix: value, "Neck_J" + suffix: 1 - value}

            self.assertTrue(_neck_pair([pair(127/255), pair(128/255)]))
            self.assertFalse(_neck_pair([pair(127/255), pair(129/255)]))
            self.assertFalse(_neck_pair([pair(.5), {"Spine_J": .5, "Head_J": .5}]))
            self.assertFalse(_neck_pair([pair(.5), {"Head_J": 1.}]))
        self.assertFalse(_neck_pair([{"Neck_J": .5, "Head_J__offset": .5}]))

    def test_face_anchor_candidates_require_unique_opposite_open_edges(self):
        from bp_fitting.skin_boundaries import skin_joins

        triangle = np.array([[[0., 0., 0.], [1., 0., 0.], [0., 1., 0.]]])
        normals = np.tile([0., 0., 1.], (1, 3, 1))
        adjacent = np.array([[[1., 0., 0.], [0., 0., 0.], [1., -1., 0.]]])
        for neighbours, count in (([adjacent + 5e-6], 2), ([adjacent + .001], 0),
                                  ([adjacent[:, ::-1]], 0), ([adjacent, adjacent], 0)):
            clusters = []
            skin_joins([(triangle, normals)] + [(t, normals) for t in neighbours], clusters=clusters)
            self.assertEqual(len(clusters), count)
