"""Project bind-pose hair height into the material's primary UV atlas."""
import numpy as np


def height_ramp(mesh_name, material, width, height, center, spread, curve, offset=0):
    from face_surface import load, array
    doc, binary = load(mesh_name)
    ramp = np.zeros((height, width), dtype=np.float32)
    for mesh in doc["meshes"]:
        for prim in mesh["primitives"]:
            if doc["materials"][prim["material"]]["name"] != material:
                continue
            attrs = prim["attributes"]
            uv = array(doc, binary, attrs["TEXCOORD_0"]).astype(float)
            uv[:, 1] = 1 - uv[:, 1]
            uv *= (width, height)
            elevation = array(doc, binary, attrs["POSITION"])[:, 1] * 100
            for tri in array(doc, binary, prim["indices"]).reshape(-1, 3):
                a, b, c = uv[tri]
                low = np.maximum(0, np.ceil(np.min(uv[tri], axis=0)-0.5).astype(int))
                high = np.minimum((width,height), np.floor(np.max(uv[tri], axis=0)-0.5).astype(int)+1)
                x, y = low
                X, Y = high
                if X <= x or Y <= y:
                    continue
                ab, ac = b-a, c-a
                det = ab[0]*ac[1]-ab[1]*ac[0]
                if abs(det) < 1e-8:
                    continue
                yy, xx = np.ogrid[y:Y,x:X]
                dx, dy = xx+0.5-a[0], yy+0.5-a[1]
                u = (dx*ac[1]-dy*ac[0])/det
                v = (ab[0]*dy-ab[1]*dx)/det
                inside = (u >= 0) & (v >= 0) & (u+v <= 1)
                ha,hb,hc = elevation[tri]
                z = ha + u*(hb-ha) + v*(hc-ha)
                t = np.clip(0.5 + (center+offset-z)/max(spread,0.01), 0, 1)
                patch = ramp[y:Y,x:X]
                patch[inside] = np.interp(t[inside], np.linspace(0,1,len(curve)),curve)
    return ramp
