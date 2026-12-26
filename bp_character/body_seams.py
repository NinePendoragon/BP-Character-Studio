"""Reconcile coincident lower-body surfaces before joining the source rigs."""
from collections import defaultdict
import re


def align_lower_body(scene):
    import bmesh
    from mathutils import Vector
    from bp_fitting.skin_coverage import covered_faces, limit_displacement, tuck_crossings
    from bp_fitting.skin_boundaries import protected_inner_edges
    protected = protected_inner_edges(scene)
    lower_faces = set()
    outer_triangles = []
    hidden = defaultdict(list)
    seams = defaultdict(list)
    meshes = [obj for obj in scene.objects if obj.type == "MESH"
              and obj.get("bp_slot") in ("lower", "underwear")]
    meshes.sort(key=lambda obj: obj["bp_slot"] != "lower")
    normals = {}
    for obj in meshes:
        mesh = obj.data
        world = obj.matrix_world
        to_world = world.to_3x3().inverted().transposed()
        points = [tuple(round(x, 5) for x in world @ v.co) for v in mesh.vertices]
        normals[obj] = [n.vector.copy() for n in mesh.corner_normals]
        inner_triangles = []
        inner_indices = []
        for face in mesh.polygons:
            mat = mesh.materials[face.material_index] if face.material_index < len(mesh.materials) else None
            if not mat:
                continue
            name = re.sub(r"\.\d{3}$", "", mat.name.lower())
            skin = "_skin_" in name
            ring = tuple(points[i] for i in face.vertices)
            key = min(ring[j:]+ring[:j] for j in range(len(ring)))
            if obj["bp_slot"] == "lower":
                if skin or "_socks" in name:
                    lower_faces.add(key)
                    if len(key) == 3:
                        outer_triangles.append([points[i] for i in face.vertices])
            elif skin and key in lower_faces:
                hidden[obj].append(face.index)
                continue
            if obj["bp_slot"] == "underwear" and skin and len(key) == 3:
                inner_triangles.append([points[i] for i in face.vertices])
                inner_indices.append(face.index)
            if skin or "_socks" in name:
                for i in face.loop_indices:
                    normal = (to_world @ normals[obj][i]).normalized()
                    seams[points[mesh.loops[i].vertex_index]].append((obj, i, normal, "_socks" in name))
        if obj["bp_slot"] == "underwear" and outer_triangles:
            # UV and material splits can duplicate the same bind-pose vertex.
            # Apply one displacement to every copy to keep the seam closed.
            groups = defaultdict(list)
            for vertex in mesh.vertices:
                groups[points[vertex.index]].append(vertex)
            guard = protected.get(obj, set())
            coords = [coord for coord, vertices in groups.items()
                      if not any(vertex.index in guard for vertex in vertices)]
            averages = []
            for coord in coords:
                normal = sum((to_world @ v.normal for v in groups[coord]), Vector((0, 0, 0)))
                averages.append(tuple(normal.normalized()))
            corrected = tuck_crossings(coords, averages, outer_triangles)
            all_coords = list(groups)
            lookup = {point:i for i, point in enumerate(all_coords)}
            faces = [[lookup[points[v]] for v in face.vertices] for face in mesh.polygons
                     if len(face.vertices) == 3]
            targets = list(all_coords)
            for point, target in zip(coords, corrected):
                targets[lookup[point]] = target
            limited = limit_displacement(all_coords, targets, faces)
            corrected = [limited[lookup[point]] for point in coords]
            inverse_linear = world.to_3x3().inverted()
            shifted = 0
            for coord, target in zip(coords, corrected):
                delta = Vector(target) - Vector(coord)
                if delta.length < 1e-7:
                    continue
                for vertex in groups[coord]:
                    vertex.co += inverse_linear @ delta
                shifted += 1
            if shifted:
                mesh.update()
                print(f"Adjusted {shifted} inner-layer positions near the lower-body surface", flush=True)
        if inner_triangles:
            fitted = [[tuple(world @ mesh.vertices[i].co) for i in mesh.polygons[j].vertices]
                      for j in inner_indices]
            matches = covered_faces(fitted, outer_triangles)
            hidden[obj].extend(i for i, match in zip(inner_indices, matches) if match)
    changed = set()
    for entries in seams.values():
        if not any(sock for _, _, _, sock in entries):
            continue
        if len({obj["bp_slot"] for obj, _, _, _ in entries}) < 2:
            continue
        # Keep folds and opposing surfaces independent.
        for obj, i, normal, sock in entries:
            matching = [n for other, _, n, other_sock in entries
                        if other != obj and (sock or other_sock) and n.dot(normal) > 0.85]
            if matching:
                average = normal + sum(matching, Vector((0, 0, 0))) / len(matching)
                normals[obj][i] = (obj.matrix_world.to_3x3().transposed() @ average).normalized()
                changed.add(obj)
    for obj in changed:
        obj.data.normals_split_custom_set(normals[obj])
    for obj, indices in hidden.items():
        if not indices:
            continue
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            bm.faces.ensure_lookup_table()
            bmesh.ops.delete(bm, geom=[bm.faces[i] for i in indices], context="FACES")
            bm.to_mesh(obj.data)
            obj.data.update()
        finally:
            bm.free()
    return sum(map(len, hidden.values()))
