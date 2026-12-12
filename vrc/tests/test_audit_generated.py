import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from vrc.audit_generated import audit, hand_reference


class UnityAuditTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.put("TryOn.unity", "m_SourcePrefab: {fileID: 100100000, guid: " + "a"*32 + ", type: 3}")
        self.put("Avatar.fbx.meta", "")
        self.put("BP Character 1.prefab", "", "b")

    def put(self, name, data, key=None):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(data, encoding="utf-8")
        if key:
            Path(str(path) + ".meta").write_text("guid: " + key*32 + "\n", encoding="utf-8")
        return path

    def test_retry_follows_saved_prefab_and_detects_bad_active_ink(self):
        self.put("BP Character 1 1.prefab", "propertyPath: m_Materials.Array.data[0]\n  value: \n"
                 "  objectReference: {fileID: 2100000, guid: " + "c"*32 + ", type: 2}", "a")
        self.put("Outline.json", json.dumps({"materials": [{"slot": "BP_Ink_0", "color": [.1, .2, .3]}]}))
        self.put("BP_Ink_0.mat", "- _Ink: {r: 0.1, g: 0.2, b: 0.3, a: 1}", "d")
        self.put("BP_Ink_0 1.mat", "- _Ink: {r: 0.1, g: 0.2, b: 0, a: 1}", "c")
        result = audit(self.root)
        self.assertEqual(result["prefab"], "BP Character 1 1.prefab")
        entry, = result["materials"]["Outline"]["entries"]
        self.assertEqual(entry["materialFiles"], ["BP_Ink_0 1.mat"])
        self.assertTrue(entry["assignedInPrefab"])
        self.assertFalse(entry["parametersMatch"])

    def test_active_material_must_match_source_coverage(self):
        self.put("BP Character 1.prefab", "propertyPath: m_Materials.Array.data[0]\n  value: \n"
                 "  objectReference: {fileID: 2100000, guid: " + "c"*32 + ", type: 2}", "a")
        self.put("Hair.json", json.dumps({"materials": [{"slot": "BP_Hair_0", "atlasOpaque": True}]}))
        for flag in (0, 1):
            self.put("BP_Hair_0.mat", f"- _AtlasOpaque: {flag}\n", "c")
            entry, = audit(self.root)["materials"]["Hair"]["entries"]
            self.assertEqual(entry["atlasOpacityMatches"], bool(flag))

    def test_unreferenced_menu_clip_and_exit_condition_do_not_count(self):
        self.put("BP Character 1 1.prefab", "  expressionsMenu: {fileID: 11400000, guid: " + "d"*32 + "}\n"
                 "    animatorController: {fileID: 9100000, guid: " + "e"*32 + "}\n"
                 "    animatorController: {fileID: 9100000, guid: " + "f"*32 + "}\n", "a")
        self.put("Editor/Commands.json", json.dumps({"commands": [{"id": 7, "group": "坐姿", "main": "Sit"}],
                                                    "clips": [{"name": "Sit", "events": [{}]}]}))
        self.put("root.asset", "subMenu: {fileID: 11400000, guid: " + "d"*32 + "}", "d")
        self.put("unused.asset", "parameter:\n      name: BPCommand\n    value: 7\n", "9")
        self.put("BP Mouth FX.controller", "--- !u!1102 &1\n  m_Name: eye-Sit\n"
                 "--- !u!74 &2\n  m_Name: mouth-Sit\n", "e")
        self.put("BP Mouth Action.controller", "m_ConditionMode: 7\n    m_ConditionEvent: BPCommand\n"
                 "    m_EventTreshold: 7\n", "f")
        self.put("GroundPoseCheck.json", json.dumps({"clips": [{"name": "Sit", "samples": 4, "afterMm": -1}]}))
        result = audit(self.root)["commands"]
        self.assertEqual(result["missingMenuCommands"], [7])
        self.assertEqual(result["missingActionConditions"], [7])
        self.assertEqual(result["missingFacialStates"], ["brow-Sit", "mouth-Sit"])
        self.assertEqual(result["missingOrFailedGroundClips"], ["Sit"])

    def test_measure_reference_in_parent_space_and_flag_zero_palm_series(self):
        skeleton = ""
        for side in ("Left", "Right"):
            for digit in ("Thumb", "Index", "Middle", "Ring", "Little"):
                for segment in ("Intermediate", "Distal"):
                    skeleton += (f"    - name: {side}{digit}{segment}\n      parentName: previous\n"
                                 "      position: {x: -0.02, y: 0, z: 0}\n"
                                 "      rotation: {x: 0, y: 0, z: 0.70710678, w: 0.70710678}\n")
        take = {"state": "stand_clap_loop", "clip": "clap", "palmVertexGapMm": [0, 0, 0],
                "referenceFingerBendDegrees": [90]*10, "maxFingerBendErrorDegrees": [0]*9 + [30]}
        hands = hand_reference(skeleton, [take], [take])
        self.assertLess(hands["firstClapMaxDifferenceDegrees"], .001)
        self.assertEqual(hands["invalidPalmSamples"], ["clap"])
        self.assertEqual(hands["fingerWarnings"], [{"clip": "clap", "finger": "RightLittle", "degrees": 30}])
