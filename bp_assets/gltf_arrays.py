"""Read vertex and bind-matrix accessors from Studio glTF buffers."""
import numpy as np


def array(doc, binary, index):
    a = doc["accessors"][index]
    v = doc["bufferViews"][a["bufferView"]]
    dtype = {5126: "<f4", 5125: "<u4", 5123: "<u2", 5121: "u1"}[a["componentType"]]
    width = {"MAT4": 16, "SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[a["type"]]
    step = np.dtype(dtype).itemsize
    return np.ndarray((a["count"], width), dtype, buffer=binary,
                      offset=v.get("byteOffset", 0) + a.get("byteOffset", 0),
                      strides=(v.get("byteStride", width * step), step)).copy()


def brow_ink_uvs(glb):
    """Original DI coordinates of detached, inner-brow-driven skin in face vertex order."""
    import json
    import struct

    size = struct.unpack_from("<I", glb, 12)[0]
    doc = json.loads(glb[20:20+size])
    data = memoryview(glb)[28+size:]
    names = [doc["nodes"][i]["name"] for i in doc["skins"][0]["joints"]]
    inner = [i for i, name in enumerate(names) if name in ("L_eyeblow_inner", "R_eyeblow_inner")]
    allowed = inner + [i for i, name in enumerate(names) if name in ("Head_J", "Head_J__offset")]
    result = {}
    offset = 0
    for prim in doc["meshes"][0]["primitives"]:
        faces = array(doc, data, prim["indices"]).reshape(-1, 3)
        used = np.unique(faces)
        start = offset
        offset += len(used)
        attrs = prim["attributes"]
        material = doc["materials"][prim["material"]]["name"].lower()
        if "_skin_" not in material or not inner or "TEXCOORD_1" not in attrs:
            continue
        uv = array(doc, data, attrs["TEXCOORD_0"])
        width = array(doc, data, attrs["TEXCOORD_1"])[:, 0]
        candidate = width > 1e-4
        driven = np.zeros(len(uv), bool)
        for slot in ("0", "1"):
            if "JOINTS_" + slot not in attrs:
                continue
            joints = array(doc, data, attrs["JOINTS_" + slot])
            active = array(doc, data, attrs["WEIGHTS_" + slot]) > 0
            driven |= (active & np.isin(joints, inner)).any(axis=1)
            candidate &= (~active | np.isin(joints, allowed)).all(axis=1)
        candidate &= driven
        # Keep whole islands only, including coincident points at UV seams.
        groups = np.unique(array(doc, data, attrs["POSITION"]).round(6), axis=0, return_inverse=True)[1].ravel()
        while True:
            partial = candidate[faces].any(axis=1) & ~candidate[faces].all(axis=1)
            shared = np.isin(groups, groups[faces[partial].ravel()]) | np.isin(groups, groups[~candidate])
            if not (candidate & shared).any():
                break
            candidate[shared] = False
        for j in np.flatnonzero(candidate[used]):
            u, v = uv[used[j]]
            result[start + int(j)] = (float(u), 1.0 - float(v))
    return result
