"""Transfer secondary chains declared by an equipped part's animation blueprint."""
import json
from pathlib import Path
import sys


def prepare(scene):
    from face_surface import load
    from garment_bones import equipped_profile, chain_settings, mounted_profile
    from player_parts import SECONDARY_BONE_SLOTS

    meshes = json.loads(scene.get("bp_part_meshes", "{}"))
    packages = json.loads(scene.get("bp_part_packages", "{}"))
    mounts = json.loads(scene.get("bp_accessories", "{}"))
    rows, skipped = [], []
    for slot, mesh in meshes.items():
        if slot not in SECONDARY_BONE_SLOTS or slot not in packages:
            continue
        if slot.startswith("accessory") and not mounts.get(slot, {}).get("skinned"):
            continue
        blueprint, profiles, positions = equipped_profile(packages[slot], mesh, meshes)
        if not profiles:
            continue
        doc, _ = load(mesh)
        nodes = {n["name"]: n for n in doc["nodes"] if "name" in n}
        for root, cfg in profiles.items():
            bones = [root]
            while True:
                children = [doc["nodes"][i]["name"] for i in nodes[bones[-1]].get("children", [])]
                children = [n for n in children if n in positions and n not in cfg["excluded"]]
                if len(children) != 1:
                    break
                bones.extend(children)
            if children or (len(bones) == 1 and cfg["dummy"] <= 0):
                skipped.append(f"{blueprint}/{root}: branched chain or missing tip")
                continue
            cfg, points = mounted_profile(cfg, bones, positions, mounts.get(slot, {}).get("scale"))
            length = float(((points[bones[1]] - points[root])**2).sum()**0.5) if len(bones)>1 else 0.
            per_joint = []
            if cfg.get("curves"):
                for overrides in chain_settings(cfg,bones,points):
                    params = cfg | overrides
                    per_joint.append(dict(pull=params["Stiffness"], damping=params["Damping"],
                                          radiusFactor=params["Radius"]/cfg["Radius"] if cfg["Radius"] else 0.,
                                          angle=params["LimitAngle"], worldDampingLocation=params["WorldDampingLocation"],
                                          worldDampingRotation=params["WorldDampingRotation"]))
            rows.append(dict(perJoint=per_joint, slot=slot, mesh=mesh, blueprint=blueprint, bones=bones, length=length,
                             dummy=cfg["dummy"], direction=cfg["dummy_direction"][bones[-1]],
                             colliderSlots=cfg.get("collider_slots", {}), colliders=cfg["colliders"], planes=cfg.get("planes", []), radius=cfg["Radius"]*.01, angle=cfg["LimitAngle"],
                             gravity=cfg["gravity"], stiffness=cfg["Stiffness"], damping=cfg["Damping"],
                             fps=cfg["target_fps"], worldDampingLocation=cfg["WorldDampingLocation"],
                             worldDampingRotation=cfg["WorldDampingRotation"]))
    return {"chains": rows, "skipped": skipped}


def recipe_for(scene):
    path = Path(__file__).with_name("NativeGarmentChains.json")
    if path.is_file():
        import bpy
        import hashlib
        payload = json.loads(path.read_text(encoding="utf-8"))
        with Path(bpy.data.filepath).open("rb") as stream:
            if payload["modelDigest"] != hashlib.file_digest(stream, "sha256").hexdigest():
                return {"chains": [], "skipped": ["Garment recipe belongs to a different model"]}
        return payload
    if "--unity-import" in sys.argv:
        return {"chains": [], "skipped": ["No portable garment recipe in this trial"]}
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    return prepare(scene)


def write_bindings(recipe, body, rig, rename, stage):
    import bpy
    from mathutils import Quaternion, Vector
    meshes = json.loads(bpy.context.scene.get("bp_part_meshes", "{}"))
    controls = bpy.data.objects[body["bp_pose_controls"]]
    proxy = next(m.object for m in body.modifiers if m.type == "ARMATURE")
    sources = {c.target for p in proxy.pose.bones for c in p.constraints if c.type == "CHILD_OF" and c.target}
    result = {"chains": [], "skipped": list(recipe["skipped"])}
    for row in recipe["chains"]:
        slot = row["slot"]
        arm = next((s for s in sources if s.get("bp_slot") == slot and row["bones"][0] in s.data.bones), None)
        if meshes.get(slot) != row["mesh"] or arm is None:
            result["skipped"].append(row["mesh"] + ": source rig absent")
            continue

        def owner(name):
            slot = row.get("colliderSlots", {}).get(name)
            if not slot:
                return arm
            return next((s for s in sources if s.get("bp_slot")==slot and name in s.data.bones),None)

        def target(name):
            source = owner(name)
            if source is None:
                return None
            seen = set()
            while source != controls:
                if (source.name, name) in seen:
                    return None
                seen.add((source.name, name))
                pose = source.pose.bones.get(name)
                if pose is None:
                    return None
                link = next((c for c in pose.constraints if c.type == "COPY_TRANSFORMS" and
                             c.target and c.subtarget and not c.mute and c.influence == 1), None)
                if not link:
                    return None
                source, name = link.target, link.subtarget
            return rig.data.bones.get(rename.get(name, name))

        bones = [target(n) for n in row["bones"]]
        if any(b is None for b in bones) or any(b.parent != a for a,b in zip(bones,bones[1:])):
            result["skipped"].append(row["blueprint"] + "/" + row["bones"][0] + ": missing exported chain")
            continue
        scale = 1.
        if row["length"] > 1e-6:
            scale = (rig.matrix_world.to_3x3() @ (bones[1].head_local-bones[0].head_local)).length/row["length"]

        mount = Quaternion(arm.get("bp_mount_rotation", (1.,0.,0.,0.)))
        def point(name, offset):
            part = owner(name)
            src = (part.matrix_world @ part.data.bones[name].matrix_local).to_quaternion()
            dest = rig.matrix_world @ target(name).matrix_local
            v = dest.translation + dest.to_quaternion() @ (src.inverted() @ mount @ Vector(offset) * scale)
            return [-v.x, v.z, -v.y]

        hulls = []
        for name, a, b, r in row["colliders"]:
            driver = target(name)
            if driver is None:
                result["skipped"].append(row["blueprint"] + ": absent collider driver " + name)
                continue
            hulls.append(dict(bone=driver.name, a=point(name,a), b=point(name,b), radius=r*scale))
        for name, center, normal in row.get("planes", []):
            driver = target(name)
            if driver is None:
                result["skipped"].append(row["blueprint"] + ": absent plane driver " + name)
                continue
            hulls.append(dict(bone=driver.name, plane=True, a=point(name,center),
                              b=point(name,Vector(center)+Vector(normal)),radius=0.))
        tip = Vector(row["direction"]).normalized() * row["dummy"]
        result["chains"].append(dict(slot=slot, perJoint=row.get("perJoint", []), blueprint=row["blueprint"], bones=[b.name for b in bones],
            tip=point(row["bones"][-1],tip), dummy=row["dummy"]*scale, colliders=hulls,
            radius=row["radius"]*scale, angle=row["angle"], pull=row["stiffness"], damping=row["damping"],
            gravityZ=row["gravity"][2], fps=row["fps"], worldDampingLocation=row["worldDampingLocation"],
            worldDampingRotation=row["worldDampingRotation"]))
    (stage / "GarmentChains.json").write_text(json.dumps(result), encoding="utf-8")
    print(f"Garment secondary chains: {len(result['chains'])}, skipped: {result['skipped']}", flush=True)


if __name__ == "__main__":
    import argparse
    import hashlib
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("context", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--model", required=True, type=Path)
    args = parser.parse_args()
    payload = prepare(json.loads(args.context.read_text(encoding="utf-8")))
    with args.model.open("rb") as stream:
        payload["modelDigest"] = hashlib.file_digest(stream, "sha256").hexdigest()
    args.destination.write_text(json.dumps(payload), encoding="utf-8")
