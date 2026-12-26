"""Exercise the actual temporary glTF handoff without requiring Blender."""
import base64
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from character import import_part
from bp_fitting.clothing_fit import covered_stockings, filter_limb_faces, occupied_locations, resolve_limb_coverage
from bp_assets.gltf_arrays import array
from bp_assets.part_presets import fname


def fixture(names, alpha, component=5121):
    data = bytearray()
    model = {"materials": [{"name": name} for name in names],
             "accessors": [], "bufferViews": [], "meshes": [{"primitives": []}]}

    def add(values, kind, width):
        data.extend(bytes(-len(data) % 4))
        index = len(model["accessors"])
        model["bufferViews"].append({"buffer": 0, "byteOffset": len(data), "byteLength": values.nbytes})
        data.extend(values.tobytes())
        model["accessors"].append({"bufferView": index, "componentType": kind,
                                   "type": width, "count": len(values)})
        return index

    position = add(np.zeros((len(alpha), 3), "<f4"), 5126, "VEC3")
    rgba = np.zeros((len(alpha), 4), {5121: "u1", 5123: "<u2", 5126: "<f4"}[component])
    rgba[:, 3] = np.array(alpha) * {5121: 1, 5123: 257, 5126: 1/255}[component]
    color = add(rgba, component, "VEC4")
    model["accessors"][color]["normalized"] = component != 5126
    indices = add(np.arange(len(alpha), dtype="<u2"), 5123, "SCALAR")
    for i in range(len(names)):
        model["meshes"][0]["primitives"].append({
            "material": i, "attributes": {"POSITION": position, "COLOR_0": color}, "indices": indices})
    model["buffers"] = [{"uri": "src.bin", "byteLength": len(data)}]
    return model, bytes(data)


def embedded(model, index):
    view = model["bufferViews"][model["accessors"][index]["bufferView"]]
    raw = base64.b64decode(model["buffers"][view["buffer"]]["uri"].split(",")[1])
    return array(model, raw, index)


class LimbCoverageTests(unittest.TestCase):
    def test_only_true_nested_flags_claim_slots(self):
        names = ["None", "Gloves", "Shoes", "Lower", "SubLocation", "StructProperty",
                 "CharaPartsSubLocation", "BoolProperty"]
        def flag(key, value):
            return fname(names, key) + fname(names, "BoolProperty") + bytes(8) + bytes([value, 0])
        data = flag("Gloves", 1) + flag("Shoes", 0) + fname(names, "None")
        tag = (fname(names, "SubLocation") + fname(names, "StructProperty") + struct.pack("<ii", len(data), 0)
               + fname(names, "CharaPartsSubLocation") + bytes(17))
        with tempfile.TemporaryDirectory() as folder, patch("bp_assets.part_presets.names_from_header", return_value=names):
            cp = Path(folder) / "outfit.uasset"
            cp.touch()
            cp.with_suffix(".uexp").write_bytes(flag("Lower", 1) + tag + data + fname(names, "None"))
            self.assertEqual(occupied_locations(cp), {"Gloves"})
            from bp_assets.player_parts import read_part
            with patch("bp_assets.player_parts.names_from_header", return_value=names):
                self.assertEqual(read_part(cp).occupied, {"Gloves"})

    def test_glove_mask_selects_one_symmetric_sleeve_pair(self):
        from bp_fitting.clothing_fit import equipment_opacity_mask, sleeve_scales
        names = ["None", "OpacityMask", "CrtBoneScale", "FloatProperty", "IntProperty"]

        def field(key, value, kind="FloatProperty"):
            return fname(names, key) + fname(names, kind) + struct.pack("<iiBf", 4, 0, 0, value)

        with tempfile.TemporaryDirectory() as folder, patch("bp_assets.part_presets.names_from_header", return_value=names):
            cache = Path(folder)
            cp = cache / "part-presets" / "CP_test.uasset"
            cp.parent.mkdir()
            cp.touch()

            def resolve(mask, scale):
                cp.with_suffix(".uexp").write_bytes(field("OpacityMask", mask) + scale + fname(names, "None"))
                return sleeve_scales(cp.stem, cache, equipment_opacity_mask(cp.stem, cache))

            zero = field("CrtBoneScale", 0.)
            for mask, bone in ((.2, "ForeArm_UPPER3"), (.4, "ForeArm_UPPER2"),
                               (.6, "ForeArm_UPPER1"), (.8, "Arm_UPPER")):
                self.assertEqual(resolve(mask, zero), {f"CRT_{s}_{bone}": (1., .01, .01) for s in "LR"})
            for mask in (0., .1, .6001):
                self.assertEqual(resolve(mask, zero), {})
            for value in (b"", field("CrtBoneScale", 1.), field("CrtBoneScale", float("nan")),
                          field("CrtBoneScale", 0., "IntProperty")):
                self.assertEqual(resolve(.8, value), {})
            scales = resolve(.8, field("CrtBoneScale", .35))
            np.testing.assert_allclose(scales["CRT_L_Arm_UPPER"], [1., .35, .35])
            self.assertEqual(sleeve_scales(None, cache, .8), {})

    def test_costume_can_claim_a_separate_upper_inner_mesh(self):
        parts = dict(upper="dress", underwear_upper="top", underwear="bottom")
        packages = dict(upper="CP_dress", underwear_upper="CP_top", underwear="CP_bottom")
        owners = {}
        with patch("bp_fitting.clothing_fit.unique_asset", return_value=Path("dress.uasset")), \
             patch("bp_fitting.clothing_fit.occupied_locations", return_value={"UnderwearUpper"}):
            resolve_limb_coverage(parts, packages, Path("."), occupied_by=owners)
        self.assertEqual(owners, {"upper":{"underwear_upper"}})
        self.assertEqual(parts, dict(upper="dress", underwear="bottom"))
        self.assertNotIn("underwear_upper", packages)

    def test_station_uniform_rebuilds_inner_without_unlocking_latent_gloves(self):
        from bp_fitting.npc_costumes import replacements
        from wardrobe import compose, item
        for key in ("bdu_lqd_001_01", "bdu_npc_lqd_01"):
            a = dict(gender=1, upper=item(key), gloves=item("glv_naked"), shoes=item("sho_naked"))
            parts = dict(upper="SK_CH_F000_" + key, underwear="inner", gloves="hand", shoes="foot")
            cp = {"upper": "CP_CH_F000_" + key}
            self.assertEqual(replacements(a, parts, cp, False), {"underwear"})
            changed = compose(a, {"shoes": item("")}, {}, set())
            self.assertEqual(replacements(changed, parts, cp, False), {"underwear", "shoes"})
            self.assertNotIn("studio_replace", a["shoes"])
            self.assertFalse(replacements(changed, parts, cp, True))
            self.assertFalse(replacements(changed, dict(parts, upper="other"), cp, False))

    def test_only_explicitly_replaced_limbs_keep_their_own_mask(self):
        parts = dict(upper="dress", gloves="hand", shoes="foot", lower="legs")
        packages = dict(parts)
        owners = {}
        with patch("bp_fitting.clothing_fit.unique_asset", return_value=Path("dress.uasset")), \
             patch("bp_fitting.clothing_fit.occupied_locations", return_value={"Gloves", "Shoes", "Lower"}), \
             patch("bp_fitting.clothing_fit.equipment_opacity_mask", return_value=.4):
            masks = resolve_limb_coverage(parts, packages, Path("."), occupied_by=owners, replace={"shoes"})
        self.assertEqual(parts, {"upper": "dress", "shoes": "foot"})
        self.assertEqual(owners, {"upper": {"lower", "gloves"}})
        self.assertEqual(masks, {"gloves": 0., "shoes": .4})

    def test_caravan_boot_is_not_a_removable_sock_decoration(self):
        from bp_fitting.wardrobe_fit import _trim_faces
        mesh = SimpleNamespace(materials=[SimpleNamespace(name="M_CH_F000_bdl_mnt_000_00.001")],
                               polygons=[SimpleNamespace(material_index=0)])
        self.assertEqual(_trim_faces(mesh, {0: "trim"}, [], 1, 1.08), set())

    def test_closed_boot_and_decoration_use_geometry_even_with_identical_materials(self):
        from collections import namedtuple
        from bp_fitting.wardrobe_fit import _trim_faces
        point = namedtuple("Point", "x y z")
        faces = [SimpleNamespace(material_index=0, index=i, vertices=v,
                                 edge_keys=list(zip(v, v[1:] + v[:1])))
                 for i, v in enumerate(((0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)))]
        mesh = SimpleNamespace(materials=[SimpleNamespace(name="M_CH_F000_bdl_other")],
                               polygons=faces)
        for low, expected in ((.01, set()), (.35, set(range(4)))):
            pts = [point(.1, 0, low), point(.12, 0, low), point(.1, .03, low), point(.11, 0, .42)]
            self.assertEqual(_trim_faces(mesh, {0: "trim"}, pts, 1, .85), expected)
            self.assertEqual(_trim_faces(mesh, {0: "trim"}, pts, -1, .85), set())

    def test_only_the_split_cloth_boundary_moves(self):
        from bp_fitting.clothing_fit import inset_rims
        angle=np.arange(8)*np.pi/4
        center=np.array([.12,.5,0.])
        ring=center+.04*np.column_stack((np.cos(angle),np.zeros(8),np.sin(angle)))
        points=np.vstack((ring,ring,center+[0,.08,0],center-[0,.08,0]))
        faces=np.array([[offset+i,offset+(i+1)%8,end]
                        for offset,end in ((0,16),(8,17)) for i in range(8)])
        fitted=inset_rims(points,faces,np.arange(16)>=8,.1)
        np.testing.assert_allclose(fitted[:8],center+.9*(ring-center),atol=1e-8)
        np.testing.assert_array_equal(fitted[:8],fitted[8:16])
        np.testing.assert_array_equal(fitted[16:],points[16:])
        np.testing.assert_array_equal(points[:8],ring)

    def test_similar_color_on_the_torso_is_preserved(self):
        model, source = fixture(["M_CH_F000_bdu_dress"], [51]*6)
        model.update(skins=[{"joints": [0, 1]}], nodes=[{"name": "HLP_L_ForeArm_Btm"}, {"name": "Spine2"}])
        joints = np.zeros((6,4), dtype="u1")
        joints[3:, 0] = 1
        weights = np.zeros_like(joints)
        weights[:, 0] = 255
        attrs = model["meshes"][0]["primitives"][0]["attributes"]
        for name, values in (("JOINTS_0", joints), ("WEIGHTS_0", weights)):
            attrs[name] = len(model["accessors"])
            model["accessors"].append({"bufferView": len(model["bufferViews"]), "componentType": 5121,
                                       "count": 6, "type": "VEC4"})
            model["bufferViews"].append({"buffer": 0, "byteOffset": len(source), "byteLength": values.nbytes})
            source += values.tobytes()
        model["buffers"][0]["byteLength"] = len(source)
        self.assertEqual(filter_limb_faces(model, source, glove_mask=.8), (1, set()))
        np.testing.assert_array_equal(embedded(model, model["meshes"][0]["primitives"][0]["indices"]).ravel(),
                                      [3,4,5])

    def test_audit_checks_intermediate_alpha_against_dominant_bone(self):
        from tools.audit_limb_coverage import check

        # The mnq forearm includes alpha 71 and 76 between the 51 and 102 bands.
        for slot, family, joint, mask in (("upper", "bdu", "HLP_L_ForeArm_Btm", "gloves"),
                                          ("lower", "bdl", "R_Ankle_J", "shoes")):
            with self.subTest(slot=slot):
                model, source = fixture([f"M_CH_skin_F000_{family}_mnq"], [51, 71, 76] * 4)
                model.update(skins=[{"joints": [1, 0]}], nodes=[{"name": joint}, {"name": "Spine2"}])
                attrs = model["meshes"][0]["primitives"][0]["attributes"]
                joints = np.tile(np.array([0, 1, 0, 0], dtype="u1"), (12, 1))
                weights = np.zeros_like(joints)
                weights[:5] = (55, 200, 0, 0)
                weights[5:9] = (200, 55, 0, 0)
                for key, values in (("JOINTS_0", joints), ("WEIGHTS_0", weights)):
                    attrs[key] = len(model["accessors"])
                    model["accessors"].append({"bufferView": len(model["bufferViews"]),
                                               "componentType": 5121, "count": 12, "type": "VEC4"})
                    model["bufferViews"].append({"buffer": 0, "byteOffset": len(source), "byteLength": values.nbytes})
                    source += values.tobytes()
                model["buffers"][0]["byteLength"] = len(source)
                masks = {"shoes": 0., "gloves": 0., mask: .4}
                counts = check(model, source, slot, masks)
                self.assertEqual((counts[mask], counts["boundary"], counts["kept"]), (1, 1, 3))
                with patch("tools.audit_limb_coverage.filter_limb_faces", return_value=(0, set())):
                    with self.assertRaises(AssertionError):
                        check(model, source, slot, masks)

    def test_audit_without_skin_requires_known_bands_and_all_three_corners(self):
        from tools.audit_limb_coverage import check

        model, source = fixture(["M_CH_skin_F000_bdl_000"], [50, 51, 52, 51, 71, 76, 0, 0, 0, 255, 255, 255])
        counts = check(model, source, "lower", {"shoes": 1., "gloves": 0.})
        self.assertEqual((counts["shoes"], counts["boundary"], counts["kept"]), (1, 1, 3))

    def test_independent_masks_preserve_cuff_and_other_materials(self):
        names = ["M_CH_skin_M000_bdu_000", "M_CH_M000_bdu_sleeve", "M_CH_skin_M000_bdl_000",
                 "M_CH_M000_bdl_dress_socks", "M_CH_M000_sho_socks", "M_CH_M000_glv_01", "other"]
        for kind in (5121, 5123, 5126):
            with self.subTest(component=kind):
                model, binary = fixture(names, [50,51,51, 102,102,102, 102,102,153,
                                                0,0,0, 255,255,255, 25,25,25], kind)
                cuts = {}
                result = filter_limb_faces(model, binary, shoe_mask=.4, glove_mask=.2, cuts=cuts)
                self.assertEqual(result, (6, set()))
                self.assertEqual(cuts, dict(zip(names, [1,1,2,2])))
                for i, prim in enumerate(model["meshes"][0]["primitives"]):
                    if i >= 4:
                        self.assertEqual(prim["indices"], 2)
                    else:
                        kept = embedded(model, prim["indices"])
                        np.testing.assert_array_equal(kept.ravel(), np.arange(3 if i < 2 else 6, 18))

    def test_missing_or_untrusted_attributes_are_not_cut(self):
        model, data = fixture(["M_CH_F000_bdl_socks"] * 4, [51]*3)
        prim = model["meshes"][0]["primitives"]
        prim[0]["mode"] = 1
        del prim[1]["attributes"]["COLOR_0"]
        del prim[2]["material"]
        model["accessors"][1]["normalized"] = False
        self.assertEqual(filter_limb_faces(model, data, shoe_mask=.6), (0, set()))

    def test_slots_and_source_ids_through_import(self):
        model, binary = fixture(["M_CH_F000_bdl_socks", "M_CH_F000_bdu_sleeve"], [51]*3)
        imports = []
        def read(filepath):
            imports.append(json.loads(Path(filepath).read_bytes()))
        bpy = SimpleNamespace(ops=SimpleNamespace(import_scene=SimpleNamespace(gltf=read)))
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, bpy=bpy):
            asset = Path(folder) / "test.gltf"
            asset.write_text(json.dumps(model))
            (asset.parent / "src.bin").write_bytes(binary)
            for slot in ("shoes", "gloves"):
                self.assertTrue(import_part(asset, slot, glove_mask=.8, shoe_mask=.6))
                self.assertEqual(len(imports[-1]["meshes"][0]["primitives"]), 2)
            self.assertTrue(import_part(asset, "lower", glove_mask=.8, shoe_mask=.6))
            doc = imports[-1]
            surviving, = doc["meshes"][0]["primitives"]
            self.assertEqual(surviving["material"], 1)
            ids = embedded(doc, surviving["attributes"]["_BP_CLOTH_ID_LOWER"])
            np.testing.assert_array_equal(ids[:, 0], [4,5,6])
            self.assertFalse(import_part(asset, "upper", glove_mask=.8, shoe_mask=.6))
            self.assertEqual(len(imports), 3)
            self.assertEqual(json.loads(asset.read_bytes()), model)
            self.assertEqual((asset.parent / "src.bin").read_bytes(), binary)

    def test_occupied_slots_cannot_drive_masks(self):
        parts = dict(upper="dress", lower="pants", gloves="glove", shoes="boot")
        packages = parts.copy()
        with patch("bp_fitting.clothing_fit.unique_asset", return_value="dress"), \
             patch("bp_fitting.clothing_fit.occupied_locations", return_value={"Lower", "Gloves"}), \
             patch("bp_fitting.clothing_fit.equipment_opacity_mask", return_value=.4) as mask:
            result = resolve_limb_coverage(parts, packages, Path("."))
        self.assertEqual(parts, {"upper": "dress", "shoes": "boot"})
        self.assertEqual(packages, parts)
        self.assertEqual(result, {"gloves": 0, "shoes": .4})
        mask.assert_called_once_with("boot", Path("."))

    def test_shoe_insteps_and_masked_cuffs_never_enter_fallback(self):
        class Obj(dict):
            type = "MESH"
            data = SimpleNamespace(materials=[SimpleNamespace(name="M_CH_F000_bdl_dress_socks.001")],
                                   polygons=[SimpleNamespace(material_index=0, vertices=(0,1,2))])
        scene = SimpleNamespace(objects=[Obj(bp_slot="shoes"), Obj(bp_slot="upper")])
        self.assertEqual(covered_stockings(scene, {"upper": {"M_CH_F000_bdl_dress_socks": 88}}), 0)

    def test_gacha_fit_matches_entire_variant_and_preserves_shared_positions(self):
        from bp_fitting.clothing_fit import fit_gacha_costume
        names = ["thigh", "arms", "other_thigh"] + [
            f"M_CH_F000_{part}_gca_000_ex02" for part in ("bdu", "bdl", "cloak")]
        model, raw = fixture(names, [255] * 6)
        positions = np.array([[.16,.93,.01],[.48,1.11,.02],[-.16,.93,.01],
                              [.03,1.59,.02],[.15,.20,.04],[.50,1.35,.03]], "<f4")
        raw = positions.tobytes() + raw[positions.nbytes:]
        sections = model["meshes"][0]["primitives"]
        for i, count in enumerate((166, 1614, 165, 11016, 7359, 5964)):
            values = np.full(3*count, i, "<u2")
            sections[i]["indices"] = len(model["accessors"])
            model["accessors"].append(dict(bufferView=len(model["bufferViews"]), count=len(values),
                                           componentType=5123, type="SCALAR"))
            model["bufferViews"].append(dict(buffer=0, byteOffset=len(raw), byteLength=values.nbytes))
            raw += values.tobytes()
        model["buffers"][0]["byteLength"] = len(raw)
        model["materials"][5]["name"] = "other"
        self.assertFalse(fit_gacha_costume(model, raw))
        model["materials"][5]["name"] = names[5]
        self.assertTrue(fit_gacha_costume(model, raw))
        for i, section in enumerate(sections):
            key = section["attributes"]["POSITION"]
            if i >= 3:
                self.assertEqual(key, 0)
                continue
            delta = np.linalg.norm(embedded(model, key) - positions, axis=1)
            self.assertEqual(np.flatnonzero(delta).tolist(), [i])
            self.assertLess(delta[i], .006)

    def test_buckle_keeps_original_sock_opening_and_only_changes_matching_shoe(self):
        from bp_fitting.clothing_fit import fit_boot_buckle
        model, _ = fixture(['M_CH_F000_sho_cmn_002'], [255]*6)
        source = np.array([[.162,.433,.01],[-.162,.433,.01],[.12,.433,.01],
                           [.162,.02,.01],[.162,.60,.01],[.162,.433,.01]], '<f4')
        attrs = model['meshes'][0]['primitives'][0]['attributes']
        self.assertFalse(fit_boot_buckle(model,source.tobytes(),'other'))
        self.assertEqual(attrs['POSITION'],0)
        self.assertTrue(fit_boot_buckle(model,source.tobytes(),'SK_CH_F000_bdl_mdn_001_03'))
        fitted = embedded(model,attrs['POSITION'])
        expected = source.copy()
        expected[[0,1,5],0] += [.002,-.002,.002]
        np.testing.assert_allclose(fitted,expected,atol=1e-7)
        self.assertEqual(model['accessors'][attrs['POSITION']]['count'],len(source))

    def test_folded_cuff_falloff_preserves_axis_and_split_vertices(self):
        from bp_fitting.clothing_fit import taper_rim
        angles = np.arange(8)*np.pi/4
        center = [.25,1.3,0]
        rim = center+.04*np.column_stack([np.cos(angles),np.zeros(8),np.sin(angles)])
        points = np.vstack([rim,rim,rim+[0,.0125,0],rim+[0,.04,0]])
        faces = np.array([[base+i,base+(i+1)%8,i+16] for base in (0,8) for i in range(8)])
        # The last group lies beyond the falloff; it must not be part of the cut.
        faces[8:,2] += 8
        fitted = taper_rim(points,faces,np.arange(16)>=8,.10)
        np.testing.assert_allclose(fitted[:8],center+.90*(rim-center),atol=2e-6)
        np.testing.assert_array_equal(fitted[:8],fitted[8:16])
        np.testing.assert_allclose(fitted[16:24],center+.95*(rim-center)+[0,.0125,0],atol=2e-6)
        np.testing.assert_array_equal(fitted[24:],points[24:])
        np.testing.assert_array_equal(fitted[:,1],points[:,1])


class UnlockedLowerTests(unittest.TestCase):
    def test_only_fully_coincident_leg_faces_are_masked(self):
        from bp_fitting.clothing_fit import coincident_faces
        tri = np.array([[0.,0.,0.], [1.,0.,0.], [0.,1.,1.]])
        shifted = tri.copy()
        shifted[0,1] += .001
        inner = [tri, tri[::-1], shifted, tri + .01]
        outer = [np.roll(tri, 1, axis=0) + .000005]
        self.assertEqual(coincident_faces(inner, outer).tolist(), [True,False,False,False])
        self.assertFalse(coincident_faces(inner, []).any())
