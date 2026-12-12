"""Persistent cache for retargeted humanoid actions and complete motion FBXs."""
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np


def signature(*values):
    return sha256(json.dumps(values, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def batch_signature(context, clips):
    # Hash only the numeric samples used by emotes.sample, including their times.
    # Equipment-only and facial curves never enter this body-motion recipe.
    digest = sha256()
    for name, clip in sorted(clips.items()):
        digest.update(bytes.fromhex(signature(name, clip["source"], clip["start"], clip["end"])))
        for bone, props in sorted(clip["tracks"].items()):
            for prop, curves in sorted(props.items()):
                for axis, curve in sorted(curves.items()):
                    samples = np.ascontiguousarray(curve, dtype="<f8")
                    digest.update(bytes.fromhex(signature(bone, prop, axis, samples.shape)))
                    digest.update(memoryview(samples).cast("B"))
    return signature(context, digest.hexdigest())


def transfer(src, dst, key):
    digest = sha256(key.encode("ascii"))
    while data := src.read(1024 * 1024):
        digest.update(data)
        dst.write(data)
    return digest.digest()


def restore(entry, destination):
    """Never leave a partial or unverified file at the requested destination."""
    temp = None
    try:
        with entry.open("rb") as src, NamedTemporaryFile(dir=destination.parent, delete=False) as dst:
            temp = Path(dst.name)
            expected = src.read(32)
            if transfer(src, dst, entry.name) != expected:
                print(f"动作缓存校验失败，将重建 {entry.name}", flush=True)
                return False
        os.replace(temp, destination)
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        print(f"无法读取动作缓存，将重新生成：{exc}", flush=True)
        return False
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def store(entry, source):
    temp = None
    try:
        entry.parent.mkdir(parents=True, exist_ok=True)
        with source.open("rb") as src, NamedTemporaryFile(dir=entry.parent, delete=False) as dst:
            temp = Path(dst.name)
            dst.write(bytes(32))
            digest = transfer(src, dst, entry.name)
            dst.seek(0)
            dst.write(digest)
        os.replace(temp, entry)
    except OSError as exc:
        print(f"无法保存动作缓存，本次导出继续：{exc}", flush=True)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
