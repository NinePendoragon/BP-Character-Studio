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
    [Serializable] class CapsuleCheck
    {
        public string slot, driver, closest;
        public float originalRadius, radius, originalClearance, clearance;
        public bool bonesAsSpheres;
    }
    [Serializable] class Report
    {
        public List<string> roots = new List<string>();
        public List<string> skipped = new List<string>();
        public List<CapsuleCheck> accessoryCapsules = new List<CapsuleCheck>();
        public int uniqueColliders;
    }

    static Vector3 Point(float[] p) => new Vector3(p[0], p[1], p[2]);

    // Independent chain lengths can differ by float roundoff after FBX conversion.
    static string CapsuleKey(Chain chain, Hull hull)
    {
        if (hull.plane || hull.radius <= 0 || chain.slot == null ||
            !chain.slot.StartsWith("accessory", StringComparison.Ordinal) ||
            (Point(hull.b) - Point(hull.a)).sqrMagnitude <= 1e-10f) return null;
        Vector3Int Quantize(float[] v) => Vector3Int.RoundToInt(Point(v) * 100000f);
        return $"{chain.slot}/{hull.bone}/{Quantize(hull.a)}/{Quantize(hull.b)}/{Mathf.RoundToInt(hull.radius * 100000f)}";
    }

    internal static void Choice(UnityEngine.Object component, string field, string value)
    {
        var serialized = new SerializedObject(component);
        var property = serialized.FindProperty(field);
        int index = property == null ? -1 : Array.IndexOf(property.enumNames, value);
        if (index < 0) throw new InvalidOperationException("SDK 字段不兼容 " + field + "/" + value);
        property.enumValueIndex = index;
        serialized.ApplyModifiedPropertiesWithoutUndo();
    }

    // KawaiiPhysics projects joint centers. PhysBones normally also collides
    // along the segment, which can wedge the first two joints against the head.
    // Measure in the same avatar space as the hull, after FBX bind restoration.
    static Dictionary<string, CapsuleCheck> FitAccessoryCapsules(Transform avatar, Chain[] chains,
        ILookup<string, Transform> transforms, Report report)
    {
        var checks = new Dictionary<string, CapsuleCheck>();
        foreach (var chain in chains)
        {
            if (chain.slot == null || !chain.slot.StartsWith("accessory", StringComparison.Ordinal)) continue;
            var bones = chain.bones.Select(n => transforms[n].SingleOrDefault()).ToArray();
            if (bones.Any(b => !b) || bones.Skip(1).Where((b, i) => b.parent != bones[i]).Any()) continue;
            if (chain.perJoint != null && chain.perJoint.Length != 0 && chain.perJoint.Length != bones.Length)
                throw new InvalidDataException("饰品骨链参数数量不符 " + chain.bones[0]);
            int count = bones.Length + (chain.dummy > 0 ? 1 : 0);
            foreach (var hull in chain.colliders)
            {
                var key = CapsuleKey(chain, hull);
                if (key == null) continue;
                var a = Point(hull.a);
                var axis = Point(hull.b) - a;
                // Both sides of a hair extension share a single physical limit.
                if (!checks.TryGetValue(key, out var check))
                {
                    checks[key] = check = new CapsuleCheck { slot = chain.slot, driver = hull.bone,
                        originalRadius = hull.radius, radius = hull.radius, clearance = float.PositiveInfinity };
                    report.accessoryCapsules.Add(check);
                }
                for (int i = 0; i < count; i++)
                {
                    Vector3 p = i < bones.Length ? avatar.InverseTransformPoint(bones[i].position) : Point(chain.tip);
                    float u = Mathf.Clamp01(Vector3.Dot(p - a, axis) / axis.sqrMagnitude);
                    float factor = chain.perJoint == null || chain.perJoint.Length == 0 ? 1f :
                        chain.perJoint[Math.Max(0, i-1)].radiusFactor;
                    float gap = Vector3.Distance(p, a + axis * u) - chain.radius * factor - hull.radius;
                    if (gap >= check.clearance) continue;
                    check.clearance = gap;
                    check.closest = i < bones.Length ? bones[i].name : bones.Last().name + "/tip";
                }
            }
        }
        foreach (var check in checks.Values)
        {
            check.originalClearance = check.clearance;
            // Leave a half millimeter for FBX roundoff only when already penetrating.
            if (check.clearance >= 0) continue;
            float fitted = check.originalRadius + check.clearance - .0005f;
            if (fitted <= 0)
            {
                report.skipped.Add(check.slot + " 配饰骨点离碰撞轴过近，无法安全缩放 " + check.closest);
                continue;
            }
            check.radius = fitted;
            check.clearance += check.originalRadius - fitted;
        }
        return checks;
    }

    static VRCPhysBoneCollider CreateCollider(Transform avatar, Transform bone, Hull hull, CapsuleCheck fit)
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
        SetDimensions(c, hull, fit, Vector3.Distance(a,b), avatar);
        return c;
    }

    static void SetDimensions(VRCPhysBoneCollider c, Hull hull, CapsuleCheck fit, float length, Transform avatar)
    {
        float scale = Mathf.Abs(c.transform.lossyScale.y);
        if (scale < 1e-7f) throw new InvalidDataException("碰撞骨缩放为零 " + hull.bone);
        c.radius = (fit == null ? hull.radius : fit.radius * Mathf.Abs(avatar.lossyScale.y)) / scale;
        c.height = length / scale + 2f*c.radius;
        if (fit != null)
        {
            var serialized = new SerializedObject(c);
            var spheres = serialized.FindProperty("bonesAsSpheres");
            if (spheres == null)
            {
                Debug.LogWarning("VRChat SDK 缺少 bonesAsSpheres，已调整饰品半径，仍使用默认碰撞模式。");
                return;
            }
            spheres.boolValue = true;
            serialized.ApplyModifiedPropertiesWithoutUndo();
            serialized.Update();
            fit.bonesAsSpheres = serialized.FindProperty("bonesAsSpheres").boolValue;
            float actual = c.radius * scale / Mathf.Abs(avatar.lossyScale.y);
            if (!fit.bonesAsSpheres || Mathf.Abs(actual - fit.radius) > .00001f ||
                Mathf.Abs((c.height - 2f*c.radius)*scale - length) > .00001f)
                Debug.LogWarning("饰品碰撞参数回读不一致 " + fit.slot + "/" + fit.driver, c);
        }
    }

    [MenuItem("Tools/BP Character Studio/修正所选角色的饰品碰撞")]
    static void RepairSelected()
    {
        var selected = Selection.activeGameObject;
        var avatar = selected && selected.scene.IsValid() ? PrefabUtility.GetOutermostPrefabInstanceRoot(selected) : null;
        string prefab = avatar ? PrefabUtility.GetPrefabAssetPathOfNearestInstanceRoot(avatar) : null;
        string path = string.IsNullOrEmpty(prefab) ? null : Path.Combine(Path.GetDirectoryName(prefab), "GarmentChains.json");
        if (EditorApplication.isPlayingOrWillChangePlaymode || AnimationMode.InAnimationMode() || !File.Exists(path))
        {
            EditorUtility.DisplayDialog("BP Character Studio", "请退出播放和动画预览，在试穿场景的层级窗口选中导出的角色。", "确定");
            return;
        }
        var manifest = JsonUtility.FromJson<Manifest>(File.ReadAllText(path));
        var transforms = avatar.GetComponentsInChildren<Transform>(true).ToLookup(t => t.name);
        var report = new Report();
        var fits = FitAccessoryCapsules(avatar.transform, manifest.chains, transforms, report);
        var changed = new HashSet<VRCPhysBoneCollider>();
        foreach (var chain in manifest.chains)
        foreach (var hull in chain.colliders)
        {
            var key = CapsuleKey(chain, hull);
            if (key == null || !fits.TryGetValue(key, out var fit)) continue;
            var root = transforms[chain.bones[0]].SingleOrDefault();
            if (!root) continue;
            var pb = root.GetComponent<VRCPhysBone>();
            if (!pb || pb.rootTransform != root || pb.colliders == null) continue;
            var a = avatar.transform.TransformPoint(Point(hull.a));
            var b = avatar.transform.TransformPoint(Point(hull.b));
            foreach (var c in pb.colliders.OfType<VRCPhysBoneCollider>())
            {
                if (!c || c.name != "BP Garment Limit" || !c.transform.parent || c.transform.parent.name != hull.bone ||
                    Vector3.Distance(c.transform.position, (a+b)*.5f) > .001f ||
                    Mathf.Abs(Vector3.Dot(c.transform.up, (b-a).normalized)) < .999f || !changed.Add(c)) continue;
                Undo.RegisterCompleteObjectUndo(c, "BP 修正饰品碰撞");
                SetDimensions(c, hull, fit, Vector3.Distance(a,b), avatar.transform);
                PrefabUtility.RecordPrefabInstancePropertyModifications(c);
            }
        }
        if (report.skipped.Count > 0) Debug.LogWarning(string.Join("\n", report.skipped));
        EditorUtility.DisplayDialog("BP Character Studio", changed.Count > 0 ?
            $"已调整 {changed.Count} 个饰品胶囊。检查后保存场景，可用 Ctrl+Z 撤销。" : "未找到匹配的原始饰品胶囊。", "确定");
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
        var fits = FitAccessoryCapsules(avatar.transform, manifest.chains, transforms, report);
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
                AnimationCurve Profile(Func<Joint, float> value, bool childRadius = false)
                {
                    var curve = new AnimationCurve();
                    int segments = Mathf.Max(1, chain.dummy > 0 ? bones.Length : bones.Length-1);
                    for (int i = 0; i <= segments; i++)
                    {
                        // Radius is measured at the simulated child of each segment.
                        int index = childRadius
                            ? Math.Max(0, i-1) : Math.Min(i, bones.Length-1);
                        curve.AddKey(new Keyframe((float)i / segments, value(chain.perJoint[index])));
                    }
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
                pb.radiusCurve = Profile(j => j.radiusFactor,
                    chain.slot == "upper" || chain.slot == "lower" ||
                    (chain.slot != null && chain.slot.StartsWith("accessory", StringComparison.Ordinal)));
                if (chain.angle > 0)
                {
                    pb.maxAngleX = 180;
                    pb.maxAngleXCurve = Profile(j => Mathf.Clamp01(j.angle / 180f));
                }
            }
            if (pb.colliders == null) pb.colliders = new();
            foreach (var hull in chain.colliders)
            {
                string key = CapsuleKey(chain, hull) ?? JsonUtility.ToJson(hull);
                fits.TryGetValue(key, out var fit);
                if (!colliders.TryGetValue(key, out var c))
                {
                    var driver = transforms[hull.bone].SingleOrDefault();
                    if (!driver) { report.skipped.Add("缺失碰撞骨 " + hull.bone); continue; }
                    colliders[key] = c = CreateCollider(avatar.transform, driver, hull, fit);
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
