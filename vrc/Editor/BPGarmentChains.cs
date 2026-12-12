using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using VRC.SDK3.Dynamics.PhysBone.Components;

internal static class BPGarmentChains
{
    [Serializable] class Manifest { public Chain[] chains; public string[] skipped; }
    [Serializable] class Chain
    {
        public string blueprint, slot;
        public Joint[] perJoint;
        public string[] bones;
        public float[] tip;
        public float dummy, radius, angle, pull, damping, gravityZ, fps, worldDampingLocation, worldDampingRotation;
        public Hull[] colliders;
    }
    [Serializable] class Joint { public float pull, damping, radiusFactor, angle, worldDampingLocation, worldDampingRotation; }
    [Serializable] class Hull { public bool plane; public string bone; public float[] a, b; public float radius; }
    [Serializable] class Report
    {
        public List<string> roots = new List<string>();
        public List<string> skipped = new List<string>();
        public int uniqueColliders;
    }

    static Vector3 Point(float[] p) => new Vector3(p[0], p[1], p[2]);

    internal static void Choice(UnityEngine.Object component, string field, string value)
    {
        var serialized = new SerializedObject(component);
        var property = serialized.FindProperty(field);
        int index = property == null ? -1 : Array.IndexOf(property.enumNames, value);
        if (index < 0) throw new InvalidOperationException("SDK 字段不兼容 " + field + "/" + value);
        property.enumValueIndex = index;
        serialized.ApplyModifiedPropertiesWithoutUndo();
    }

    static VRCPhysBoneCollider CreateCollider(Transform avatar, Transform bone, Hull hull)
    {
        var helper = new GameObject("BP Garment Limit").transform;
        helper.SetParent(bone, false);
        var a = avatar.TransformPoint(Point(hull.a));
        var b = avatar.TransformPoint(Point(hull.b));
        if (hull.plane)
        {
            if ((b-a).sqrMagnitude < 1e-10f)
                throw new InvalidDataException("配饰碰撞平面方向无效 " + hull.bone);
            helper.position = a;
            helper.rotation = Quaternion.FromToRotation(Vector3.up, (b-a).normalized);
            var plane = helper.gameObject.AddComponent<VRCPhysBoneCollider>();
            Choice(plane, "shapeType", "Plane");
            return plane;
        }
        helper.position = (a + b) * 0.5f;
        bool capsule = Vector3.Distance(a, b) > 0.00001f;
        if (capsule) helper.rotation = Quaternion.FromToRotation(Vector3.up, (b-a).normalized);
        var c = helper.gameObject.AddComponent<VRCPhysBoneCollider>();
        Choice(c, "shapeType", capsule ? "Capsule" : "Sphere");
        float scale = Mathf.Abs(helper.lossyScale.y);
        c.radius = hull.radius / scale;
        c.height = Vector3.Distance(a,b) / scale + 2f*c.radius;
        return c;
    }

    internal static int DampTrim(GameObject avatar, string dir, bool editing)
    {
        string path = dir + "/GarmentChains.json";
        if (!File.Exists(path)) return 0;
        var manifest = JsonUtility.FromJson<Manifest>(File.ReadAllText(path));
        var bones = avatar.GetComponentsInChildren<VRCPhysBone>(true)
            .Where(pb => pb.rootTransform && pb.rootTransform == pb.transform)
            .ToLookup(pb => pb.rootTransform.name);
        int count = 0;
        foreach (var c in manifest.chains)
        {
            // Only simple clothing attachments. Do not change the hair profiles.
            if (c.slot != "upper" || c.bones.Length != 1 || c.dummy <= 0 ||
                (c.perJoint != null && c.perJoint.Length != 0)) continue;
            var matches = bones[c.bones[0]].ToArray();
            if (matches.Length != 1) continue;
            var pb = matches[0];
            if (editing) Undo.RegisterCompleteObjectUndo(pb, "BP 减少衣装回弹");
            pb.spring = Mathf.Clamp(1f - c.damping, 0f, .35f);
            pb.pull = Mathf.Clamp(c.pull, .14f, 1f);
            if (editing) PrefabUtility.RecordPrefabInstancePropertyModifications(pb);
            count++;
        }
        return count;
    }

    public static void Install(GameObject avatar, string dir)
    {
        var path = dir + "/GarmentChains.json";
        if (!File.Exists(path)) return;
        var manifest = JsonUtility.FromJson<Manifest>(File.ReadAllText(path));
        var report = new Report();
        report.skipped.AddRange(manifest.skipped);
        var transforms = avatar.GetComponentsInChildren<Transform>(true).ToLookup(t => t.name);
        var colliders = new Dictionary<string,VRCPhysBoneCollider>();
        foreach (var chain in manifest.chains)
        {
            var bones = chain.bones.Select(n => transforms[n].SingleOrDefault()).ToArray();
            if (bones.Any(b => !b) || bones.Skip(1).Where((b,i) => b.parent != bones[i]).Any())
            {
                report.skipped.Add(chain.blueprint + "/" + chain.bones[0] + " 缺失 FBX 骨链");
                continue;
            }
            var pb = bones[0].gameObject.AddComponent<VRCPhysBone>();
            pb.rootTransform = bones[0];
            var leaf = bones[bones.Length-1];
            pb.endpointPosition = chain.dummy > 0 ? leaf.InverseTransformPoint(avatar.transform.TransformPoint(Point(chain.tip))) : Vector3.zero;
            pb.ignoreTransforms = bones.SelectMany(b => b.Cast<Transform>()).Except(bones).ToList();
            pb.radius = chain.radius / Mathf.Abs(bones[0].lossyScale.y);
            pb.pull = Mathf.Clamp01(chain.pull);
            pb.spring = 1f - Mathf.Clamp01(chain.damping);
            // The original solver applies acceleration per time step and then pulls toward rest.
            // Convert its steady perpendicular offset to a fraction of one segment.
            float length = bones.Length > 1 ? Vector3.Distance(bones[0].position,bones[1].position) : chain.dummy;
            float fps = Mathf.Max(1, chain.fps);
            pb.gravity = Mathf.Clamp(-chain.gravityZ * (1f-pb.pull) /
                Mathf.Max(1e-6f, fps * fps * length * pb.pull), -1f, 1f);
            pb.immobile = Mathf.Clamp01((chain.worldDampingLocation + chain.worldDampingRotation)*0.5f);
            if (chain.angle > 0)
            {
                Choice(pb, "limitType", "Angle");
                pb.maxAngleX = Mathf.Clamp(chain.angle,0,180);
            }
            if (chain.perJoint != null && chain.perJoint.Length > 0)
            {
                if (chain.perJoint.Length != bones.Length)
                    throw new InvalidDataException("物理骨链参数数量不符 " + chain.bones[0]);
                AnimationCurve Profile(Func<Joint, float> value)
                {
                    var curve = new AnimationCurve();
                    int segments = Mathf.Max(1, chain.dummy > 0 ? bones.Length : bones.Length-1);
                    for (int i = 0; i <= segments; i++)
                        curve.AddKey(new Keyframe((float)i / segments, value(chain.perJoint[Math.Min(i, bones.Length-1)])));
                    for (int i = 0; i < curve.length; i++)
                    {
                        AnimationUtility.SetKeyLeftTangentMode(curve, i, AnimationUtility.TangentMode.Linear);
                        AnimationUtility.SetKeyRightTangentMode(curve, i, AnimationUtility.TangentMode.Linear);
                    }
                    return curve;
                }
                pb.pull = pb.spring = pb.immobile = 1;
                pb.pullCurve = Profile(j => Mathf.Clamp01(j.pull));
                pb.springCurve = Profile(j => 1f-Mathf.Clamp01(j.damping));
                pb.immobileCurve = Profile(j => Mathf.Clamp01((j.worldDampingLocation + j.worldDampingRotation)*.5f));
                pb.radiusCurve = Profile(j => j.radiusFactor);
                if (chain.angle > 0)
                {
                    pb.maxAngleX = 180;
                    pb.maxAngleXCurve = Profile(j => Mathf.Clamp01(j.angle / 180f));
                }
            }
            if (pb.colliders == null) pb.colliders = new();
            foreach (var hull in chain.colliders)
            {
                string key = JsonUtility.ToJson(hull);
                if (!colliders.TryGetValue(key, out var c))
                {
                    var driver = transforms[hull.bone].SingleOrDefault();
                    if (!driver) { report.skipped.Add("缺失碰撞骨 " + hull.bone); continue; }
                    colliders[key] = c = CreateCollider(avatar.transform, driver, hull);
                }
                pb.colliders.Add(c);
            }
            report.roots.Add(chain.blueprint + "/" + bones[0].name);
        }
        report.uniqueColliders = colliders.Count;
        File.WriteAllText(dir + "/GarmentChainCheck.json", JsonUtility.ToJson(report, true));
        if (report.skipped.Count > 0) Debug.LogWarning(string.Join("\n",report.skipped));
    }
}
