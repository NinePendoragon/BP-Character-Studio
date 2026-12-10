using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using VRC.SDK3.Avatars.Components;

public static class BPAvatarBuilder
{
    [MenuItem("Assets/BP Character Studio/Create PC Avatar")]
    static void Create()
    {
        var path = AssetDatabase.GetAssetPath(Selection.activeObject);
        var dir = Path.GetDirectoryName(path)?.Replace('\\', '/');
        var importer = AssetImporter.GetAtPath(path) as ModelImporter;
        var texture = AssetDatabase.LoadAssetAtPath<Texture2D>(dir + "/Avatar.png");
        if (importer == null || texture == null || Path.GetFileName(path) != "Avatar.fbx")
        {
            EditorUtility.DisplayDialog("BP Character Studio", "请选中导出的 Avatar.fbx，并将 Avatar.png 放在同一目录。", "OK");
            return;
        }
        if (importer.animationType != ModelImporterAnimationType.Human)
        {
            importer.animationType = ModelImporterAnimationType.Human;
            importer.avatarSetup = ModelImporterAvatarSetup.CreateFromThisModel;
            importer.importNormals = ModelImporterNormals.Import;
            importer.meshCompression = ModelImporterMeshCompression.Off;
            var transforms = AssetDatabase.LoadAssetAtPath<GameObject>(path)
                .GetComponentsInChildren<Transform>(true).Select(t => t.name).ToHashSet();
            var description = importer.humanDescription;
            description.human = HumanTrait.BoneName
                .Where(name => transforms.Contains(name.Replace(" ", "")))
                .Select(name => new HumanBone {
                    humanName = name, boneName = name.Replace(" ", ""),
                    limit = new HumanLimit { useDefaultValues = true }
                }).ToArray();
            importer.humanDescription = description;
            importer.SaveAndReimport();
        }
        var model = AssetDatabase.LoadAssetAtPath<GameObject>(path);
        var obj = (GameObject)PrefabUtility.InstantiatePrefab(model);
        try
        {
            var animator = obj.GetComponent<Animator>();
            if (!animator || !animator.avatar || !animator.avatar.isValid || !animator.isHuman)
            {
                EditorUtility.DisplayDialog("BP Character Studio", "请在 FBX 的 Rig → Configure 中核对人形骨骼并应用，再次运行此命令。", "OK");
                return;
            }
            var shader = Shader.Find("BP Character Studio/PC Toon");
            if (!shader) throw new System.InvalidOperationException("Missing BP PC Toon shader.");
            var texPath = AssetDatabase.GetAssetPath(texture);
            var ti = (TextureImporter)AssetImporter.GetAtPath(texPath);
            ti.sRGBTexture = true;
            ti.maxTextureSize = 4096;
            ti.alphaIsTransparency = true;
            ti.mipmapEnabled = true;
            ti.textureCompression = TextureImporterCompression.Uncompressed;
            ti.SaveAndReimport();
            var mat = new Material(shader);
            mat.mainTexture = AssetDatabase.LoadAssetAtPath<Texture2D>(texPath);
            AssetDatabase.CreateAsset(mat, AssetDatabase.GenerateUniqueAssetPath(dir + "/Avatar.mat"));
            foreach (var skin in obj.GetComponentsInChildren<SkinnedMeshRenderer>())
                skin.sharedMaterial = mat;
            var descriptor = obj.AddComponent<VRCAvatarDescriptor>();
            var left = animator.GetBoneTransform(HumanBodyBones.LeftEye);
            var right = animator.GetBoneTransform(HumanBodyBones.RightEye);
            var head = animator.GetBoneTransform(HumanBodyBones.Head);
            descriptor.ViewPosition = obj.transform.InverseTransformPoint(left && right ?
                (left.position + right.position) / 2 : head.position + obj.transform.up * 0.08f);
            var prefab = PrefabUtility.SaveAsPrefabAsset(obj, AssetDatabase.GenerateUniqueAssetPath(dir + "/BP Avatar.prefab"));
            Selection.activeObject = prefab;
            EditorGUIUtility.PingObject(prefab);
        }
        finally { Object.DestroyImmediate(obj); }
    }
}
