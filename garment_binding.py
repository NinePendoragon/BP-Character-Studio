"""Match UE4 LOD0 mesh-to-mesh cloth records to the UModel render section."""
import struct
import numpy as np
from face_surface import array

RECORD = np.dtype([("position","<f4",4),("normal","<f4",4),("tangent","<f4",4),
                   ("indices","<u2",4),("weight","<f4"),("padding","<u4")])


def section_bindings(data, doc, binary, xyz):
    """Identify bound render sections by their cooked index and verified rest positions."""
    base = 0
    for section, primitive in enumerate(doc["meshes"][0]["primitives"]):
        a = primitive["attributes"]["POSITION"]
        points = array(doc,binary,a)[:,[0,2,1]].copy()
        points[:,1] *= -1
        result = section_mapping(data, base, points, xyz)
        if result is not None:
            material = doc["materials"][primitive["material"]]["name"]
            yield section,base,material,result
        base += len(points)


def tag_render_vertices(model,slot):
    """Keep source indices through glTF vertex splitting, section filters and object joins."""
    import base64
    if len(model["meshes"])!=1 or not model.get("accessors"):
        return False
    primitives = model["meshes"][0]["primitives"]
    if any("POSITION" not in p.get("attributes",{}) for p in primitives):
        return False
    stream = bytearray()
    buffer_index = len(model["buffers"])
    base = 1  # zero identifies geometry from other equipment after joining meshes.
    for p in primitives:
        count = model["accessors"][p["attributes"]["POSITION"]]["count"]
        # Blender 4.4.1's custom attribute import requires matching widths with outline vectors.
        values = np.repeat(np.arange(base,base+count,dtype="<f4")[:,None],3,axis=1)
        view = len(model["bufferViews"])
        model["bufferViews"].append({"buffer":buffer_index,"byteOffset":len(stream),"byteLength":values.nbytes})
        stream.extend(values.tobytes())
        p["attributes"]["_BP_CLOTH_ID_"+slot.upper()] = len(model["accessors"])
        model["accessors"].append({"bufferView":view,"componentType":5126,"count":count,"type":"VEC3"})
        base += count
    model["buffers"].append({"byteLength":len(stream),"uri":"data:application/octet-stream;base64,"+
                             base64.b64encode(stream).decode("ascii")})
    return True


def section_mapping(data, base, points, xyz):
    for influences in (1,5):
        count = len(points)*influences
        header = struct.pack("<II",base,count)
        offset = data.find(header)
        while offset >= 0:
            start = offset+8
            if start+count*64 <= len(data):
                records = np.frombuffer(data,RECORD,count,start).reshape(len(points),influences)
                ids = records["indices"][:,:,:3]
                bary = records["position"][:,:,:3]
                weight = records["weight"]
                if (ids.max()<len(xyz) and np.allclose(bary.sum(2),1,atol=.0001)
                        and np.all(weight>=0) and np.allclose(weight.sum(1),1,atol=.0001)):
                    triangles = xyz[ids]
                    normals = np.cross(triangles[:,:,1]-triangles[:,:,0], triangles[:,:,2]-triangles[:,:,0])
                    norm = np.linalg.norm(normals,axis=2,keepdims=True)
                    # UE->Blender flips handedness. Signed normal distance is in centimetres.
                    distance = -.01*records["position"][:,:,3]
                    projected = (triangles*bary[:,:,:,None]).sum(2) + normals/np.maximum(norm,1e-12)*distance[:,:,None]
                    error = np.linalg.norm(projected-points[:,None,:],axis=2)
                    if np.all(error[weight>0] < 1.e-5):
                        active = weight*(records["indices"][:,:,3]!=65535)
                        return points,ids,bary,distance,active
            offset = data.find(header,offset+1)
    return None


def legacy_indices(points, indices, vertices):
    # Blender can duplicate a source vertex at attribute seams or discard an
    # unused vertex. Equal positions in these sections have equivalent bindings.
    from mathutils.kdtree import KDTree
    tree = KDTree(len(points))
    for j,point in enumerate(points):
        tree.insert(point,j)
    tree.balance()
    visible, rows = [], []
    for i in sorted(indices):
        _,j,d = tree.find(vertices[i].co)
        if d <= 1.e-5:
            visible.append(i)
            rows.append(j)
    return np.asarray(visible,dtype=int),np.asarray(rows,dtype=int)


def helper_sections(model, binary, clothing):
    """Only hide dummy primitives which exactly reproduce a referenced physics mesh."""
    hidden = set()
    for j,p in enumerate(model["meshes"][0]["primitives"]):
        if not model["materials"][p["material"]]["name"].startswith("dummy_material_"):
            continue
        v = array(model,binary,p["attributes"]["POSITION"])[:,[0,2,1]].copy()
        v[:,1] *= -1
        tris = array(model,binary,p["indices"]).reshape(-1,3)
        for c in clothing:
            if len(tris)!=len(c.triangles):
                continue
            order = np.argsort(c.xyz[:,0])
            x = c.xyz[order,0]
            indices = []
            for point in v:
                left,right = np.searchsorted(x,[point[0]-1e-6,point[0]+1e-6])
                candidates = order[left:right]
                near = candidates[np.linalg.norm(c.xyz[candidates]-point,axis=1)<1e-6]
                if len(near)!=1:
                    break
                indices.append(near[0])
            if len(indices)==len(v):
                faces = np.sort(np.asarray(indices)[tris],axis=1)
                if set(map(tuple,faces))==set(map(tuple,np.sort(c.triangles,axis=1))):
                    hidden.add(j)
                    break
    return hidden
