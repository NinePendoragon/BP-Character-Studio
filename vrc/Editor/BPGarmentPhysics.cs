using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine.SceneManagement;

internal static class BPGarmentPhysics
{
    [Serializable] class Manifest { public Garment[] garments; }
    [Serializable] class Check { public List<Result> garments = new List<Result>(); }
    [Serializable] class Result
    {
        public string asset, status;
        public int sourceParticles, particles, fixedParticles, collisionShapes, selfContactParticles, backstopParticles;
        public float maximumDistanceMeters, selfDistanceMeters;
        public int limitedParticles, alignedSeamVertices, removedLiningFaces;
        public float contourClearance;
        public bool denseCoat, localMotion;
    }
    [Serializable] class Garment
    {
        public string renderer, asset;
        public int nativeParticles, nativePinned, faces, coefficientVersion, limitUV;
        public bool useBackstop;
        public float selfDistance, selfStiffness, linearDrag;
        public float maxDistance, gravity, frequency, stiffnessFrequency, friction, bending, stretching, damping, inertia;
        public bool tethers;
        public Hull[] colliders;
        public string[] skippedColliders;
    }
    [Serializable] class Hull { public string bone; public float[] a, b; public float ra, rb; }

    public static bool IsGarment(SkinnedMeshRenderer skin) =>
        skin.sharedMesh && skin.sharedMesh.name.StartsWith("BP_Cloth_", StringComparison.Ordinal);

    static Vector2[] ReadLimits(Mesh mesh, Garment garment)
    {
        if (garment.limitUV == 0 || garment.limitUV == 2) return mesh.uv2;
        var values = new List<Vector2>();
        if (garment.limitUV == 5) mesh.GetUVs(4, values);
        if (values.Count != mesh.vertexCount)
            throw new InvalidDataException("服装约束 UV 丢失：" + garment.asset);
        return values.ToArray();
    }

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

    // Large gravity multipliers and low inertia identify heavy, closely fitted
    // outerwear. Only adapt when Unity solves the much denser render surface.
    static bool DenseCoat(Garment g, int count) =>
        g.coefficientVersion >= 2 && g.useBackstop && g.nativeParticles > 0 &&
        count >= 4 * g.nativeParticles && g.gravity >= 1.5f && g.inertia <= .25f &&
        g.selfDistance > 0 && g.asset != null && g.asset.Contains("_bdu_");

    static float RadiusScale(Hull h, bool first)
    {
        // A capsule that follows the thigh sweeps through the hip-bound lining.
        // Preserve its lower support while leaving room around the joint.
        if (h.bone.Contains("UpLeg"))
            return first == (h.a[1] >= h.b[1]) ? .64f : .80f;
        return h.bone.StartsWith("Spine1_", StringComparison.Ordinal) ? .90f : 1f;
    }

    static void FitSphere(SphereCollider sphere, float radius, bool editing)
    {
        if (editing) Undo.RegisterCompleteObjectUndo(sphere, "BP 调整厚外套碰撞");
        var scale = sphere.transform.lossyScale;
        sphere.radius = radius / Mathf.Max(Mathf.Abs(scale.x), Mathf.Abs(scale.y), Mathf.Abs(scale.z));
        if (editing) PrefabUtility.RecordPrefabInstancePropertyModifications(sphere);
    }

    static int Stabilize(Cloth cloth, Garment g, bool editing)
    {
        var coefficients = cloth.coefficients;
        var pairs = cloth.sphereColliders;
        if (pairs.Length != g.colliders.Length)
            throw new InvalidDataException("外套碰撞体数量已改变，无法安全匹配 " + g.asset);
        for (int i = 0; i < pairs.Length; i++)
        {
            var h = g.colliders[i];
            bool single = h.a.Zip(h.b, (x,y) => Mathf.Abs(x-y)).All(v => v < .00001f);
            bool Matches(SphereCollider s) => s && s.name == "BP Cloth Sphere" &&
                s.transform.parent && s.transform.parent.name == h.bone;
            if (!Matches(pairs[i].first) || (single ? pairs[i].second != null : !Matches(pairs[i].second)))
                throw new InvalidDataException("请使用原始 BP 外套碰撞体 " + h.bone);
        }

        // Use the painted backstop clearance as a local measure of looseness.
        // Never expand a limit, unpin a seam, or scale an already scaled radius.
        int limited = 0;
        for (int i = 0; i < coefficients.Length; i++)
        {
            float depth = coefficients[i].collisionSphereDistance;
            if (depth < 0 || depth >= g.maxDistance) continue;
            float cap = .9f * g.selfDistance + 1.55f * depth;
            if (cap >= coefficients[i].maxDistance) continue;
            coefficients[i].maxDistance = cap;
            limited++;
        }
        if (editing) Undo.RegisterCompleteObjectUndo(cloth, "BP 稳定厚外套");
        for (int i = 0; i < pairs.Length; i++)
        {
            var h = g.colliders[i];
            FitSphere(pairs[i].first, h.ra * RadiusScale(h, true), editing);
            if (pairs[i].second) FitSphere(pairs[i].second, h.rb * RadiusScale(h, false), editing);
        }
        cloth.sphereColliders = pairs;
        cloth.coefficients = coefficients;
        cloth.bendingStiffness = Mathf.Clamp01(Mathf.Max(g.bending, .82f));
        cloth.damping = Mathf.Clamp01(Mathf.Max(g.damping, .9f));
        float drag = g.coefficientVersion >= 3 ? Mathf.Clamp01(g.linearDrag) : .4f;
        cloth.worldVelocityScale = g.inertia * (1f - drag);
        cloth.worldAccelerationScale = g.inertia;
        // Leave clearance between the sparse contacts and soften hard rebounds.
        if (cloth.selfCollisionDistance > 0)
        {
            cloth.selfCollisionDistance = Mathf.Min(cloth.selfCollisionDistance, .32f * g.selfDistance);
            cloth.selfCollisionStiffness = Mathf.Min(g.selfStiffness, .55f);
        }
        if (editing) PrefabUtility.RecordPrefabInstancePropertyModifications(cloth);
        return limited;
    }

    // Both Everyday Dress F colours currently reference the _02 cage.
    // Match the cooked cage and render section as well as the name so a
    // replacement mesh does not inherit this tuning by filename alone.
    static bool EverydayDress(Garment g) =>
        (g.asset == "SK_CH_F000_bdu_mdn_001_02_Clothing_1" ||
         g.asset == "SK_CH_F000_bdu_mdn_001_05_Clothing_1") &&
        g.nativeParticles == 409 && g.nativePinned == 145 && g.faces == 2055;

    // Restrict the adjustment to the two lined Edel panel meshes. Other
    // variants use different cages, including some that have no Cloth at all.
    static bool Edel(Garment g) =>
        (g.asset == "SK_CH_F000_bdu_pkt_001_01_Clothing_1" && g.nativeParticles == 210 &&
            (g.faces == 708 || g.faces == 706)) ||
        (g.asset == "SK_CH_M000_bdu_pkt_001_01_Clothing_0" && g.nativeParticles == 236 && g.faces == 523);

    static Mesh AlignEdelSeam(Mesh source, Result result)
    {
        // Float round-off after FBX skinning splits a single seam into
        // independent Cloth particles. Keep UV splits, skin weights and faces.
        var vertices = source.vertices;
        var tolerance = source.bounds.size.magnitude * 1e-6f;
        for (int i = 0; i < vertices.Length; i++)
        for (int j = 0; j < i; j++)
        {
            float d = (vertices[i] - vertices[j]).sqrMagnitude;
            if (d > tolerance * tolerance) continue;
            if (d > 0)
            {
                vertices[i] = vertices[j];
                result.alignedSeamVertices++;
            }
            break;
        }
        if (result.alignedSeamVertices == 0) return source;
        var copy = UnityEngine.Object.Instantiate(source);
        copy.name = source.name;
        copy.vertices = vertices;
        return copy;
    }

    static void FitEdel(SkinnedMeshRenderer skin, Cloth cloth, string dir, Result result)
    {
        cloth.stretchingStiffness = 1f;
        cloth.bendingStiffness = 1f;
        cloth.clothSolverFrequency = Mathf.Max(600f, cloth.clothSolverFrequency);
        cloth.stiffnessFrequency = Mathf.Max(600f, cloth.stiffnessFrequency);
        // The chest can share the panel material. Keep its contours unchanged.
        var materials = skin.sharedMaterials;
        for (int i = 0; i < materials.Length; i++)
        {
            var original = materials[i];
            if (!original || !original.IsKeywordEnabled("BP_SURFACE_INK") ||
                !original.HasProperty("_ClothContourDepth")) continue;
            var mat = new Material(original);
            result.contourClearance = .05f * skin.sharedMesh.bounds.size.magnitude;
            mat.SetFloat("_ClothContourDepth", result.contourClearance);
            BPAvatarBuilder.SaveMaterial(mat, dir, "EdelHem", "裙摆_布料");
            materials[i] = mat;
        }
        if (result.contourClearance > 0) skin.sharedMaterials = materials;
    }

    // Ripple and Bach share this cage. Both scalloped hems have a second
    // copy facing inward. Unity Cloth welds the two and sums their opposite
    // normals, producing unstable lighting even when the avatar stands still.
    static Mesh RipplePanel(SkinnedMeshRenderer skin, Garment g, Result result)
    {
        var source = skin.sharedMesh;
        if (g.asset != "SK_CH_F000_bdu_R01_001_01_Clothing_0" ||
            g.nativeParticles != 256 || g.nativePinned != 128 || g.faces != 5502 ||
            source.subMeshCount != 1 || !skin.sharedMaterial || !skin.sharedMaterial.HasProperty("_BPPanelCull"))
            return source;

        var vertices = source.vertices;
        var positions = new Dictionary<Vector3, int>();
        var ids = new int[vertices.Length];
        for (int i = 0; i < ids.Length; i++)
        {
            if (!positions.TryGetValue(vertices[i], out var id))
                positions[vertices[i]] = id = positions.Count;
            ids[i] = id;
        }
        var faces = source.triangles;
        var seen = new Dictionary<(int, int, int), int>();
        var remove = new HashSet<int>();
        for (int i = 0; i < faces.Length; i += 3)
        {
            int a = ids[faces[i]], b = ids[faces[i+1]], c = ids[faces[i+2]];
            if (b < a && b < c) (a, b, c) = (b, c, a);
            else if (c < a && c < b) (a, b, c) = (c, a, b);
            if (!seen.TryGetValue((a, c, b), out int other))
            {
                seen[(a, b, c)] = i;
                continue;
            }
            Vector3 p = vertices[faces[i]];
            var normal = Vector3.Cross(vertices[faces[i+1]] - p, vertices[faces[i+2]] - p);
            remove.Add(skin.transform.TransformDirection(normal).y > 0 ? other : i);
        }
        if (remove.Count != 1136) return source;
        // Follow the inside of each ruffle through its short return at
        // the upper edge. The original render indices keep the two layers
        // separate there, even though Cloth joins them by position.
        var inside = new HashSet<int>();
        foreach (var i in remove)
            for (int j = 0; j < 3; j++) inside.Add(faces[i+j]);
        int previous;
        do
        {
            previous = remove.Count;
            for (int i = 0; i < faces.Length; i += 3)
            {
                if (remove.Contains(i) || !(inside.Contains(faces[i]) ||
                    inside.Contains(faces[i+1]) || inside.Contains(faces[i+2]))) continue;
                remove.Add(i);
                for (int j = 0; j < 3; j++) inside.Add(faces[i+j]);
            }
        } while (remove.Count != previous);
        // The two original lining strips have 700 and 704 triangles.
        // A modified mesh with welded render indices may reach the outside.
        if (remove.Count > 1404) return source;
        var panel = UnityEngine.Object.Instantiate(source);
        panel.name = source.name;
        panel.triangles = faces.Where((_, i) => !remove.Contains(i - i % 3)).ToArray();
        result.removedLiningFaces = remove.Count;
        return panel;
    }

    static void FitRipple(SkinnedMeshRenderer skin, Cloth cloth, string dir, Result result)
    {
        var material = new Material(skin.sharedMaterial);
        material.SetFloat("_BPPanelCull", 0);
        result.contourClearance = .025f * skin.sharedMesh.bounds.size.magnitude;
        material.SetFloat("_ClothContourDepth", result.contourClearance);
        BPAvatarBuilder.SaveMaterial(material, dir, "RippleHem", "涟漪裙摆");
        skin.sharedMaterial = material;

        // The ribbon loops move with the two short flounces. Preserve the
        // painted gradient and pins, with less slack than the long coat.
        var limits = cloth.coefficients;
        for (int i = 0; i < limits.Length; i++) limits[i].maxDistance *= .20f;
        cloth.coefficients = limits;
        cloth.stretchingStiffness = cloth.bendingStiffness = 1f;
        cloth.clothSolverFrequency = cloth.stiffnessFrequency = 500f;
        cloth.externalAcceleration = -.5f * Physics.gravity;
    }

    static bool Winter(Garment g) => BPWinterHem.Supports(g.asset, g.nativeParticles, g.faces);

    [MenuItem("Tools/BP Character Studio/修复冬装衣摆 R3")]
    static void RepairWinter() => UpdateScene(true);

    [MenuItem("Tools/BP Character Studio/稳定当前角色的厚外套")]
    static void StabilizeScene() => UpdateScene(false);

    static void UpdateScene(bool winterOnly)
    {
        try
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
                throw new InvalidOperationException("请先退出播放模式。");
            var scene = SceneManager.GetActiveScene();
            var candidates = new List<(Cloth cloth, Garment garment, string dir, GameObject avatar)>();
            foreach (var skin in scene.GetRootGameObjects().SelectMany(o => o.GetComponentsInChildren<SkinnedMeshRenderer>(true)))
            {
                if (!IsGarment(skin)) continue;
                var cloth = skin.GetComponent<Cloth>();
                var animator = skin.GetComponentInParent<Animator>();
                var path = AssetDatabase.GetAssetPath(skin.sharedMesh);
                if (!cloth || !animator || !path.EndsWith("/Avatar.fbx", StringComparison.Ordinal)) continue;
                var dir = Path.GetDirectoryName(path).Replace('\\', '/');
                if (!File.Exists(dir + "/Garments.json")) continue;
                var data = JsonUtility.FromJson<Manifest>(File.ReadAllText(dir + "/Garments.json"));
                var g = data.garments.SingleOrDefault(row => row.renderer == skin.sharedMesh.name);
                if (g != null && (winterOnly ? Winter(g) : DenseCoat(g, cloth.coefficients.Length)))
                    candidates.Add((cloth, g, dir, animator.gameObject));
            }
            if (candidates.Count != 1)
                throw new InvalidOperationException(winterOnly
                    ? "请打开原始或 R1 版冬装 TryOn 场景。R2 请用新版导出包重新生成角色，R3 无需重复操作。"
                    : "请打开只包含一个 BP 厚外套布料组件的 TryOn 场景。");
            var item = candidates[0];
            Undo.IncrementCurrentGroup();
            int group = Undo.GetCurrentGroup();
            string message;
            try
            {
                int trims = BPGarmentChains.DampTrim(item.avatar, item.dir, true);
                if (Winter(item.garment))
                {
                    var renderer = item.cloth.GetComponent<SkinnedMeshRenderer>();
                    BPWinterHem.Apply(renderer, item.avatar.transform, item.dir, true,
                                      ReadLimits(renderer.sharedMesh, item.garment));
                    message = $"已安装冬装衣摆 R3，更新衣装骨链 {trims} 条。";
                }
                else
                {
                    int limited = Stabilize(item.cloth, item.garment, true);
                    float cm = item.cloth.coefficients.Max(c => c.maxDistance) * 100f;
                    message = $"已更新外套。新增限幅 {limited} 点，最大活动距离 {cm:F1} 厘米，衣装骨链 {trims} 条。";
                }
                Undo.CollapseUndoOperations(group);
            }
            catch
            {
                Undo.RevertAllDownToGroup(group);
                throw;
            }
            EditorSceneManager.MarkSceneDirty(scene);
            EditorUtility.DisplayDialog("BP Character Studio", message + "请保存场景，再运行 Build & Test。", "确定");
        }
        catch (Exception e)
        {
            Debug.LogException(e);
            EditorUtility.DisplayDialog("BP Character Studio", e.Message, "确定");
        }
    }

    public static bool Install(GameObject avatar, string dir)
    {
        var path = dir + "/Garments.json";
        if (!File.Exists(path)) return false;
        var source = JsonUtility.FromJson<Manifest>(File.ReadAllText(path));
        var skins = avatar.GetComponentsInChildren<SkinnedMeshRenderer>(true);
        var check = new Check();
        foreach (var garment in source.garments)
        {
            var result = new Result { asset = garment.asset, sourceParticles = garment.nativeParticles };
            check.garments.Add(result);
            var skin = skins.Single(s => s.sharedMesh && s.sharedMesh.name == garment.renderer);
            var mesh = skin.sharedMesh;
            var limits = ReadLimits(mesh, garment);
            if (Enumerable.Range(0, mesh.subMeshCount).Sum(i => (long)mesh.GetIndexCount(i)) != garment.faces * 3L || limits.Length != mesh.vertexCount)
                throw new InvalidDataException("服装表面或顶点约束丢失：" + garment.asset);
            if (Winter(garment))
            {
                BPWinterHem.Apply(skin, avatar.transform, dir, false, limits);
                result.status = "winter hem R3 (skinning + PhysBone)";
                result.denseCoat = true;
                result.collisionShapes = 2;
                continue;
            }
            var originalMesh = mesh;
            bool edel = Edel(garment);
            mesh = edel ? AlignEdelSeam(mesh, result) : RipplePanel(skin, garment, result);
            if (mesh != originalMesh) skin.sharedMesh = mesh;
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
                if (mesh != originalMesh)
                {
                    skin.sharedMesh = originalMesh;
                    UnityEngine.Object.DestroyImmediate(mesh);
                    result.alignedSeamVertices = result.removedLiningFaces = 0;
                }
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
            // A discontinuous avatar transform can throw this loose hem past
            // the hips. Keep gravity, skinning and all six moving colliders.
            result.localMotion = EverydayDress(garment);
            float inertia = result.localMotion ? 0f : garment.inertia;
            cloth.worldAccelerationScale = inertia;
            cloth.worldVelocityScale = inertia;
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
            result.denseCoat = DenseCoat(garment, particles.Length);
            if (result.denseCoat)
            {
                result.limitedParticles = Stabilize(cloth, garment, false);
                coefficients = cloth.coefficients;
                result.selfDistanceMeters = cloth.selfCollisionDistance;
            }
            if (mesh != originalMesh && AssetDatabase.Contains(originalMesh))
                AssetDatabase.CreateAsset(mesh, AssetDatabase.GenerateUniqueAssetPath(dir + "/" + mesh.name + ".asset"));
            if (edel) FitEdel(skin, cloth, dir, result);
            if (result.removedLiningFaces > 0)
            {
                FitRipple(skin, cloth, dir, result);
                coefficients = cloth.coefficients;
            }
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
        return check.garments.Any(g => g.denseCoat);
    }
}
