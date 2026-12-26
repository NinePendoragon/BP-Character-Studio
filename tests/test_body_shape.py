import unittest

from bp_character.body_shape import bone_scales


class PectoralBindingTests(unittest.TestCase):
    def test_bust_uses_terminal_skin_bones_on_both_sides(self):
        # Two F100 chest rows affect complementary local axes.
        def row(axis, low, high):
            return dict(BoneID="L_Pectoral_OPT002", ScaleType=axis,
                        MinValue=low, DefaultValue=0.30, MaxValue=high)
        group = dict(GroupName="胸囲", DefaultSliderValue=0.5,
                     PartsList=[row("YZ_Scale", 0.25, 1.5), row("X_Scale", 0.25, 1.6)])
        for value, expected in [(0, [0.25]*3), (0.5, [0.30]*3), (1, [1.6, 1.5, 1.5])]:
            with self.subTest(value=value):
                _, scales = bone_scales([group], [0.5, 0.5, value])
                self.assertEqual(set(scales), {"L_Pectoral_OPT003", "R_Pectoral_OPT003"})
                for factors in scales.values():
                    for actual, target in zip(factors, expected):
                        self.assertAlmostEqual(actual, target)


class OrbitalPoseTests(unittest.TestCase):
    def test_part_pose_branches_and_saved_eye_angle(self):
        import numpy as np
        from bp_character.face_shape import apply_poses

        def delta(x):
            return dict(Translation=np.array([x, 0., 0.]), Scale3D=np.zeros(3),
                        Rotation=np.array([0., 0., 0., 1.]))

        neutral = {"eye": {"L_eyelid_up2": delta(1), "jaw_root": delta(100)},
                   "brow": {"eyeblow_center": delta(3), "L_eyelid_up2": delta(200)}}
        slider = {"DFM_E_tare": {"L_eyelid_up2": delta(2)}}
        for angle, x in ((0, .01), (-.5, .02)):
            with self.subTest(angle=angle):
                nodes = [{"name": n, "matrix": np.eye(4).flatten().tolist()} for n in
                         ("L_eye_root", "L_eyelid_up2", "eyeblow_center", "jaw_root")]
                nodes[0]["children"] = [1]
                changed = apply_poses(nodes, {"eye_angle": angle}, slider, neutral)
                self.assertEqual(changed, {"L_eyelid_up2", "eyeblow_center"})
                self.assertAlmostEqual(nodes[1]["matrix"][12], x)
                self.assertAlmostEqual(nodes[2]["matrix"][12], .03)
                self.assertEqual(nodes[3]["matrix"][12], 0)


class OrbitalSkinningTests(unittest.TestCase):
    def test_mouth_section_reads_bones_absent_from_first_four_influences(self):
        import struct
        import numpy as np
        from bp_character.orbital_weights import section_palette
        # Native palette order differs from both the exported joint order and
        # the four dominant influences. The fifth joint only drives soft tissue.
        header = struct.pack("<II", 24, 5) + bytes(9) + struct.pack("<III", 12, 0, 5)
        section = header + struct.pack("<5HII", 4, 1, 3, 0, 2, 16, 5)
        remap = np.array([4, 0, 3, 2, 1], dtype="<u2")
        np.testing.assert_array_equal(section_palette(section, len(section), 12, 24, 5, 16, remap),
                                      [1, 0, 2, 4, 3])
        with self.assertRaises(ValueError):
            section_palette(section, len(section), 13, 24, 5, 16, remap)

    def test_mouth_rest_uses_selected_part_pose_asset_including_shared_teeth_variants(self):
        from pathlib import Path
        from unittest.mock import patch
        from bp_character.eyelid_fit import neutral_poses

        for mesh, pose in (("100", "100"), ("101", "101"), ("102", "102"), ("401", "201")):
            part = "CP_CH_F100_mou_01_" + mesh
            asset = Path("PO_CH_F100_mou_" + pose + ".uasset")
            tracks = {"jaw_top": object()}
            with self.subTest(mesh=mesh), patch("bp_character.face_shape.pose_asset", return_value=asset) as lookup, \
                    patch("bp_character.face_shape.read_poses", return_value={"M_def": tracks, "M_open_01": {}}):
                neutral, sources = neutral_poses({"mouth": part}, None, None, None)
                lookup.assert_called_once_with(part, None, None, None, "FacialPoseAssetMouth")
                self.assertEqual(neutral, {"mouth": tracks})
                self.assertEqual(sources, {"mouth": asset.stem + "/M_def"})

    def test_mouth_pose_keeps_authored_nose_and_cheek_tracks(self):
        from bp_character.eyelid_fit import orbital_layers
        nodes = [{"name": n} for n in ("mouth_root", "nose_under", "L_cheek_inside")]
        tracks = {n: i for i,n in enumerate(("nose_under", "L_cheek_inside", "missing"))}
        self.assertEqual(list(orbital_layers(nodes, {"mouth": tracks})),
                         [{"nose_under": 0, "L_cheek_inside": 1}])

    def test_restores_extra_cooked_weights_only_on_matching_vertices(self):
        import struct
        from unittest.mock import patch
        import numpy as np
        from bp_character.orbital_weights import source_weights

        positions = np.array([[1, 2, 3], [4, 5, 6]], dtype="<f4")
        exported = {
            "POSITION": positions[:, [0, 2, 1]] * .01,
            "JOINTS_0": np.array([[9, 3, 4, 5], [8, 0, 0, 0]], dtype="<u2"),
            "WEIGHTS_0": np.array([[102, 71, 51, 31], [255, 0, 0, 0]], dtype="u1"),
        }
        model = {"meshes": [{"primitives": [{"attributes": {k: k for k in exported}}]}]}
        skin = bytes([1, 2, 3, 4, 0, 0, 0, 0, 100, 70, 50, 30, 5, 0, 0, 0,
                      0, 0, 0, 0, 0, 0, 0, 0, 255, 0, 0, 0, 0, 0, 0, 0])
        def cooked(points):
            return (struct.pack("<4I", 12, 2, 12, 2) + points.tobytes()
                    + struct.pack("<6I", 8, 16, 2, 0, 1, 32) + skin)
        with patch("bp_character.face_surface.array", side_effect=lambda doc, buf, key: exported[key]):
            joints, weights = source_weights(model, b"", cooked(positions))[0]
            self.assertEqual(list(joints[0, :5]), [9, 3, 4, 5, 8])
            self.assertEqual(list(weights[0, :5]), [100, 70, 50, 30, 5])
            self.assertEqual(weights.sum(axis=1).tolist(), [255, 255])
            with self.assertRaisesRegex(ValueError, "顶点顺序"):
                source_weights(model, b"", cooked(positions[::-1]))


class SharedFacialBindTests(unittest.TestCase):
    def test_reference_pivot_preserves_independent_child_world_bind(self):
        from unittest.mock import patch
        import numpy as np
        from bp_character.face_surface import set_joint_frames

        def translated(x):
            frame = np.eye(4)
            frame[0, 3] = x
            return frame

        def local(node):
            return np.asarray(node["matrix"]).reshape(4, 4).T

        nodes = [{"name": "Head_J", "children": [1]},
                 {"name": "mouth_root", "children": [2]}, {"name": "lip"}]
        doc = {"skins": [{"joints": [0, 1, 2]}], "nodes": nodes}
        bones = {("Head_J", None): 0, ("mouth_root", 0): 1, ("lip", 1): 2}
        worlds = [translated(2), translated(2.099), translated(2.13)]
        reference = (["Head_J", "mouth_root", "lip"],
                     [translated(0), translated(.1), translated(.15)])
        with patch("bp_character.face_surface.load", return_value=(doc, b"")), patch("bp_character.face_surface.frames", return_value=reference):
            set_joint_frames(doc, bones, worlds, {1: ("mouth_root", 0)}, "face", worlds[0])
        np.testing.assert_allclose(local(nodes[0]) @ local(nodes[1]), translated(2.1))
        np.testing.assert_allclose(worlds[1], translated(2.1))
        np.testing.assert_allclose(worlds[1] @ local(nodes[2]), translated(2.13))


class EyePoseReaderTests(unittest.TestCase):
    def test_implicit_first_bind_and_repeated_reference_without_tracks(self):
        import struct
        from unittest.mock import Mock, patch
        from bp_character.face_shape import read_poses
        from bp_assets.part_presets import fname

        names = ["bAdditivePose", "BoolProperty", "PoseNames", "ArrayProperty",
                 "Tracks", "Poses", "BindPose", "E_def", "LocalSpacePose",
                 "TrackToBufferIndex", "MapProperty", "None", "Translation"]

        def name(key):
            return fname(names, key)

        def size(n):
            return struct.pack("<i", n)

        def array(key, payload):
            return name(key) + name("ArrayProperty") + size(len(payload)) + bytes(13) + payload

        def entry(transform):
            return (array("LocalSpacePose", size(1) + bytes(49) + transform + name("None"))
                    + name("TrackToBufferIndex") + name("MapProperty") + bytes(33))

        header = name("bAdditivePose") + name("BoolProperty") + bytes(8) + b"\x01"
        path = Mock()
        with patch("bp_character.face_shape.names_from_header", return_value=names):
            def read(first, second, delta=b""):
                path.with_suffix.return_value.read_bytes.return_value = (
                    header + array("PoseNames", size(2) + bytes(49) + name(first) + name(second))
                    + array("Tracks", size(0)) + array("Poses", size(2) + bytes(49))
                    + entry(b"") + entry(delta))
                return read_poses(path)

            self.assertEqual(read("BindPose", "E_def"), {"E_def": {}})
            with self.assertRaisesRegex(ValueError, "base pose"):
                read("E_def", "BindPose")
            with self.assertRaisesRegex(ValueError, "count mismatch"):
                read("BindPose", "E_def", name("Translation") + bytes(8) + size(12) + bytes(41))
