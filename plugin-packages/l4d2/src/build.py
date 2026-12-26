"""BP L4D2 Studio. Run with Blender's bundled standalone Python via build.cmd."""
import argparse
from datetime import datetime
import json
import hashlib
import re
import os
from pathlib import Path
import shutil
import struct
import subprocess
from worker import run_tool
import sys
import tempfile
import zlib

import numpy as np

import actions
import arms
import motion
import portraits
from source import ROLES, prepare, write_mesh, fit, humanoid, body_frame
from audio import build_voice, voice_code, reaction
from stock import read_files

VERSION='1.0.0-rc.4'
ROOT=Path(__file__).resolve().parents[1]
GAME=Path(os.environ['L4D2_ROOT'])
BIN=GAME/'bin'
BLENDER=Path(os.environ['BP_BLENDER'])
KIT=GAME/'sdk_content/Starter_Kits.zip'


def progress(percent, text):
    print(f"{percent}%  {text}",flush=True)


def run(folder,command,label,timeout=420):
    log=folder/(label+'.log')
    with log.open('wb') as out:
        proc=run_tool(command,cwd=folder,stdout=out,stderr=subprocess.STDOUT,timeout=timeout)
    if proc.returncode:
        lines=log.read_bytes().decode('utf8','replace').splitlines()
        cause=[s for s in lines if 'ERROR:' in s or 'Error:' in s or 'Exception:' in s]
        raise RuntimeError(label+" 失败\n"+'\n'.join(cause[:3] or lines[-6:]))
    return log


def validate_payload(addon,role,voice):
    groups=voice.get('actions') if isinstance(voice,dict) else None
    scripts={}
    required=set()
    if groups:
        slot=ROLES[role]
        scripts=actions.scripts(slot,groups)
        required=set(actions.originals_all(GAME,slot)) | actions.allowed_actions(slot,groups) | set(scripts)
    speaker='teengirl' if role=='Zoey' else ROLES[role]
    reactions=Path('sound/player/survivor/voice')/speaker
    for item in addon.rglob('*'):
        if not item.is_file():
            continue
        rel=item.relative_to(addon)
        if rel.as_posix()=='addoninfo.txt':
            continue
        if groups and rel.parts[0] in ('sound','scripts'):
            allowed=rel in required and (rel not in scripts or item.read_bytes()==scripts[rel])
            required.discard(rel)
        elif rel.parts[0]=='sound':
            allowed=voice and rel.parent==reactions and reaction(rel.name,True)
        else:
            allowed=(rel.parts[0]=='models' and rel.suffix in ('.mdl','.vvd','.vtx','.phy') or
                     rel.parts[0]=='materials' and rel.suffix in ('.vtf','.vmt'))
        if not allowed:
            raise ValueError('拒绝打包非目标资源 '+rel.as_posix())


    if required:
        raise ValueError('缺少语音或事件文件 '+str(len(required)))


def package(folder, addon, dest, role, voice=False):
    validate_payload(addon,role,voice)
    title=f'BP Studio - {role} Survivor'+(' + Voice' if voice else '')
    flags=' "addonContent_Survivor" "1"\n'
    if voice:
        flags+=' "addonContent_Sound" "1"\n'
    (addon/'addoninfo.txt').write_text(
        f'"AddonInfo"\n{{\n "addonSteamAppID" "550"\n "addonTitle" "{title}"\n'
        f' "addonVersion" "{VERSION}"\n "addonAuthor" "BP L4D2 Studio"\n{flags}}}\n',encoding='ascii')
    run(folder,[BIN/'vpk.exe',addon.name],addon.name+'-pack')
    target=addon.with_suffix('.vpk')
    run(folder,[BIN/'vpk.exe','l',target],addon.name+'-list')
    # Verify every single-file VPK entry, including preloaded bytes and CRC.
    data=target.read_bytes()
    sig,version,size=struct.unpack_from('<III',data)
    if sig!=0x55aa1234 or version not in (1,2):
        raise ValueError('VPK 文件头无效')
    pos=12 if version==1 else 28
    start=pos+size
    def word():
        nonlocal pos
        end=data.index(b'\0',pos,start)
        name=data[pos:end].decode('ascii')
        pos=end+1
        return name
    expected={p.relative_to(addon).as_posix().lower() for p in addon.rglob('*') if p.is_file()}
    while ext:=word():
        while path:=word():
            while name:=word():
                crc,preload,archive,offset,length,term=struct.unpack_from('<IHHIIH',data,pos)
                pos+=18
                file=(('' if path==' ' else path+'/')+name+'.'+ext).lower()
                content=data[pos:pos+preload]+data[start+offset:start+offset+length]
                if (archive!=0x7fff or term!=65535 or zlib.crc32(content)!=crc or
                        file not in expected or content!=(addon/file).read_bytes()):
                    raise ValueError('VPK 校验失败 '+file)
                pos+=preload
                expected.remove(file)
    if expected or pos!=start:
        raise ValueError('打包缺少文件 '+str(expected))
    # Publish only complete archives, including when the optional voice job fails.
    target.replace(dest)


def materials(folder, addon, slot, kinds):
    textures=addon/'materials/models/bpl4d2'/slot
    textures.mkdir(parents=True)
    (folder/'atlas.txt').write_text('nomip 0\nnolod 0\n',encoding='ascii')
    run(folder,[BIN/'vtex.exe','-nopause','-nop4','-game',folder/'game',
                '-outdir',textures,folder/'atlas.tga'],'vtex')
    (textures/'atlas.pwl.vtf').unlink(missing_ok=True)
    raw=(textures/'atlas.vtf').read_bytes()
    if raw[:4]!=b'VTF\0' or raw[56]<2:
        raise ValueError('VTF 贴图或 mipmap 生成失败')
    if 'ink' in kinds:
        # A tiny opaque swatch avoids sampling the colour atlas on the
        # inverted head shell. Default backface culling is essential.
        header=struct.pack('<BBB5xHHHHBB',0,0,2,0,0,16,16,24,32)
        (folder/'ink.tga').write_bytes(header+bytes((47,29,30))*256)
        (folder/'ink.txt').write_text('nomip 1\nnolod 1\nnocompress 1\n',encoding='ascii')
        run(folder,[BIN/'vtex.exe','-nopause','-nop4','-game',folder/'game',
                    '-outdir',textures,folder/'ink.tga'],'ink')
        (textures/'ink.pwl.vtf').unlink(missing_ok=True)
        if (textures/'ink.vtf').read_bytes()[:4]!=b'VTF\0':
            raise ValueError('描边纹理生成失败')
    for kind in kinds:
        if kind=='ink':
            (textures/'ink.vmt').write_text(
                '"UnlitGeneric"\n{\n "$model" "1"\n'+f' "$basetexture" "models/bpl4d2/{slot}/ink"\n'+'}\n',
                encoding='ascii')
            continue
        extra={'body':'','cutout':' "$alphatest" "1"\n "$alphatestreference" "0.42"\n "$nocull" "1"\n',
               'glass':' "$translucent" "1"\n "$nocull" "1"\n'}[kind]
        vmt=('"VertexLitGeneric"\n{\n'+f' "$basetexture" "models/bpl4d2/{slot}/atlas"\n'
             ' "$halflambert" "1"\n'+extra+'}\n')
        (textures/(kind+'.vmt')).write_text(vmt,encoding='ascii')
    return dict(size=struct.unpack_from('<HH',raw,16),mips=raw[56],materials=kinds,
                atlas_bytes=len(raw),texture_format={13:'DXT1',15:'DXT5'}.get(struct.unpack_from('<I',raw,52)[0],'other'))


def compile_model(folder,role,adjust_clothing=True):
    bones=prepare(KIT,role,folder)
    game=folder/'game'
    game.mkdir()
    shutil.copyfile(GAME/'left4dead2/gameinfo.txt',game/'gameinfo.txt')
    kinds=set()
    for level in range(3):
        with np.load(folder/f'mesh{level}.npz') as archive:
            data=dict(archive)
        fitted=fit(data,bones,adjust_clothing)
        kinds.update(write_mesh(folder/f'model{level}.smd',data,bones,*fitted))
        if level==0:
            src=dict(zip(data['names'],data['joints']))
            dst={key:bones[value][3][:3,3] for key,value in humanoid().items() if key in src}
            scale,rot,_=body_frame(src,dst)
            body_fit=dict(uniform_scale=scale,relative_to_hip_scale=scale*src['Hips'][2]/dst['Hips'][2],
                          pitch_degrees=float(np.degrees(np.arctan2(rot[2,1],rot[2,2]))))
            (folder/'proportions.json').write_text(json.dumps(body_fit),encoding='utf8')
            progress(41,'检查跨步、下蹲、前伸和屈肘抬膝时的衣物交叉')
            variants,report=motion.evaluate(data,bones,fitted)
            (folder/'motion.json').write_text(json.dumps(report),encoding='utf8')
            np.savez(folder/'preview.npz',xyz=variants.pop('bind'),**variants,faces=data['faces'],uv=data['uv'],
                     slots=data['slots'],eye_vertices=data['eye_vertices'])
    progress(48,'使用 L4D2 官方工具编译模型和碰撞')
    run(folder,[BIN/'studiomdl.exe','-game',game,'-nop4','survivor.qc'],'compile')
    return sorted(kinds)


def icon_textures(folder, addon, role):
    names=portraits.names(role,ROLES[role])
    target=addon/'materials/vgui'
    target.mkdir(parents=True)
    temp=folder/'icons'
    temp.mkdir()
    for key in names:
        flags='nomip 1\nnolod 1\nnonice 1\n'
        if key=='incap':
            flags+='nocompress 1\n'
        (folder/(key+'.txt')).write_text(flags,encoding='ascii')
    run(folder,[BIN/'vtex.exe','-nopause','-nop4','-game',folder/'game','-outdir',temp,
                *(folder/(k+'.tga') for k in names)],'portraits')
    entries={}
    for key,name in names.items():
        file=temp/(key+'.vtf')
        header=file.read_bytes()[:64]
        if (header[:4]!=b'VTF\0' or struct.unpack_from('<HH',header,16)!=portraits.SIZES[key]
                or (struct.unpack_from('<I',header,20)[0] & 768)!=768):
            raise ValueError('头像尺寸或纹理标志不匹配 '+name)
        if key=='incap' and not struct.unpack_from('<I',header,20)[0]&0x3000:
            raise ValueError('倒地头像丢失透明通道')
        dest=target/(name+'.vtf')
        shutil.copyfile(file,dest)
        entries[key]=dest.relative_to(addon).as_posix()
    return entries


def check_role(game,role,mdl):
    """Catch a valid compiled mesh linked to the wrong animation set."""
    path='models/survivors/survivor_'+ROLES[role]+'.mdl'
    original=read_files(game,[path])[path]
    def links(data):
        return sorted(set(p.decode('ascii') for p in re.findall(
            rb'models/survivors/(?:anim|gestures)_[a-z0-9_]+\.mdl',data.lower().replace(b'\\',b'/'))))
    expected=links(original)
    if not expected or expected!=links(mdl):
        raise ValueError('角色动作引用与原版不一致 '+role)
    return expected


def stage_model(folder,role,kinds,icons=True,first_person=None):
    slot=ROLES[role]
    addon=folder/'model'
    models=addon/'models/survivors'
    models.mkdir(parents=True)
    prefix='survivor_'+slot
    for ext in ['mdl','phy','dx90.vtx','vvd']:
        file=folder/'game/models/survivors'/(prefix+'.'+ext)
        if not file.stat().st_size:
            raise ValueError("模型文件为空")
        shutil.copy2(file,models)
    mdl=(models/(prefix+'.mdl')).read_bytes()
    vvd=(models/(prefix+'.vvd')).read_bytes()
    if mdl[:4]!=b'IDST' or vvd[:4]!=b'IDSV' or mdl[8:12]!=vvd[8:12] or struct.unpack_from('<I',vvd,12)[0]!=3:
        raise ValueError("编译模型或 LOD 校验失败")
    if (models/(prefix+'.dx90.vtx')).read_bytes()[16:20]!=mdl[8:12] or (models/(prefix+'.phy')).read_bytes()[12:16]!=mdl[8:12]:
        raise ValueError('模型与网格、碰撞文件的版本不一致')
    if first_person:
        arms.include(folder,addon,first_person)
        kinds=sorted(set(kinds).union(first_person['materials']))
    info=materials(folder,addon,slot,kinds)
    info['animations']=check_role(GAME,role,mdl)
    info['arms']=first_person
    info["portraits"]=icon_textures(folder,addon,role) if icons else {}
    info.update(bones=struct.unpack_from('<I',mdl,156)[0],lod_vertices=struct.unpack_from('<3I',vvd,16))
    info['ui_texture_bytes']=sum((addon/path).stat().st_size for path in info['portraits'].values())
    info['mesh_bytes']=sum(f.stat().st_size for f in (addon/'models').rglob('*') if f.is_file())
    return info


def blender(folder,script,*args,blend=None):
    command=[BLENDER,'--factory-startup','-b','--disable-autoexec']
    if blend:
        command.append(blend)
    run(folder,[*command,'--python-exit-code','1','-P',ROOT/'src'/(script+'.py'),
                '--',folder,*args],script,timeout=1200)


def build(args):
    outroot=ROOT/'output'
    outroot.mkdir(exist_ok=True)
    (ROOT/'work').mkdir(exist_ok=True)
    dest=outroot/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'-'+args.role)
    with tempfile.TemporaryDirectory(prefix='job-',dir=ROOT/'work') as d:
        stage=Path(d)
        out=stage/'result'
        out.mkdir()
        meta=build_model(args,stage,out)
        meta.update(version=VERSION,slot=ROLES[args.role])
        meta['sha256']={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(out.glob('*.vpk'))}
        (out/'report.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf8')
        out.rename(dest)
    progress(100,str(dest))
    return 2 if 'audio_error' in meta else 0


def build_model(args,stage,out):
    blend=args.blend.resolve()
    if blend.suffix.lower()!='.blend' or not blend.is_file():
        raise ValueError("请选择已有的 .blend 文件")
    for p in (BLENDER,KIT,GAME/'left4dead2/gameinfo.txt',*(BIN/(n+'.exe') for n in ['studiomdl','vtex','vpk'])):
        if not p.is_file():
            raise FileNotFoundError(str(p))
    progress(5,'读取模型、恢复绑定姿势并烘焙图集')
    hands=['hands'] if args.arms and args.quality=='high' else []
    blender(stage,'bake',args.quality,args.style,*hands,blend=blend)
    meta=json.loads((stage/'mesh.json').read_text())
    meta.update(role=args.role,quality=args.quality,source=blend.name)
    progress(36,'适配 '+args.role+' 骨架和三档 LOD')
    retries=('compact','low',None)
    if args.quality=='high':
        retries=('tight',None) if meta['compact_mesh'] else ('compact','tight',None)
    for retry in retries:
        try:
            kinds=compile_model(stage,args.role,args.clothing)
            break
        except RuntimeError as exc:
            if not retry or args.quality=='low' or 'too many verts' not in str(exc).lower():
                raise
            # High detail always retains its atlas and separate hand geometry.
            quality='low' if retry=='low' else args.quality
            progress(38,'顶点超限，保留贴图精度并精简模型' if retry!='low' else '顶点仍超限，切换轻量模式')
            stage=stage/retry
            stage.mkdir()
            blender(stage,'bake',quality,args.style,retry,*hands,blend=blend)
            meta=json.loads((stage/'mesh.json').read_text())
            meta.update(role=args.role,quality=quality,requested_quality=args.quality,source=blend.name)
    meta['clothing_adjusted']=args.clothing
    meta['body_fit']=json.loads((stage/'proportions.json').read_text(encoding='utf8'))
    meta['pose_checks']=json.loads((stage/'motion.json').read_text(encoding='utf8'))
    first_person=None
    if args.arms:
        progress(58,'适配第一人称手臂和手指')
        first_person=arms.compile_arms(GAME,stage,args.role,BIN/'studiomdl.exe',run,
                                       high=meta['quality']=='high')
    progress(65,'生成角色与头像预览' if args.icons else '生成角色预览')
    blender(stage,'preview',out/'preview.png','icons' if args.icons else 'model',*(['arms'] if first_person else []),
            *(['detail'] if first_person and first_person['high_detail'] else []))
    progress(72,'转换材质并验证角色资源')
    meta['model']=stage_model(stage,args.role,kinds,args.icons,first_person)
    meta['audio']=None
    if args.voice!='off':
        progress(82,'本地解析语音事件并匹配原版采样长度')
        try:
            # Keep incomplete audio isolated until all checks have passed.
            audio=stage/'audio'
            stats=build_voice(GAME,ROLES[args.role],stage/'bank',audio,voice_code(meta,args.voice),
                              args.friendly_fire,args.voice_gain,not args.keep_original)
            validate_payload(audio,args.role,stats)
            for name in ('sound','scripts'):
                if (audio/name).exists():
                    (audio/name).rename(stage/'model'/name)
            meta['audio']=dict(stats,integrated=True)
        except Exception as exc:
            for name in ('sound','scripts'):
                path=stage/'model'/name
                if path.exists():
                    shutil.rmtree(path)
            meta['audio_error']=str(exc)
            print('语音失败，已保留模型包。'+str(exc),flush=True)
    progress(96,'合并并逐项校验角色 VPK')
    output=out/('BP-'+args.role+'.vpk')
    package(stage,stage/'model',output,args.role,meta['audio'])
    meta['model']['vpk_bytes']=output.stat().st_size
    return meta


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('blend',type=Path)
    parser.add_argument('--keep-original',action='store_true',help='保留对白，仅替换反应，不加入动作脚本')
    parser.add_argument('--friendly-fire',action='store_true',help='用受击短音替换队友误伤抱怨')
    parser.add_argument('--voice-gain',type=int,choices=[0,8,12],default=8,help='反应语音增益（dB），自动限制峰值')
    parser.add_argument('--role',choices=list(ROLES),default='Zoey')
    parser.add_argument('--quality',choices=['low','balanced','high'],default='balanced')
    parser.add_argument('--style',choices=['toon','base'],default='toon')
    parser.add_argument('--no-clothing-fit',dest='clothing',action='store_false')
    parser.add_argument('--no-arms',dest='arms',action='store_false')
    parser.add_argument('--no-icons',dest='icons',action='store_false')
    parser.add_argument('--voice',default='auto',choices=['auto','off']+[f'AV{g}0{i}' for g in 'FM' for i in range(1,7)])
    args=parser.parse_args()
    try:
        sys.exit(build(args))
    except Exception as exc:
        print("导出失败 "+str(exc),file=sys.stderr)
        sys.exit(1)
