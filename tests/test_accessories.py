"""Accessory export checks using synthetic game rows, section buffers and physics curves."""
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from xml.etree import ElementTree

import numpy as np

from bp_fitting.accessory_fit import read_offset
from bp_garments.garment_bones import plane_limits
from bp_garments.kimono_sleeves import accessory_capsule_fit, constrained_direction, fit_accessory_limits
from bp_assets.part_presets import fname
from bp_assets.player_parts import (ACCESSORY_TABLE, MAIN_TABLE, Part, accessory_packages,
                          body_variant, mesh_list, resolve_parts)
from bp_character.static_mesh import accessory_package, convert, sections
from vrc.garment_chains import prepare


class AccessoryTests(unittest.TestCase):
    def test_socket_scale_preserves_original_profile_and_transforms_plane(self):
        from bp_garments.garment_bones import mounted_profile
        cfg = dict(dummy=.5, dummy_direction={"end": [0,0,1]}, Radius=.06,
                   planes=[("base", [1,0,0], [1,0,1])],
                   colliders=[("base", [0,0,0], [0,0,1], .1)])
        points = {"end": np.array([0,0,1])}
        result, posed = mounted_profile(cfg, ["end"], points, [.7,.7,.65])
        self.assertAlmostEqual(result["dummy"], .325)
        self.assertAlmostEqual(result["Radius"], .042)
        np.testing.assert_allclose(posed["end"], [0,0,.65])
        self.assertAlmostEqual(result["colliders"][0][-1], .07)
        self.assertAlmostEqual(np.dot(result["planes"][0][-1], [.7,0,-.65]), 0.)
        self.assertEqual(cfg["dummy"], .5)
        np.testing.assert_array_equal(points["end"], [0,0,1])
        with self.assertRaises(ValueError):
            mounted_profile(cfg, ["end"], points, [1,0,1])

    def test_hair_extension_is_selected_by_parent_not_slot(self):
        from bp_lighting.materials import hair_extension
        variant = "Parent = MaterialInstanceConstant'/Game/Character/Creation/C000/Accessory/Back/Edge.Edge'"
        hair = "Parent = MaterialInstanceConstant'/Game/Character/Material/MI_CH_AvatarHairExte.MI_CH_AvatarHairExte'"
        with patch("bp_lighting.materials.material_chain", return_value=[variant, hair]):
            self.assertTrue(hair_extension("AccHair"))
        with patch("bp_lighting.materials.material_chain", return_value=[variant, hair.replace("HairExte","Costume")]):
            self.assertFalse(hair_extension("AccBuckle"))

    def test_lace_uses_packed_alpha_only_for_punched_blended_fabric(self):
        try:
            import bpy
        except ImportError:
            self.skipTest("Requires Blender")
        from bp_lighting.materials import apply_accessory_effects
        image = bpy.data.images.new("Shared SP", width=4, height=4, alpha=True)
        self.addCleanup(bpy.data.images.remove, image)
        image.alpha_mode = "CHANNEL_PACKED"
        for family, opacity, punch, has_map, lace in (
                ("CostumeBlend", .7, True, True, True),
                ("CostumeBlend", 1., True, True, True),  # face veil, all coverage is in SP
                ("CostumeBlend", .7, False, True, False),
                ("CostumeBlend", .7, True, False, False),
                ("Armor", 1., True, True, False),
                ("Costume", 1., True, True, False)):
            with self.subTest(family=family, opacity=opacity, punch=punch, has_map=has_map):
                mat = bpy.data.materials.new("Fabric")
                self.addCleanup(bpy.data.materials.remove, mat)
                mat.use_nodes = True
                tree = mat.node_tree
                shader = next(n for n in tree.nodes if n.type == "BSDF_PRINCIPLED")
                if has_map:
                    mask = tree.nodes.new("ShaderNodeTexImage")
                    mask.image = image
                    mask.label = "BP Specular mask"
                effects = dict(blend=family == "CostumeBlend", opacity=opacity, glow=[0]*3, glow2=[0]*3)
                with patch("bp_lighting.materials.accessory_effects", return_value=effects), \
                     patch("bp_lighting.materials.material_switch", return_value=punch):
                    apply_accessory_effects(mat, shader, family)
                alpha = shader.inputs["Alpha"]
                self.assertEqual(alpha.is_linked, lace)
                self.assertEqual(json.loads(mat.get("bp_accessory_effects", "{}")).get("punchThrough", False), lace)
                if lace:
                    coverage = alpha.links[0].from_node
                    self.assertEqual(coverage.operation, "MULTIPLY")
                    self.assertEqual(coverage.inputs[0].links[0].from_socket, mask.outputs["Alpha"])
                    self.assertAlmostEqual(coverage.inputs[1].default_value, opacity)
                    self.assertTrue(mat.use_backface_culling)
                    self.assertEqual(mat.surface_render_method, "BLENDED")
                else:
                    self.assertAlmostEqual(alpha.default_value, opacity if effects["blend"] else 1.)

    def test_accessory_emission_and_blend_are_separate(self):
        from bp_lighting.materials import accessory_effects
        values = {"Opacity": .5, "EmissiveStrength": 2., "Emissive2Strength": 0.}
        with patch("bp_lighting.materials.material_scalar", side_effect=lambda n,k,d: values.get(k,d)), \
                patch("bp_lighting.iris_material.emission_color", return_value=[.2,.3,.4]):
            item = accessory_effects("Sphere", "CostumeBlend")
            self.assertEqual(item["opacity"], .5)
            self.assertEqual(item["glow"], [.4,.6,.8])
            self.assertEqual(item["glow2"], [0.,0.,0.])
            self.assertEqual(accessory_effects("Buckle", "Costume")["opacity"], 1.)

    def test_undyed_frame_uses_its_blue_region_even_with_partial_material(self):
        from bp_lighting.save_colors import costume_inks
        white = (1., 1., 1.)
        frame = (.55, .4675, .385)
        inks = {"Black": (.27,) * 3, "Blue": frame}
        part = {"parts_name": "acc_hdm_gls_002_000", "parts_color_id": 0}
        self.assertEqual(costume_inks(part, inks, [white] * 4, True),
                         [inks["Black"], white, white, frame])
        dyed = (.4, .5, .6)
        self.assertEqual(costume_inks(part, inks, [white, dyed, white, white], True)[3], dyed)
        part["parts_color_id"] = 1
        self.assertEqual(costume_inks(part, inks, [white] * 4, True), [white] * 4)

    def test_glasses_use_instance_alpha_or_inherited_clear_lens(self):
        from bp_lighting.materials import glasses_parameters
        parent = """BlendMode = BLEND_Translucent (2)
        Value = { R=0, G=0, B=0, A=0 }
        Name = BaseColor_Black
        Texture = Texture2D'/Game/Common/Glasses.Glasses'
        Name = LensTexture"""
        instance = """Parent = Material3'/Game/Character/Material/M_CH_Glasses.M_CH_Glasses'
        ParameterInfo = { Name=LensScale } ParameterValue = -3.55
        ParameterInfo = { Name=SpecularIntensity } ParameterValue = 0.5
        BlendMode = BLEND_Translucent (2)"""
        with patch("bp_lighting.materials.material_chain") as chain:
            for alpha in (0., .3, .98):
                tint = ("ParameterInfo = { Name=BaseColor_Black } ParameterValue = "
                        "{ R=0.000313, G=0.000138, B=9.4e-05, A=" + str(alpha) + " }")
                chain.return_value = [instance + ("\n" + tint if alpha else ""), parent]
                lens = glasses_parameters("MI_CH_Glasses.001")
                expected = (.000313, .000138, .000094, alpha) if alpha else (0.,) * 4
                self.assertEqual(lens["tint"], expected)
                self.assertEqual(lens["mask"], "/Game/Common/Glasses.Glasses")
                self.assertEqual(lens["scale"], -3.55)
                self.assertEqual(lens["intensity"], .5)
            chain.return_value = [instance.replace("BLEND_Translucent", "BLEND_Opaque"), parent]
            self.assertIsNone(glasses_parameters("MI_CH_Glasses"))
            chain.return_value = [instance.replace("M_CH_Glasses", "M_CH_AvatarCostume")]
            self.assertIsNone(glasses_parameters("M_CH_C000_acc_hdm_gls_002_000"))

    def test_contact_preserves_length_and_bend_at_the_cone_rim(self):
        # Free projection onto the contact plane would exceed the 40 degree limit.
        angle = np.deg2rad(40.)
        for sign in (-1., 1.):
            rest, normal = [1.,0.,0.], [0.,sign,0.]
            point = constrained_direction(rest, [np.cos(angle),0.,np.sin(angle)], normal, .5, angle)
            self.assertAlmostEqual(np.linalg.norm(point), 1.)
            self.assertAlmostEqual(point @ normal, .5)
            self.assertAlmostEqual(point @ rest, np.cos(angle))
            self.assertGreater(point[2], 0.)
            # When no contact-free direction is reachable, stop at the bend limit.
            point = constrained_direction(rest, rest, normal, 1.2, angle)
            self.assertAlmostEqual(point @ normal, np.sin(angle))
            self.assertAlmostEqual(point @ rest, np.cos(angle))

    def test_contact_for_rotated_and_rapidly_moving_capsules(self):
        rng = np.random.default_rng(429)
        for _ in range(200):
            rest, tangent, _ = np.linalg.qr(rng.normal(size=(3, 3)))[0]
            normal = rng.normal(size=3)
            normal /= np.linalg.norm(normal)
            limit = rng.uniform(.05, np.pi)
            tilt = rng.uniform(0., limit)
            candidate = rest*np.cos(tilt) + tangent*np.sin(tilt)
            # A known point inside the bend cone guarantees the plane is reachable.
            height = normal @ (rest*np.cos(tilt)-tangent*np.sin(tilt))
            point = constrained_direction(rest, candidate, normal, height, limit)
            self.assertAlmostEqual(np.linalg.norm(point), 1.)
            self.assertGreaterEqual(point @ rest, np.cos(limit)-1e-8)
            self.assertGreaterEqual(point @ normal, height-1e-8)

    def test_capsule_clearance_uses_both_branches_and_is_idempotent(self):
        a, b = [0,0,0], [0,.32235,0]
        left = [([.22054,.1,0],.04)]
        right = [([-.230,.1,0],.04), ([-.21573,.2,0],.04)]
        for branches in ((left, right), (right, left)):
            def fit(r):
                samples = [("shared",a,b,r,points) for points in branches]
                samples += [("clear",a,b,.15,right), ("sphere",a,a,.2,left),
                            ("beyond_cap",a,b,.2,[([0,.65,0],.04)])]
                return accessory_capsule_fit(samples)
            result = fit(.196932)
            self.assertEqual(list(result), ["shared"])
            self.assertAlmostEqual(result["shared"], .17523)
            self.assertFalse(fit(result["shared"]))

    def test_unsupported_variant_does_not_abort_other_slots(self):
        rows = {"glasses": ("AccessoryHeadMid", {"F000":"CP_glasses"}),
                "tail": ("AccessoryHipBack", {"M000":"CP_tail", "F000":"CP_tail"})}
        slots = {"accessory1":{"parts_name":"glasses"}, "accessory8":{"parts_name":"tail"}}
        with patch("bp_assets.player_parts.warn") as warn:
            packages, sockets = accessory_packages(rows, dict(slots, gender=0, body_type=3), slots)
            self.assertEqual(packages, {"accessory8":"CP_tail"})
            self.assertEqual(sockets, {"accessory8":"AccessoryHipBack"})
            self.assertIn("M200", warn.call_args.args[0])
            packages, _ = accessory_packages(rows, dict(slots, gender=1, body_type=3), slots)
            self.assertEqual(packages["accessory1"], "CP_glasses")
            warn.assert_called_once()

    def test_blender_mount_rotation_tip_and_shared_limit(self):
        # A local Y capsule along rig -X. Only the second branch's virtual tip overlaps.
        class Translation:
            def __init__(self, offset):
                self.offset = offset

            def __matmul__(self, point):
                return self.offset + point

        driver = SimpleNamespace(matrix_local=np.array([[0,-1,0],[1,0,0],[0,0,1]]))
        rig = SimpleNamespace(data=SimpleNamespace(bones={"Root_J":driver}))
        branches = {}
        for name, side, width in (("left", 1, 1.), ("right", -1, 3.)):
            head = np.array([-.1,.32*side,0])
            leaf = SimpleNamespace(head_local=head, matrix_local=Translation(head))
            limit = ("Root_J",np.zeros(3),np.array([0,.2,0]),.20)
            branches[name] = ([SimpleNamespace(bone=leaf)], dict(dummy=.05, Radius=2.),
                              2., [limit], np.array([0,-side,0]), [dict(Radius=width)], [])
        fit_accessory_limits(branches, rig)
        for branch in branches.values():
            self.assertAlmostEqual(branch[3][0][3], .22 - .06 - .0005)

    def test_gui_option_is_independent(self):
        root = Path(__file__).resolve().parents[1]
        view = ElementTree.parse(root / "studio.xaml")
        key = "{http://schemas.microsoft.com/winfx/2006/xaml}Name"
        check = [node for node in view.iter() if node.get(key) == "Accessories"]
        self.assertEqual(len(check), 1)
        self.assertEqual(check[0].get("Content"), "{DynamicResource T.Accessories}")
        ui = (root / "studio-ui.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("EnvironmentVariables['BP_ACCESSORIES'] = if ($ui.Accessories.IsChecked)", ui)

    def test_sparse_equipment_and_disabled_path(self):
        appearance = {"gender": 1, "body_type": 8, "accessory1": {"parts_name": "None"},
                      "accessory8": {"parts_name": "tail"}, "accessory9": {"parts_name": "ring"}}
        data = {MAIN_TABLE: {"bhd_000": ("BackOfHead", {"F000":"CP_back"})},
                ACCESSORY_TABLE: {"tail": ("AccessoryHipBack", {"F000":"CP_base", "F100":"CP_tail"}),
                                  "ring": ("AccessoryFinger", {"F000":"CP_ring"})}}
        requested = []
        def extract(names, *_):
            requested.extend(names)
            return {name: name for name in names}
        def read(name, *, accessory):
            self.assertEqual(accessory, name != "CP_back")
            return Part(("/Game/" + name.replace("CP", "SK"),), (), 0, -1, -1, [])
        with TemporaryDirectory() as tmp, patch("bp_assets.player_parts.extract", extract), \
                patch("bp_assets.player_parts.read_part_table", data.__getitem__), patch("bp_assets.player_parts.read_part", read), \
                patch("bp_assets.player_parts.mesh_refs", {}):
            def select(row, targets):
                return resolve_parts(row, Path(tmp), None, None, accessory_locations=targets)[0]
            self.assertEqual(select(appearance, None), {"head_back":"SK_back"})
            self.assertEqual(select({"gender":1}, {}), {"head_back":"SK_back"})
            self.assertNotIn(ACCESSORY_TABLE, requested)
            slots = {}
            self.assertEqual(select(appearance, slots),
                             {"head_back":"SK_back", "accessory8":"SK_tail", "accessory9":"SK_ring"})
            self.assertEqual(slots, {"accessory8":"AccessoryHipBack", "accessory9":"AccessoryFinger"})
            self.assertEqual(requested.count(ACCESSORY_TABLE), 1)

    def test_unavailable_row_has_no_fallback_mesh(self):
        with patch("bp_assets.player_parts.warn") as warn:
            self.assertEqual(accessory_packages({"empty": ("AccessoryHipBack", {})},
                {"gender": 0, "accessory8":{"parts_name":"empty"}}, ["accessory8"]), ({}, {}))
            warn.assert_called_once()
        self.assertEqual(body_variant({"gender": 1, "body_type": None}), "F000")

    def test_variant_offset_in_centimeters(self):
        names = ["F100", "StructProperty", "Translation", "Vector"]
        tag = fname(names,"Translation")+fname(names,"StructProperty")+struct.pack("<ii",12,0)
        row = tag+fname(names,"Vector")+bytes(17)+struct.pack("<3f",1,2,3)
        with TemporaryDirectory() as tmp, patch("bp_fitting.accessory_fit.names_from_header", return_value=names):
            path = Path(tmp) / "offset.uasset"
            path.touch()
            path.with_suffix(".uexp").write_bytes(fname(names,"F100")+fname(names,"StructProperty")+
                struct.pack("<i",len(row))+bytes(29)+row)
            np.testing.assert_allclose(read_offset(path,"F100")[:3,3], [.01, .03, .02])
            np.testing.assert_array_equal(read_offset(path,"M000"), np.eye(4))

    def test_deep_accessory_cache_uses_short_work_dir_and_reuses_bulk_data(self):
        from bp_assets.paths import asset_index

        name = "SM_CH_C000_acc_hdt_wng_001_000"
        relative = Path("UmodelSaved/Game/Character/Creation/C000/Accessory/HeadTop") / (
            "C000_acc_hdt_wng_001_000/Model/" + name + ".uasset")
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / ("Studio " * 9 + "x") / "character-cache/pak-versions" / ("7" * 24) / "static-packages"
            folder.mkdir(parents=True)
            self.assertGreaterEqual(len(str(folder / relative)), 260)

            def save(args, *, cwd, **kwargs):
                self.assertNotEqual(cwd, folder)
                self.assertIn("-out=" + str(cwd), args)
                target = cwd / relative
                target.parent.mkdir(parents=True)
                for ext in (".uasset", ".uexp", ".ubulk"):
                    target.with_suffix(ext).write_bytes(ext.encode())
                return SimpleNamespace(returncode=0)

            tool = Path(tmp) / "umodel.exe"
            tool.touch()
            with patch("bp_assets.paths.subprocess.run", side_effect=save) as run:
                path = accessory_package(folder, name, tool, Path(tmp))
                self.assertEqual(path.parent, folder)
                for ext in (".uasset", ".uexp", ".ubulk"):
                    self.assertEqual(path.with_suffix(ext).read_bytes(), ext.encode())
                self.assertEqual(accessory_package(folder, name, tool, Path(tmp)), path)
                run.assert_called_once()
                self.assertFalse(run.call_args.kwargs["cwd"].exists())
            asset_index.cache_clear()

    def test_legacy_accessory_cache_and_incomplete_extraction(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            cached = folder / "UmodelSaved/Game/Model/SM_Old.uasset"
            cached.parent.mkdir(parents=True)
            cached.touch()
            cached.with_suffix(".uexp").touch()
            with patch("bp_character.static_mesh.extract", return_value={}) as save:
                self.assertEqual(accessory_package(folder, "SM_Old", None, None), cached)
                save.assert_not_called()
                self.assertIsNone(accessory_package(folder, "SM_Missing", None, None))
                self.assertFalse((folder / "SM_Missing.uasset").exists())

    def test_static_mesh_only_for_accessory_and_sections_kept(self):
        ref = "/Game/SM_ears.SM_ears"
        block = struct.pack("<4i", 1, 0, 0, 0)
        self.assertEqual(mesh_list([ref], block, accessory=True), ("/Game/SM_ears",))
        with self.assertRaises(ValueError):
            mesh_list([ref], block)
        data = bytearray(48 + 2 * 38)
        struct.pack_into("<I",data,44,2)
        struct.pack_into("<5I",data,48,1,0,1,0,2)
        struct.pack_into("<5I",data,86,0,3,1,1,3)
        tri = np.array([[0,1,2],[1,3,2]])
        self.assertEqual([slot for slot,_ in sections(data,tri,2)], [1,0])
        with self.assertRaises(ValueError):
            sections(data,tri,1)
        with self.assertRaises(ValueError):
            sections(data,np.vstack((tri,tri)),2)

    def test_static_mod_can_override_lod0_without_replacing_original_bulk(self):
        section = bytearray(48+38)
        struct.pack_into("<6I", section, 44, 1, 0, 0, 1, 0, 2)
        info = ([("/Game/hat", "hat")], section)
        def buffers(indices):
            return np.eye(3), np.eye(3), np.zeros((3,1,2)), np.array(indices), None
        stale = buffers([[0,1,2],[2,1,0]])
        matching = buffers([[0,1,2]])
        with TemporaryDirectory() as tmp:
            asset = Path(tmp)/"hat.uasset"
            out = asset.with_suffix(".glb")
            for ext in (".ubulk", ".uexp"):
                asset.with_suffix(ext).write_bytes(struct.pack("<I",12))
            with patch("bp_character.static_mesh.lod", return_value=stale):
                with self.assertRaisesRegex(ValueError, "LOD0"):
                    convert(asset, out, info)
                self.assertFalse(out.exists())
            with patch("bp_character.static_mesh.lod", side_effect=[stale, matching]):
                self.assertTrue(convert(asset, out, info))
            self.assertTrue(out.is_file())

    def test_static_glb_preserves_uv_layers_and_colors(self):
        from bp_assets.gltf_arrays import array
        section = bytearray(48+38)
        struct.pack_into("<6I", section,44,1,0,0,1,0,2)
        uv = np.arange(18,dtype="f").reshape(3,3,2)
        colors = np.arange(12,dtype="u1").reshape(3,4)
        lod = (np.eye(3), np.eye(3), uv, np.array([[0,1,2]]), colors)
        with TemporaryDirectory() as tmp, patch("bp_character.static_mesh.lod",return_value=lod):
            path = Path(tmp)/"ears.uasset"
            path.with_suffix(".uexp").write_bytes(struct.pack("<I",12))
            out = path.with_suffix(".glb")
            self.assertTrue(convert(path, out, ([("package","ears")],section)))
            blob = out.read_bytes()
        size, = struct.unpack_from("<I",blob,12)
        doc = json.loads(blob[20:20+size])
        buf = blob[28+size:]
        attrs = doc["meshes"][0]["primitives"][0]["attributes"]
        for i in range(3):
            np.testing.assert_array_equal(array(doc,buf,attrs[f"TEXCOORD_{i}"]),uv[:,i])
        np.testing.assert_array_equal(array(doc,buf,attrs["COLOR_0"]),colors)

    def test_plane_faces_rest_side(self):
        props = {"DrivingBone": ("",b""), "OffsetLocation": ("", struct.pack("<3f",0,0,5)),
                 "OffsetRotation": ("",bytes(12))}
        with patch("bp_garments.garment_bones.properties", return_value=(props, 0)), \
                patch("bp_garments.garment_bones.bone_name", return_value="Root_J"):
            planes = plane_limits([], struct.pack("<i",1), {"Root_J":np.eye(4),"tail":np.eye(4)}, "tail")
        self.assertEqual(planes[0][0],"Root_J")
        np.testing.assert_allclose(planes[0][1],[0,0,.05])
        np.testing.assert_allclose(planes[0][2],[0,0,-1])

    def test_wig_planes_follow_torso_offset_without_polluting_saved_profile(self):
        from bp_garments import garment_bones as bones
        driver = "Spine2_J__offset"
        shape = {"DrivingBone": ("", b""), "OffsetLocation": ("", struct.pack("<3f", 0, 0, 5)),
                 "OffsetRotation": ("", bytes(12))}
        pending = []
        with patch.object(bones, "properties", return_value=(shape, 0)), \
                patch.object(bones, "bone_name", return_value=driver):
            self.assertFalse(plane_limits([], struct.pack("<i", 1), {}, "lock", pending=pending))
        cfg = dict(planes=[], pending_planes=pending, colliders=[])
        raw = ("AB", {"lock": cfg}, {"lock": np.array([0., 0., .2])})
        frame = np.eye(4)
        frame[2, 3] = .3
        self.addCleanup(bones._shared_profile.cache_clear)
        with patch.object(bones, "linked_profile", return_value=raw), \
                patch.object(bones, "load", return_value=({}, None)), \
                patch.object(bones, "frames", return_value=([driver], [bones.B.T @ frame @ bones.U.T])):
            result = bones.equipped_profile("wig", "head", {"upper": "coat"})[1]["lock"]
            self.assertEqual(result["collider_slots"], {driver: "upper"})
            self.assertEqual(result["planes"][0][0], driver)
            np.testing.assert_allclose(result["planes"][0][1], [0, 0, .05])
            np.testing.assert_allclose(result["planes"][0][2], [0, 0, -1])
            with patch.object(bones, "warn") as warn:
                self.assertFalse(bones.equipped_profile("wig", "head", {})[1]["lock"]["planes"])
                warn.assert_called_once()
            self.assertEqual(cfg["planes"], [])

    def test_dynamic_branch_uses_length_curves_and_plane_without_action_pack(self):
        scene = {"bp_part_meshes":json.dumps({"accessory1":"ears", "accessory8":"tail"}),
                 "bp_part_packages":json.dumps({"accessory1":"CP_ears", "accessory8":"CP_tail"}),
                 "bp_accessories":json.dumps({"accessory1":{"skinned":False}, "accessory8":{"skinned":True}})}
        doc = {"nodes":[{"name":"a","children":[1]}, {"name":"b","children":[2]}, {"name":"c"}]}
        points = {n:np.array([0.,i,0.]) for i,n in enumerate("abc")}
        cfg = dict(excluded=set(), dummy=2., dummy_direction={"c":[0,1,0]}, colliders=[],
                   planes=[["Root_J",[0,0,0],[0,1,0]]], Radius=3., LimitAngle=60., gravity=[0,0,-5],
                   Stiffness=.005, Damping=.2, target_fps=30, WorldDampingLocation=.5, WorldDampingRotation=.5,
                   curves={"LimitAngle":[(0,0,0,0.,.4),(0,0,0,1.,.8)]})
        with patch("bp_character.face_surface.load", return_value=(doc,None)), \
                patch("bp_garments.garment_bones.linked_profile", return_value=("AB_test",{"a":cfg},points)) as profile:
            result = prepare(scene)
            profile.assert_called_once_with("CP_tail","tail")
        self.assertFalse(result["skipped"])
        chain, = result["chains"]
        self.assertEqual(chain["bones"],list("abc"))
        self.assertEqual(chain["planes"],cfg["planes"])
        np.testing.assert_allclose([j["angle"] for j in chain["perJoint"]],[30,36,48])
        self.assertAlmostEqual(chain["radius"],.03)
