"""Resolve the clothing assets for the equipment that was actually assembled."""
import json
import struct

MODIFIER = "衣物惯性摆动"


def cloth_property(mod, key, default=None):
    tree = getattr(mod, "node_group", None)
    if hasattr(tree, "get") and key in tree:
        return tree[key]
    # Typed Geometry Nodes modifiers reject even get() for ID properties.
    if hasattr(mod, "properties"):
        return default
    return mod.get(key, default)


def is_cloth(mod):
    return mod.type == "NODES" and (cloth_property(mod, "bp_cloth_mesh") or
            (mod.node_group and mod.node_group.name.startswith("服装裙摆 · 物理网格位移")))


def exclude_saved_helpers(body, slot, doc, binary, garments):
    """Remove helpers already joined to an older Character, using its source vertex IDs."""
    import numpy as np
    from bp_garments.garment_binding import helper_sections
    helpers = helper_sections(doc,binary,garments)
    if not helpers:
        return 0
    tag = body.data.attributes.get("_BP_CLOTH_ID_"+slot.upper())
    if tag is None:
        raise ValueError(f"{slot} 缺少原始顶点编号，请用当前版本重新导出")
    values = np.empty(3*len(body.data.vertices),np.float32)
    tag.data.foreach_get("vector",values)
    ids = values[::3]
    mask = np.zeros(len(ids),bool)
    base = 0
    for i,p in enumerate(doc["meshes"][0]["primitives"]):
        count = doc["accessors"][p["attributes"]["POSITION"]]["count"]
        if i in helpers:
            mask |= (ids>base) & (ids<=base+count)
        base += count
    indices = np.flatnonzero(mask)
    if len(indices):
        label = f"原版布料辅助面 · {slot}"
        mod = body.modifiers.get(label)
        if mod is None:
            group = body.vertex_groups.new(name=label)
            group.add(indices.tolist(),1.,"REPLACE")
            mod = body.modifiers.new(label,"MASK")
            mod.vertex_group = group.name
            mod.invert_vertex_group = True
            body.modifiers.move(body.modifiers.find(label),0)
        print(f"{slot}：排除旧导出中的 {len(indices)} 个布料辅助顶点",flush=True)
    return len(indices)


def equipped_collisions(asset, doc, binary, rigs, parts, load):
    """Shared physics assets can reference calf joints trimmed from a short top."""
    from bp_character.face_surface import frames
    from bp_garments.garment_collision import collision_shapes
    owners, sources, missing, binds = {}, {}, set(), {}
    def resolve(bone):
        for slot in ("lower", "shoes", "upper", "underwear"):
            if slot not in rigs or not parts.get(slot) or bone not in rigs[slot].data.bones:
                continue
            if slot not in binds:
                names, matrices = frames(*load(parts[slot]))
                binds[slot] = dict(zip(names, matrices))
            if bone in binds[slot]:
                owners[bone] = rigs[slot]
                sources[bone] = slot
                return binds[slot][bone]
        missing.add(bone)
        return None
    shapes = list(collision_shapes(asset,doc,binary,resolve_missing=resolve))
    return shapes, owners, sources, sorted(missing)


def neutral_cloth_transforms(body):
    """Snapshot the customized T-pose before any preview action bends the legs."""
    import bpy
    import numpy as np
    from bp_assets.player_parts import COSTUME
    transforms = {}
    for rig in bpy.context.scene.objects:
        slot = rig.get("bp_slot")
        if rig.type != "ARMATURE" or slot not in COSTUME:
            continue
        to_body = body.matrix_world.inverted() @ rig.matrix_world
        to_arm = to_body.inverted()
        transforms[slot] = {
            p.name: np.asarray(to_body @ p.matrix @ p.bone.matrix_local.inverted() @ to_arm).copy()
            for p in rig.pose.bones}
    return transforms


def fitted_particles(native, transforms):
    """Apply the same normalized linear skinning as the Blender reference cage."""
    import numpy as np
    points = np.asarray(native.xyz, dtype=float)
    fitted = np.empty_like(points)
    if len(native.bones) != len(points):
        raise ValueError("裙摆物理顶点与骨骼绑定数不一致")
    for i, row in enumerate(native.bones):
        total = sum(w for _, w in row)
        if total <= 0:
            raise ValueError(f"裙摆物理顶点 {i} 缺少蒙皮权重")
        matrix = sum(transforms[name] * (w / total) for name, w in row)
        fitted[i] = matrix[:3, :3] @ points[i] + matrix[:3, 3]
    if not np.isfinite(fitted).all():
        raise ValueError("裙摆体型变换出现非有限坐标")
    return fitted


def cloth_skin(asset, slot, rigs, proxy, neutral=None):
    """Keep the original weights when a trimmed top shares leg joints with the lower body."""
    from dataclasses import replace
    rig = rigs[slot]
    names = {name for row in asset.bones for name, _ in row}
    if names.issubset(rig.data.bones.keys()):
        return rig, asset, fitted_particles(asset, neutral[slot]) if neutral and slot in neutral else None, {}
    bindings = {}
    for bone in proxy.pose.bones:
        for c in bone.constraints:
            if c.type == "CHILD_OF" and c.target and c.subtarget and not c.mute and c.influence == 1:
                bindings[c.target, c.subtarget] = bone.name
    sources, groups, transforms = {}, {}, {}
    for name in sorted(names):
        owner = next((key for key in (slot, "lower", "shoes", "upper", "underwear")
                      if key in rigs and (rigs[key], name) in bindings), None)
        if owner is None:
            raise ValueError(f"角色缺少布料蒙皮骨骼 {name}")
        if owner != slot:
            sources[name] = owner
        groups[name] = bindings[rigs[owner], name]
        if neutral:
            transforms[name] = neutral[owner][name]
    fitted = fitted_particles(asset, transforms) if neutral else None
    weights = [[(groups[name], w) for name, w in row] for row in asset.bones]
    return proxy, replace(asset, bones=weights), fitted, sources


def install(body, *, repair_saved=False, bake_action=False, cloth_shape=None):
    import bpy
    from bp_assets.paths import CACHE, PAK_DIR, umodel, warn
    from bp_assets.part_presets import extract
    from bp_assets.player_parts import COSTUME
    from bp_garments.garment_asset import config_mapping, read_clothing, read_override
    from bp_garments.garment_limits import CLOTH_VERSION, install_cloth
    from bp_garments.garment_binding import distinct_clothing, resolve_sections
    from bp_garments.garment_collision import boot_support
    from bp_character.face_surface import load

    scene = bpy.context.scene
    controls = scene.objects.get("Character Pose")
    bake_action = bake_action and controls and controls.animation_data and controls.animation_data.action
    parts = json.loads(scene.get("bp_part_meshes", "{}"))
    rigs = {o.get("bp_slot"):o for o in scene.objects if o.type=="ARMATURE" and o.get("bp_slot") in COSTUME}
    equipped = {slot:name for slot,name in parts.items() if slot in rigs and name}
    if not equipped:
        return
    folder = CACHE / "garment-physics"
    folder.mkdir(parents=True, exist_ok=True)
    exe = umodel()
    assets = extract(equipped.values(),folder,exe,PAK_DIR)
    skin = next(m for m in body.modifiers if m.type=="ARMATURE")
    def load_source(source):
        path = extract([source],folder,exe,PAK_DIR).get(source)
        return read_clothing(path) if path else []

    report = {}
    for slot,name in equipped.items():
        if name not in assets:
            report[slot] = {"mesh":name,"status":"缺少装备原始包"}
            continue
        status = report[slot] = {"mesh":name,"assets":[]}
        try:
            raw_garments = read_clothing(assets[name])
            garments = distinct_clothing(raw_garments)
            if len(garments) != len(raw_garments):
                status["shared_clothing_assets"] = [g.name for g in raw_garments]
            if not garments:
                status["status"] = "LOD0 无 NvCloth 布料"
                continue
            doc,binary = load(name)
            if repair_saved:
                status["excluded_helper_vertices"] = exclude_saved_helpers(body,slot,doc,binary,garments)
            collider_names = {g.collider for g in garments if g.collider}
            dependencies = collider_names | {g.override[0] for g in garments if g.override}
            physics = extract(dependencies,folder,exe,PAK_DIR) if dependencies else {}
            used = set()
            for index,g in enumerate(garments):
                item = {"asset":g.name,"physics_asset":g.collider}
                status["assets"].append(item)
                if g.override:
                    package, obj = g.override
                    item["config_asset"] = f"{package}.{obj}"
                    try:
                        if package not in physics:
                            raise ValueError(f"缺少外部配置 {package}")
                        g.config = read_override(physics[package],obj)
                    except (OSError,ValueError,KeyError,IndexError,struct.error) as exc:
                        item["error"] = str(exc)
                        warn(f"{name}/{g.name}：{exc}")
                        continue
                item["serialized_overrides"] = g.config
                label = MODIFIER if slot=="upper" and not index else f"{MODIFIER} · {slot} {index+1}"
                existing = body.modifiers.get(label)
                if (not bake_action and existing and cloth_property(existing, "bp_limits_version")==CLOTH_VERSION
                        and cloth_property(existing, "bp_clothing_asset")==g.name):
                    if not g.collider or cloth_property(existing, "bp_cloth_colliders",0)>0:
                        item["status"] = "已绑定"
                        item["parameter_mapping"] = config_mapping(g.config,cloth_property(existing, "bp_cloth_colliders",0)>0)
                        continue
                sections, recovered = resolve_sections(g,doc,binary,name,load_source)
                if recovered:
                    item["binding_source"] = recovered
                    print(f"{name}：已核对并恢复 {recovered} 的裙摆绑定",flush=True)
                indices = {s[0] for s in sections}
                if not indices or indices & used:
                    raise ValueError(f"{g.name} 的 LOD0 布料分区缺失或有歧义")
                used.update(indices)
                shapes, owners = [], {}
                if g.collider in physics:
                    shapes, owners, sources, missing = equipped_collisions(
                        physics[g.collider],doc,binary,rigs,parts,load)
                    if sources:
                        item["collision_bone_sources"] = sources
                    if missing:
                        item["missing_collision_bones"] = missing
                        warn(f"{name}：没有装备提供碰撞骨骼 {', '.join(missing)}，保留其余碰撞和布料")
                elif g.collider:
                    warn(f"{name}：缺少引用的碰撞资产 {g.collider}")
                native_shapes = shapes
                fit = (g.name, parts.get("shoes"), rigs[slot].data.bones)
                shapes = native_shapes + list(boot_support(*fit))
                item["parameter_mapping"] = config_mapping(g.config,bool(shapes))
                cloth_rig, bound, fitted, skin_sources = cloth_skin(g,slot,rigs,skin.object,cloth_shape)
                if skin_sources:
                    item["skin_bone_sources"] = skin_sources
                # Collision vertices remain in their source armature's bind space.
                if cloth_rig != rigs[slot]:
                    for bone, _, _ in shapes:
                        owners.setdefault(bone, rigs[slot])
                active = install_cloth(body,assets[name],slot,cloth_rig,skin,existing,label,shapes,bound,
                                       sections,f"bp_cloth_{slot}_{index}", fitted=fitted, owners=owners)
                if active and bake_action:
                    from bp_garments.garment_drape import bake_preview
                    preview_shapes = native_shapes + list(boot_support(*fit, baked=True))
                    bake_preview(body, body.modifiers[label], rigs[slot], g, preview_shapes, controls, scene, fitted=fitted, owners=owners)
                item.update(status="已绑定" if active else "布料分区已被服装装配移除",
                            sections=sorted(indices),particles=len(g.xyz),collision_shapes=len(shapes))
        except (ValueError, KeyError, IndexError, OSError, struct.error) as exc:
            warn(f"{name}：衣物物理读取失败：{exc}")
            status["error"] = str(exc)
    scene["bp_clothing_report"] = json.dumps(report,ensure_ascii=False)
    # A readable copy travels with the .blend and includes the original parameter values.
    title = "装备布料参数对照.json"
    text = next((t for t in bpy.data.texts if t.get("bp_clothing_report")),None)
    if text is None:
        text = bpy.data.texts.new(title)
        text["bp_clothing_report"] = True
    text.clear()
    text.write(json.dumps(report,ensure_ascii=False,indent=2))
    text.use_fake_user = True
    return report


def check_bridal_dance(body, scene):
    """Measure the evaluated sock/skirt surface intersections throughout the action."""
    import bpy
    import numpy as np
    from mathutils.bvhtree import BVHTree
    mod = body.modifiers.get(MODIFIER)
    if not mod or cloth_property(mod, "bp_cloth_mesh") != "SK_CH_F000_bdu_jun_000_01":
        raise ValueError("婚纱动作检查需要角色穿着 jun_000_01 婚纱")
    first, last = scene.frame_start, scene.frame_end
    hits = []
    try:
        for frame in range(first, last + 1):
            scene.frame_set(frame)
            mesh = body.evaluated_get(bpy.context.evaluated_depsgraph_get()).data
            mesh.calc_loop_triangles()
            slots = [m.name.partition(".")[0] if m else "" for m in mesh.materials]
            mesh_vertices = np.empty(len(mesh.vertices)*3, np.float32)
            mesh.vertices.foreach_get("co", mesh_vertices)
            points = mesh_vertices.reshape(-1,3)
            triangles = np.empty(len(mesh.loop_triangles)*3, np.int32)
            mesh.loop_triangles.foreach_get("vertices", triangles)
            triangles = triangles.reshape(-1,3)
            materials = np.empty(len(triangles), np.int32)
            mesh.loop_triangles.foreach_get("material_index", materials)
            surfaces = []
            for name in ("M_CH_F000_bdl_jun_000_01_socks", "M_CH_F000_bdu_jun_000_01_outer"):
                selected = triangles[np.isin(materials, [i for i,n in enumerate(slots) if n==name])]
                if not len(selected):
                    raise ValueError(f"动作检查缺少材质分区 {name}")
                indices, local = np.unique(selected.ravel(), return_inverse=True)
                coords = points[indices]
                if not np.isfinite(coords).all():
                    raise ValueError(f"第 {frame} 帧的衣物坐标无效")
                surfaces.append(BVHTree.FromPolygons(coords.tolist(),local.reshape(-1,3).tolist(),
                                                     all_triangles=True))
            intersections = surfaces[0].overlap(surfaces[1])
            if intersections:
                hits.append((frame,len(intersections)))
    finally:
        scene.frame_set(first)
    report = f"检查第 {first}–{last} 帧，其中 {len(hits)} 帧出现袜面与婚纱外层三角面相交。"
    marker_name = "婚纱检查 · 相交最多"
    marker = scene.timeline_markers.get(marker_name)
    if hits:
        frame, count = max(hits, key=lambda entry:entry[1])
        marker = marker or scene.timeline_markers.new(marker_name)
        marker.frame = frame
        report += f"相交最多的是第 {frame} 帧（{count} 对三角面）。"
    elif marker:
        scene.timeline_markers.remove(marker)
    scene["bp_bridal_contact_check"] = report
    print(report, flush=True)


def check_saved_cloth_motion(body, scene):
    """Evaluate the displayed garment against the same pose over the complete action."""
    import bpy
    import numpy as np
    mods = [m for m in body.modifiers if is_cloth(m) and m.show_viewport]
    if not mods:
        raise ValueError("当前角色没有可检查的布料绑定")
    def points(mesh):
        xyz = np.empty(3*len(mesh.vertices),np.float32)
        mesh.vertices.foreach_get("co",xyz)
        return xyz.reshape(-1,3)
    first,last = scene.frame_start,scene.frame_end
    peak = (0.,first)
    stretch = (1.,first)
    jump = (0.,first)
    previous = None
    samples = []
    # Keep the production modifier stack active throughout. Toggling cloth while
    # stepping the animation invalidates caches on some Blender versions.
    base = body.copy()
    try:
        for m in list(base.modifiers):
            if is_cloth(m):
                base.modifiers.remove(m)
        scene.collection.objects.link(base)
        base.hide_render = True
        graph = bpy.context.evaluated_depsgraph_get()
        for frame in range(first,last+1):
            scene.frame_set(frame)
            mesh = body.evaluated_get(graph).data
            bare = base.evaluated_get(graph).data
            a,b = points(mesh),points(bare)
            if a.shape!=b.shape or not len(a):
                raise ValueError(f"第 {frame} 帧的布料网格无法逐点比较")
            if previous is None:
                active = np.zeros(len(a),bool)
                for attr in mesh.attributes:
                    if attr.name.startswith("bp_cloth_") and attr.name.endswith("_weight"):
                        values = np.empty(len(a),np.float32)
                        attr.data.foreach_get("value",values)
                        active |= values>0
                if not active.any():
                    raise ValueError("动作检查缺少可见衣料的绑定权重")
                edges = np.empty(len(mesh.edges)*2,np.int32)
                mesh.edges.foreach_get("vertices",edges)
                edges = edges.reshape(-1,2)
                edges = edges[active[edges].any(axis=1)]
            transform = np.asarray(body.matrix_world.to_3x3()).T
            delta = (a[active]-b[active]) @ transform
            if not np.isfinite(delta).all():
                raise ValueError(f"第 {frame} 帧的布料出现无效坐标")
            displacement = float(np.linalg.norm(delta,axis=1).max())
            step = float(np.linalg.norm(delta-previous,axis=1).max()) if previous is not None else 0.
            peak = max(peak,(displacement,frame))
            jump = max(jump,(step,frame))
            previous = delta
            ref_len = np.linalg.norm((b[edges[:,0]]-b[edges[:,1]]) @ transform,axis=1)
            if frame == first:
                initial_len = ref_len.copy()
            valid = initial_len > .001
            initial_ratio = None
            if valid.any():
                pair = edges[valid]
                actual = np.linalg.norm((a[pair[:,0]]-a[pair[:,1]]) @ transform,axis=1)
                initial_ratio = float(np.percentile(actual/initial_len[valid],99))
            usable = ref_len>.001   # sub-millimetre seams give unstable length ratios
            p99 = None
            if usable.any():
                links = edges[usable]
                length = np.linalg.norm((a[links[:,0]]-a[links[:,1]]) @ transform,axis=1)
                p99 = float(np.percentile(length/ref_len[usable],99))
                stretch = max(stretch,(p99,frame))
            samples.append(dict(frame=frame,displacement_mm=round(displacement*1000,2),
                                step_mm=round(step*1000,2),edge_ratio_p99=p99,initial_ratio_p99=initial_ratio))
        message = (f"布料检查第 {first}–{last} 帧：相对蒙皮最大位移 {peak[0]*1000:.1f} mm"
                   f"（第 {peak[1]} 帧），相邻帧最大位移差 {jump[0]*1000:.1f} mm（第 {jump[1]} 帧），"
                   f"衣料边长比第 99 百分位峰值 {stretch[0]:.2f} 倍（第 {stretch[1]} 帧）。")
        print(message,flush=True)
        scene["bp_cloth_motion_check"] = message
        scene["bp_cloth_motion_frames"] = json.dumps(samples,separators=(",",":"))
        for name,(_,frame) in (("衣物检查 · 跳动最大",jump),("衣物检查 · 拉伸最大",stretch)):
            marker = scene.timeline_markers.get(name) or scene.timeline_markers.new(name)
            marker.frame = frame
    finally:
        bpy.data.objects.remove(base,do_unlink=True)
        scene.frame_set(first)


if __name__ == "__main__":
    import bpy
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from bp_garments.kimono_sleeves import bake_equipped
    scene = bpy.context.scene
    rig = scene.objects.get("Character Pose")
    repair = "--repair-saved-clothing" in sys.argv
    if not repair and rig and rig.animation_data and rig.animation_data.action:
        bake_equipped(rig.animation_data.action, rig, scene)
    body = scene.objects["Character"]
    report = install(body,repair_saved=repair, bake_action="--bake-garment-action" in sys.argv)
    if repair:
        for slot,result in (report or {}).items():
            if "error" in result or any("error" in item for item in result.get("assets",[])):
                raise ValueError(f"{slot} 衣物修复未完成：{result}")
    if "--save-garment-preview" in sys.argv:
        if not any(is_cloth(m) for m in body.modifiers):
            raise ValueError("此模型未找到可摆动的衣物分区")
        scene = bpy.context.scene
        scene.frame_set(scene.frame_start)
        if "--check-skirt-contact" in sys.argv:
            check_bridal_dance(body, scene)
        if "--check-cloth-motion" in sys.argv:
            check_saved_cloth_motion(body, scene)
        source_path = Path(bpy.data.filepath)
        import datetime
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        destination = source_path.with_stem(f"{source_path.stem}-衣物摆动-{stamp}")
        bpy.ops.wm.save_as_mainfile(filepath=str(destination))
