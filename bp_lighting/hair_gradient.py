"""AvatarHair mask projection, shared by the Blender material and UV bake."""
from dataclasses import dataclass
import math

import numpy as np


@dataclass(frozen=True)
class HairGradient:
    height: float
    span: float
    height_offset: float = 0.0
    repeat: float = 4.0
    offset: float = 0.0

    @classmethod
    def from_material(cls, name, height, span):
        from bp_lighting.materials import material_scalar
        # Resolve the instance (including .001 bindings) before its parents.
        # M_CH_ToonHair defaults apply when an older cache lacks the parent.
        return cls(height, span,
                   material_scalar(name, "BundleHairGradationHeightOffset", 0.0),
                   material_scalar(name, "HairPatternRepeat", 4.0),
                   material_scalar(name, "HairPatternOffset", 0.0))

    @property
    def angle_scale(self):
        return -self.repeat / math.tau

    @property
    def angle_bias(self):
        return self.repeat * 0.5 + self.offset

    def sample(self, curve, z, plane=None):
        """Sample top-down red data. UE XY is glTF XZ, or Blender X,-Y."""
        t = 0.5 + (self.height + self.height_offset - z) / max(self.span, 0.01)
        if curve.ndim == 1:
            return np.interp(t * len(curve) - 0.5, np.arange(len(curve)), curve)
        # Interpolate position before atan2 so faces straddling the cut don't
        # sweep the whole pattern. Only the horizontal sampler repeats.
        u = np.arctan2(plane[:, 0], plane[:, 1]) * self.angle_scale + self.angle_bias
        h, w = curve.shape
        sx = u * w - 0.5
        sy = np.clip(t * h - 0.5, 0, h - 1)
        ix, iy = np.floor(sx).astype(int), np.floor(sy).astype(int)
        fx, fy = sx - ix, sy - iy
        j = np.minimum(iy + 1, h - 1)
        return ((1-fy)*((1-fx)*curve[iy, ix%w] + fx*curve[iy, (ix+1)%w])
                + fy*((1-fx)*curve[j, ix%w] + fx*curve[j, (ix+1)%w]))


def height_ramp(mesh_name, material, width, height, mapping, curve, *, transform=None):
    from bp_character.face_surface import load, array
    doc, binary = load(mesh_name)
    ramp = np.full((height, width), -1, dtype=np.float32)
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
                from bp_fitting.accessory_fit import B
                mounted = B.T @ transform @ B
                position = position @ mounted[:3, :3].T + mounted[:3, 3]
            elevation = position[:, 1] * 100
            triangles = array(doc, binary, prim["indices"]).reshape(-1, 3)
            corners = uv[triangles]
            lows = np.ceil(corners.min(axis=1) - 0.5).astype(int)
            highs = np.floor(corners.max(axis=1) - 0.5).astype(int) + 1
            for tri, (a, b, c), (x, y), (X, Y) in zip(triangles, corners, lows, highs):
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
                rows, cols = np.nonzero((u >= 0) & (v >= 0) & (u+v <= 1))
                if not rows.size:
                    continue
                u, v = u[rows, cols], v[rows, cols]
                ha, hb, hc = elevation[tri]
                z = ha + u*(hb-ha) + v*(hc-ha)
                plane = None
                if curve.ndim == 2:
                    pa, pb, pc = position[tri][:, [0, 2]]
                    plane = pa + u[:, None]*(pb-pa) + v[:, None]*(pc-pa)
                # Some styles have entire UV islands at negative U. Wrap
                # covered texels, never the individual triangle vertices.
                ramp[(y+rows) % height, (x+cols) % width] = mapping.sample(curve, z, plane)
    # Extend coverage one texel for bilinear filtering at UV island edges.
    # Zero is a valid root value and must never be filled from a neighbour.
    for axis in (0, 1):
        for step in (-1, 1):
            adjacent = np.roll(ramp, step, axis=axis)
            np.copyto(ramp, adjacent, where=ramp < 0)
    return np.maximum(ramp, 0, out=ramp)
