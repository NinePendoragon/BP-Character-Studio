"""Keep idle selection and the installable Blender ZIP in sync with Studio."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from bp_actions.commands import facial_anchor, select_commands
from bp_actions.stance import idle_sources, standing_order
from tools.package_pose_addon import build, ROOT, OUTPUT


class PoseStudioTests(unittest.TestCase):
    def test_native_idle_and_legacy_fallback(self):
        for family, base in (("F", "F"), ("M", "C")):
            order = standing_order(family)
            self.assertEqual(order[:4], idle_sources(family))
            self.assertEqual(order[0], f"AS_{base}000_FFF_LOC_Wait00_N")
            self.assertEqual(len(order), len(set(order)))
            self.assertTrue(all(a.endswith(("_N", "_Wait", "_WaitServant")) for a in order))
            legacy = {"AS_C000_FFF_EMO_BackpackDance", "AS_C000_FFF_EMO_Wait",
                      "AS_F000_FFF_EMO_Wait", "AS_C000_FFF_EMO_WaitStart"}
            self.assertEqual(next(n for n in order if n in legacy), f"AS_{base}000_FFF_EMO_Wait")
            self.assertFalse(set(order) & {"AS_C000_FFF_EMO_BackpackDance", "AS_C000_FFF_LOC_LandingToWait_N"})

    def test_installer_is_current_and_portable(self):
        files = set((ROOT / "release-files.txt").read_text().splitlines())
        self.assertTrue({"bp_actions/stance.py", "bp_actions/commands.py", OUTPUT.relative_to(ROOT).as_posix()} <= files)
        with TemporaryDirectory() as temp:
            rebuilt = Path(temp) / "pose.zip"
            build(rebuilt)
            with ZipFile(OUTPUT) as actual, ZipFile(rebuilt) as expected:
                self.assertEqual(actual.namelist(), expected.namelist())
                for path in actual.namelist():
                    self.assertTrue(path.startswith("bp_pose_studio/"))
                    self.assertEqual(actual.read(path), expected.read(path))
                labels = json.loads(actual.read("bp_pose_studio/labels.json"))
                self.assertIn("伸懒腰", labels["AS_C000_FFF_EMO_Stretch"])
                for path in actual.namelist():
                    if path.endswith(".py"):
                        compile(actual.read(path), path, "exec")

    def test_face_tracks_leave_body_anchors_alone(self):
        for name in ("Head_J", "Head_J.001", "Head_J__offset.001", "Root_J", "Rot_J", "Neck_J"):
            self.assertTrue(facial_anchor(name))
        for name in ("nose_root", "mouth_up1", "L_eyelid_up2", "L_eyeblow_root"):
            self.assertFalse(facial_anchor(name))

    def test_addon_catalog_matches_vrc(self):
        with ZipFile(OUTPUT) as archive:
            base, extra = json.loads(archive.read("bp_pose_studio/catalog.json"))
        available = {t["name"].replace("AS_F000_", "AS_C000_").replace("SitKakaEnd", "SitKakaeEnd")
                     for t in base["clips"] + extra["clips"]}
        for gender in (0, 1):
            catalog, skipped = select_commands(base, available, gender, extra)
            self.assertFalse(skipped)
            by_id = {c["id"]: c for c in catalog["commands"]}
            self.assertEqual(len(by_id), 179)
            self.assertEqual(len({t["name"] for t in catalog["clips"]}), 346)
            self.assertEqual(by_id[65]["label"], "伸懒腰")
            self.assertEqual(by_id[65]["section"], "日常")
            empty, skipped = select_commands(base, [], gender, extra, allow_empty=True)
            self.assertFalse(empty["commands"])
            self.assertTrue(skipped)
