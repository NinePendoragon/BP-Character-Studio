"""Fit single and paired tights to the original waist geometry."""
from . import HIP, _CENTER_EPS, _SEAM_EPS
from .legs import _fit_ring, _hide_faces, _host_leg, _weighted_piece
from .surfaces import LegSurface, _leg_panels, _project, surface
from .waist import (_boundary, _leg_opening, _relax_waist, _split_opening, _stitch_waist,
                    _waist)


def _bisect_crotch(obj, roles):
    """Split only fabric crossing the sagittal plane. Keep a welded, rigged seam."""
    import bmesh
    from mathutils import Vector
    mesh, matrix = obj.data, obj.matrix_world
    slots = {i for i, role in roles.items() if role in ("sock", "bridge")}
    if not slots:
        return
    xs = [(matrix @ v.co).x for v in mesh.vertices]
    # Garments imported directly into Blender bypass surface(). Snap only
    # fabric, in world space, including when the mesh already has a seam.
    near = {i for f in mesh.polygons if f.material_index in slots
            for i in f.vertices if 0 < abs(xs[i]) <= _CENTER_EPS}
    if near:
        axis = matrix.to_3x3().inverted() @ Vector((1, 0, 0))
        for i in near:
            mesh.vertices[i].co -= xs[i] * axis
            xs[i] = 0.
        mesh.update()
    crossing = [f.index for f in mesh.polygons if f.material_index in slots
                and min(xs[i] for i in f.vertices) < -_SEAM_EPS
                and max(xs[i] for i in f.vertices) > _SEAM_EPS]
    if not crossing:
        return
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        if mesh.has_custom_normals:
            # BMesh interpolates loop vectors across the cut, but encoded
            # custom normals depend on the original vertex fans.
            normals = bm.loops.layers.float_vector.new("bp_split_normal")
            for face, poly in zip(bm.faces, mesh.polygons):
                for loop, corner in zip(face.loops, poly.loop_indices):
                    loop[normals] = mesh.corner_normals[corner].vector
        else:
            normals = None
        faces = [bm.faces[i] for i in crossing]
        edges = {e for f in faces for e in f.edges}
        plane = matrix.to_3x3().transposed() @ Vector((1, 0, 0))
        bmesh.ops.bisect_plane(bm, geom=faces + list(edges), dist=_SEAM_EPS / plane.length,
                               plane_co=matrix.inverted().translation, plane_no=plane.normalized())
        quads = [f for f in bm.faces if len(f.verts) > 3]
        if quads:
            bmesh.ops.triangulate(bm, faces=quads)
        if normals is not None:
            values = [loop[normals].normalized() for f in bm.faces for loop in f.loops]
            bm.loops.layers.float_vector.remove(normals)
        bm.to_mesh(mesh)
        if normals is not None:
            mesh.normals_split_custom_set(values)
        mesh.update()
    finally:
        bm.free()


def _waist_mask(mesh):
    # Bind-space weight for suppressing the detached garment's baked AO.
    mask = mesh.attributes.new("bp_stocking_waist", "FLOAT", "POINT")
    for v in mesh.vertices:
        mask.data[v.index].value = min(1., max(0., (v.co.z - HIP) / .045))


def _abdomen(mesh, roles, world):
    faces = [list(f.vertices) for f in mesh.polygons if roles.get(f.material_index) == "skin"]
    return _boundary(world, faces, 1.09, 1.101)


def _single_waist(scene, objects, inserts, side, source, template, material, restored):
    """Keep both existing legs, replacing only the folded inner layer above them."""
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    if len(inserts) != 1:
        return None
    mesh, roles, points = inserts[0]
    inner = next(o for o in scene.objects if o.type == "MESH" and o.data == mesh)
    # The open leg is opposite the selected stocking. Use the boundary of
    # its skin insert, never the underwear's folded fabric or painted trim.
    sign = -1 if side == "L" else 1
    skin = [f for f in mesh.polygons if roles.get(f.material_index) == "skin"]
    top = _boundary(points, [list(f.vertices) for f in skin], 1.09, 1.101)
    for category, owner, host_roles, world in objects:
        if category == "shoes" or not owner.find_armature():
            continue
        legs = [_host_leg(owner.data, host_roles, world, s) for s in (1, -1)]
        if not all(legs):
            continue
        seam = _boundary(world, [list(owner.data.polygons[i].vertices) for i in legs[0] | legs[1]],
                         .86, .886)
        panel = _leg_panels({f.index: [points[i] for i in f.vertices] for f in skin
                             if all(sign*points[i].x > 0 for i in f.vertices)}, set(seam), limit=1.04)
        rim = _boundary(points, [list(mesh.polygons[i].vertices) for i in panel], .89, 1.04)
        if len(rim) < 8 or any(len(mesh.polygons[i].vertices) != 3 for i in panel):
            continue
        # Use a closed in-game waist even for open-panel or boot-cut donors.
        fabric = surface(source, side, whole=True)
        data = surface(template(), side, whole=True)
        faces = [f for f in data.faces if any(data.vertices[i].z > HIP+.001 for i in f)]
        data = data._replace(faces=faces)
        if not _fit_ring([(data, faces, True)], world, seam, owner, .006):
            continue
        abdomen = _abdomen(owner.data, host_roles, world)
        if len(abdomen) == 34:
            fitted = _waist(data, owner, world, abdomen)
        elif restored is not None and len(top) != 34:
            # The detached suit supplied only the legs. Some inner layers
            # have a different or split waist rim. Recover the matching
            # abdomen from the same source as the restored legs.
            base = _boundary(restored.vertices, restored.faces, 1.09, 1.101)
            fitted = _stitch_waist(data, [(restored.vertices[v], restored.normals[v], restored.weights[v])
                                          for v in base.values()])
        else:
            fitted = _waist(data, inner, points, top)
        if not fitted:
            continue
        _relax_waist(data)
        cloth, exposed = _split_opening(data, _leg_opening(rim, sign))
        if not cloth or not exposed:
            continue
        index = material(owner.data, fabric.material, source, True)
        mat = owner.data.materials[index]
        shell = _weighted_piece(scene, owner, data, cloth + exposed, mat)
        # Transfer only skin UVs. All vertices along the cut retain the
        # shell's shared weights and normals, including when the knee bends.
        target = shell.data
        target.materials.append(mesh.materials[mesh.polygons[next(iter(panel))].material_index])
        uv, xyz, triangles = [], [], []
        for i in sorted(panel):
            face = mesh.polygons[i]
            triangles.append(list(range(len(xyz), len(xyz)+3)))
            for loop in face.loop_indices:
                xyz.append(points[mesh.loops[loop].vertex_index])
                uv.append(Vector((*mesh.uv_layers.active.data[loop].uv, 0)))
        bare = LegSurface("", BVHTree.FromPolygons(xyz, triangles, all_triangles=True),
                          triangles, xyz, uv, [], [], [], 0, [])
        coords = target.uv_layers.active.data
        for face in target.polygons:
            visible = face.index >= len(cloth)
            face.material_index = int(visible)
            if visible or fabric.material != data.material:
                pts = [target.vertices[i].co for i in face.vertices]
                _project(bare if visible else fabric, pts, coords, face.loop_indices, HIP,
                         clamp=True, bridge=not visible, open_panel=fabric.top > 1.09)
        target.update()
        _waist_mask(target)
        count = _hide_faces(mesh, range(len(mesh.polygons)))
        print(f"Single tights {side}: {len(cloth)} waist, {len(exposed)} thigh, {count} hidden", flush=True)
        return count, (target, {1: "skin"}, [v.co.copy() for v in target.vertices])
    return None


def _native_tights(scene, objects, inserts, selected, material, continuous):
    """Replace both leg tubes and the folded inner layer with a continuous stocking."""
    if len(selected) != 2 or not all(s.joined for path, s in selected.values()) or len(inserts) > 1:
        return None
    if inserts:
        mesh, roles, points = inserts[0]
        inner = next(o for o in scene.objects if o.type == "MESH" and o.data == mesh)
        top = _abdomen(mesh, roles, points)
    for category, obj, roles, world in objects:
        if category == "shoes" or not obj.find_armature():
            continue
        legs = [_host_leg(obj.data, roles, world, sign) for sign in (1, -1)]
        if not all(legs):
            continue
        # A split inner rim or an empty inner slot must not expose the
        # underlying folds. Use the actual abdomen where available.
        abdomen = _abdomen(obj.data, roles, world)
        if len(abdomen) == 34:
            waist = obj, world, abdomen
        elif inserts and len(top) == 34:
            waist = inner, points, top
        else:
            continue
        # Use a single continuous shell for mixed pairs too. The two sides
        # then share exactly the same positions and weights at the centre.
        def shells():
            for path, sock in sorted(selected.values(), key=lambda item: abs(item[1].top - 1.072)):
                if sock.top <= 1.09 and min(sock.vertices[i].z for f in sock.faces for i in f) < .13:
                    yield path
            # Boot-cut and open-panel garments lack a closed hip or ankle.
            # Transfer their own material onto a continuous in-game base.
            if fallback := continuous():
                yield fallback
        for path in shells():
            data = surface(path, "L", whole=True)
            if obj.get("bp_station"):
                # Keep the fitted legs: their lower edge follows the chosen
                # shoe mask or the original sock inside the loafer.
                faces = [f for f in data.faces if any(data.vertices[i].z > HIP+.001 for i in f)]
                seam = _boundary(world, [list(obj.data.polygons[i].vertices) for i in legs[0] | legs[1]],
                                 .86, .886)
                if not _fit_ring([(data, faces, True)], world, seam, obj):
                    continue
                data = data._replace(faces=faces)
            if not _waist(data, *waist):
                continue
            _relax_waist(data)
            # The shell can come from the right leg or a neutral template.
            # Bind only the two worn fabrics and track its original UVs separately.
            left_path, left = selected["sockL"]
            index = material(obj.data, left.material, left_path, True)
            mat = obj.data.materials[index]
            shell = _weighted_piece(scene, obj, data, data.faces, mat)
            _bisect_crotch(shell, {0: "sock"})
            _waist_mask(shell.data)
            count = 0 if obj.get("bp_station") else _hide_faces(obj.data, legs[0] | legs[1])
            if inserts:
                count += _hide_faces(mesh, range(len(mesh.polygons)))
            print(f"Native tights: {path.stem}, {len(shell.data.polygons)} faces, {count} hidden", flush=True)
            return obj, shell, count, data.material
    return None
