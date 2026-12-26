import unittest


class GarmentProvenanceTests(unittest.TestCase):
    def test_relocated_binding_requires_matching_source_and_all_active_vertices(self):
        from dataclasses import replace
        import struct
        import numpy as np
        from bp_garments.garment_asset import ClothAsset
        from bp_garments.garment_binding import RECORD, resolve_sections
        triangle = np.eye(3)
        mapping = np.zeros(3,dtype=RECORD)
        mapping['weight'] = 1.
        mapping['indices'][:,:3] = [0,1,2]
        mapping['position'][:,:3] = np.eye(3)
        mapping['indices'][0,3] = 65535
        src = ClothAsset('SK_CH_source_Clothing_0','',{},triangle,np.array([[0,1,2]]),
                         {1:np.ones(3)},[[('hip',1.)]]*3,np.ones(3),np.arange(3),
                         triangle,struct.pack('<II',99,3)+mapping.tobytes())
        mapping['indices'][:,3] = 65535
        variant = replace(src,render_data=struct.pack('<II',0,3)+mapping.tobytes())
        doc = dict(meshes=[dict(primitives=[dict(attributes={'POSITION':0},material=0)])],
                   materials=[dict(name="cloth")],bufferViews=[{}],
                   accessors=[dict(bufferView=0,type='VEC3',componentType=5126,count=3)])
        xyz = triangle[:,[0,2,1]].astype('<f4')
        xyz[:,2] *= -1
        def resolve(source):
            return resolve_sections(variant,doc,xyz.tobytes(),'SK_CH_target',lambda key:[source])
        sections, name = resolve(src)
        self.assertEqual(name,'SK_CH_source')
        np.testing.assert_array_equal(sections[0][-1][-1][:,0],[0,1,1])
        for bad in (replace(src,name='other'),replace(src,xyz=triangle+.001),
                    replace(src,bones=[[('leg',1.)]]*3),replace(src,maps={1:np.zeros(3)})):
            with self.assertRaises(ValueError):
                resolve(bad)
        xyz[-1,0] += .01
        with self.assertRaises(ValueError):
            resolve(src)

    def test_near_static_band_preserves_pins_and_mobile_panels(self):
        import numpy as np
        from bp_garments.garment_limits import near_static_band
        d = np.array([0.,.01,.01,.01,.01,.01,20.])
        inv = np.array([0.,0.,1.,1.,1.,1.,1.])
        np.testing.assert_array_equal(near_static_band(d,inv),[2,3,4,5])
        self.assertFalse(len(near_static_band(d*2,inv)))
        np.testing.assert_array_equal(d,[0.,.01,.01,.01,.01,.01,20.])

    def test_fast_contact_settles_in_skin_space_without_crossing_obstacles(self):
        import numpy as np
        from bp_garments.garment_drape import settle_contacts
        skin = np.zeros((12,3,3))
        skin[:,:,0] = np.arange(12)[:,None]*.2
        path = skin.copy()
        path[6:,0,1] += .17
        path[:,2,1] = .03
        n = np.tile([0.,1.,0.],(12,1,1))
        h = np.zeros((12,1))
        h[6:] = .11
        shapes = [(n,h,skin[:,0]-1.,skin[:,0]+1.)]
        before = path.copy()
        limits = np.array([.2,0.,.03])
        fixed = np.array([False,True,False])
        settle_contacts(path,skin,shapes,limits,fixed,0.,.2)
        np.testing.assert_array_equal(path,before)
        settle_contacts(path,skin,shapes,limits,fixed,0.,.08)
        np.testing.assert_array_equal(path[:,1:],before[:,1:])
        self.assertLess(np.max(np.abs(np.diff(path[:,0,1]))),.17)
        self.assertTrue(np.all(path[6:,0,1] >= .11))
        self.assertTrue(np.all(np.linalg.norm(path-skin,axis=2) <= limits))

    def test_close_loop_only_smooths_stationary_tail(self):
        import numpy as np
        from bp_garments.garment_drape import close_loop
        skin = np.zeros((28,2,3))
        skin[1:5,:,0] = .1
        output = skin.copy()
        output[1:,1,2] += .08
        first_move = output[:5].copy()
        close_loop(output,skin,[],24.)
        np.testing.assert_array_equal(output[0],output[-1])
        np.testing.assert_array_equal(output[:5],first_move)
        np.testing.assert_array_equal(output[:,0],skin[:,0])
        self.assertLess(np.abs(np.diff(output[5:,1,2])).max(),.006)

    def test_mixed_skin_uses_real_proxy_and_preserves_cooked_weights(self):
        import numpy as np
        from types import SimpleNamespace as NS
        from bp_garments.garment_motion import cloth_skin
        from bp_garments.garment_asset import ClothAsset
        class Rig:
            def __init__(self,name):
                self.data = NS(bones={name:None})
        top, lower = Rig('hip'), Rig('calf')
        def control(name, target, bone):
            return NS(name=name,constraints=[NS(type='CHILD_OF',target=target,subtarget=bone,
                                                influence=1.,mute=False)])
        proxy = NS(pose=NS(bones=[control('x',top,'hip'),control('y',lower,'calf')]))
        weights = [[('hip',.96),('calf',.04)]]
        a = ClothAsset('test','',{},np.zeros((1,3)),np.empty((0,3)),{},weights,
                       np.ones(1),np.arange(1),np.zeros((1,3)),b'')
        matrix = np.eye(4)
        matrix[0,3] = .1
        rig,bound,fit,sources = cloth_skin(a,'upper',dict(upper=top,lower=lower),proxy,
                                          dict(upper=dict(hip=np.eye(4)),lower=dict(calf=matrix)))
        self.assertIs(rig,proxy)
        self.assertEqual(bound.bones,[[('x',.96),('y',.04)]])
        self.assertEqual(a.bones,weights)
        self.assertEqual(sources,{'calf':'lower'})
        np.testing.assert_allclose(fit,[[.004,0,0]])
        with self.assertRaisesRegex(ValueError,'calf'):
            cloth_skin(a,'upper',dict(upper=top),proxy)

    def test_only_equivalent_lod0_solvers_are_shared(self):
        from dataclasses import replace
        import numpy as np
        from bp_garments.garment_binding import distinct_clothing
        from bp_garments.garment_asset import ClothAsset
        xyz=np.eye(3)
        a=ClothAsset("one","legs",{},xyz,np.array([[0,1,2]]),{1:np.ones(3)},
                     [[("hip",1.)]]*3,np.ones(3),np.arange(3),xyz,b"sections")
        b=replace(a,name="copy",xyz=xyz.copy())
        self.assertEqual(len(distinct_clothing([a,b])),1)
        for changed in [replace(b,collider="hips"),replace(b,maps={1:np.zeros(3)}),
                        replace(b,override=("other","other")),replace(b,bones=[[("leg",1.)]]*3)]:
            self.assertEqual(len(distinct_clothing([a,changed])),2)

    def test_customized_hip_width_is_the_cloth_rest_shape(self):
        from types import SimpleNamespace
        import numpy as np
        from bp_garments.garment_motion import fitted_particles
        from bp_garments.garment_drape import simulate
        xyz = np.array([[0.,0.,0.],[.3,0.,0.],[0.,.1,0.]])
        asset = SimpleNamespace(xyz=xyz.copy(), triangles=np.array([[0,1,2]]),
                                bones=[[("root",1.)], [("hip",.75),("root",.25)], [("root",1.)]],
                                inverse_masses=np.array([0.,1.,0.]), maps={1:np.array([0.,30.,0.])})
        root = np.diag([.8,.8,.8,1.])
        hip = np.diag([1.2,.8,.8,1.])
        hip[0,3] = .02
        fitted = fitted_particles(asset, dict(root=root, hip=hip))
        np.testing.assert_allclose(fitted[1], [.345,0,0])
        ref = np.tile(fitted, (4,1,1))
        path = simulate(ref, asset, {"GravityScale":0., "SolverFrequency":30.}, [], .8, 30., fitted=fitted)
        np.testing.assert_allclose(path, ref, atol=1e-7)
        np.testing.assert_array_equal(asset.xyz, xyz)

    def test_playback_bound_does_not_change_source_or_light_fabric(self):
        from types import SimpleNamespace
        import numpy as np
        from bp_garments.garment_limits import playback_limits
        a = SimpleNamespace(name="SK_CH_F000_bdu_test", inverse_masses=np.array([0.,1.,1.,1.]),
                            maps={1:np.array([40.,40.,40.,.5]),2:np.full(4,50.),
                                  3:np.array([48.,48.,0.,48.])})
        cfg = dict(GravityScale=2., LinearInertiaScale=[.1]*3, SelfCollisionRadius=6.)
        np.testing.assert_allclose(playback_limits(a, .8, cfg), [0.,.0488,.32,.004])
        np.testing.assert_allclose(playback_limits(a, .8, dict(cfg,GravityScale=.7)), [0.,.32,.32,.004])
        np.testing.assert_array_equal(a.maps[1],[40,40,40,.5])

    def test_damped_coat_retains_moving_pins_and_loops(self):
        from types import SimpleNamespace
        from bp_garments.garment_drape import simulate
        import numpy as np
        xyz=np.array([[0.,0.,0.],[.1,0.,0.],[0.,.1,0.]])
        a=SimpleNamespace(name="SK_CH_F000_bdu_test", xyz=xyz, triangles=np.array([[0,1,2]]),
                          inverse_masses=np.array([0.,1.,0.]), maps={1:np.array([0.,30.,0.]),
                          2:np.full(3,50.),3:np.full(3,48.)})
        cfg=dict(GravityScale=2.,LinearInertiaScale=[.1]*3,SelfCollisionRadius=6.,
                 SolverFrequency=100.,Damping=[.8]*3,LinearDrag=[.4]*3)
        ref=np.tile(xyz,(5,1,1))
        ref[1:4,:,0]+=.01
        pos=simulate(ref,a,cfg,[],1.,24.)
        np.testing.assert_allclose(pos[:,[0,2]],ref[:,[0,2]])
        np.testing.assert_allclose(pos[0],pos[-1])
        self.assertTrue(np.isfinite(pos).all())
        self.assertGreater(np.max(abs(pos-ref)),1e-5)
        self.assertLessEqual(np.max(np.linalg.norm(pos-ref,axis=2)),.3)

    def test_action_drape_starts_outside_the_leg_and_repeats_at_the_loop(self):
        import numpy as np
        from types import SimpleNamespace
        from bp_garments.garment_collision import capsule
        from bp_garments.garment_drape import animated_planes, simulate

        vertices = np.array([[0.,0.,0.],[.1,0.,0.],[0.,.1,0.]])
        asset = SimpleNamespace(xyz=vertices, triangles=np.array([[0,1,2]]),
                                inverse_masses=np.array([0.,1.,0.]),
                                maps={1:np.array([0.,30.,0.])})
        points, faces = capsule(0.,.05,.05)
        matrices = np.repeat(np.eye(4)[None],3,axis=0)
        matrices[:,:3,3] = [[.1,0.,0.],[.105,0.,0.],[.1,0.,0.]]
        shapes = [animated_planes(points,faces,matrices)]
        ref = np.tile(vertices,(3,1,1))
        ref[1,:,0] += .005
        position = simulate(ref,asset,{"SolverFrequency":120.,"GravityScale":0.},
                            shapes,1.,24.)
        np.testing.assert_allclose(position[:,[0,2]],ref[:,[0,2]])
        np.testing.assert_allclose(position[0],position[-1])
        for frame,(normals,offsets) in enumerate(zip(*shapes[0][:2])):
            self.assertGreaterEqual(np.max(normals @ position[frame,1]-offsets),-1e-8)

    def test_source_indices_survive_filtering_a_same_material_section(self):
        import base64
        import numpy as np
        from bp_garments.garment_binding import tag_render_vertices
        model = {"meshes":[{"primitives":[{"material":0,"attributes":{"POSITION":i}} for i in range(2)]}],
                 "accessors":[{"count":3},{"count":4}], "buffers":[{}], "bufferViews":[]}
        self.assertTrue(tag_render_vertices(model,"lower"))
        kept = model["meshes"][0]["primitives"].pop()
        accessor = model["accessors"][kept["attributes"]["_BP_CLOTH_ID_LOWER"]]
        view = model["bufferViews"][accessor["bufferView"]]
        data = base64.b64decode(model["buffers"][view["buffer"]]["uri"].partition(",")[2])
        ids = np.frombuffer(data,"<f4",offset=view["byteOffset"]).reshape(-1,3)
        np.testing.assert_array_equal(ids[:,0],[4,5,6,7])

    def test_tether_stays_on_connected_surface(self):
        from bp_garments.garment_limits import attachment_paths
        import numpy as np
        xyz = np.array([[0.,0,0],[1,0,0],[0,1,0],[1,1,0],[0,0,.001],[1,0,.001],[0,1,.001]])
        faces = np.array([[0,1,2],[1,3,2],[4,5,6]])
        anchor,length = attachment_paths(xyz,faces,np.arange(len(xyz))==0)
        np.testing.assert_array_equal(anchor[:4],0)
        np.testing.assert_allclose(length,[0,1,1,2,-1,-1,-1])

    def test_self_collision_respects_rest_layers_and_scene_scale(self):
        from bp_garments.garment_limits import rest_self_distance
        import numpy as np
        layer = np.array([[0.,0.,0.],[1,0,0],[0,1,0]])
        xyz = np.vstack((layer,layer*.1+[.25,.25,.02]))
        faces = np.array([[0,1,2],[3,4,5]])
        for scale in (.6,1.,1.2):
            self.assertAlmostEqual(rest_self_distance(xyz*scale,faces,.06*scale),.01*scale)
            self.assertAlmostEqual(rest_self_distance(xyz*scale,faces,.005*scale),.005*scale)

    def test_moving_frame_round_trip_preserves_the_render_pose(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("requires Blender")
        from bp_garments.garment_limits import moving_frame_tree
        from mathutils import Vector
        objects = []
        group = None
        try:
            for name,vertices in (("pins",[(10,0,0),(12,0,0),(200,0,0)]),("solver",[(15,1,2)])):
                mesh = bpy.data.meshes.new(name)
                mesh.from_pydata(vertices,[],[])
                obj = bpy.data.objects.new(name,mesh)
                bpy.context.scene.collection.objects.link(obj)
                objects.append(obj)
            ref,sim = objects
            ref.data.attributes.new("bp_frame_pin","BOOLEAN","POINT").data.foreach_set(
                "value",[True,True,False])
            group,sign = moving_frame_tree(ref,[.9,.9,.9])
            sim.modifiers.new("enter","NODES").node_group = group
            graph = bpy.context.evaluated_depsgraph_get()
            self.assertAlmostEqual(sim.evaluated_get(graph).data.vertices[0].co.x,5.1,places=5)
            restore = sim.modifiers.new("restore","NODES")
            restore.node_group = group
            from bp_lighting.blender_nodes import set_modifier_input
            set_modifier_input(restore, sign, 1.)
            sim.update_tag()
            graph = bpy.context.evaluated_depsgraph_get()
            point = sim.evaluated_get(graph).data.vertices[0].co
            self.assertLess((point-Vector((15,1,2))).length,.00001)
        finally:
            for obj in objects:
                mesh = obj.data
                bpy.data.objects.remove(obj,do_unlink=True)
                bpy.data.meshes.remove(mesh)
            if group:
                bpy.data.node_groups.remove(group)

    def test_cloth_offsets_share_particle_normal_across_a_fold(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("requires Blender")
        from bp_garments.garment_limits import displacement_tree
        rest = [(0,0,0),(1,0,0),(0,1,0),(0,-1,0)]
        objects = []
        tree = None
        try:
            for name,points,faces in [
                    ("ref",rest,[(0,2,1),(0,1,3)]),
                    ("fold",rest[:3]+[(0,0,-1)],[(0,2,1),(0,1,3)]),
                    ("render",[(0,0,.1)]*2,[])]:
                mesh = bpy.data.meshes.new(name)
                mesh.from_pydata(points,[],faces)
                mesh.update()
                obj = bpy.data.objects.new(name,mesh)
                bpy.context.scene.collection.objects.link(obj)
                objects.append(obj)
            ref,sim,render = objects
            ref.data.attributes.new("bp_max_distance","FLOAT","POINT").data.foreach_set("value",[2.]*4)
            for j,indices in enumerate(([0,0],[1,3],[2,1])):
                render.data.attributes.new(f"fold_0_{j}","INT","POINT").data.foreach_set("value",indices)
            for key,value in (("weight",1.),("distance",.1)):
                render.data.attributes.new("fold_0_"+key,"FLOAT","POINT").data.foreach_set("value",[value]*2)
            render.data.attributes.new("fold_0_bary","FLOAT_VECTOR","POINT").data.foreach_set(
                "vector",[1,0,0,1,0,0])
            tree = displacement_tree(ref,sim,1,"fold",4,False)
            render.modifiers.new("cloth","NODES").node_group = tree
            pts = render.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.vertices
            self.assertLess((pts[0].co-pts[1].co).length,1.e-6)
            self.assertGreater(abs(pts[0].co.y),.02)
        finally:
            for obj in objects:
                mesh = obj.data
                bpy.data.objects.remove(obj,do_unlink=True)
                bpy.data.meshes.remove(mesh)
            if tree:
                bpy.data.node_groups.remove(tree)

    def test_blender_applies_backstop_after_skinning(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("requires Blender")
        from bp_garments.garment_limits import displacement_tree
        objects = []
        for name,pts in [("reference",[(0,0,0),(1,0,0),(0,1,0),(0,0,1),(1,0,1),(0,1,1)]),
                         ("sim",[(0,0,-.3),(1,0,-.3),(0,1,-.3)]),
                         ("render",[(0,0,.15),(1,0,.20),(0,1,.10)])]:
            mesh = bpy.data.meshes.new(name)
            mesh.from_pydata(pts,[],[(0,1,2)])
            obj = bpy.data.objects.new(name,mesh)
            bpy.context.scene.collection.objects.link(obj)
            objects.append(obj)
        ref,sim,render = objects
        tree = None
        try:
            for key,value in [("bp_max_distance",.5),("bp_backstop_distance",1.),("bp_backstop_radius",.95)]:
                ref.data.attributes.new(key,"FLOAT","POINT").data.foreach_set("value",[value]*6)
            for j in range(3):
                render.data.attributes.new(f"test_0_{j}","INT","POINT").data.foreach_set("value",[j]*3)
            render.data.attributes.new("test_0_weight","FLOAT","POINT").data.foreach_set("value",[1,1,0])
            render.data.attributes.new("test_0_bary","FLOAT_VECTOR","POINT").data.foreach_set(
                "vector",[1,0,0,0,1,0,0,0,1])
            tree = displacement_tree(ref,sim,1,"test",3,True)
            render.modifiers.new("physics","NODES").node_group = tree
            graph = bpy.context.evaluated_depsgraph_get()
            pts = render.evaluated_get(graph).data.vertices
            for p,z in zip(pts,[.10,.15,.10]): self.assertAlmostEqual(p.co.z,z,places=5)
        finally:
            for obj in objects:
                mesh = obj.data
                bpy.data.objects.remove(obj,do_unlink=True)
                bpy.data.meshes.remove(mesh)
            if tree: bpy.data.node_groups.remove(tree)


class CookedKimonoTests(unittest.TestCase):
    def test_current_game_physical_surface(self):
        from pathlib import Path
        from bp_garments.garment_asset import read_clothing
        from bp_assets.paths import CACHE
        path = next((CACHE/"garment-physics").rglob("SK_CH_F000_bdu_jpn_001_04.uasset"), None)
        if path is None:
            self.skipTest("requires local cooked kimono package")
        cloth, = read_clothing(path)
        vertices,faces,weights = cloth.xyz,cloth.triangles,cloth.bones
        gravity,distances = cloth.config["GravityScale"],cloth.maps[1]*.01
        self.assertEqual((len(vertices), len(faces), len(weights)), (192, 336, 192))
        self.assertEqual(sum(distances == 0), 72)
        self.assertAlmostEqual(float(distances.max()), .10)
        self.assertEqual(gravity, .5)
        self.assertTrue(all(abs(sum(w for _, w in row)-1) < .01 for row in weights))

    def test_wrist_chains_reference_game_collision_bones(self):
        from bp_garments.garment_bones import linked_profile
        from bp_assets.paths import CACHE,unique_asset
        if not unique_asset(CACHE/"garment-physics","AB_F000_bdu_jpn_001.uasset"):
            self.skipTest("requires cooked animation blueprint")
        _,profiles,_ = linked_profile("CP_CH_F000_bdu_jpn_001_04","SK_CH_F000_bdu_jpn_001_04")
        for side in ("L", "R"):
            settings = profiles[side+"_Wrist_J_bdu001_OPT001"]
            self.assertEqual(settings["gravity"], [0,0,-9.8])
            self.assertEqual(settings["LimitAngle"], 50)
            self.assertEqual({n for n,*_ in settings["colliders"]},
                             {"Hip_J__offset","Spine1_J__offset","Spine2_J__offset",
                              "Head_J__offset","HLP_L_UpLeg_Mid","HLP_R_UpLeg_Mid"})


class NativeGarmentTests(unittest.TestCase):
    def test_tapered_capsule_radii_follow_unreal_axes(self):
        from bp_garments.garment_collision import capsule
        vertices,_ = capsule(30.,8.,4.)
        self.assertAlmostEqual(vertices[:,2].min(),-19.)
        self.assertAlmostEqual(vertices[:,2].max(),23.)
        for length,r0,r1 in [(2.,5.,1.),(2.,1.,5.),(0.,4.,4.),(12.,4.,0.)]:
            with self.subTest(length=length,r0=r0,r1=r1):
                vertices,faces = capsule(length,r0,r1)
                self.assertAlmostEqual(vertices[:,2].min(),min(length/2-r0,-length/2-r1))
                self.assertAlmostEqual(vertices[:,2].max(),max(length/2+r0,-length/2+r1))
                self.assertTrue(all(len(f)==len(set(f)) for f in faces))

    def test_rotated_cloth_triangle_preserves_folds_and_static_skinning(self):
        import numpy as np
        import struct
        from bp_garments.garment_binding import RECORD, section_bindings
        tri = np.array([[0.,0.,0.],[1.,0.,0.],[0.,1.,0.]])
        points = np.array([[.2,.3,.04],[.4,.4,-.01],[.3,.2,0.]])
        gltf = points[:,[0,2,1]].copy()
        gltf[:,2] *= -1
        doc = {"meshes":[{"primitives":[{"attributes":{"POSITION":0},"material":0}]}],
               "materials":[{"name":"skirt"}],
               "accessors":[{"bufferView":0,"type":"VEC3","componentType":5126,"count":3}],
               "bufferViews":[{}]}
        for count in (1,5):
            rows = np.zeros((len(points),count),dtype=RECORD)
            bary = np.column_stack((1-points[:,:2].sum(1),points[:,:2]))
            rows["position"][:,:,:3] = bary[:,None,:]
            rows["position"][:,:,3] = -100*points[:,None,2]
            rows["indices"][:,:,:3] = [0,1,2]
            rows["indices"][-1,:,3] = 65535
            rows["weight"] = 1/count
            raw = struct.pack("<II",0,rows.size) + rows.tobytes()
            binary = gltf.astype("<f4").tobytes()
            (_,_,_,(_,ids,b,d,w)), = section_bindings(raw,doc,binary,tri)
            rotate = np.array([[1,0,0],[0,0,-1],[0,1,0]])
            moved = (tri @ rotate.T + [0,1,0])[ids]
            normal = np.cross(moved[:,:,1]-moved[:,:,0], moved[:,:,2]-moved[:,:,0])
            target = (moved*b[:,:,:,None]).sum(2) + normal*d[:,:,None]
            skinned = points + [0,0,.15]
            result = skinned + ((target-points[:,None])*w[:,:,None]).sum(1)
            np.testing.assert_allclose(result[:-1],(points @ rotate.T + [0,1,.15])[:-1],atol=2e-7)
            np.testing.assert_array_equal(result[-1],skinned[-1])
            self.assertEqual(list(section_bindings(raw,doc,binary,tri+.002)),[])

    def test_local_lod0_bindings_and_collision_shapes(self):
        import numpy as np
        from collections import Counter
        from bp_character.face_surface import load
        from bp_garments.garment_binding import section_bindings
        from bp_garments.garment_collision import collision_shapes
        from bp_garments.garment_asset import read_clothing
        from bp_assets.paths import CACHE
        folder = CACHE / "garment-physics"
        for name,count,influences,static,shapes,hz in (
                ("SK_CH_F000_bdu_jun_000_01",7614,1,257,8,300),
                ("SK_CH_F000_bdu_jpn_001_04",1565,5,300,5,100)):
            with self.subTest(mesh=name):
                path = next(folder.rglob(name+".uasset"),None)
                collider = next(folder.rglob(name.replace("jpn_001_04","jpn_001_01")+"_Physics.uasset"),None)
                if path is None or collider is None:
                    self.skipTest("requires local cooked garment and physics package")
                cloth, = read_clothing(path)
                xyz = cloth.xyz
                doc,binary = load(name)
                (_,_,_,(pts,idx,b,d,w)), = section_bindings(cloth.render_data,doc,binary,xyz)
                self.assertEqual(idx.shape,(count,influences,3))
                self.assertEqual((w.sum(1)==0).sum(),static)
                vertices = xyz[idx]
                normal = np.cross(vertices[:,:,1]-vertices[:,:,0], vertices[:,:,2]-vertices[:,:,0])
                normal /= np.maximum(1e-12,np.linalg.norm(normal,axis=2,keepdims=True))
                projected = (vertices*b[:,:,:,None]).sum(2) + normal*d[:,:,None]
                err = np.linalg.norm(projected-pts[:,None,:],axis=2)
                self.assertLess(err[w>0].max(),1.e-6)
                self.assertEqual(cloth.config["SolverFrequency"],hz)
                body_shapes = list(collision_shapes(collider,doc,binary))
                self.assertEqual(len(body_shapes),shapes)
                for _,v,faces in body_shapes:
                    edges = Counter(tuple(sorted((a,b))) for face in faces for a,b in zip(face,face[1:]+face[:1]))
                    self.assertEqual(set(edges.values()),{2})
                    tris = np.asarray([(f[0],f[j],f[j+1]) for f in faces for j in range(1,len(f)-1)])
                    a,b,c = v[tris].transpose(1,0,2)
                    normal = np.cross(b-a,c-a)
                    self.assertGreater(np.linalg.norm(normal,axis=1).min(),1e-12)
                    self.assertGreater((a*normal).sum()/6,0)


    def test_outfits_outside_the_original_two(self):
        from bp_garments.garment_asset import read_clothing
        from bp_garments.garment_binding import helper_sections,section_bindings
        from bp_character.face_surface import load
        from bp_assets.paths import CACHE,unique_asset
        for name,count,particles,hz in (("SK_CH_F000_bdu_jpn_001_05",2324,608,150),
                                        ("SK_CH_F000_bdu_drs_001_03",7234,364,200)):
            path = unique_asset(CACHE/"garment-physics",name+".uasset")
            if not path: self.skipTest("requires locally extracted alternate equipment")
            cloth, = read_clothing(path)
            doc,binary = load(name)
            (_,_,_,mapping), = section_bindings(cloth.render_data,doc,binary,cloth.xyz)
            self.assertEqual(helper_sections(doc,binary,[cloth]),{7 if particles==608 else 2})
            self.assertEqual((len(mapping[0]),len(cloth.xyz),cloth.config["SolverFrequency"]),
                             (count,particles,hz))
            self.assertGreater(cloth.config["SelfCollisionRadius"],0)
            self.assertEqual(set(cloth.maps),{1,2,3})

    def test_winter_variant_uses_external_config_and_separate_render_section(self):
        from bp_garments.garment_asset import read_clothing,read_override
        from bp_garments.garment_binding import helper_sections,section_bindings
        from bp_garments.garment_collision import collision_shapes
        from bp_character.face_surface import load
        from bp_assets.part_presets import extract
        from bp_assets.paths import CACHE
        from pathlib import Path
        folder = CACHE / "garment-physics"
        mesh = next(folder.rglob("SK_CH_F000_bdu_wnt_001_05.uasset"),None)
        if not mesh:
            self.skipTest("requires the local winter outfit")
        cloth, = read_clothing(mesh)
        package,obj = cloth.override
        self.assertEqual(obj,"ClothConfig_F000_bdu_wnt_001_01")
        doc,binary = load(mesh.stem)
        self.assertEqual(helper_sections(doc,binary,[cloth]),{1})
        (section,base,_,mapping), = section_bindings(cloth.render_data,doc,binary,cloth.xyz)
        self.assertEqual((section,base,len(mapping[0]),len(cloth.xyz)),(2,25861,8468,334))
        self.assertEqual(int((mapping[-1].sum(1)>0).sum()),7846)
        from bp_garments.garment_limits import attachment_paths,rest_self_distance
        anchors,lengths = attachment_paths(cloth.xyz,cloth.triangles,cloth.inverse_masses==0)
        self.assertTrue((cloth.inverse_masses[anchors]==0).all())
        self.assertEqual(int((lengths==0).sum()),128)
        self.assertGreater(lengths.min(),-1.)
        thickness = rest_self_distance(cloth.xyz,cloth.triangles,.06)
        self.assertAlmostEqual(thickness,.00988242,places=6)
        deps = extract([package,cloth.collider],folder,Path("missing-tool"),folder)
        if package not in deps or cloth.collider not in deps:
            self.skipTest("requires the referenced config and collision asset")
        values = read_override(deps[package],obj)
        self.assertEqual((values["SolverFrequency"],values["GravityScale"]),(200.,2.))
        self.assertEqual(len(list(collision_shapes(deps[cloth.collider],doc,binary))),9)
