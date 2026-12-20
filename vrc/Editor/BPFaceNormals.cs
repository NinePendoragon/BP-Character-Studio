using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.SceneManagement;

// Imported FBX shape normals can flip even when the file contains zero deltas.
// Restore the authored shape normals without changing positions or shape tangents.
internal static class BPFaceNormals
{
    const string DataFile = "/FaceNormals.json";
    [Serializable] class Point { public Vector3 position; public Vector2[] uv; public Vector2 native; }
    [Serializable] class Frame { public string name; public int[] indices; public Vector3[] normals; }
    [Serializable] class Bake { public int version; public string sha256; public Point[] points; public Frame[] frames; }

    static int[][] MatchVertices(Mesh mesh, Point[] points)
    {
        var vertices = mesh.vertices;
        var uv = mesh.uv;
        if (uv.Length != vertices.Length || mesh.normals.Length != vertices.Length)
            throw new InvalidDataException("角色缺少原始 UV 或静止法线。");
        // The same FBX point can have several UVs and several copies per UV.
        // Search neighboring cells as well to tolerate float conversion at boundaries.
        const float scale = 100000f;
        var cells = new Dictionary<Vector2Int, List<int>>();
        for (int i = 0; i < uv.Length; ++i)
        {
            var cell = Vector2Int.FloorToInt(uv[i] * scale);
            if (!cells.TryGetValue(cell, out var list)) cells[cell] = list = new List<int>();
            list.Add(i);
        }
        var result = new int[points.Length][];
        for (int p = 0; p < points.Length; ++p)
        {
            var ids = new HashSet<int>();
            foreach (var tex in points[p].uv)
            {
                var cell = Vector2Int.FloorToInt(tex * scale);
                for (int x = -1; x <= 1; ++x)
                for (int y = -1; y <= 1; ++y)
                    if (cells.TryGetValue(cell + new Vector2Int(x, y), out var list))
                        foreach (int i in list)
                            if ((uv[i] - tex).sqrMagnitude < 1e-12f &&
                                (vertices[i] - points[p].position).sqrMagnitude < 1e-12f)
                                ids.Add(i);
            }
            if (ids.Count == 0)
                throw new InvalidDataException($"表情控制点 {p} 无法匹配，请检查 Avatar.fbx 的缩放、UV 和网格压缩。");
            result[p] = ids.ToArray();
        }
        return result;
    }

    static void Rebuild(Mesh source, Mesh copy, Bake bake)
    {
        var targets = MatchVertices(source, bake.points);
        var frames = bake.frames.ToDictionary(f => f.name, StringComparer.Ordinal);
        var positions = new Vector3[source.vertexCount];
        var normals = new Vector3[source.vertexCount];
        var tangents = new Vector3[source.vertexCount];
        var checkPositions = new Vector3[source.vertexCount];
        var checkNormals = new Vector3[source.vertexCount];
        var checkTangents = new Vector3[source.vertexCount];
        copy.ClearBlendShapes();
        for (int i = 0; i < source.blendShapeCount; ++i)
        {
            string name = source.GetBlendShapeName(i);
            string key = name.Substring(name.LastIndexOf('.') + 1);
            if (!frames.TryGetValue(key, out var frame) || !frames.Remove(key) ||
                frame.indices.Length != frame.normals.Length || source.GetBlendShapeFrameCount(i) != 1)
                throw new InvalidDataException("原生表情与模型不匹配 " + name);
            float weight = source.GetBlendShapeFrameWeight(i, 0);
            Array.Clear(positions, 0, positions.Length);
            Array.Clear(tangents, 0, tangents.Length);
            // Unity stores sparse frames. A small position delta (e.g. E_ang_01)
            // may disappear if the tangent that kept this vertex is discarded.
            source.GetBlendShapeFrameVertices(i, 0, positions, normals, tangents);
            Array.Clear(normals, 0, normals.Length);
            for (int j = 0; j < frame.indices.Length; j++)
            {
                var delta = frame.normals[j];
                foreach (int index in targets[frame.indices[j]])
                {
                    if (normals[index].sqrMagnitude > 0 && (normals[index] - delta).sqrMagnitude > 1e-12f)
                        throw new InvalidDataException("同一顶点存在冲突的原生表情法线 " + name);
                    normals[index] = delta;
                }
            }
            copy.AddBlendShapeFrame(name, weight, positions, normals, tangents);
            if (copy.GetBlendShapeIndex(name) != i || copy.GetBlendShapeFrameWeight(i, 0) != weight)
                throw new InvalidDataException("表情顺序或权重发生变化 " + name);
            Array.Clear(checkPositions, 0, checkPositions.Length);
            Array.Clear(checkNormals, 0, checkNormals.Length);
            Array.Clear(checkTangents, 0, checkTangents.Length);
            copy.GetBlendShapeFrameVertices(i, 0, checkPositions, checkNormals, checkTangents);
            for (int j = 0; j < positions.Length; j++)
            {
                float dp = (checkPositions[j] - positions[j]).sqrMagnitude;
                float dn = (checkNormals[j] - normals[j]).sqrMagnitude;
                float dt = (checkTangents[j] - tangents[j]).sqrMagnitude;
                if (!(dp <= 1e-12f && dn <= 1e-12f && dt <= 1e-12f))
                    throw new InvalidDataException($"表情回读校验失败 {name} 顶点 {j}，" +
                        $"位移误差 {Mathf.Sqrt(dp):G6}，法线误差 {Mathf.Sqrt(dn):G6}，切线误差 {Mathf.Sqrt(dt):G6}");
            }
        }
        if (frames.Count != 0) throw new InvalidDataException("模型缺少部分原生表情。");
    }

    [Serializable] class BrowInk { public string sha256, di; public float[] color; public Point[] points; }

    // UV2 holds the original face DI coordinates on these islands only.
    // UV4.y = -8 distinguishes them from the -4..-5 and -6..-7 face palettes.
    static int BindBrowInk(Mesh mesh, string dir, string digest, Material[] materials)
    {
        string path = dir + "/BrowInk.json";
        if (!File.Exists(path)) return 0;
        var ink = JsonUtility.FromJson<BrowInk>(File.ReadAllText(path));
        if (ink.sha256 != digest || ink.points == null || ink.points.Length == 0 ||
            ink.color == null || ink.color.Length != 3 || string.IsNullOrEmpty(ink.di) ||
            Path.GetFileName(ink.di) != ink.di)
            throw new InvalidDataException("眉间描线数据与角色模型不匹配。");
        var uv = mesh.uv2;
        var tags = mesh.uv4;
        if (uv.Length != mesh.vertexCount || tags.Length != mesh.vertexCount)
            throw new InvalidDataException("角色缺少面部调色板通道。");
        var targets = MatchVertices(mesh, ink.points);
        var brow = new HashSet<int>();
        for (int i = 0; i < targets.Length; ++i)
            foreach (int j in targets[i])
            {
                if (tags[j].y >= -3 || (!brow.Add(j) && uv[j] != ink.points[i].native))
                    throw new InvalidDataException("眉间原始 UV 与面部调色板有冲突。");
                uv[j] = ink.points[i].native;
                tags[j] = new Vector2(0, -8);
            }

        int faces = 0, slot = -1;
        for (int s = 0; s < mesh.subMeshCount; ++s)
        {
            var indices = mesh.GetTriangles(s);
            for (int i = 0; i < indices.Length; i += 3)
            {
                int count = 0;
                for (int k = 0; k < 3; ++k)
                    if (brow.Contains(indices[i+k])) ++count;
                if (count == 0) continue;
                if (count != 3 || (slot >= 0 && slot != s))
                    throw new InvalidDataException("眉间描线跨越了其他面片或材质。");
                slot = s;
                ++faces;
            }
        }
        if (slot < 0 || slot >= materials.Length || !materials[slot] || !materials[slot].HasProperty("_BrowDI"))
            throw new InvalidDataException("未找到眉间描线对应的 lilToon 捏脸日光材质，请一并导入着色器。");
        var mask = materials.Where(m => m && m.HasProperty("_EarInkDI"))
            .Select(m => m.GetTexture("_EarInkDI") as Texture2D)
            .FirstOrDefault(t => t && AssetDatabase.GetAssetPath(t) == dir + "/" + ink.di);
        if (!mask) mask = BPAvatarBuilder.ImportNativeMap(dir, ink.di, false, true);
        if (!mask) throw new IOException("无法载入眉间描线贴图 " + ink.di);
        var body = new Material(materials[slot]);
        body.SetTexture("_BrowDI", mask);
        body.SetVector("_BrowInk", new Vector4(ink.color[0], ink.color[1], ink.color[2], 1));
        BPAvatarBuilder.SaveMaterial(body, dir, "BP Face Ink", "面部_眉间描线");
        if (!AssetDatabase.Contains(body)) throw new IOException("无法保存眉间描线材质。");
        materials[slot] = body;
        mesh.uv2 = uv;
        mesh.uv4 = tags;
        return faces;
    }

    // The hull normals control displacement and point into the face.
    // Skin a separate forward direction using the otherwise unused hull
    // tangents. Ordinary materials and older packages keep imported tangents.
    static void BindFaceInk(Mesh mesh, Material[] materials)
    {
        Vector4[] tangents = null;
        var uv = mesh.uv;
        for (int slot = 0; slot < mesh.subMeshCount; ++slot)
        {
            var mat = materials[slot];
            if (!mat || !mat.HasProperty("_FaceTint") || mat.GetVector("_FaceTint").w < .5f) continue;
            if (tangents == null)
            {
                tangents = mesh.tangents;
                if (tangents.Length == 0) tangents = new Vector4[mesh.vertexCount];
            }
            foreach (int i in mesh.GetTriangles(slot))
                if (uv[i].x > 1.5f) tangents[i] = new Vector4(0, -1, 0, 1);
        }
        if (tangents != null) mesh.tangents = tangents;
    }

    // Split shading normals pull the back-face contour apart at hard
    // edges. Weld only the displacement direction, never the lit normal.
    static void BindAccessoryInk(Mesh mesh, Material[] materials)
    {
        var uv = mesh.uv2;
        var tangents = mesh.tangents;
        if (uv.Length != mesh.vertexCount || tangents.Length != uv.Length) return;
        var positions = mesh.vertices;
        var normals = mesh.normals;
        if (normals.Length != uv.Length || materials.Length < mesh.subMeshCount) return;
        bool changed = false;
        for (int slot = 0; slot < mesh.subMeshCount; ++slot)
        {
            var mat = materials[slot];
            if (!mat || !mat.IsKeywordEnabled("BP_SURFACE_INK") ||
                !mat.HasProperty("_AccessoryMatCapIntensity") || mat.GetFloat("_AccessoryMatCapIntensity") <= 0)
                continue;
            var indices = mesh.GetTriangles(slot);
            // Angle weighting keeps triangulation density out of the result.
            var sums = new Dictionary<Vector3, Vector3>();
            for (int i = 0; i < indices.Length; i += 3)
            {
                for (int j = 0; j < 3; j++)
                {
                    var p = positions[indices[i + j]];
                    var a = positions[indices[i + (j + 1) % 3]] - p;
                    var b = positions[indices[i + (j + 2) % 3]] - p;
                    var cross = Vector3.Cross(a, b);
                    float area = cross.magnitude;
                    if (area < 1e-12f) continue;
                    sums.TryGetValue(p, out var sum);
                    sums[p] = sum + cross * (Mathf.Atan2(area, Vector3.Dot(a, b)) / area);
                }
            }
            foreach (int index in indices.Distinct())
            {
                // Preserve UV2 distances on raised trim. UV3 retains the source textures.
                if (uv[index].sqrMagnitude != 0f || !sums.TryGetValue(positions[index], out var sum)) continue;
                var t = tangents[index];
                var n = normals[index];
                if (sum.sqrMagnitude < 1e-8f || ((Vector3)t).sqrMagnitude < .5f) continue;
                var b = Vector3.Cross(n, t) * t.w;
                if (b.sqrMagnitude < .5f) continue;
                var local = new Vector3(Vector3.Dot(sum, t), Vector3.Dot(sum, b), Vector3.Dot(sum, n));
                // Octahedral encoding in the skinned tangent frame. Offset Y
                // into [-4, -2] to distinguish this data from old materials.
                local /= Mathf.Abs(local.x) + Mathf.Abs(local.y) + Mathf.Abs(local.z);
                var oct = new Vector2(local.x, local.y);
                if (local.z < 0)
                    oct = new Vector2(Mathf.Sign(oct.x) * (1 - Mathf.Abs(oct.y)), Mathf.Sign(oct.y) * (1 - Mathf.Abs(oct.x)));
                uv[index] = oct - new Vector2(0, 3);
                changed = true;
            }
        }
        if (changed) mesh.uv2 = uv;
    }

    static void SaveCopy(SkinnedMeshRenderer skin, Mesh copy, string path, Material[] materials)
    {
        AssetDatabase.CreateAsset(copy, AssetDatabase.GenerateUniqueAssetPath(path));
        if (!AssetDatabase.Contains(copy)) throw new IOException("无法保存修复后的表情网格。");
        Undo.RecordObject(skin, "BP 修复表情与眉间描线");
        skin.sharedMesh = copy;
        skin.sharedMaterials = materials;
        PrefabUtility.RecordPrefabInstancePropertyModifications(skin);
    }

    internal static int Apply(SkinnedMeshRenderer skin, string dir, Mesh original = null)
    {
        if (!File.Exists(dir + DataFile)) return 0; // Legacy or non-native face.
        var source = original ? original : skin.sharedMesh;
        string path = dir + "/Avatar.fbx";
        var bake = JsonUtility.FromJson<Bake>(File.ReadAllText(dir + DataFile));
        if (bake.version != 1 || AssetDatabase.GetAssetPath(source) != path ||
            bake.sha256 != BPAvatarBuilder.FileDigest(path))
            throw new InvalidDataException("表情法线与 Avatar.fbx 不属于同一次导出。");
        if (!source.isReadable) throw new InvalidOperationException("请为 Avatar.fbx 启用 Read/Write。");
        var copy = UnityEngine.Object.Instantiate(source);
        try
        {
            copy.name = source.name;
            Rebuild(source, copy, bake);
            var materials = skin.sharedMaterials;
            int count = BindBrowInk(copy, dir, bake.sha256, materials);
            BindFaceInk(copy, materials);
            BindAccessoryInk(copy, materials);
            SaveCopy(skin, copy, dir + "/BP Face Mesh.asset", materials);
            Debug.Log($"BP 已校验 {copy.blendShapeCount} 个表情，眉间描线 {count} 个三角面，原始 FBX 已保留。", skin);
            return count;
        }
        finally
        {
            if (!AssetDatabase.Contains(copy)) UnityEngine.Object.DestroyImmediate(copy);
        }
    }

    [MenuItem("Tools/BP Character Studio/还原当前角色眉间描线")]
    static void RepairBrows()
    {
        try
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
                throw new InvalidOperationException("请退出播放模式后再修复。");
            var scene = SceneManager.GetActiveScene();
            var skins = scene.GetRootGameObjects().SelectMany(o => o.GetComponentsInChildren<SkinnedMeshRenderer>(true))
                .Where(s => s.sharedMesh && s.sharedMesh.blendShapeCount > 0)
                .Where(s => File.Exists(Path.GetDirectoryName(AssetDatabase.GetAssetPath(s.sharedMesh)) + "/BrowInk.json"))
                .ToArray();
            if (skins.Length != 1) throw new InvalidOperationException("请打开与眉间描线数据对应的单角色 TryOn 场景。");
            var skin = skins[0];
            var current = skin.sharedMesh;
            var dir = Path.GetDirectoryName(AssetDatabase.GetAssetPath(current)).Replace('\\', '/');
            if (!File.Exists(dir + DataFile)) throw new IOException("未找到原始表情法线数据。");
            // R1 omitted triangles from a copy. Start again from the unmodified FBX
            // and reapply the same normal bake, preserving all scene-level overrides.
            var source = AssetDatabase.LoadAllAssetsAtPath(dir + "/Avatar.fbx").OfType<Mesh>()
                .SingleOrDefault(m => m.vertexCount == current.vertexCount && m.blendShapeCount == current.blendShapeCount &&
                    Enumerable.Range(0, m.blendShapeCount).All(i => m.GetBlendShapeName(i) == current.GetBlendShapeName(i)));
            if (!source || !source.isReadable || !current.isReadable || !source.vertices.SequenceEqual(current.vertices))
                throw new InvalidOperationException("当前网格与原始 FBX 不一致，已保留当前场景。");
            if (current.uv4.Any(v => v.y == -8f))
            {
                EditorUtility.DisplayDialog("BP Character Studio", "当前角色已还原眉间描线。", "确定");
                return;
            }
            int count = Apply(skin, dir, source);
            EditorSceneManager.MarkSceneDirty(scene);
            EditorUtility.DisplayDialog("BP Character Studio",
                $"眉间 {count} 个三角面已接入原始贴图，保留 {skin.sharedMesh.blendShapeCount} 个表情。请保存场景，再运行 Build & Test。", "确定");
        }
        catch (Exception e)
        {
            Debug.LogException(e);
            EditorUtility.DisplayDialog("BP Character Studio", e.Message, "确定");
        }
    }

    [MenuItem("Tools/BP Character Studio/修复当前角色表情法线")]
    static void RepairScene()
    {
        try
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
                throw new InvalidOperationException("请退出播放模式后再修复。");
            var scene = SceneManager.GetActiveScene();
            var skins = scene.GetRootGameObjects().SelectMany(o => o.GetComponentsInChildren<SkinnedMeshRenderer>(true))
                .Where(s => s.sharedMesh && s.sharedMesh.blendShapeCount > 0)
                .Where(s => {
                    var path = AssetDatabase.GetAssetPath(s.sharedMesh);
                    return path.EndsWith("/Avatar.fbx", StringComparison.Ordinal) &&
                        File.Exists(Path.GetDirectoryName(path) + DataFile);
                }).ToArray();
            if (skins.Length != 1)
                throw new InvalidOperationException("请打开与补丁对应的单角色 TryOn 场景。已修复的网格无需重复操作。");
            var skin = skins[0];
            var dir = Path.GetDirectoryName(AssetDatabase.GetAssetPath(skin.sharedMesh)).Replace('\\', '/');
            Apply(skin, dir);
            EditorSceneManager.MarkSceneDirty(scene);
            EditorUtility.DisplayDialog("BP Character Studio",
                $"已修复并校验 {skin.sharedMesh.blendShapeCount} 个表情。请保存当前场景，再运行 Build & Test。", "确定");
        }
        catch (Exception e)
        {
            Debug.LogException(e);
            EditorUtility.DisplayDialog("BP Character Studio", e.Message, "确定");
        }
    }
}
