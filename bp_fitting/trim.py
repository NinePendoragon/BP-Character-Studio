"""Distinguish removable trims from boot shells and permanent leg panels."""
import re

from . import HIP


def _sections(mesh, cache):
    """A kimono's open cuff connects the leg to the stocking and shares its texture.
    Separate closed trim (garters, bows) must instead come off with the old pair.
    """
    from bp_assets.paths import material_asset
    from bp_fitting.clothing_fit import SHOE_SOCK_SLOT
    roles = {}
    for i, mat in enumerate(mesh.materials):
        if not mat or mat.get("bp_sock_dye"):
            continue
        name = re.sub(r"\.\d+$", "", mat.name.lower())
        if mat.get("bp_embedded_sock"):
            roles[i] = "sock"
        elif SHOE_SOCK_SLOT.fullmatch(name):
            roles[i] = "foot"
        elif "_bdl_" in name:
            if name.endswith("_socks"):
                roles[i] = "sock"
            elif "_skin_" in name:
                roles[i] = "skin"
            elif not name.endswith(("_out", "_outer")):
                roles[i] = "trim"
    if "sock" in roles.values():
        for i, role in roles.items():
            if role == "trim":
                path = material_asset(cache, mesh.materials[i].name, ".mat")
                if path and re.search(r"^Diffuse=.*_socks_", path.read_text(errors="replace"), re.I | re.M):
                    roles[i] = "cuff"
    return roles


def _paired_band(faces, positions):
    """A double-sided garter is a connected strip with two closed rims."""
    from collections import Counter, defaultdict

    # Weld UV splits by position, but preserve winding to reject duplicate
    # triangles facing the same way. A flat double-sided panel has only one rim.
    pairs = defaultdict(set)
    for face in faces:
        tri = tuple(positions[i] for i in face.vertices)
        if len(tri) != 3 or len(set(tri)) != 3:
            return False
        key = tuple(sorted(tri))
        winding = tri[(tri.index(key[0]) + 1) % 3]
        if winding in pairs[key]:
            return False
        pairs[key].add(winding)
    if not pairs or any(len(sides) != 2 for sides in pairs.values()):
        return False

    edges = Counter(edge for a, b, c in pairs for edge in ((a, b), (b, c), (a, c)))
    sheet, rims = defaultdict(set), defaultdict(set)
    for (a, b), uses in edges.items():
        if uses > 2:
            return False
        sheet[a].add(b)
        sheet[b].add(a)
        if uses == 1:
            rims[a].add(b)
            rims[b].add(a)

    def components(graph):
        remaining = set(graph)
        count = 0
        while remaining:
            count += 1
            stack = [remaining.pop()]
            while stack:
                adjacent = graph[stack.pop()] & remaining
                remaining.difference_update(adjacent)
                stack.extend(adjacent)
        return count

    return (all(len(neighbors) == 2 for neighbors in rims.values())
            and components(rims) == 2 and components(sheet) == 1
            and len(sheet) - len(edges) + len(pairs) == 0)


def _boot_span(low, high):
    # The bind-pose foot extends below the ankle. An ornament at the ankle
    # alone must not shorten the restored leg.
    return low < .12 and high - low >= .18


def _boot_cut(mesh, roles, world):
    """Only cut where a boot actually overlaps the old stocking's lower edge."""
    from collections import defaultdict

    heights = defaultdict(list)
    for face in mesh.polygons:
        if roles.get(face.material_index) in ("trim", "sock"):
            for i in face.vertices:
                p = world[i]
                heights[face.material_index, p.x > 0].append(p.z)
    bottoms = []
    for side in (False, True):
        bottom = min((min(z) for (i, leg), z in heights.items()
                      if leg == side and roles[i] == "sock"), default=0.)
        if bottom <= .12 or not any(leg == side and roles[i] == "trim" and
                                    _boot_span(min(z), max(z)) and max(z) >= bottom
                                    for (i, leg), z in heights.items()):
            return 0.
        bottoms.append(bottom)
    # Only a matching pair can shorten the shared donor mesh. Allow a
    # millimetre for rounding at the common calf ring.
    return min(bottoms) - .001 if abs(bottoms[0] - bottoms[1]) <= .001 else 0.


def _trim_faces(mesh, roles, world, sign, sock_top):
    """Keep boots, shared skirt panels and open bands attached to the leg."""
    if not sock_top or not len(world) or "trim" not in roles.values():
        return set()
    from collections import defaultdict, Counter
    groups = defaultdict(list)
    for face in mesh.polygons:
        if roles.get(face.material_index) == "trim":
            name = mesh.materials[face.material_index].name.split(".")[0].lower()
            if not name.endswith(("_out", "_outer")):
                groups[face.material_index].append(face)
    hidden = set()
    for faces in groups.values():
        verts = {i for f in faces for i in f.vertices}
        high = max(world[i].z for i in verts)
        if high > min(HIP + .01, sock_top + .10) or _boot_span(min(world[i].z for i in verts), high):
            continue
        positions = {v: tuple(round(x, 5) for x in world[v]) for v in verts}
        subset = [f for f in faces if all(sign * world[i].x > 0 for i in f.vertices)]
        if not subset:
            continue
        edges = Counter(tuple(sorted((positions[a], positions[b])))
                        for f in subset for a, b in f.edge_keys)
        if all(count == 2 for count in edges.values()) or (
                len(subset) == len(faces) and _paired_band(subset, positions)):
            hidden.update(f.index for f in subset)
    return hidden
