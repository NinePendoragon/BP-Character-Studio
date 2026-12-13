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
    static bool Metrics => Environment.GetCommandLineArgs().Contains("-metricsOnly");
    [Serializable] class Sample {
        public int frames, count, below, colliders, pins;
        public float minY=100f, maxStep, residual, maxOffset;
    }
    static Sample sample;
    static Vector3[] previous, neutral;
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
        if (Metrics) CheckChains(Path.Combine(path,"..","chains"));
        SessionState.SetString(Key,path);
        SessionState.SetFloat(Key+".time",(float)EditorApplication.timeSinceStartup);
        EditorApplication.update -= Tick;
        EditorApplication.update += Tick;
        EditorApplication.EnterPlaymode();
    }
    [Serializable] class Joint { public string name,parent; public float x,y,z; }
    [Serializable] class Rest { public Joint[] bones; }
    [Serializable] class Audit { public string[] roots,skipped; }
    static void CheckChains(string folder) {
        if (!Directory.Exists(folder)) return;
        int jobs=0,chains=0;
        foreach(string dir in Directory.GetDirectories(folder)){
            string file=Path.Combine(dir,"rest.json");
            if(!File.Exists(file))continue;
            var avatar=new GameObject("Chain probe");
            try {
                var joints=new Dictionary<string,Transform>();
                foreach(var joint in JsonUtility.FromJson<Rest>(File.ReadAllText(file)).bones){
                    var t=new GameObject(joint.name).transform;
                    t.SetParent(joint.parent==""?avatar.transform:joints[joint.parent],false);
                    t.position=new Vector3(joint.x,joint.y,joint.z);
                    joints.Add(joint.name,t);
                }
                BPGarmentChains.Install(avatar,dir);
                var audit=JsonUtility.FromJson<Audit>(File.ReadAllText(Path.Combine(dir,"GarmentChainCheck.json")));
                var pb=avatar.GetComponentsInChildren<VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBone>();
                if(audit.skipped.Length>0 || pb.Length==0 || pb.Length!=audit.roots.Length ||
                   pb.Any(b=>!b.rootTransform || b.colliders.Any(c=>!c) ||
                       float.IsNaN(b.radius) || float.IsNaN(b.gravity))) throw new Exception("Chain check "+dir);
                chains+=pb.Length;
                jobs++;
            } finally {
                UnityEngine.Object.DestroyImmediate(avatar);
            }
        }
        Debug.Log($"Checked garment recipes={jobs}, chains={chains}");
    }
    static void Setup(){
        if(remaining==null){
            string folder=Dir;
            var jobs=File.Exists(Path.Combine(folder,"bend.dat")) ? new[]{folder}
                : Directory.GetDirectories(folder).Where(d=>File.Exists(Path.Combine(d,"bend.dat"))).OrderBy(d=>d).ToArray();
            if(jobs.Length==0) throw new FileNotFoundException("Missing bend.dat");
            if (Metrics) jobs=jobs.Where(d=>!File.Exists(Path.Combine(d,"metrics.json"))).ToArray();
            remaining=new Queue<string>(jobs);
        }
        if(remaining.Count==0){Finish(0);return;}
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
        if (Metrics && File.ReadAllText(Path.Combine(Dir,"Garments.json")).Contains("SK_CH_F000_bdu_wnt_001_02_Clothing_0")) {
            CheckWinter(skin);
            UnityEngine.Object.Destroy(root);
            UnityEngine.Object.Destroy(mesh);
            bones=null;
            frame=-24;
            if (remaining.Count==0) Finish(0);
            return;
        }
        BPGarmentPhysics.Install(root,Dir);
        cloth=skin.GetComponent<Cloth>();
        if(!cloth || cloth.vertices.Length==0) throw new Exception("Failed to attach Cloth");
        var vertices=cloth.vertices;
        if(Metrics) {
            sample=new Sample {count=vertices.Length, pins=cloth.coefficients.Count(c=>c.maxDistance<=0),
                               colliders=cloth.sphereColliders.Length};
            previous=null;
            neutral=vertices;
            return;
        }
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
    // This branch uses the SDK driver. Exercise its binding and range manually,
    // independently of Unity Cloth. The probe uses rest-relative bone matrices.
    static void CheckWinter(SkinnedMeshRenderer skin) {
        var pivots = new Vector3[bones.Length];
        using (var r = new BinaryReader(File.OpenRead(Path.Combine(Dir,"pivots.bin")))) {
            for(int i=0;i<bones.Length;i++) {
                pivots[i]=new Vector3(r.ReadSingle(),r.ReadSingle(),r.ReadSingle());
                bones[i].position=pivots[i];
            }
        }
        mesh.bindposes=pivots.Select(p=>Matrix4x4.Translate(-p)).ToArray();
        var folder=AssetDatabase.GUIDToAssetPath(AssetDatabase.CreateFolder("Assets","Hem-"+Guid.NewGuid().ToString("N")));
        var baked=new Mesh();
        try {
            File.Copy(Path.Combine(Dir,"Garments.json"),folder+"/Garments.json");
            BPGarmentPhysics.Install(root,folder);
            var driver=skin.bones.Last();
            var pb=driver.GetComponent<VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBone>();
            if (!pb || pb.rootTransform!=driver || pb.radius<=0 || pb.colliders.Count!=2 ||
                pb.colliders.Any(c=>!c || c.radius<=0)) throw new Exception("Winter binding");
            var test=new Sample {count=mesh.vertexCount,colliders=pb.colliders.Count};
            var start=mesh.vertices;
            Vector3[] prev=null;
            for(int f=0; f<matrices.GetLength(0); f++) {
                for(int i=0;i<bones.Length;i++){
                    var m=matrices[f,i];
                    bones[i].SetPositionAndRotation(m.MultiplyPoint3x4(pivots[i]),m.rotation);
                }
                driver.localRotation=Quaternion.AngleAxis(pb.maxAngleX*Mathf.Sin(f*Mathf.PI/12f),Vector3.right);
                skin.BakeMesh(baked,false);
                var now=baked.vertices;
                if(now.Length!=test.count)throw new Exception("Winter vertex count");
                for(int k=0;k<now.Length;k++){
                    var v=now[k];
                    if(float.IsNaN(v.sqrMagnitude)||float.IsInfinity(v.sqrMagnitude))throw new Exception("Winter vertex");
                    if(prev!=null)test.maxStep=Mathf.Max(test.maxStep,Vector3.Distance(prev[k],v));
                    test.minY=Mathf.Min(test.minY,v.y);
                    if(v.y<0)test.below++;
                    test.maxOffset=Mathf.Max(test.maxOffset,Vector3.Distance(start[k],v));
                }
                prev=now;
                test.frames++;
            }
            if(test.maxOffset<.001f)throw new Exception("Winter mesh did not move");
            File.Copy(folder+"/GarmentCheck.json",Path.Combine(Dir,"GarmentCheck.json"),true);
            File.WriteAllText(Path.Combine(Dir,"metrics.json"),JsonUtility.ToJson(test));
        } finally {
            skin.sharedMesh=mesh;
            UnityEngine.Object.DestroyImmediate(baked);
            AssetDatabase.DeleteAsset(folder);
        }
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
            if(EditorApplication.timeSinceStartup-SessionState.GetFloat(Key+".time",0)>(Metrics?5400:180))throw new TimeoutException();
            if(!EditorApplication.isPlaying || !Application.isPlaying || last==Time.frameCount)return;
            last=Time.frameCount;
            if(bones==null){Setup();if(bones==null)return;}
            if(frame>=0){
                if(Metrics) {
                    Vector3[] now=cloth.vertices;
                    sample.frames++;
                    for(int k=0;k<now.Length;k++){
                        var v=now[k];
                        if(float.IsNaN(v.sqrMagnitude)||float.IsInfinity(v.sqrMagnitude))throw new Exception("Invalid particle");
                        sample.minY=Mathf.Min(sample.minY,v.y);
                        if(v.y<0)sample.below++;
                        if(previous!=null) {
                            float step=Vector3.Distance(previous[k],v);
                            sample.maxStep=Mathf.Max(sample.maxStep,step);
                            if(frame>=matrices.GetLength(0)+132)sample.residual=Mathf.Max(sample.residual,step);
                        }
                        if(frame>=matrices.GetLength(0)+132)
                            sample.maxOffset=Mathf.Max(sample.maxOffset,Vector3.Distance(v,neutral[k]));
                    }
                    previous=now;
                } else foreach(var v in cloth.vertices){
                    if(float.IsNaN(v.sqrMagnitude)||float.IsInfinity(v.sqrMagnitude))throw new Exception("Invalid particle");
                    writer.Write(-v.x);writer.Write(-v.z);writer.Write(v.y);
                }
            }
            if(++frame>=matrices.GetLength(0) + 144){
                Debug.Log("Bend finished "+frame);
                if(Metrics) File.WriteAllText(Path.Combine(Dir,"metrics.json"),JsonUtility.ToJson(sample));
                else writer.Close();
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
