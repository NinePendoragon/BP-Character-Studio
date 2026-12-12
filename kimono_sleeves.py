"""Bake linear secondary bone chains from the equipped game animation blueprint."""
import json
import math



def solve_tip(parent, rest, predicted, colliders, radius, angle, planes=()):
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
        return parent+rest
    turn = rest.rotation_difference(direction)
    if turn.angle > angle:
        direction = Quaternion(turn.axis, angle) @ rest
    result = parent+direction.normalized()*rest.length
    # Shortening an overextended segment after contact can put it back across the plane.
    for point, normal in planes:
        if (result-point).dot(normal) < radius:
            required = min(rest.length, max(-rest.length, radius-(parent-point).dot(normal)))
            tangent = direction-normal*direction.dot(normal)
            if tangent.length > 1e-8:
                result = parent+normal*required+tangent.normalized()*math.sqrt(max(0.,rest.length_squared-required**2))
    return result


def bake(action, rig, source, fps):
    from mathutils import Matrix, Quaternion, Vector
    import bpy
    from garment_bones import linked_profile, chain_settings
    from paths import warn
    if source is None or not action.layers or action.frame_end <= action.frame_start:
        return False
    slot = source.get("bp_slot")
    scene = bpy.context.scene
    part = json.loads(scene.get("bp_part_packages","{}")).get(slot)
    mesh = json.loads(scene.get("bp_part_meshes","{}")).get(slot)
    if not part or not mesh:
        return False
    blueprint,profile,positions = linked_profile(part,mesh)
    if not profile:
        return False
    curves = action.layers[0].strips[0].channelbags[0].fcurves
    mount = Quaternion(source.get("bp_mount_rotation", (1.,0.,0.,0.)))
    branches = {}
    needed = set()
    def control(name):
        armature = source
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
        colliders = []
        scale = 1.
        if len(bones)>1:
            import numpy as np
            length = np.linalg.norm(positions[chain[1].name]-positions[root])
            if length>1e-6:
                scale = (bones[1].bone.head_local-bones[0].bone.head_local).length/length
        for name, start, end, radius in settings["colliders"]:
            driver = control(name)
            if driver is None:
                continue
            bind = (source.matrix_world @ source.data.bones[name].matrix_local).to_quaternion().inverted()
            bind = bind @ mount
            colliders.append((driver.name, bind @ Vector(start)*scale, bind @ Vector(end)*scale, radius*scale))
            needed.add(driver.name)
        planes = []
        for name, center, normal in settings.get("planes", ()):
            driver = control(name)
            if driver is None:
                warn(f"{blueprint}/{root} 缺少碰撞平面的驱动骨 {name}")
                continue
            local = (source.matrix_world @ source.data.bones[name].matrix_local).to_quaternion().inverted() @ mount
            planes.append((driver.name, local @ Vector(center)*scale, local @ Vector(normal)))
            needed.add(driver.name)
        needed.add(bones[0].name)
        tip = chain[-1].name
        bind_rotation = (source.matrix_world @ source.data.bones[tip].matrix_local).to_quaternion()
        direction = bind_rotation.inverted() @ mount @ Vector(settings["dummy_direction"][tip])
        per_joint = chain_settings(settings, [b.name for b in chain], positions)
        branches[bones[0].name] = (bones, settings, scale, colliders, direction.normalized(), per_joint, planes)
    if not branches:
        return False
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
    for tick in range(ticks+1):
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
                                math.radians(params["LimitAngle"]) if params["LimitAngle"]>0 else math.pi, contacts)
                state[p.name] = pos, old
                rotation = vector.rotation_difference(matrix.to_3x3().inverted() @ (pos-origin))
                rows = keys.setdefault(p.name, [])
                if rows and rotation.dot(rows[-1][1]) < 0:
                    rotation.negate()
                rows.append((frame, rotation.copy()))
                if child:
                    matrix = matrix @ rotation.to_matrix().to_4x4() @ relative
    created = []
    try:
        for name, rows in keys.items():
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
    from player_parts import SECONDARY_BONE_SLOTS
    for source in scene.objects:
        if source.type=="ARMATURE" and source.get("bp_slot") in SECONDARY_BONE_SLOTS:
            bake(action,rig,source,scene.render.fps/scene.render.fps_base)
