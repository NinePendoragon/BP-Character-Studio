"""Join waist rings and cut the skin and fabric along one shared edge."""
from . import HIP, _SEAM_EPS


def _boundary(positions, faces, low, high):
    """Open ring by position. UV islands often have duplicate indices."""
    from collections import Counter
    edges = Counter()
    points = {}
    for face in faces:
        keys = []
        for i in face:
            key = tuple(round(c, 5) for c in positions[i])
            keys.append(key)
            points[key] = i
        edges.update(tuple(sorted(pair)) for pair in zip(keys, keys[1:] + keys[:1]))
    return {p: points[p] for edge, count in edges.items() if count == 1
            for p in edge if low <= p[2] <= high}


def _join_rings(points, bottom, top):
    """Connect two waist rings of different resolutions, following their angular order."""
    import math
    def ordered(ids):
        return sorted(ids, key=lambda i: math.atan2(points[i].y, points[i].x))
    a, b = ordered(bottom), ordered(top)
    # Start at the shortest cross-edge so the wrap is also local.
    _, i, j = min(((points[v] - points[w]).length_squared, i, j)
                  for i, v in enumerate(a) for j, w in enumerate(b))
    a, b = a[i:] + a[:i+1], b[j:] + b[:j+1]
    i = j = 0
    while i+1 < len(a) or j+1 < len(b):
        if j+1 == len(b) or (i+1 < len(a) and
                (points[a[i+1]] - points[b[j]]).length_squared <= (points[b[j+1]] - points[a[i]]).length_squared):
            yield [a[i], a[i+1], b[j]]
            i += 1
        else:
            yield [a[i], b[j+1], b[j]]
            j += 1


def _waist(data, inner, world, top):
    """Extend the open waist to the abdominal seam, using the seam's actual weights."""
    seam = [(world[v], inner.data.vertices[v].normal,
             [(inner.vertex_groups[g.group].name, g.weight) for g in inner.data.vertices[v].groups])
            for v in top.values()]
    return _stitch_waist(data, seam)


def _stitch_waist(data, seam):
    if len(data.weights) != len(data.vertices) or len(data.normals) != len(data.vertices):
        return False
    lo = _boundary(data.vertices, data.faces, .97, 1.085)
    if len(lo) not in (30, 32) or len(seam) != 34:
        return False
    start = len(data.vertices)
    for point, normal, weights in seam:
        ref = min(lo.values(), key=lambda i: (data.vertices[i]-point).length_squared)
        data.vertices.append(point)
        data.normals.append(normal.copy())
        data.weights.append(weights)
        data.uv.append(data.uv[ref].copy())
        if data.ink:
            data.ink.append(data.ink[ref])
        if data.colors:
            data.colors.append(data.colors[ref])
    data.faces.extend(_join_rings(data.vertices, lo.values(), range(start, len(data.vertices))))
    return True


def _leg_opening(points, sign):
    """Signed distance to the worn inner leg opening in bind space.

    Sample its height around the thigh. A single horizontal plane makes
    the garment cut into the outside of the leg or across the crotch.
    """
    from math import atan2, pi
    from bisect import bisect_right
    ring = [(sign*x, y, z) for x, y, z in points]
    left = min(x for x, y, z in ring)
    cx = (left + max(x for x, y, z in ring)) / 2
    cy = (min(y for x, y, z in ring) + max(y for x, y, z in ring)) / 2
    samples = sorted((atan2(y-cy, x-cx), z) for x, y, z in ring)
    samples.append((samples[0][0] + 2*pi, samples[0][1]))
    angles, heights = zip(*samples)

    def field(point):
        x = sign * point.x
        if x <= 0:
            return -max(.001, abs(x))
        angle = atan2(point.y-cy, x-cx)
        if angle < angles[0]:
            angle += 2*pi
        j = min(bisect_right(angles, angle), len(angles)-1)
        t = (angle-angles[j-1]) / (angles[j]-angles[j-1])
        height = heights[j-1] * (1-t) + heights[j] * t
        return height - point.z

    return field


def _relax_waist(data):
    """Soften the narrow, doubled-back ridges in the original tights.
    Keep both leg openings, the top rim, and matching UV seam copies fixed together.
    """
    from collections import defaultdict
    from mathutils import Vector
    keys = [tuple(p) for p in data.vertices]
    neighbors = defaultdict(set)
    for face in data.faces:
        for a, b in zip(face, face[1:] + face[:1]):
            if keys[a] != keys[b]:
                neighbors[keys[a]].add(keys[b])
                neighbors[keys[b]].add(keys[a])
    # A folded seam has two very close rows flanked by wider triangles.
    positions = {key: Vector(key) for key in neighbors}
    ridge = set()
    for k, others in neighbors.items():
        if HIP+.001 < k[2] < 1.05:
            lengths = [(positions[j]-positions[k]).length for j in others]
            if min(lengths) < .3*max(lengths):
                ridge.add(k)
    for _ in range(2):
        adjusted = {}
        for k in ridge:
            point = positions[k]
            edges = [positions[j] - point for j in neighbors[k]]
            delta = sum(edges, Vector()) / len(edges)
            # Uneven triangulation on either side must not bend the seam.
            if k[0] == 0:
                delta.x = 0.
            adjusted[k] = point + .35*delta
        positions.update(adjusted)
    for i, key in enumerate(keys):
        if key in ridge:
            data.vertices[i] = positions[key]
    normals = dict(zip(keys, data.normals))
    for i, key in enumerate(keys):
        if key in ridge:
            mean = sum((normals[n] for n in neighbors[key]), Vector()).normalized()
            data.normals[i] = data.normals[i].lerp(mean, .65).normalized()


def _split_opening(data, field):
    """Split both materials on identical edges, including UV-split copies."""
    from collections import defaultdict
    values = [0. if abs(d) < _SEAM_EPS else d for d in map(field, data.vertices)]
    cuts = {}
    fabric, skin = [], []

    def cut(a, b):
        if values[a] == 0:
            return a
        if values[b] == 0:
            return b
        if values[a] < 0:
            a, b = b, a
        if (a, b) in cuts:
            return cuts[a, b]
        t = values[a] / (values[a] - values[b])
        index = len(data.vertices)
        cuts[a, b] = index
        for layer in (data.vertices, data.uv, data.normals, data.ink):
            if layer:
                layer.append(layer[a].lerp(layer[b], t))
        data.normals[-1].normalize()
        if data.colors:
            data.colors.append(data.colors[a]*(1-t) + data.colors[b]*t)
        weights = defaultdict(float)
        for i, fraction in ((a, 1-t), (b, t)):
            for name, weight in data.weights[i]:
                weights[name] += weight * fraction
        data.weights.append(list(weights.items()))
        return index

    for face in data.faces:
        if all(values[i] <= 0 for i in face):
            fabric.append(face)
            continue
        if all(values[i] >= 0 for i in face):
            skin.append(face)
            continue
        for sign, out in ((1, skin), (-1, fabric)):
            polygon = []
            for a, b in zip(face, face[1:] + face[:1]):
                if sign*values[a] >= 0:
                    polygon.append(a)
                if values[a]*values[b] < 0:
                    polygon.append(cut(a, b))
            for j in range(1, len(polygon)-1):
                out.append([polygon[0], polygon[j], polygon[j+1]])
    return fabric, skin
