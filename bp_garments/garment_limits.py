"""Apply cooked UE cloth particles, render bindings and motion limits in Blender."""
import json
import numpy as np


def attachment_paths(points, triangles, fixed):
    """Shortest rest-surface route to a fixed particle in the same cloth island."""
    from heapq import heapify, heappop, heappush
    edges = np.unique(np.sort(triangles[:, [0,1,1,2,2,0]].reshape(-1,2),axis=1),axis=0)
    neighbours = [[] for _ in points]
    for (a,b),length in zip(edges,np.linalg.norm(points[edges[:,0]]-points[edges[:,1]],axis=1)):
        neighbours[a].append((b,length))
        neighbours[b].append((a,length))
    anchors = np.arange(len(points),dtype=np.int32)
    lengths = np.where(fixed,0.,np.inf)
    queue = [(0.,i) for i in np.flatnonzero(fixed)]
    heapify(queue)
    while queue:
        distance,i = heappop(queue)
        if distance != lengths[i]:
            continue
        for j,step in neighbours[i]:
            if distance+step < lengths[j]:
                lengths[j] = distance+step
                anchors[j] = anchors[i]
                heappush(queue,(lengths[j],j))
    # A detached island has no tether. Keep its motion-distance constraint.
    return anchors, np.where(np.isfinite(lengths),lengths,-1.).astype(np.float32)


def rest_self_distance(points, triangles, requested):
    """Limit Blender surface thickness to half the initial vertex/face clearance."""
    if requested <= 0:
        return 0.
    faces = points[triangles]
    lower,upper = faces.min(axis=1),faces.max(axis=1)
    gap = 2.*requested
    for i,point in enumerate(points):
        candidates = (np.all((lower <= point+gap) & (upper >= point-gap),axis=1)
                      & ~np.any(triangles==i,axis=1))
        if not np.any(candidates):
            continue
        a,b,c = faces[candidates].transpose(1,0,2)
        # The nearest point lies on an edge, or on the interior plane projection.
        normal = np.cross(b-a,c-a)
        normal_sq = np.einsum('ij,ij->i',normal,normal)
        inside = normal_sq > 1e-20
        for start,end in ((a,b),(b,c),(c,a)):
            edge,offset = end-start,point-start
            t = np.sum(offset*edge,axis=1)/np.maximum(np.sum(edge*edge,axis=1),1e-20)
            gap = min(gap,np.linalg.norm(offset-edge*np.clip(t,0,1)[:,None],axis=1).min())
            inside &= np.sum(np.cross(edge,offset)*normal,axis=1) >= 0
        if inside.any():
            height = np.abs(np.sum((point-a[inside])*normal[inside],axis=1))
            gap = min(gap,(height/np.sqrt(normal_sq[inside])).min())
    return gap*.5


def displacement_tree(reference, simulated, influences, namespace, particle_count, backstop, tether_strength=0.):
    import bpy
    tree = bpy.data.node_groups.new("服装裙摆 · 物理网格位移", "GeometryNodeTree")
    for io in ("INPUT","OUTPUT"):
        tree.interface.new_socket(name="Geometry", in_out=io, socket_type="NodeSocketGeometry")
    node, link = tree.nodes.new, tree.links.new
    def geometry(obj):
        n = node("GeometryNodeObjectInfo")
        n.transform_space = "RELATIVE"
        n.inputs["Object"].default_value = obj
        return n.outputs["Geometry"]
    def attr(name, kind):
        n = node("GeometryNodeInputNamedAttribute")
        n.data_type = kind
        n.inputs["Name"].default_value = name
        return n.outputs["Attribute"]
    def sample(geo, field, index):
        n = node("GeometryNodeSampleIndex")
        n.data_type, n.domain = "FLOAT_VECTOR", "POINT"
        for value,key in [(geo,"Geometry"),(field,"Value"),(index,"Index")]:
            link(value,n.inputs[key])
        return n.outputs["Value"]
    def vec(op,a,b=None):
        n = node("ShaderNodeVectorMath")
        n.operation = op
        link(a,n.inputs[0])
        if b is not None:
            link(b,n.inputs["Scale"] if op=="SCALE" else n.inputs[1])
        return n.outputs["Value" if op=="LENGTH" else "Vector"]
    def math_node(operation,a,b):
        n = node("ShaderNodeMath")
        n.operation = operation
        link(a,n.inputs[0])
        if isinstance(b,(float,int)):
            n.inputs[1].default_value = b
        else:
            link(b,n.inputs[1])
        return n.outputs[0]
    def within(point,center,radius):
        diff = vec("SUBTRACT",point,center)
        length = math_node("MINIMUM",vec("LENGTH",diff),radius)
        return vec("ADD",center,vec("SCALE",vec("NORMALIZE",diff),length))
    ref = geometry(reference)
    pos = node("GeometryNodeInputPosition").outputs[0]
    index = node("GeometryNodeInputIndex").outputs[0]
    radius = attr("bp_max_distance","FLOAT")
    displaced = within(sample(geometry(simulated),pos,index),pos,radius)
    if backstop:
        if hasattr(bpy.types, "FunctionNodeIntegerMath"):
            add = node("FunctionNodeIntegerMath")
            add.operation = "ADD"
            link(index,add.inputs[0])
            add.inputs[1].default_value = particle_count
            endpoint = add.outputs[0]
        else:
            # Blender 4.2. Indices of both particle layers must fit exactly in float32.
            if 2 * particle_count > 2**24:
                raise ValueError("Cloth particle indices exceed Blender 4.2 precision")
            endpoint = math_node("ADD",index,particle_count)
        normal = vec("NORMALIZE",vec("SUBTRACT",sample(ref,pos,endpoint),pos))
        center = vec("SUBTRACT",pos,vec("SCALE",normal,attr("bp_backstop_distance","FLOAT")))
        outward = vec("SUBTRACT",displaced,center)
        distance = vec("LENGTH",outward)
        direction = node("GeometryNodeSwitch")
        direction.input_type = "VECTOR"
        link(math_node("GREATER_THAN",distance,1e-8),direction.inputs["Switch"])
        link(normal,direction.inputs["False"])
        link(vec("NORMALIZE",outward),direction.inputs["True"])
        penetration = node("ShaderNodeMath")
        penetration.operation = "SUBTRACT"
        link(attr("bp_backstop_radius","FLOAT"),penetration.inputs[0])
        link(distance,penetration.inputs[1])
        correction = node("ShaderNodeMath")
        correction.operation = "MAXIMUM"
        link(penetration.outputs[0],correction.inputs[0])
        correction.inputs[1].default_value = 0
        applied = node("GeometryNodeSwitch")
        applied.input_type = "VECTOR"
        link(math_node("GREATER_THAN",radius,0),applied.inputs["Switch"])
        link(vec("SCALE",direction.outputs[0],correction.outputs[0]),applied.inputs["True"])
        displaced = vec("ADD",displaced,applied.outputs["Output"])
        displaced = within(displaced,pos,radius)
    if tether_strength>0:
        anchor = sample(ref,pos,attr("bp_tether_anchor","INT"))
        length = attr("bp_tether_length","FLOAT")
        # The reference pose must itself be reachable after body customization.
        reach = math_node("MAXIMUM",length,vec("LENGTH",vec("SUBTRACT",pos,anchor)))
        active = node("GeometryNodeSwitch")
        active.input_type = "VECTOR"
        link(math_node("GREATER_THAN",length,-0.5),active.inputs["Switch"])
        link(displaced,active.inputs["False"])
        target = within(displaced,anchor,reach)
        if tether_strength < 1.:
            mix = node("ShaderNodeVectorMath")
            mix.operation = "SCALE"
            link(vec("SUBTRACT",target,displaced),mix.inputs[0])
            mix.inputs["Scale"].default_value = tether_strength
            target = vec("ADD",displaced,mix.outputs[0])
        link(target,active.inputs["True"])
        displaced = active.outputs["Output"]
    # UE's cloth vertex factory offsets each particle along its own simulated
    # normal before barycentric interpolation. One triangle normal for all
    # three points makes thick layers jump at a fold shared by adjacent faces.
    deformed_ref = node("GeometryNodeSetPosition")
    link(ref,deformed_ref.inputs["Geometry"])
    link(displaced,deformed_ref.inputs["Position"])
    moved_geo = deformed_ref.outputs["Geometry"]
    point_normal = node("GeometryNodeInputNormal").outputs[0]
    total = None
    for k in range(influences):
        prefix = f"{namespace}_{k}_"
        weights = node("ShaderNodeSeparateXYZ")
        link(attr(prefix+"bary","FLOAT_VECTOR"),weights.inputs[0])
        distance = attr(prefix+"distance","FLOAT")
        terms = []
        for j in range(3):
            i = attr(prefix+str(j),"INT")
            motion = vec("SUBTRACT",sample(moved_geo,pos,i),sample(ref,pos,i))
            # Blender proxy faces have reversed winding after the UE conversion.
            normal_change = vec("SUBTRACT",sample(ref,point_normal,i),
                                sample(moved_geo,point_normal,i))
            shift = vec("ADD",motion,vec("SCALE",normal_change,distance))
            terms.append(vec("SCALE",shift,weights.outputs[j]))
        shift = vec("ADD",vec("ADD",terms[0],terms[1]),terms[2])
        movement = vec("SCALE",shift,attr(prefix+"weight","FLOAT"))
        total = movement if total is None else vec("ADD",total,movement)
    deform = node("GeometryNodeSetPosition")
    link(node("NodeGroupInput").outputs["Geometry"],deform.inputs["Geometry"])
    link(total,deform.inputs["Offset"])
    link(deform.outputs["Geometry"],node("NodeGroupOutput").inputs["Geometry"])
    return tree


def moving_frame_tree(reference, translation_factor):
    """Translate skinned input and colliders into the same moving solver frame."""
    import bpy
    tree = bpy.data.node_groups.new("布料 · 随动坐标系","GeometryNodeTree")
    tree.interface.new_socket(name="Geometry",in_out="INPUT",socket_type="NodeSocketGeometry")
    sign = tree.interface.new_socket(name="方向",in_out="INPUT",socket_type="NodeSocketFloat")
    sign.default_value = -1.
    tree.interface.new_socket(name="Geometry",in_out="OUTPUT",socket_type="NodeSocketGeometry")
    node,link = tree.nodes.new,tree.links.new
    inputs = node("NodeGroupInput")
    ref = node("GeometryNodeObjectInfo")
    ref.transform_space = "RELATIVE"
    ref.inputs["Object"].default_value = reference
    # Exclude the unconnected normal endpoints and all freely moving vertices.
    fixed = node("GeometryNodeInputNamedAttribute")
    fixed.data_type = "BOOLEAN"
    fixed.inputs["Name"].default_value = "bp_frame_pin"
    stats = node("GeometryNodeAttributeStatistic")
    stats.data_type,stats.domain = "FLOAT_VECTOR","POINT"
    link(ref.outputs["Geometry"],stats.inputs["Geometry"])
    link(fixed.outputs["Attribute"],stats.inputs["Selection"])
    link(node("GeometryNodeInputPosition").outputs[0],stats.inputs["Attribute"])
    translation = node("ShaderNodeVectorMath")
    translation.operation = "MULTIPLY"
    link(stats.outputs["Mean"],translation.inputs[0])
    translation.inputs[1].default_value = translation_factor
    direction = node("ShaderNodeVectorMath")
    direction.operation = "SCALE"
    link(translation.outputs[0],direction.inputs[0])
    link(inputs.outputs["方向"],direction.inputs["Scale"])
    transform = node("GeometryNodeTransform")
    link(inputs.outputs["Geometry"],transform.inputs["Geometry"])
    link(direction.outputs[0],transform.inputs["Translation"])
    link(transform.outputs["Geometry"],node("NodeGroupOutput").inputs["Geometry"])
    return tree,sign.identifier


CLOTH_VERSION = 10


def playback_limits(asset, scale, config):
    """Use the lining clearance to bound heavy low-inertia coats in Blender only."""
    limits = np.where(asset.inverse_masses == 0, 0., asset.maps[1] * (.01 * scale))
    radius = config.get("SelfCollisionRadius", 0.)
    if (radius <= 0 or config.get("GravityScale", 1.) < 1.5
            or np.max(config.get("LinearInertiaScale", 1.)) > .25
            or "_bdu_" not in getattr(asset, "name", "").lower()
            or not {2, 3}.issubset(asset.maps)):
        return limits
    # Same envelope as the dense Unity coat, with extra allowance for the
    # coarser cage's barycentric extrapolation at folds. Units here are cm.
    clearance = np.maximum(asset.maps[2] - asset.maps[3], 0.)
    cap = (.65 * radius + 1.1 * clearance) * (.01 * scale)
    return np.where(asset.maps[3] > 0, np.minimum(limits, cap), limits)


def near_static_band(distances_cm, inverse_mass):
    """Find predominantly skin-driven cages with a narrow mobile fringe."""
    # Blender's cloth solver cannot enforce per-particle MaxDistance during
    # integration. On layered linings most vertices move at most 0.1 mm.
    # Without a soft goal these vertices fall freely and tug the fringe before
    # the render modifier restores the actual distance limits.
    near = (inverse_mass > 0) & (distances_cm > 0) & (distances_cm <= .01001)
    if near.sum() * 2 <= len(near):
        return np.empty(0,dtype=int)
    return np.flatnonzero(near)


def tune_cloth(cloth, config):
    """Approximate the cooked dimensionless coefficients on Blender's angular springs."""
    settings = cloth.settings
    def coefficient(name, fallback):
        value = float(np.mean(config.get(name, fallback)))
        return float(np.clip(value, 0., 1.))

    def stiffness(name):
        return float(np.clip(config.get(name, {}).get("Stiffness", 1.), 0., 1.))

    if "VerticalConstraint" in config or "HorizontalConstraint" in config:
        # Blender has a common warp/weft stiffness. Preserve anisotropy in the
        # baked solver, and use the mean here to avoid bias towards either axis.
        stretch = (stiffness("HorizontalConstraint") + stiffness("VerticalConstraint")) / 2
        settings.tension_stiffness = settings.compression_stiffness = 15. + 45. * stretch
    if "BendConstraint" in config:
        settings.bending_stiffness = .5 + 3. * stiffness("BendConstraint")
    if "ShearConstraint" in config:
        settings.shear_stiffness = 5. + 15. * stiffness("ShearConstraint")
    if "Damping" in config:
        damp = coefficient("Damping", 0.)
        settings.tension_damping = settings.compression_damping = 5. + 10. * damp
        settings.shear_damping = 5. + 5. * damp
        settings.bending_damping = .5 + 1.5 * damp
    if "LinearDrag" in config:
        settings.air_damping = 1. + 5. * coefficient("LinearDrag", 0.)


def install_cloth(body, asset, slot, rig, skin, existing, label, collider, native, sections, namespace, *, fitted=None, owners=None):
    import bpy
    from bp_garments.garment_binding import legacy_indices
    from bp_garments.garment_collision import add_collisions
    xyz,faces,bindings = native.xyz,native.triangles,native.bones
    scale = float(body.get("bp_root_scale",1.))
    limits = scale*np.where(native.inverse_masses==0, 0., native.maps[1]*.01)
    config = native.config
    group_names = {n for row in bindings for n,_ in row}
    if not group_names.issubset(rig.data.bones.keys()):
        raise ValueError("布料引用的骨骼在装备骨架中缺失")
    tagged = body.data.attributes.get("_BP_CLOTH_ID_"+slot.upper())
    if tagged:
        coords = np.empty(len(body.data.vertices)*3,np.float32)
        tagged.data.foreach_get("vector",coords)
        source_ids = coords[::3].astype(int)-1
    matches = []
    for section,base,material,mapping in sections:
        points = mapping[0]
        if tagged:
            visible = np.flatnonzero((source_ids>=base)&(source_ids<base+len(points)))
            rows = source_ids[visible]-base
        else:
            slots = {i for i,m in enumerate(body.data.materials) if m and m.name.partition(".")[0]==material}
            candidates = {i for p in body.data.polygons if p.material_index in slots for i in p.vertices}
            visible,rows = legacy_indices(points,candidates,body.data.vertices)
        if len(visible):
            matches.append((visible,rows,mapping))
    if not matches:
        return False
    influences = max(item[2][-1].shape[1] for item in matches)
    backstop = 2 in native.maps and 3 in native.maps and np.any(native.maps[3]>0)
    mesh = bpy.data.meshes.new("裙摆 · 原始物理网格")
    mesh.from_pydata(xyz.tolist(),[],faces[:,::-1].tolist())
    mesh.update()
    mesh.attributes.new("bp_max_distance","FLOAT","POINT").data.foreach_set("value",limits)
    # Render mappings remain in game bind space. Only solver rest distances
    # use the neutral character shape, including non-uniform hip scaling.
    rest = xyz * scale if fitted is None else fitted
    anchors, lengths = attachment_paths(rest,faces,limits==0)
    mesh.attributes.new("bp_tether_anchor","INT","POINT").data.foreach_set("value",anchors)
    lengths = np.where(lengths<0,-1.,lengths*native.config.get("TetherLimit",1.))
    mesh.attributes.new("bp_tether_length","FLOAT","POINT").data.foreach_set("value",lengths)
    ref = bpy.data.objects.new("裙摆 · 蒙皮参考",mesh)
    bpy.context.scene.collection.objects.link(ref)
    ref.parent = body.parent
    ref.matrix_world = body.matrix_world.copy()
    groups = {n:ref.vertex_groups.new(name=n) for n in group_names}
    for i,binding in enumerate(bindings):
        for name,weight in binding:
            groups[name].add([i],weight,"REPLACE")
    pins = ref.vertex_groups.new(name="原版固定点")
    pins.add(np.flatnonzero(limits==0).tolist(),1.,"REPLACE")
    ref.modifiers.new("物理网格蒙皮","ARMATURE").object = rig
    sim = ref.copy()
    sim.name = "裙摆 · 布料求解"
    bpy.context.scene.collection.objects.link(sim)
    if backstop:
        # Skin both endpoints with the same weights to recover the animated native normal.
        ref.data = mesh.copy()
        ref.data.vertices.add(len(xyz))
        coords = np.vstack((xyz,xyz+native.normals))
        ref.data.vertices.foreach_set("co",coords.astype(np.float32).ravel())
        for i,binding in enumerate(bindings):
            for name,weight in binding:
                ref.vertex_groups[name].add([len(xyz)+i],weight,"REPLACE")
        for key,name in [(2,"bp_backstop_distance"),(3,"bp_backstop_radius")]:
            values = np.zeros(len(coords),np.float32)
            values[:len(xyz)] = native.maps[key]*.01*scale
            ref.data.attributes.new(name,"FLOAT","POINT").data.foreach_set("value",values)
        # Do not change the source distances on sim.data used by Unity.
        playback = playback_limits(native, scale, config)
        if np.any(playback < limits - 1e-6):
            ref.data.attributes.new("bp_native_limit","FLOAT","POINT").data.foreach_set(
                "value", np.pad(limits.astype(np.float32), (0, len(xyz))))
            ref.data.attributes["bp_max_distance"].data.foreach_set(
                "value", np.pad(playback.astype(np.float32), (0, len(xyz))))
        ref.data.update()
    sim["bp_nvcloth_config"] = json.dumps(config,ensure_ascii=False)
    sim["bp_clothing_asset"] = native.name
    mesh.attributes.new("bp_inverse_mass","FLOAT","POINT").data.foreach_set("value",native.inverse_masses)
    for key,values in native.maps.items():
        mesh.attributes.new(f"bp_ue_weight_map_{key}","FLOAT","POINT").data.foreach_set("value",values)
    inertia = np.asarray(config.get("LinearInertiaScale",(1.,1.,1.)))
    frame_tree = None
    if np.any(inertia!=1.) and np.any(limits==0):
        # The extended reference shares the first N particles with the solver.
        fixed = np.zeros(len(ref.data.vertices),dtype=bool)
        fixed[:len(xyz)] = limits==0
        ref.data.attributes.new("bp_frame_pin","BOOLEAN","POINT").data.foreach_set("value",fixed)
        frame_tree,sign = moving_frame_tree(ref,(1.-inertia).tolist())
        sim.modifiers.new("进入布料坐标系","NODES").node_group = frame_tree
    cloth = sim.modifiers.new("裙摆布料","CLOTH")
    tune_cloth(cloth, config)
    near = near_static_band(native.maps[1],native.inverse_masses)
    if len(near):
        # Keep the authored pin group and the VRC coefficient map untouched.
        goal = sim.vertex_groups.new(name="蒙皮衬层 · 柔性约束")
        goal.add(np.flatnonzero(limits==0).tolist(),1.,"REPLACE")
        goal.add(near.tolist(),.75,"REPLACE")
        cloth.settings.vertex_group_mass = goal.name
        sim["bp_near_static_count"] = len(near)
    else:
        cloth.settings.vertex_group_mass = pins.name
    cloth.settings.effector_weights.gravity = config.get("GravityScale",1.)
    radius = config.get("SelfCollisionRadius",0.)
    if radius>0 and config.get("SelfCollisionStiffness",0.)>0:
        bpy.context.view_layer.update()
        posed = ref.evaluated_get(bpy.context.evaluated_depsgraph_get())
        coords = np.empty(3*len(posed.data.vertices),np.float32)
        posed.data.vertices.foreach_get("co",coords)
        world = np.asarray(posed.matrix_world)
        points = coords.reshape(-1,3)[:len(xyz)] @ world[:3,:3].T
        distance = rest_self_distance(points if fitted is None else fitted,faces,radius*.01*scale)
        settings = cloth.collision_settings
        minimum = settings.bl_rna.properties["self_distance_min"].hard_min
        settings.use_self_collision = bool(distance > 0 and distance >= minimum)
        if settings.use_self_collision:
            settings.self_distance_min = distance
        sim["bp_self_distance_m"] = distance if settings.use_self_collision else 0.
        print(f"{native.name}：原版自碰撞 {radius:g} cm，按初始蒙皮面间距换算为 "
              f"{sim['bp_self_distance_m']*100:.3f} cm",flush=True)
        if len(native.self_indices):
            excluded = np.setdiff1d(np.arange(len(xyz)), native.self_indices)
            if len(excluded):
                group = sim.vertex_groups.new(name="原版排除自碰撞")
                group.add(excluded.tolist(),1.,"REPLACE")
                cloth.collision_settings.vertex_group_self_collisions = group.name
    scene = bpy.context.scene
    if "SolverFrequency" in config:
        fps = scene.render.fps / scene.render.fps_base
        cloth.settings.quality = max(1, round(config["SolverFrequency"] / fps))
    cloth.settings.use_dynamic_mesh = True
    cloth.point_cache.frame_end = max(250, bpy.context.scene.frame_end,
                                      max((int(a.frame_end)+1 for a in bpy.data.actions),default=250))
    cloth.collision_settings.use_collision = bool(collider)
    if collider:
        add_collisions(body,rig,collider,cloth,config,frame_tree,owners=owners)
    if frame_tree:
        restore = sim.modifiers.new("返回角色坐标系","NODES")
        restore.node_group = frame_tree
        from bp_lighting.blender_nodes import set_modifier_input
        set_modifier_input(restore, sign, 1.)
    for proxy in (sim,ref):
        proxy.hide_render = True
        proxy.hide_set(True)
    def write_attribute(name, kind, column, k, axis=None):
        dims = (len(body.data.vertices),3) if kind=="FLOAT_VECTOR" else (len(body.data.vertices),)
        data = np.zeros(dims,np.int32 if kind=="INT" else np.float32)
        for visible,rows,mapping in matches:
            src = mapping[column]
            if k<src.shape[1]:
                data[visible] = src[rows,k] if axis is None else src[rows,k,axis]
                if column==3:
                    data[visible] *= scale
        attribute = body.data.attributes.get(name) or body.data.attributes.new(name,kind,"POINT")
        attribute.data.foreach_set("vector" if kind=="FLOAT_VECTOR" else "value",data.ravel())
    for k in range(influences):
        prefix = f"{namespace}_{k}_"
        for j in range(3):
            write_attribute(prefix+str(j),"INT",1,k,j)
        write_attribute(prefix+"bary","FLOAT_VECTOR",2,k)
        write_attribute(prefix+"distance","FLOAT",3,k)
        write_attribute(prefix+"weight","FLOAT",4,k)
    mod = existing or body.modifiers.new(label,"NODES")
    previous_tree = mod.node_group
    previous_proxies = set()
    from bp_garments.garment_motion import cloth_property
    if previous_tree and (cloth_property(mod, "bp_cloth_mesh")
                          or previous_tree.name.startswith("服装裙摆 · 物理网格位移")):
        for node in previous_tree.nodes:
            if node.bl_idname == "GeometryNodeObjectInfo":
                obj = node.inputs["Object"].default_value
                if obj and obj.name.startswith(("裙摆 · 蒙皮参考", "裙摆 · 布料求解")):
                    previous_proxies.add(obj)
    mod.node_group = displacement_tree(ref,sim,influences,namespace,len(xyz),backstop,
                                       tether_strength=config.get("TetherStiffness",1.))
    if previous_tree and not previous_tree.users:
        bpy.data.node_groups.remove(previous_tree)
        for proxy in previous_proxies:
            if proxy.users == len(proxy.users_collection):
                data = proxy.data
                bpy.data.objects.remove(proxy, do_unlink=True)
                if not data.users:
                    bpy.data.meshes.remove(data)
    # Blender rebuilds modifier ID properties from the node interface on load.
    # The tree itself survives save/reopen, including on localized installations.
    owners_to_tag = (mod.node_group,) if hasattr(mod, "properties") else (mod.node_group, mod)
    for owner in owners_to_tag:
        owner["bp_limits_version"] = CLOTH_VERSION
        owner["bp_clothing_asset"] = native.name
        owner["bp_cloth_slot"] = slot
        owner["bp_cloth_mesh"] = asset.stem
        owner["bp_cloth_colliders"] = len(collider)
    body.modifiers.move(body.modifiers.find(mod.name),body.modifiers.find(skin.name)+1)
    print(f"服装裙摆：{sum(len(v) for v,_,_ in matches)} 个可见顶点使用原始绑定，{len(xyz)} 个物理顶点，"
          f"{sum(limits==0)} 个固定点，{len(collider)} 个装备碰撞形状", flush=True)
    return True
