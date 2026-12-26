"""Prepare a neutral Studio mesh and one shared, unlit colour/coverage atlas in Blender."""
import json
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blend_input as character
from palette import shade, protect_highlights


def array(items, key, width, dtype=np.float32):
    data = np.empty(len(items)*width, dtype=dtype)
    items.foreach_get(key, data)
    return data.reshape(-1, width)


def fill_small_islands(mesh,uv_layer,kinds,pixels,size):
    """Pad subpixel opaque islands missed by the bake, using their own material."""
    from mathutils.kdtree import KDTree
    tex=pixels.reshape(size,size,4)
    loops=array(mesh.loop_triangles,'loops',3,np.int32)
    texels=array(mesh.uv_layers[uv_layer].uv,'vector',2)[loops]*size
    coords=np.clip(texels.mean(axis=1).astype(int),0,size-1)
    pos=array(mesh.vertices,'co',3)[array(mesh.loop_triangles,'vertices',3,np.int32)].mean(axis=1)
    slots=np.array([t.material_index for t in mesh.loop_triangles])
    alpha=tex[coords[:,1],coords[:,0],3]
    small=np.ptp(texels,axis=1).max(axis=1)<9
    total=0
    for slot,mat in enumerate(mesh.materials):
        if kinds.get(mat)!='body':
            continue
        missing=np.flatnonzero((slots==slot)&(alpha==0)&small)
        valid=np.flatnonzero((slots==slot)&(alpha>.99))
        if not len(missing) or not len(valid):
            continue
        tree=KDTree(len(valid))
        for i in valid:
            tree.insert(pos[i],int(i))
        tree.balance()
        for i in missing:
            _,j,_=tree.find(pos[i])
            x,y=coords[j]
            color=tex[y,x]
            for u,v in np.vstack([coords[i],texels[i].astype(int)]):
                patch=tex[max(0,v-2):v+3,max(0,u-2):u+3]
                blank=(patch==0).all(axis=2)
                patch[blank]=color
                total+=int(blank.sum())
    print("Padded missed opaque texels",total,flush=True)


def atlas(obj, size, dest, style):
    mesh = obj.data
    original = next(u.name for u in mesh.uv_layers if u.active_render)
    name = mesh.uv_layers.new(name="SourceUV").name
    mesh.uv_layers.active = mesh.uv_layers[name]
    character.select(obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(island_margin=0)
    character.pack_atlas(mesh, original, name, size, detail=size>=2048)
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh.calc_loop_triangles()
    # Keep shared UV edges intact. Per-triangle face charts can put Source
    # above its combined LOD vertex limit on a single survivor mesh.
    mesh.uv_layers[original].active_render = True
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    image = bpy.data.images.new("SourceColor", size, size, alpha=True)
    image.alpha_mode = "CHANNEL_PACKED"
    mask = bpy.data.images.new("SourceAlpha", size, size, is_data=True)
    surfaces = []
    shaded = {}
    kinds = {}
    for mat in set(mesh.materials):
        if not mat:
            continue
        mat.use_nodes = True
        tree = mat.node_tree
        nodes = tree.nodes
        uv = nodes.new("ShaderNodeUVMap")
        uv.uv_map = original
        shader = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
        out = tree.get_output_node("CYCLES") or nodes.new("ShaderNodeOutputMaterial")
        emit = nodes.new("ShaderNodeEmission")
        tree.links.new(emit.outputs[0], out.inputs["Surface"])
        color = emit.inputs[0]
        color.default_value = mat.diffuse_color if shader else (.035,.016,.022,1)
        palette = hair = None
        alpha, opacity = None, 1
        for node in list(nodes):
            if node.type == "TEX_IMAGE" and not node.inputs["Vector"].is_linked:
                tree.links.new(uv.outputs[0], node.inputs["Vector"])
            if node.type == "TEX_COORD":
                for link in list(node.outputs["UV"].links):
                    tree.links.new(uv.outputs[0], link.to_socket)
        if shader:
            source = shader.inputs["Base Color"]
            palette = nodes.get("BP lit and shadow palettes")
            if palette and source.is_linked and source.links[0].from_node == palette:
                source = palette.inputs[2]
            hair = next((n for n in nodes if n.label == "Hair palette under scene lighting"), None)
            if hair and hair.inputs[0].is_linked:
                source = hair.inputs[0].links[0].from_node.inputs[2]
            color.default_value = source.default_value
            if source.is_linked:
                tree.links.new(source.links[0].from_socket, color)
            a = shader.inputs["Alpha"]
            opacity = a.default_value
            if a.is_linked:
                alpha = a.links[0].from_socket
        for node in nodes:
            if node.label == "Filtered eyelash coverage":
                alpha = node.outputs["Color"]
            if node.label == "BP dye" and any(n.label == "BP iris diffuse" for n in nodes):
                tree.links.new(node.outputs["Color"], color)
        if style == "toon":
            category=shade(mat, color, palette, hair)
            shaded[category]=shaded.get(category,0)+1
        kind = "cutout" if alpha else ("glass" if opacity < .99 else "body")
        kinds[mat] = kind
        target = nodes.new("ShaderNodeTexImage")
        target.image = image
        nodes.active = target
        label=mat.name.lower()
        surfaces.append((tree,color,alpha,opacity,target,'_skin_' in label,hair is not None))
    def bake():
        if "FINISHED" not in bpy.ops.object.bake(type="EMIT", uv_layer=name, margin=4, use_clear=True):
            raise RuntimeError("贴图烘焙失败")
    bake()
    pixels = np.empty(size*size*4, np.float32)
    image.pixels.foreach_get(pixels)
    for tree,color,alpha,opacity,target,skin,hair in surfaces:
        target.image = mask
        for link in list(color.links):
            tree.links.remove(link)
        # Use two spare bake channels to mark skin and hair. Red is still
        # the original coverage channel. No extra texture at run time.
        color.default_value=(opacity,float(skin),float(hair),1)
        if alpha:
            split=tree.nodes.new("ShaderNodeSeparateColor")
            pack=tree.nodes.new("ShaderNodeCombineColor")
            tree.links.new(alpha,split.inputs[0])
            tree.links.new(split.outputs[0],pack.inputs[0])
            pack.inputs[1].default_value=float(skin)
            pack.inputs[2].default_value=float(hair)
            tree.links.new(pack.outputs[0],color)
    bake()
    values = np.empty_like(pixels)
    mask.pixels.foreach_get(values)
    pixels[3::4] = values[::4]
    if not np.isfinite(pixels).all() or np.max(pixels[::4]) < .01:
        raise ValueError("图集为空或含异常颜色")
    fill_small_islands(mesh,name,kinds,pixels,size)
    if style=='toon':
        # Keep a separate, temporary unattenuated source for HUD portraits.
        image.pixels.foreach_set(pixels)
        image.update()
        image.file_format="TARGA_RAW"
        image.filepath_raw=str(dest/'portrait-source.tga')
        image.save()
        protect_highlights(pixels,values)
    image.pixels.foreach_set(pixels)
    image.update()
    image.filepath_raw = str(dest / "atlas.tga")
    image.file_format = "TARGA_RAW"
    image.save()
    mesh.uv_layers[name].active_render = True
    mesh.uv_layers.active = mesh.uv_layers[name]
    return [kinds.get(m,"body") for m in mesh.materials],shaded


def skin_regions(mesh):
    return {i for i,m in enumerate(mesh.materials) if m and '_skin_' in m.name.lower()
            and any(tag in m.name.lower() for tag in ('_fac_','_bdu_'))}


def stitch_skin(mesh,regions):
    """Join coincident skin splits before simplification, keeping UVs on loops."""
    import bmesh
    bm=bmesh.new()
    try:
        bm.from_mesh(mesh)
        before=len(bm.verts)
        groups={i:set() for i in regions}
        for face in bm.faces:
            if face.material_index in regions:
                groups[face.material_index].update(face.verts)
        for verts in groups.values():
            if verts:
                bmesh.ops.remove_doubles(bm,verts=sorted((v for v in verts if v.is_valid),key=lambda v:v.index),dist=1e-5)
        bm.to_mesh(mesh)
        mesh.update()
        return before-len(bm.verts)
    finally:
        bm.free()


def restore_normals(mesh,original,regions,normals):
    """Project custom split normals from the undecimated surface in the same material."""
    from mathutils.bvhtree import BVHTree
    original.calc_loop_triangles()
    src=array(original.vertices,'co',3).astype(float)
    dst=array(mesh.vertices,'co',3).astype(float)
    src_faces=array(original.loop_triangles,'vertices',3,np.int32)
    src_loops=array(original.loop_triangles,'loops',3,np.int32)
    src_slots=np.array([t.material_index for t in original.loop_triangles])
    src_normals=array(original.corner_normals,'vector',3)
    dst_slots=np.array([t.material_index for t in mesh.loop_triangles])
    dst_faces=array(mesh.loop_triangles,'vertices',3,np.int32)
    dst_loops=array(mesh.loop_triangles,'loops',3,np.int32)
    for mat in sorted(regions):
        source=np.flatnonzero(src_slots==mat)
        target=np.flatnonzero(dst_slots==mat)
        if not len(source) or not len(target):
            continue
        tree=BVHTree.FromPolygons(src,src_faces[source],all_triangles=True)
        ids,remap=np.unique(dst_faces[target].ravel(),return_inverse=True)
        nearest=[tree.find_nearest(dst[i]) for i in ids]
        if any(hit[0] is None for hit in nearest):
            continue
        indices=source[[hit[2] for hit in nearest]]
        a,b,c=src[src_faces[indices]].transpose(1,0,2)
        delta=np.array([hit[0] for hit in nearest])-a
        axis=np.cross(b-a,c-a)
        area=np.maximum((axis*axis).sum(1),1e-30)
        u=(np.cross(delta,c-a)*axis).sum(1)/area
        v=(np.cross(b-a,delta)*axis).sum(1)/area
        interp=np.stack([1-u-v,u,v],axis=1).clip(0,1)
        values=np.einsum('ij,ijk->ik',interp,src_normals[src_loops[indices]])
        lengths=np.linalg.norm(values,axis=1,keepdims=True)
        values/=np.maximum(lengths,1e-8)
        loops=dst_loops[target].ravel()
        valid=(lengths[:,0]>.1)[remap]
        normals[loops[valid]]=values[remap[valid]]
    return normals


def bone_weights(tmp,rig):
    mesh=tmp.data
    bones = rig.data.bones
    names = list(character.human_names().values())
    mapping = {}
    for group in tmp.vertex_groups:
        bone = bones.get(group.name)
        while bone and bone.name not in names:
            bone = bone.parent
        mapping[group.index] = names.index(bone.name if bone else "Hips")
    weights = np.zeros((len(mesh.vertices),len(names)),np.float32)
    for v in mesh.vertices:
        for ref in v.groups:
            weights[v.index, mapping[ref.group]] += ref.weight
    return names,weights


def head_ink(obj,rig):
    # Extract before UV projection. The Studio hull already carries inverted
    # winding and thickness. Keep only rigid head parts, never arm decorations.
    mesh=obj.data
    flag=mesh.attributes.get('bp_native_outline')
    if not flag:
        return None
    names,w=bone_weights(obj,rig)
    mesh.calc_loop_triangles()
    faces=array(mesh.loop_triangles,'vertices',3,np.int32)
    enabled=np.empty(len(mesh.polygons),bool)
    flag.data.foreach_get('value',enabled)
    active=enabled[array(mesh.loop_triangles,'polygon_index',1,np.int32).ravel()]
    rigid=w[:,names.index('Head')]>.9999
    faces=faces[active & rigid[faces].all(1)]
    if not len(faces):
        return None
    indices,remap=np.unique(faces.ravel(),return_inverse=True)
    mat=np.array(obj.matrix_world.to_3x3())
    xyz=array(mesh.vertices,'co',3)[indices]@mat.T+np.array(obj.matrix_world.translation)
    normals=array(mesh.vertices,'normal',3)[indices]@np.linalg.inv(mat)
    normals/=np.maximum(np.linalg.norm(normals,axis=1,keepdims=True),1e-8)
    return xyz,normals,remap.reshape(-1,3).astype(np.int32),w[indices]


def geometry(obj, rig, dest, kinds, level, ratio, ink=None):
    tmp = obj.copy()
    tmp.data = obj.data.copy()
    bpy.context.collection.objects.link(tmp)
    tmp.modifiers.clear()
    character.select(tmp)
    regions=skin_regions(tmp.data)
    joined=stitch_skin(tmp.data,regions)
    print('LOD',level,'joined skin vertices',joined,flush=True)
    if ratio < .999:
        mod = tmp.modifiers.new("Distance", "DECIMATE")
        mod.ratio = ratio
        mod.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=mod.name)
    mesh = tmp.data
    mesh.calc_loop_triangles()
    bones = rig.data.bones
    names,weights=bone_weights(tmp,rig)
    if np.any(weights.sum(1) < .0001):
        raise ValueError("发现无权重顶点")
    xyz = array(mesh.vertices,"co",3)
    mat = np.array(tmp.matrix_world.to_3x3())
    xyz = xyz @ mat.T + np.array(tmp.matrix_world.translation)
    normals = array(mesh.corner_normals,"vector",3)
    restore_normals(mesh,obj.data,regions,normals)
    normals = normals @ np.linalg.inv(mat)
    faces = array(mesh.loop_triangles,"vertices",3,np.int32)
    loops = array(mesh.loop_triangles,"loops",3,np.int32)
    uv = array(mesh.uv_layers["SourceUV"].uv,"vector",2)
    slots = np.array([kinds[t.material_index] for t in mesh.loop_triangles])
    joints = np.array([rig.matrix_world @ bones[n].head_local if n in bones else (0,0,0) for n in names])
    eye_slots = [i for i,m in enumerate(mesh.materials) if m and "_eye_" in m.name.lower()]
    eye_tris = np.array([t.material_index in eye_slots for t in mesh.loop_triangles])
    # Some Studio meshes contain a detached head-weighted marker below the
    # origin. It moves with the face in game. Never remove connected geometry.
    tiny = np.linalg.norm(xyz,axis=1) < .015 * np.ptp(xyz[:,2])
    detached = np.bincount(faces.ravel(),minlength=len(xyz)) == 1
    marker = tiny & detached & (xyz[:,2] < 0) & (weights[:,names.index("Head")] > .98)
    keep = ~marker[faces].all(axis=1)
    faces, loops, slots = faces[keep], loops[keep], slots[keep]
    used,indices = np.unique(faces.ravel(),return_inverse=True)
    xyz, weights = xyz[used], weights[used]
    faces = indices.reshape(-1,3).astype(np.int32)
    eye_vertices = np.unique(faces[eye_tris[keep]].ravel())
    material_ids=np.array([t.material_index for t in mesh.loop_triangles],dtype=np.int32)[keep]
    material_names=np.array([m.name if m else "" for m in mesh.materials])
    normals=normals[loops]
    uv=uv[loops]
    body_count=len(faces)
    if ink is not None:
        p,n,f,w=ink
        faces=np.concatenate([faces,f+len(xyz)])
        xyz=np.concatenate([xyz,p])
        weights=np.concatenate([weights,w])
        normals=np.concatenate([normals,n[f]])
        uv=np.concatenate([uv,(.5+.18*p[:,[0,2]])[f]])
        slots=np.concatenate([slots,np.full(len(f),'ink')])
        material_ids=np.append(material_ids,np.full(len(f),len(material_names),np.int32))
        material_names=np.append(material_names,'BP_ink')
    np.savez(dest/f"mesh{level}.npz",material_ids=material_ids,material_names=material_names,
             eye_vertices=eye_vertices,xyz=xyz, normals=normals, faces=faces,
             uv=uv, slots=slots, names=names, weights=weights, joints=joints)
    return body_count, int((~keep).sum())


def reuse_detail(dest):
    """Keep complete face and hair islands at mid range. Identical SMD
    corners share one VVD record across distances. Avoid mixing individual
    triangles between independently simplified surfaces."""
    with np.load(dest/'mesh0.npz') as f:
        near=dict(f)
    materials=list(near['material_names'])
    core=[i for i,n in enumerate(materials) if any(k in n.lower() for k in
            ('_fac_', '_har_', '_eye', '_brw_', '_mouth','_hat_','_sho_'))]
    path=dest/'mesh1.npz'
    with np.load(path) as f:
        data=dict(f)
    keep=~np.isin(data['material_ids'],core)
    add=np.isin(near['material_ids'],core)
    if not add.any() or not keep.any():
        return len(data['faces'])
    if keep.sum()+add.sum()>=len(near['faces']):
        return len(data['faces'])
    faces=np.vstack([data['faces'][keep],near['faces'][add]+len(data['xyz'])])
    used,idx=np.unique(faces.ravel(),return_inverse=True)
    data['faces']=idx.reshape(-1,3).astype(np.int32)
    for name in ('uv','normals','material_ids','slots'):
        data[name]=np.concatenate([data[name][keep],near[name][add]])
    for name in ('xyz','weights'):
        data[name]=np.concatenate([data[name],near[name]])[used]
    eyes=[i for i,n in enumerate(materials) if '_eye_' in n.lower()]
    data['eye_vertices']=np.unique(data['faces'][np.isin(data['material_ids'],eyes)])
    np.savez(path,**data)
    return len(faces)


def main():
    folder, preset, *options = sys.argv[sys.argv.index("--")+1:]
    style = options[0] if options else "toon"
    reduced='compact' in options or 'tight' in options
    dest = Path(folder).resolve()
    scene = bpy.context.scene
    body = bpy.data.objects.get("Character")
    if not body or "bp_appearance" not in scene or not body.get("bp_pose_controls"):
        raise ValueError("请选择 BP Character Studio 导出的、保留 Character 骨架的 .blend")
    meta = json.loads(scene["bp_appearance"])
    size, budgets = {"low":(1024,[22000,11000,5500]),"balanced":(2048,[36000,18000,8500]),
                     "high":(4096,[36000,18000,8500])}[preset]
    obj,rig = character.convert_rig(body)
    if preset!='low':
        budgets=[36000,13000,6000] if reduced else [50000,12500,5500]
    if 'tight' in options:
        budgets=[22000,10000,5000]
    ink=head_ink(obj,rig) if preset!='low' and style=='toon' and not reduced else None
    removed = character.remove_outline(obj)
    print("Packing atlas",size,flush=True)
    kinds,shaded = atlas(obj,size,dest,style)
    count = len(obj.data.loop_triangles)
    if not count:
        obj.data.calc_loop_triangles()
        count = len(obj.data.loop_triangles)
    if count>budgets[0]:
        # A non-decimated hull over a collapsed surface can leak through.
        ink=None
    # A compact third-person fallback must not simplify fingers in close-up.
    if preset=='high' and 'hands' in options and count>budgets[0]:
        geometry(obj,rig,dest,kinds,'Hands',1.)
        (dest/'meshHands.npz').replace(dest/'hands-source.npz')
    counts = [geometry(obj,rig,dest,kinds,i,min(1,b/count),ink if i==0 else None) for i,b in enumerate(budgets)]
    # Estimate the split vertex count across all three LODs before running
    # the compiler. Dense outfits can exceed the shared limit even at 36k.
    # Reuse the current bake and full hand source, only rebuild body geometry.
    if preset=='high' and count>budgets[0] and not reduced:
        total=0
        for level in range(3):
            with np.load(dest/f'mesh{level}.npz') as data:
                corners=np.column_stack((data['faces'].ravel(),data['uv'].reshape(-1,2).round(7),
                                         data['normals'].reshape(-1,3).round(6)))
                total+=len(np.unique(corners,axis=0))
        if total>64000:
            reduced=True
            ratio=max(.48, min(.92,58000/total))
            budgets=[int(b*ratio) for b in budgets]
            print('Dense body: estimated split vertices',total,'new budgets',budgets,flush=True)
            counts=[geometry(obj,rig,dest,kinds,i,b/count) for i,b in enumerate(budgets)]
    triangles, markers = zip(*counts)
    if preset!='low' and not reduced and count<=budgets[0]:
        triangles=(triangles[0],reuse_detail(dest),triangles[2])
    summary = dict(style=style,baked_materials=shaded,triangles=triangles,removed_markers=markers,texture=size,gender=meta.get("gender"),voice_id=meta.get("voice_id"),
                   source_triangles=count,removed_outline=bool(removed and ink is None),
                   outline_triangles=len(ink[2]) if ink is not None else 0,
                   detail_uv=size>=2048,compact_mesh=reduced)
    (dest/"mesh.json").write_text(json.dumps(summary),encoding="utf-8")
    print(summary,flush=True)

if __name__=="__main__":
    main()
