"""Fitting room state must round-trip without changing the source save."""
import json
import re
import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from xml.etree import ElementTree

from wardrobe import ITEM_TABLE, local_items, read_items, wardrobe_items
from wardrobe import FINGERS, SIDES, compose, dye_changes, equipped, finger_anchor, item, mod_owners, outfit_sock

ROOT = Path(__file__).resolve().parents[1]


class WardrobeTest(unittest.TestCase):
    def setUp(self):
        self.original = {"accessory4": item("ear"), "upper": item("dress"), "hair": item("bob")}
        self.categories = {"ear": "ear", "other": "ear", "band": "ring", "dress": "upper"}
        self.allowed = {("earL", "other", 0), ("earR", "other", 0), ("ring", "band", 0),
                        ("upper", "dress", 0), ("hair", "long", 0),
                        ("sockL", "stocking", 0), ("sockR", "stocking", 0)}

    def apply(self, changes, base=None):
        return compose(self.original if base is None else base, changes, self.categories, self.allowed)

    def test_changing_inner_set_clears_old_explicit_top_without_mutating_save(self):
        original = dict(self.original, underwear=item("udp_old"), underwear_upper=item("udu_old"))
        self.allowed.add(("underwear", "udp_new", 0))
        updated = self.apply({"underwear": item("udp_new", 5)}, original)
        self.assertNotIn("underwear_upper", updated)
        self.assertEqual(updated["underwear"], item("udp_new", 5))
        self.assertEqual(self.apply({}, original)["underwear_upper"], item("udu_old"))

    def test_teeth_preview_replaces_only_mouth_and_keeps_original_command(self):
        from bp_wardrobe.wardrobe_pose import expressions, mouth_override
        _, weights = expressions(0)
        old = list(weights["Plot"])
        face = mouth_override(weights, "Plot", "M_shout_03")
        self.assertEqual(weights[face], [w for w in old if not w["shape"].startswith("M_")]
                         + [{"shape": "M_shout_03", "value": 100}])
        self.assertEqual(mouth_override(weights, "Plot", ""), "Plot")
        self.assertEqual(weights["Plot"], old)
        self.assertEqual(weights[mouth_override(weights, "", "M_def")], [{"shape": "M_def", "value": 100}])
        with self.assertRaises(ValueError):
            mouth_override(weights, "", "missing")

    def test_turn_in_fixed_sun_and_lock_at_current_view(self):
        from bp_wardrobe.wardrobe_turn import turn_angles
        self.assertEqual(turn_angles(0, 0), (0, 0))
        self.assertEqual(turn_angles(120, 0), (120, -120))
        self.assertEqual(turn_angles(-90, 0), (-90, 90))
        # Lock at 120 degrees, turn both another 90 across the wrap,
        # then unlock and turn the character back by 30 degrees.
        self.assertEqual(turn_angles(-150, 90), (120, -30))
        self.assertEqual(turn_angles(-180, 90), (90, 0))
        self.assertEqual(turn_angles(180, 90), turn_angles(-180, 90))

    def test_turn_sun_once_without_drift_or_double_rotating_linked_stage(self):
        import math
        from types import SimpleNamespace
        from wardrobe import set_light

        class Sun(dict):
            type = "LIGHT"

            def __init__(self, angle, parent=None):
                self.parent = parent
                self.data = parent.data if parent is not None else SimpleNamespace(type="SUN")
                self.rotation_euler = SimpleNamespace(z=angle)

        main = Sun(.47)
        stage = Sun(0., main)
        class Scene(dict):
            objects = [stage, main]
            view_settings = SimpleNamespace()

        scene = Scene()
        for yaw in (-90, -90, 180, 0):
            set_light(scene, 2, yaw)
            self.assertAlmostEqual(main.rotation_euler.z, .47 - math.radians(yaw))
            self.assertEqual(stage.rotation_euler.z, 0)
            self.assertFalse(scene.view_settings.use_curve_mapping)

    def test_photo_formats_fit_the_live_buffer_and_match_their_labels(self):
        from bp_wardrobe.wardrobe_turn import FORMATS, MAIN
        self.assertEqual(FORMATS[""], (574, 756))
        for label, (w, h) in FORMATS.items():
            self.assertLessEqual(w*h*4, MAIN)
            if label:
                x, y = map(int, label.split(":"))
                self.assertEqual(w*y, h*x)
        for label in ("4:3", "16:9", "3:2"):
            self.assertEqual(FORMATS[label], FORMATS[":".join(label.split(":")[::-1])][::-1])

    def test_photo_resolution_is_independent_of_quality_and_preview_buffer(self):
        from bp_wardrobe.wardrobe_turn import FORMATS, photo_dimensions
        for name, (w, h) in FORMATS.items():
            for scale in (2, 3):
                self.assertEqual(photo_dimensions(name, scale), (w*scale, h*scale))
                self.assertEqual(photo_dimensions(name, scale, [w*4, h*4]), (w*4, h*4))
        for frame, size in (("9:16", [2160, 3840]), ("1:1", [4096, 4096]),
                            ([960, 405], [2560, 1080]), ([1280, 160], [4096, 512]),
                            ([730, 584], [1280, 1024]), ([949, 453], [1729, 825])):
            self.assertEqual(photo_dimensions(frame, 1), tuple(frame) if isinstance(frame, list) else FORMATS[frame])
            for quality in (2, 3):
                self.assertEqual(photo_dimensions(frame, quality, size), tuple(size))

    def test_photo_dimensions_reject_overflow_nonintegers_and_wrong_ratio(self):
        from bp_wardrobe.wardrobe_turn import photo_dimensions
        for aspect in ("unknown", [0, 0], [900, 900], [1280, 100], [1.5, 7], [512], [True, 128]):
            with self.subTest(aspect=aspect), self.assertRaises(ValueError):
                photo_dimensions(aspect, 1)
        for size in ([4097, 4097], [63, 63], [1920, 1080], [True, True], [1024., 1024], ["1", "1"], []):
            with self.subTest(size=size), self.assertRaises(ValueError):
                photo_dimensions("1:1", 2, size)

    def test_live_projection_matches_blender_still_camera(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("Blender required")
        import numpy as np
        from bp_wardrobe.wardrobe_turn import FORMATS, projection
        data = bpy.data.cameras.new("Projection test")
        camera = bpy.data.objects.new(data.name, data)
        try:
            graph = bpy.context.evaluated_depsgraph_get()
            data.sensor_fit = "VERTICAL"
            data.type = "ORTHO"
            for span in (3.6, 1.8, .36):
                data.ortho_scale = span
                for w, h in (*FORMATS.values(), (730, 584), (960, 405), (160, 1280)):
                    live = projection(w, h, 1.8, span)
                    still = camera.calc_matrix_camera(graph, x=w*3, y=h*3)
                    np.testing.assert_allclose(np.array(live)[:2], np.array(still)[:2], atol=1e-5)
        finally:
            bpy.data.objects.remove(camera)
            bpy.data.cameras.remove(data)

    def test_photo_gait_keeps_bob_and_does_not_modify_cached_source(self):
        import numpy as np
        from bp_wardrobe.wardrobe_pose import photo_tracks
        xyz = np.array([[.1, 0, 0], [.3, .05, .9], [.2, 0, 1.85]])
        tracks = {"Root_J": (xyz, object()), "Hip_J": (xyz.copy(), None)}
        for family in ("C", "F", "M"):
            clips = [f"FFF_LOC_{gait}_N" for gait in ("Walk", "WalkR", "WalkL", "Run", "RunR", "RunL")]
            clips += [f"BLS_LOC_{gait}_B" for gait in ("AimRunTL", "AimRunTR", "AimWalkBC", "AimRunBC")]
            for clip in clips:
                name = f"/Game/Animations/AS_{family}000_{clip}"
                result = photo_tracks(name, tracks)
                pos, rot = result["Root_J"]
                self.assertIs(rot, tracks["Root_J"][1])
                self.assertIs(result["Hip_J"], tracks["Hip_J"])
                np.testing.assert_array_equal(pos[:, 1], xyz[:, 1])
                np.testing.assert_array_equal(pos[:, (0, 2)], [[.1, 0]]*3)
                self.assertEqual(xyz[-1, 2], 1.85)
        for name in ("AS_F000_FFF_EMO_Walk_N", "AS_F000_FFF_EMO_Run_N",
                     "AS_F000_BLS_LOC_AimRunStart_B", "AS_F000_FFF_LOC_RunStart_N"):
            self.assertIs(photo_tracks(name, tracks), tracks)

    def test_gait_boundary_preserves_stride_and_quaternion_signs(self):
        import numpy as np
        from bp_wardrobe.wardrobe_pose import gait_cycle
        # The left and right neighbours of zero are -1 and +1. The two
        # endpoint keys in the source take are deliberately out of step.
        loc = np.array([[.3], [1.], [2.], [-2.], [-1.], [-.2]])
        rot = np.array([[1., 0., 0., 0.]]*6)
        rot[3:] *= -1
        poses = gait_cycle([("leg", "location", loc), ("leg", "rotation_quaternion", rot)])
        for (_, _, result), original in zip(poses, (loc, rot)):
            np.testing.assert_array_equal(result[1:-1], original[1:-1])
        np.testing.assert_allclose(poses[0][2][[0, -1]], 0)
        np.testing.assert_allclose(poses[1][2], rot)
        np.testing.assert_array_equal(loc[[0, -1], 0], [.3, -.2])
        self.assertEqual(rot[3, 0], -1.)

    def test_playback_preparation_is_hidden_bounded_and_interruptible(self):
        import struct
        from types import SimpleNamespace
        from bp_wardrobe.wardrobe_turn import LiveView, CAPACITY
        view = LiveView.__new__(LiveView)
        view.map = bytearray(CAPACITY)
        view.pose = SimpleNamespace(index=0, count=60, rate=60)
        view.keys = {"light": 1}
        drawn = []

        def draw(sample=None):
            if sample is None:
                self.assertFalse(view.preparing)
                self.assertEqual(view.keys, {"light": 1})
                return
            view.keys[0] = sample
            drawn.append(sample)
            view.publish(0, cached=b"abcd", sample=sample)
            if sample == 3 and stop:
                stop()

        view.draw = draw
        for stop in (None, lambda: view.map.__setitem__(136, 0),
                     lambda: struct.pack_into("<d", view.map, 8, 40.),
                     lambda: struct.pack_into("<i", view.map, 96, 3)):
            view.map[136] = 1
            drawn.clear()
            view.prepare_loop(True)
            self.assertEqual(drawn, list(range(1, 4 if stop else 60)))
            self.assertEqual(struct.unpack_from("<i", view.map, 64)[0], 0)
            self.assertFalse(view.preparing)
        struct.pack_into("<i", view.map, 96, 0)
        view.pose.count = 257
        drawn.clear()
        with patch("bp_wardrobe.wardrobe_turn.time.monotonic", side_effect=[0., 1.3]):
            view.prepare_loop(False)
        boundary = [250, 252, 254, 256, 2, 4, 6]
        self.assertEqual(drawn, boundary)
        drawn.clear()
        with patch("bp_wardrobe.wardrobe_turn.time.monotonic", return_value=0.):
            view.prepare_loop(False)
        self.assertEqual(drawn, boundary + [8, 248, 10, 246, 12, 244, 14, 242, 16, 240, 18, 238])
        self.assertEqual(struct.unpack_from("<i", view.map, 64)[0], 0)

    def test_orthographic_closeup_limits_outline_distance(self):
        from bp_wardrobe.wardrobe_turn import camera_distance
        self.assertAlmostEqual(camera_distance(1.6, .3), 1.28)
        self.assertLess(camera_distance(1.6, .3), camera_distance(1.6, 1.6))
        self.assertLessEqual(camera_distance(1.6, 10.), 4.81)

    def test_tights_bridge_joins_mismatched_rings_once_without_holes(self):
        from math import cos, sin, tau
        from bp_fitting.waist import _join_rings, _boundary
        try:
            from mathutils import Vector
        except ImportError:
            self.skipTest("Blender required")
        for n in (30, 32):
            pts = [Vector((cos(i*tau/count), sin(i*tau/count), z))
                   for count, z in ((n, 1.), (34, 1.1)) for i in range(count)]
            faces = list(_join_rings(pts, range(n), range(n, len(pts))))
            self.assertEqual(len(faces), len(pts))
            self.assertEqual(set(_boundary(pts, faces, .9, 1.2).values()), set(range(len(pts))))
            for i,j,k in faces:
                a,b,c = pts[i],pts[j],pts[k]
                self.assertGreater((b-a).cross(c-a).dot(Vector((a.x,a.y,0))), 0)

    def test_single_ear_keeps_other_and_reloads(self):
        a = self.apply({"earL": item("other", 2)})
        worn = equipped(a, self.categories)
        self.assertEqual(worn["earL"]["parts_name"], "other")
        self.assertEqual(worn["earR"]["parts_name"], "ear")
        b = self.apply({"earR": item("")}, a)
        self.assertNotIn("earR", equipped(b, self.categories))
        self.assertEqual(equipped(b, self.categories)["earL"]["parts_color_id"], 2)
        self.assertEqual(self.original["accessory4"], item("ear"))
        self.assertEqual(self.apply({}), self.original)

    def test_full_slots(self):
        a = {f"accessory{i}": item("keep") for i in range(1, 10)}
        a["accessory4"] = item("ear")
        with self.assertRaises(ValueError):
            self.apply({"earR": item("other")}, a)
        b = self.apply({"ring": item("band"), "earL": item(""), "earR": item("")}, a)
        self.assertEqual(b["accessory4"]["parts_name"], "band")
        self.assertEqual(b["accessory8"], item("keep"))

    def test_finger_binding(self):
        for hand in SIDES:
            for finger in FINGERS:
                worn = self.apply({"ring": dict(item("band"), hand=hand, finger=finger)})
                ring = equipped(worn, self.categories)["ring"]
                self.assertEqual(finger_anchor(ring, "R_Ring1_J"), f"{hand}_{finger}1_J")
                self.assertEqual(finger_anchor(ring, "R_Index2_J"), f"{hand}_{finger}2_J")

    def test_side_dyes_and_rebuild(self):
        a = self.apply({"sockL": item("stocking", 2), "sockR": item("stocking", 4)})
        b = self.apply({"sockR": item("stocking", 7)}, a)
        self.assertEqual(equipped(b, self.categories)["sockL"]["parts_color_id"], 2)
        self.assertEqual(dye_changes(a, b), {"sockR"})
        self.assertFalse(dye_changes(a, self.apply({"sockL": item("")}, b)))
        self.assertFalse(dye_changes(a, self.apply({"hair": item("long")}, b)))
        self.assertFalse(dye_changes(a, self.apply({"ring": item("band")}, b)))
        self.assertEqual(dye_changes(a, self.apply({"upper": item("dress", 4)}, b)), {"upper", "sockR"})

    def test_dye_worn_sock_skips_covered_garments(self):
        a = dict(self.original, lower=item("skirt"))
        options = {("sockL", "skirt", 0), ("sockL", "dress", 0)}
        self.assertEqual(outfit_sock(a, {}, options), item("skirt"))
        self.assertEqual(outfit_sock(a, {"lower": "upper"}, options), item("dress"))
        self.assertIsNone(outfit_sock(a, {}, set()))

    def test_hand_camera_tracks_back_and_fingers_on_both_sides(self):
        import numpy as np
        from bp_wardrobe.wardrobe_turn import hand_frame
        wrist = np.array([2., -3., 1.])
        for side, sign in (("L", 1), ("R", -1)):
            for axes in (np.eye(3), np.array([[0., 1., 0.], [0., 0., 1.], [1., 0., 0.]])):
                middle = wrist + axes[:, 1]
                across = sign * axes[:, 0] * .3
                frame = hand_frame(side, wrist, middle + across, middle, middle - across)
                np.testing.assert_allclose(frame, axes)
        with self.assertRaises(ValueError):
            hand_frame("L", wrist, wrist, wrist, wrist)

    def test_camera_and_frame_channels_are_independent(self):
        import struct
        import numpy as np
        from bp_wardrobe.wardrobe_turn import LiveView, HEADER, MAIN, DETAIL, CAPACITY
        view = LiveView.__new__(LiveView)
        view.map = bytearray(CAPACITY)
        struct.pack_into("<i", view.map, 96, 119)
        view.pose = Mock(index=47)
        view.cache = None
        params = (2, 127., 1., 0., .5, 1., .75, 2.)
        struct.pack_into("<ii7d", view.map, 0, 4, *params)
        view.camera()
        for i in (0, 1, 2, 3, 0):
            rgba = np.full((756, 574, 4) if not i else (256, 256, 4), i+1, np.uint8)
            rgba[0, 0] = [23, 17, i+1, 105]
            view.publish(i, rgba)
        struct.pack_into("<2d", view.map, 80, -31., 146.)
        aim = (27., 8., -12., -11., 5.)
        struct.pack_into("<5f", view.map, 108, *aim)
        self.assertEqual(view.camera(True), (*params, -31., 146., *aim))
        self.assertEqual(view.camera(), (*params, -31., 146.))
        self.assertEqual(struct.unpack_from("<4i", view.map, 64), (2, 1, 1, 1))
        self.assertEqual(struct.unpack_from("<3i", view.map, 96), (119, 47, 47))
        self.assertEqual(view.map[HEADER:HEADER+4], bytes([1, 17, 23, 105]))
        self.assertEqual(view.map[HEADER+MAIN], 1)
        for i in range(3):
            self.assertEqual(view.map[HEADER+2*MAIN+(2*i+1)*DETAIL], i+2)

    def test_lip_occlusion_can_stay_visible_without_the_jaw_outline(self):
        from types import SimpleNamespace as NS
        from bp_character import character_outline as outline

        mat = Mock()
        mat.name = outline.PREFIX + "face"
        flags = Mock()
        regions = NS(data=[NS(vector=NS(z=z)) for z in (-2, -1, 0)])
        mesh = NS(materials=[mat, None],
                  attributes={outline.NATIVE: flags, "bp_face_regions": regions},
                  polygons=[NS(vertices=[i], material_index=int(i == 2)) for i in range(3)])
        obj = Mock(type="MESH", data=mesh)
        obj.get.return_value = "face"
        style = ({"pbrMetallicRoughness": {"baseColorFactor": [0, 0, 0, 1]}}, None, None)
        with patch.object(outline, "style", return_value=style), patch.object(outline, "ink_shader"):
            outline.mark_surfaces(NS(objects=[obj]), preserve_lips=True)
            flags.data.foreach_set.assert_called_with("value", [False, True, False])
            outline.mark_surfaces(NS(objects=[obj]))
            flags.data.foreach_set.assert_called_with("value", [True, True, False])

    def test_independent_sock_ignores_outfit_dye_exclusion(self):
        import numpy as np
        from bp_lighting.dye_textures import fabric_albedo, upper_albedo
        from bp_lighting.save_colors import fabric_inks
        fabric = np.array([[[.8, .8, .8, .75]]])
        mask = np.zeros_like(fabric)
        inks, override = fabric_inks(item("stocking", 1), {}, {}, False, [], False, True, True, {})
        self.assertTrue(override)
        fixed = upper_albedo(fabric, mask, np.array(inks), mask)
        self.assertEqual(fixed[0, 0, 0], fixed[0, 0, 1])
        dyed = fabric_albedo(fabric, inks[0])
        self.assertGreater(dyed[0, 0, 0], dyed[0, 0, 1])
        self.assertEqual(dyed[0, 0, 3], .75)
        _, override = fabric_inks(item("stocking", 0), {}, {}, False, [], False, True, True, {})
        self.assertFalse(override)

    def test_sock_catalogue_includes_tights_and_one_piece_costumes(self):
        from wardrobe import JOINED_SOCKS, sock_kind
        for key in JOINED_SOCKS:
            slot = "upper" if key.startswith("bdu_") else "lower"
            self.assertEqual(sock_kind(slot, key, "F200", False), "tights")
            self.assertEqual(sock_kind(slot, key, "F200", True), "separate")
        self.assertEqual(sock_kind("upper", "bdu_drs_001_03", "F100", False), "separate")
        self.assertEqual(sock_kind("lower", "bdl_mdn_001_03", "F100", False), "separate")
        self.assertIsNone(sock_kind("lower", "bdl_idd_001_04", "F200", False))
        self.assertIsNone(sock_kind("shoes", "sho_socks", "F000", False))

    def test_shortening_a_hip_shell_restores_inner_layer_only_for_separate_socks(self):
        from bp_fitting.wardrobe_fit import detached_tights
        for slot, key in (("upper", "bdu_spf_002_03"), ("upper", "bdu_spf_002_06"),
                          ("lower", "bdl_wnt_001_05"), ("lower", "bdl_drs_004_03")):
            base = {slot: item(key), "gender": 1, "underwear": item("udp_vst_001_01", 2)}
            self.assertIsNone(detached_tights(base))
            tights = item("bdu_spf_002_06")
            self.assertIsNone(detached_tights(dict(base, studio_socks={"sockR": tights})))
            for change in (item("bdl_drs_004_07"), item("bdl_mdn_001_03"), item("")):
                for other in ({}, {"sockR": tights}, {"sockR": change}):
                    a = dict(base, studio_socks=dict(other, sockL=change))
                    self.assertEqual(detached_tights(a), slot)
                    self.assertEqual(a["underwear"], item("udp_vst_001_01", 2))
        # The open leg inserts are sewn into the shorts on these dresses.
        a = dict(gender=1, upper=item("bdu_drs_002_03"), studio_socks={"sockL": item("")})
        self.assertIsNone(detached_tights(a))

    def test_double_sided_star_garter_is_trimmed_only_on_its_own_leg(self):
        from math import sin, cos, tau
        from types import SimpleNamespace as NS
        from collections import namedtuple
        from bp_fitting.wardrobe_fit import _trim_faces
        Point = namedtuple("Point", "x y z")
        points = [Point(-.1 + .06*cos(tau*i/24), .06*sin(tau*i/24), z)
                  for z in (.68, .74) for i in range(24)]
        faces = []
        for i in range(24):
            j = (i + 1) % 24
            for ids in ((i, j, i+24), (i+24, j, j+24)):
                for tri in (ids, ids[::-1]):
                    faces.append(NS(index=len(faces), material_index=0, vertices=tri,
                                    edge_keys=list(zip(tri, tri[1:] + tri[:1]))))
        material = NS(name="M_CH_F000_bdl_spf_002_03.001")
        mesh = NS(materials=[material], polygons=faces)
        self.assertEqual(_trim_faces(mesh, {0: "trim"}, points, -1, .885), set(range(96)))
        self.assertFalse(_trim_faces(mesh, {0: "trim"}, points, 1, .885))
        material.name = "M_CH_F000_bdl_spf_002_03_out"
        self.assertFalse(_trim_faces(mesh, {0: "trim"}, points, -1, .885))

        material.name = "M_CH_F200_bdl_other_001_04"
        self.assertEqual(_trim_faces(mesh, {0: "trim"}, points, -1, .885), set(range(96)))
        # Two coincident panels with an open seam do not form a leg ring.
        mesh.polygons = faces[:-4]
        self.assertFalse(_trim_faces(mesh, {0: "trim"}, points, -1, .885))
        mesh.polygons = faces[:]
        mesh.polygons[1] = faces[0]
        self.assertFalse(_trim_faces(mesh, {0: "trim"}, points, -1, .885))

    def test_both_boots_must_overlap_the_tights_before_shortening_bare_legs(self):
        from types import SimpleNamespace as NS
        from bp_fitting.wardrobe_fit import _boot_cut, _trim_faces
        from collections import namedtuple
        Point = namedtuple("Point", "x y z")
        points = [Point(x, 0, z) for x in (-.1, .1) for z in (.01, .41, .35, .72)]
        mesh = NS(materials=[NS(name="M_CH_F000_bdl_custom")],
                  polygons=[NS(material_index=0, vertices=(0, 1, 4, 5)),
                            NS(material_index=1, vertices=(2, 3, 6, 7))])
        roles = {0: "trim", 1: "sock"}
        self.assertAlmostEqual(_boot_cut(mesh, roles, points), .349)
        self.assertFalse(_trim_faces(mesh, roles, points, 1, .885))
        points[5] = Point(.1, 0, .32)
        self.assertEqual(_boot_cut(mesh, roles, points), 0.)
        points[5] = Point(.1, 0, .41)
        points[6] = Point(.1, 0, .20)
        self.assertEqual(_boot_cut(mesh, roles, points), 0.)

    def test_replacement_requires_weights_and_bones_for_all_used_vertices(self):
        from types import SimpleNamespace as NS
        from bp_fitting.wardrobe_fit import _can_bind
        arm = NS(data=NS(bones={"ankle", "toe"}))
        data = NS(vertices=range(4), normals=range(4),
                  weights=[[("ankle", 1.)], [("toe", 1.)], [("toe", 1.)], []])
        self.assertTrue(_can_bind(arm, data, [[0, 1, 2]]))
        self.assertFalse(_can_bind(arm, data, [[1, 2, 3]]))
        arm.data.bones.remove("toe")
        self.assertFalse(_can_bind(arm, data, [[0, 1, 2]]))

    def test_single_tights_follow_the_inner_opening_around_either_thigh(self):
        from math import cos, sin, tau
        from types import SimpleNamespace as NS
        from bp_fitting.wardrobe_fit import _leg_opening
        for sign in (1, -1):
            rim = [(sign * (.09 + .06*cos(i*tau/18)), .08*sin(i*tau/18), .96 + .04*cos(i*tau/18))
                   for i in range(18)]
            field = _leg_opening(rim, sign)
            for x, y, z in rim:
                self.assertAlmostEqual(field(NS(x=x, y=y, z=z)), 0)
                self.assertLess(field(NS(x=x, y=y, z=z+.001)), 0)
                self.assertGreater(field(NS(x=x, y=y, z=z-.001)), 0)
                self.assertLess(field(NS(x=-x, y=y, z=z-.001)), 0)
            self.assertLess(field(NS(x=0, y=0, z=.92)), 0)

    def test_leg_opening_preserves_the_shared_edge_skinning_and_triangle_area(self):
        try:
            from mathutils import Vector
        except ImportError:
            self.skipTest("Blender required")
        from bp_fitting.wardrobe_fit import LegSurface, _split_opening
        vertices = [Vector((x,0,z)) for z in (0,1) for x in (0,1)]
        data = LegSurface("", None, [[0,1,2],[2,1,3]], vertices, vertices.copy(),
                          [Vector((0,-1,0))]*4, vertices.copy(),
                          [[("leg",1.)]]*2 + [[("hip",1.)]]*2, 1., [])
        fabric, thigh = _split_opening(data, lambda p: .25-p.z)
        edge = {i for face in thigh for i in face} & {i for face in fabric for i in face}
        self.assertEqual(len(edge), 3)
        for i in edge:
            self.assertAlmostEqual(vertices[i].z, .25)
            self.assertEqual(data.uv[i], vertices[i])
            self.assertEqual(data.ink[i], vertices[i])
            self.assertEqual(dict(data.weights[i]), {"leg":.75, "hip":.25})
        for faces, area in ((thigh,.25), (fabric,.75)):
            signed = [(vertices[b]-vertices[a]).cross(vertices[c]-vertices[a]).y / -2 for a,b,c in faces]
            self.assertTrue(all(v > 0 for v in signed))
            self.assertAlmostEqual(sum(signed), area)

    def test_independent_tights_retain_both_sources_when_reopened(self):
        left, right = "bdl_wnt_001_02", "bdu_spf_002_03"
        a = dict(self.original, lower=item("skirt"))
        allowed = {("sockL", left, 0), ("sockR", right, 0)}
        pair = compose(a, {"sockL": item(left, 2), "sockR": item(right, 5)}, self.categories, allowed)
        restored = equipped(json.loads(json.dumps(pair)), self.categories)
        self.assertEqual((restored["sockL"], restored["sockR"]), (item(left, 2), item(right, 5)))
        self.assertEqual((pair["upper"], pair["lower"]), (a["upper"], a["lower"]))

    def test_tights_reuse_slightly_offset_centre_row_without_slivers(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("Blender required")
        from bp_fitting.wardrobe_fit import _bisect_crotch
        mesh = bpy.data.meshes.new("Tights centre")
        obj = bpy.data.objects.new("Tights centre", mesh)
        try:
            # The middle row is 1.1 micrometres off axis in the star outfit.
            mesh.from_pydata([(x, 0, z) for z in (.95, 1.) for x in (-.04, .0000011, .04)],
                             [], [(0, 1, 3), (1, 4, 3), (1, 2, 4), (2, 5, 4)])
            mesh.update()
            _bisect_crotch(obj, {0: "sock"})
            self.assertEqual((len(mesh.vertices), len(mesh.polygons)), (6, 4))
            self.assertEqual([v.index for v in mesh.vertices if v.co.x == 0], [1, 4])
            for face in mesh.polygons:
                self.assertAlmostEqual(face.area, .001)
        finally:
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)

    def test_smoothing_an_asymmetric_fabric_fold_preserves_the_centre_line(self):
        try:
            from mathutils import Vector
        except ImportError:
            self.skipTest("Blender required")
        from types import SimpleNamespace as NS
        from bp_fitting.wardrobe_fit import _relax_waist
        points = [Vector((x, 0, z)) for x, z in ((0, .96), (0, .961), (-.03, .95), (.07, .95))]
        data = NS(vertices=points, faces=[[2, 0, 1], [0, 3, 1]], normals=[Vector((0, -1, 0))]*4)
        _relax_waist(data)
        self.assertLess(points[0].z, .96)
        self.assertEqual((points[0].x, points[1].x), (0., 0.))

    def test_bisected_tights_share_positions_but_can_have_independent_uv_seams(self):
        try:
            from mathutils import Vector
        except ImportError:
            self.skipTest("Blender required")
        from bp_fitting.surfaces import _clip_tights
        halves = []
        for sign in (-1, 1):
            verts = [Vector((x, y, 1)) for x, y in ((-1, 0), (1, 0), (1, 1), (-1, 1))]
            uv = [Vector(((v.x+1)/2, v.y, 0)) for v in verts]
            faces = _clip_tights([[0, 1, 2], [0, 2, 3]], sign, verts, uv)
            self.assertEqual(len(faces), 3)
            self.assertTrue(all(verts[i].x * sign >= 0 for f in faces for i in f))
            seam = [i for i in range(len(verts)) if verts[i].x == 0]
            self.assertEqual(len(seam), 3)
            self.assertTrue(all(uv[i].x == .5 for i in seam))
            halves.append({tuple(verts[i]) for i in seam})
        self.assertEqual(halves[0], halves[1])

    def test_orbit_keeps_neutral_foot_axis_stationary_at_all_angles(self):
        try:
            from mathutils import Vector
        except ImportError:
            self.skipTest("Blender required")
        from bp_wardrobe.wardrobe_turn import orbit
        frame = (.17, -.24, .8, 1.8)
        for angle in (-180, -90, 0, 47, 90, 180):
            target, axes, span = orbit(frame, angle, 2., (.1, -.2))
            local = axes.transposed() @ (Vector((frame[0], frame[1], 0.)) - target)
            self.assertAlmostEqual(local.x, -.18, places=5)
            self.assertAlmostEqual(local.y, .36 - .8 / (1+.045**2)**.5, places=5)
            self.assertEqual(span, .9)

    def test_stocking_extension_requires_saved_opt_in(self):
        from bp_fitting.wardrobe_fit import extend_stockings
        for value in (None, False, "false", 1, "true"):
            self.assertFalse(extend_stockings({"studio_extend_socks": value}))
        self.assertFalse(extend_stockings(self.original))
        enabled = dict(self.original, studio_extend_socks=True)
        self.assertTrue(extend_stockings(self.apply({"sockL": item("stocking", 3)}, enabled)))
        self.assertFalse(dye_changes(enabled, dict(enabled, studio_extend_socks=False)))

    def test_transferred_hem_keeps_both_triangles_of_a_ring_together(self):
        from types import SimpleNamespace
        from bp_fitting.wardrobe_fit import _within_hem
        a = SimpleNamespace(z=.636)
        b = SimpleNamespace(z=.673)
        for top, expected in ((.6537, False), (.656, True)):
            self.assertEqual(_within_hem([a, a, b], top), expected)
            self.assertEqual(_within_hem([a, b, b], top), expected)

    def test_only_transverse_uv_splits_require_plain_cuff_transfer(self):
        from types import SimpleNamespace
        from bp_fitting.wardrobe_fit import _split_cuff

        class V(tuple):
            z = property(lambda self: self[2])
            length = property(lambda self: sum(n*n for n in self)**.5)

            def __sub__(self, other):
                return V(a-b for a,b in zip(self, other))

        a, b, c, d = (V(p) for p in ((0,0,.75), (.05,0,.75), (0,0,.72), (.05,0,.79)))
        sock = SimpleNamespace(vertices=[a,b,c,b,a,d], faces=[[0,1,2], [3,4,5]],
                               uv=[V((0,0))] * 6)
        self.assertFalse(_split_cuff(sock))
        sock.uv[3:] = [V((0,.5))] * 3
        self.assertTrue(_split_cuff(sock))
        sock.vertices = [a,c,b,c,a,d]  # The seam runs down the leg.
        self.assertFalse(_split_cuff(sock))

    def test_short_sock_replaces_the_old_raised_thigh_hem_before_local_fitting(self):
        from types import SimpleNamespace as NS
        from bp_fitting.wardrobe_fit import _cuff_patch
        sock, skin = NS(top=.493), NS()
        owner = NS(find_armature=lambda: True)
        with patch("bp_fitting.cuffs._split_cuff", return_value=True), \
             patch("bp_fitting.cuffs.surface", return_value=skin), \
             patch("bp_fitting.cuffs._match_cuff", return_value=object()) as match, \
             patch("bp_fitting.cuffs._install_cuff", return_value={4, 5}):
            ids = _cuff_patch(None, owner, [], {0:"sock"}, 1, sock, None, "L", None, .755)
            self.assertEqual(ids, {4, 5})
            self.assertEqual(match.call_count, 1)
            self.assertGreater(sock.top + match.call_args.args[5], .755)
            match.reset_mock()
            match.side_effect = [None, object()]
            _cuff_patch(None, owner, [], {0:"sock"}, 1, sock, None, "L", None, .755)
            self.assertEqual(match.call_count, 2)
            self.assertLess(sock.top + match.call_args.args[5], .755)

    def test_short_sock_stripe_keeps_native_faces_and_animated_boundaries(self):
        try:
            from mathutils import Vector
            from mathutils.kdtree import KDTree
        except ImportError:
            self.skipTest("Requires Blender")
        from types import SimpleNamespace as NS
        from bp_fitting.wardrobe_fit import LegSurface, _match_cuff, _split_cuff

        # One coarse strip on the leg, three on the sock and one above
        # the cuff. The stripe shares positions but has its own UV island.
        def ring(z):
            return [Vector((x, y, z)) for x, y in ((.06, 0), (.12, 0), (.09, .05))]

        faces = [(i, (i+1)%3, i+3) for i in range(3)]
        faces += [((i+1)%3, (i+1)%3+3, i+3) for i in range(3)]

        def section(levels):
            points, triangles, uv = [], [], []
            for j, (low, high) in enumerate(zip(levels, levels[1:])):
                points.extend(ring(low) + ring(high))
                triangles.extend([[6*j+i for i in f] for f in faces])
                uv.extend([Vector((0, .3*j, 0))] * 6)
            return LegSurface("test", None, triangles, points, uv, [Vector((0,1,0))]*len(points),
                              uv, [[("calf", 1.)]]*len(points), levels[-1], [(1,1,1,1)]*len(points))

        sock = section([.44, .475, .485, .49])
        skin = section([.4902, .53])
        self.assertTrue(_split_cuff(sock, sock.top-.06))
        self.assertFalse(_split_cuff(sock))
        world = ring(.4402) + ring(.5302)
        mesh = NS(polygons=[NS(vertices=f, material_index=0) for f in faces],
                  vertices=[NS(groups=[NS(group=0, weight=1.)]) for _ in world])
        owner = NS(data=mesh, vertex_groups=[NS(name="leg")],
                   find_armature=lambda: NS(data=NS(bones={"leg", "calf"})))

        def fit(sign=1):
            return _match_cuff(owner, world, {0:"skin"}, sign, (sock, skin), .06, .001)

        old, (fabric, knee), groups = fit()
        self.assertEqual([len(old), *map(len, groups)], [6, 18, 6])
        self.assertEqual(fabric.vertices[:3], world[:3])
        self.assertEqual(knee.vertices[-3:], world[-3:])
        self.assertEqual(fabric.vertices[-3:], knee.vertices[:3])
        self.assertEqual(fabric.weights[0], [("leg", 1.)])
        self.assertEqual(fabric.weights[6], [("calf", 1.)])
        self.assertEqual(fabric.uv, sock.uv)
        self.assertNotEqual(sock.vertices[0], world[0])
        self.assertIsNone(fit(-1))
        # Taking the sock off uses only the skin and retains the same seams.
        bare = section([.44, .49, .53])
        _, (leg,), _ = _match_cuff(owner, world, {0:"sock"}, 1, (bare,), .09, .001,
                                    exposed_top=.49)
        self.assertEqual(leg.vertices[:3], world[:3])
        self.assertEqual(leg.vertices[-3:], world[-3:])
        self.assertIsNone(_match_cuff(owner, world, {0:"sock"}, 1, (bare._replace(colors=[]),),
                                      .09, .001, exposed_top=.49))
        world[0].x += .02
        self.assertIsNone(fit())
        world[0].x -= .02
        mesh.polygons.pop()
        self.assertIsNone(fit())

    def test_short_sock_patch_can_replace_all_visible_faces_above_a_boot(self):
        from types import SimpleNamespace as NS
        from bp_fitting.wardrobe_fit import dress_legs

        obj = Mock(type="MESH")
        obj.get.side_effect = {"bp_slot": "upper"}.get
        obj.matrix_world = Mock()
        obj.matrix_world.__matmul__ = Mock(side_effect=lambda co: co)
        mesh = obj.data
        mesh.vertices = [NS(co=NS(x=.1, z=.817))]
        mesh.polygons = [NS(index=0, material_index=0, vertices=[0])]
        mesh.materials = [NS(name="original")]
        mesh.attributes.get.return_value.data = [NS(value=False)]
        app = {"studio_socks": {"sockL": item("bdl_drs_004_07")}}
        sock = NS(joined=False, material="short", top=.493)
        with patch.dict("sys.modules", bpy=Mock()), patch("bp_fitting.wardrobe_fit.donor"), \
                patch("bp_fitting.wardrobe_fit.surface", return_value=sock), patch("bp_fitting.wardrobe_fit._bisect_crotch"), \
                patch("bp_fitting.wardrobe_fit._sections", return_value={0: "sock"}), \
                patch("bp_fitting.wardrobe_fit._matching_uvs", return_value={}), \
                patch("bp_fitting.wardrobe_fit._cuff_patch", return_value={0}):
            self.assertEqual(dress_legs(NS(objects=[obj]), app, None, None, None), 1)
            self.assertTrue(mesh.attributes.get.return_value.data[0].value)

    def test_hidden_sock_requires_a_real_cut_and_no_exposed_surface_on_that_side(self):
        from types import SimpleNamespace as NS
        from bp_fitting.wardrobe_fit import _sock_hidden

        world = [NS(x=.1, z=.72), NS(x=-.1, z=.25)]
        roles = {0: "skin"}
        obj = NS(data=NS(polygons=[NS(material_index=0, vertices=[0, 1])]))
        objects = [("upper", obj, roles, world)]
        cuts = {"upper": {"M_CH_F000_bdl_R01_001_04_socks": 100}}
        self.assertTrue(_sock_hidden(objects, cuts, 1, .493))
        self.assertFalse(_sock_hidden(objects, cuts, -1, .493))
        self.assertFalse(_sock_hidden(objects, cuts, 1, .8))
        self.assertFalse(_sock_hidden(objects, {"upper": {"skin": 20}}, 1, .493))
        roles[0] = "sock"
        self.assertFalse(_sock_hidden(objects, cuts, 1, .493))

    def test_lower_native_stocking_extends_only_on_its_long_side(self):
        from types import SimpleNamespace as NS
        from unittest.mock import Mock
        from bp_fitting.wardrobe_fit import dress_legs

        class Identity:
            def __matmul__(self, point):
                return point

        class Point(tuple):
            x = property(lambda self: self[0])
            z = property(lambda self: self[2])

        # One long side with an angular shorts seam and one ankle sock.
        verts, faces = [], []
        for sign, top in [(1, .816), (-1, .303)]:
            for mat, heights in [(0, (.2, top, top)), (1, (top, .914, .967))]:
                start = len(verts)
                verts.extend(NS(co=Point((sign * x, 0., z))) for x, z in zip((.06, .09, .11), heights))
                faces.append(NS(index=len(faces), material_index=mat,
                                vertices=range(start, start+3), loop_indices=range(start, start+3)))
        mesh = NS(vertices=verts, polygons=faces, uv_layers=NS(active=NS(data=[])),
                  materials=[NS(name="pair"), NS(name="skin")], update=Mock())
        obj = NS(type="MESH", matrix_world=Identity(), data=mesh, get={"bp_slot": "lower"}.get)
        app = {"lower": item("bdl_off_008_03"), "studio_extend_socks": False}
        with patch.dict("sys.modules", bpy=Mock()), patch("bp_fitting.wardrobe_fit._sections", return_value={0:"sock", 1:"skin"}), \
                patch("bp_fitting.wardrobe_fit.donor", return_value="pair"), \
                patch("bp_fitting.wardrobe_fit.surface", return_value=NS(material="pair", top=.816)), \
                patch("bp_fitting.wardrobe_fit._project") as project:
            dress_legs(NS(objects=[obj]), app, None, None, None)
            self.assertEqual([f.material_index for f in faces], [0, 1, 0, 1])
            app["studio_extend_socks"] = True
            dress_legs(NS(objects=[obj]), app, None, None, None)
            self.assertEqual([f.material_index for f in faces], [0, 0, 0, 1])
            project.assert_called_once()
            self.assertTrue(project.call_args.kwargs["fill"])

    def test_long_stocking_extension_stops_at_the_new_single_tights_cut(self):
        from types import SimpleNamespace as NS
        from bp_fitting.wardrobe_fit import _extend_insert
        # Only the opening has skin material. It can touch the centre
        # and extend above the ordinary thigh cutoff on high-cut variants.
        points = [NS(x=x, z=z) for x, z in ((0, .92), (.1, .9), (.13, 1.029), (.1, 1.06))]
        mesh = Mock()
        mesh.attributes = {"bp_stocking_waist": True}
        mesh.materials.find.return_value = 2
        mesh.polygons = [NS(index=0, material_index=0, vertices=(0, 2, 3), loop_indices=(0, 1, 2)),
                         NS(index=1, material_index=1, vertices=(0, 1, 2), loop_indices=(3, 4, 5))]
        inserts = [(mesh, {1: "skin"}, points)]
        with patch("bp_fitting.wardrobe_fit._project") as project:
            _extend_insert(inserts, -1, set(), Mock(), Mock(), tights=True)
            project.assert_not_called()
            _extend_insert(inserts, 1, set(), Mock(), Mock())
            project.assert_called_once()
        self.assertEqual([f.material_index for f in mesh.polygons], [0, 2])

    def test_extension_follows_thigh_to_shorts_without_coloring_waist(self):
        from bp_fitting.wardrobe_fit import _leg_panels
        a, b = (.05, 0, .755), (.08, 0, .812)
        c, d = (.08, .03, .914), (.12, .04, .967)
        panels = {0: (a, b, c), 1: (b, c, d), 2: (c, d, (.13, .05, 1.063)),
                  3: ((.1, 0, .92), (.1, .03, .91), (.12, .04, .99))}
        self.assertEqual(_leg_panels(panels), {0, 1})
        self.assertEqual(_leg_panels({}), set())

    def test_thigh_insert_requires_matching_leg_edge(self):
        from bp_fitting.wardrobe_fit import _leg_panels
        a, b = (.06, .02, .863), (.11, 0, .884)
        panels = {0: (a, b, (.1, .02, .92)), 1: (b, (.1, .02, .92), (.11, 0, 1.014))}
        self.assertEqual(_leg_panels(panels, {a, b}), {0, 1})
        self.assertEqual(_leg_panels(panels, {b}), set())
        self.assertEqual(_leg_panels(panels, {(-.06, .02, .863), (-.11, 0, .884)}), set())

    def test_hem_extension_only_applies_to_long_stockings(self):
        from bp_fitting.wardrobe_fit import stocking_height
        self.assertEqual(stocking_height(.508, True), .508)
        self.assertEqual(stocking_height(.755, False), .755)
        self.assertGreaterEqual(stocking_height(.755, True), .8845)
        self.assertEqual(stocking_height(.962, True), .962)
        self.assertFalse(dye_changes(self.original, dict(self.original, studio_extend_socks=True)))

    def test_wardrobe_foot_variant_respects_each_side(self):
        from bp_assets.player_parts import Part, stocking_mesh
        options = ("SK_CH_F000_sho_naked", "SK_CH_F000_sho_socks")
        native = {"upper": Part(("dress",), (), 0, -1, -1, [], uses_socks=True)}
        self.assertIsNone(stocking_mesh(options, native, {"sockL": item(""), "sockR": item("")}))
        self.assertEqual(stocking_mesh(options, native, {"sockL": item("")}), 1)
        self.assertEqual(stocking_mesh(options, {}, {"sockR": item("stocking")}), 1)
        self.assertIsNone(stocking_mesh(options, {}, {"sockR": item("")}))

    def test_validate(self):
        for invalid in ({"upper": item("other")}, {"ring": dict(item("band"), finger="wrist")},
                        {"ring": dict(item("band"), hand="left")}, {"sockL": item("stocking", -1)},
                        {"upper": item("dress", 1, 3)}, {"upper": dict(item("dress"), parts_color_s=5)},
                        {"earR": item("../asset")}, {"hair": item("")}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.apply(invalid)

    def test_mod_paths_match_component_boundaries(self):
        owners = {"/game/f000_bdu_001/texture/t": "tex", "/game/cp_ch_f000_bdu_001": "cp",
                  "/game/sk_ch_f000_bdu_001_hl_": "model", "/game/f000_bdu_001_02/t": "other"}
        self.assertEqual(mod_owners("CP_CH_F000_bdu_001", owners), ["cp", "model", "tex"])

    def test_preview_dye_budget_does_not_affect_exports(self):
        from bp_lighting.dye_textures import dye_size
        for size, expected in (((2048, 2048), (512, 512)), ((1024, 2048), (256, 512)),
                               ((256, 128), (256, 128)), ((4096, 1), (512, 1))):
            self.assertEqual(dye_size(*size, preview=True), expected)
            self.assertEqual(dye_size(*size), size)

    def test_preview_filter_preserves_mask_coverage_and_source(self):
        import numpy as np
        from bp_lighting.dye_textures import preview_filter
        data = np.zeros((2048, 1024, 4), np.float32)
        data[::2, ::2, 0] = 1
        data[:, ::2, 3] = 1
        reduced = preview_filter(data, 256, 512)
        self.assertEqual(reduced.shape, (512, 256, 4))
        np.testing.assert_equal(reduced[..., 0], .25)
        np.testing.assert_equal(reduced[..., 3], .5)
        self.assertEqual(data[0, 0, 0], 1)
        self.assertEqual(data[0, 1, 3], 0)

    def test_photo_menu_only_lists_local_player_takes(self):
        from bp_wardrobe.wardrobe_pose import motion_menu, motion_names
        paths = ["/Game/Animations/Player/C000/AS_C000_FFF_EMO_laugh.uasset",
                 "/Game/Animations/Player/F000/AS_F000_FFF_LOC_Wait00_N.uasset",
                 "/Game/Animations/Player/M000/AS_M000_FFF_EMO_Sit.uasset",
                 "/Game/Animations/Player/C000/AS_C000_FFF_EMO_laugh_sit.uasset",
                 "/Game/Animations/Player/C000/../AS_C000_FFF_EMO_other.uasset",
                 "/Game/Animations/Enemy/F000/AS_F000_FFF_EMO_enemy.uasset"]
        names = motion_names(paths, "F")
        self.assertEqual(len(names), 3)
        self.assertEqual(names["AS_C000_FFF_EMO_laugh"], paths[0][:-7])
        self.assertEqual(motion_menu(names, 1, 0), {"AS_F000_FFF_LOC_Wait00_N": "站立 1",
                                                  "AS_C000_FFF_EMO_laugh": "大笑"})
        self.assertFalse(motion_menu({}, 1, 0))

    def test_pose_samples_and_translations(self):
        from bp_wardrobe.wardrobe_pose import expressions, sample_frame
        for speed, values in [(1, [0, 10, 20]), (-1, [20, 10, 0])]:
            self.assertEqual([sample_frame(21, t, speed) for t in (0, 50, 100)], values)
        self.assertEqual(sample_frame(1, 100, 1), 0)
        for t in (-1, 101):
            with self.assertRaises(ValueError):
                sample_frame(10, t, 1)
        for language in range(3):
            labels, weights = expressions(language)
            self.assertIn("Smile", labels)
            self.assertTrue(all(title and weights[key] for key, title in labels.items()))

    def test_animation_closure_preserves_source_and_shortest_rotation(self):
        import numpy as np
        from bp_wardrobe.wardrobe_pose import close_loop, blend_faces
        p = np.array([(0., 0., 0.), (.1, .2, 0.), (.3, .25, 0.)])
        q = np.array([(1., 0., 0., 0.), (.5, .5, .5, .5), (-.8, .6, 0., 0.)])
        channels = [("leg", "location", p), ("leg", "rotation_quaternion", q)]
        result, count = close_loop(channels, 3, 60)
        self.assertGreater(count, 3)
        for (_, _, v), (_, _, original) in zip(result, channels):
            np.testing.assert_array_equal(v[:3], original)
            self.assertEqual(len(v), count+1)
        positions, rotations = [v for _, _, v in result]
        np.testing.assert_allclose(positions[-1], p[0])
        np.testing.assert_allclose(rotations[-1], -q[0])
        np.testing.assert_allclose(np.linalg.norm(rotations, axis=1), 1)
        self.assertTrue(np.all((rotations[2:-1]*rotations[3:]).sum(axis=1) > 0))
        self.assertEqual(close_loop(result, count+1, 60)[1], count)
        key = ("jaw", "rotation_quaternion")
        np.testing.assert_allclose(blend_faces({}, {key: -q[0]}, .5)[key], q[0])

    def test_facial_timing_uses_exact_take_and_respects_reverse_speed(self):
        from bp_wardrobe.wardrobe_pose import expressions, face_events, PhotoPose
        _, weights = expressions(0)
        pose = PhotoPose()
        pose.rate = 60
        pose.base = []
        pose.timeline = face_events("AS_C000_FFF_EMO_IdolDanceEnd", [], weights, 230/60, 1)
        self.assertEqual(pose.face_at(40), weights["Laugh"])
        self.assertEqual(pose.face_at(126), weights["Happy"])
        self.assertEqual(pose.face_at(229), [])
        other = "AS_M000_FFF_EMO_IdolDanceEnd"
        self.assertEqual(face_events(other, [], weights, 2, 1), [])
        self.assertEqual(face_events(other, [("Smile", .5, 1.)], weights, 3., -2.),
                         [(.75, 1.25, weights["Smile"])])

    def test_loop_buffers_are_exact_and_isolated_from_camera_and_insets(self):
        from bp_wardrobe.wardrobe_turn import LoopFrames
        cache = LoopFrames(limit=256)
        pixels = bytes([53, 72, 209, 255])*100
        for slot in (0, 1):
            self.assertIsNone(cache.lookup(slot, (1, 42), 7))
            cache.remember(slot, 7, pixels)
            self.assertIsNone(cache.lookup(slot, (1, 42), 7))
            cache.remember(slot, 7, pixels)
        self.assertEqual(cache.lookup(0, (1, 42), 7), pixels)
        self.assertIsNone(cache.lookup(0, (1, 42), 8))
        self.assertIsNone(cache.lookup(0, (1, 43), 7))
        self.assertEqual(cache.lookup(1, (1, 42), 7), pixels)
        for i in range(20):
            cache.remember(1, i, pixels)
        self.assertLessEqual(cache.size, cache.limit)

    def test_return_to_previous_camera_reuses_exact_frames_within_shared_limit(self):
        import zlib
        from bp_wardrobe.wardrobe_turn import LoopFrames
        pixels = bytes(range(128))
        size = len(zlib.compress(pixels, 1))
        cache = LoopFrames(limit=3 * size)

        def fill(slot, angle):
            key = (2, angle)
            self.assertIsNone(cache.lookup(slot, key, 7))
            cache.remember(slot, 7, pixels)
            self.assertIsNone(cache.lookup(slot, key, 7))
            cache.remember(slot, 7, pixels)
            self.assertLessEqual(cache.size, cache.limit)

        fill(1, 0)
        fill(0, 0)
        fill(0, 60)
        for angle in range(61, 180):
            self.assertIsNone(cache.lookup(0, (2, angle), 7))
            cache.remember(0, 7, pixels)
        self.assertEqual(cache.lookup(0, (2, 0), 7), pixels)
        self.assertIsNone(cache.lookup(0, (3, 0), 7))  # different lighting
        fill(0, 180)
        self.assertEqual(cache.size, 3 * size)
        self.assertIsNone(cache.lookup(0, (2, 60), 7))  # least recently used
        self.assertEqual(cache.lookup(0, (2, 0), 7), pixels)
        self.assertEqual(cache.lookup(1, (2, 0), 7), pixels)

    def test_live_framing_tracks_stride_for_both_raw_and_cached_frames(self):
        import struct
        import numpy as np
        from bp_wardrobe.wardrobe_turn import LiveView, HEADER, MAIN, CAPACITY
        view = LiveView.__new__(LiveView)
        view.map = bytearray(CAPACITY)
        for sample, (w, h) in enumerate(((486, 864), (864, 486))):
            struct.pack_into("<ii", view.map, 128, w, h)
            view.framing = view.camera(True, True)[-2:]
            self.assertEqual(view.framing, (w, h))
            pixels = np.full((h, w, 4), 17+sample, np.uint8)
            if sample:
                view.publish(0, cached=pixels.tobytes(), sample=sample)
            else:
                view.publish(0, pixels, sample=sample)
            page = (sample+1) % 2
            self.assertEqual(struct.unpack_from("<ii", view.map, 144+8*page), (w, h))
            self.assertEqual(view.map[HEADER + page*MAIN + w*h*4 - 1], 17+sample)
            self.assertEqual(len(view.map), CAPACITY)

    def test_cached_playback_never_reposes_and_preserves_displayed_sample(self):
        import struct
        from bp_wardrobe.wardrobe_pose import PhotoPose
        from bp_wardrobe.wardrobe_turn import LiveView, LoopFrames, HEADER, MAIN, DETAIL, CAPACITY
        view = LiveView.__new__(LiveView)
        view.pose = PhotoPose()
        view.pose.count = 120
        view.pose.index = 17
        view.pose.seek = Mock(side_effect=AssertionError("unexpected pose evaluation"))
        view.map = bytearray(CAPACITY)
        view.cache = LoopFrames()
        view.keys = {}
        struct.pack_into("<ii7d", view.map, 0, 2, 2, 10., 1., 0., 0., 1., 1., 1.)
        light = (2, -10.)
        for slot, key in enumerate(((light, 10., 0., 1., 0., 0., *view.pose.aim, view.framing), (light, 10., 0., 1., *view.pose.aim),
                                    (light, 1.), (light, 1.))):
            for _ in range(2):
                view.cache.lookup(slot, key, view.pose.image_key(32))
            view.cache.remember(slot, view.pose.image_key(32),
                                bytes([slot+1])*(DETAIL if slot else MAIN))
        for sample in (88, 88, 32):
            struct.pack_into("<i", view.map, 96, sample)
            view.draw()
        self.assertEqual(struct.unpack_from("<4i", view.map, 64), (2, 2, 2, 2))
        self.assertEqual(struct.unpack_from("<2i", view.map, 100), (32, 88))
        self.assertEqual(view.map[HEADER], 1)
        self.assertEqual(view.pose.index, 17)
        view.pose.action = object()
        self.assertNotEqual(view.pose.image_key(32), view.pose.image_key(88))
        self.assertFalse(view.reuse(2, (light, 2.), 32))

    def test_aim_ranges_and_neutral_pose(self):
        from bp_wardrobe.wardrobe_pose import AIM_LIMITS, CENTER, PhotoPose, aim_values
        self.assertFalse(PhotoPose().set_aim(None, CENTER))
        self.assertEqual(aim_values(AIM_LIMITS), AIM_LIMITS)
        for bad in [(0,)*4, (66, 0, 0, 0, 0), (0, 0, 0, -16, 0), (0, 0, 0, 0, float("nan"))]:
            with self.assertRaises(ValueError):
                aim_values(bad)

    def test_export_ignores_transient_motion_and_camera_settings(self):
        import io
        import os
        import wardrobe
        data = dict(items=[], attached=[], current={}, extend=False)
        live = Mock(failed=False, targets={})
        request = dict(changes={}, action="vrc", take="room-only", face="@motion",
                       mouth="M_shout_03", frame=73, pitch=35, heading=132, zoom=4,
                       aspect="9:16", aim=[15, 3, 0, -7, 2])
        live.commands.return_value = io.StringIO(json.dumps(request)+"\n")
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ), \
             patch("wardrobe.read_character", return_value=({}, (1, ""))), \
             patch("wardrobe.catalogue", return_value=(data, {})), patch("wardrobe.event") as event, \
             patch("vrc.studio_export.export_package", return_value=("room.unitypackage", [])) as pack, \
             patch("character.export_character", return_value="model.blend") as export:
            wardrobe.worker(Path("source.json"), Path(folder), 1, None, 0, live)
            self.assertEqual(os.environ["BP_GAME_ACTIONS"], "0")
        self.assertEqual(event.call_args.args[0], "saved")
        self.assertEqual(export.call_args.kwargs, {"identity": (1, "")})
        self.assertEqual(export.call_args.args[0], {"studio_extend_socks": False})
        self.assertEqual(pack.call_args.args, ("model.blend", False))
        live.reset.assert_called_once()

    def test_photo_worker_reuses_hd_scene_and_keeps_export_independent(self):
        import io
        import os
        import wardrobe
        data = dict(items=[], attached=[], current={}, extend=False)
        base = dict(changes={}, light=2, angle=0, pan=[0, 0], zoom=1)
        requests = [dict(base, action=action) for action in ("preview", "photo", "photo", "blend")]
        requests[1].update(aspect=[730, 584], resolution=[1280, 1024])
        requests[2].update(angle=120, aspect="9:16", resolution=[2160, 3840])
        stream = io.StringIO("".join(json.dumps(row)+"\n" for row in requests))
        live = Mock(failed=False, targets={})
        live.commands.return_value = stream
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ), \
             patch("sys.stdin", stream), patch("wardrobe.read_character", return_value=({}, (1, ""))), \
             patch("wardrobe.catalogue", return_value=(data, {})), patch("wardrobe.event") as event, \
             patch("wardrobe.preview") as render, \
             patch("character.export_character", return_value={"bp_room_occupied": "{}"}) as export:
            wardrobe.worker(Path("source.json"), Path(folder), 1, None, 0, live)
        self.assertEqual([call.args[0] for call in event.call_args_list],
                         ["ready", "preview", "photo", "photo", "saved"])
        self.assertEqual(export.call_count, 3)
        self.assertEqual(live.bind.call_count, 2)
        self.assertEqual(live.release_buffers.call_count, 2)
        self.assertTrue(event.call_args_list[1].kwargs["live"])
        self.assertEqual([call.args[3] for call in render.call_args_list], [0, 120])
        self.assertEqual([call.kwargs["aspect"] for call in render.call_args_list], [[730, 584], "9:16"])
        self.assertEqual([call.kwargs["resolution"] for call in render.call_args_list], [[1280, 1024], [2160, 3840]])
        self.assertIsNotNone(export.call_args_list[0].kwargs["preview_dyes"])
        self.assertIsNone(export.call_args_list[1].kwargs["preview_dyes"])
        self.assertNotIn("room_pose", export.call_args_list[2].kwargs)

    def test_failed_live_view_keeps_eevee_still_at_requested_angle(self):
        import os
        import wardrobe
        data = dict(items=[], attached=[], current={}, extend=False)
        request = dict(changes={}, light=2, angle=67, pan=[0, 0], zoom=2, action="preview",
                       aspect="16:9")
        live = Mock(failed=False, targets={})
        live.commands.return_value = iter([json.dumps(request)])
        live.bind.side_effect = RuntimeError("GPU unavailable")
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ), \
             patch("wardrobe.read_character", return_value=({}, (1, ""))), \
             patch("wardrobe.catalogue", return_value=(data, {})), patch("wardrobe.event") as event, \
             patch("traceback.print_exc"), patch("wardrobe.preview") as render, \
             patch("character.export_character", return_value={"bp_room_occupied": "{}"}) as export:
            wardrobe.worker(Path("source.json"), Path(folder), 1, None, 0, live)
        self.assertTrue(live.failed)
        self.assertFalse(event.call_args.kwargs["live"])
        render.assert_called_once_with(export.return_value, Path(folder)/"preview.png", 2, 67., zoom=2, pan=[0, 0],
                                       frame=None, aspect="16:9")

    def test_detail_mesh_follows_joint_bindings_instead_of_screen_side(self):
        from types import SimpleNamespace as NS
        from bp_wardrobe.wardrobe_turn import hand_regions
        bones = {}
        for name, joint in (("a", "R_Ring1_J"), ("b", "Spine_J"), ("c", "L_Hand_J")):
            bones[name] = NS(constraints=[NS(type="CHILD_OF", target=NS(constraints=[]), subtarget=joint)])
        rig = NS(pose=NS(bones=bones))
        obj = NS(modifiers=[NS(type="ARMATURE", object=rig)],
                 vertex_groups=[NS(name=k, index=i) for i, k in enumerate(bones)],
                 data=NS(vertices=[NS(index=i, groups=[NS(group=i, weight=1)]) for i in range(3)]))
        regions = hand_regions(obj)
        self.assertEqual(regions.tolist(), [2, 0, 1])

    def test_resources(self):
        labels = json.loads((ROOT/"studio-text.json").read_text())
        layout = (ROOT/"ui/wardrobe.xaml").read_text()
        root = ElementTree.fromstring(layout)
        icons = {p.get("{http://schemas.microsoft.com/winfx/2006/xaml}Name")
                 for p in root.iter("{http://schemas.microsoft.com/winfx/2006/xaml/presentation}Path")
                 if p.get("Data")}
        self.assertTrue({"PlayIcon", "PauseIcon"} <= icons)
        script = (ROOT/"ui/wardrobe.ps1").read_text(encoding="utf-8-sig")
        keys = set(re.findall(r"DynamicResource T\.(\w+)", layout))
        keys.update(re.findall(r"\bTr '([^']+)'", script))
        self.assertFalse(keys - labels.keys())
        files = set((ROOT/"release-files.txt").read_text().splitlines())
        self.assertTrue({"ui/wardrobe.xaml", "ui/wardrobe.ps1", "wardrobe.py", "bp_fitting/wardrobe_fit.py",
                         "bp_wardrobe/wardrobe_turn.py", "bp_wardrobe/wardrobe_pose.py", "ui/WardrobeTurn.cs"} <= files)


class WardrobeMetadataTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pack = self.root / "独立安装" / "data" / "pack"
        self.save = self.pack.parent / "state" / "test.json"
        self.paks = self.root / "game" / "Content" / "Paks"
        self.row = dict(equipable_gender=3, costume_parts_name="skirt", name=7, id=21,
                        icon_name="UI_Icon_21", protector_category=4)
        self.write(ITEM_TABLE, [None, {}, dict(self.row, equipable_gender=2), self.row])
        self.write("zh_texts.json", [{"name": "costume_text", "texts": [{"id": "7", "text": "短裙"}]}])

    def write(self, name, rows):
        path = self.pack / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows), encoding="utf-8-sig")

    def test_pack_beside_save_and_manual_root(self):
        with patch.dict("os.environ", {"BP_WARDROBE_PACK": str(self.root / "gone")}):
            rows, folder = local_items(self.paks, 1, 0, self.save)
        self.assertEqual(folder, str(self.pack))
        self.assertEqual(rows, [("skirt", "短裙", "", 0, 0, [])])
        for path in (self.pack, self.pack.parent, self.pack.parent.parent):
            self.assertEqual(local_items(self.paks, 1, 0, explicit=path), (rows, folder))
        self.assertEqual(local_items(self.paks, 1, 0, self.save, self.paks), ([], ""))
        with patch.dict("os.environ", {"BP_WARDROBE_PACK": folder}):
            self.assertEqual(local_items(self.paks, 1, 0), (rows, folder))

    def test_text_and_icon_fallbacks_are_independent(self):
        self.write("ja_texts.json", [{"name": "costume_text", "texts": 1},
                                     {"name": "costume_text", "texts": [{"id": 8, "text": "別"}]}])
        icon = self.pack / "item_icons/UI/Icon/Costume/Lower/UI_Icon_21.png"
        icon.parent.mkdir(parents=True)
        icon.touch()
        for index in (None, {"3:21": "lost.png"}, []):
            if index is not None:
                self.write("item_icons/index.json", index)
            self.assertEqual(read_items(self.pack, 1, 1)[0][1:3], ("短裙", str(icon.resolve())))
        (self.pack / "zh_texts.json").unlink()
        self.assertEqual(read_items(self.pack, 1, 0)[0][1:3], ("", str(icon.resolve())))
        icon.unlink()
        (self.pack / "outside.png").touch()
        self.write("item_icons/index.json", {"3:21": r"..\outside.png"})
        self.assertEqual(read_items(self.pack, 1, 0)[0][2], "")
        self.assertEqual(local_items(self.paks, 1, 0, explicit=self.pack), ([], ""))

    def test_socks_display_garment_without_equipping_it(self):
        for language, badge in enumerate(("袜子", "靴下", "Socks")):
            items, attached = wardrobe_items(
                {"skirt": "CP_CH_Skirt", "dress": "CP_CH_Dress"},
                {"skirt": "lower", "dress": "upper"},
                [("SKIRT", "短裙", "skirt.png", 0, 0, ["Shoes"])],
                "F100", {"skirt", "dress"}, {}, language)
            self.assertCountEqual(attached, ["skirt", "dress"])
            socks = [r for r in items if r["slot"].startswith("sock")]
            self.assertCountEqual([(r["key"], r["slot"]) for r in socks],
                                  [(key, slot) for key in ("skirt", "dress") for slot in ("sockL", "sockR")])
            self.assertTrue(all(r["badge"] == "RoomSuitSock" and not r["occupies"]
                                for r in socks if r["key"] == "dress"))
            for row in (r for r in socks if r["key"] == "skirt"):
                self.assertEqual((row["key"], row["sourceName"], row["name"], row["icon"], row["occupies"]),
                                 ("skirt", "短裙", badge + " · 短裙", "skirt.png", []))

    def test_alias_uses_same_variant_and_preserves_real_ids(self):
        items, _ = wardrobe_items(
            {"a": "winter", "b": "winter", "udp_c": "pants", "udu_c": "top", "none": "missing"},
            {"a": "lower", "b": "lower", "udp_c": "underwear", "udu_c": "underwear_upper", "none": "hat"},
            [("a", "染色", "red.png", 2, 5, []), ("b", "", "", 2, 5, []),
             ("a", "冬装", "winter.png", 0, 0, []), ("udw_c", "内搭", "set.png", 0, 0, [])],
            "F100", set(), {}, 0)
        rows = {(i["key"], i["color"], i["material"]): (i["name"], i["icon"]) for i in items}
        self.assertEqual(rows["b", 0, 0], ("冬装", "winter.png"))
        self.assertEqual(rows["b", 2, 5], ("染色", "red.png"))
        self.assertNotIn(("udu_c", 0, 0), rows)
        self.assertEqual(rows["udp_c", 0, 0], ("内搭", "set.png"))
        self.assertEqual(rows["none", 0, 0], ("帽子 001", ""))


class WardrobeMeshTest(unittest.TestCase):
    def test_exact_packages_and_alternative_meshes(self):
        from wardrobe import listed_packages, missing_meshes
        lines = [b"Loading package: /Game/Lower/SK_CH_missing.uasset Ver: 522",
                 b"/Game/Elsewhere/SK_CH_missing.uasset\r\n",
                 b"\\Game\\Lower\\SK_CH_other.uasset", b"0 100 400 SkeletalMesh SK_CH_wrong"]
        inventory = {"sk_ch_": listed_packages(lines, "sk_ch_"), "sm_ch_": set()}
        self.assertEqual(inventory["sk_ch_"], {"/game/elsewhere/sk_ch_missing", "/game/lower/sk_ch_other"})
        missing = "/Game/Lower/SK_CH_missing"
        other = "/Game/Lower/SK_CH_other.SK_CH_shared"
        definitions = {"CP_absent": (missing,), "CP_choice": (missing, None, other),
                       "CP_alias": (other,), "CP_accessory": ("/Game/SM_CH_missing",),
                       "CP_mod": ("/Game/MOD/SK_custom",), "CP_hidden": (None,)}
        self.assertEqual(missing_meshes(definitions, inventory), {"CP_absent": [missing.lower()]})
        self.assertEqual(missing_meshes(definitions, {}), {})

    def test_inventory_failure_does_not_hide_or_cache(self):
        from wardrobe import unavailable_parts
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            with patch("bp_wardrobe.catalogue.scan_meshes", side_effect=[None, {"cp": ["/game/sk_ch_x"]}]) as scan:
                def check():
                    return unavailable_parts(__file__, root, root, {}, {"key": "CP"})
                self.assertEqual(check(), {})
                self.assertEqual(check(), {"key": "CP"})
                self.assertEqual(check(), {"key": "CP"})
                self.assertEqual(scan.call_count, 2)
                with patch.dict("bp_assets.paths.MODS.owners", {"game/sk_ch_x": "replacement.pak"}):
                    self.assertEqual(check(), {})
                (root / "game").mkdir()
                (root / "game/sk_ch_x.gltf").touch()
                self.assertEqual(check(), {})

    def test_same_key_different_body_uses_its_own_model(self):
        from wardrobe import unavailable_parts
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            with patch("bp_wardrobe.catalogue.scan_meshes", return_value={"cp_f": ["/game/sk_ch_absent"]}):
                for cp in ("CP_F", "CP_M"):
                    unavailable = unavailable_parts(__file__, root, root, {}, {"pants": cp})
                    self.assertEqual(bool(unavailable), cp == "CP_F")
