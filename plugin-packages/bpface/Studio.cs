// Local adapter for XIAOYAO7412/BPFaceStudio. No upstream asset is bundled.
using System;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Windows.Forms;

static class Studio
{
    const string Origin = "https://raw.githubusercontent.com/XIAOYAO7412/BPFaceStudio/22b2f7519deec46f9c3a6a7408bbd349d6d496eb/BPFaceStudio-v0.2.2.unitypackage";
    const string Hash = "138da7b6366ca7475b19e36e254f9a61f016434de09975f26ff4ceadd79b25cc";
    const string OldId = "ae3993eb20b146e9a8898c45a46e379e";
    const string Id = "6d738f22d10a43ecaaf84bdc604089e1";
    const string Title = "BPFaceStudio 0.2.2  ·  衣橱适配版";

    // All locations refer to the verified original, never to generated text.
    // If an upstream edit is missing, duplicated or overlaps another, fail before writing.
    sealed class Edits
    {
        struct Edit { public int Length; public string Text; }
        readonly string source;
        readonly SortedDictionary<int, Edit> changes =
            new SortedDictionary<int, Edit>();

        public Edits(string original) { source = original; }

        public void Add(string label, string anchor, string replacement, int expected = 1)
        {
            int count = 0;
            int start = 0;
            while ((start = source.IndexOf(anchor, start, StringComparison.Ordinal)) >= 0)
            {
                if (changes.ContainsKey(start))
                    throw new InvalidDataException("面捕适配规则冲突：" + label);
                changes.Add(start, new Edit { Length = anchor.Length, Text = replacement });
                start += anchor.Length;
                count++;
            }
            if (count != expected)
                throw new InvalidDataException(String.Format("面捕适配失败：{0} 应匹配 {1} 处，实际 {2} 处。", label, expected, count));
        }

        public string Apply()
        {
            var output = new StringBuilder();
            int offset = 0;
            foreach (var change in changes)
            {
                if (change.Key < offset)
                    throw new InvalidDataException("面捕适配规则重叠。");
                output.Append(source, offset, change.Key - offset);
                output.Append(change.Value.Text);
                offset = change.Key + change.Value.Length;
            }
            return output.Append(source, offset, source.Length - offset).ToString();
        }
    }

    static string Adapt(string source)
    {
        var edits = new Edits(source);
        edits.Add("工作台类名", "BPExpressionStudio09", "BPStudioFaceTracking", 2);
        edits.Add("菜单标题", "面捕工作台 v0.2.2", "面捕工作台（衣橱适配版）", 3);
        edits.Add("启用状态", "static D Selected()", "bool optIn;\r\n    static D Selected()");
        edits.Add("启用选项", "using(new EditorGUI.DisabledScope(!mesh",
            "optIn=EditorGUILayout.ToggleLeft(\"启用面捕（仅独立副本）\",optIn);\r\n        using(new EditorGUI.DisabledScope(!optIn || !mesh");
        // Only the region classifier sees translated coordinates.
        edits.Add("口部参考点", "var regions=new Regions(m);",
            "Must(!write || optIn,\"请先勾选启用面捕。\");\r\n" +
            "            int joint=Array.FindIndex(sk.bones,b=>b && b.name==\"mouth_root\");\r\n" +
            "            float z=joint>=0 && joint<m.bindposes.Length ? m.bindposes[joint].inverse.MultiplyPoint3x4(Vector3.zero).z : 1.4355f;\r\n" +
            "            var regions=new Regions(m,1.4355f-z);");
        edits.Add("分区参数", "public Regions(Mesh m)", "public Regions(Mesh m,float shiftZ)");
        edits.Add("分区坐标", "v=m.vertices;count=v.Length;", "v=m.vertices;count=v.Length;\r\n            for(int i=0;i<count;i++)v[i].z+=shiftZ;");
        edits.Add("场景切换", "if(original.isLoaded)SceneManager.SetActiveScene(original);",
            "if(!done && original.isLoaded)SceneManager.SetActiveScene(original);\r\n" +
            "            if(done && original==source.gameObject.scene && !original.isDirty && original.path!=\"\" && original.GetRootGameObjects().SelectMany(o=>o.GetComponentsInChildren<D>(true)).Count()==1)EditorSceneManager.CloseScene(original,true);");
        return edits.Apply();
    }

    static string Digest(byte[] input)
    {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "").ToLowerInvariant();
    }

    // Repack the four entries of this exact, verified tar. A separate GUID,
    // filename and menu let the unmodified upstream workbench coexist.
    static byte[] Package(byte[] data)
    {
        if (Digest(data) != Hash)
            throw new InvalidDataException("请使用作者原始 BPFaceStudio-v0.2.2.unitypackage，校验未通过。");
        var raw = new MemoryStream();
        using (var input = new GZipStream(new MemoryStream(data), CompressionMode.Decompress))
            input.CopyTo(raw);
        raw.Position = 0;
        var compressed = new MemoryStream();
        using (var output = new GZipStream(compressed, CompressionMode.Compress, true))
        using (var reader = new BinaryReader(raw))
        {
            for (int i=0;i<4;i++)
            {
                var header = reader.ReadBytes(512);
                var name = Encoding.ASCII.GetString(header,0,100).TrimEnd('\0');
                int size = Convert.ToInt32(Encoding.ASCII.GetString(header,124,12).TrimEnd('\0',' '),8);
                var body = reader.ReadBytes(size);
                raw.Position += (512-size%512)%512;
                Encoding.ASCII.GetBytes(Id).CopyTo(header,0);
                if (name == OldId+"/asset")
                {
                    body = Encoding.UTF8.GetBytes(Adapt(Encoding.UTF8.GetString(body)));
                    if (Digest(body) != "02d484ae7c5df7cf0a639589b61bb52ca7012e0974275dfe48610620ab2cbe79")
                        throw new InvalidDataException("面捕适配脚本与已验证版本不一致。");
                }
                if (name == OldId+"/asset.meta")
                {
                    var meta = new Edits(Encoding.UTF8.GetString(body));
                    meta.Add("脚本 GUID", OldId, Id);
                    body = Encoding.UTF8.GetBytes(meta.Apply());
                }
                if (name == OldId+"/pathname")
                    body = Encoding.UTF8.GetBytes("Assets/Editor/BPStudioFaceTracking.cs");
                Encoding.ASCII.GetBytes(Convert.ToString(body.Length,8).PadLeft(11,'0')+"\0").CopyTo(header,124);
                for (int j=148;j<156;j++) header[j]=32;
                int sum=0;
                foreach(byte b in header) sum+=b;
                Encoding.ASCII.GetBytes(Convert.ToString(sum,8).PadLeft(6,'0')+"\0 ").CopyTo(header,148);
                output.Write(header,0,512);
                output.Write(body,0,body.Length);
                var padding = new byte[(512-body.Length%512)%512];
                output.Write(padding,0,padding.Length);
            }
            output.Write(new byte[1024],0,1024);
        }
        // Unity 2022 expects the gzip header to include the intermediate name.
        var bytes=compressed.ToArray();
        bytes[3]=8;
        var file=new MemoryStream();
        file.Write(bytes,0,10);
        var label=Encoding.ASCII.GetBytes("archtemp.tar\0");
        file.Write(label,0,label.Length);
        file.Write(bytes,10,bytes.Length-10);
        return file.ToArray();
    }

    static byte[] Download()
    {
        ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
        var request=WebRequest.CreateHttp(Origin);
        request.Timeout=request.ReadWriteTimeout=30000;
        using(var response=request.GetResponse())
        using(var stream=response.GetResponseStream())
        {
            var data=new byte[12235];
            int count=0;
            while(count<data.Length)
            {
                int n=stream.Read(data,count,data.Length-count);
                if(n==0)throw new EndOfStreamException();
                count+=n;
            }
            if(stream.ReadByte()!=-1)throw new InvalidDataException("下载包大小不符。");
            return data;
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        bool batch=args.Length==2;
        try
        {
            byte[] data;
            string dest;
            if(batch)
            {
                data=args[0]=="--download" ? Download() : File.ReadAllBytes(args[0]);
                dest=args[1];
            }
            else
            {
                var answer=MessageBox.Show("下载并适配 XIAOYAO7412 的 BPFaceStudio 0.2.2？\n\n「是」从 GitHub 下载\n「否」选择已下载的原版包\n\n适配包供 Unity 导入，默认关闭面捕。普通角色和导出包保持原样。",Title,MessageBoxButtons.YesNoCancel,MessageBoxIcon.Question);
                if(answer==DialogResult.Cancel)return 0;
                if(answer==DialogResult.Yes) data=Download();
                else using(var pick=new OpenFileDialog {Filter="BPFaceStudio 0.2.2|*.unitypackage"})
                {
                    if(pick.ShowDialog()!=DialogResult.OK)return 0;
                    data=File.ReadAllBytes(pick.FileName);
                }
                using(var save=new SaveFileDialog {FileName="BPFaceStudio-0.2.2-Studio.unitypackage",Filter="Unity|*.unitypackage",OverwritePrompt=false})
                {
                    if(save.ShowDialog()!=DialogResult.OK)return 0;
                    dest=save.FileName;
                }
            }
            var patched=Package(data);
            using(var file=new FileStream(dest,FileMode.CreateNew,FileAccess.Write))
                file.Write(patched,0,patched.Length);
            if(!batch)
            {
                MessageBox.Show("在 Unity 里导入适配包，打开普通角色并选中根节点。\n\nTools → BP Character Studio → 面捕工作台（衣橱适配版）\n\n检查绑定后勾选「启用面捕」，生成独立场景。需要外部面捕信号。",Title);
                System.Diagnostics.Process.Start("explorer.exe","/select,\""+dest+"\"");
            }
            return 0;
        }
        catch(Exception e)
        {
            if(!batch)MessageBox.Show(e.Message,Title,MessageBoxButtons.OK,MessageBoxIcon.Warning);
            return 1;
        }
    }
}
