import unittest
from unittest.mock import patch

import numpy as np

from ear_outline import EAR_REGION, PREFIX, WEIGHTS, ear_region, prepare_shells
from face_surface import array


class EarRegionTests(unittest.TestCase):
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
        with patch("ear_outline.style", return_value=({"name": PREFIX + "test"}, .001, 1)):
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
