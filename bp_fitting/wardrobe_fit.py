"""Fit accessories and original stocking meshes in the undeformed bind pose."""
import json

from bp_fitting import HIP, THIGH
from bp_fitting.cuffs import _cuff_patch, _install_cuff, _match_cuff, _smooth_cuff
from bp_fitting.legs import (_bare_toes, _can_bind, _clean_leg, _fit_ring, _hide_faces, _host_leg,
                             _leg_object, _restore_legs, _sock_hidden, _weighted_piece)
from bp_fitting.tights import _abdomen, _bisect_crotch, _native_tights, _single_waist, _waist_mask
from bp_fitting.trim import _boot_cut, _sections, _trim_faces
from bp_fitting.surfaces import (LegSurface, surface, _leg_details, _leg_panels, _matching_uvs,
                                 _project, _split_cuff, _within_hem)
from bp_fitting.waist import (_boundary, _leg_opening, _relax_waist, _split_opening,
                              _stitch_waist, _waist)


def trim_ear(objects, side):
    import bmesh
    import bpy
    sign = 1 if side == "L" else -1   # character faces -Y
    count = 0
    for obj in list(objects):
        if obj.type != "MESH" or any(c.name.startswith("glTF_not_exported") for c in obj.users_collection):
            continue
        mesh = obj.data
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            opposite = [v for v in bm.verts if sign * (obj.matrix_world @ v.co).x < 0]
            bmesh.ops.delete(bm, geom=opposite, context="VERTS")
            if not bm.faces:
                bpy.data.objects.remove(obj, do_unlink=True)
                continue
            bm.to_mesh(mesh)
            mesh.update()
            count += len(mesh.vertices)
        finally:
            bm.free()
    if not count:
        raise ValueError("所选耳饰没有这一侧的网格，请更换款式")
    return count


def donor(key, appearance, cache, exe, pak):
    """Resolve the real mesh through the CP, including parts with an unrelated filename."""
    from character import export_mesh_package
    from bp_assets.player_parts import saved_packages, read_part_table, read_part, MAIN_TABLE
    from bp_assets.part_presets import extract
    table = extract([MAIN_TABLE], cache/"body-shape", exe, pak)[MAIN_TABLE]
    slot = {"bdu": "upper", "glv": "gloves"}.get(key[:3], "lower")
    cp = saved_packages(read_part_table(table), dict(appearance, **{slot: {"parts_name": key}}), [slot])[slot]
    asset = extract([cp], cache/"part-presets", exe, pak)[cp]
    part = read_part(asset)
    ref = part.meshes[part.default].split(".")[0]
    path = cache / (ref.lstrip("/") + ".gltf")
    if not path.is_file():
        export_mesh_package(exe, cache, pak, ref)
    if not path.is_file():
        raise ValueError(f"没有可用于换袜的网格 {key}")
    return path


def detached_tights(appearance):
    """Only a continuous hip shell replaces the saved inner layer.

    The drs_002 dresses have two separate open legs and sewn-in shorts.
    Their shorts must stay in place even when a leg changes.
    """
    from wardrobe import JOINED_SOCKS
    custom = appearance.get("studio_socks")
    if not custom or appearance.get("gender") != 1:
        return None
    if all(part.get("parts_name") in JOINED_SOCKS for part in custom.values()):
        return None
    for slot in ("upper", "lower"):
        key = (appearance.get(slot) or {}).get("parts_name")
        if key in JOINED_SOCKS:
            return None if key.startswith("bdu_drs_002_") else slot
    return None


def extend_stockings(appearance):
    """Use the garment's own hem unless extension was explicitly saved."""
    return appearance.get("studio_extend_socks") is True


def stocking_height(top, extend):
    return max(top, HIP) if extend and top >= THIGH else top


def _extend_insert(inserts, sign, seam, fabric, sock, tights=False):
    """Some dresses finish the thigh on the inner garment, above the bare-leg ring."""
    for mesh, roles, world in inserts:
        # On a fitted waist all remaining skin belongs to the open leg,
        # including cut triangles that touch the centre or reach above 1.02.
        fitted = mesh.attributes.get("bp_stocking_waist") is not None
        if fitted and tights:
            continue
        triangles = {f.index: [world[i] for i in f.vertices] for f in mesh.polygons
                     if roles.get(f.material_index) == "skin"
                     and (fitted or all(sign * world[i].x > 0 for i in f.vertices))}
        panel = set(triangles) if fitted else _leg_panels(triangles, seam)
        if not panel:
            continue
        if tights:
            # Some outfits end at the upper thigh. Their continuous crotch
            # surface is part of the inner garment, not the leg mesh.
            for face in mesh.polygons:
                if roles.get(face.material_index) != "bridge":
                    continue
                points = [world[i] for i in face.vertices]
                if sign * sum(p.x for p in points) > 0:
                    triangles[face.index] = points
                    panel.add(face.index)
        index = mesh.materials.find(fabric.name)
        if index == -1:
            mesh.materials.append(fabric)
            index = len(mesh.materials) - 1
        coords = mesh.uv_layers.active.data
        for i in panel:
            face = mesh.polygons[i]
            face.material_index = index
            _project(sock, triangles[i], coords, face.loop_indices, HIP, fill=not tights, clamp=tights, bridge=tights)
        mesh.update()


def dress_legs(scene, appearance, cache, exe, pak, *, inner_replaced=False, bare_foot_mesh=None,
               detached=None, shoe_mask=0., limb_cuts=None):
    """Replace each selected side from hip through instep, preserving boot cuts and skin weights."""
    import bpy
    from bp_assets.paths import bind_material, material_asset
    custom = appearance.get("studio_socks", {})
    if custom.keys() - {"sockL", "sockR"}:
        raise ValueError("袜子槽位无效")
    if detached:
        # An untouched side still wears the costume fabric. Never modify
        # the saved wardrobe selection when resolving the implicit side.
        custom = {side: custom.get(side, appearance[detached]) for side in ("sockL", "sockR")}
    extend = extend_stockings(appearance)
    selected = {}
    paths = {}
    for slot, part in custom.items():
        key = part.get("parts_name")
        if key:
            if key not in paths:
                paths[key] = donor(key, appearance, cache, exe, pak)
            selected[slot] = paths[key], surface(paths[key], slot[-1])
    joined = [slot for slot, (_, data) in selected.items() if data.joined]
    single = joined[0] if len(joined) == 1 and not inner_replaced else None
    hidden = 0
    objects = []
    inserts = []
    restored = None
    for obj in list(scene.objects):
        category = obj.get("bp_slot")
        if obj.type != "MESH" or category not in ("upper", "lower", "shoes", "underwear"):
            continue
        if obj.get("bp_replaced_legs"):
            continue
        if category == "underwear" and not (extend or joined):
            continue
        mesh = obj.data
        if not mesh.materials or not mesh.uv_layers.active:
            continue
        roles = _sections(mesh, cache)
        if not roles:
            continue
        if category == detached and "sock" in roles.values():
            bare = donor("bdl_naked", appearance, cache, exe, pak)
            world = [obj.matrix_world @ v.co for v in mesh.vertices]
            for side, sign in (("sockL", 1), ("sockR", -1)):
                if custom[side].get("parts_name") != appearance[detached]["parts_name"]:
                    trim = _trim_faces(mesh, roles, world, sign, HIP)
                    if trim:
                        hidden += _hide_faces(mesh, trim)
            bottom = _boot_cut(mesh, roles, world)
            obj, count, restored = _restore_legs(scene, obj, roles, bare, cache, shoe_mask, bottom)
            hidden += count
            mesh, roles = obj.data, {0: "skin"}
        if category == "underwear" and joined and not inner_replaced and not detached:
            for i, mat in enumerate(mesh.materials):
                if mat and "_udp_" in mat.name.lower() and i not in roles:
                    roles[i] = "bridge"
        if custom and category != "shoes" and not (single and category == "underwear"):
            _bisect_crotch(obj, roles)
        world = [obj.matrix_world @ v.co for v in mesh.vertices]
        if category == "underwear":
            inserts.append((mesh, roles, world))
        else:
            objects.append((category, obj, roles, world))

    if detached and not restored:
        raise ValueError("未找到可独立替换的连裤袜网格，请检查服装 MOD")
    pair = None
    # Construct the waist first so a long stocking on the other side
    # can extend to its new leg opening in either orientation.
    for slot in (("sockR", "sockL") if single == "sockR" else ("sockL", "sockR")):
        side = slot[-1]
        sign = 1 if side == "L" else -1
        part = custom.get(slot)
        key = part["parts_name"] if part else None
        source, sock = selected.get(slot, (None, None))
        tights = bool(sock and sock.joined)
        skin = None
        materials = {}
        changed = 0

        def material(mesh, name, path, dye):
            if name not in materials:
                mat = bpy.data.materials.new(name)
                mat.use_nodes = True
                bind_material(cache, mat.name, path)
                if not material_asset(cache, mat.name, ".props.txt") and not material_asset(cache, mat.name, ".mat"):
                    raise ValueError(f"袜子材质缺失 {name}")
                if dye:
                    mat["bp_sock_dye"] = json.dumps(part)
                    mat["bp_sock_side"] = slot
                materials[name] = mat
            mat = materials[name]
            index = mesh.materials.find(mat.name)
            if index == -1:
                mesh.materials.append(mat)
                index = len(mesh.materials)-1
            return index

        if slot == single:
            def template():
                return donor("bdu_spf_002_03", appearance, cache, exe, pak)
            waist = _single_waist(scene, objects, inserts, side, source, template, material, restored)
            if waist:
                count, insert = waist
                hidden += count
                inserts = [insert]
        elif slot == "sockL" and len(joined) == 2 and not inner_replaced:
            def continuous():
                from wardrobe import JOINED_SOCKS
                if all(part.get("parts_name") in JOINED_SOCKS for part in custom.values()):
                    return donor("bdu_spf_002_03", appearance, cache, exe, pak)
            pair = _native_tights(scene, objects, inserts, selected, material, continuous)
            if pair:
                host, shell, count, shell_uv = pair
                hidden += count
                objects.append(("tights", shell, {0: "sock"}, [v.co.copy() for v in shell.data.vertices]))
                inserts.clear()

        def install(owner, layers):
            count = 0
            for data, faces, dye in layers:
                index = material(owner.data, data.material, source, dye)
                _weighted_piece(scene, owner, data, faces, owner.data.materials[index])
                count += len(faces)
            return count

        for category, obj, roles, world in objects:
            mesh = obj.data
            if pair and obj == pair[0] and not obj.get("bp_station"):
                changed += install(obj, _leg_details(source, side, tights=sock))
                hidden += _hide_faces(mesh, _trim_faces(mesh, roles, world, sign, HIP))
                continue
            smooth = []
            foot = category == "shoes"
            if foot and bare_foot_mesh and side in bare_foot_mesh:
                def bare_material():
                    path = donor("bdl_naked", appearance, cache, exe, pak)
                    name = surface(path, side, True).material
                    return mesh.materials[material(mesh, name, path, False)]

                count = _bare_toes(scene, obj, roles, world, sign, bare_foot_mesh[side],
                                   cache, exe, pak, bare_material)
                if count:
                    hidden += count
                    print(f"{slot} native bare toes: {count} sock faces replaced", flush=True)
                    continue
            bare_foot = not part and foot and bool(custom) and "foot" in roles.values()
            if not part and not bare_foot and (not extend or foot or "sock" not in roles.values()):
                continue
            native = [f for f in mesh.polygons if roles.get(f.material_index) == "sock"]
            top = max((world[i].z for f in native for i in f.vertices if sign*world[i].x > 0), default=0)
            if not part and not bare_foot:
                # An implicit pair keeps its authored material, dye and decorative trim.
                if not THIGH <= top < HIP or "skin" not in roles.values():
                    continue
                source = donor(appearance[category]["parts_name"], appearance, cache, exe, pak)
                sock = surface(source, side)
            height = stocking_height(sock.top, extend) if sock else 0
            if category == "tights":
                same = sock.material == shell_uv
            else:
                same = sock and any(mesh.materials[f.material_index].name.split('.')[0] == sock.material for f in native)
            if (not pair and key and key.startswith("bdu_") and not tights and not same and not extend
                    and not foot and obj.find_armature() and any(sock.vertices[i].z < .13 for f in sock.faces for i in f)):
                leg = _host_leg(mesh, roles, world, sign)
                if leg:
                    faces = [f for f in sock.faces if all(sock.vertices[i].z <= HIP+.001 for i in f)]
                    layers = [(sock, faces, True), *_leg_details(source, side)]
                    # Match the upper seam by position so an unrelated MOD
                    # cannot accidentally remove the host's entire thigh.
                    seam = _boundary(world, [list(mesh.polygons[i].vertices) for i in leg], .86, .886)
                    fitted = _fit_ring(layers, world, seam, obj, .00003)
                    if not fitted and max(d.vertices[i].z for d, fs, _ in layers for f in fs for i in f) < .84:
                        # Some dresses end at the preceding 12-point ring.
                        strip = {i for i in leg if all(world[v].z > .80 for v in mesh.polygons[i].vertices)}
                        border = _boundary(world, [list(mesh.polygons[i].vertices) for i in strip], .80, .84)
                        if len(border) == 12 and _fit_ring(layers, world, border, obj):
                            leg -= strip
                            fitted = True
                    # Padded stockings can stand several mm above the leg.
                    tolerance = .010 if sock.top > 1.0 else .006
                    if fitted or _fit_ring(layers, world, seam, obj, tolerance):
                        count = install(obj, layers)
                        changed += count
                        hidden += _hide_faces(mesh, leg | _trim_faces(mesh, roles, world, sign, top))
                        print(f"{slot} native {key}: {count} faces", flush=True)
                        continue
            matched = {}
            if part and not foot and not same and sock and native:
                matched = _matching_uvs(native, world, sign, sock)
            replaced = set()
            if part and not foot and not same and not matched:
                trim = _trim_faces(mesh, roles, world, sign, top)
                if sock and height < THIGH:
                    replaced = _cuff_patch(scene, obj, world, roles, sign, sock, source, side, material, top)
                    # A high boot can leave the entire visible sock in this
                    # fitted patch. Those faces skip the projection loop below.
                    changed += len(replaced)
                # An ordinary short sock or an empty slot can also uncover a
                # raised hem. Restore that band even without a new cuff mesh.
                if (not replaced and height + .12 < top < HIP and "cuff" not in roles.values()
                        and obj.find_armature()):
                    if skin is None:
                        bare = donor("bdl_naked", appearance, cache, exe, pak)
                        skin = surface(bare, side, True)
                    patch = _match_cuff(obj, world, roles, sign, (skin,), min(.09, HIP-top),
                                        .006, exposed_top=top)
                    if patch:
                        replaced = _install_cuff(scene, obj, patch, material, bare)
                trim.update(replaced)
                replacement = None
                if category == "upper" and "cuff" in roles.values():
                    if skin is None:
                        bare = donor("bdl_naked", appearance, cache, exe, pak)
                        skin = surface(bare, side, True)
                    replacement = _clean_leg(scene, obj, world, roles, sign, skin)
                    if replacement:
                        trim.update(replacement[1])
                if trim:
                    mask = mesh.attributes.get("bp_old_sock_trim") or mesh.attributes.new("bp_old_sock_trim", "BOOLEAN", "FACE")
                    for i in trim:
                        mask.data[i].value = True
                    hidden += len(trim)
                if replacement:
                    obj = replacement[0]
                    mesh = obj.data
                    roles = {0: "skin"}
                    world = [v.co for v in mesh.vertices]
                    print(f"{slot} verified bare leg: {len(mesh.polygons)} faces", flush=True)
            long_pair = not foot and (extend or tights) and height >= THIGH
            transferred = (not foot and not extend and not (same or matched)
                           and THIGH <= height < HIP)
            # A folded cuff cannot be flattened onto an unrelated leg. Reuse
            # the fabric below it without changing the selected hem height.
            plain_cuff = transferred and _split_cuff(sock)
            panels = set()
            if long_pair:
                panels = _leg_panels({
                    f.index: [world[i] for i in f.vertices] for f in mesh.polygons
                    if roles.get(f.material_index) == "skin" and all(sign*world[i].x > 0 for i in f.vertices)
                })
            coords = mesh.uv_layers.active.data
            for face in mesh.polygons:
                role = roles.get(face.material_index)
                if face.index in replaced or role not in ("sock", "cuff", "skin", "foot"):
                    continue
                pts = [world[v] for v in face.vertices]
                if sign * sum(p.x for p in pts) <= 0:
                    continue
                z = sum(p.z for p in pts) / len(pts)
                # A tall boot may include an exposed thigh insert in the
                # same skin material. It is not the replaceable instep.
                if foot and role == "skin" and z > .15:
                    continue
                if bare_foot and role != "foot":
                    continue
                if not part and not bare_foot and role != "skin":
                    continue
                if role == "skin" and not foot:
                    if not long_pair and (same or matched):
                        continue  # Keep the original skin boundary when extension is off.
                    if any(sign * p.x <= 0 for p in pts) or (z > HIP + .0001 and face.index not in panels):
                        continue
                below = _within_hem(pts, height) if transferred else z <= height + .0001
                if sock and not bare_foot and (foot or face.index in panels or below or (tights and role == "sock")):
                    data, path = sock, source
                elif role != "skin":
                    if skin is None:
                        bare = donor("bdl_naked", appearance, cache, exe, pak)
                        skin = surface(bare, side, True)
                    data, path = skin, bare
                else:
                    continue
                if part or bare_foot:
                    face.material_index = material(mesh, data.material, path, data is sock)
                else:
                    face.material_index = native[0].material_index
                changed += 1
                if foot or (same and role in ("sock", "cuff") and
                            not (category == "tights" and sock.top < 1.0 and z > .74)):
                    continue
                if face.index in matched:
                    for loop, uv in zip(face.loop_indices, matched[face.index]):
                        coords[loop].uv = uv.xy
                    continue
                _project(data, pts, coords, face.loop_indices, height if plain_cuff else max(height, HIP),
                         fill=data is sock and (plain_cuff or (long_pair and sock.top < HIP)),
                         clamp=data is sock and ((transferred and z > height - .16) or (tights and z > HIP)),
                         bridge=tights and data is sock and (top < HIP or category == "tights"),
                         open_panel=category == "tights" and data.top > 1.09)
                if not same and "cuff" in roles.values() and top - .16 <= z <= top + .11:
                    smooth.extend(face.loop_indices)
            if panels and inserts:
                seam = {tuple(round(x, 5) for x in world[i]) for j in panels
                        for i in mesh.polygons[j].vertices if .86 <= world[i].z <= HIP}
                if seam:
                    fabric = mesh.materials[mesh.polygons[next(iter(panels))].material_index]
                    _extend_insert(inserts, sign, seam, fabric, sock, tights)
            if smooth:
                if skin is None:
                    bare = donor("bdl_naked", appearance, cache, exe, pak)
                    skin = surface(bare, side, True)
                _smooth_cuff(obj, world, smooth, skin)
            mesh.update()
        if not changed and key:
            if sock and _sock_hidden(objects, limb_cuts, sign, stocking_height(sock.top, extend)):
                print(f"{slot} {key}: 鞋靴已遮住可替换的袜面，保留选择", flush=True)
                continue
            raise ValueError("当前服装没有可替换的腿部或脚背表面")
        if changed:
            print(f"{slot} {key or '-'}: {changed} faces", flush=True)
    return hidden
