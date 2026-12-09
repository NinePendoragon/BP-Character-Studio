"""Identify inner triangles backed by a nearby, similarly oriented lower surface."""
import numpy as np


def _clip_polygon(poly, values):
    """Clip a convex polygon against an affine half-plane (positive is inside)."""
    inside = values >= 0
    if inside.all():
        return poly
    if not inside.any():
        return np.empty((0, 2))
    result = []
    for i, point in enumerate(poly):
        if inside[i-1] != inside[i]:
            t = values[i-1] / (values[i-1] - values[i])
            result.append(poly[i-1] + t*(point - poly[i-1]))
        if inside[i]:
            result.append(point)
    return np.array(result)


def _fully_covered(conditions):
    """Subtract each outer footprint in barycentric space; keep uncovered slivers."""
    remaining = [np.array([[0., 0.], [1., 0.], [0., 1.]])]
    for condition in conditions:
        if (condition.max(axis=1) < 0).any():
            continue
        if (condition.min(axis=1) >= 0).all():
            return True
        offsets = condition[:, 0]
        gradients = condition[:, 1:] - offsets[:, None]
        next_remaining = []
        for poly in remaining:
            for start, gradient in zip(offsets, gradients):
                values = poly @ gradient + start
                if values.min() >= 0:
                    continue
                outside = _clip_polygon(poly, -values)
                if len(outside) >= 3:
                    # Twice the area relative to one unit barycentric triangle.
                    area = abs(outside[:, 0] @ np.roll(outside[:, 1], -1)
                               - outside[:, 1] @ np.roll(outside[:, 0], -1))
                    if area > 1e-10:
                        next_remaining.append(outside)
                poly = _clip_polygon(poly, values)
                if len(poly) < 3:
                    break
        remaining = next_remaining
        if not remaining:
            return True
    return False


def covered_faces(inner, outer, tolerance=0.003, *, clearance=0.00002, min_cosine=0.93):
    inner = np.asarray(inner, dtype=float).reshape(-1, 3, 3)
    outer = np.asarray(outer, dtype=float).reshape(-1, 3, 3)
    covered = np.zeros(len(inner), dtype=bool)
    if not len(inner) or not len(outer):
        return covered
    low, high = outer.min(axis=1), outer.max(axis=1)
    a, b, c = outer.transpose(1, 0, 2)
    ab, ac = b-a, c-a
    normal = np.cross(ab, ac)
    length = np.linalg.norm(normal, axis=1)
    normal /= np.maximum(length[:, None], 1e-15)
    # Vertices, edge midpoints and center must all project onto the other layer.
    for index, tri in enumerate(inner):
        n = np.cross(tri[1]-tri[0], tri[2]-tri[0])
        norm = np.linalg.norm(n)
        if norm < 1e-12:
            continue
        n /= norm
        candidates = ((high >= tri.min(0)-tolerance).all(1)
                      & (low <= tri.max(0)+tolerance).all(1)
                      & (np.einsum("ij,j->i", normal, n) > min_cosine) & (length > 1e-10))
        if not candidates.any():
            continue
        origin, u, v = a[candidates], ab[candidates], ac[candidates]
        cross = normal[candidates]
        area = length[candidates]
        points = np.vstack((tri, (tri + np.roll(tri, 1, axis=0))/2, tri.mean(0)))
        rel = points[:, None, :] - origin
        plane = (rel*cross).sum(2)
        x = (np.cross(rel, v)*cross).sum(2)/area
        y = (np.cross(u, rel)*cross).sum(2)/area
        hit = ((plane >= -tolerance) & (plane <= clearance)
               & (x >= -1e-4) & (y >= -1e-4) & (x+y <= 1.0001))
        if hit.any(1).all():
            u, v, depth = x[:3].T, y[:3].T, plane[:3].T
            constraints = np.stack((u+1e-4, v+1e-4, 1.0001-u-v,
                                    tolerance+depth, clearance-depth), axis=1)
            covered[index] = _fully_covered(constraints)
    return covered


def tuck_crossings(points, normals, outer, reach=0.004, clearance=0.0005):
    """Ease near-surface inner vertices below facing triangles in the bind pose."""
    points = np.asarray(points, dtype=float)
    result = points.copy()
    triangles = np.asarray(outer, dtype=float).reshape(-1, 3, 3)
    if not len(triangles):
        return result
    a, b, c = triangles.transpose(1, 0, 2)
    ab, ac = b-a, c-a
    cross = np.cross(ab, ac)
    length = np.linalg.norm(cross, axis=1)
    directions = cross / np.maximum(length[:, None], 1e-15)
    lo, hi = triangles.min(1)-reach, triangles.max(1)+reach
    for i, (p, n) in enumerate(zip(points, normals)):
        mask = ((lo <= p).all(1) & (hi >= p).all(1)
                & (directions @ n > 0.85) & (length > 1e-10))
        if not mask.any():
            continue
        rel, face_n = p-a[mask], directions[mask]
        signed = (rel*face_n).sum(1)
        u = (np.cross(rel, ac[mask])*face_n).sum(1)/length[mask]
        v = (np.cross(ab[mask], rel)*face_n).sum(1)/length[mask]
        inside = (u >= -1e-5) & (v >= -1e-5) & (u+v <= 1.00001) & (abs(signed) < reach)
        if not inside.any():
            continue
        nearest = np.argmin(np.where(inside, abs(signed), np.inf))
        gap = signed[nearest]
        if gap > -clearance:
            fade = np.clip(2*(1-max(gap,0)/reach),0,1)
            result[i] -= face_n[nearest] * (gap+clearance) * fade
    return result


def limit_displacement(points, targets, faces):
    """Back off a proposed tuck around faces that fold, flatten, or sharply tilt."""
    source = np.asarray(points, dtype=float)
    delta = np.asarray(targets, dtype=float) - source
    if not len(faces) or not delta.any():
        return np.asarray(targets)
    faces = np.asarray(faces, dtype=int)
    def normals(v):
        a, b, c = v[faces].transpose(1, 0, 2)
        return np.cross(b-a, c-a)
    original = normals(source)
    area = np.linalg.norm(original, axis=1)
    scale = np.ones(len(source))
    valid = area > 1e-12
    for _ in range(24):
        fitted = source + scale[:, None]*delta
        changed = normals(fitted)
        size = np.linalg.norm(changed, axis=1)
        cosine = np.einsum("ij,ij->i", original, changed) / np.maximum(area*size, 1e-30)
        bad = valid & ((cosine < np.cos(np.pi / 6)) | (size < area/2) | (size > 2*area))
        if not bad.any():
            return fitted
        scale[np.unique(faces[bad])] *= 0.5
    # For very small triangles restoring the authored surface is safer.
    return source.copy()


def boot_enclosed_faces(inner, outer, allowance=.012):
    """Test horizontal rays around the stocking, including slight protrusions."""
    inner = np.asarray(inner, dtype=float).reshape(-1, 3, 3)
    outer = np.asarray(outer, dtype=float).reshape(-1, 3, 3)
    if not len(inner) or not len(outer):
        return np.zeros(len(inner), dtype=bool)
    # A cuff encloses the leg from all sides. A shoe tongue or a knee
    # guard in front of an exposed stocking does not satisfy this test.
    samples = np.concatenate((inner, inner.mean(axis=1, keepdims=True)), axis=1)
    points, inverse = np.unique(samples.reshape(-1, 3), axis=0, return_inverse=True)
    enclosed = np.ones(len(points), dtype=bool)
    for angle in np.arange(8) * np.pi / 4:
        ray = np.array([np.cos(angle), np.sin(angle), 0])
        lateral = np.array([-ray[1], ray[0], 0])
        u, z, depth = outer @ lateral, outer[:, :, 2], outer @ ray
        du, dz = u[:, 1:] - u[:, :1], z[:, 1:] - z[:, :1]
        det = du[:, 0]*dz[:, 1] - du[:, 1]*dz[:, 0]
        valid = abs(det) > 1e-12
        lo, hi = u.min(axis=1), u.max(axis=1)
        bottom, top = z.min(axis=1), z.max(axis=1)
        for i in np.flatnonzero(enclosed):
            p = points[i]
            x = p @ lateral
            hit = valid & (lo <= x) & (x <= hi) & (bottom <= p[2]) & (p[2] <= top)
            dx, dy = x-u[hit, 0], p[2]-z[hit, 0]
            a = (dx*dz[hit, 1]-dy*du[hit, 1])/det[hit]
            b = (dy*du[hit, 0]-dx*dz[hit, 0])/det[hit]
            d = depth[hit]
            gap = d[:, 0] + a*(d[:, 1]-d[:, 0]) + b*(d[:, 2]-d[:, 0]) - p@ray
            enclosed[i] = np.any((a >= -1e-6) & (b >= -1e-6) & (a+b <= 1.000001)
                                 & (gap >= -allowance) & (gap <= .16))
    return enclosed[inverse.reshape(len(inner), 4)].all(axis=1)
