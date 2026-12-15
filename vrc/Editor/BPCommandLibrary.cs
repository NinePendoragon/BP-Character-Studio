using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;
using VRC.SDK3.Avatars.Components;
using VRC.SDK3.Avatars.ScriptableObjects;
using Driver = VRC.SDKBase.VRC_AvatarParameterDriver;
using Tracking = VRC.SDKBase.VRC_AnimatorTrackingControl.TrackingType;

// The manifest comes from the playable SM_Emo machines and the character's FAI table.
[Serializable]
internal sealed class BPCommandLibrary
{
    internal const string Selection = "BPCommand";
    internal const string Phase = "BPFacialPhase";
    internal const string Bank = "BPFacialBank";
    [Serializable] public class Command { public int id; public string group, section, label, source, start, main, end; public bool loop, ground; }
    [Serializable] public class Weight { public string shape; public float value; }
    [Serializable] public class Facial { public string kind, face; public float start, end; public Weight[] weights; }
    [Serializable] public class Take { public string name; public float seconds; public Facial[] events; }
    public Command[] commands;
    public Take[] clips;
    public string modelDigest;

    internal static string Source(string dir) => File.Exists(dir + "/StudioExport.json")
        ? dir + "/Editor" : Path.GetDirectoryName(dir).Replace('\\','/') + "/Editor";
    internal static bool IsChair(Command c) => c.group == "坐姿" &&
        c.source?.EndsWith("_sit", StringComparison.OrdinalIgnoreCase) == true &&
        c.main?.EndsWith("_sit", StringComparison.OrdinalIgnoreCase) == true;

    internal static BPCommandLibrary Load(string dir, bool includeChairs = false)
    {
        string file = Source(dir) + "/Commands.json";
        if (!File.Exists(file)) return null;
        var library = JsonUtility.FromJson<BPCommandLibrary>(File.ReadAllText(file));
        if (library.commands.Any(c => c.id <= 0 || c.id > 255) ||
            library.commands.Select(c => c.id).Distinct().Count() != library.commands.Length ||
            library.modelDigest != File.ReadAllText(dir + "/SourceDigest.txt").Trim())
            throw new InvalidDataException("动作指令清单与当前角色不匹配。");
        if (!includeChairs && library.commands.Any(IsChair))
        {
            library.commands = library.commands.Where(c => !IsChair(c)).ToArray();
            var used = library.commands.SelectMany(c => new[] { c.start, c.main, c.end }).ToHashSet();
            library.clips = library.clips.Where(t => used.Contains(t.name)).ToArray();
        }
        return library;
    }

    internal void AddMenus(VRCExpressionsMenu root, string dir)
    {
        void Options(VRCExpressionsMenu parent, string title, IEnumerable<Command> items) =>
            BPFaceMenu.Options(BPFaceMenu.Menu(dir, title, parent), dir, Selection,
                items.Select(c => new KeyValuePair<string,int>(c.label, c.id)));

        // Stable game command IDs keep the same headings on both body types.
        // Reserve the eighth slot for future or locally added commands.
        var standing = commands.Where(c => c.group == "站姿").ToDictionary(c => c.id);
        if (standing.Count > 0)
        {
            var stand = BPFaceMenu.Menu(dir, "站姿", root);
            void Section(string title, params int[] ids)
            {
                var rows = ids.Where(standing.ContainsKey).Select(id => standing[id]).ToArray();
                if (rows.Length == 0) return;
                Options(stand, title, rows);
                foreach (var row in rows) standing.Remove(row.id);
            }
            Section("日常", 65, 61, 63, 67, 68, 70, 72, 151);
            Section("情绪", 1, 3, 5, 7, 9, 11, 13, 15, 17, 19, 21, 23, 24, 75, 128, 173);
            Section("问候与回应", 26, 28, 30, 32, 38, 40, 43, 45, 47, 49, 51, 53, 77, 79, 125, 127, 147, 148, 171, 184);
            Section("手势与互动", 34, 36, 95, 96, 97, 98, 99, 100, 101, 111, 116, 117, 135, 169, 170, 175, 178, 179, 180, 181);
            Section("造型", 81, 83, 84, 103, 104, 109, 110, 112, 113, 154, 172, 177);
            Section("表演", 59, 60, 102, 114, 115, 121, 123, 129, 131, 133, 134, 137, 140, 142, 144, 156, 159, 161, 165, 166, 183);
            Section("创角姿势", 87, 88, 89, 90, 91, 92, 93, 94);
            if (standing.Count > 0) Options(stand, "其他", standing.Values);
        }

        foreach (var category in new[] {"坐姿", "跳舞"})
        {
            var items = commands.Where(c => c.group == category).ToArray();
            if (items.Length > 0) Options(root, category, items);
        }
        var extras = commands.Where(c => c.group == "未实装").ToArray();
        if (extras.Length == 0) return;
        var menu = BPFaceMenu.Menu(dir, "未实装", root);
        foreach (var section in extras.GroupBy(c => c.section))
            Options(menu, section.Key, section);
    }

    internal void FaceStates(AnimatorController fx, AnimatorStateMachine machine, string path,
        string group, BPAvatarBuilder.BakedFaceShape[] shapes)
    {
        for (int i = 0; i < clips.Length; i++)
        {
            var take = clips[i];
            if (take.events.Length == 0) continue;
            var clip = new AnimationClip { name = group + "-" + take.name, frameRate = 60 };
            var times = take.events.SelectMany(e => new[] {e.start, e.end})
                .Select(t => Mathf.Clamp(t, 0, take.seconds)).Concat(new[] {0f,take.seconds}).Distinct().OrderBy(t => t).ToArray();
            var bindings = new EditorCurveBinding[shapes.Length];
            var curves = new AnimationCurve[shapes.Length];
            for (int lane = 0; lane < shapes.Length; lane++)
            {
                var shape = shapes[lane];
                var keys = new List<Keyframe>();
                foreach (float t in times)
                {
                    float sample = t == take.seconds ? Mathf.Max(0, t - 0.00001f) : t;
                    var current = take.events.LastOrDefault(e => sample >= e.start && sample < e.end);
                    float w = current?.weights.FirstOrDefault(k => k.shape == shape.name)?.value ?? 0f;
                    if (keys.Count == 0 || keys[keys.Count-1].value != w || t == take.seconds)
                        keys.Add(new Keyframe(t, w, float.PositiveInfinity, float.PositiveInfinity));
                }
                bindings[lane] = EditorCurveBinding.FloatCurve(path, typeof(SkinnedMeshRenderer), "blendShape." + shape.importedName);
                curves[lane] = new AnimationCurve(keys.ToArray());
            }
            AnimationUtility.SetEditorCurves(clip, bindings, curves);
            var settings = AnimationUtility.GetAnimationClipSettings(clip);
            settings.loopTime = commands.Any(c => c.main == take.name && c.loop);
            AnimationUtility.SetAnimationClipSettings(clip, settings);
            AssetDatabase.AddObjectToAsset(clip, fx);
            var state = machine.AddState(clip.name);
            state.motion = clip;
            state.writeDefaultValues = false;
            if (group == "eye" || group == "mouth")
            {
                var control = state.AddStateMachineBehaviour<VRCAnimatorTrackingControl>();
                if (group == "eye") control.trackingEyes = Tracking.Animation;
                else control.trackingMouth = Tracking.Animation;
            }
            var tr = machine.AddAnyStateTransition(state);
            tr.hasExitTime = false;
            tr.duration = 0;
            tr.canTransitionToSelf = false;
            tr.AddCondition(AnimatorConditionMode.Equals, i % 250 + 1, Phase);
            tr.AddCondition(AnimatorConditionMode.Equals, i / 250, Bank);
        }
    }

    Dictionary<string, AnimationClip> ImportClips(GameObject model, string dir)
    {
        string folder = dir + "/CommandMotions";
        Directory.CreateDirectory(folder);
        var sources = Directory.GetFiles(Source(dir), "Motion*.bytes").OrderBy(f => f).ToArray();
        var paths = new List<string>();
        foreach (string source in sources)
        {
            string path = folder + "/" + Path.GetFileNameWithoutExtension(source) + ".fbx";
            if (!File.Exists(path) || BPAvatarBuilder.FileDigest(path) != BPAvatarBuilder.FileDigest(source))
                File.Copy(source, path, true);
            paths.Add(path);
        }
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var loop = commands.Where(c => c.loop).Select(c => c.main).ToHashSet();
        var expected = new HashSet<string>(clips.Select(c => c.name));
        var result = new Dictionary<string, AnimationClip>();
        var avatar = model.GetComponent<Animator>().avatar;
        AnimationClip[] Imported(string path) => AssetDatabase.LoadAllAssetsAtPath(path)
            .OfType<AnimationClip>().Where(clip => expected.Contains(clip.name)).ToArray();

        for (int i = 0; i < paths.Count; i++)
        {
            string path = paths[i];
            EditorUtility.DisplayProgressBar("角色 1 PC 试穿", $"正在核对动作 {i+1}/{paths.Count} · {Path.GetFileName(path)}",
                (i + 1f) / paths.Count);
            var importer = (ModelImporter)AssetImporter.GetAtPath(path);
            if (!importer.preserveHierarchy || !importer.importAnimation ||
                importer.animationType != ModelImporterAnimationType.Human ||
                importer.avatarSetup != ModelImporterAvatarSetup.CopyFromOther || importer.sourceAvatar != avatar ||
                importer.animationCompression != ModelImporterAnimationCompression.KeyframeReduction)
            {
                importer.preserveHierarchy = true;
                importer.importAnimation = true;
                importer.animationType = ModelImporterAnimationType.Human;
                importer.avatarSetup = ModelImporterAvatarSetup.CopyFromOther;
                importer.sourceAvatar = avatar;
                importer.animationCompression = ModelImporterAnimationCompression.KeyframeReduction;
                importer.SaveAndReimport();
                importer = (ModelImporter)AssetImporter.GetAtPath(path);
            }
            var motionModel = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (!motionModel || !motionModel.transform.Find("BP Skeleton/Root_J"))
                throw new InvalidDataException($"动作骨架层级错误：{path} 缺少 BP Skeleton/Root_J。");

            var imported = Imported(path);
            if (imported.Length == 0)
                throw new InvalidDataException($"{path} 中没有找到清单内的 AnimationClip。");
            var explicitTakes = importer.clipAnimations;
            var names = imported.Select(c => c.name).ToHashSet();
            if (!names.SetEquals(explicitTakes.Select(t => t.name)) || explicitTakes.Any(t =>
                t.loopTime != loop.Contains(t.name) || t.loopPose ||
                !t.keepOriginalOrientation || !t.keepOriginalPositionY || !t.keepOriginalPositionXZ ||
                !t.lockRootRotation || !t.lockRootHeightY || !t.lockRootPositionXZ))
            {
                var settings = explicitTakes.Concat(importer.defaultClipAnimations)
                    .GroupBy(t => t.name).ToDictionary(g => g.Key, g => g.First());
                importer.clipAnimations = imported.Select(clip => {
                    // These motion FBXs have one zero-based take for each named clip.
                    if (!settings.TryGetValue(clip.name, out var take))
                        take = new ModelImporterClipAnimation { name = clip.name, takeName = clip.name,
                            firstFrame = 0, lastFrame = clip.length * clip.frameRate };
                    take.loopTime = loop.Contains(clip.name);
                    take.loopPose = false;
                    take.keepOriginalOrientation = take.keepOriginalPositionY = take.keepOriginalPositionXZ = true;
                    take.lockRootRotation = take.lockRootHeightY = take.lockRootPositionXZ = true;
                    return take;
                }).ToArray();
                importer.SaveAndReimport();
                imported = Imported(path);
                if (!names.SetEquals(imported.Select(clip => clip.name)))
                    throw new InvalidDataException($"{path} 应用循环设置后动作清单发生变化。");
            }
            foreach (var clip in imported)
            {
                if (!clip.humanMotion || clip.length <= 0 || clip.isLooping != loop.Contains(clip.name) ||
                    !AnimationUtility.GetCurveBindings(clip).Any(b => b.type == typeof(Animator)))
                    throw new InvalidDataException($"{path} 中的 {clip.name} 校验失败（Humanoid={clip.humanMotion}，循环={clip.isLooping}，时长={clip.length:F3} 秒）。");
                result.Add(clip.name, clip);
            }
        }
        var missing = expected.Except(result.Keys).ToArray();
        if (missing.Length != 0)
            throw new InvalidDataException("动作文件缺少清单中的片段：" + string.Join("、", missing));
        return result;
    }

    internal static void SetValue(AnimatorState state, string parameter, int value, bool local = false)
    {
        var driver = state.AddStateMachineBehaviour<VRCAvatarParameterDriver>();
        driver.localOnly = local;
        driver.parameters = new List<Driver.Parameter> {new Driver.Parameter {name = parameter, type = Driver.ChangeType.Set, value = value}};
    }

    static AnimatorStateTransition Go(AnimatorState from, AnimatorState to, bool atEnd = false, float fade = 0)
    {
        var tr = from.AddTransition(to);
        tr.hasExitTime = atEnd;
        tr.exitTime = 1;
        tr.hasFixedDuration = true;
        tr.duration = fade;
        return tr;
    }

    static void CopyControls(AnimatorState source, AnimatorState dest)
    {
        foreach (var behaviour in source.behaviours)
            EditorUtility.CopySerialized(behaviour, dest.AddStateMachineBehaviour(behaviour.GetType()));
    }

    internal Dictionary<string, AnimationClip> InstallActions(AnimatorController controller, GameObject model, string dir)
    {
        var imported = ImportClips(model, dir);
        BPGroundMotion.Fit(model, dir, commands, imported);
        var index = clips.Select((c,i) => (c.name, phase: c.events.Length > 0 ? i+1 : 0, c.seconds)).ToDictionary(x => x.name);
        var machine = controller.layers[0].stateMachine;
        AnimatorState S(string name) => machine.states.Single(s => s.state.name == name).state;
        var idle = S("WaitForActionOrAFK");
        var prepare = S("Prepare Standing");
        var fade = S("BlendOut Stand");
        var restore = S("Restore Tracking (stand)");
        controller.AddParameter(Selection, AnimatorControllerParameterType.Int);
        controller.AddParameter(Phase, AnimatorControllerParameterType.Int);
        controller.AddParameter(Bank, AnimatorControllerParameterType.Int);
        if (!controller.parameters.Any(p => p.name == "VelocityMagnitude"))
            controller.AddParameter("VelocityMagnitude", AnimatorControllerParameterType.Float);
        foreach (var c in commands)
        {
            var sm = machine.AddStateMachine(c.group + " " + c.id + " " + c.label);
            AnimatorState Play(string title, string name)
            {
                if (string.IsNullOrEmpty(name)) return null;
                var st = sm.AddState(title);
                st.motion = imported[name];
                st.speed = imported[name].length / index[name].seconds;
                st.writeDefaultValues = false;
                int phase = index[name].phase;
                SetValue(st, Bank, phase == 0 ? 0 : (phase-1)/250);
                SetValue(st, Phase, phase == 0 ? 0 : (phase-1)%250+1);
                return st;
            }
            var start = Play("开始", c.start);
            var main = Play(c.loop ? "循环" : "播放", c.main);
            var end = Play("结尾", c.end);
            var first = start ?? main;
            sm.defaultState = first;
            CopyControls(prepare, first);
            var enter = Go(idle, first);
            enter.AddCondition(AnimatorConditionMode.Equals, c.id, Selection);
            enter.AddCondition(AnimatorConditionMode.IfNot, 0, "AFK");
            var done = sm.AddState("还原");
            done.motion = fade.motion;
            done.writeDefaultValues = false;
            CopyControls(fade, done);
            CopyControls(restore, done);
            SetValue(done, Phase, 0);
            foreach (var active in new[] {start, main}.Where(s => s != null))
            {
                var exit = end ?? done;
                Go(active, exit, false, 0.08f).AddCondition(AnimatorConditionMode.NotEqual, c.id, Selection);
                Go(active, exit, false, 0.08f).AddCondition(AnimatorConditionMode.Greater, 0.15f, "VelocityMagnitude");
                Go(active, exit, false, 0.08f).AddCondition(AnimatorConditionMode.If, 0, "AFK");
            }
            if (start != null) Go(start, main, true);
            if (!c.loop) Go(main, end ?? done, true);
            if (end != null) Go(end, done, true);
            var clear = sm.AddState("清除选择");
            clear.motion = fade.motion;
            clear.writeDefaultValues = false;
            SetValue(clear, Selection, 0, true);
            Go(done, clear).AddCondition(AnimatorConditionMode.Equals, c.id, Selection);
            Go(done, idle).AddCondition(AnimatorConditionMode.NotEqual, c.id, Selection);
            Go(clear, idle).AddCondition(AnimatorConditionMode.NotEqual, c.id, Selection);
        }
        Debug.Log($"游戏表情指令 {commands.Length} 项，已验证人形片段 {clips.Length} 段。");
        return imported;
    }
}
