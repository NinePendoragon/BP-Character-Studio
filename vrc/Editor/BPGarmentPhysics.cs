using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;

internal static class BPGarmentPhysics
{
    [Serializable] class Manifest { public Garment[] garments; }
    [Serializable] class Check { public List<Result> garments = new List<Result>(); }
    [Serializable] class Result
    {
        public string asset, status;
        public int sourceParticles, particles, fixedParticles, collisionShapes, selfContactParticles, backstopParticles;
        public float maximumDistanceMeters, selfDistanceMeters;
    }
    [Serializable] class Garment
    {
        public string renderer, asset;
        public int nativeParticles, nativePinned, faces, coefficientVersion;
        public bool useBackstop;
        public float selfDistance, selfStiffness;
        public float maxDistance, gravity, frequency, stiffnessFrequency, friction, bending, stretching, damping, inertia;
        public bool tethers;
        public Hull[] colliders;
        public string[] skippedColliders;
    }
    [Serializable] class Hull { public string bone; public float[] a, b; public float ra, rb; }

    public static bool IsGarment(SkinnedMeshRenderer skin) =>
        skin.sharedMesh && skin.sharedMesh.name.StartsWith("BP_Cloth_", StringComparison.Ordinal);

    static ClothSkinningCoefficient[] Match(Vector3[] source, Vector2[] limits, Vector3[] particles, out List<uint> contacts)
    {
        contacts = new List<uint>();
        const float step = 0.00002f;
        Vector3Int Cell(Vector3 p) => Vector3Int.FloorToInt(p / step);
        var grid = new Dictionary<Vector3Int, List<int>>();
        for (int i = 0; i < source.Length; i++)
        {
            var cell = Cell(source[i]);
            if (!grid.TryGetValue(cell, out var bucket)) grid[cell] = bucket = new List<int>();
            bucket.Add(i);
        }
        var result = new ClothSkinningCoefficient[particles.Length];
        for (int i = 0; i < particles.Length; i++)
        {
            var cell = Cell(particles[i]);
            float nearest = step * step, limit = float.PositiveInfinity;
            float clearance = float.PositiveInfinity;
            bool contact = false;
            for (int x = -1; x <= 1; x++)
            for (int y = -1; y <= 1; y++)
            for (int z = -1; z <= 1; z++)
            {
                if (!grid.TryGetValue(cell + new Vector3Int(x, y, z), out var ids)) continue;
                foreach (var id in ids)
                {
                    float distance = (source[id] - particles[i]).sqrMagnitude;
                    if (distance > nearest + 1e-14f) continue;
                    if (distance < nearest - 1e-14f)
                    {
                        limit = clearance = float.PositiveInfinity;
                        contact = false;
                    }
                    bool sample = limits[id].y <= -2;
                    float depth = sample ? -3f - limits[id].y : limits[id].y;
                    if (depth >= 0) clearance = Mathf.Min(clearance, depth);
                    contact |= sample;
                    limit = Mathf.Min(limit, limits[id].x);
                    nearest = Mathf.Min(nearest, distance);
                }
            }
            if (float.IsInfinity(limit)) return null;
            if (contact) contacts.Add((uint)i);
            result[i].collisionSphereDistance = clearance;
            result[i].maxDistance = Mathf.Max(0, limit);
        }
        return result;
    }

    static SphereCollider Sphere(Transform bone, Transform avatar, float[] point, float radius)
    {
        var sphere = new GameObject("BP Cloth Sphere");
        sphere.transform.SetParent(bone, false);
        sphere.transform.position = avatar.TransformPoint(new Vector3(point[0], point[1], point[2]));
        var collider = sphere.AddComponent<SphereCollider>();
        var scale = sphere.transform.lossyScale;
        collider.radius = radius / Mathf.Max(Mathf.Abs(scale.x), Mathf.Abs(scale.y), Mathf.Abs(scale.z));
        collider.isTrigger = true;
        return collider;
    }

    static ClothSphereColliderPair[] Colliders(GameObject avatar, Garment garment)
    {
        var all = avatar.GetComponentsInChildren<Transform>(true);
        var pairs = new List<ClothSphereColliderPair>();
        foreach (var hull in garment.colliders)
        {
            var bone = all.Single(t => t.name == hull.bone);
            var a = Sphere(bone, avatar.transform, hull.a, hull.ra);
            bool sphere = hull.a.Zip(hull.b, (x, y) => Mathf.Abs(x-y)).All(v => v < 0.00001f);
            pairs.Add(sphere ? new ClothSphereColliderPair(a) :
                new ClothSphereColliderPair(a, Sphere(bone, avatar.transform, hull.b, hull.rb)));
        }
        return pairs.ToArray();
    }

    public static void Install(GameObject avatar, string dir)
    {
        var path = dir + "/Garments.json";
        if (!File.Exists(path)) return;
        var source = JsonUtility.FromJson<Manifest>(File.ReadAllText(path));
        var skins = avatar.GetComponentsInChildren<SkinnedMeshRenderer>(true);
        var check = new Check();
        foreach (var garment in source.garments)
        {
            var result = new Result { asset = garment.asset, sourceParticles = garment.nativeParticles };
            check.garments.Add(result);
            var skin = skins.Single(s => s.sharedMesh && s.sharedMesh.name == garment.renderer);
            var mesh = skin.sharedMesh;
            var limits = mesh.uv2;
            if (Enumerable.Range(0, mesh.subMeshCount).Sum(i => (long)mesh.GetIndexCount(i)) != garment.faces * 3L || limits.Length != mesh.vertexCount)
                throw new InvalidDataException("服装表面或顶点约束丢失：" + garment.asset);
            var baked = new Mesh();
            Vector3[] neutral;
            try { skin.BakeMesh(baked, false); neutral = baked.vertices; }
            finally { UnityEngine.Object.DestroyImmediate(baked); }
            var cloth = skin.gameObject.AddComponent<Cloth>();
            var particles = cloth.vertices;
            // Unity can weld UV seams and reorder solver particles. Compare actual
            // positions in renderer or root-bone space before assigning constraints.
            var frames = new List<Vector3[]> { neutral, mesh.vertices };
            if (skin.rootBone)
            {
                var toRoot = skin.rootBone.worldToLocalMatrix * skin.transform.localToWorldMatrix;
                frames.Add(neutral.Select(toRoot.MultiplyPoint3x4).ToArray());
            }
            List<uint> contacts = null;
            ClothSkinningCoefficient[] coefficients = null;
            foreach (var frame in frames)
            {
                coefficients = Match(frame, limits, particles, out contacts);
                if (coefficients != null) break;
            }
            if (particles.Length == 0 || coefficients == null ||
                !coefficients.Any(v => v.maxDistance > 0) ||
                (limits.Any(uv => uv.x == 0) && !coefficients.Any(v => v.maxDistance == 0)))
            {
                UnityEngine.Object.DestroyImmediate(cloth);
                result.status = "solver positions did not match the imported surface";
                Debug.LogWarning("Unity 未匹配到布料粒子，保留蒙皮服装：" + garment.asset);
                continue;
            }
            var defaults = cloth.coefficients;
            for (int i = 0; i < coefficients.Length; i++)
                if (garment.coefficientVersion < 2 || !garment.useBackstop || float.IsInfinity(coefficients[i].collisionSphereDistance))
                    coefficients[i].collisionSphereDistance = defaults[i].collisionSphereDistance;
                else result.backstopParticles++;
            cloth.coefficients = coefficients;
            cloth.bendingStiffness = Mathf.Clamp01(garment.bending);
            cloth.stretchingStiffness = Mathf.Clamp01(garment.stretching);
            cloth.damping = Mathf.Clamp01(garment.damping);
            cloth.friction = Mathf.Clamp01(garment.friction);
            cloth.clothSolverFrequency = garment.frequency;
            cloth.stiffnessFrequency = garment.stiffnessFrequency;
            cloth.worldAccelerationScale = garment.inertia;
            cloth.worldVelocityScale = garment.inertia;
            cloth.useGravity = true;
            cloth.externalAcceleration = Physics.gravity * (garment.gravity - 1f);
            cloth.useTethers = garment.tethers;
            if (garment.coefficientVersion >= 2 && contacts.Count > 1 && garment.selfDistance > 0 && garment.selfStiffness > 0)
            {
                // Keep the cooked sample density. Limit diameter to rest spacing so a
                // layered coat does not start with intersecting solver particles.
                float spacing = garment.selfDistance;
                for (int a = 0; a < contacts.Count; a++)
                for (int b = 0; b < a; b++)
                    spacing = Mathf.Min(spacing, Vector3.Distance(particles[contacts[a]], particles[contacts[b]]));
                cloth.selfCollisionDistance = spacing;
                cloth.selfCollisionStiffness = Mathf.Clamp01(garment.selfStiffness);
                cloth.SetSelfAndInterCollisionIndices(contacts);
                result.selfContactParticles = contacts.Count;
                result.selfDistanceMeters = spacing;
            }
            cloth.enableContinuousCollision = true;
            cloth.sphereColliders = Colliders(avatar, garment);
            result.particles = particles.Length;
            result.fixedParticles = coefficients.Count(c => c.maxDistance == 0);
            result.maximumDistanceMeters = coefficients.Max(c => c.maxDistance);
            result.collisionShapes = cloth.sphereColliders.Length;
            result.status = "configured";
            if (garment.skippedColliders.Length > 0)
                Debug.LogWarning("Unity Cloth 暂未映射的装备碰撞体：" + string.Join(", ", garment.skippedColliders));
            Debug.Log($"{garment.asset}：游戏 {garment.nativeParticles} 个粒子，Unity {particles.Length} 个，" +
                      $"固定 {coefficients.Count(c => c.maxDistance == 0)} 个，碰撞形状 {cloth.sphereColliders.Length} 个。");
        }
        File.WriteAllText(dir + "/GarmentCheck.json", JsonUtility.ToJson(check, true));
    }
}
