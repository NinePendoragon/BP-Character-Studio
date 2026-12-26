using System;
using System.IO;
using System.Collections.Generic;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using VRC.SDK3.Avatars.Components;

public static class BPAvatarBuilder
{
    const string DaylightName = "BP Character Studio/lilToon Daylight";

    const string PendingAvatar = "BPCharacterStudio.PendingDaylightAvatar";

    static Shader DaylightShader(string avatarPath = null)
    {
        // Locate the container itself, even before lilToon installs its importer.
        var path = AssetDatabase.GUIDToAssetPath("34f466ae164a58c2b65e5a74640d6163");
        if (string.IsNullOrEmpty(path))
        {
            // Direct folder imports can have Unity-generated GUIDs.
            var scripts = AssetDatabase.FindAssets("BPAvatarBuilder t:MonoScript", new[] { "Assets" })
                .Select(AssetDatabase.GUIDToAssetPath)
                .Where(p => p.EndsWith("/Editor/BPAvatarBuilder.cs", StringComparison.Ordinal)).ToArray();
            if (scripts.Length != 1)
                throw new InvalidOperationException("无法定位捏脸日光，请检查试穿包是否完整或重复导入。");
            path = Path.GetDirectoryName(Path.GetDirectoryName(scripts[0])).Replace('\\', '/') + "/BPDaylight.lilcontainer";
        }
        string root = Path.GetDirectoryName(path).Replace('\\', '/');
        if (!File.Exists(path)) throw new FileNotFoundException("缺少 " + path + "，请完整导入试穿包。");
        if (!Shader.Find("lilToon"))
        {
            const string package = "Packages/jp.lilxyzw.liltoon";
            if (Directory.Exists(package) || Directory.Exists("Assets/lilToon") ||
                !string.IsNullOrEmpty(AssetDatabase.GUIDToAssetPath("3089979ac9fdd004ba564a7e5418ee8d")))
                throw new InvalidOperationException("检测到 lilToon 文件，但 Unity 未加载着色器。请等待编译完成或检查 Console 中的导入错误。");
            string archive = root + "/Editor/lilToon-2.4.1.bytes";
            if (Application.isBatchMode || !File.Exists(archive))
                throw new InvalidOperationException("请先在当前 Unity 项目安装 lilToon 2.4.1，再打开角色。");
            if (!EditorUtility.DisplayDialog("安装 lilToon 2.4.1",
                "捏脸日光需要 lilToon 2.4.1（作者 lilxyzw，MIT 许可）。许可全文和第三方声明见 " +
                root + "/Editor/lilToon-NOTICE.txt。\n\n将从试穿包离线安装到当前项目的 " + package + "，Unity 会重新编译脚本。" +
                (avatarPath == null ? "编译后请再次切换着色。" : "编译后将继续创建角色。"),
                "安装 lilToon", "取消")) return null;
            if (FileDigest(archive) != "90f8bed7cdd7435f4904bca3d885a81a1811bd25036d712f21942c531d940247")
                throw new InvalidDataException("lilToon 安装包校验失败，请重新导入完整试穿包。");
            // Publish a complete embedded package in one move. Never merge with a VCC install.
            string stage = "Temp/BP-lilToon-" + Guid.NewGuid().ToString("N");
            try
            {
                System.IO.Compression.ZipFile.ExtractToDirectory(archive, stage);
                Directory.Move(stage, package);
            }
            finally { if (Directory.Exists(stage)) Directory.Delete(stage, true); }
            if (avatarPath != null) SessionState.SetString(PendingAvatar, avatarPath);
            UnityEditor.PackageManager.Client.Resolve();
            return null;
        }
        var shader = AssetDatabase.LoadAssetAtPath<Shader>(path);
        if (!shader || shader.name != DaylightName || ShaderUtil.ShaderHasError(shader))
        {
            // The extension may have been imported before the scripted importer existed.
            AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceUpdate | ImportAssetOptions.ForceSynchronousImport);
            shader = AssetDatabase.LoadAssetAtPath<Shader>(path);
        }
        if (shader && shader.name == DaylightName && shader.isSupported && !ShaderUtil.ShaderHasError(shader))
            return shader;
        throw new InvalidOperationException("无法加载 lilToon 捏脸日光，请检查 " + path + " 和 Unity Console。");
    }

    [InitializeOnLoadMethod]
    static void ResumeAfterLilToonInstall()
    {
        string path = SessionState.GetString(PendingAvatar, "");
        if (string.IsNullOrEmpty(path)) return;
        SessionState.EraseString(PendingAvatar);
        EditorApplication.delayCall += () =>
        {
            try { CreateScene(path); }
            catch (Exception e) { ShowError(e); }
            finally { EditorUtility.ClearProgressBar(); }
        };
    }

    static void ShowError(Exception e)
    {
        Debug.LogException(e);
        EditorUtility.DisplayDialog("BP Character Studio", e.Message, "确定");
    }

    static float AvatarHeight(Animator animator)
    {
        var head = animator.GetBoneTransform(HumanBodyBones.Head);
        // Use the standing FBX proportions, independent of the avatar's world scale.
        return Mathf.Max(.1f, animator.transform.InverseTransformPoint(head.position).y * 1.17f);
    }

    [MenuItem("Tools/BP Character Studio/着色/lilToon 捏脸日光")]
    static void UseDaylight()
    {
        var avatar = Selection.activeGameObject ? Selection.activeGameObject.GetComponentInParent<VRCAvatarDescriptor>() : null;
        var animator = avatar ? avatar.GetComponent<Animator>() : null;
        if (!animator || !animator.isHuman)
        {
            EditorUtility.DisplayDialog("BP Character Studio", "请在 Hierarchy 选中要更换着色的 BP 角色。", "确定");
            return;
        }
        Shader shader;
        try
        {
            shader = DaylightShader();
        }
        catch (Exception e) { ShowError(e); return; }
        if (!shader) return;
        // Identify existing legacy materials by name only. Never load their shader.
        var materials = avatar.GetComponentsInChildren<SkinnedMeshRenderer>(true)
            .SelectMany(s => s.sharedMaterials).Where(m => m && m.shader &&
                m.shader.name == "BP Character Studio/PC Toon").Distinct().ToArray();
        if (materials.Length == 0)
        {
            Debug.Log("所选角色没有需要转换的 BP 材质。");
            return;
        }
        Undo.RecordObjects(materials, "BP 着色");
        float height = AvatarHeight(animator);
        AssetDatabase.StartAssetEditing();
        try
        {
            foreach (var material in materials)
            {
                // Preserve BP variants and the custom queue for transparent accessories.
                var keywords = material.shaderKeywords;
                int queue = material.renderQueue == material.shader.renderQueue ? -1 : material.renderQueue;
                material.shader = shader;
                material.shaderKeywords = keywords;
                material.renderQueue = queue;
                material.SetFloat("_BPHeight", height);
                EditorUtility.SetDirty(material);
                AssetDatabase.SaveAssetIfDirty(material);
            }
        }
        finally { AssetDatabase.StopAssetEditing(); }
        Debug.Log($"BP 已将 {materials.Length} 个共享材质切换至 {shader.name}。");
    }

    [MenuItem("Assets/BP Character Studio/Create PC Avatar")]
    static void CreateSelected()
    {
        try { CreateScene(AssetDatabase.GetAssetPath(Selection.activeObject)); }
        catch (Exception e) { ShowError(e); }
        finally { EditorUtility.ClearProgressBar(); }
    }

    [Serializable] internal class StudioExport
    {
        public string name, displayName, modelTime, modelCode;
        public bool fixedGaze, actions, outlines;

        // Legacy manifests stored an arbitrary .blend stem. Never use it as an asset path.
        public string AssetName => !string.IsNullOrEmpty(displayName) && !string.IsNullOrEmpty(name)
            && System.Text.RegularExpressions.Regex.IsMatch(name, @"\A[\w-]{1,72}\z") ? name : null;
    }

    internal static StudioExport ReadExport(string dir)
    {
        string path = dir + "/StudioExport.json";
        return File.Exists(path) ? JsonUtility.FromJson<StudioExport>(File.ReadAllText(path)) : null;
    }

    internal static string ScenePath(string dir, StudioExport studio)
    {
        return dir + (studio?.AssetName == null ? "/TryOn.unity" : "/TryOn-" + studio.AssetName + ".unity");
    }

    [MenuItem("Tools/BP Character Studio/打开导出的 VRChat 角色")]
    static void OpenStudioExport()
    {
        const string exports = "Assets/BPCharacterStudio/Exports";
        var manifests = Directory.Exists(exports)
            ? Directory.GetFiles(exports, "StudioExport.json", SearchOption.AllDirectories)
            : Array.Empty<string>();
        if (manifests.Length == 0)
        {
            EditorUtility.DisplayDialog("BP Character Studio", "请先导入启动器生成的 .unitypackage。", "确定");
            return;
        }
        if (manifests.Length > 1)
        {
            BPExportPicker.ShowExports(manifests);
            return;
        }
        OpenExport(Path.GetDirectoryName(manifests[0]).Replace((char)92, '/'));
    }

    internal static void OpenExport(string dir)
    {
        try
        {
            var studio = ReadExport(dir);
            if (studio == null) throw new InvalidDataException("缺少角色信息，请重新导入试穿包。");
            string path = ScenePath(dir, studio);
            if (File.Exists(path))
            {
                if (EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
                    EditorSceneManager.OpenScene(path);
            }
            else CreateScene(dir + "/Avatar.fbx");
        }
        catch (Exception e) { ShowError(e); }
        finally { EditorUtility.ClearProgressBar(); }
    }

    internal static void NameTryOnAvatar(GameObject avatar)
    {
        // The desktop client's local avatar cache identifies SDK tests by their name.
        ApplyWeddingGlovePalettes(avatar);
        var descriptor = avatar.GetComponent<VRCAvatarDescriptor>();
        bool mouthPatch = descriptor && descriptor.baseAnimationLayers.Any(layer =>
            layer.type == VRCAvatarDescriptor.AnimLayerType.FX && layer.animatorController &&
            layer.animatorController.name.StartsWith("BP Mouth FX", StringComparison.Ordinal));
        avatar.name = mouthPatch ? "BP1-Mouth-27.3" : "BP1-Expressions-27";
        PrefabUtility.RecordPrefabInstancePropertyModifications(avatar);
    }

    internal static string FileDigest(string path)
    {
        using (var hash = System.Security.Cryptography.SHA256.Create())
        using (var stream = File.OpenRead(path))
            return BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    // The embedded wedding role predates the costume albedo correction in Studio.
    // Replace only that bake. New characters carry their own dyes in the atlas.
    static void ApplyWeddingGlovePalettes(GameObject avatar)
    {
        const string root = "Assets/BPCharacterStudio/Character1Preview";
        const string model = "772123515fcdfd7baa6226b98ef6e3625ae5438aeb8e461d3143333c53a78ddb";
        var lit = AssetDatabase.LoadAssetAtPath<Texture2D>(root + "/WeddingGloveLit.png");
        var shadow = AssetDatabase.LoadAssetAtPath<Texture2D>(root + "/WeddingGloveShade.png");
        if (!lit || !shadow) return;
        // Older trial packages imported both glove maps before streaming was enabled.
        foreach (var texture in new[] {lit, shadow})
        {
            var importer = (TextureImporter)AssetImporter.GetAtPath(AssetDatabase.GetAssetPath(texture));
            if (importer.mipmapEnabled && !importer.streamingMipmaps)
            {
                importer.streamingMipmaps = true;
                importer.streamingMipmapsPriority = 0;
                importer.SaveAndReimport();
            }
        }
        foreach (var mat in avatar.GetComponentsInChildren<SkinnedMeshRenderer>(true)
            .SelectMany(s => s.sharedMaterials).Where(m => m && m.IsKeywordEnabled("BP_SURFACE_INK")).Distinct())
        {
            if (mat.GetFloat("_NativeCostumeUV") > .5) continue;
            var atlas = AssetDatabase.GetAssetPath(mat.mainTexture);
            if (Path.GetFileName(atlas) != "Avatar.png") continue;
            var mask = AssetDatabase.GetAssetPath(mat.GetTexture("_BodyInkDI"));
            if (Path.GetFileName(mask) != "BP_Post_DI_4.tga" ||
                FileDigest(mask) != "bd9138e03c2da35059f1e69b2e8ab8098ec9941b3b6943bc7098b4f9e9c4da66") continue;
            var provenance = Path.Combine(Path.GetDirectoryName(atlas), "SourceDigest.txt");
            if (!(File.Exists(provenance) && File.ReadAllText(provenance).Trim() == model) &&
                FileDigest(atlas) != "5e226b539d2c72efc31e3cfbf683244cf156c293452b1a940a45a153e423692f") continue;
            mat.mainTexture = lit;
            mat.SetTexture("_ShadowTex", shadow);
            mat.SetFloat("_NativeCostumeUV", 1);
            mat.SetFloat("_UseCostumeShadowDetail", 1);
            EditorUtility.SetDirty(mat);
        }
        AssetDatabase.SaveAssets();
    }

    internal static void ConfigureSdkImports(string dir)
    {
        var model = AssetImporter.GetAtPath(dir + "/Avatar.fbx") as ModelImporter;
        var atlas = AssetImporter.GetAtPath(dir + "/Avatar.png") as TextureImporter;
        if (!model || !atlas)
            throw new InvalidOperationException("试穿目录中缺少 Avatar.fbx 或 Avatar.png。");
        bool hasShapes = File.Exists(dir + "/FaceShapes.json");
        bool needTangents = File.Exists(dir + "/SurfaceInk.json") && model.importTangents != ModelImporterTangents.CalculateMikk;
        if (needTangents || !model.isReadable || (hasShapes && !model.importBlendShapes) || (hasShapes && model.importBlendShapeNormals != ModelImporterNormals.Import))
        {
            if (needTangents) model.importTangents = ModelImporterTangents.CalculateMikk;
            model.isReadable = true;
            if (hasShapes) model.importBlendShapes = true;
            if (hasShapes)
                model.importBlendShapeNormals = ModelImporterNormals.Import;
            model.SaveAndReimport();
        }
        if (!atlas.streamingMipmaps)
        {
            atlas.streamingMipmaps = true;
            atlas.streamingMipmapsPriority = 0;
            atlas.SaveAndReimport();
        }
    }

    [Serializable] class NativeManifest { public NativeMaterial[] materials; }
    [Serializable] class NativeMaterial
    {
        public string slot, label, di, hi, lash, iris, spec, bodyDI, earDI, lensMask;
        public string outlineGroup;
        public float outlineScale;
        public float[] lensTint;
        public string accessoryMask, accessoryMatCap;
        public float matCapIntensity;
        public float[] glow, glow2;
        public float opacity;
        public bool blend;
        public float lensOffset;
        public bool laceSkirt, punchThrough, shadowDetail, atlasOpaque, bodySkin, skinSRGB, accessoryInk;
        public string skinSP;
        public bool nativeChannels;
        public float detailAO;
        public float skinThreshold, skinGain;
        public float[] emission, earDistances, earWidths, earColor;
        public float strength;
        public bool diSRGB;
        public float exponent, fraction, power, scale, intensity;
    }

    internal static Texture2D ImportNativeMap(string dir, string file, bool srgb, bool alphaOnly = false)
    {
        ConfigureNativeMap(dir, file, srgb, alphaOnly);
        return AssetDatabase.LoadAssetAtPath<Texture2D>(dir + "/" + file);
    }

    static void ConfigureNativeMap(string dir, string file, bool srgb, bool alphaOnly, bool detail = false)
    {
        var path = dir + "/" + file;
        var importer = AssetImporter.GetAtPath(path) as TextureImporter;
        if (!importer) throw new IOException("找不到角色原图 " + path);
        importer.textureType = alphaOnly ? TextureImporterType.SingleChannel : TextureImporterType.Default;
        if (alphaOnly && !detail)
        {
            var settings = new TextureImporterSettings();
            importer.ReadTextureSettings(settings);
            settings.singleChannelComponent = TextureImporterSingleChannelComponent.Alpha;
            importer.SetTextureSettings(settings);
        }
        importer.sRGBTexture = srgb;
        importer.alphaSource = TextureImporterAlphaSource.FromInput;
        importer.alphaIsTransparency = false;
        importer.textureCompression = TextureImporterCompression.Uncompressed;
        importer.GetSourceTextureWidthAndHeight(out int width, out int height);
        importer.maxTextureSize = Mathf.Clamp(Mathf.NextPowerOfTwo(Mathf.Max(width, height)), 32, 16384);
        importer.npotScale = TextureImporterNPOTScale.None;
        importer.wrapMode = TextureWrapMode.Repeat;
        importer.mipmapEnabled = true;
        importer.streamingMipmaps = true;
        importer.filterMode = FilterMode.Trilinear;
        importer.anisoLevel = 8;
        if (alphaOnly || detail)
        {
            // Keep DI red and the original ink alpha in two linear channels.
            // Only native skin and fabric need more than the old Alpha8.
            if (detail) importer.swizzleG = TextureImporterSwizzle.A;
            var pc = importer.GetPlatformTextureSettings("Standalone");
            pc.overridden = true;
            pc.maxTextureSize = importer.maxTextureSize;
            pc.format = detail ? TextureImporterFormat.RG16 : TextureImporterFormat.Alpha8;
            importer.SetPlatformTextureSettings(pc);
        }
        importer.SaveAndReimport();
    }

    // The FBX still binds against the original slot. Prefix only the final asset.
    internal static void SaveMaterial(Material material, string dir, string slot, string label)
    {
        if (!string.IsNullOrEmpty(label) && System.Text.RegularExpressions.Regex.IsMatch(label, @"\A[\w-]{1,20}\z"))
            slot = label + "__" + slot;
        string path = AssetDatabase.GenerateUniqueAssetPath(dir + "/" + slot + ".mat");
        material.name = Path.GetFileNameWithoutExtension(path);
        AssetDatabase.CreateAsset(material, path);
    }

    internal static bool MaterialSlot(Material material, string prefix) =>
        material && (material.name.StartsWith(prefix, StringComparison.Ordinal) ||
                     material.name.Contains("__" + prefix));

    static string MaterialLabel(NativeMaterial source)
    {
        // Older packages have shader inputs and slot IDs, but no part labels.
        if (source.lensTint?.Length == 4) return "眼镜_镜片";
        if (!string.IsNullOrEmpty(source.lash)) return "眼睫毛";
        if (!string.IsNullOrEmpty(source.earDI)) return "皮肤_耳部";
        if (!string.IsNullOrEmpty(source.label) && source.label != "角色") return source.label;
        if (!string.IsNullOrEmpty(source.iris)) return "眼睛_虹膜";
        if (source.bodySkin) return "皮肤_身体";
        if (source.accessoryInk || source.slot.StartsWith("BP_Accessory_", StringComparison.Ordinal)) return "饰品";
        if (source.slot.StartsWith("BP_Hair_", StringComparison.Ordinal)) return "头发";
        return "身体与服装";
    }

    static void AssignMaterials(SkinnedMeshRenderer[] skins, Material body, string dir)
    {
        var sources = new[] {dir + "/Hair.json", dir + "/Eyes.json", dir + "/SurfaceInk.json", dir + "/AccessorySurfaces.json"}
            .Where(File.Exists)
            .SelectMany(file => JsonUtility.FromJson<NativeManifest>(File.ReadAllText(file)).materials).ToArray();
        var materials = new System.Collections.Generic.Dictionary<string, Material>();
        var textures = new List<(Material mat, string property, string file, bool srgb, bool alphaOnly)>();
        void Map(Material mat, string property, string file, bool srgb, bool alphaOnly = false) =>
            textures.Add((mat, property, file, srgb, alphaOnly));
        foreach (var source in sources)
        {
            var owners = skins.Where(s => s.sharedMaterials.Any(m => m && m.name == source.slot)).ToArray();
            if (owners.Length == 0) throw new InvalidOperationException("FBX 缺少材质槽 " + source.slot);
            foreach (var owner in owners)
            {
                var mesh = owner.sharedMesh;
                if (mesh.uv2.Length != mesh.vertexCount || mesh.uv3.Length != mesh.vertexCount ||
                    ((!string.IsNullOrEmpty(source.bodyDI) || !string.IsNullOrEmpty(source.earDI)) &&
                      mesh.uv4.Length != mesh.vertexCount))
                    throw new InvalidOperationException("角色模型缺少原始材质 UV：" + source.slot);
            }
            var material = new Material(body);
            if (source.atlasOpaque && string.IsNullOrEmpty(source.lash) && string.IsNullOrEmpty(source.iris))
                material.SetFloat("_AtlasOpaque", 1);
            // Both the accessory and surface ink passes can carry SP emission.
            if (!string.IsNullOrEmpty(source.accessoryMask))
                Map(material, "_AccessoryMask", source.accessoryMask, false);
            if (!string.IsNullOrEmpty(source.accessoryMatCap))
            {
                Map(material, "_AccessoryMatCap", source.accessoryMatCap, true);
                material.SetFloat("_AccessoryMatCapIntensity", source.matCapIntensity);
            }
            if (source.glow?.Length >= 3 && source.glow2?.Length >= 3)
            {
                material.SetVector("_AccessoryGlow", new Vector4(source.glow[0], source.glow[1], source.glow[2], 0));
                material.SetVector("_AccessoryGlow2", new Vector4(source.glow2[0], source.glow2[1], source.glow2[2], 0));
            }
            if (!string.IsNullOrEmpty(source.bodyDI) || !string.IsNullOrEmpty(source.earDI))
            {
                material.EnableKeyword("BP_SURFACE_INK");
                if (!string.IsNullOrEmpty(source.bodyDI) &&
                    (source.outlineGroup == "skin" || source.outlineGroup == "cloth"))
                {
                    material.SetOverrideTag("BPOutlineGroup", source.outlineGroup);
                    material.SetFloat("_BodyOutlineScale", Mathf.Clamp(source.outlineScale, 0f, 2f));
                }
                if (source.laceSkirt) material.SetFloat("_BPLaceSkirt", 1);
                if (source.shadowDetail && !source.bodySkin && !source.accessoryInk &&
                    !source.laceSkirt && !source.punchThrough && !string.IsNullOrEmpty(source.bodyDI))
                    material.SetFloat("_BPClothContour", 1);
                material.SetFloat("_UseCostumeShadowDetail", source.shadowDetail ? 1 : 0);
                if (source.nativeChannels)
                    material.SetFloat("_BPDetailAO", Mathf.Clamp01(source.detailAO));
                if (!string.IsNullOrEmpty(source.bodyDI))
                    Map(material, "_BodyInkDI", source.bodyDI, false, !source.nativeChannels);
                if (source.bodySkin && !source.shadowDetail && !string.IsNullOrEmpty(source.bodyDI))
                {
                    material.SetFloat("_BPBodySkin", 1);
                    if (!string.IsNullOrEmpty(source.skinSP))
                    {
                        Map(material, "_BPSkinSP", source.skinSP, source.skinSRGB);
                        material.SetVector("_BPSkinGate", new Vector4(source.skinThreshold,
                            source.skinGain, source.skinSRGB ? 1 : 0, 0));
                    }
                }
                if (!string.IsNullOrEmpty(source.earDI))
                {
                    Map(material, "_EarInkDI", source.earDI, false, true);
                    var d = source.earDistances;
                    var w = source.earWidths;
                    material.SetVector("_EarDistances", new Vector4(d[0],d[1],d[2],0));
                    material.SetVector("_EarWidths", new Vector4(w[0],w[1],w[2],0));
                    var c = source.earColor;
                    if (c != null) material.SetVector("_EarInk", new Vector4(c[0],c[1],c[2],1));
                }
            }
            else if (source.glow != null && source.glow.Length == 3)
            {
                material.EnableKeyword("BP_NATIVE_ACCESSORY");
                if (source.punchThrough && (!source.blend || string.IsNullOrEmpty(source.accessoryMask)))
                    throw new InvalidOperationException("镂空面料缺少半透明设置或 SP 贴图。");
                material.SetFloat("_AccessoryPunchThrough", source.punchThrough ? 1 : 0);
                material.SetFloat("_UseCostumeShadowDetail", source.shadowDetail ? 1 : 0);
                material.SetFloat("_AccessoryOpacity", source.opacity);
                if (source.blend)
                {
                    material.SetOverrideTag("RenderType", "Transparent");
                    material.renderQueue = (int)UnityEngine.Rendering.RenderQueue.Transparent;
                    material.SetFloat("_SrcBlend", (float)UnityEngine.Rendering.BlendMode.SrcAlpha);
                    material.SetFloat("_DstBlend", (float)UnityEngine.Rendering.BlendMode.OneMinusSrcAlpha);
                    material.SetFloat("_DepthWrite", 0);
                    material.SetShaderPassEnabled("SHADOWCASTER", false);
                }
            }
            else if (source.lensTint != null && source.lensTint.Length == 4)
            {
                var glasses = Shader.Find("BP Character Studio/Glasses");
                if (!glasses || !glasses.isSupported || ShaderUtil.ShaderHasError(glasses))
                    throw new InvalidOperationException("Unity 无法加载 BPGlasses.shader，请重新导入完整试穿包。");
                material.shader = glasses;
                material.renderQueue = -1;
                var tint = source.lensTint;
                material.SetVector("_LensTint", new Vector4(tint[0], tint[1], tint[2], tint[3]));
                material.SetVector("_LensSettings", new Vector4(source.scale, source.lensOffset, source.intensity, source.power));
                if (!string.IsNullOrEmpty(source.lensMask))
                    Map(material, "_LensTexture", source.lensMask, false);
            }
            else if (!string.IsNullOrEmpty(source.lash))
            {
                material.EnableKeyword("BP_NATIVE_LASH");
                Map(material, "_LashCoverage", source.lash, false);
            }
            else if (!string.IsNullOrEmpty(source.iris))
            {
                material.EnableKeyword("BP_NATIVE_IRIS");
                Map(material, "_IrisDiffuse", source.iris, true);
                if (!string.IsNullOrEmpty(source.spec))
                {
                    Map(material, "_IrisSpec", source.spec, false);
                    var e = source.emission;
                    material.SetVector("_IrisEmission", new Vector4(e[0], e[1], e[2], source.strength));
                }
            }
            else material.EnableKeyword("BP_NATIVE_HAIR");
            if (!string.IsNullOrEmpty(source.di))
            {
                Map(material, "_HairDI", source.di, source.diSRGB);
                material.SetFloat("_HairUseDI", 1);
                material.SetFloat("_HairDISRGB", source.diSRGB ? 1 : 0);
            }
            if (!string.IsNullOrEmpty(source.hi))
            {
                Map(material, "_HairHI", source.hi, false);
                material.SetFloat("_HairUseHI", 1);
                material.SetVector("_HairFresnel", new Vector4(source.exponent, source.fraction, source.power, source.scale));
                material.SetFloat("_HairIntensity", source.intensity);
            }
            materials[source.slot] = material;
        }

        // Each refresh can recompile the lilToon container. Import unique maps
        // together, then fetch the finished assets before serializing materials.
        AssetDatabase.StartAssetEditing();
        try
        {
            foreach (var maps in textures.GroupBy(t => (t.file, t.srgb)))
            {
                bool detail = maps.Any(t => t.property == "_BodyInkDI" && !t.alphaOnly);
                if (detail)
                    foreach (var t in maps.Where(t => t.property == "_BodyInkDI"))
                        t.mat.SetFloat("_BPInkRG", 1);
                ConfigureNativeMap(dir, maps.Key.file, maps.Key.srgb, maps.All(t => t.alphaOnly), detail);
            }
        }
        finally { AssetDatabase.StopAssetEditing(); }
        foreach (var binding in textures)
        {
            var texture = AssetDatabase.LoadAssetAtPath<Texture2D>(dir + "/" + binding.file);
            if (!texture) throw new IOException("无法加载角色原图 " + binding.file);
            binding.mat.SetTexture(binding.property, texture);
        }
        foreach (var source in sources)
            SaveMaterial(materials[source.slot], dir, source.slot, MaterialLabel(source));
        foreach (var skin in skins)
            skin.sharedMaterials = skin.sharedMaterials.Select(m => m && materials.TryGetValue(m.name, out var mapped)
                ? mapped : m && m.shader && m.shader.name == "BP Character Studio/Native Outline" ? m : body).ToArray();
    }

    [Serializable] class OutlineManifest
    {
        public OutlineMaterial[] materials;
        public int topologyVersion, faceCount;
        public bool onCharacter;
    }
    [Serializable] class OutlineMaterial
    {
        public string slot, label;
        public float[] color, distances, widthSteps, faceTint;
        public float normalScale, depthShift;
        public int triangleCount, collapsedCount;
    }

    static Dictionary<int, OutlineMaterial> ValidateOutline(Mesh mesh, Material[] assigned, OutlineManifest source)
    {
        int uvCount = mesh.uv.Length;
        if (uvCount != mesh.vertexCount)
            throw new InvalidDataException($"描边线宽数据 UV0 不完整，Unity 顶点 {mesh.vertexCount}，UV0 {uvCount}。");
        if (source.topologyVersion != 0 && source.topologyVersion != 1)
            throw new InvalidDataException("不支持的描边数据版本，请更新 Unity 导入脚本。");
        var slots = new Dictionary<int, OutlineMaterial>();
        var names = new HashSet<string>();
        Vector3[] positions = null;
        long total = 0;
        for (int i = 0; i < assigned.Length; ++i)
        {
            var name = assigned[i] ? assigned[i].name : "";
            var item = source.materials.SingleOrDefault(m => m.slot == name);
            if (item == null && source.onCharacter) continue;
            if (item == null) throw new InvalidDataException("无法识别独立描边材质：" + name);
            if (i >= mesh.subMeshCount || mesh.GetTopology(i) != MeshTopology.Triangles || !names.Add(name))
                throw new InvalidDataException("描边子网格缺失、重复或拓扑异常：" + name);
            slots.Add(i, item);
            int actual = (int)(mesh.GetIndexCount(i) / 3);
            if (source.topologyVersion == 0)
            {
                // Legacy exports have no evidence of collapsed corners.
                total += actual;
                continue;
            }
            if (item.triangleCount <= 0 || item.collapsedCount < 0 || item.collapsedCount > item.triangleCount)
                throw new InvalidDataException("描边三角面记录无效：" + name);
            total += item.triangleCount;
            int retained = 0;
            if (item.collapsedCount > 0)
            {
                if (positions == null) positions = mesh.vertices;
                var indices = mesh.GetTriangles(i);
                for (int j = 0; j < indices.Length; j += 3)
                {
                    var a = positions[indices[j]];
                    var b = positions[indices[j + 1]];
                    var c = positions[indices[j + 2]];
                    // Vector3.operator == uses a tolerance that swallows small facial details.
                    if (a.Equals(b) || b.Equals(c) || c.Equals(a)) ++retained;
                }
            }
            if (actual > item.triangleCount || actual - retained != item.triangleCount - item.collapsedCount)
                throw new InvalidDataException($"描边 {name} 三角面不一致，Blender {item.triangleCount}（重合 {item.collapsedCount}），Unity {actual}（重合 {retained}）。");
        }
        foreach (var item in source.materials)
            if (!names.Contains(item.slot)) throw new InvalidDataException("Unity 缺少描边材质：" + item.slot);
        if (total != source.faceCount)
            throw new InvalidDataException(source.topologyVersion == 0
                ? $"旧版描边三角面数不一致，Blender {source.faceCount}，Unity {total}。请使用新版导出器重新导出。"
                : "Outline.json 描边总数与各材质的三角面数不一致。");
        return slots;
    }

    static SkinnedMeshRenderer PrepareOutline(GameObject obj, string dir)
    {
        var skins = obj.GetComponentsInChildren<SkinnedMeshRenderer>().Where(s => !BPGarmentPhysics.IsGarment(s)).ToArray();
        var manifest = dir + "/Outline.json";
        if (!File.Exists(manifest)) return skins.SingleOrDefault();
        var source = JsonUtility.FromJson<OutlineManifest>(File.ReadAllText(manifest));
        if (source?.materials == null || source.materials.Length == 0 ||
            source.materials.Any(m => string.IsNullOrEmpty(m?.slot)))
            throw new InvalidDataException("Outline.json 缺少描边材质记录。");
        var shell = skins.SingleOrDefault(r => r.sharedMaterials.Any(m => m && m.name == source.materials[0].slot));
        if (!shell) throw new InvalidDataException("Unity 缺少描边材质：" + source.materials[0].slot);
        var shader = Shader.Find("BP Character Studio/Native Outline");
        if (!shader || !shader.isSupported || ShaderUtil.ShaderHasError(shader))
            throw new InvalidOperationException("Unity 无法加载 BPNativeOutline.shader。");
        var assigned = shell.sharedMaterials;
        var slots = ValidateOutline(shell.sharedMesh, assigned, source);
        foreach (var slot in slots)
        {
            var item = slot.Value;
            var material = new Material(shader);
            material.SetVector("_Ink", new Vector4(item.color[0], item.color[1], item.color[2], 1));
            if (item.faceTint != null && item.faceTint.Length == 3)
                material.SetVector("_FaceTint", new Vector4(item.faceTint[0], item.faceTint[1], item.faceTint[2], 1));
            if (item.distances != null && item.distances.Length == 3)
            {
                var d = item.distances;
                material.SetVector("_Distances", new Vector4(d[0], d[1], d[2], 0));
                material.SetVector("_Profile", new Vector4(item.widthSteps[0], item.widthSteps[1],
                    item.normalScale, item.depthShift));
            }
            SaveMaterial(material, dir, item.slot, string.IsNullOrEmpty(item.label) ? "描边" : item.label);
            assigned[slot.Key] = material;
        }
        shell.sharedMaterials = assigned;
        if (source.onCharacter) return shell;
        shell.shadowCastingMode = UnityEngine.Rendering.ShadowCastingMode.Off;
        shell.receiveShadows = false;
        return skins.Single(r => r != shell);
    }

    static void ConfigureGaze(VRCAvatarDescriptor descriptor, SkinnedMeshRenderer skin, Transform head, bool fixedGaze)
    {
        var bones = skin.bones;
        var weighted = new System.Collections.Generic.HashSet<Transform>();
        foreach (var weight in skin.sharedMesh.boneWeights)
        {
            if (weight.weight0 > 0) weighted.Add(bones[weight.boneIndex0]);
            if (weight.weight1 > 0) weighted.Add(bones[weight.boneIndex1]);
            if (weight.weight2 > 0) weighted.Add(bones[weight.boneIndex2]);
            if (weight.weight3 > 0) weighted.Add(bones[weight.boneIndex3]);
        }
        // The assembled rig can contain another copy of the eye chain with no skin.
        // eye_L/R rotates the iris and pupil. The eyelid bones are its siblings.
        Transform Eye(string side)
        {
            var candidates = head.GetComponentsInChildren<Transform>(true)
                .Where(t => t.name.Split('.')[0] == "eye_" + side &&
                    t.GetComponentsInChildren<Transform>(true).Any(b =>
                        b.name.Split('.')[0] == side + "_iris" && weighted.Contains(b))).ToArray();
            return candidates.Length == 1 ? candidates[0] : null;
        }
        var left = Eye("L");
        var right = Eye("R");
        if (!left || !right)
        {
            Debug.LogWarning("无法唯一识别带虹膜蒙皮的眼球骨骼，跳过眼球跟随。");
            return;
        }
        var avatar = new SerializedObject(descriptor);
        var settings = avatar.FindProperty("customEyeLookSettings");
        avatar.FindProperty("enableEyeLook").boolValue = true;
        settings.FindPropertyRelative("leftEye").objectReferenceValue = left;
        settings.FindPropertyRelative("rightEye").objectReferenceValue = right;
        var straight = settings.FindPropertyRelative("eyesLookingStraight");
        straight.FindPropertyRelative("linked").boolValue = false;
        straight.FindPropertyRelative("left").quaternionValue = left.localRotation;
        straight.FindPropertyRelative("right").quaternionValue = right.localRotation;
        avatar.ApplyModifiedPropertiesWithoutUndo();
        if (!BPStableGaze.Apply(descriptor, fixedGaze, false))
            Debug.LogWarning("双眼视线设置未生效，请检查角色眼骨。", descriptor);
    }

    // A renderer bind pose maps mesh-local coordinates to bone-local coordinates.
    // Its inverse recovers the pivot before any animation or Humanoid retargeting.
    static Vector3 BindViewpoint(Transform root, SkinnedMeshRenderer skin, out Vector3 head)
    {
        var bones = skin.bones;
        var bind = skin.sharedMesh.bindposes;
        var meshToAvatar = root.worldToLocalMatrix * skin.transform.localToWorldMatrix;
        Vector3? Pivot(string name)
        {
            int i = Array.FindIndex(bones, bone => bone && bone.name == name);
            if (i < 0 || i >= bind.Length) return null;
            return (meshToAvatar * bind[i].inverse).MultiplyPoint3x4(Vector3.zero);
        }
        head = Pivot("Head") ?? throw new InvalidDataException("角色蒙皮缺少头部绑定坐标");
        var left = Pivot("L_eye_root") ?? Pivot("L_iris");
        var right = Pivot("R_eye_root") ?? Pivot("R_iris");
        if (!left.HasValue || !right.HasValue)
        {
            Debug.LogWarning("蒙皮缺少成对眼骨，使用头骨绑定位置估算视点。");
            return head + Vector3.up * 0.08f;
        }
        var midpoint = (left.Value + right.Value) * 0.5f;
        var hips = Pivot("Hips");
        if (float.IsNaN(midpoint.sqrMagnitude) || float.IsInfinity(midpoint.sqrMagnitude) ||
            (hips.HasValue && midpoint.y <= hips.Value.y))
            throw new InvalidDataException("双眼绑定坐标无效，无法设置第一人称视点");
        return midpoint;
    }

    static Dictionary<string, Quaternion> HandBindRotations(GameObject model)
    {
        // An animated FBX can open on the first applause frame. Recover hand
        // pivots from the skin instead of treating that frame as a T-pose.
        var rotations = new Dictionary<string, Quaternion>();
        foreach (var skin in model.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                     .Where(s => s.sharedMesh && !BPGarmentPhysics.IsGarment(s)))
        {
            var bones = skin.bones;
            var poses = skin.sharedMesh.bindposes;
            if (bones.Length != poses.Length) continue;
            var binds = new Dictionary<Transform, Matrix4x4>();
            for (int i = 0; i < bones.Length; ++i)
                if (bones[i]) binds[bones[i]] = poses[i];
            foreach (var hand in binds.Keys.Where(b => b.name == "LeftHand" || b.name == "RightHand"))
            {
                foreach (var bone in hand.GetComponentsInChildren<Transform>(true))
                {
                    if (rotations.ContainsKey(bone.name) || !binds.TryGetValue(bone, out var child) ||
                        !binds.TryGetValue(bone.parent, out var parent)) continue;
                    // Both matrices use the same mesh space, including palm helpers.
                    var local = parent * child.inverse;
                    if (local.determinant > 0f) rotations.Add(bone.name, local.rotation);
                }
            }
        }
        return rotations;
    }

    static bool RestoreStandingSkeleton(SkinnedMeshRenderer skin, Transform avatar, bool migrating)
    {
        var bones = skin.bones;
        var poses = skin.sharedMesh.bindposes;
        if (poses.Length != bones.Length) throw new InvalidDataException("蒙皮骨骼数与绑定矩阵数不同");
        var targets = new Dictionary<Transform, Matrix4x4>();
        var meshToWorld = skin.transform.localToWorldMatrix;
        for (int i = 0; i < bones.Length; i++)
            if (bones[i]) targets[bones[i]] = meshToWorld * poses[i].inverse;

        Vector3 LocalPivot(Matrix4x4 world) => avatar.InverseTransformPoint(world.MultiplyPoint3x4(Vector3.zero));
        var hips = bones.First(b => b && b.name == "Hips");
        var head = bones.First(b => b && b.name == "Head");
        var standingSpan = LocalPivot(targets[head]).y - LocalPivot(targets[hips]).y;
        if (!(standingSpan > 0)) throw new InvalidDataException("头部与髋部的绑定高度无效");
        float Drop(Transform bone) => LocalPivot(targets[bone]).y - avatar.InverseTransformPoint(bone.position).y;
        // Only correct existing generated prefabs with the large downward displacement.
        if (migrating && (Drop(hips) < standingSpan / 2 || Drop(head) < standingSpan / 2)) return false;

        int Depth(Transform bone)
        {
            int count = 0;
            for (var t = bone.parent; t; t = t.parent) count++;
            return count;
        }
        foreach (var bone in targets.Keys.OrderBy(Depth))
        {
            var local = bone.parent.worldToLocalMatrix * targets[bone];
            var position = local.MultiplyPoint3x4(Vector3.zero);
            var rotation = local.rotation;
            if ((bone.localPosition - position).sqrMagnitude > 1e-12f ||
                Quaternion.Angle(bone.localRotation, rotation) > 0.005f)
            {
                bone.localPosition = position;
                bone.localRotation = rotation;
                PrefabUtility.RecordPrefabInstancePropertyModifications(bone);
            }
        }
        // Verify the actual hierarchy after writing parent-relative transforms.
        foreach (string name in new[] { "Hips", "Head", "LeftFoot", "RightFoot", "L_eye_root", "R_eye_root" })
        {
            var bone = bones.FirstOrDefault(b => b && b.name == name);
            if (!bone && name.EndsWith("_eye_root")) continue;
            if (!bone || Vector3.Distance(avatar.InverseTransformPoint(bone.position), LocalPivot(targets[bone])) > 0.001f)
                throw new InvalidDataException("恢复站姿后骨骼与绑定坐标不一致：" + name);
        }
        return true;
    }

    internal static void RepairStandingAvatar(string prefabPath)
    {
        var root = PrefabUtility.LoadPrefabContents(prefabPath);
        try
        {
            var descriptor = root.GetComponent<VRCAvatarDescriptor>();
            var skin = descriptor ? descriptor.VisemeSkinnedMesh : null;
            if (!skin && descriptor) skin = descriptor.customEyeLookSettings.eyelidsSkinnedMesh;
            if (!skin) return;
            bool restored = RestoreStandingSkeleton(skin, root.transform, true);
            Vector3 expected = BindViewpoint(root.transform, skin, out var head);
            bool lowView = descriptor.ViewPosition.y < head.y && (descriptor.ViewPosition - expected).sqrMagnitude > 1e-8f;
            bool mouthUpdated = BPMouthPlayback.Install(descriptor, Path.GetDirectoryName(prefabPath).Replace('\\', '/'));
            if (!restored && !lowView && !mouthUpdated) return;
            descriptor.ViewPosition = expected;
            if (!PrefabUtility.SaveAsPrefabAsset(root, prefabPath))
                throw new IOException("无法保存修复后的角色预制体");
        }
        finally
        {
            PrefabUtility.UnloadPrefabContents(root);
        }

        // Reload the saved variant to check that the bone overrides were persisted.
        var saved = AssetDatabase.LoadAssetAtPath<GameObject>(prefabPath);
        var avatar = saved.GetComponent<VRCAvatarDescriptor>();
        var renderer = avatar.VisemeSkinnedMesh ? avatar.VisemeSkinnedMesh : avatar.customEyeLookSettings.eyelidsSkinnedMesh;
        var eyeBones = renderer.bones.Where(b => b && (b.name == "L_eye_root" || b.name == "R_eye_root")).ToArray();
        if (eyeBones.Length == 2)
        {
            var eye = saved.transform.InverseTransformPoint((eyeBones[0].position + eyeBones[1].position) / 2);
            if (Vector3.Distance(eye, avatar.ViewPosition) > 0.002f)
                throw new InvalidDataException($"预制体回读失败：眼睛 {eye:F4}，视点 {avatar.ViewPosition:F4}");
            Debug.Log($"角色 1 已核对预制体中的双眼与第一人称视点：{eye:F4}");
        }
    }

    [Serializable] class FaceShapeManifest { public BakedFaceShape[] shapes; }
    [Serializable] internal class BakedFaceShape { public string name, group, title; [NonSerialized] public string importedName; }

    [Serializable] class FaceSurfaceSample
    {
        public string shape;
        public float maximumOutlineMovement;
        public int movingNormals;
    }
    [Serializable] class FaceSurfaceCheck
    {
        public int protectedTriangles;
        public List<FaceSurfaceSample> shapes = new List<FaceSurfaceSample>();
    }

    static void ConfigureFaceShapes(VRCAvatarDescriptor descriptor, SkinnedMeshRenderer skin, string dir)
    {
        var path = dir + "/FaceShapes.json";
        if (!File.Exists(path)) return;
        var manifest = JsonUtility.FromJson<FaceShapeManifest>(File.ReadAllText(path));
        var mesh = skin.sharedMesh;
        var offsets = new Vector3[mesh.vertexCount];
        var outlineVertices = Enumerable.Range(0, mesh.subMeshCount)
            .Where(i => skin.sharedMaterials[i] && skin.sharedMaterials[i].shader &&
                skin.sharedMaterials[i].shader.name == "BP Character Studio/Native Outline")
            .SelectMany(i => mesh.GetTriangles(i)).Distinct().ToArray();
        var normals = new Vector3[mesh.vertexCount];
        var uv = mesh.uv4;
        var check = new FaceSurfaceCheck();
        if (uv.Length == mesh.vertexCount)
        {
            for (int i = 0; i < mesh.subMeshCount; i++)
            {
                var triangles = mesh.GetTriangles(i);
                for (int j = 0; j < triangles.Length; j += 3)
                    if (uv[triangles[j]].y < -3 && uv[triangles[j+1]].y < -3 && uv[triangles[j+2]].y < -3)
                        check.protectedTriangles++;
            }
        }
        foreach (var shape in manifest.shapes)
        {
            var matches = Enumerable.Range(0, mesh.blendShapeCount).Where(i =>
                mesh.GetBlendShapeName(i) == shape.name ||
                mesh.GetBlendShapeName(i).EndsWith("." + shape.name, StringComparison.Ordinal)).ToArray();
            if (matches.Length != 1 || mesh.GetBlendShapeFrameCount(matches[0]) == 0)
                throw new InvalidOperationException("Unity 未找到唯一的游戏表情形态键 " + shape.name);
            int index = matches[0];
            shape.importedName = mesh.GetBlendShapeName(index);
            mesh.GetBlendShapeFrameVertices(index, mesh.GetBlendShapeFrameCount(index) - 1, offsets, normals, null);
            check.shapes.Add(new FaceSurfaceSample { shape = shape.name,
                maximumOutlineMovement = outlineVertices.Select(i => offsets[i].magnitude).DefaultIfEmpty().Max(),
                movingNormals = normals.Count(n => n.sqrMagnitude > 1e-12f) });
            if (!offsets.Any(v => v.sqrMagnitude > 1e-12f))
                throw new InvalidOperationException("Unity 导入的表情没有顶点位移 " + shape.name);
            if (shape.name == "E_close_01")
            {
                descriptor.enableEyeLook = true;
                var eyes = descriptor.customEyeLookSettings;
                eyes.eyelidType = VRCAvatarDescriptor.EyelidType.Blendshapes;
                eyes.eyelidsSkinnedMesh = skin;
                eyes.eyelidsBlendshapes = new[] { index, -1, -1 };
                descriptor.customEyeLookSettings = eyes;
            }
            else if (shape.name == "M_open_01")
            {
                descriptor.lipSync = VRC.SDKBase.VRC_AvatarDescriptor.LipSyncStyle.JawFlapBlendShape;
                descriptor.VisemeSkinnedMesh = skin;
                descriptor.MouthOpenBlendShapeName = mesh.GetBlendShapeName(index);
            }
        }
        File.WriteAllText(dir + "/FaceSurfaceCheck.json", JsonUtility.ToJson(check, true));
        BPFaceMenu.Install(descriptor, skin, manifest.shapes, dir);
    }

    static void IncludeBindPose(SkinnedMeshRenderer skin)
    {
        // FBX clip sampling can omit the extended arms. Preserve the animation bounds
        // and include the rest mesh in the renderer's local culling space.
        var bounds = skin.localBounds;
        var frame = skin.rootBone ? skin.rootBone : skin.transform;
        var toLocal = frame.worldToLocalMatrix * skin.transform.localToWorldMatrix;
        foreach (var vertex in skin.sharedMesh.vertices)
            bounds.Encapsulate(toLocal.MultiplyPoint3x4(vertex));
        skin.localBounds = bounds;
        PrefabUtility.RecordPrefabInstancePropertyModifications(skin);
    }

    internal static void CreateScene(string path)
    {
        var dir = Path.GetDirectoryName(path)?.Replace('\\', '/');
        var importer = AssetImporter.GetAtPath(path) as ModelImporter;
        var texture = AssetDatabase.LoadAssetAtPath<Texture2D>(dir + "/Avatar.png");
        if (!importer || !texture || Path.GetFileName(path) != "Avatar.fbx")
            throw new InvalidOperationException("请选中 Avatar.fbx，并将 Avatar.png 放在同一目录。");

        var daylight = DaylightShader(path);
        if (!daylight) return;
        ConfigureSdkImports(dir);
        importer = (ModelImporter)AssetImporter.GetAtPath(path);
        if ((File.Exists(dir + "/Hair.json") || File.Exists(dir + "/Eyes.json") || File.Exists(dir + "/Outline.json")) &&
            (importer.materialName != ModelImporterMaterialName.BasedOnMaterialName ||
             importer.materialImportMode == ModelImporterMaterialImportMode.None ||
             importer.generateSecondaryUV || importer.swapUVChannels))
        {
            importer.materialName = ModelImporterMaterialName.BasedOnMaterialName;
            importer.materialImportMode = ModelImporterMaterialImportMode.ImportStandard;
            importer.generateSecondaryUV = false;
            importer.swapUVChannels = false;
            importer.SaveAndReimport();
        }
        if (importer.animationType != ModelImporterAnimationType.Human)
        {
            var sourceModel = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            var source = sourceModel.GetComponentsInChildren<Transform>(true);
            var names = source.Select(t => t.name).ToHashSet();
            var fingerRotations = HandBindRotations(sourceModel);
            importer.animationType = ModelImporterAnimationType.Human;
            importer.avatarSetup = ModelImporterAvatarSetup.CreateFromThisModel;
            importer.importNormals = ModelImporterNormals.Import;
            importer.meshCompression = ModelImporterMeshCompression.Off;
            // Let Unity read the skeleton and its T-pose before overriding named mappings.
            importer.SaveAndReimport();
            importer = (ModelImporter)AssetImporter.GetAtPath(path);
            var description = importer.humanDescription;
            var skeleton = description.skeleton;
            for (int i = 0; i < skeleton.Length; i++)
                if (fingerRotations.TryGetValue(skeleton[i].name, out var rotation))
                    skeleton[i].rotation = rotation;
            description.skeleton = skeleton;
            description.human = HumanTrait.BoneName
                .Where(name => names.Contains(name.Replace(" ", "")))
                .Select(name => new HumanBone {
                    humanName = name, boneName = name.Replace(" ", ""),
                    limit = new HumanLimit { useDefaultValues = true }
                }).ToArray();
            importer.humanDescription = description;
            importer.SaveAndReimport();
        }

        BPGameEmotes.ConfigureImports(path, dir);
        var model = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        var animator = model.GetComponent<Animator>();
        if (!animator || !animator.avatar || !animator.avatar.isValid || !animator.isHuman)
            throw new InvalidOperationException("Unity 人形映射未通过。请在 Avatar.fbx 的 Rig → Configure 中检查标红的骨骼，应用 T 姿势并点击 Done，再重新创建试穿场景。");
        var texPath = dir + "/Avatar.png";
        var ti = (TextureImporter)AssetImporter.GetAtPath(texPath);
        ti.sRGBTexture = true;
        ti.maxTextureSize = 4096;
        ti.alphaIsTransparency = true;
        ti.mipmapEnabled = true;
        ti.filterMode = FilterMode.Trilinear;
        ti.anisoLevel = 8;
        ti.textureCompression = TextureImporterCompression.Uncompressed;
        ti.SaveAndReimport();
        if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo()) return;
        var scene = EditorSceneManager.NewScene(NewSceneSetup.DefaultGameObjects, NewSceneMode.Single);
        var obj = (GameObject)PrefabUtility.InstantiatePrefab(model, scene);
        try
        {
            var studio = ReadExport(dir);
            obj.name = "BP Character 1";
            animator = obj.GetComponent<Animator>();
            var skin = PrepareOutline(obj, dir);
            if (!skin || !skin.sharedMesh || skin.bones.Length == 0)
                throw new InvalidOperationException("Unity 导入的角色缺少蒙皮或变形骨骼。");
            foreach (var bone in new[] { HumanBodyBones.Hips, HumanBodyBones.Head, HumanBodyBones.LeftHand,
                    HumanBodyBones.RightHand, HumanBodyBones.LeftFoot, HumanBodyBones.RightFoot })
                if (!animator.GetBoneTransform(bone))
                    throw new InvalidOperationException("Unity 人形映射缺少 " + bone);
            var mat = new Material(daylight) { mainTexture = AssetDatabase.LoadAssetAtPath<Texture2D>(texPath) };
            mat.SetFloat("_BPHeight", AvatarHeight(animator));
            Debug.Log("BP 角色着色 " + mat.shader.name);
            var shadowPath = dir + "/AvatarShadow.png";
            var shadow = AssetImporter.GetAtPath(shadowPath) as TextureImporter;
            if (shadow)
            {
                shadow.maxTextureSize = 4096;
                shadow.sRGBTexture = true;
                shadow.mipmapEnabled = true;
                shadow.streamingMipmaps = true;
                shadow.filterMode = FilterMode.Trilinear;
                shadow.anisoLevel = 8;
                shadow.textureCompression = TextureImporterCompression.CompressedHQ;
                shadow.SaveAndReimport();
                mat.SetTexture("_ShadowTex", AssetDatabase.LoadAssetAtPath<Texture2D>(shadowPath));
                mat.SetFloat("_UseShadowPalette", 1);
                if (File.Exists(dir + "/AccessorySurfaces.json"))
                    mat.SetFloat("_UseCostumeShadowDetail", 1);
            }
            SaveMaterial(mat, dir, "Avatar", "全身_基础图集");
            var surfaces = obj.GetComponentsInChildren<SkinnedMeshRenderer>().Where(s => s == skin || BPGarmentPhysics.IsGarment(s)).ToArray();
            AssignMaterials(surfaces, mat, dir);
            // Enable only on the base atlas after cloning hair, skin and accessory materials.
            if (File.Exists(dir + "/Outline.json"))
            {
                mat.EnableKeyword("BP_FACE_CONTOUR");
                EditorUtility.SetDirty(mat);
                AssetDatabase.SaveAssetIfDirty(mat);
            }
            RestoreStandingSkeleton(skin, obj.transform, false);
            bool denseCoat = BPGarmentPhysics.Install(obj, dir);
            BPGarmentChains.Install(obj, dir);
            if (denseCoat) BPGarmentChains.DampTrim(obj, dir, false);
            var descriptor = obj.AddComponent<VRCAvatarDescriptor>();
            if (!obj.GetComponent<VRC.Core.PipelineManager>()) obj.AddComponent<VRC.Core.PipelineManager>();
            var head = animator.GetBoneTransform(HumanBodyBones.Head);
            ConfigureGaze(descriptor, skin, head, studio != null && studio.fixedGaze);
            // Hand and action checks find the renderer on a fresh FBX instance by mesh identity.
            var importedMesh = skin.sharedMesh;
            BPHandPoseCheck.Run(model, skin, dir + "/HandPoseCheck.json");
            BPFaceNormals.Apply(skin, dir);
            ConfigureFaceShapes(descriptor, skin, dir);
            BPGameEmotes.Install(descriptor, model, importedMesh, path, dir);
            BPMouthPlayback.Install(descriptor, dir);
            IncludeBindPose(skin);
            descriptor.ViewPosition = BindViewpoint(obj.transform, skin, out _);
            if (studio?.AssetName != null) obj.name = "BP-" + studio.AssetName;
            var prefabPath = AssetDatabase.GenerateUniqueAssetPath(dir + "/" + obj.name + ".prefab");
            if (!PrefabUtility.SaveAsPrefabAssetAndConnect(obj, prefabPath, InteractionMode.AutomatedAction))
                throw new IOException("保存角色预制体失败。");
            if (studio != null)
            {
                obj.name = studio.name;
                PrefabUtility.RecordPrefabInstancePropertyModifications(obj);
            }
            else NameTryOnAvatar(obj);
            if (!EditorSceneManager.SaveScene(scene, AssetDatabase.GenerateUniqueAssetPath(ScenePath(dir, studio))))
                throw new IOException("保存试穿场景失败。");
        }
        catch
        {
            // The SDK must only offer a fully generated avatar for Build & Test.
            UnityEngine.Object.DestroyImmediate(obj);
            throw;
        }
        Selection.activeGameObject = obj;
        SceneView.lastActiveSceneView?.FrameSelected();
        Debug.Log(obj.name + " 已就位。请打开 VRChat SDK 控制面板，在 Builder 中选择 Windows 并点击 Build & Test。", obj);
    }
}
