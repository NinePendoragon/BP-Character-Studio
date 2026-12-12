using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;
using VRC.SDK3.Avatars.Components;
using LayerType = VRC.SDK3.Avatars.Components.VRCAvatarDescriptor.AnimLayerType;
using Tracking = VRC.SDKBase.VRC_AnimatorTrackingControl.TrackingType;

internal static class BPMouthPlayback
{
    [Serializable] class Curve { public string shape; public float[] keys; }
    [Serializable] class Lane { public Curve[] curves; }
    [Serializable] class Take { public string name; public int bank; public float seconds; public bool loop; public Lane[] lanes; }
    [Serializable] class Recipe { public string modelDigest; public Take idle; public Take[] takes; }
    const float Crossfade = 2f / 60f;

    static AnimationCurve Linear(Curve source)
    {
        var data = source.keys;
        var keys = new Keyframe[data.Length/2];
        for (int i = 0; i < keys.Length; i++) keys[i] = new Keyframe(data[2*i],data[2*i+1]);
        var curve = new AnimationCurve(keys);
        for (int k = 0; k < keys.Length; k++)
        {
            AnimationUtility.SetKeyLeftTangentMode(curve,k,AnimationUtility.TangentMode.Linear);
            AnimationUtility.SetKeyRightTangentMode(curve,k,AnimationUtility.TangentMode.Linear);
        }
        return curve;
    }

    static Motion Build(AnimatorController fx, string path, Dictionary<string,string> shapes, Take take)
    {
        var tree = new BlendTree {name = take.name, blendType = BlendTreeType.Simple1D,
            blendParameter = "Voice", useAutomaticThresholds = false};
        AssetDatabase.AddObjectToAsset(tree,fx);
        var bindings = shapes.Values.Select(name => EditorCurveBinding.FloatCurve(path,
            typeof(SkinnedMeshRenderer), "blendShape." + name)).ToArray();
        for (int i = 0; i < take.lanes.Length; i++)
        {
            var rows = take.lanes[i].curves.ToDictionary(c => c.shape);
            if (rows.Keys.Any(name => !shapes.ContainsKey(name)))
                throw new InvalidDataException("游戏嘴形在当前模型上缺失：" + take.name);
            var curves = shapes.Keys.Select(name => rows.TryGetValue(name,out var row)
                ? Linear(row) : AnimationCurve.Constant(0,take.seconds,0)).ToArray();
            var clip = new AnimationClip {name = take.name + " Mouth " + i, frameRate = 60};
            AnimationUtility.SetEditorCurves(clip,bindings,curves);
            var settings = AnimationUtility.GetAnimationClipSettings(clip);
            settings.loopTime = take.loop;
            AnimationUtility.SetAnimationClipSettings(clip,settings);
            AssetDatabase.AddObjectToAsset(clip,fx);
            tree.AddChild(clip,i * .5f);
        }
        EditorUtility.SetDirty(tree);
        return tree;
    }

    static void AddVoiceOnlyPhases(AnimatorController actions, Dictionary<string,int> banks)
    {
        var found = new HashSet<string>();
        foreach (var child in actions.layers[0].stateMachine.stateMachines)
        foreach (var entry in child.stateMachine.states)
        {
            var state = entry.state;
            if (state.name == "还原")
            {
                BPCommandLibrary.SetValue(state,BPCommandLibrary.Bank,0);
                continue;
            }
            if (!state.motion || !banks.TryGetValue(state.motion.name,out int bank)) continue;
            var driver = state.behaviours.OfType<VRCAvatarParameterDriver>()
                .Single(d => d.parameters.Any(p => p.name == BPCommandLibrary.Bank));
            int index = driver.parameters.FindIndex(p => p.name == BPCommandLibrary.Bank);
            var setting = driver.parameters[index];
            setting.value = bank;
            driver.parameters[index] = setting;
            EditorUtility.SetDirty(driver);
            found.Add(state.motion.name);
        }
        if (!found.SetEquals(banks.Keys)) throw new InvalidDataException("语音片段与当前 Action 控制器不匹配。");
        EditorUtility.SetDirty(actions);
    }

    internal static bool Install(VRCAvatarDescriptor descriptor, string dir)
    {
        string file = Path.Combine(BPCommandLibrary.Source(dir), "MouthPlayback.json");
        if (!File.Exists(file)) return false;
        var recipe = JsonUtility.FromJson<Recipe>(File.ReadAllText(file));
        if (recipe.modelDigest != File.ReadAllText(dir + "/SourceDigest.txt").Trim()) return false;
        var library = BPCommandLibrary.Load(dir);
        if (library != null)
        {
            var names = library.clips.Select(t => t.name).ToHashSet();
            recipe.takes = recipe.takes.Where(t => names.Contains(t.name)).ToArray();
        }
        var layer = descriptor.baseAnimationLayers.Single(l => l.type == LayerType.FX);
        var original = layer.animatorController as AnimatorController;
        if (!original) return false;
        AnimatorStateMachine Mouth(AnimatorController c) => c.layers.Single(l => l.name == "BPFace_mouth").stateMachine;
        if (Mouth(original).defaultState.motion?.name == recipe.idle.name) return false;
        var body = descriptor.baseAnimationLayers.Single(l => l.type == LayerType.Action).animatorController as AnimatorController;
        if (!body && recipe.takes.Length == 0)
            body = AssetDatabase.LoadAssetAtPath<AnimatorController>(BPGameEmotes.SdkAction);
        if (!body) throw new InvalidDataException("缺少角色的 Action 控制器。");

        var skin = descriptor.VisemeSkinnedMesh;
        var mesh = skin.sharedMesh;
        var shapes = Enumerable.Range(0, mesh.blendShapeCount).Select(mesh.GetBlendShapeName)
            .Where(n => n.Split('.').Last().StartsWith("M_", StringComparison.Ordinal))
            .ToDictionary(n => n.Split('.').Last(), n => n);
        string path = AnimationUtility.CalculateTransformPath(skin.transform, descriptor.transform);
        string dest = AssetDatabase.GenerateUniqueAssetPath(dir + "/BP Mouth FX.controller");
        if (!AssetDatabase.CopyAsset(AssetDatabase.GetAssetPath(original), dest)) throw new IOException("无法复制表情控制器");
        string actionDest = AssetDatabase.GenerateUniqueAssetPath(dir + "/BP Mouth Action.controller");
        bool copiedAction = false;
        try
        {
            if (!(copiedAction = AssetDatabase.CopyAsset(AssetDatabase.GetAssetPath(body),actionDest)))
                throw new IOException("无法复制动作控制器");
            var actions = AssetDatabase.LoadAssetAtPath<AnimatorController>(actionDest);
            // The SDK Action states also restore jaw tracking on exit. Give the
            // mouth layer sole ownership throughout entry, interruption and exit.
            foreach (var control in AssetDatabase.LoadAllAssetsAtPath(actionDest).OfType<VRCAnimatorTrackingControl>())
            {
                control.trackingMouth = Tracking.NoChange;
                EditorUtility.SetDirty(control);
            }
            var banks = recipe.takes.Where(t => t.bank > 1).ToDictionary(t => t.name,t => t.bank);
            if (banks.Count > 0) AddVoiceOnlyPhases(actions, banks);
            var fx = AssetDatabase.LoadAssetAtPath<AnimatorController>(dest);
            fx.name = Path.GetFileNameWithoutExtension(dest);
            if (!fx.parameters.Any(p => p.name == "Voice")) fx.AddParameter("Voice", AnimatorControllerParameterType.Float);
            var machine = Mouth(fx);
            var states = machine.states.ToDictionary(s => s.state.name, s => s.state);
            machine.defaultState.motion = Build(fx,path,shapes,recipe.idle);
            foreach (var tr in machine.anyStateTransitions)
                if (banks.Count > 0 && tr.conditions.Any(c => c.parameter == BPCommandLibrary.Phase && c.threshold == 0))
                    tr.AddCondition(AnimatorConditionMode.Less,2,BPCommandLibrary.Bank);
            for (int i = 0; i < recipe.takes.Length; i++)
            {
                var take = recipe.takes[i];
                if (i % 12 == 0)
                    EditorUtility.DisplayProgressBar("角色 1 嘴部修复", $"正在更新嘴形 {i + 1} / {recipe.takes.Length}", (float)i / recipe.takes.Length);
                AnimatorState state;
                if (take.bank > 1)
                {
                    state = machine.AddState("mouth-" + take.name);
                    state.writeDefaultValues = false;
                    state.AddStateMachineBehaviour<VRCAnimatorTrackingControl>().trackingMouth = Tracking.Animation;
                    var tr = machine.AddAnyStateTransition(state);
                    tr.hasExitTime = false;
                    tr.canTransitionToSelf = false;
                    tr.AddCondition(AnimatorConditionMode.Equals,0,BPCommandLibrary.Phase);
                    tr.AddCondition(AnimatorConditionMode.Equals,take.bank,BPCommandLibrary.Bank);
                }
                else state = states["mouth-" + take.name];
                state.motion = Build(fx,path,shapes,take);
                EditorUtility.SetDirty(state);
            }
            foreach (var state in states.Values)
            {
                var control = state.behaviours.OfType<VRCAnimatorTrackingControl>().Single();
                control.trackingMouth = Tracking.Animation;
                EditorUtility.SetDirty(control);
                EditorUtility.SetDirty(state);
            }
            foreach (var transition in machine.anyStateTransitions)
            {
                transition.hasFixedDuration = true;
                transition.duration = Crossfade;
                EditorUtility.SetDirty(transition);
            }
            EditorUtility.SetDirty(fx);
            AssetDatabase.SaveAssets();
            var neutralTree = machine.defaultState.motion as BlendTree;
            var silent = (AnimationClip)neutralTree.children[0].motion;
            foreach (var row in recipe.idle.lanes[0].curves)
            {
                var binding = EditorCurveBinding.FloatCurve(path, typeof(SkinnedMeshRenderer), "blendShape." + shapes[row.shape]);
                var curve = AnimationUtility.GetEditorCurve(silent, binding);
                if (curve == null || !Mathf.Approximately(curve.Evaluate(.5f), row.keys[1]))
                    throw new InvalidDataException("待机嘴形回读失败：" + row.shape);
            }
            var silence = recipe.idle.lanes[0].curves.ToDictionary(c => c.shape,c => c.keys[1]);
            foreach (var pair in shapes)
                skin.SetBlendShapeWeight(mesh.GetBlendShapeIndex(pair.Value),silence.TryGetValue(pair.Key,out var w) ? w : 0f);
            PrefabUtility.RecordPrefabInstancePropertyModifications(skin);
            EditorUtility.SetDirty(skin);
            BPGameEmotes.SetPlayableLayer(descriptor, LayerType.Action, actions);
            BPGameEmotes.SetPlayableLayer(descriptor, LayerType.FX, fx);
            PrefabUtility.RecordPrefabInstancePropertyModifications(descriptor);
            EditorUtility.SetDirty(descriptor);
            return true;
        }
        catch
        {
            if (copiedAction) AssetDatabase.DeleteAsset(actionDest);
            AssetDatabase.DeleteAsset(dest);
            throw;
        }
        finally { EditorUtility.ClearProgressBar(); }
    }
}
