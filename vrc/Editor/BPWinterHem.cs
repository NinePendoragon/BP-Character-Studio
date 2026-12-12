using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEditor;
using UnityEngine;
using VRC.SDK3.Dynamics.PhysBone.Components;

// This coat has a closed, thick hem. Its lining and trim must move with the
// outer panel. Keep the FBX intact and build a renderer-local binding in Unity.
internal static class BPWinterHem
{
    const string DriverName = "BP Winter Hem R3";
    internal static bool Supports(string asset, int cage, int faces) =>
        asset == "SK_CH_F000_bdu_wnt_001_02_Clothing_0" && cage == 334 && faces == 10365;

    static float Ramp(float value) => Mathf.SmoothStep(0f, 1f, Mathf.Clamp01(value));

    static BoneWeight Panel(BoneWeight source, Vector3 p, int hip, int left, int right, int driver)
    {
        // Coordinates in the reference outfit's hip frame, in metres.
        // Lift the front lining with the near thigh when the hip flexes. Fade
        // back to the original hem below the pocket so crossed legs don't
        // pull the bottom edge through the opposite knee.
        float front = Ramp((p.z - .010f) / .045f) * Ramp((p.y + .200f) / .140f);
        float mix = Mathf.Lerp(Ramp((.020f - p.y) / .040f), Ramp((.050f - p.y) / .040f), front);
        if (mix == 0) return source;
        float side = Mathf.Lerp(Ramp(.5f + p.x / .31f), Ramp(.5f + p.x / .20f), front);
        float legs = Ramp((.046f - p.y) / .13f) * Mathf.Lerp(.45f, .93f, Ramp((p.z + .155f) / .245f));
        legs = Mathf.Lerp(legs, .90f * Ramp((.086f - p.y) / .180f), front);
        // Keep the middle of the back flap from being pulled into a split stride.
        legs *= 1f - .50f * Ramp((-p.z - .08f) / .08f) * Ramp(1f - Mathf.Abs(p.x) / .13f);
        float sway = Ramp((-.08f - p.y) / .24f);
        var weights = new Dictionary<int, float>();
        void Add(int index, float value)
        {
            if (value <= 0) return;
            weights.TryGetValue(index, out float old);
            weights[index] = old + value;
        }
        Add(source.boneIndex0, source.weight0 * (1-mix));
        Add(source.boneIndex1, source.weight1 * (1-mix));
        Add(source.boneIndex2, source.weight2 * (1-mix));
        Add(source.boneIndex3, source.weight3 * (1-mix));
        Add(left, mix * legs * (1-side));
        Add(right, mix * legs * side);
        Add(hip, mix * (1-legs) * (1-sway));
        Add(driver, mix * (1-legs) * sway);
        var top = weights.OrderByDescending(pair => pair.Value).ThenBy(pair => pair.Key).Take(4).ToList();
        float sum = top.Sum(pair => pair.Value);
        if (!(sum > 0)) throw new InvalidDataException("冬装衣摆权重无效。");
        while (top.Count < 4) top.Add(default);
        return new BoneWeight {
            boneIndex0 = top[0].Key, weight0 = top[0].Value / sum,
            boneIndex1 = top[1].Key, weight1 = top[1].Value / sum,
            boneIndex2 = top[2].Key, weight2 = top[2].Value / sum,
            boneIndex3 = top[3].Key, weight3 = top[3].Value / sum
        };
    }

    static Transform Child(Transform parent, string name, Vector3 point, bool editing)
    {
        var go = new GameObject(name);
        go.transform.SetParent(parent, false);
        go.transform.localPosition = point;
        if (editing) Undo.RegisterCreatedObjectUndo(go, DriverName);
        return go.transform;
    }

    static void RemoveCloth(Cloth cloth)
    {
        var spheres = cloth.sphereColliders.SelectMany(pair => new[] { pair.first, pair.second })
            .Where(s => s && s.name == "BP Cloth Sphere").Distinct().ToArray();
        var used = cloth.GetComponentInParent<Animator>().GetComponentsInChildren<Cloth>(true)
            .Where(c => c != cloth).SelectMany(c => c.sphereColliders)
            .SelectMany(pair => new[] { pair.first, pair.second }).ToArray();
        Undo.DestroyObjectImmediate(cloth);
        foreach (var sphere in spheres.Except(used)) Undo.DestroyObjectImmediate(sphere);
    }

    internal static void Apply(SkinnedMeshRenderer skin, Transform avatar, string dir, bool editing)
    {
        var original = skin.sharedMesh;
        var bones = skin.bones;
        var bind = original.bindposes;
        var points = original.vertices;
        var weights = original.boneWeights;
        var limits = original.uv2;
        if (bones.Length != bind.Length || weights.Length != points.Length || limits.Length != points.Length ||
            bones.Any(b => b && b.name.StartsWith("BP Winter Hem ", StringComparison.Ordinal)))
            throw new InvalidDataException("请使用原始冬装 FBX 蒙皮。");
        int Bone(string name)
        {
            int i = Array.FindIndex(bones, b => b && b.name == name);
            if (i < 0) throw new InvalidDataException("冬装缺少绑定骨骼 " + name);
            return i;
        }
        int hip = Bone("Hip_J__offset"), left = Bone("HLP_L_UpLeg_Top"), right = Bone("HLP_R_UpLeg_Top");
        int[] knees = { Bone("L_Leg_J__offset"), Bone("R_Leg_J__offset") };
        var meshToAvatar = avatar.worldToLocalMatrix * skin.transform.localToWorldMatrix;
        Vector3 Pivot(int i) => (meshToAvatar * bind[i].inverse).MultiplyPoint3x4(Vector3.zero);
        Vector3 origin = Pivot(hip);
        Vector3 across = (Pivot(right) - Pivot(left)).normalized;
        Vector3 up = (origin - (Pivot(knees[0]) + Pivot(knees[1])) * .5f).normalized;
        Vector3 forward = Vector3.Cross(across, up).normalized;
        float scale = Vector3.Dot(origin - Pivot(knees[0]), up) / .335946f;
        if (!(scale > .3f && scale < 3f) || forward.sqrMagnitude < .99f)
            throw new InvalidDataException("冬装髋膝绑定坐标无效。");
        // Choose the longer rear panel even if the imported coordinate frame is mirrored.
        var local = points.Select(v => (meshToAvatar.MultiplyPoint3x4(v) - origin) / scale).ToArray();
        if (local.Max(v => Vector3.Dot(v, forward)) > -local.Min(v => Vector3.Dot(v, forward)))
            forward = -forward;
        var avatarToHip = bind[hip] * meshToAvatar.inverse;
        Vector3 pivot = avatarToHip.MultiplyPoint3x4(origin - scale * (.042f * up + .16f * forward));
        Vector3 end = avatarToHip.MultiplyVector(-scale * (.293f * up + .04f * forward));
        int moving = 0;
        for (int i = 0; i < points.Length; ++i)
        {
            if (limits[i].x <= 0f) continue;
            var v = local[i];
            var p = new Vector3(Vector3.Dot(v, across), Vector3.Dot(v, up), Vector3.Dot(v, forward));
            weights[i] = Panel(weights[i], p, hip, left, right, bones.Length);
            var w = weights[i];
            if (w.boneIndex0 == bones.Length || w.boneIndex1 == bones.Length ||
                w.boneIndex2 == bones.Length || w.boneIndex3 == bones.Length) moving++;
        }
        if (moving == 0) throw new InvalidDataException("未匹配到冬装下摆顶点。");
        string path = AssetDatabase.GenerateUniqueAssetPath(dir + "/" + DriverName + ".asset");
        var mesh = UnityEngine.Object.Instantiate(original);
        mesh.name = original.name;
        mesh.bindposes = bind.Concat(new[] { Matrix4x4.Translate(-pivot) * bind[hip] }).ToArray();
        mesh.boneWeights = weights;
        AssetDatabase.CreateAsset(mesh, path);
        if (!AssetDatabase.Contains(mesh)) throw new IOException("未能保存冬装衣摆网格。");
        try
        {
            var driver = Child(bones[hip], DriverName, pivot, editing);
            var pb = editing ? Undo.AddComponent<VRCPhysBone>(driver.gameObject) : driver.gameObject.AddComponent<VRCPhysBone>();
            pb.rootTransform = driver;
            pb.endpointPosition = end;
            pb.pull = .46f;
            pb.spring = .12f;
            pb.immobile = .52f;
            pb.radius = avatarToHip.MultiplyVector(.044f * scale * up).magnitude;
            BPGarmentChains.Choice(pb, "limitType", "Angle");
            pb.maxAngleX = 5f;
            var serialized = new SerializedObject(pb);
            foreach (string key in new[] { "allowGrabbing", "allowPosing", "allowCollision" })
            {
                var prop = serialized.FindProperty(key);
                if (prop != null && prop.propertyType == SerializedPropertyType.Enum) prop.intValue = 0;
            }
            serialized.ApplyModifiedPropertiesWithoutUndo();
            if (pb.colliders == null) pb.colliders = new();
            foreach (int knee in knees)
            {
                var support = Child(bones[knee], "BP Winter Knee R3", Vector3.zero, editing);
                var c = editing ? Undo.AddComponent<VRCPhysBoneCollider>(support.gameObject)
                                : support.gameObject.AddComponent<VRCPhysBoneCollider>();
                c.radius = (bind[knee] * meshToAvatar.inverse).MultiplyVector(.044f * scale * up).magnitude;
                pb.colliders.Add(c);
            }
            if (editing)
            {
                Undo.RegisterCompleteObjectUndo(skin, DriverName);
                RemoveCloth(skin.GetComponent<Cloth>());
            }
            skin.bones = bones.Concat(new[] { driver }).ToArray();
            skin.sharedMesh = mesh;
            if (skin.GetComponent<Cloth>() || skin.bones.Length != mesh.bindposes.Length ||
                skin.bones.Last() != driver || mesh.vertexCount != original.vertexCount || pb.colliders.Count != 2)
                throw new InvalidDataException("冬装后摆回读校验失败。");
            PrefabUtility.RecordPrefabInstancePropertyModifications(skin);
            Debug.Log($"BP 冬装 R3 已绑定 {moving} 个摆动顶点，保留原始 FBX。", skin);
        }
        catch
        {
            AssetDatabase.DeleteAsset(path);
            throw;
        }
    }
}
