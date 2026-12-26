"""Separate verified player costume components in the undeformed F000 pose."""

STATION = {"bdu_lqd_001_01", "bdu_npc_lqd_01"}
RECEPTION = "bdu_gud_001_01"
SALAM = "bdu_gud_001_02"
CRAFT = {"bdu_crf_001_01", "bdu_crf_001_02"}
# Boot and skirt may be in one material, but occupy separate height ranges.
BOOTS = {**dict.fromkeys(STATION, .31), RECEPTION: .31, SALAM: .756, "bdu_nbl_001_01": .20,
         "bdu_clb_001_01": .69, **{key: .38 for key in CRAFT}}
# These suits have a matching 18-point seam on each standard forearm.
FARM = "bdu_frm_001_01"
ARMS = STATION | CRAFT | {
    RECEPTION, SALAM, "bdu_nbl_001_01", "bdu_skb_001_02",
    "bdu_bts_001_01", "bdu_brg_001_01", "bdu_clb_001_01", FARM,
}
# Closed trouser/boot meshes have no exposed thigh or separate stocking.
COVERED = {"bdu_brg_001_01", "bdu_skb_001_02", FARM}


def original(appearance, parts, packages, modified):
    key = outfit(appearance)
    if (key and not modified and parts.get("upper") == "SK_CH_F000_" + key
            and packages.get("upper") == "CP_CH_F000_" + key):
        return key



def outfit(appearance):
    return (appearance.get("upper") or {}).get("parts_name") if appearance.get("gender") == 1 else None


def replacements(appearance, parts, packages, modified):
    key = original(appearance, parts, packages, modified)
    if not key:
        return set()
    slots = set()
    if key in STATION and "underwear" in parts:
        slots.add("underwear")
    # Existing saves contain latent equipment under a one-piece. Only an
    # explicit fitting-room choice, including 'none', should uncover it.
    for slot, supported in (("gloves", ARMS), ("shoes", BOOTS)):
        if key in supported and slot in parts and appearance[slot].get("studio_replace"):
            slots.add(slot)
    if key == SALAM and appearance.get("studio_socks") and "shoes" not in slots:
        slots.add("socks")
    return slots


def _station_socks(obj, points):
    """Separate the calf and instep from the loafer sharing their material."""
    from collections import defaultdict
    mesh = obj.data
    faces, adjacent = {}, defaultdict(list)
    for f in mesh.polygons:
        if max(points[i].z for i in f.vertices) > .31:
            continue
        name = mesh.materials[f.material_index].name.lower()
        if "_bdl" not in name or "_skin_" in name:
            continue
        verts = [tuple(round(x, 5) for x in points[i]) for i in f.vertices]
        faces[f.index] = verts
        for v in verts:
            adjacent[v].append(f.index)
    todo = [i for i, pts in faces.items() if max(p[2] for p in pts) > .18]
    socks = set()
    while todo:
        i = todo.pop()
        if i not in socks:
            socks.add(i)
            for pt in faces[i]:
                todo.extend(adjacent.pop(pt, ()))
    if len(socks) != 578:
        raise ValueError("无法分离记忆站制服的袜子和皮鞋")
    return socks


def _mark_socks(mesh, socks):
    mat = mesh.materials[mesh.polygons[next(iter(socks))].material_index].copy()
    mat["bp_embedded_sock"] = True
    mesh.materials.append(mat)
    for i in socks:
        mesh.polygons[i].material_index = len(mesh.materials) - 1


def fit(scene, appearance, slots, masks, cache, exe, pak):
    from bp_fitting.wardrobe_fit import _hide_faces, _leg_object, _fit_ring, _boundary, donor, surface, HIP
    from bp_assets.paths import bind_material
    import bpy
    key = outfit(appearance)
    obj, = [o for o in scene.objects if o.type == "MESH" and o.get("bp_slot") == "upper"
            and o.data.materials and o.find_armature()]
    mesh = obj.data
    points = [obj.matrix_world @ v.co for v in mesh.vertices]
    names = [m.name.lower() if m else "" for m in mesh.materials]
    hidden = set()

    def install(kind, data, faces, path, seam, *, cuff=False):
        # Snap the donor seam to the worn body including all UV copies.
        if not _fit_ring([(data, faces, False)], points, seam, obj,
                         .004 if cuff else .0002, minimum=.16 if cuff else .8):
            raise ValueError(f"{key} 的{kind}接缝与原版身体不匹配")
        mat = next((m for m in mesh.materials if m and m.name.split('.')[0] == data.material), None)
        if mat is None:
            mat = bpy.data.materials.new(data.material)
            mat.use_nodes = True
            bind_material(cache, mat.name, path)
        return _leg_object(scene, obj, data, faces, mat)

    if key == SALAM and slots.intersection({"shoes", "socks"}):
        # This material includes both skirt and tights. Only triangles on
        # the base model's leg surface are part of the stocking.
        from mathutils.kdtree import KDTree
        path = donor("bdl_naked", appearance, cache, exe, pak)
        data = surface(path, "L", True, whole=True)
        tree = KDTree(len(data.vertices))
        for i, v in enumerate(data.vertices):
            tree.insert(v, i)
        tree.balance()
        match = {i for i, pt in enumerate(points) if .125 < pt.z <= HIP and tree.find(pt)[2] < .0001}
        socks = {f.index for f in mesh.polygons if "_bdl_" in names[f.material_index]
                 and all(i in match for i in f.vertices)}
        if len(socks) != 986:
            raise ValueError("无法分离萨拉姆扎特接待服装的裙摆和裤袜")
        if "socks" in slots:
            _mark_socks(mesh, socks)
    if "underwear" in slots or "shoes" in slots:
        top = .832 if key == "bdu_clb_001_01" else HIP
        leg = [f for f in mesh.polygons if "_skin_" in names[f.material_index]
               and "_bdl_" in names[f.material_index]]
        lower = ([mesh.polygons[i] for i in socks] if key == SALAM else
                 [f for f in leg if all(points[i].z <= top for i in f.vertices)])
        seam = _boundary(points, [list(f.vertices) for f in lower], top-.03, top)
        if len(seam) != 24:
            raise ValueError(f"{key} 未找到双腿接缝")
        if "underwear" in slots:
            # The station uniform stops at two open leg holes. Retain the
            # standard thigh ring and use the selected inner's own insert.
            hidden.update({f.index for f in leg} - {f.index for f in lower})
        if key in STATION and "shoes" not in slots and appearance.get("studio_socks"):
            socks = _station_socks(obj, points)
            _mark_socks(mesh, socks)
            # The stripe is a raised, folded cuff. Replace its whole band
            # between two matched rings, keeping the loafer and instep.
            selected = appearance["studio_socks"]
            def chosen(x):
                return ("sockL" if x > 0 else "sockR") in selected
            band = [mesh.polygons[i] for i in socks if all(
                    points[j].z > .16 and chosen(points[j].x) for j in mesh.polygons[i].vertices)]
            edge = _boundary(points, [list(f.vertices) for f in band], .16, .31)
            path = donor("bdl_naked", appearance, cache, exe, pak)
            data = surface(path, "L", True, whole=True)
            faces = [f for f in data.faces if all(.16 < data.vertices[i].z < .31
                                                  and chosen(data.vertices[i].x) for i in f)]
            patch = install("袜口", data, faces, path, edge, cuff=True)
            patch["bp_slot"] = "lower"
            hidden.update(f.index for f in band)
        if key in STATION:
            obj["bp_station"] = True
        if "shoes" in slots:
            path = donor("bdl_naked", appearance, cache, exe, pak)
            data = surface(path, "L", True, whole=True, shoe_mask=masks["shoes"])
            faces = [f for f in data.faces if all(data.vertices[i].z <= top for i in f)]
            legs = install("双腿", data, faces, path, seam)
            legs["bp_slot"] = "lower"
            if key in STATION:
                legs["bp_station"] = True
            obj["bp_replaced_legs"] = True
            hidden.update(f.index for f in lower)
            hidden.update(f.index for f in mesh.polygons if "_bdl" in names[f.material_index]
                          and all(points[i].z < BOOTS[key] for i in f.vertices))
    if "gloves" in slots and key == FARM:
        # The farmer has complete bare hands sharing the forearm material.
        # Remove only triangles matching the original hand, keeping the wrist.
        from mathutils.kdtree import KDTree
        path = donor("glv_naked", appearance, cache, exe, pak)
        hands = surface(path, "L", True, section=0, whole=True)
        tree = KDTree(len(hands.vertices))
        for i, v in enumerate(hands.vertices):
            tree.insert(v, i)
        tree.balance()
        match = {i for i, pt in enumerate(points) if abs(pt.x) > .48 and tree.find(pt)[2] < .00005}
        hidden.update(f.index for f in mesh.polygons if "_skin_" in names[f.material_index]
                      and all(i in match for i in f.vertices))
    elif "gloves" in slots:
        # Original gloves can share the jacket's material. The exposed
        # forearm reaches a common section above both cuffs.
        stop = 1.26
        skin = []
        for f in mesh.polygons:
            pts = [points[i] for i in f.vertices]
            name = names[f.material_index]
            if "_skin_" in name and "_bdu_" in name:
                if all(v.z <= stop and abs(v.x) > .25 for v in pts):
                    hidden.add(f.index)
                else:
                    skin.append(list(f.vertices))
            elif all(abs(v.x) > (.31 if key in CRAFT else .40) and v.z < 1.28 for v in pts):
                hidden.add(f.index)
        seam = {p:i for p,i in _boundary(points, skin, 1.22, stop).items() if abs(p[0]) > .25}
        if len(seam) != 36:
            raise ValueError(f"{key} 未找到双臂接缝")
        path = donor("bdu_naked", appearance, cache, exe, pak)
        data = surface(path, "L", True, section=0, whole=True, glove_mask=masks["gloves"])
        faces = [f for f in data.faces if all(data.vertices[i].z <= stop for i in f)]
        # A full gauntlet can cover the entire donor forearm.
        if faces or masks["gloves"] < .8:
            install("手臂", data, faces, path, seam)
    print(f"NPC outfit {key}: {sorted(slots)}, replaced {len(hidden)} faces", flush=True)
    return _hide_faces(mesh, hidden)
