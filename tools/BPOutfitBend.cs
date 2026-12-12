using System;
using UnityEngine;
using UnityEditor;
using UnityEditor.SceneManagement;
using System.IO;
using System.Linq;
using System.Text;
using System.Collections.Generic;

[InitializeOnLoad]
internal static class BPOutfitBend {
    const string Key="BPOutfitBend.active";
    static string Dir => SessionState.GetString(Key, "");
    static Queue<string> remaining;
    static GameObject root;
    static Mesh mesh;
    static Transform[] bones;
    static Matrix4x4[,] matrices;
    static Cloth cloth;
    static BinaryWriter writer;
    static int frame=-24, last=-1;
    static BPOutfitBend() {
        if(Application.isBatchMode && Dir.Length>0) EditorApplication.update += Tick;
    }
    public static void Run() {
        if(!Application.isBatchMode) throw new InvalidOperationException();
        var args=Environment.GetCommandLineArgs();
        string path=args[Array.IndexOf(args,"-probeDir")+1];
        if(!Directory.Exists(path)) throw new DirectoryNotFoundException(path);
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene,NewSceneMode.Single);
        SessionState.SetString(Key,path);
        SessionState.SetFloat(Key+".time",(float)EditorApplication.timeSinceStartup);
        EditorApplication.update -= Tick;
        EditorApplication.update += Tick;
        EditorApplication.EnterPlaymode();
    }
    static void Setup(){
        if(remaining==null){
            string folder=Dir;
            var jobs=File.Exists(Path.Combine(folder,"bend.dat")) ? new[]{folder}
                : Directory.GetDirectories(folder).Where(d=>File.Exists(Path.Combine(d,"bend.dat"))).OrderBy(d=>d).ToArray();
            if(jobs.Length==0) throw new FileNotFoundException("Missing bend.dat");
            remaining=new Queue<string>(jobs);
        }
        string next=remaining.Dequeue();
        SessionState.SetString(Key,next);
        Debug.Log("Testing " + Path.GetFileName(next));
        root=new GameObject("Bend");
        mesh=new Mesh {name="BP_Cloth_0"};
        var skin=root.AddComponent<SkinnedMeshRenderer>();
        using(var reader=new BinaryReader(File.OpenRead(Path.Combine(Dir,"bend.dat")))){
            int n=reader.ReadInt32(), nt=reader.ReadInt32(), nb=reader.ReadInt32(), nf=reader.ReadInt32();
            bones=new Transform[nb];
            for(int i=0;i<nb;i++){
                string name=Encoding.UTF8.GetString(reader.ReadBytes(reader.ReadInt32()));
                bones[i]=new GameObject(name).transform;
                bones[i].SetParent(root.transform,false);
            }
            var xyz=new Vector3[n];
            var uv=new Vector2[n];
            var weights=new BoneWeight[n];
            for(int i=0;i<n;i++){
                xyz[i]=new Vector3(reader.ReadSingle(),reader.ReadSingle(),reader.ReadSingle());
                uv[i]=new Vector2(reader.ReadSingle(),reader.ReadSingle());
                weights[i]=new BoneWeight {
                    boneIndex0=reader.ReadInt32(),boneIndex1=reader.ReadInt32(),boneIndex2=reader.ReadInt32(),boneIndex3=reader.ReadInt32(),
                    weight0=reader.ReadSingle(),weight1=reader.ReadSingle(),weight2=reader.ReadSingle(),weight3=reader.ReadSingle()
                };
            }
            mesh.vertices=xyz;
            mesh.uv2=uv;
            mesh.triangles=Enumerable.Range(0,nt*3).Select(i=>reader.ReadInt32()).ToArray();
            mesh.RecalculateNormals();
            mesh.boneWeights=weights;
            mesh.bindposes=Enumerable.Repeat(Matrix4x4.identity,nb).ToArray();
            matrices=new Matrix4x4[nf,nb];
            for(int f=0;f<nf;f++)for(int i=0;i<nb;i++){
                var m=Matrix4x4.identity;
                for(int row=0;row<3;row++)for(int col=0;col<4;col++)m[row,col]=reader.ReadSingle();
                matrices[f,i]=m;
            }
            if(reader.BaseStream.Position!=reader.BaseStream.Length)throw new Exception("Bad file size");
        }
        skin.sharedMesh=mesh;
        skin.bones=bones;
        skin.rootBone=root.transform;
        skin.updateWhenOffscreen=true;
        Time.captureFramerate=24;
        BPGarmentPhysics.Install(root,Dir);
        cloth=skin.GetComponent<Cloth>();
        if(!cloth || cloth.vertices.Length==0) throw new Exception("Failed to attach Cloth");
        var vertices=cloth.vertices;
        var ix=new Dictionary<Vector3,int>();
        for(int i=0;i<vertices.Length;i++)ix[vertices[i]]=i;
        int[] map=mesh.vertices.Select(v=>ix.TryGetValue(v,out int i)?i:Nearest(vertices,v)).ToArray();
        writer=new BinaryWriter(File.Create(Path.Combine(Dir,"unity-rest.dat")));
        writer.Write(vertices.Length);writer.Write(mesh.triangles.Length);
        foreach(int i in mesh.triangles)writer.Write(map[i]);
        Debug.Log("Bend ready "+vertices.Length+" particles, "+cloth.sphereColliders.Length+" hulls");
    }
    static int Nearest(Vector3[] points,Vector3 p){
        float best=1e-8f;
        int found=-1;
        for(int i=0;i<points.Length;i++){
            float d=(p-points[i]).sqrMagnitude;
            if(d<best){found=i;best=d;}
        }
        if(found<0)throw new Exception("Unmatched Cloth particle");
        return found;
    }
    static void Finish(int status){
        writer?.Close();
        SessionState.EraseString(Key);
        EditorApplication.update -= Tick;
        if(EditorApplication.isPlaying)EditorApplication.ExitPlaymode();
        EditorApplication.Exit(status);
    }
    static void Tick(){
        try{
            if(EditorApplication.timeSinceStartup-SessionState.GetFloat(Key+".time",0)>180)throw new TimeoutException();
            if(!EditorApplication.isPlaying || !Application.isPlaying || last==Time.frameCount)return;
            last=Time.frameCount;
            if(bones==null)Setup();
            if(frame>=0){
                foreach(var v in cloth.vertices){
                    if(float.IsNaN(v.sqrMagnitude)||float.IsInfinity(v.sqrMagnitude))throw new Exception("Invalid particle");
                    writer.Write(-v.x);writer.Write(-v.z);writer.Write(v.y);
                }
            }
            if(++frame>=matrices.GetLength(0) + 144){
                Debug.Log("Bend finished "+frame);
                writer.Close();
                writer=null;
                UnityEngine.Object.Destroy(root);
                UnityEngine.Object.Destroy(mesh);
                if (remaining.Count>0) {
                    bones=null;
                    frame=-24;
                    return;
                }
                Finish(0);
                return;
            }
            for(int i=0;i<bones.Length;i++){
                var m=matrices[Mathf.Clamp(frame,0,matrices.GetLength(0)-1),i];
                bones[i].SetPositionAndRotation(m.GetColumn(3),m.rotation);
            }
        }catch(Exception e){Debug.LogException(e);Finish(1);}
    }
}
