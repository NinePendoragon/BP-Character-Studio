using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using VRC.SDK3.Avatars.Components;
using Tracking = VRC.SDKBase.VRC_AnimatorTrackingControl.TrackingType;
using Layer = VRC.SDK3.Avatars.Components.VRCAvatarDescriptor.AnimLayerType;

internal static class BPGameEmotes
{
    internal const string SdkAction = "Packages/com.vrchat.avatars/Samples/AV3 Demo Assets/Animation/Controllers/vrc_AvatarV3ActionLayer.controller";
    [Serializable] class Manifest { public Take[] clips; }
    [Serializable] class Take
    {
        public string take, state, source, gait, jump;
        public int frames;
        public float seconds;
        public bool loop;
        public float[] referenceIndexGapMm, referenceFingerBendDegrees;
    }
    [Serializable] class Check
    {
        public string source, state, clip;
        public int frames;
        public float durationSeconds, maxWristTravelMm;
        public float[] ankleTravelMm;
        public float[] indexGapMm, palmVertexGapMm;
        public int leftPalmVertices, rightPalmVertices;
        public float maxIndexGapErrorMm;
        public float[] maxFingerBendErrorDegrees;
    }
    [Serializable] class Report { public List<Check> clips = new List<Check>(); }

    static Take[] Read(string dir)
    {
        string manifest = dir + "/Emotes.json";
        return File.Exists(manifest) ? JsonUtility.FromJson<Manifest>(File.ReadAllText(manifest)).clips : Array.Empty<Take>();
    }

    public static void ConfigureImports(string path, string dir)
    {
        var takes = Read(dir);
        if (takes.Length == 0) return;
        var importer = (ModelImporter)AssetImporter.GetAtPath(path);
        if (!importer.importAnimation)
        {
            importer.importAnimation = true;
            importer.SaveAndReimport();
        }
        var clips = importer.defaultClipAnimations;
        foreach (var take in takes)
        {
            var clip = clips.SingleOrDefault(c => c.takeName == take.take || c.name == take.take);
            if (clip == null) throw new InvalidDataException("FBX 中缺少动作 " + take.source);
            clip.name = take.take;
            clip.loopTime = take.loop;
            clip.loopPose = take.loop && (!string.IsNullOrEmpty(take.gait) || !string.IsNullOrEmpty(take.jump));
            clip.keepOriginalOrientation = true;
            clip.keepOriginalPositionY = true;
            clip.keepOriginalPositionXZ = true;
            clip.lockRootRotation = clip.lockRootHeightY = clip.lockRootPositionXZ = true;
        }
        importer.animationCompression = ModelImporterAnimationCompression.Off;
        importer.clipAnimations = clips;
        importer.SaveAndReimport();
    }

    static IEnumerable<AnimatorState> States(AnimatorStateMachine machine)
    {
        foreach (var entry in machine.states) yield return entry.state;
        foreach (var child in machine.stateMachines)
            foreach (var state in States(child.stateMachine)) yield return state;
    }

    static VRCAvatarDescriptor.CustomAnimLayer[] Defaults(params Layer[] types)
    {
        return types.Select(t => new VRCAvatarDescriptor.CustomAnimLayer {type=t, isDefault=true}).ToArray();
    }

    internal static void SetPlayableLayer(VRCAvatarDescriptor descriptor, Layer type, AnimatorController controller)
    {
        if (!descriptor.customizeAnimationLayers)
        {
            descriptor.baseAnimationLayers = Defaults(Layer.Base, Layer.Additive, Layer.Gesture, Layer.Action, Layer.FX);
            descriptor.specialAnimationLayers = Defaults(Layer.Sitting, Layer.TPose, Layer.IKPose);
            descriptor.customizeAnimationLayers = true;
        }
        var layers = descriptor.baseAnimationLayers;
        int index = Array.FindIndex(layers, layer => layer.type == type);
        if (index < 0) throw new InvalidDataException("缺少动画层 " + type);
        layers[index].isDefault = false;
        layers[index].animatorController = controller;
        descriptor.baseAnimationLayers = layers;
    }

    // The SDK still owns displacement, tracking in VR, crouch and prone.
    // Only the desktop standing state enters this branch.
    static void InstallJump(AnimatorController controller, AnimatorStateMachine machine,
        AnimatorState desktop, Dictionary<string, Take> jumps, Dictionary<string, AnimationClip> clips)
    {
        Motion AirMotion(string phase)
        {
            var tree = new BlendTree {
                name = "BP Desktop " + phase + " Speed", blendType = BlendTreeType.Simple1D,
                blendParameter = "VelocityZ", useAutomaticThresholds = false
            };
            AssetDatabase.AddObjectToAsset(tree, controller);
            var samples = new List<ChildMotion>();
            // Match the forward walk and sprint samples in the SDK standing tree.
            void Sample(string suffix, float threshold)
            {
                if (!jumps.TryGetValue(phase + suffix, out var take)) return;
                var clip = clips[take.take];
                samples.Add(new ChildMotion { motion = clip, threshold = threshold,
                    timeScale = clip.length / take.seconds });
            }
            Sample("", 0f);
            Sample("F", 1.56f);
            Sample("DashF", 5.96f);
            tree.children = samples.ToArray();
            EditorUtility.SetDirty(tree);
            return tree;
        }

        void Track(AnimatorState state, Tracking mode)
        {
            var control = state.AddStateMachineBehaviour<VRCAnimatorTrackingControl>();
            // Desktop IK also pins the head. Restore it with the hands on every
            // exit through Desktop Standing, including Seated, AFK and VRMode.
            control.trackingHead = mode;
            control.trackingHip = control.trackingLeftFoot = control.trackingRightFoot = mode;
            control.trackingLeftHand = control.trackingRightHand = mode;
            EditorUtility.SetDirty(control);
        }
        AnimatorState Phase(string name, Motion motion)
        {
            var state = machine.AddState("BP Desktop " + name);
            state.writeDefaultValues = desktop.writeDefaultValues;
            state.motion = motion;
            state.iKOnFeet = false;
            Track(state, Tracking.Animation);
            return state;
        }
        AnimatorStateTransition Go(AnimatorState from, AnimatorState to, float seconds)
        {
            var t = from.AddTransition(to);
            t.hasExitTime = false;
            t.hasFixedDuration = true;
            t.duration = seconds;
            return t;
        }

        var jump = Phase("Jump", AirMotion("Jump"));
        var fall = Phase("Fall", AirMotion("Fall"));
        var landing = jumps["LandingToWait"];
        var land = Phase("Land", clips[landing.take]);
        land.speed = clips[landing.take].length / landing.seconds;
        Track(desktop, Tracking.Tracking);

        void LeaveGround(AnimatorState from, AnimatorState to)
        {
            var t = Go(from, to, .06f);
            t.AddCondition(AnimatorConditionMode.Equals, 0, "VRMode");
            t.AddCondition(AnimatorConditionMode.IfNot, 0, "Grounded");
            t.AddCondition(AnimatorConditionMode.IfNot, 0, "Seated");
            t.AddCondition(AnimatorConditionMode.IfNot, 0, "AFK");
            if (to == jump) t.AddCondition(AnimatorConditionMode.Greater, .01f, "VelocityY");
        }
        foreach (var state in new[] { jump, fall, land })
        {
            Go(state, desktop, .05f).AddCondition(AnimatorConditionMode.If, 0, "Seated");
            Go(state, desktop, .05f).AddCondition(AnimatorConditionMode.If, 0, "AFK");
            Go(state, desktop, .05f).AddCondition(AnimatorConditionMode.NotEqual, 0, "VRMode");
            if (state != land)
                Go(state, land, .045f).AddCondition(AnimatorConditionMode.If, 0, "Grounded");
        }
        // Walking off an edge skips takeoff. Rejumping can interrupt the landing.
        foreach (var from in new[] { desktop, land })
        {
            LeaveGround(from, jump);
            LeaveGround(from, fall);
        }
        LeaveGround(fall, jump);
        Go(jump, fall, .10f).AddCondition(AnimatorConditionMode.Less, 0f, "VelocityY");
        foreach (var axis in new[] { "VelocityX", "VelocityZ" })
        {
            Go(land, desktop, .12f).AddCondition(AnimatorConditionMode.Greater, .15f, axis);
            Go(land, desktop, .12f).AddCondition(AnimatorConditionMode.Less, -.15f, axis);
        }
        var idle = Go(land, desktop, .1f);
        idle.hasExitTime = true;
        idle.exitTime = Mathf.Clamp01(1f - idle.duration / landing.seconds);
    }

    static AnimatorController CopyLocomotion(string dir)
    {
        var sdk = Path.GetDirectoryName(SdkAction).Replace('\\','/') + "/vrc_AvatarV3LocomotionLayer.controller";
        var dest = AssetDatabase.GenerateUniqueAssetPath(dir + "/BP Desktop Locomotion.controller");
        if (!AssetDatabase.CopyAsset(sdk, dest)) throw new IOException("无法复制 SDK 移动控制器");
        return AssetDatabase.LoadAssetAtPath<AnimatorController>(dest);
    }

    static AnimatorController InstallDesktopGaits(VRCAvatarDescriptor descriptor, Take[] takes,
        Dictionary<string, AnimationClip> clips, string dir)
    {
        var gaits = takes.Where(t => !string.IsNullOrEmpty(t.gait)).ToDictionary(t => t.gait);
        var jumps = takes.Where(t => !string.IsNullOrEmpty(t.jump)).ToDictionary(t => t.jump);
        bool hasJump = new[] { "Jump", "Fall", "LandingToWait" }.All(jumps.ContainsKey);
        if (gaits.Count == 0 && !hasJump) return null;
        var controller = CopyLocomotion(dir);
        var machine = controller.layers[0].stateMachine;
        var standing = machine.states.Single(s => s.state.name == "Standing").state;
        if (!(standing.motion is BlendTree original) || original.blendParameter != "VelocityX" ||
            original.blendParameterY != "VelocityZ")
            throw new InvalidDataException("SDK 站立移动树缺少预期的速度参数");
        var tree = new BlendTree {
            name = "BP Desktop Standing", blendType = original.blendType,
            blendParameter = original.blendParameter, blendParameterY = original.blendParameterY,
            useAutomaticThresholds = original.useAutomaticThresholds
        };
        AssetDatabase.AddObjectToAsset(tree, controller);
        var children = new List<ChildMotion>();
        var used = new HashSet<string>();
        // Older Studio action libraries contain only the six forward cycles.
        bool armed = gaits.Keys.Any(key => key.StartsWith("Aim", StringComparison.Ordinal));
        float maxStrafe = original.children.Where(c => c.position.y == 0f)
            .Max(c => Mathf.Abs(c.position.x));
        foreach (var entry in original.children)
        {
            var child = entry;
            var pos = child.position;
            if (gaits.Count == 0 || pos == Vector2.zero || (!armed && pos.y <= 0f))
            {
                children.Add(child);
                continue;
            }
            string gait;
            float cadence = 1f;
            if (pos.y > 0f)
            {
                gait = pos.magnitude < 2.5f ? "Walk" : "Run";
                if (pos.x != 0f) gait += pos.x < 0f ? "L" : "R";
            }
            else if (pos.y == 0f)
            {
                // The archer blend space has one authored cycle per side.
                gait = pos.x < 0f ? "AimRunTL" : "AimRunTR";
                cadence = Mathf.Abs(pos.x) / maxStrafe;
            }
            else if (pos.x == 0f)
            {
                // Use the inner/outer rear samples. The SDK's rear run is only 2.1 m/s.
                bool inner = original.children.Any(c => c.position.x == 0f && c.position.y < pos.y);
                gait = inner ? "AimWalkBC" : "AimRunBC";
            }
            else
            {
                // No rear diagonal clip in BS_F000_BLS_AimMove_B. The 2D tree
                // interpolates between that side's strafe and the retreat cycles.
                continue;
            }
            if (!gaits.TryGetValue(gait, out var take))
                throw new InvalidDataException("缺少游戏移动循环 " + gait);
            var clip = clips[take.take];
            child.motion = clip;
            child.timeScale = cadence * clip.length / take.seconds;
            child.mirror = false;
            child.cycleOffset = 0f;
            children.Add(child);
            used.Add(gait);
        }
        if (!used.SetEquals(gaits.Keys)) throw new InvalidDataException("SDK 移动树与游戏动作库方向不符");
        tree.children = children.ToArray();
        var desktop = machine.AddState("BP Desktop Standing");
        desktop.motion = tree;
        desktop.writeDefaultValues = standing.writeDefaultValues;
        desktop.iKOnFeet = standing.iKOnFeet;
        // Keep the SDK jump transitions on Standing for VR and older libraries.
        desktop.transitions = hasJump ? standing.transitions.Where(t =>
            !t.conditions.Any(c => c.parameter == "Grounded")).ToArray() : standing.transitions;
        if (!controller.parameters.Any(p => p.name == "VRMode"))
            controller.AddParameter("VRMode", AnimatorControllerParameterType.Int);
        var toDesktop = standing.AddTransition(desktop);
        toDesktop.hasExitTime = false;
        toDesktop.duration = 0;
        toDesktop.AddCondition(AnimatorConditionMode.Equals, 0, "VRMode");
        var toVR = desktop.AddTransition(standing);
        toVR.hasExitTime = false;
        toVR.duration = 0;
        toVR.AddCondition(AnimatorConditionMode.NotEqual, 0, "VRMode");
        if (hasJump)
        {
            InstallJump(controller, machine, desktop, jumps, clips);
            // A desktop avatar may already be airborne when its controller loads.
            standing.transitions = new[] { toDesktop }.Concat(standing.transitions.Where(t => t != toDesktop)).ToArray();
        }
        SetPlayableLayer(descriptor, Layer.Base, controller);
        EditorUtility.SetDirty(tree);
        EditorUtility.SetDirty(controller);
        return controller;
    }

    public static void Install(VRCAvatarDescriptor descriptor, GameObject model, Mesh bodyMesh, string path, string dir)
    {
        var takes = Read(dir);
        if (takes.Length == 0) return;
        var clips = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
            .Where(c => c.humanMotion && takes.Any(t => t.take == c.name)).ToDictionary(c => c.name);
        if (clips.Count != takes.Length) throw new InvalidDataException("动作未导入为 Humanoid 片段");
        string target = AssetDatabase.GenerateUniqueAssetPath(dir + "/BP Game Action.controller");
        if (!AssetDatabase.CopyAsset(SdkAction,target)) throw new IOException("无法复制 SDK 的 Action 控制器");
        var controller = AssetDatabase.LoadAssetAtPath<AnimatorController>(target);
        var states = controller.layers.SelectMany(l => States(l.stateMachine)).ToArray();
        var report = new Report();
        foreach (var take in takes)
        {
            var clip = clips[take.take];
            if (string.IsNullOrEmpty(take.gait) && string.IsNullOrEmpty(take.jump))
            {
                var state = states.Single(s => s.name == take.state);
                state.motion = clip;
                state.speed = clip.length / take.seconds;
                EditorUtility.SetDirty(state);
            }
            report.clips.Add(Measure(model, bodyMesh, clip, take));
        }
        if (takes.Any(t => t.jump == "LandingToWait"))
        {
            var contacts = takes.Where(t => t.jump == "LandingToWait" ||
                (t.jump?.StartsWith("Jump", StringComparison.Ordinal) ?? false) ||
                !string.IsNullOrEmpty(t.gait)).Select(t => t.take).ToArray();
            BPGroundMotion.FitJumpContacts(model, dir, contacts, clips);
        }
        var locomotion = InstallDesktopGaits(descriptor, takes, clips, dir);
        var library = BPCommandLibrary.Load(dir);
        if (library != null)
        {
            var actions = library.InstallActions(controller, model, dir);
            if (!locomotion && BPStances.Available(library).Any())
            {
                locomotion = CopyLocomotion(dir);
                SetPlayableLayer(descriptor, Layer.Base, locomotion);
            }
            if (locomotion) BPStances.Install(locomotion, library, actions);
        }
        SetPlayableLayer(descriptor, Layer.Action, controller);
        EditorUtility.SetDirty(controller);
        AssetDatabase.SaveAssets();
        File.WriteAllText(dir + "/EmoteCheck.json",JsonUtility.ToJson(report,true));
        foreach (var check in report.clips)
            if (check.maxFingerBendErrorDegrees != null && check.maxFingerBendErrorDegrees.Max() > 25f)
                Debug.LogWarning(check.source + " 的手指弯曲角与游戏动作偏差超过 25 度，详见 " + dir + "/EmoteCheck.json");
    }

    static int[] PalmVertices(Animator avatar, SkinnedMeshRenderer skin, bool left)
    {
        // At frame zero the hands may already overlap. Select disjoint, visible
        // palm patches on the undeformed mesh, then track those IDs in BakeMesh.
        var bones = skin.bones;
        var mesh = skin.sharedMesh;
        var bind = mesh.bindposes;
        var weights = mesh.boneWeights;
        var vertices = mesh.vertices;
        var hand = avatar.GetBoneTransform(left ? HumanBodyBones.LeftHand : HumanBodyBones.RightHand);
        var onHand = bones.Select(b => b && b.IsChildOf(hand)).ToArray();
        var visible = new bool[vertices.Length];
        var materials = skin.sharedMaterials;
        for (int i = 0; i < mesh.subMeshCount; ++i)
        {
            if (i < materials.Length && materials[i] && materials[i].name.StartsWith("BP_Ink_", StringComparison.Ordinal))
                continue;
            foreach (int index in mesh.GetIndices(i)) visible[index] = true;
        }
        Vector3 Pivot(HumanBodyBones l, HumanBodyBones r)
        {
            var bone = avatar.GetBoneTransform(left ? l : r);
            int index = Array.IndexOf(bones, bone);
            if (!bone || index < 0) throw new InvalidDataException("拍掌采样缺少绑定骨骼 " + (left ? l : r));
            return bind[index].inverse.MultiplyPoint3x4(Vector3.zero);
        }
        var wrist = Pivot(HumanBodyBones.LeftHand,HumanBodyBones.RightHand);
        var along = Pivot(HumanBodyBones.LeftMiddleProximal,HumanBodyBones.RightMiddleProximal)-wrist;
        var across = Pivot(HumanBodyBones.LeftIndexProximal,HumanBodyBones.RightIndexProximal)
            - Pivot(HumanBodyBones.LeftLittleProximal,HumanBodyBones.RightLittleProximal);
        var ids = new List<int>();
        for (int i=0; i<vertices.Length; i++)
        {
            if (!visible[i] || weights[i].weight0 <= 0 || !onHand[weights[i].boneIndex0]) continue;
            var offset = vertices[i]-wrist;
            float u = Vector3.Dot(offset,along)/along.sqrMagnitude;
            float v = Vector3.Dot(offset,across)/across.sqrMagnitude;
            if (u>.30f && u<.85f && Mathf.Abs(v)<.37f && offset.sqrMagnitude<along.sqrMagnitude)
                ids.Add(i);
        }
        return ids.ToArray();
    }

    static Check Measure(GameObject model, Mesh bodyMesh, AnimationClip clip, Take take)
    {
        var scene = EditorSceneManager.NewPreviewScene();
        var graph = new PlayableGraph();
        var baked = new Mesh();
        try
        {
            var clone = (GameObject)PrefabUtility.InstantiatePrefab(model,scene);
            var animator = clone.GetComponent<Animator>();
            animator.applyRootMotion = false;
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            animator.Rebind();
            var hips = animator.GetBoneTransform(HumanBodyBones.Hips);
            var hands = new[] {animator.GetBoneTransform(HumanBodyBones.LeftHand), animator.GetBoneTransform(HumanBodyBones.RightHand)};
            var left = animator.GetBoneTransform(HumanBodyBones.LeftIndexProximal);
            var right = animator.GetBoneTransform(HumanBodyBones.RightIndexProximal);
            var result = new Check {source=take.source,state=string.IsNullOrEmpty(take.jump) ? take.state : take.jump,clip=clip.name,frames=take.frames,
                                    durationSeconds=take.seconds,indexGapMm=new float[take.frames]};
            var skin = clone.GetComponentsInChildren<SkinnedMeshRenderer>().Single(r => r.sharedMesh == bodyMesh);
            int[] palmL = Array.Empty<int>(), palmR = Array.Empty<int>();
            if (take.state == "stand_clap_loop")
            {
                palmL = PalmVertices(animator,skin,true);
                palmR = PalmVertices(animator,skin,false);
                result.leftPalmVertices = palmL.Length;
                result.rightPalmVertices = palmR.Length;
                if (palmL.Length>0 && palmR.Length>0) result.palmVertexGapMm = new float[take.frames];
                else Debug.LogWarning("拍掌检测缺少可用的掌面顶点，未测量双掌距离。");
            }
            var fingers = new List<Transform[]>();
            if (take.referenceFingerBendDegrees != null)
            {
                foreach (var side in new[] {"Left", "Right"})
                    foreach (var finger in new[] {"Thumb", "Index", "Middle", "Ring", "Little"})
                    {
                        var chain = new[] {"Proximal", "Intermediate", "Distal"}.Select(segment =>
                            animator.GetBoneTransform((HumanBodyBones)Enum.Parse(typeof(HumanBodyBones), side + finger + segment))).ToArray();
                        if (chain.Any(t => !t)) throw new InvalidDataException("缺少动作验收骨骼 " + side + finger);
                        fingers.Add(chain);
                    }
                if (take.referenceFingerBendDegrees.Length != fingers.Count * take.frames)
                    throw new InvalidDataException("手指参考数据帧数不符 " + take.source);
                result.maxFingerBendErrorDegrees = new float[fingers.Count];
            }
            var feet = string.IsNullOrEmpty(take.gait) && string.IsNullOrEmpty(take.jump) ? Array.Empty<Transform>() : new[] {
                animator.GetBoneTransform(HumanBodyBones.LeftFoot), animator.GetBoneTransform(HumanBodyBones.RightFoot)};
            var initialFeet = new Vector3[feet.Length];
            result.ankleTravelMm = new float[feet.Length];
            var first = new Vector3[2];
            graph = PlayableGraph.Create("BP game emote");
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var motion = AnimationClipPlayable.Create(graph,clip);
            motion.SetApplyFootIK(false);
            AnimationPlayableOutput.Create(graph,"Game",animator).SetSourcePlayable(motion);
            graph.Play();
            for (int i=0; i<take.frames; i++)
            {
                motion.SetTime(clip.length * (double)i/(take.frames-1));
                graph.Evaluate(0);
                for (int f = 0; f < fingers.Count; f++)
                {
                    var joints = fingers[f];
                    float bend = Vector3.Angle(joints[1].position - joints[0].position, joints[2].position - joints[1].position);
                    float expected = take.referenceFingerBendDegrees[i * fingers.Count + f];
                    result.maxFingerBendErrorDegrees[f] = Mathf.Max(result.maxFingerBendErrorDegrees[f], Mathf.Abs(bend - expected));
                }
                if (result.palmVertexGapMm != null)
                {
                    skin.BakeMesh(baked,false);
                    var positions = baked.vertices;
                    float nearest = float.PositiveInfinity;
                    var rightPalm = palmR.Select(k => skin.transform.TransformPoint(positions[k])).ToArray();
                    foreach (int k in palmL)
                    {
                        var a = skin.transform.TransformPoint(positions[k]);
                        foreach (var b in rightPalm) nearest = Mathf.Min(nearest,(a-b).sqrMagnitude);
                    }
                    result.palmVertexGapMm[i] = Mathf.Sqrt(nearest)*1000;
                }
                result.indexGapMm[i] = Vector3.Distance(left.position,right.position)*1000;
                if (take.referenceIndexGapMm != null && i < take.referenceIndexGapMm.Length)
                    result.maxIndexGapErrorMm = Mathf.Max(result.maxIndexGapErrorMm,
                        Mathf.Abs(result.indexGapMm[i]-take.referenceIndexGapMm[i]));
                for (int side = 0; side < feet.Length; side++)
                {
                    var foot = hips.InverseTransformPoint(feet[side].position);
                    if (i == 0) initialFeet[side] = foot;
                    result.ankleTravelMm[side] = Mathf.Max(result.ankleTravelMm[side], Vector3.Distance(foot, initialFeet[side])*1000);
                }
                for (int side=0; side<hands.Length; side++)
                {
                    var relative = hips.InverseTransformPoint(hands[side].position);
                    if (i == 0) first[side] = relative;
                    result.maxWristTravelMm = Mathf.Max(result.maxWristTravelMm,Vector3.Distance(first[side],relative)*1000);
                }
            }
            if (!string.IsNullOrEmpty(take.gait) && result.ankleTravelMm.Any(distance => distance < 1))
                throw new InvalidDataException(take.source + " 导入后脚踝没有移动");
            if (result.maxWristTravelMm < 1) Debug.LogWarning(take.source + " 的手腕在 Unity 中几乎没有移动");
            return result;
        }
        finally
        {
            if (graph.IsValid()) graph.Destroy();
            UnityEngine.Object.DestroyImmediate(baked);
            EditorSceneManager.ClosePreviewScene(scene);
        }
    }
}
