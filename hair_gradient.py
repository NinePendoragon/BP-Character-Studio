"""Project bind-pose hair height into the material's primary UV atlas."""
import numpy as np


def height_ramp(mesh_name, material, width, height, center, spread, curve, offset=0, *, transform=None):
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
            position = array(doc, binary, attrs["POSITION"])
            if transform is not None:
                # Extension meshes are local to Head_J. Match the shader's mounted bind positions.
                from accessory_fit import B
                mounted = B.T @ transform @ B
                position = position @ mounted[:3, :3].T + mounted[:3, 3]
            elevation = position[:, 1] * 100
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
                if curve.ndim == 1:
                    patch[inside] = np.interp(t[inside] * len(curve) - 0.5, np.arange(len(curve)), curve)
                else:
                    # Pattern masks wrap around the head. Sample the angle after
                    # interpolating position to avoid a discontinuity inside triangles.
                    pa, pb, pc = position[tri][:, [0, 2]]
                    plane = pa + u[inside, None]*(pb-pa) + v[inside, None]*(pc-pa)
                    angle = .5 - np.arctan2(plane[:, 0], plane[:, 1]) / (2*np.pi)
                    h, w = curve.shape
                    sx = angle*w - .5
                    sy = np.clip(t[inside]*h - .5, 0, h-1)
                    ix, iy = np.floor(sx).astype(int), np.floor(sy).astype(int)
                    fx, fy = sx-ix, sy-iy
                    j = np.minimum(iy+1, h-1)
                    patch[inside] = ((1-fy)*((1-fx)*curve[iy, ix%w]+fx*curve[iy, (ix+1)%w])
                                     + fy*((1-fx)*curve[j, ix%w]+fx*curve[j, (ix+1)%w]))
    return ramp
