import io
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from vrc import motion_cache as cache
from vrc import studio_export as studio


def recipe():
    return {"fps": 24, "clips": {"dance": {"source": "dance", "start": 1, "end": 8,
            "tracks": {"Wrist": {"location": {"0": [[1., 0.], [8., 1.]]}}}}}}


class MotionCacheTests(unittest.TestCase):
    def test_key_changes_for_curve_time_value_duration_source_and_rig(self):
        clips = recipe()["clips"]
        key = cache.batch_signature("rig", clips)
        self.assertNotEqual(key, cache.batch_signature("other-bind", clips))
        for field in ("source", "start", "end", "time", "value"):
            changed = deepcopy(clips)
            take = changed["dance"]
            if field in ("time", "value"):
                take["tracks"]["Wrist"]["location"]["0"][1][field == "value"] += .5
            else:
                take[field] = "other" if field == "source" else -1
            self.assertNotEqual(key, cache.batch_signature("rig", changed))
        track = clips["dance"]["tracks"]["Wrist"]["location"]
        track["0"] = np.array(track["0"], dtype=np.float32)
        self.assertEqual(key, cache.batch_signature("rig", clips))

    def test_wardrobe_changes_only_invalidate_full_skeleton(self):
        class Matrix(np.ndarray):
            def inverted(self):
                return np.linalg.inv(self).view(Matrix)
        def bone(name, parent=None):
            return SimpleNamespace(name=name, parent=parent, length=1., use_connect=False,
                matrix_local=np.eye(4).view(Matrix), use_deform=True, inherit_scale="FULL",
                use_inherit_rotation=True, use_local_location=True)
        class Bones(dict):
            def __iter__(self):
                return iter(self.values())
        wrist = bone("Wrist")
        bones = Bones(Wrist=wrist)
        data = SimpleNamespace(bones=bones, name="Rig")
        rig = SimpleNamespace(data=data, name="BP Skeleton", matrix_world=np.eye(4),
                              pose=SimpleNamespace(bones={}))
        def keys():
            rig.pose.bones = {b.name: SimpleNamespace(matrix_basis=np.eye(4)) for b in bones}
            return studio.motion_context(rig, rig, {}, {"Wrist": np.eye(4).tolist()}, scene)
        scene = SimpleNamespace(render=SimpleNamespace(fps=24, fps_base=1))
        with patch.dict(sys.modules, bpy=SimpleNamespace(app=SimpleNamespace(build_hash=b"id", version=(4,4,1)))):
            body, complete = keys()
            bones["Skirt"] = bone("Skirt", wrist)
            new_body, new_complete = keys()
            self.assertEqual(body, new_body)
            self.assertNotEqual(complete, new_complete)
            wrist.matrix_local[0,3] = .02
            self.assertNotEqual(body, keys()[0])
            scene.render.fps = 30
            self.assertNotEqual(new_body, keys()[0])

    def test_atomic_publication_integrity_and_retry(self):
        with TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            root = Path(tmp)
            entry = root / "cache" / "key"
            sources = [root / str(i) for i in range(2)]
            for i, src in enumerate(sources):
                src.write_bytes(bytes([i])*1200000)
            target = root / "result"
            with ThreadPoolExecutor() as pool:
                list(pool.map(lambda src: cache.store(entry, src), sources))
            self.assertTrue(cache.restore(entry, target))
            actual = target.read_bytes()
            self.assertIn(actual, [p.read_bytes() for p in sources])
            damaged = bytearray(entry.read_bytes())
            damaged[-3] ^= 1
            entry.write_bytes(damaged)
            self.assertFalse(cache.restore(entry, target))
            self.assertEqual(target.read_bytes(), actual)
            cache.store(entry, sources[1])
            self.assertTrue(cache.restore(entry, target))

    def test_export_entry_reuses_files_and_rebakes_wardrobe_rig(self):
        rig, fake_bpy = Mock(), Mock()
        strip = SimpleNamespace(action=Mock())
        rig.animation_data.nla_tracks = [SimpleNamespace(strips=[strip])]
        rig.pose.bones = []
        sdk = Mock()
        def fbx(filepath, **options):
            Path(filepath).write_bytes(b"FBX-"+rig.name.encode())
            return {"FINISHED"}
        def library(filepath, *args, **kwargs):
            Path(filepath).write_bytes(b"body curves")
        fake_bpy.ops.export_scene.fbx.side_effect = fbx
        fake_bpy.data.libraries.write.side_effect = library
        mocks = {"bpy":fake_bpy, "vrc.emotes":sdk, "mathutils":Mock()}
        with TemporaryDirectory() as tmp, patch.dict(sys.modules, mocks), redirect_stdout(io.StringIO()):
            root = Path(tmp)
            output = root/"Motion01.bytes"
            def export(bind, rig_name):
                rig.name = rig_name
                return studio.export_motion_batch(None, rig, {}, root/"stage", root/"cache",
                                                  output, "batch", recipe(), bind, rig_name)
            def load(path, expected, rig, frame):
                self.assertEqual(path.read_bytes(), b"body curves")
                self.assertEqual(expected, {"dance"})
                return True
            with patch.object(studio, "load_motion_actions", side_effect=load) as loader:
                self.assertEqual(export("body", "dress"), "new")
                self.assertEqual(export("body", "dress"), "fbx")
                self.assertEqual(output.read_bytes(), b"FBX-dress")
                self.assertEqual(export("body", "coat"), "curves")
                self.assertEqual(output.read_bytes(), b"FBX-coat")
                self.assertEqual(export("other-bind", "coat"), "new")
                self.assertEqual(loader.call_count, 1)
                self.assertEqual(sdk.install.call_count, 2)
                self.assertEqual(fake_bpy.ops.export_scene.fbx.call_count, 3)
