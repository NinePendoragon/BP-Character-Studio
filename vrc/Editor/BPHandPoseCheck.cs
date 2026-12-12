// Sample the installed SDK's humanoid clips on a disposable avatar in the Editor.
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

internal static class BPHandPoseCheck
{
    const string ProxyFolder = "Packages/com.vrchat.avatars/Samples/AV3 Demo Assets/Animation/ProxyAnim/";
    static readonly string[] Fingers = { "Thumb", "Index", "Middle", "Ring", "Little" };

    [Serializable] class Tip
    {
        public string finger;
        public float openPalmDistanceMm, fistPalmDistanceMm, tipTravelMm;
    }

    [Serializable] class HandReport
    {
        public string openClip, fistClip;
        public List<Tip> fingertips = new List<Tip>();
    }

    class Landmark
    {
        public string name;
        public Transform hand, knuckle;
        public int vertex;
        public Vector3 openOffset;
    }

    static AnimationClip FindClip(string name)
    {
        var path = ProxyFolder + name + ".anim";
        return AssetDatabase.LoadAssetAtPath<AnimationClip>(path);
    }

    static List<Landmark> FindTips(Animator avatar, SkinnedMeshRenderer skin, Vector3[] points)
    {
        var weights = skin.sharedMesh.boneWeights;
        var bones = skin.bones;
        var tips = new List<Landmark>();
        foreach (string side in new[] { "Left", "Right" })
        {
            Transform GetBone(string suffix) => avatar.GetBoneTransform(
                (HumanBodyBones)Enum.Parse(typeof(HumanBodyBones), side + suffix));
            var hand = GetBone("Hand");
            var center = GetBone("MiddleProximal");
            foreach (var finger in Fingers)
            {
                var distal = GetBone(finger + "Distal");
                var middle = GetBone(finger + "Intermediate");
                if (!hand || !center || !distal || !middle) continue;
                int bone = Array.IndexOf(bones, distal);
                if (bone < 0) continue;
                Vector3 axis = (distal.position - middle.position).normalized;
                float best = float.NegativeInfinity;
                int tip = -1;
                for (int i = 0; i < weights.Length; i++)
                {
                    // Unity stores the highest-weight influence first.
                    if (weights[i].boneIndex0 != bone || weights[i].weight0 < 0.5f) continue;
                    float along = Vector3.Dot(skin.transform.TransformPoint(points[i]) - distal.position, axis);
                    if (along > best) { best = along; tip = i; }
                }
                if (tip >= 0)
                    tips.Add(new Landmark { name = side + finger, hand = hand, knuckle = center, vertex = tip });
            }
        }
        return tips;
    }

    internal static void Run(GameObject source, SkinnedMeshRenderer sourceSkin, string output)
    {
        var open = FindClip("proxy_hands_open");
        var fist = FindClip("proxy_hands_fist");
        if (!open || !fist)
        {
            Debug.LogWarning("当前 SDK 未安装张手或握拳样例，跳过手势测量。");
            return;
        }
        var scene = EditorSceneManager.NewPreviewScene();
        var baked = new Mesh();
        var graph = new PlayableGraph();
        try
        {
            var clone = (GameObject)PrefabUtility.InstantiatePrefab(source, scene);
            var animator = clone.GetComponent<Animator>();
            animator.runtimeAnimatorController = null;
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            animator.applyRootMotion = false;
            animator.Rebind();
            var skin = clone.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                .Single(r => r.sharedMesh == sourceSkin.sharedMesh);
            skin.BakeMesh(baked, false);
            var tips = FindTips(animator, skin, baked.vertices);
            var report = new HandReport { openClip = AssetDatabase.GetAssetPath(open),
                                          fistClip = AssetDatabase.GetAssetPath(fist) };
            graph = PlayableGraph.Create("BP SDK gestures");
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var track = AnimationPlayableOutput.Create(graph, "Hands", animator);
            foreach (var clip in new[] { open, fist })
            {
                var playable = AnimationClipPlayable.Create(graph, clip);
                playable.SetApplyFootIK(false);
                track.SetSourcePlayable(playable);
                graph.Play();
                graph.Evaluate(0);
                skin.BakeMesh(baked, false);
                var points = baked.vertices;
                foreach (var tip in tips)
                {
                    var palm = (tip.hand.position + tip.knuckle.position) * 0.5f;
                    var offset = Quaternion.Inverse(tip.hand.rotation) *
                                 (skin.transform.TransformPoint(points[tip.vertex]) - palm);
                    if (clip == open) { tip.openOffset = offset; continue; }
                    report.fingertips.Add(new Tip {
                        finger = tip.name, openPalmDistanceMm = tip.openOffset.magnitude * 1000,
                        fistPalmDistanceMm = offset.magnitude * 1000,
                        tipTravelMm = Vector3.Distance(offset, tip.openOffset) * 1000
                    });
                }
                graph.DestroyPlayable(playable);
            }
            File.WriteAllText(output, JsonUtility.ToJson(report, true));
            var suspect = report.fingertips.Where(t => t.tipTravelMm < 1 ||
                t.fistPalmDistanceMm >= t.openPalmDistanceMm).Select(t => t.finger).ToArray();
            if (tips.Count != 10 || suspect.Length > 0)
                Debug.LogWarning($"手势复核：测到 {tips.Count}/10 个指尖，需检查 {string.Join(", ", suspect)}。详见 {output}");
        }
        finally
        {
            if (graph.IsValid()) graph.Destroy();
            UnityEngine.Object.DestroyImmediate(baked);
            EditorSceneManager.ClosePreviewScene(scene);
        }
    }
}
