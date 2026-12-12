using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using VRC.SDK3.Dynamics.PhysBone.Components;

// Run in an empty batch session against clones of pre-PhysBone winter prefabs.
internal static class BPWinterCheck
{
    public static void Run()
    {
        if (!Application.isBatchMode) throw new InvalidOperationException();
        var files = Directory.GetFiles("Assets", "BP Character 1.prefab", SearchOption.AllDirectories);
        int count = 0;
        foreach (string path in files)
        {
            var report = Path.Combine(Path.GetDirectoryName(path), "GarmentCheck.json");
            if (!File.Exists(report) || !File.ReadAllText(report).Contains("SK_CH_F000_bdu_wnt_001_02_Clothing_0")) continue;
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path.Replace('\\', '/'));
            if (!prefab.GetComponentInChildren<Cloth>(true)) continue;
            var root = UnityEngine.Object.Instantiate(prefab);
            var baked = new Mesh();
            var folder = AssetDatabase.CreateFolder("Assets", "BPWinterProbe-" + Guid.NewGuid().ToString("N"));
            try
            {
                var anim = root.GetComponentInChildren<Animator>();
                var cloth = root.GetComponentInChildren<Cloth>(true);
                var skin = cloth.GetComponent<SkinnedMeshRenderer>();
                var old = skin.sharedMesh;
                UnityEngine.Object.DestroyImmediate(cloth);
                BPWinterHem.Apply(skin, root.transform, AssetDatabase.GUIDToAssetPath(folder), false);
                var driver = skin.bones.Last();
                var pb = driver.GetComponent<VRCPhysBone>();
                if (!pb || pb.rootTransform != driver || pb.colliders.Count != 2 ||
                    pb.colliders.Any(c=>!c || c.radius<=0) || skin.sharedMesh==old) throw new Exception("Bad hem setup");
                var hips = new[]{HumanBodyBones.LeftUpperLeg,HumanBodyBones.RightUpperLeg}.Select(anim.GetBoneTransform).ToArray();
                var knees = new[]{HumanBodyBones.LeftLowerLeg,HumanBodyBones.RightLowerLeg}.Select(anim.GetBoneTransform).ToArray();
                var joints = hips.Concat(knees).ToArray();
                var rest = joints.Select(j=>j.localRotation).ToArray();
                Vector3[] start = null;
                float move = 0f;
                for (int f=0; f<49; f++)
                {
                    float bend = Mathf.Sin(f*Mathf.PI/48f);
                    for(int i=0;i<4;i++){
                        joints[i].localRotation = rest[i];
                        joints[i].rotation = Quaternion.AngleAxis(bend*(i<2?-25:85),root.transform.right)*joints[i].rotation;
                    }
                    driver.localRotation = Quaternion.AngleAxis(pb.maxAngleX * Mathf.Sin(f*Mathf.PI/12f),Vector3.right);
                    skin.BakeMesh(baked, false);
                    var vertices = baked.vertices;
                    if (vertices.Length != old.vertexCount || vertices.Any(v => float.IsInfinity(v.sqrMagnitude) || float.IsNaN(v.sqrMagnitude)))
                        throw new Exception("Invalid skin");
                    if (f==0) start = vertices;
                    else for(int i=0;i<start.Length;i++) move = Mathf.Max(move,Vector3.Distance(start[i],vertices[i]));
                }
                if(move<.001f)throw new Exception("No movement");
                Debug.Log($"Winter sample vertices={old.vertexCount} frames=49 peak={move} radius={pb.radius}");
                count++;
            }
            finally
            {
                UnityEngine.Object.DestroyImmediate(root);
                UnityEngine.Object.DestroyImmediate(baked);
                if (!string.IsNullOrEmpty(folder)) AssetDatabase.DeleteAsset(AssetDatabase.GUIDToAssetPath(folder));
            }
        }
        if(count==0)throw new Exception("No earlier winter cloth prefabs");
        Debug.Log("Winter checks finished "+count);
    }
}
