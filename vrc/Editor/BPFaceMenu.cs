using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.SceneManagement;
using UnityEngine;
using VRC.SDK3.Avatars.Components;
using VRC.SDK3.Avatars.ScriptableObjects;
using Control = VRC.SDK3.Avatars.ScriptableObjects.VRCExpressionsMenu.Control;
using Tracking = VRC.SDKBase.VRC_AnimatorTrackingControl.TrackingType;
using Shape = BPAvatarBuilder.BakedFaceShape;

internal static class BPFaceMenu
{
    [Serializable] class Check { public string group, state; public float weight; }
    [Serializable] class Report { public List<Check> samples = new List<Check>(); }

    internal static VRCExpressionsMenu Menu(string dir, string name, VRCExpressionsMenu parent = null)
    {
        var menu = ScriptableObject.CreateInstance<VRCExpressionsMenu>();
        menu.controls = new List<Control>();
        AssetDatabase.CreateAsset(menu, AssetDatabase.GenerateUniqueAssetPath(dir + "/" + name + ".asset"));
        if (parent != null)
        {
            parent.controls.Add(new Control { name = name, type = Control.ControlType.SubMenu, subMenu = menu });
            EditorUtility.SetDirty(parent);
        }
        return menu;
    }

    internal static void Toggle(VRCExpressionsMenu menu, string label, string parameter, int value)
    {
        menu.controls.Add(new Control { name = label, type = Control.ControlType.Toggle,
            parameter = new Control.Parameter { name = parameter }, value = value });
        EditorUtility.SetDirty(menu);
    }

    internal static void Options(VRCExpressionsMenu parent, string dir, string parameter,
        IEnumerable<KeyValuePair<string, int>> items)
    {
        var options = items.ToArray();
        if (parent.controls.Count + options.Length <= 8)
        {
            foreach (var option in options) Toggle(parent, option.Key, parameter, option.Value);
            return;
        }
        int capacity = 8;
        int slots = 8 - parent.controls.Count;
        while ((options.Length + capacity - 1) / capacity > slots) capacity *= 8;
        for (int first = 0; first < options.Length; first += capacity)
        {
            int count = Math.Min(capacity, options.Length - first);
            string range = options[first].Key + " – " + options[first + count - 1].Key;
            Options(Menu(dir, range, parent), dir, parameter, options.Skip(first).Take(count));
        }
    }

    static void AddBodyMenus(VRCExpressionsMenu menu, string dir)
    {
        var standing = Menu(dir, "站姿动作", menu);
        var seated = Menu(dir, "坐姿动作", menu);
        var names = new[] { "挥手", "拍掌", "指向", "欢呼", "跳舞", "后空翻", "沮丧", "倒下",
            "举手", "拍掌", "指向", "笑", "敲鼓", "挥拳", "不赞同", "难以置信" };
        for (int i = 0; i < names.Length; i++)
            Toggle(i < 8 ? standing : seated, names[i], "VRCEmote", i + 1);
    }

    static void SetShape(AnimationClip clip, string path, string shape, float weight)
    {
        var binding = EditorCurveBinding.FloatCurve(path, typeof(SkinnedMeshRenderer), "blendShape." + shape);
        AnimationUtility.SetEditorCurve(clip, binding, AnimationCurve.Constant(0, 1f / 30, weight));
    }

    static void AddGroup(AnimatorController fx, GameObject avatar, SkinnedMeshRenderer skin,
        string group, string parameter, Shape[] options, Shape automatic, VRCExpressionsMenu menu, string dir, Report report, BPCommandLibrary library)
    {
        fx.AddParameter(parameter, AnimatorControllerParameterType.Int);
        fx.AddLayer(parameter);
        var layers = fx.layers;
        var layer = layers[layers.Length - 1];
        layer.defaultWeight = 1;
        layers[layers.Length - 1] = layer;
        fx.layers = layers;
        var machine = layer.stateMachine;
        string path = AnimationUtility.CalculateTransformPath(skin.transform, avatar.transform);
        Options(menu, dir, parameter, options.Select((s, i) =>
            new KeyValuePair<string,int>(s.title, i+1)));
        for (int value = 0; value <= options.Length; value++)
        {
            bool neutral = value == 0;
            string label = neutral ? "Neutral" : options[value - 1].name;
            var clip = new AnimationClip { name = parameter + "-" + label };
            for (int i = 0; i < options.Length; i++)
                if (!neutral || options[i] != automatic) SetShape(clip, path, options[i].importedName, i + 1 == value ? 100 : 0);

            AssetDatabase.AddObjectToAsset(clip, fx);
            var state = machine.AddState(label);
            state.writeDefaultValues = false;
            state.motion = clip;
            if (neutral) machine.defaultState = state;

            if (group == "eye" || group == "mouth")
            {
                var tracking = state.AddStateMachineBehaviour<VRCAnimatorTrackingControl>();
                var mode = neutral ? Tracking.Tracking : Tracking.Animation;
                if (group == "eye") tracking.trackingEyes = mode;
                else tracking.trackingMouth = mode;
            }
            var transition = machine.AddAnyStateTransition(state);
            transition.hasExitTime = false;
            transition.duration = 0;
            transition.canTransitionToSelf = false;
            transition.AddCondition(AnimatorConditionMode.Equals, value, parameter);
            if (library != null) transition.AddCondition(AnimatorConditionMode.Equals, 0, BPCommandLibrary.Phase);

            // Check the imported renderer path and the actual FBX channel names.
            foreach (var option in options)
                skin.SetBlendShapeWeight(skin.sharedMesh.GetBlendShapeIndex(option.importedName), 33);
            clip.SampleAnimation(avatar, 0);
            for (int i = 0; i < options.Length; i++)
            {
                float weight = skin.GetBlendShapeWeight(skin.sharedMesh.GetBlendShapeIndex(options[i].importedName));
                if ((options[i] != automatic || !neutral) && !Mathf.Approximately(weight, i + 1 == value ? 100 : 0))
                    throw new InvalidDataException("表情路径未驱动形态键 " + options[i].name);
            }
            float active = neutral ? 0 : skin.GetBlendShapeWeight(skin.sharedMesh.GetBlendShapeIndex(options[value - 1].importedName));
            report.samples.Add(new Check { group = group, state = label, weight = active });
        }
        library?.FaceStates(fx, machine, path, group, options);
    }

    internal static void Install(VRCAvatarDescriptor descriptor, SkinnedMeshRenderer skin, Shape[] shapes, string dir)
    {
        var library = BPCommandLibrary.Load(dir);
        foreach (var shape in shapes)
        {
            if (shape.name == "M_open_01") shape.title = "张嘴";
            if (shape.name == "E_close_01") shape.title = "闭眼";
        }
        var groups = shapes.Where(s => !string.IsNullOrEmpty(s.title)).GroupBy(s => s.group).ToArray();
        if (groups.Length == 0) return;
        var root = Menu(dir, "角色菜单");
        var eyes = Menu(dir, "眼睛", root);
        var mouth = Menu(dir, "嘴巴", root);
        bool sdkMenu = library == null && !File.Exists(dir + "/StudioExport.json");
        if (sdkMenu) AddBodyMenus(root, dir);
        library?.AddMenus(root, dir);
        var parameters = ScriptableObject.CreateInstance<VRCExpressionParameters>();
        var fields = new List<VRCExpressionParameters.Parameter>();
        void AddParameter(string name) => fields.Add(new VRCExpressionParameters.Parameter {
            name = name, valueType = VRCExpressionParameters.ValueType.Int, defaultValue = 0, saved = false, networkSynced = true });
        if (library != null || sdkMenu) AddParameter(sdkMenu ? "VRCEmote" : BPCommandLibrary.Selection);
        BPStances.AddMenus(library, root, dir, fields);
        var fx = AnimatorController.CreateAnimatorControllerAtPath(AssetDatabase.GenerateUniqueAssetPath(dir + "/BP Face FX.controller"));
        if (library != null)
        {
            foreach (var parameter in new[] {BPCommandLibrary.Phase, BPCommandLibrary.Bank})
            {
                fx.AddParameter(parameter, AnimatorControllerParameterType.Int);
                fields.Add(new VRCExpressionParameters.Parameter {name=parameter,
                    valueType=VRCExpressionParameters.ValueType.Int, saved=false, networkSynced=false});
            }
        }
        var report = new Report();
        var preview = EditorSceneManager.NewPreviewScene();
        try
        {
            var source = PrefabUtility.GetCorrespondingObjectFromOriginalSource(descriptor.gameObject);
            var probe = (GameObject)PrefabUtility.InstantiatePrefab(source, preview);
            var rendererPath = AnimationUtility.CalculateTransformPath(skin.transform, descriptor.transform);
            var probeSkin = probe.transform.Find(rendererPath).GetComponent<SkinnedMeshRenderer>();
            var brows = Menu(dir, "眉形", eyes);
            foreach (var group in groups)
            {
                var page = group.Key == "eye" ? eyes : group.Key == "brow" ? brows : mouth;
                var parameter = "BPFace_" + group.Key;
                AddParameter(parameter);
                var automatic = shapes.SingleOrDefault(s => s.group == group.Key && (s.name == "M_open_01" || s.name == "E_close_01"));
                AddGroup(fx, probe, probeSkin, group.Key, parameter, group.ToArray(), automatic,
                    page, dir, report, library);
            }
        }
        finally
        {
            EditorSceneManager.ClosePreviewScene(preview);
        }
        parameters.parameters = fields.ToArray();
        AssetDatabase.CreateAsset(parameters, AssetDatabase.GenerateUniqueAssetPath(dir + "/BP Face Parameters.asset"));
        descriptor.customExpressions = true;
        descriptor.expressionsMenu = root;
        descriptor.expressionParameters = parameters;
        BPGameEmotes.SetPlayableLayer(descriptor, VRCAvatarDescriptor.AnimLayerType.FX, fx);
        EditorUtility.SetDirty(fx);
        AssetDatabase.SaveAssets();
        File.WriteAllText(dir + "/FaceMenuCheck.json", JsonUtility.ToJson(report, true));
    }
}
