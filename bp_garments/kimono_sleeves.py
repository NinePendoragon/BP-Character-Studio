"""Bake linear secondary bone chains from the equipped game animation blueprint."""
import json
import math


def accessory_capsule_fit(samples):
    """Return safe outer radii in rig space. Shared limits use the tightest branch."""
    import numpy as np
    gaps = {}
    for key, start, end, radius, joints in samples:
        a = np.asarray(start, dtype=float)
        axis = np.asarray(end, dtype=float) - a
        length2 = axis @ axis
        if length2 <= 1e-10 or radius <= 0:
            continue
        for point, width in joints:
            offset = np.asarray(point, dtype=float) - a
            distance = np.linalg.norm(offset - axis * np.clip(offset @ axis / length2, 0., 1.))
            gap = float(distance - width - radius)
            if key not in gaps or gap < gaps[key][1]:
                gaps[key] = (radius, gap)
    fitted = {}
    for key, (radius, gap) in gaps.items():
        safe = radius + gap - .0005
        if gap < 0 and safe > 0:
            fitted[key] = safe
    return fitted


def fit_accessory_limits(branches, rig):
    samples, limits = [], []
    for bones, settings, scale, colliders, direction, overrides, _ in branches.values():
        widths = [(settings | values)["Radius"] * .01 * scale for values in overrides]
        # chain_settings samples the end of each segment, including a virtual tip.
        joints = [(p.bone.head_local, widths[max(0, i-1)]) for i, p in enumerate(bones)]
        if settings["dummy"] > 0:
            tip = bones[-1].bone.matrix_local @ (direction * (settings["dummy"] * scale))
            joints.append((tip, widths[-1]))
        for i, (driver, a, b, r) in enumerate(colliders):
            matrix = rig.data.bones[driver].matrix_local
            key = driver, tuple(round(v, 5) for v in (*a, *b, r))
            samples.append((key, matrix @ a, matrix @ b, r, joints))
            limits.append((colliders, i, key))
    fitted = accessory_capsule_fit(samples)
    for colliders, i, key in limits:
        if key in fitted:
            colliders[i] = (*colliders[i][:3], fitted[key])


def constrained_direction(rest, candidate, normal, height, angle):
    """Closest direction on the sphere satisfying a tangent plane and the bending cone.

    All three inputs are unit vectors. Height is the plane offset divided by bone length.
    If the constraints conflict, keep the cone and maximize clearance.
    """
    import numpy as np
    vectors = np.asarray([tuple(v) for v in (rest, candidate, normal)], dtype=float)
    axis, direction, n = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
    if direction @ n >= height:
        return direction
    h = min(1., max(-1., height))
    angle = min(math.pi, angle)
    cosine = math.cos(angle)
    dot = float(np.clip(axis @ n, -1., 1.))
    tangent = direction - n * (direction @ n)
    if np.linalg.norm(tangent) < 1e-8:
        tangent = axis - n * dot
        if np.linalg.norm(tangent) < 1e-8:
            tangent = np.cross(n, np.eye(3)[np.argmin(np.abs(n))])
    on_plane = h*n + math.sqrt(max(0., 1.-h*h))*tangent/np.linalg.norm(tangent)
    if on_plane @ axis >= cosine:
        return on_plane
    # In the cone's rim plane, choose the nearer of the two circle intersections.
    side = n - dot * axis
    width = np.linalg.norm(side)
    if width < 1e-8:
        return direction
    side /= width
    sine = math.sin(angle)
    x = min(sine, max(-sine, (h - dot*cosine)/width))
    across = np.cross(axis, side)
    y = math.copysign(math.sqrt(max(0., 1.-cosine*cosine-x*x)), direction @ across)
    return cosine * axis + x * side + y * across


def solve_tip(parent, rest, predicted, colliders, radius, angle, planes=(), *, accessory=False):
    """Project onto the outer collision limits, the bending cone and the bone length."""
    from mathutils import Quaternion
    for a, b, r in colliders:
        segment = b-a
        t = max(0., min(1., (predicted-a).dot(segment)/segment.length_squared)) if segment.length_squared else 0.
        center = a + t*segment
        outward = predicted-center
        if outward.length < radius+r:
            predicted = center + (outward.normalized() if outward.length else rest.normalized())*(radius+r)
    for point, normal in planes:
        predicted += normal*max(0., radius-(predicted-point).dot(normal))
    direction = predicted-parent
    if direction.length < 1e-8:
        if not accessory:
            return parent+rest
        direction = rest
    turn = rest.rotation_difference(direction)
    if turn.angle > angle:
        direction = Quaternion(turn.axis, angle) @ rest
    result = parent+direction.normalized()*rest.length
    if accessory:
        # Normalizing the length or limiting the bend can undo the first projection.
        # A capsule's supporting plane also protects both rounded ends.
        from mathutils import Vector
        for a, b, r in colliders:
            axis = b-a
            if axis.length_squared <= 1e-10:
                continue
            t = min(1., max(0., (result-a).dot(axis)/axis.length_squared))
            center = a + axis*t
            offset = result-center
            if offset.length >= r+radius:
                continue
            if offset.length < 1e-9:
                # Keep the parent's side on an exact axial hit.
                delta = parent-a
                offset = delta-axis*(delta.dot(axis)/axis.length_squared)
                if offset.length < 1e-9:
                    continue
            normal = offset.normalized()
            height = (r+radius-(parent-center).dot(normal))/rest.length
            projected = constrained_direction(rest.normalized(), direction.normalized(), normal, height, angle)
            result = parent + Vector(projected.tolist()).normalized()*rest.length
    # Shortening an overextended segment after contact can put it back across the plane.
    for point, normal in planes:
        if (result-point).dot(normal) < radius:
            required = min(rest.length, max(-rest.length, radius-(parent-point).dot(normal)))
            if accessory:
                # A second projection onto the plane alone can flip a short
                # tail past its bend limit. Solve both constraints together.
                projected = constrained_direction(rest, result-parent, normal, required/rest.length, angle)
                result = parent + Vector(projected.tolist()).normalized()*rest.length
                continue
            tangent = direction-normal*direction.dot(normal)
            if tangent.length > 1e-8:
                result = parent+normal*required+tangent.normalized()*math.sqrt(max(0.,rest.length_squared-required**2))
    return result


def bake(action, rig, source, fps, *, cyclic=False):
    from mathutils import Matrix, Quaternion, Vector
    import bpy
    from bp_garments.garment_bones import equipped_profile, chain_settings, mounted_profile
    from bp_assets.paths import warn
    if source is None or not action.layers or action.frame_end <= action.frame_start:
        return False
    slot = source.get("bp_slot")
    scene = bpy.context.scene
    part = json.loads(scene.get("bp_part_packages","{}")).get(slot)
    meshes = json.loads(scene.get("bp_part_meshes","{}"))
    mesh = meshes.get(slot)
    if not part or not mesh:
        return False
    blueprint,profile,positions = equipped_profile(part,mesh,meshes)
    if not profile:
        return False
    curves = action.layers[0].strips[0].channelbags[0].fcurves
    mount = Quaternion(source.get("bp_mount_rotation", (1.,0.,0.,0.)))
    branches = {}
    needed = set()
    def control(name, armature=source):
        seen = set()
        while (armature,name) not in seen:
            seen.add((armature,name))
            pose = armature.pose.bones.get(name)
            if pose is None:
                return None
            link = next((c for c in pose.constraints if c.type=="COPY_TRANSFORMS" and c.target
                         and c.subtarget and not c.mute and c.influence==1),None)
            if link is None:
                return None
            armature,name = link.target,link.subtarget
            if armature==rig:
                return rig.pose.bones.get(name)
        return None

    for root, settings in profile.items():
        chain = [source.pose.bones[root]]
        while True:
            children = [p for p in chain[-1].children if p.name in positions and p.name not in settings["excluded"]]
            if not children:
                break
            if len(children)>1:
                warn(f"{blueprint}/{root}：分叉的物理骨链尚未烘焙")
                break
            chain.append(children[0])
        if len(children)>1 or (len(chain)==1 and settings["dummy"]<=0):
            continue
        bones = [control(p.name) for p in chain]
        if any(b is None for b in bones) or any(b.parent!=a for a,b in zip(bones,bones[1:])):
            continue
        # A separately authored sleeve track takes precedence over simulation.
        if any(curves.find(p.path_from_id("rotation_quaternion"), index=0) for p in bones):
            continue
        names = [b.name for b in chain]
        settings, points = mounted_profile(settings, names, positions, source.get("bp_mount_scale"))
        colliders = []
        scale = 1.
        if len(bones)>1:
            import numpy as np
            length = np.linalg.norm(points[chain[1].name]-points[root])
            if length>1e-6:
                scale = (bones[1].bone.head_local-bones[0].bone.head_local).length/length

        def collider_owner(name):
            other = settings.get("collider_slots", {}).get(name)
            if not other:
                return source
            return next((o for o in scene.objects if o.type=="ARMATURE" and o.get("bp_slot")==other
                         and name in o.data.bones), None)

        for name, start, end, radius in settings["colliders"]:
            owner = collider_owner(name)
            driver = control(name, owner) if owner else None
            if driver is None:
                continue
            bind = (owner.matrix_world @ owner.data.bones[name].matrix_local).to_quaternion().inverted()
            bind = bind @ mount
            colliders.append((driver.name, bind @ Vector(start)*scale, bind @ Vector(end)*scale, radius*scale))
            needed.add(driver.name)
        planes = []
        for name, center, normal in settings.get("planes", ()):
            owner = collider_owner(name)
            driver = control(name, owner) if owner else None
            if driver is None:
                warn(f"{blueprint}/{root} 缺少碰撞平面的驱动骨 {name}")
                continue
            local = (owner.matrix_world @ owner.data.bones[name].matrix_local).to_quaternion().inverted() @ mount
            planes.append((driver.name, local @ Vector(center)*scale, local @ Vector(normal)))
            needed.add(driver.name)
        needed.add(bones[0].name)
        tip = chain[-1].name
        bind_rotation = (source.matrix_world @ source.data.bones[tip].matrix_local).to_quaternion()
        direction = bind_rotation.inverted() @ mount @ Vector(settings["dummy_direction"][tip])
        per_joint = chain_settings(settings, names, points)
        branches[bones[0].name] = (bones, settings, scale, colliders, direction.normalized(), per_joint, planes)
    if not branches:
        return False
    if slot.startswith("accessory"):
        fit_accessory_limits(branches, rig)
    for name in list(needed):
        needed.update(p.name for p in rig.pose.bones[name].parent_recursive)
    order = sorted((rig.pose.bones[n] for n in needed), key=lambda p: len(p.parent_recursive))
    rest = {p.name: (p.parent.bone.matrix_local.inverted() @ p.bone.matrix_local
                     if p.parent else p.bone.matrix_local.copy()) for p in order}
    tracks = {}
    for p in order:
        for prop, n in (("location", 3), ("rotation_quaternion", 4), ("scale", 3)):
            tracks[p.name, prop] = [curves.find(p.path_from_id(prop), index=i) for i in range(n)]
    if not any(c for values in tracks.values() for c in values):
        return False
    start, end = action.frame_start, action.frame_end
    rate = max(v[1]["target_fps"] for v in branches.values())
    ticks = max(1, math.ceil((end-start)*rate/fps))
    dt = (end-start)/ticks/fps
    state, keys, last_root = {}, {}, {}
    # A standing loop must not drop accessories from bind pose at every wrap.
    # Pre-roll one cycle, carrying velocity into frame 1 without a duplicate tick.
    from bp_actions.stance import idle_sources
    standing = cyclic or action.name in idle_sources("F") + idle_sources("M")
    hip_back = standing and "_acc_hpb_" in mesh.lower()
    for step in range(-ticks if standing else 0, ticks+1):
        tick = step + ticks if step < 0 else step
        frame = start+(end-start)*tick/ticks
        world = {}
        for p in order:
            def channel(prop, defaults):
                return [c.evaluate(frame) if c else v for c, v in zip(tracks[p.name, prop], defaults)]
            basis = Matrix.LocRotScale(Vector(channel("location", (0,0,0))),
                                       Quaternion(channel("rotation_quaternion", (1,0,0,0))).normalized(),
                                       Vector(channel("scale", (1,1,1))))
            local = rest[p.name] @ basis
            world[p.name] = world[p.parent.name] @ local if p.parent else local
        for root, (bones, settings, scale, limits, direction, per_joint, planes) in branches.items():
            matrix = world[root]
            contacts = [(world[n] @ a, world[n].to_quaternion() @ normal) for n,a,normal in planes]
            if hip_back:
                # Keep the chain behind the hip-back socket when no skirt collider
                # is provided. The rear axis follows the character, not the camera.
                rear = rig.matrix_world.to_quaternion().inverted() @ Vector((0, 1, 0))
                rear = matrix.to_quaternion() @ bones[0].bone.matrix_local.to_quaternion().inverted() @ rear
                contacts.append((matrix.translation, rear))
            before = last_root.get(root, matrix)
            last_root[root] = matrix.copy()
            spheres = [(world[n] @ a, world[n] @ b, r) for n,a,b,r in limits]
            for j, p in enumerate(bones):
                child = bones[j+1] if j+1 < len(bones) else None
                if child:
                    relative = p.bone.matrix_local.inverted() @ child.bone.matrix_local
                    vector = relative.translation
                else:
                    vector = direction*(settings["dummy"]*scale)
                origin = matrix.translation
                span = matrix.to_3x3() @ vector
                target = origin+span
                if span.length < 1e-8:
                    break
                params = settings | per_joint[j]
                old, previous = state.get(p.name, (target, target))
                if slot.startswith("accessory"):
                    # Carry both history samples through the damped socket motion.
                    # A translated history must not generate spurious launch velocity.
                    delta = world[root].to_quaternion() @ before.to_quaternion().inverted()
                    rotation = Quaternion().slerp(delta, params["WorldDampingRotation"])
                    center = before.translation.lerp(world[root].translation, params["WorldDampingLocation"])
                    old = center + rotation @ (old-before.translation)
                    previous = center + rotation @ (previous-before.translation)
                predicted = old+(old-previous)*(1-params["Damping"])**(dt*rate)
                predicted += Vector(params["gravity"])*dt**2
                predicted = predicted.lerp(target,1-(1-params["Stiffness"])**(dt*rate))
                pos = solve_tip(origin, span, predicted, spheres, params["Radius"]*.01*scale,
                                math.radians(params["LimitAngle"]) if params["LimitAngle"]>0 else math.pi, contacts,
                                accessory=slot.startswith("accessory") or slot in {"upper", "lower"})
                state[p.name] = pos, old
                rotation = vector.rotation_difference(matrix.to_3x3().inverted() @ (pos-origin))
                rows = keys.setdefault(p.name, [])
                if rows and rotation.dot(rows[-1][1]) < 0:
                    rotation.negate()
                if step >= 0:
                    rows.append((frame, rotation.copy()))
                if child:
                    matrix = matrix @ rotation.to_matrix().to_4x4() @ relative
    created = []
    try:
        for name, rows in keys.items():
            if cyclic:
                # Remove residual drift after pre-roll. Keep the simulated
                # velocity at the seam by tapering a relative rotation.
                first, last = rows[0][1], rows[-1][1]
                correction = first @ last.inverted()
                size = min(len(rows)-1, max(1, round(rate*.18)))
                for j in range(1, size+1):
                    t = j/size
                    index = len(rows)-size-1+j
                    frame, q = rows[index]
                    # Quaternion.rotate converts through a matrix and can
                    # round small endpoint corrections away.
                    q = first.copy() if j == size else Quaternion().slerp(correction, t*t*(3-2*t)) @ q
                    if q.dot(rows[index-1][1]) < 0:
                        q.negate()
                    rows[index] = frame, q
            path = rig.pose.bones[name].path_from_id("rotation_quaternion")
            for axis in range(4):
                c = curves.new(path, index=axis)
                created.append(c)
                pts = c.keyframe_points
                pts.add(len(rows))
                pts.foreach_set("co", [x for frame, q in rows for x in (frame,q[axis])])
                pts.foreach_set("interpolation", [1]*len(rows))
                c.update()
        action["bp_clothing_bones_"+slot] = blueprint
    except Exception:
        for c in created:
            curves.remove(c)
        raise
    return True


def bake_equipped(action,rig,scene):
    from bp_assets.player_parts import SECONDARY_BONE_SLOTS
    for source in scene.objects:
        if source.type=="ARMATURE" and source.get("bp_slot") in SECONDARY_BONE_SLOTS:
            bake(action,rig,source,scene.render.fps/scene.render.fps_base)
