import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from game_motion import M01_TRANSITIONS, continuous, creation_transition, inverse, product, read_psa, uniform_curves


def chunk(name, stride, payload):
    return struct.pack("<20s3i", name, 0, stride, len(payload)//stride if stride else 0)+payload


class GameMotionTests(unittest.TestCase):
    def test_local_m01_sparse_rotation_and_skeleton_order(self):
        # Synthetic 3-frame sequence. Head comes before hip in track order,
        # with a virtual bone after the three reference bones.
        xyz = struct.pack("<I3f", 0x17000001, 10., 20., 30.)
        rot = struct.pack("<I2H2B2x", 0x2C000002, 32767, 65534, 0, 2)
        stream = xyz + rot
        offsets = struct.pack("<12i", -1, -1, -1, len(xyz), 0, -1, -1, -1, *([-1]*4))
        codec = b"AnimCompress_PerTrackCompression_0\0"
        data = (struct.pack("<7i", 0, 2, 1, 3, 0, len(offsets)+len(stream), 0)
                + offsets + stream + struct.pack("<i", len(codec)) + codec
                + struct.pack("<ii", 0, 0) + struct.pack("<i4B4i", 3, 2, 6, 6, 6, len(stream), 8, 4, 1))
        props = {"NumFrames": ("IntProperty", struct.pack("<i", 3))}
        bones = ["Root_J", "Hip_J", "Head_J"]
        for name in M01_TRANSITIONS:
            path = Path(name + ".uasset")
            with patch("game_motion._sequence_header", return_value=([], data, 0, 4, props)):
                frames, tracks = creation_transition(path, bones)
            self.assertEqual(frames, 3)
            self.assertEqual(set(tracks), set(bones))
            np.testing.assert_allclose(tracks["Hip_J"][0], [[.1, .3, .2]] * 3)
            np.testing.assert_allclose(tracks["Head_J"][1][1], [0., 2**-.5, 0., -2**-.5])
            with patch("game_motion._sequence_header", return_value=([], data[:-32], 0, 4, props)):
                with self.assertRaises((ValueError, struct.error)):
                    creation_transition(path, bones)
        with self.assertRaises(ValueError):
            creation_transition(Path("AS_C000_FFF_EMO_Creation01Start.uasset"), bones)

    def test_grouped_actorx_clips_use_their_own_frames_and_missing_tracks(self):
        bones = b"".join(struct.pack("<64s56x", n) for n in (b"Root_J", b"Hip_J"))
        info = b"".join(struct.pack("<64s64x4i3f3i", name, 2, 0, 0, 0, 0., 1., 60., 0, index, 1)
                        for index, name in enumerate((b"Start", b"Loop")))
        frames = np.array([[[0., 0., 0., .5, .5, .5, .5, 1.]]*2]*2, dtype="<f4")
        frames[1, 1, :3] = [10, 20, 30]
        raw = chunk(b"ANIMHEAD", 0, b"")+chunk(b"BONENAMES", 120, bones)
        raw += chunk(b"ANIMINFO", 168, info)+chunk(b"ANIMKEYS", 32, frames.tobytes())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"Batch.psa"
            path.write_bytes(raw)
            path.with_suffix(".config").write_text("[RemoveTracks]\nStart.1=all\nLoop.1=rot\n")
            first, second = read_psa(path)
            self.assertEqual(set(first[3]), {"Root_J"})
            np.testing.assert_allclose(first[3]["Root_J"][1][0], [-.5,-.5,.5,-.5])
            np.testing.assert_allclose(second[3]["Hip_J"][0][0], [.1,.3,-.2])
            self.assertIsNone(second[3]["Hip_J"][1])
            path.write_bytes(raw[:-8])
            with self.assertRaises(ValueError):
                list(read_psa(path))

    def test_mixed_constant_and_sampled_face_curves(self):
        data = struct.pack("<iifI7f", 1, 3, 30., 2, .5, 0., 1., 1., .5, 0., .25)
        frames, rate, curves = uniform_curves(["E_close", "B_def", "M_open"], data)
        self.assertEqual((frames, rate), (3, 30.))
        np.testing.assert_equal(curves["B_def"], [.5]*3)
        np.testing.assert_equal(curves["M_open"], [1., .5, .25])
        with self.assertRaises(ValueError):
            uniform_curves(["E_close"], data)

    def test_quaternion_channels_keep_hemisphere_and_cancel_the_rest(self):
        q = np.array([.5, .5, -.5, .5])
        np.testing.assert_allclose(product(inverse(q), q), [0, 0, 0, 1])
        np.testing.assert_allclose(continuous(np.stack((q, -q, q))), [q, q, q])

    def test_clap_reaches_socket_only_at_contact_and_preserves_wrist_orientation(self):
        from hand_contact import bake_contacts
        from face_shape import rotation
        parents = {"arm": None, "fore": "arm", "wrist": "fore", "grip": "wrist", "target": None}
        offsets = {"arm": (0., 0., 0.), "fore": (.2, .1, 0.),
                   "wrist": (.2, -.1, 0.), "grip": (.04, 0., 0.), "target": (.35, .04, .02)}
        rest = {n: np.eye(4) for n in parents}
        for n, p in offsets.items():
            rest[n][:3, 3] = p
        points = {"left": ("grip", np.zeros(3), np.eye(3)),
                  "right": ("target", np.zeros(3), .01*np.eye(3))}
        seconds = np.array([0., .25, .5])
        window = (.25, .04, "L", "left", "right", (0., 1., 0.), 28.)
        result, errors = bake_contacts([], seconds, [window], parents, rest, points,
                                       {"L": ("arm", "fore", "wrist")})
        self.assertLess(max(errors), 1e-6)
        worlds = {}
        for name, _, keys in result:
            for idx in (0, 2):
                np.testing.assert_allclose(rotation(np.roll(keys[idx], -1)), np.eye(3))
            basis = np.eye(4)
            basis[:3, :3] = rotation(np.roll(keys[1], -1))
            worlds[name] = worlds.get(parents[name], np.eye(4)) @ rest[name] @ basis
        np.testing.assert_allclose(worlds["wrist"][:3, :3], np.eye(3), atol=1e-8)
        np.testing.assert_allclose((worlds["wrist"] @ rest["grip"])[:3, 3], [.35, .05, .02])

    def test_unreachable_hand_target_keeps_both_bone_lengths(self):
        from hand_contact import arm_turns
        from face_shape import rotation
        shoulder, elbow, wrist, goal = np.array([[0., 0., 0.], [.2, .1, 0.],
                                                 [.4, 0., 0.], [0., 2., 0.]])
        upper, fore = arm_turns(shoulder, elbow, wrist, goal)
        mid = rotation(upper) @ elbow
        end = mid + rotation(product(fore, upper)) @ (wrist-elbow)
        np.testing.assert_allclose(end, [0., 2*np.linalg.norm(elbow), 0.], atol=1e-8)

    def test_key_reduction_uses_notify_times(self):
        from game_motion import curve_samples
        times = np.array([1., 1.25, 2.])
        np.testing.assert_equal(curve_samples(np.array([[0.], [.5], [1.]]), times, 1e-6), [0, 1, 2])
        np.testing.assert_equal(curve_samples(np.array([[0.], [.25], [1.]]), times, 1e-6), [0, 2])
