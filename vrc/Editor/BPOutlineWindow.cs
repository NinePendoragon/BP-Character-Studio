using System.Linq;
using UnityEditor;
using UnityEngine;
using VRC.SDK3.Avatars.Components;

public sealed class BPOutlineWindow : EditorWindow
{
    const string Scale = "_BodyOutlineScale";

    [MenuItem("Tools/BP Character Studio/着色/身体与服装描边")]
    static void Open() => GetWindow<BPOutlineWindow>("身体与服装描边");

    void OnSelectionChange() => Repaint();
    void OnEnable() => Undo.undoRedoPerformed += Repaint;
    void OnDisable() => Undo.undoRedoPerformed -= Repaint;

    internal static string Group(Material mat)
    {
        if (!mat || !mat.HasProperty(Scale) || !mat.IsKeywordEnabled("BP_SURFACE_INK")) return "";
        var tag = mat.GetTag("BPOutlineGroup", false);
        if (tag.Length > 0) return tag;
        // Older daylight packages have no group tags. Only include known surfaces.
        if (mat.HasProperty("_BPBodySkin") && mat.GetFloat("_BPBodySkin") > .5f) return "skin";
        if ((mat.HasProperty("_BPClothContour") && mat.GetFloat("_BPClothContour") > .5f) ||
            (mat.HasProperty("_BPLaceSkirt") && mat.GetFloat("_BPLaceSkirt") > .5f)) return "cloth";
        return "";
    }

    internal static void Apply(Material[] materials, float value)
    {
        if (materials.Length == 0) return;
        Undo.RecordObjects(materials, "调整描边粗细");
        foreach (var mat in materials)
        {
            mat.SetFloat(Scale, Mathf.Clamp(value, 0, 2));
            EditorUtility.SetDirty(mat);
        }
        SceneView.RepaintAll();
    }

    static void Slider(string label, Material[] materials)
    {
        using (new EditorGUI.DisabledScope(materials.Length == 0))
        {
            float value = materials.Length == 0 ? 1 : materials[0].GetFloat(Scale);
            EditorGUI.showMixedValue = materials.Any(m => !Mathf.Approximately(m.GetFloat(Scale), value));
            EditorGUI.BeginChangeCheck();
            value = EditorGUILayout.Slider(label, value, 0, 2);
            EditorGUI.showMixedValue = false;
            if (EditorGUI.EndChangeCheck()) Apply(materials, value);
        }
    }

    void OnGUI()
    {
        var selected = Selection.activeGameObject;
        var avatar = selected ? selected.GetComponentInParent<VRCAvatarDescriptor>(true) : null;
        if (!avatar)
        {
            EditorGUILayout.HelpBox("请在层级中选择导出的 BP 角色或其子物体。", MessageType.Info);
            return;
        }
        var groups = avatar.GetComponentsInChildren<SkinnedMeshRenderer>(true)
            .SelectMany(r => r.sharedMaterials).Distinct().ToLookup(Group);
        var skin = groups["skin"].ToArray();
        var cloth = groups["cloth"].ToArray();
        EditorGUILayout.LabelField(avatar.name, EditorStyles.boldLabel);
        if (skin.Length + cloth.Length == 0)
        {
            EditorGUILayout.HelpBox("未找到可调材质。请开启描边导出，并使用 lilToon 捏脸日光。", MessageType.Warning);
            return;
        }
        Slider("身体描边粗细", skin);
        Slider("服装描边粗细", cloth);
        if (GUILayout.Button("恢复默认粗细")) Apply(skin.Concat(cloth).ToArray(), 1);
        EditorGUILayout.HelpBox("0 关闭，1 默认，2 双倍。使用相同材质的角色会一起变化，可撤销。", MessageType.Info);
    }
}
