"""Integrate cooked cloth particles in animated skin space for a single action."""
import numpy as np


def normals(points, faces):
    a,b,c = points[faces].transpose(1,0,2)
    normal = np.cross(b-a,c-a)
    result = np.zeros_like(points)
    for j in range(3):
        np.add.at(result,faces[:,j],normal)
    return result/np.maximum(np.linalg.norm(result,axis=1,keepdims=True),1e-12)


def close_loop(output, reference, shapes, fps):
    """Use an idle tail to absorb residual drift instead of snapping on the last key."""
    span = 0
    for i in range(2, min(len(output), round(fps) + 1) + 1):
        if np.max(np.abs(reference[-i] - reference[0])) > 1.e-5:
            break
        if any(not np.allclose(h[-i], h[0], atol=1.e-5) or
               not np.allclose(n[-i], n[0], atol=1.e-5) for n,h,_,_ in shapes):
            break
        span += 1
    # Interpolate only while both the skin and obstacles are stationary.
    # Interior keys remain on the original side of each supporting plane.
    if span > 1:
        target = output[0] - reference[0]
        for frame in range(len(output)-span, len(output)-1):
            t = (frame - len(output) + span + 1) / span
            x = output[frame]
            shift = (reference[frame] + target - x) * (t*t*(3.-2.*t))
            for planes, heights, lower, upper in shapes:
                end = x + shift
                ids = np.flatnonzero(np.all((np.maximum(x,end) >= lower[frame]) &
                                             (np.minimum(x,end) <= upper[frame]),axis=1))
                if not len(ids):
                    continue
                n = planes[frame]
                signed = x[ids] @ n.T - heights[frame]
                side = np.argmax(signed,axis=1)
                gap = signed[np.arange(len(ids)),side]
                toward = -np.sum(shift[ids]*n[side],axis=1)
                blocked = toward > np.maximum(gap,0.)
                shift[ids[blocked]] *= (np.maximum(gap[blocked],0.) / toward[blocked])[:,None]
            x += shift
    output[-1] = output[0] + reference[-1]-reference[0]


def settle_contacts(output, reference, shapes, motion, fixed, clearance, threshold):
    """Round fast slides around convex obstacles in skin space, preserving contact."""
    if not shapes or len(output) < 4:
        return
    moving = np.array([np.linalg.norm((b-a)-(rb-ra),axis=1).max()
                       for a,b,ra,rb in zip(output,output[1:],reference,reference[1:])])
    impacts = np.flatnonzero(moving>threshold)
    if not len(impacts):
        return
    frames = sorted({f for i in impacts for f in range(max(1,i-2),min(i+4,len(output)-1))})
    for _ in range(5):
        offsets = {i:output[i]-reference[i] for f in frames for i in (f-1,f,f+1)}
        for frame in frames:
            skin = reference[frame]
            x = output[frame]
            end = x + .25*(offsets[frame-1] + offsets[frame+1] - 2*offsets[frame])
            for planes, heights, lower, upper in shapes:
                ids = np.flatnonzero((~fixed) & np.all((end>=lower[frame]-clearance) &
                                                       (end<=upper[frame]+clearance),axis=1))
                if not len(ids):
                    continue
                n = planes[frame]
                signed = end[ids] @ n.T - heights[frame]
                side = np.argmax(signed,axis=1)
                depth = clearance - signed[np.arange(len(ids)),side]
                end[ids] += np.maximum(0.,depth)[:,None]*n[side]
            valid = (~fixed) & (np.linalg.norm(end-skin,axis=1)<=motion)
            # A second collider can push a vertex back through the first.
            # Reject the change if it worsens any existing contact.
            for planes, heights, lower, upper in shapes:
                ids = np.flatnonzero(valid & np.all((end>=lower[frame]-clearance) &
                                                   (end<=upper[frame]+clearance),axis=1))
                if len(ids):
                    n, h = planes[frame].T, heights[frame]
                    gap = (end[ids] @ n - h).max(axis=1)
                    prior = (x[ids] @ n - h).max(axis=1)
                    valid[ids] &= gap >= np.minimum(clearance,prior)-1.e-8
            x[valid] = end[valid]


def simulate(reference, asset, config, shapes, scale, fps, *, fitted=None):
    """shapes holds animated outward convex planes, offsets and world bounds."""
    from bp_garments.garment_limits import attachment_paths, playback_limits
    reference = np.asarray(reference,dtype=float)
    faces = asset.triangles
    inv = asset.inverse_masses
    motion = asset.maps[1]*.01*scale
    soft_limit = playback_limits(asset, scale, config)
    coat = np.any(soft_limit < motion - 1e-6)
    fixed = (inv==0)|(motion==0)
    mass = np.where(fixed,0.,inv)
    neutral = asset.xyz * scale if fitted is None else fitted
    anchors,length = attachment_paths(neutral,faces,fixed)
    length = np.where(length<0,-1.,length*config.get("TetherLimit",1.))
    pairs = {}
    bend = []
    for face in faces:
        for j in range(3):
            edge = tuple(sorted((face[j],face[(j+1)%3])))
            if edge in pairs:
                bend.append((pairs[edge],face[(j+2)%3]))
            else:
                pairs[edge] = face[(j+2)%3]
    edges = np.array(list(pairs)+bend,dtype=int)
    left,right = edges.T
    rest = np.linalg.norm(neutral[left]-neutral[right],axis=1)
    horizontal = config.get("HorizontalConstraint",{}).get("Stiffness",1.)
    vertical = config.get("VerticalConstraint",{}).get("Stiffness",1.)
    vertical_part = np.abs(neutral[left,2]-neutral[right,2])/np.maximum(rest,1e-12)
    strength = horizontal+(vertical-horizontal)*vertical_part
    strength[len(pairs):] = config.get("BendConstraint",{}).get("Stiffness",1.)
    movable = mass[left]+mass[right]>0
    left,right,rest,strength = (a[movable] for a in (left,right,rest,strength))
    share = mass[left]/(mass[left]+mass[right])
    batches = []
    occupied = []
    for edge,(a,b) in enumerate(zip(left,right)):
        for indices,used in zip(batches,occupied):
            if a not in used and b not in used:
                break
        else:
            indices,used = [],set()
            batches.append(indices)
            occupied.append(used)
        indices.append(edge)
        used.update((a,b))
    batches = [np.asarray(batch) for batch in batches]
    steps = max(1,round(config.get("SolverFrequency",300.)/fps))
    dt = 1./(fps*steps)
    strength = 1.-(1.-np.clip(strength,0.,1.))**(config.get("StiffnessFrequency",100.)*dt)
    # UE's Nv adapter maps the exported damping/drag onto a 10 Hz reference.
    retention = (1.-np.clip(config.get("Damping",(0.,0.,0.)),0.,1.))**(10.*dt)
    # Drag acts on motion relative to the animated skin, not its world position.
    drag = np.clip(config.get("LinearDrag", (0.,0.,0.)), 0., 1.)
    retention = retention * (1. - drag)**(10.*dt)
    inertia = np.asarray(config.get("LinearInertiaScale",(1.,1.,1.)))
    gravity = np.array([0.,0.,-9.81])*config.get("GravityScale",1.)
    clearance = config.get("CollisionThickness",0.)*.01*scale
    stop_dist = asset.maps.get(2,np.zeros_like(inv))*.01*scale
    stop_rad = asset.maps.get(3,np.zeros_like(inv))*.01*scale
    def cap(points,centres,radii):
        d = points-centres
        ratio = radii/np.maximum(np.linalg.norm(d,axis=1),1e-12)
        return centres+d*np.minimum(1.,ratio)[:,None]
    def project(x,skin,norm,contacts):
        for batch in batches:
            a,b = left[batch],right[batch]
            delta = x[b]-x[a]
            magnitude = np.linalg.norm(delta,axis=1)
            change = delta*(strength[batch]*(magnitude-rest[batch])/np.maximum(magnitude,1e-12))[:,None]
            x[a] += change*share[batch,None]
            x[b] -= change*(1-share[batch,None])
        reach = np.maximum(length,np.linalg.norm(skin-skin[anchors],axis=1))
        tether = cap(x,skin[anchors],reach)
        x += (tether-x)*np.where(length<0,0.,config.get("TetherStiffness",1.))[:,None]
        center = skin-stop_dist[:,None]*norm
        d = x-center
        dist = np.linalg.norm(d,axis=1)
        direction = np.where((dist>1e-12)[:,None],d/np.maximum(dist[:,None],1e-12),norm)
        x += direction*np.maximum(0.,stop_rad-dist)[:,None]
        if coat:
            x[:] = cap(x, skin, soft_limit)
        before_contact = x.copy()
        for n,h,lo,hi in contacts:
            ids = np.flatnonzero((~fixed)&np.all((x>=lo-clearance)&(x<=hi+clearance),axis=1))
            if not len(ids):
                continue
            signed = x[ids]@n.T-h
            side = np.argmax(signed,axis=1)
            depth = clearance-signed[np.arange(len(ids)),side]
            inside = depth>0
            if inside.any():
                hit = ids[inside]
                facing = norm[hit]@n.T
                travel = np.min(np.where(facing>1e-6,(clearance-signed[inside])
                                         /np.maximum(facing,1e-6),np.inf),axis=1)
                correction = n[side[inside]]*depth[inside,None]
                # A grazing or inverted cloth normal can exit on the opposite
                # side of the limb. Prefer it only for nearby, aligned contacts.
                outward = np.isfinite(travel) & (travel <= 1.25*depth[inside])
                correction[outward] = norm[hit[outward]]*travel[outward,None]
                x[hit] += correction
        depenetration = x-before_contact
        x[:] = cap(x,skin,motion)
        x[fixed] = skin[fixed]
        return depenetration
    state = reference[0].copy()
    vel = np.zeros_like(state)
    prev_skin = reference[0]
    prev_step = np.zeros_like(state)
    output = np.empty_like(reference)
    cycle = np.max(np.abs(reference[-1]-reference[0])) < 1e-5 and len(reference)>2
    frames = list(range(len(reference)))
    if cycle:
        frames = list(range(len(reference)-1)) + frames
    previous = 0
    for frame in [0]*max(1,round(fps)) + frames:
        posed = reference[frame]
        n0,n1 = normals(prev_skin,faces),normals(posed,faces)
        step = (posed-prev_skin)/steps
        for tick in range(steps):
            alpha = (tick+1)/steps
            skin = prev_skin+(tick+1)*step
            norm = n0+(n1-n0)*alpha
            norm /= np.maximum(np.linalg.norm(norm,axis=1,keepdims=True),1e-12)
            contacts = []
            for planes,offsets,lower,upper in shapes:
                n = planes[previous]+alpha*(planes[frame]-planes[previous])
                h = offsets[previous]+alpha*(offsets[frame]-offsets[previous])
                size = np.maximum(np.linalg.norm(n,axis=1),1e-12)
                contacts.append((n/size[:,None],h/size, np.minimum(lower[previous],lower[frame]),
                                 np.maximum(upper[previous],upper[frame])))
            old = state.copy()
            state += step + vel*retention-inertia*(step-prev_step)+gravity*dt*dt
            depenetration = project(state,skin,norm,contacts)
            vel = state-old-step
            collision_normal = depenetration/np.maximum(np.linalg.norm(depenetration,axis=1,keepdims=True),1e-12)
            vel -= collision_normal*np.sum(vel*collision_normal,axis=1,keepdims=True)
            vel[fixed] = 0.
            prev_step = step
        output[frame] = state
        prev_skin = posed
        previous = frame
    if coat and len(output) > 2:
        # Filter secondary motion in skin space, never the character's action.
        # Bound the smoothing step by the supporting plane of each nearby
        # collider so an existing contact cannot be pulled through the leg.
        offsets = output - reference
        for frame in range(0 if cycle else 1, len(output)-1):
            prev = frame-1 if frame else len(output)-2
            shift = .25*(offsets[prev] + offsets[frame+1] - 2.*offsets[frame])
            x = output[frame]
            blend = np.ones(len(x))
            for planes, heights, lower, upper in shapes:
                end = x + shift
                ids = np.flatnonzero((~fixed)&np.all((np.maximum(x,end)>=lower[frame]) &
                                                      (np.minimum(x,end)<=upper[frame]), axis=1))
                if not ids.size:
                    continue
                n = planes[frame]
                signed = x[ids] @ n.T - heights[frame]
                side = np.argmax(signed, axis=1)
                depth = signed[np.arange(len(ids)),side]
                toward = -np.sum(shift[ids]*n[side],axis=1)
                blend[ids] = np.minimum(blend[ids], np.where(toward>0,
                    np.maximum(0.,depth)/np.maximum(toward,1e-12),1.))
            x[~fixed] += shift[~fixed]*blend[~fixed,None]
        # A zero-inertia lining that slides more than its collision diameter
        # in one sample can flip to the other side of the calf in a deep bend.
        if not inertia.any():
            diameter = .02 * scale * config["SelfCollisionRadius"]
            settle_contacts(output, reference, shapes, motion, fixed, clearance, diameter)
    if cycle:
        close_loop(output,reference,shapes,fps)
    return output


def animated_planes(vertices, faces, transforms):
    """Transform the convex hull planes, including non-uniform bone scaling."""
    vertices = np.asarray(vertices)
    triangles = np.array([face[:3] for face in faces])
    a,b,c = vertices[triangles].transpose(1,0,2)
    normal = np.cross(b-a,c-a)
    valid = np.linalg.norm(normal,axis=1)>1e-12
    normal,a = normal[valid],a[valid]
    normal /= np.linalg.norm(normal,axis=1,keepdims=True)
    constant = np.sum(normal*a,axis=1)
    _,keep = np.unique(np.round(np.c_[normal,constant],7),axis=0,return_index=True)
    linear = transforms[:,:3,:3]
    translate = transforms[:,:3,3]
    posed_normal = normal[keep] @ np.linalg.inv(linear)
    posed_constant = constant[keep] + (posed_normal*translate[:,None,:]).sum(2)
    size = np.linalg.norm(posed_normal,axis=2)
    posed = vertices @ linear.transpose(0,2,1) + translate[:,None,:]
    return posed_normal/size[:,:,None],posed_constant/size,posed.min(1),posed.max(1)


def bake_preview(body, modifier, rig, asset, shapes, controls, scene, *, fitted=None, owners=None):
    """Embed the selected action's particle path in the preview, keeping live cloth available."""
    import bpy
    import hashlib

    action = controls.animation_data.action
    first,last = scene.frame_start,scene.frame_end
    tree = modifier.node_group
    geometries = [n for n in tree.nodes if n.bl_idname=="GeometryNodeObjectInfo"]
    def source(prefix):
        return next(n for n in geometries if n.inputs["Object"].default_value.name.startswith(prefix))
    ref = source("裙摆 · 蒙皮参考").inputs["Object"].default_value
    live = source("裙摆 · 布料求解")
    count = len(asset.xyz)
    reference = []
    inverse_world = []
    transforms = {bone:[] for bone,_,_ in shapes}
    frame_before = scene.frame_current
    graph = bpy.context.evaluated_depsgraph_get()
    try:
        for frame in range(first,last+1):
            scene.frame_set(frame)
            ref_eval = ref.evaluated_get(graph)
            world = np.asarray(ref_eval.matrix_world).copy()
            inverse_world.append(np.linalg.inv(world))
            coords = np.empty(3*len(ref_eval.data.vertices),dtype=np.float32)
            ref_eval.data.vertices.foreach_get("co",coords)
            reference.append(coords.reshape(-1,3)[:count] @ world[:3,:3].T + world[:3,3])
            spaces = {}
            for bone,matrices in transforms.items():
                owner = (owners or {}).get(bone,rig)
                if owner not in spaces:
                    arm = owner.evaluated_get(graph)
                    arm_world = np.asarray(arm.matrix_world).copy()
                    spaces[owner] = arm, arm_world, np.linalg.solve(arm_world,world)
                arm, arm_world, to_arm = spaces[owner]
                pose = arm.pose.bones[bone]
                deform = pose.matrix @ pose.bone.matrix_local.inverted()
                matrices.append(arm_world @ np.asarray(deform) @ to_arm)
    finally:
        scene.frame_set(frame_before)
    planes = [animated_planes(v,faces,np.asarray(transforms[bone])) for bone,v,faces in shapes]
    path = simulate(reference,asset,asset.config,planes,float(body.get("bp_root_scale",1.)),
                    scene.render.fps/scene.render.fps_base, fitted=fitted)
    if not np.isfinite(path).all():
        raise ValueError(f"{asset.name} 动作布料出现非有限坐标")
    local = np.asarray(inverse_world)
    path = path @ local[:,:3,:3].transpose(0,2,1) + local[:,None,:3,3]
    mesh = bpy.data.meshes.new("动作布料轨迹")
    mesh.from_pydata(path[0].tolist(),[],asset.triangles[:,::-1].tolist())
    mesh.update()
    proxy = bpy.data.objects.new(f"裙摆 · {action.name}",mesh)
    scene.collection.objects.link(proxy)
    proxy.parent = ref.parent
    proxy.matrix_world = ref.matrix_world.copy()
    proxy.hide_render = True
    proxy.hide_set(True)
    first_key = proxy.shape_key_add(name=f"第 {first} 帧",from_mix=False)
    keys = mesh.shape_keys
    keys.use_relative = False
    first_key.interpolation = "KEY_LINEAR"
    for frame,coordinates in enumerate(path[1:],first+1):
        key = proxy.shape_key_add(name=f"第 {frame} 帧",from_mix=False)
        key.interpolation = "KEY_LINEAR"
        key.data.foreach_set("co",coordinates.astype(np.float32).ravel())
    if len(path)>1:
        spacing = keys.key_blocks[1].frame-first_key.frame
        keys.driver_add("eval_time").driver.expression = f"{first_key.frame}+{spacing}*(frame-{first})"

    # Missing action properties resolve to zero when switching to another clip.
    prop = "bp_drape_"+hashlib.sha1(action.name.encode()).hexdigest()[:12]
    action[prop] = 1
    baked = tree.nodes.new("GeometryNodeObjectInfo")
    baked.transform_space = "RELATIVE"
    baked.inputs["Object"].default_value = proxy
    switch = tree.nodes.new("GeometryNodeSwitch")
    switch.input_type = "GEOMETRY"
    consumers = [link.to_socket for link in live.outputs["Geometry"].links]
    tree.links.new(live.outputs["Geometry"],switch.inputs["False"])
    tree.links.new(baked.outputs["Geometry"],switch.inputs["True"])
    for target in consumers:
        tree.links.new(switch.outputs[0],target)
    # The live cage needs a firmer bound. In a baked clip the contact solver
    # can exceed that soft bound to clear a leg, up to the original distance.
    if "bp_native_limit" in ref.data.attributes:
        live_radius = next(n for n in tree.nodes if n.bl_idname=="GeometryNodeInputNamedAttribute"
                           and n.inputs["Name"].default_value=="bp_max_distance")
        native = tree.nodes.new("GeometryNodeInputNamedAttribute")
        native.data_type = "FLOAT"
        native.inputs["Name"].default_value = "bp_native_limit"
        choose = tree.nodes.new("GeometryNodeSwitch")
        choose.input_type = "FLOAT"
        radius = live_radius.outputs["Attribute"]
        for socket in [edge.to_socket for edge in radius.links]:
            tree.links.new(choose.outputs[0],socket)
        tree.links.new(radius,choose.inputs["False"])
        tree.links.new(native.outputs["Attribute"],choose.inputs["True"])
        # One driver controls both switches via a common boolean input.
        enabled = tree.nodes.new("FunctionNodeInputBool")
        tree.links.new(enabled.outputs[0],choose.inputs["Switch"])
        tree.links.new(enabled.outputs[0],switch.inputs["Switch"])
        driver = enabled.driver_add("boolean").driver
    else:
        driver = switch.inputs["Switch"].driver_add("default_value").driver
    active = driver.variables.new()
    active.name = "active_clip"
    active.type = "SINGLE_PROP"
    target = active.targets[0]
    target.id = controls
    target.data_path = f'animation_data.action["{prop}"]'
    target.use_fallback_value = True
    target.fallback_value = 0
    driver.expression = f"active_clip and {first} <= frame <= {last}"
    print(f"{asset.name}：{action.name} 第 {first}–{last} 帧的衣物轨迹已写入预览",flush=True)
