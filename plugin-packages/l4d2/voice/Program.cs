using System;
using System.IO;
using System.Linq;
using CUE4Parse.FileProvider;
using CUE4Parse.Encryption.Aes;
using CUE4Parse.UE4.Versions;
using CUE4Parse.UE4.Objects.Core.Misc;

if (args.Length != 3) return 2;
using var provider = new DefaultFileProvider(args[0], SearchOption.TopDirectoryOnly, new VersionContainer(EGame.GAME_UE4_27), StringComparer.OrdinalIgnoreCase);
provider.Initialize();
provider.Mount();
var key=Console.ReadLine();
if(!string.IsNullOrWhiteSpace(key)) provider.SubmitKey(new FGuid(),new FAesKey(key));
var names = provider.Files.Keys.Where(p=>p.Contains("/WwiseAudio/",StringComparison.OrdinalIgnoreCase) && p.EndsWith(".uasset",StringComparison.OrdinalIgnoreCase)).ToArray();
Console.WriteLine($"Wwise entries {names.Length}");
if (names.Length==0) return 3;
if (!System.Text.RegularExpressions.Regex.IsMatch(args[2], "^AV[FM]0[1-6]$")) return 4;
var output = Directory.CreateDirectory(args[1]);
var media = names.Where(p=>p.Contains("/Localized/Japanese/Media/"))
    .Distinct().ToLookup(p=>Path.GetFileNameWithoutExtension(p));
var events = new[]{"Dmg_S","Dmg_M","Dmg_L","etc_Dead","etc_Dying","etc_Falldeath",
    "Versatile_Heal",
    "bls_Attack_S","bsk_Attack_S","mgc_Attack_S","rbl_Attack_S",
    "bls_Ult_01","bsk_Ult_01","mgc_Ult_01","rbl_Ult_01","sma_Ult_01",
    "bls_Ult_02","bsk_Ult_02","mgc_Ult_02","rbl_Ult_02"};
int written=0;
foreach(var evt in events) {
    var path=names.FirstOrDefault(p=>p.Contains("/Localized/Japanese/Events/Voice/") &&
        p.EndsWith("/Play_avt_vo_"+evt+".uasset",StringComparison.OrdinalIgnoreCase));
    if(path==null || !provider.TrySaveAsset(Path.ChangeExtension(path,"uexp"),out var bank)) continue;
    var ids=Resolve(bank,Hash(args[2])).Distinct().ToList();
    int count=0;
    foreach(var id in ids){
        var item=media[id.ToString()].FirstOrDefault();
        if(item==null) continue;
        foreach(var ext in new[]{"ubulk","uexp"}){
            if(!provider.TrySaveAsset(Path.ChangeExtension(item,ext),out var bytes)) continue;
            int start=bytes.AsSpan().IndexOf("RIFF"u8);
            if(start<0 || start+12>bytes.Length || !bytes.AsSpan(start+8,4).SequenceEqual("WAVE"u8)) continue;
            long length=8L+BitConverter.ToUInt32(bytes,start+4);
            if(length<44 || start+length>bytes.Length) continue;
            File.WriteAllBytes(Path.Combine(output.FullName,$"{evt}_{id}.wem"),bytes.AsSpan(start,(int)length));
            count++;
            break;
        }
    }
    Console.WriteLine($"{evt} {count}/{ids.Count}");
    written+=count;
}
return written>0?0:5;

static uint Hash(string text) {
    uint h=2166136261;
    foreach(char c in text.ToLowerInvariant()) h=unchecked(h*16777619u^c);
    return h;
}

// Wwise HIRC stores the twelve Voice switches, container links and media IDs
// as little-endian integers. Ignore unfamiliar banks instead of choosing a random voice.
static uint[] Resolve(byte[] data,uint voice) {
    int start=data.AsSpan().IndexOf("HIRC"u8);
    if(start<0 || start>data.Length-12) return [];
    int end=checked(start+8+BitConverter.ToInt32(data,start+4));
    if(end>data.Length) return [];
    var records=new System.Collections.Generic.Dictionary<uint,(int type,byte[] body)>();
    for(int pos=start+12;pos+9<=end;) {
        int size=BitConverter.ToInt32(data,pos+1);
        if(size<4 || size>end-pos-5) return [];
        records[BitConverter.ToUInt32(data,pos+5)]=(data[pos],data[(pos+9)..(pos+5+size)]);
        pos+=5+size;
    }
    var result=new System.Collections.Generic.List<uint>();
    foreach(var (type,body) in records.Values){
        if(type!=6) continue;
        int group=body.AsSpan().IndexOf(BitConverter.GetBytes(Hash("voice")));
        // Group ID, default switch ID, continuous flag, child list, switch map.
        // The default AVM01 ID occurs twice. Read only the map, not the default.
        if(group<0 || group>body.Length-13) continue;
        uint children=BitConverter.ToUInt32(body,group+9);
        if(children>(body.Length-group-13)/4) continue;
        int table=group+13+4*(int)children;
        if(table>body.Length-4) continue;
        uint switches=BitConverter.ToUInt32(body,table);
        int hit=-1;
        for(int cur=table+4; switches>0 && cur<=body.Length-8; switches--){
            uint count=BitConverter.ToUInt32(body,cur+4);
            if(count>(body.Length-cur-8)/4) break;
            if(BitConverter.ToUInt32(body,cur)==voice && count==1) { hit=cur; break; }
            cur+=8+(int)count*4;
        }
        if(hit<0) continue;
        uint child=BitConverter.ToUInt32(body,hit+8);
        if(!records.TryGetValue(child,out var entry)) continue;
        foreach(var (id,obj) in records){
            if(obj.type!=2 || obj.body.Length<9) continue;
            if(id==child || (entry.type==5 && entry.body.AsSpan().IndexOf(BitConverter.GetBytes(id))>=0
                    && obj.body.AsSpan().IndexOf(BitConverter.GetBytes(child))>=0))
                result.Add(BitConverter.ToUInt32(obj.body,5));
        }
    }
    return result.ToArray();
}
