"""Transfer Studio's bound clothing sections and their cooked movement limits."""
import json
from pathlib import Path

import numpy as np


def sphere_ends(points):
    """Recover the sphere centres from garment_collision.capsule's sampled caps."""
    axis = points[-1] - points[0]
    length = np.linalg.norm(axis)
    if length < 1e-8 or len(points) not in (482, 514):
        return None
    axis /= length

    def cap(pole, ring, inward):
        chord = ring - pole
        depth = chord @ inward
        radius = np.median((chord * chord).sum(axis=1) / (2 * depth))
        return pole + radius * inward, float(radius)

    a, ra = cap(points[0], points[1:33], axis)
    b, rb = cap(points[-1], points[-33:-1], -axis)
    if not np.isfinite([*a, *b, ra, rb]).all() or min(ra, rb) <= 0:
        raise ValueError("Invalid Studio cloth collision cap")
    return a, ra, b, rb


def _components(count, edges):
    parent = list(range(count))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in edges:
        parent[root(a)] = root(b)
    groups = {}
    for i in range(len(parent)):
        groups.setdefault(root(i), []).append(i)
    return groups.values()


def _islands(mesh):
    return _components(len(mesh.vertices), (edge.vertices for edge in mesh.edges))


def anchor_detached_panels(xyz, edges, distances):
    """Pin the top strip only on detached panels able to fall below the floor.

    xyz is the standing export pose in world metres, Z up. Unity welds render
    vertices split along UV seams. Test connectivity and existing pins after
    that weld, then write each added pin to every copy of its vertex.
    """
    points, inverse = np.unique(xyz, axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    limits = np.full(len(points), np.inf)
    np.minimum.at(limits, inverse, distances)
    if not np.any(limits <= 1e-7) or not np.any(limits > points[:, 2]):
        return 0, 0
    copies = np.bincount(inverse)
    pinned = np.zeros(len(points), bool)
    panels = 0
    for group in _components(len(points), inverse[edges]):
        if len(group) < 3 or np.any(limits[group] <= 1e-7):
            continue
        height = points[group, 2]
        if not np.any(limits[group] > height):
            continue
        # Use the same render-vertex percentile as the Unity motion probe.
        top = height >= np.percentile(np.repeat(height, copies[group]), 90)
        if top.all():
            continue  # No distinct upper edge. Never freeze a whole panel.
        pinned[np.asarray(group)[top]] = True
        panels += 1
    distances[pinned[inverse]] = 0
    return panels, int(pinned.sum())


def _colliders(sim, body, rig, rename):
    import bpy
    collection = next(m for m in sim.modifiers if m.type == "CLOTH").collision_settings.collection
    if not collection:
        return [], []
    controls = bpy.data.objects[body["bp_pose_controls"]]
    result, skipped = [], []
    for obj in collection.objects:
        arm = next((m.object for m in obj.modifiers if m.type == "ARMATURE"), None)
        if not arm:
            continue
        coords = np.empty((len(obj.data.vertices), 3), np.float32)
        obj.data.vertices.foreach_get("co", coords.ravel())
        for indices in _islands(obj.data):
            geometry = sphere_ends(coords[indices].astype(float))
            groups = obj.data.vertices[indices[0]].groups
            if not groups:
                continue
            original = obj.vertex_groups[groups[0].group].name
            bone = arm.pose.bones[original]
            source, driver = arm, bone
            seen = set()
            while source != controls and (source.name, driver.name) not in seen:
                seen.add((source.name, driver.name))
                link = next((c for c in driver.constraints if c.type == "COPY_TRANSFORMS" and
                             c.target and c.subtarget and not c.mute and c.influence == 1), None)
                if not link:
                    break
                source, driver = link.target, link.target.pose.bones[link.subtarget]
            target = rename.get(driver.name, driver.name)
            if not geometry or source != controls or target not in rig.data.bones:
                skipped.append(original)
                continue
            # Shape by the same equipment rig as Blender, then move from the
            # Studio control's neutral frame into the final FBX T-pose.
            skin = arm.matrix_world @ bone.matrix @ bone.bone.matrix_local.inverted() @ arm.matrix_world.inverted()
            world = np.asarray(rig.matrix_world @ rig.data.bones[target].matrix_local @
                               (controls.matrix_world @ driver.bone.matrix_local).inverted() @ skin @ obj.matrix_world)
            # Blender 5.x can expose float32 matrices. Keep JSON values native.
            radius_scale = float(abs(np.linalg.det(world[:3, :3]))) ** (1 / 3)
            def point(p):
                x, y, z = world[:3, :3] @ p + world[:3, 3]
                return [-float(x), float(z), -float(y)]
            a, ra, b, rb = geometry
            result.append(dict(bone=target, a=point(a), b=point(b), ra=ra*radius_scale, rb=rb*radius_scale))
    return result, skipped


def _data(mesh, name, width=1, integer=False):
    attr = mesh.attributes[name]
    values = np.empty((len(attr.data), width), np.int32 if integer else np.float32)
    attr.data.foreach_get("vector" if width == 3 else "value", values.ravel())
    return values if width != 1 else values[:, 0]


def render_constraints(bindings, limits, backstop):
    """Transfer the cooked cage envelope and choose one contact sample per represented particle."""
    count = len(bindings[0][0])
    allowed = np.zeros(count)
    clearance = np.zeros(count)
    has_stop = np.ones(count, bool)
    support = np.zeros(count)
    owner = np.full(count, -1, dtype=int)
    for weight, bary, ids in bindings:
        blend = weight[:, None] * bary
        allowed += np.sum(blend * limits[ids], axis=1)
        if backstop is not None:
            has_stop &= ~np.any((backstop[ids] < 0) & (np.abs(blend) > 1e-6), axis=1)
            clearance += np.sum(blend * np.maximum(backstop[ids], 0), axis=1)
        for j in range(3):
            use = blend[:, j] > support
            owner[use] = ids[use, j]
            support[use] = blend[use, j]
    allowed = np.maximum(allowed, 0)
    clearance = np.where(has_stop & (backstop is not None), np.maximum(clearance, 0), -1.)
    return allowed, clearance, owner, support


def contact_samples(owner, support, visible, collidable):
    active = np.flatnonzero(visible & (owner >= 0) & collidable[np.maximum(owner, 0)])
    order = active[np.lexsort((active, -support[active], owner[active]))]
    return order[np.r_[True, np.diff(owner[order]) != 0]] if len(order) else order


def solver_object(tree):
    """Version 6 files can lose modifier ID properties when Blender reloads them."""
    if tree is None:
        return None
    for node in tree.nodes:
        if node.bl_idname == "GeometryNodeObjectInfo":
            obj = node.inputs["Object"].default_value
            if obj and obj.get("bp_nvcloth_config") and obj.get("bp_clothing_asset"):
                return obj
    return None


def active_cloth_modifiers(body):
    from bp_garments.garment_motion import cloth_property
    # Armature and other built-in modifiers can reject all ID-property reads.
    return [mod for mod in body.modifiers if mod.type == "NODES" and mod.show_viewport
            and (cloth_property(mod, "bp_clothing_asset") or solver_object(getattr(mod, "node_group", None)))]


def footwear_points(obj):
    """Sample the visible shoe before baking replaces material slot names."""
    mesh = obj.data
    slots = {i for i, mat in enumerate(mesh.materials) if mat and "_sho_" in mat.name
             and not any(skip in mat.name for skip in ("_sho_socks", "_naked", "_outline"))}
    if not slots:
        return None
    indices = sorted({i for face in mesh.polygons if face.material_index in slots for i in face.vertices})
    if not indices:
        return None
    points = np.empty((len(mesh.vertices), 3), np.float32)
    mesh.vertices.foreach_get("co", points.ravel())
    world = np.asarray(obj.matrix_world)
    xyz = points[indices] @ world[:3, :3].T + world[:3, 3]
    return xyz[:, [0, 2, 1]] * (-1, 1, -1)


def fit_boot_colliders(asset, colliders, shoes):
    """Fit only the ankle of the long skirt tested with the Unity cloth solver."""
    if asset != "SK_CH_F000_bdu_drs_001_03_Clothing_0" or shoes is None:
        return
    for hull in colliders:
        if hull["bone"] not in ("LeftLowerLeg", "RightLowerLeg") and not hull["bone"].startswith(
                ("L_Leg_J", "R_Leg_J")):
            continue
        low, high = ("a", "b") if hull["a"][1] < hull["b"][1] else ("b", "a")
        a = np.asarray(hull[low])
        axis = np.asarray(hull[high]) - a
        ra, rb = hull["r" + low], hull["r" + high]
        if axis[1] <= 1e-6 or min(ra, rb) <= 0:
            continue
        # Exclude the opposite boot, foot, knee and projecting accessories.
        delta = shoes[shoes[:, 0] * a[0] > 0] - a
        t = delta @ axis / (axis @ axis)
        radius = np.linalg.norm(delta - t[:, None] * axis, axis=1)
        shaft = (t >= 0) & (t <= 1/3) & (radius <= 1.55 * ra)
        if shaft.sum() < 16 or np.quantile(radius[shaft], .99) <= ra * 1.02:
            continue
        # Interpolate back from each point on the taper. The margin covers the
        # solver particle spacing at deep flexion, with the knee end left fixed.
        needed = (radius[shaft] + .17 * ra - t[shaft] * rb) / (1 - t[shaft])
        hull["r" + low] = float(np.clip(np.quantile(needed, .99), ra, 1.30 * ra))


def collapsed_triangles(xyz, triangles):
    """Find triangles Unity drops because two corners have identical positions."""
    a, b, c = xyz[triangles].transpose(1, 0, 2)
    return (a == b).all(axis=1) | (a == c).all(axis=1) | (b == c).all(axis=1)


def move_cloth_sections(body, obj, rig, stage, select, rename, shoe_points=None):
    import bmesh
    import bpy
    records, objects = [], []
    ink = stage / "SurfaceInk.json"
    native = {row["slot"] for row in json.loads(ink.read_text(encoding="utf-8"))["materials"]
              if row.get("nativeChannels")} if ink.is_file() else set()
    for mod in active_cloth_modifiers(body):
        nodes = list(mod.node_group.nodes)
        sim = solver_object(mod.node_group)
        if not sim:
            raise ValueError(f"Missing garment solver for {mod.name}")
        prefixes = sorted({n.inputs["Name"].default_value[:-6] for n in nodes if n.bl_idname == "GeometryNodeInputNamedAttribute"
                           and n.inputs["Name"].default_value.endswith("_weight")})
        if not prefixes:
            raise ValueError(f"Missing native cloth mapping for {sim.name}")
        mesh = obj.data
        limits = _data(sim.data, "bp_max_distance")
        config = json.loads(sim["bp_nvcloth_config"])
        backstop = None
        scale = float(body.get("bp_root_scale", 1.))
        if "bp_ue_weight_map_3" in sim.data.attributes and "bp_ue_weight_map_2" in sim.data.attributes:
            radius = _data(sim.data, "bp_ue_weight_map_3")
            if np.any(radius > 0):
                depth = _data(sim.data, "bp_ue_weight_map_2")
                backstop = np.where(radius > 0, np.maximum(0., depth - radius) * (.01 * scale), -1.)
        bindings = []
        for prefix in prefixes:
            weight = _data(mesh, prefix+"weight")
            bary = _data(mesh, prefix+"bary", 3)
            ids = np.column_stack([_data(mesh, prefix+str(j), integer=True) for j in range(3)])
            bindings.append((weight, bary, ids))
        allowed, clearance, owner, support = render_constraints(bindings, limits, backstop)
        selected = [p.index for p in mesh.polygons if any(allowed[i] > 1e-7 for i in p.vertices)]
        if not selected:
            continue
        # SPF pleats contain coincident corners with different UVs. Drop
        # just the collapsed triangles before sampling contacts and counting
        # faces. Don't weld UV seams or discard tiny, valid trim triangles.
        triangles = [i for i in selected if len(mesh.polygons[i].vertices) == 3]
        collapsed = set()
        if triangles:
            positions = np.empty((len(mesh.vertices), 3), np.float32)
            mesh.vertices.foreach_get("co", positions.ravel())
            indices = np.array([mesh.polygons[i].vertices[:] for i in triangles])
            collapsed = {triangles[i] for i in np.flatnonzero(collapsed_triangles(positions, indices))}
        if collapsed:
            selected = [i for i in selected if i not in collapsed]
            print(f"VRC 布料 {sim['bp_clothing_asset']} 排除 {len(collapsed)} 个重合顶点退化面")
            if not selected:
                continue
        # All colour was baked before separating. Carry limits through UV splits
        # using a point attribute, then give only this renderer a coefficient UV.
        attr = mesh.attributes.new("bp_vrc_cloth_limit", "FLOAT", "POINT")
        attr.data.foreach_set("value", allowed.astype(np.float32))
        visible = np.zeros(len(allowed), bool)
        for i in selected:
            visible[list(mesh.polygons[i].vertices)] = True
        collidable = np.ones(len(limits), bool)
        excluded = sim.vertex_groups.get("原版排除自碰撞")
        if excluded is not None:
            collidable[:] = [not any(g.group == excluded.index and g.weight > 0 for g in v.groups)
                             for v in sim.data.vertices]
        contact = contact_samples(owner, support, visible, collidable)
        # Signed UV2.y carries both clearance and sparse self-contact membership.
        clearance[contact] = -3. - clearance[contact]
        extra = mesh.attributes.new("bp_vrc_cloth_contact", "FLOAT", "POINT")
        extra.data.foreach_set("value", clearance.astype(np.float32))
        previous = set(bpy.context.scene.objects)
        select(obj)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_mode(type="FACE")
        bpy.ops.mesh.select_all(action="DESELECT")
        edit = bmesh.from_edit_mesh(mesh)
        edit.faces.ensure_lookup_table()
        for i in selected:
            edit.faces[i].select_set(True)
        if collapsed:
            bmesh.ops.delete(edit, geom=[edit.faces[i] for i in collapsed], context="FACES")
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=bool(collapsed))
        bpy.ops.mesh.separate(type="SELECTED")
        bpy.ops.object.mode_set(mode="OBJECT")
        cloth, = set(bpy.context.scene.objects) - previous
        mesh.attributes.remove(mesh.attributes["bp_vrc_cloth_limit"])
        mesh.attributes.remove(mesh.attributes["bp_vrc_cloth_contact"])
        cloth.name = "BP_Cloth_" + str(len(records))
        clothing = cloth.data
        clothing.name = cloth.name
        if len(clothing.polygons) != len(selected):
            raise ValueError("Unexpected cloth surface or material after separation")
        # Native fabrics need UV2 (vertex R/B), UV3 (DI), and UV4 (ink).
        # The editor reads UV5 only when this renderer's manifest selects it.
        has_detail = any(clothing.materials[i] and clothing.materials[i].name in native
                         for i in {p.material_index for p in clothing.polygons})
        if has_detail and len(clothing.uv_layers) != 4:
            raise ValueError("Missing native fabric channels on " + cloth.name)
        if has_detail or len(clothing.uv_layers) < 2:
            limits_layer = clothing.uv_layers.new(do_init=False)
        else:
            limits_layer = clothing.uv_layers[1]
        limits_layer.name = "BP_ClothLimits"
        vertices = np.empty(len(clothing.loops), dtype=np.int32)
        clothing.loops.foreach_get("vertex_index", vertices)
        distances = _data(clothing, "bp_vrc_cloth_limit")
        panels = pins = 0
        if np.any(limits == 0):
            xyz = np.empty((len(clothing.vertices), 3), np.float32)
            clothing.vertices.foreach_get("co", xyz.ravel())
            world = np.asarray(cloth.matrix_world)
            xyz = xyz @ world[:3, :3].T + world[:3, 3]
            edges = np.empty((len(clothing.edges), 2), np.int32)
            clothing.edges.foreach_get("vertices", edges.ravel())
            panels, pins = anchor_detached_panels(xyz, edges, distances)
            if panels:
                print(f"VRC 布料 {sim['bp_clothing_asset']} 修复悬空布片 {panels} 块，新增固定点 {pins} 个")
                clothing.attributes["bp_vrc_cloth_limit"].data.foreach_set("value", distances)
        uv = np.zeros((len(vertices), 2), dtype=np.float32)
        uv[:, 0] = distances[vertices]
        uv[:, 1] = _data(clothing, "bp_vrc_cloth_contact")[vertices]
        limits_layer.uv.foreach_set("vector", uv.ravel())
        clothing.uv_layers.active = clothing.uv_layers[0]
        clothing.uv_layers[0].active_render = True
        # Prune unused slots without detaching the source material of each face.
        used = sorted({p.material_index for p in clothing.polygons})
        for index in reversed(range(len(clothing.materials))):
            if index not in used:
                clothing.materials.pop(index=index)
        colliders, skipped = _colliders(sim, body, rig, rename)
        fit_boot_colliders(sim["bp_clothing_asset"], colliders, shoe_points)
        records.append(dict(renderer=cloth.name, asset=sim["bp_clothing_asset"], nativeParticles=len(limits),
                            nativePinned=int(sum(limits==0)), faces=len(selected), maxDistance=float(max(distances)),
                            anchoredPanels=panels, addedPins=pins, collapsedFaces=len(collapsed),
                            coefficientVersion=3, limitUV=5 if has_detail else 2, useBackstop=backstop is not None,
                            linearDrag=float(np.mean(config.get("LinearDrag",(0.,0.,0.)))),
                            selfDistance=config.get("SelfCollisionRadius", 0.) * .01 * scale,
                            selfStiffness=config.get("SelfCollisionStiffness", 0.),
                            gravity=config.get("GravityScale",1.), frequency=config.get("SolverFrequency",120.),
                            stiffnessFrequency=config.get("StiffnessFrequency",120.), friction=config.get("Friction",0.),
                            damping=float(np.mean(config.get("Damping",(0.,0.,0.)))),
                            bending=config.get("BendConstraint",{}).get("Stiffness",1.),
                            stretching=min(config.get(k,{}).get("Stiffness",1.) for k in ("VerticalConstraint","HorizontalConstraint")),
                            inertia=float(np.mean(config.get("LinearInertiaScale",(1.,1.,1.)))),
                            tethers=config.get("TetherStiffness",1.)>0, colliders=colliders, skippedColliders=skipped))
        objects.append(cloth)
    if records:
        (Path(stage)/"Garments.json").write_text(json.dumps({"garments":records}),encoding="utf-8")
    return objects
