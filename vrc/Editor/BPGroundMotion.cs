using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using UnityEngine.SceneManagement;
using VRC.SDK3.Avatars.Components;
using Command = BPCommandLibrary.Command;
using Layer = VRC.SDK3.Avatars.Components.VRCAvatarDescriptor.AnimLayerType;
using Object = UnityEngine.Object;

// Measure the actual avatar after Mecanim retargeting. Only the vertical body
// curve changes. Preserve the source FBXs and the clip names used by mouth FX.
internal static class BPGroundMotion
{
    [Serializable] class Check
    {
        public string name;
        public int samples;
        public float beforeMm, afterMm, maxLiftMm;
    }
    [Serializable] class Report
    {
        public int poses, vertices;
        public List<Check> clips = new List<Check>();
    }

    sealed class Probe
    {
        // The exported rig keeps the game's skinned offsets and twist helpers.
        // In particular the pelvis is weighted to Hip_J__offset, not Hips.
        static readonly Regex SupportBone = new Regex(
            @"^(?:(?:Hip|Spine\d*|Chest|Head|Neck|[LR]_(?:Arm|ForeArm|Hand|Wrist|UpLeg|Leg|Foot|Clavicle))_J(?:__offset)?(?:\.\d+)?|" +
            @"HLP_[LR]_(?:ForeArm|Arm|UpLeg|Leg|ShldrBlade|CollarBone).*|[LR]_Pectoral_OPT\d+)$");
        readonly Animator animator;
        readonly SkinnedMeshRenderer skin;
        readonly Mesh baked;
        readonly List<Vector3> points = new List<Vector3>();
        readonly int[] indices;
        public int Count => indices.Length;
        public float Scale => animator.humanScale;

        public Probe(GameObject model, Scene scene, Mesh mesh)
        {
            baked = mesh;
            var clone = (GameObject)PrefabUtility.InstantiatePrefab(model, scene);
            animator = clone.GetComponent<Animator>();
            animator.applyRootMotion = false;
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            animator.Rebind();
            skin = clone.GetComponentsInChildren<SkinnedMeshRenderer>().Where(r => !BPGarmentPhysics.IsGarment(r))
                .OrderByDescending(r => r.sharedMesh.blendShapeCount).ThenByDescending(r => r.sharedMesh.vertexCount).First();
            var body = new HashSet<Transform>();
            for (int i = 0; i < (int)HumanBodyBones.LastBone; i++)
            {
                var bone = animator.GetBoneTransform((HumanBodyBones)i);
                if (bone) body.Add(bone);
            }
            // Ignore inverted hulls and vertices led by hair or skirt chains.
            var slots = skin.sharedMaterials;
            var weights = skin.sharedMesh.boneWeights;
            var bones = skin.bones;
            var isBody = bones.Select(b => b && (body.Contains(b) || SupportBone.IsMatch(b.name))).ToArray();
            var head = animator.GetBoneTransform(HumanBodyBones.Head);
            var rest = skin.sharedMesh.vertices;
            float headY = animator.transform.InverseTransformPoint(head.position).y;
            var toAvatar = animator.transform.worldToLocalMatrix * skin.transform.localToWorldMatrix;
            bool Contact(int i)
            {
                int j = weights[i].boneIndex0;
                if (weights[i].weight0 <= 0 || !isBody[j]) return false;
                // Some facial meshes include helper triangles at the origin.
                return !bones[j].name.StartsWith("Head", StringComparison.Ordinal) ||
                    toAvatar.MultiplyPoint3x4(rest[i]).y > headY * .5f;
            }
            indices = Enumerable.Range(0, skin.sharedMesh.subMeshCount)
                .Where(i => !slots[i] || (!slots[i].name.StartsWith("BP_Ink_", StringComparison.Ordinal)
                    && !slots[i].name.StartsWith("BP_Hair_", StringComparison.Ordinal)))
                .SelectMany(i => skin.sharedMesh.GetIndices(i)).Distinct()
                .Where(Contact).ToArray();
            if (Count == 0 || !(Scale > 0)) throw new InvalidDataException("无法识别接地检查所需的身体蒙皮或人形比例。");
        }

        public float[] Heights(AnimationClip clip, int steps)
        {
            var graph = PlayableGraph.Create("BP Ground");
            try
            {
                graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
                var motion = AnimationClipPlayable.Create(graph, clip);
                motion.SetApplyFootIK(false);
                AnimationPlayableOutput.Create(graph, "Body", animator).SetSourcePlayable(motion);
                graph.Play();
                var heights = new float[steps + 1];
                for (int i = 0; i <= steps; i++)
                {
                    // A loop's exact end wraps to frame zero.
                    double t = (double)clip.length * i / steps;
                    motion.SetTime(clip.isLooping && i == steps ? t - 0.000001 : t);
                    graph.Evaluate(0);
                    skin.BakeMesh(baked, false);
                    baked.GetVertices(points);
                    var m = animator.transform.worldToLocalMatrix * skin.transform.localToWorldMatrix;
                    float min = float.PositiveInfinity;
                    foreach (int j in indices)
                    {
                        var v = points[j];
                        float y = m.m10*v.x + m.m11*v.y + m.m12*v.z + m.m13;
                        if (y < min) min = y;
                    }
                    if (float.IsInfinity(min) || float.IsNaN(min)) throw new InvalidDataException("无效接地高度 " + clip.name);
                    heights[i] = min;
                }
                return heights;
            }
            finally { graph.Destroy(); }
        }
    }

    sealed class Part
    {
        public AnimationClip source, result;
        public readonly float[] heights, lift;
        public Check check;
        public int Last => lift.Length - 1;

        public Part(AnimationClip clip, Probe probe)
        {
            source = result = clip;
            heights = probe.Heights(clip, Mathf.Max(1, Mathf.CeilToInt(clip.length * 30)));
            check = new Check { name = clip.name, beforeMm = heights.Min() * 1000 };
            lift = heights.Select(h => Mathf.Max(0, .002f - h)).ToArray();
        }

        public void Smooth()
        {
            // Smooth the support envelope without cutting through contact peaks.
            var raw = (float[])lift.Clone();
            for (int i = 0; i <= Last; i++)
            {
                float sum = 0;
                for (int j = -1; j <= 1; j++) sum += (2 - Math.Abs(j)) * raw[Mathf.Clamp(i+j, 0, Last)];
                lift[i] = Mathf.Max(raw[i], sum / 4);
            }
        }

        public void Apply(float scale, string folder)
        {
            check.maxLiftMm = lift.Max() * 1000;
            if (check.maxLiftMm == 0) return;
            if (check.maxLiftMm > 700 * scale) throw new InvalidDataException($"动作高度异常 {source.name}，请检查骨架比例。");
            var binding = AnimationUtility.GetCurveBindings(source)
                .SingleOrDefault(b => b.type == typeof(Animator) && b.propertyName == "RootT.y");
            if (binding.propertyName != "RootT.y") throw new InvalidDataException("缺少人形高度曲线 " + source.name);
            var original = AnimationUtility.GetEditorCurve(source, binding);
            float step = source.length / Last;
            var keys = new Keyframe[lift.Length];
            for (int i = 0; i <= Last; i++)
            {
                float t = i == Last ? source.length : i * step;
                keys[i] = new Keyframe(t, original.Evaluate(t) + lift[i] / scale);
            }
            for (int i = 1; i <= Last; i++)
            {
                float slope = (keys[i].value - keys[i-1].value) / step;
                keys[i-1].outTangent = keys[i].inTangent = slope;
            }
            if (result == source)
            {
                result = Object.Instantiate(source);
                result.name = source.name;
                result.hideFlags = HideFlags.None;
                AssetDatabase.CreateAsset(result, folder + "/" + source.name + ".anim");
            }
            AnimationUtility.SetEditorCurve(result, binding, new AnimationCurve(keys));
            EditorUtility.SetDirty(result);
            if (!result.humanMotion || result.isLooping != source.isLooping || Mathf.Abs(result.length - source.length) > .001f)
                throw new InvalidDataException("接地后人形片段校验失败 " + source.name);
        }

        public bool Verify(Probe probe)
        {
            var heights = probe.Heights(result, Last * 2);
            check.samples = heights.Length;
            check.afterMm = heights.Min() * 1000;
            if (check.afterMm >= 0) return true;
            // Check half frames too. Refine both keys bracketing a missed contact.
            var extra = new float[lift.Length];
            for (int i = 0; i < heights.Length; i++)
            {
                float delta = .002f - heights[i];
                extra[i/2] = Mathf.Max(extra[i/2], delta);
                extra[(i+1)/2] = Mathf.Max(extra[(i+1)/2], delta);
            }
            for (int i = 0; i <= Last; i++) lift[i] += extra[i];
            return false;
        }
    }

    static string[] Phases(Command c) =>
        new[] { c.start, c.main, c.end }.Where(n => !string.IsNullOrEmpty(n)).ToArray();

    static void Join(Part a, Part b)
    {
        // The two clips can start from different source heights (Squat02).
        // Match the final support height, not the amount of translation.
        float level = Mathf.Max(a.heights[a.Last] + a.lift[a.Last], b.heights[0] + b.lift[0]);
        a.lift[a.Last] = Mathf.Max(0, level - a.heights[a.Last]);
        b.lift[0] = Mathf.Max(0, level - b.heights[0]);
    }

    internal static void Fit(GameObject model, string dir, Command[] commands, Dictionary<string, AnimationClip> imported)
    {
        var poses = commands.Where(c => (c.group == "坐姿" || c.ground) && !BPCommandLibrary.IsChair(c)).ToArray();
        FitClips(model, dir, poses, imported, "坐姿", "GroundMotions", "GroundPoseCheck.json");
    }

    internal static void FitJumpContacts(GameObject model, string dir, string[] takes, Dictionary<string, AnimationClip> imported)
    {
        // Include the stride that blends into takeoff and out of touchdown.
        // The support envelope only lifts penetrations. Never ground a fall loop.
        var contacts = takes.Select(t => new Command { main = t, label = t, loop = imported[t].isLooping }).ToArray();
        // FitClips removes its generated assets on failure. Keep the original
        // references intact for rigs whose clips lack an editable height curve.
        var fitted = new Dictionary<string, AnimationClip>(imported);
        try
        {
            FitClips(model, dir, contacts, fitted, "跳跃", "JumpContacts", "JumpContactCheck.json");
            foreach (var name in takes) imported[name] = fitted[name];
        }
        catch (InvalidDataException e)
        {
            Debug.LogWarning("跳跃接地校准未通过，沿用原始人形动作。" + e.Message);
        }
    }

    static void FitClips(GameObject model, string dir, Command[] poses, Dictionary<string, AnimationClip> imported,
        string label, string subfolder, string reportName)
    {
        if (poses.Length == 0) return;
        var scene = EditorSceneManager.NewPreviewScene();
        var baked = new Mesh();
        string folder = null;
        try
        {
            folder = AssetDatabase.GUIDToAssetPath(AssetDatabase.CreateFolder(dir, subfolder));
            if (string.IsNullOrEmpty(folder)) throw new IOException($"无法创建{label}目录。");
            var probe = new Probe(model, scene, baked);
            var report = new Report { poses = poses.Length, vertices = probe.Count };
            for (int i = 0; i < poses.Length; i++)
            {
                var c = poses[i];
                EditorUtility.DisplayProgressBar(label + "接地检查", $"{i+1}/{poses.Length}  {c.label}", (float)i / poses.Length);
                var parts = Phases(c).Select(n => new Part(imported[n], probe)).ToArray();
                foreach (var p in parts) p.Smooth();
                for (int pass = 0; pass < 3; pass++)
                {
                    // Share corrections across entry, loop wrap and exit.
                    for (int j = 1; j < parts.Length; j++) Join(parts[j-1], parts[j]);
                    if (c.loop)
                    {
                        var main = parts.Single(p => p.source.name == c.main);
                        Join(main, main);
                        for (int j = 1; j < parts.Length; j++) Join(parts[j-1], parts[j]);
                    }
                    foreach (var p in parts) p.Apply(probe.Scale, folder);
                    bool ok = true;
                    foreach (var p in parts) ok &= p.Verify(probe);
                    if (ok) break;
                    if (pass == 2) throw new InvalidDataException($"{label} {c.label} 接地回读失败，最低点 {parts.Min(p => p.check.afterMm):F1} mm。");
                }
                foreach (var p in parts)
                {
                    imported[p.source.name] = p.result;
                    report.clips.Add(p.check);
                }
            }
            AssetDatabase.SaveAssets();
            File.WriteAllText(dir + "/" + reportName, JsonUtility.ToJson(report, true));
        }
        catch
        {
            if (!string.IsNullOrEmpty(folder)) AssetDatabase.DeleteAsset(folder);
            throw;
        }
        finally
        {
            Object.DestroyImmediate(baked);
            EditorSceneManager.ClosePreviewScene(scene);
            EditorUtility.ClearProgressBar();
        }
    }

    // Existing projects already have phase and voice banks assigned. Keep their
    // numbers and references by editing a copy of the active Action layer.
    [MenuItem("Tools/BP Character Studio/修复当前角色坐姿")]
    static void Repair()
    {
        try
        {
            if (EditorApplication.isPlayingOrWillChangePlaymode)
                throw new InvalidOperationException("请先退出播放模式。");
            var scene = SceneManager.GetActiveScene();
            var avatars = scene.GetRootGameObjects().SelectMany(o => o.GetComponentsInChildren<VRCAvatarDescriptor>(true)).ToArray();
            if (avatars.Length != 1 || !avatars[0].expressionsMenu)
                throw new InvalidOperationException("请打开包含一个 BP 角色的 TryOn 场景。");
            var avatar = avatars[0];
            var dir = Path.GetDirectoryName(AssetDatabase.GetAssetPath(avatar.expressionsMenu)).Replace('\\','/');
            var model = AssetDatabase.LoadAssetAtPath<GameObject>(dir + "/Avatar.fbx");
            var library = BPCommandLibrary.Load(dir, true);
            var body = avatar.baseAnimationLayers.SingleOrDefault(l => l.type == Layer.Action).animatorController as AnimatorController;
            if (!model || library == null || !body) throw new InvalidOperationException("此场景缺少 BP 动作包或原始模型。");
            var seated = library.commands.Where(c => c.group == "坐姿").ToArray();
            var keep = seated.Where(c => !BPCommandLibrary.IsChair(c)).ToArray();
            if (keep.Length == 0) throw new InvalidOperationException("没有可校准的全身坐姿。");
            var original = AssetDatabase.GetAssetPath(body);
            if (Path.GetFileName(original).StartsWith("BP Ground Action", StringComparison.Ordinal) ||
                (seated.Length == keep.Length && File.Exists(dir + "/GroundPoseCheck.json")))
            {
                EditorUtility.DisplayDialog("BP Character Studio", "当前角色已完成坐姿接地检查。", "确定");
                return;
            }
            var menu = Object.Instantiate(avatar.expressionsMenu);
            var item = menu.controls.SingleOrDefault(c => c.name == "坐姿");
            if (item == null) throw new InvalidOperationException("当前角色菜单中找不到坐姿。");
            string target = AssetDatabase.GenerateUniqueAssetPath(dir + "/BP Ground Action.controller");
            if (!AssetDatabase.CopyAsset(original, target)) throw new IOException("无法复制动作控制器。");
            var copy = AssetDatabase.LoadAssetAtPath<AnimatorController>(target);
            var root = copy.layers[0].stateMachine;
            var clips = new Dictionary<string, AnimationClip>();
            var states = new List<AnimatorState>();
            foreach (var c in seated)
            {
                var sm = root.stateMachines.Select(m => m.stateMachine)
                    .SingleOrDefault(m => m.name == c.group + " " + c.id + " " + c.label);
                if (!sm) throw new InvalidDataException("坐姿控制器与清单不匹配 " + c.label);
                if (BPCommandLibrary.IsChair(c))
                {
                    var removed = sm.states.Select(s => s.state).ToHashSet();
                    foreach (var s in root.states)
                        foreach (var tr in s.state.transitions)
                            if (removed.Contains(tr.destinationState)) s.state.RemoveTransition(tr);
                    root.RemoveStateMachine(sm);
                    continue;
                }
                foreach (var name in Phases(c))
                {
                    var state = sm.states.Select(s => s.state).Single(s => s.motion && s.motion.name == name);
                    if (!(state.motion is AnimationClip clip)) throw new InvalidDataException("无法读取坐姿片段 " + name);
                    clips[name] = clip;
                    states.Add(state);
                }
            }
            Fit(model, dir, keep, clips);
            foreach (var state in states)
            {
                state.motion = clips[state.motion.name];
                state.iKOnFeet = false;
                EditorUtility.SetDirty(state);
            }
            EditorUtility.SetDirty(root);
            EditorUtility.SetDirty(copy);
            item.subMenu = BPFaceMenu.Menu(dir, "坐姿");
            BPFaceMenu.Options(item.subMenu, dir, BPCommandLibrary.Selection,
                keep.Select(c => new KeyValuePair<string,int>(c.label, c.id)));
            AssetDatabase.CreateAsset(menu, AssetDatabase.GenerateUniqueAssetPath(dir + "/BP Ground Menu.asset"));
            AssetDatabase.SaveAssets();
            Undo.RecordObject(avatar, "修复坐姿");
            avatar.expressionsMenu = menu;
            BPGameEmotes.SetPlayableLayer(avatar, Layer.Action, copy);
            EditorUtility.SetDirty(avatar);
            PrefabUtility.RecordPrefabInstancePropertyModifications(avatar);
            EditorSceneManager.MarkSceneDirty(scene);
            EditorUtility.DisplayDialog("BP Character Studio",
                $"已校准 {keep.Length} 个全身坐姿，移除 {seated.Length-keep.Length} 个椅子版。请保存场景后运行 Build & Test。", "确定");
        }
        catch (Exception e)
        {
            Debug.LogException(e);
            EditorUtility.DisplayDialog("BP Character Studio", e.Message, "确定");
        }
    }
}
