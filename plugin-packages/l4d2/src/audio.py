"""Replace a conservative subset of survivor reactions. Leave conversations untouched."""
from collections import defaultdict
from pathlib import Path
import os
import json
import re
import subprocess
from worker import run_tool
import wave
import numpy as np
import actions

ROOT = Path(__file__).resolve().parents[1]
EVENTS = {"hurtminor":"Dmg_S","hurtmajor":"Dmg_M","hurtcritical":"Dmg_L",
          "incapacitatedinjury":"Dmg_L","incapacitatedinitial":"etc_Dying",
          "dying":"etc_Dying","deathscream":"etc_Dead","fall":"etc_Falldeath"}


def voice_code(meta, requested):
    if requested != "auto":
        if not re.fullmatch("AV[FM]0[1-6]",requested):
            raise ValueError("语音编号无效")
        return requested
    index = meta["voice_id"]
    if index not in range(6) or meta["gender"] not in (0,1):
        raise ValueError("无法识别音色，请手动选择")
    return "AV%s%02d"%("F" if meta["gender"]==1 else "M",index+1)


def local_game_config():
    """Use the selected installation and its local FModel configuration."""
    directory = os.getenv("BP_PAK_DIR")
    if not directory or not Path(directory).is_dir():
        raise ValueError("请在路径设置中选择蓝色协议 Paks 目录")
    folder = Path(directory).resolve()
    token = os.getenv("BP_CHARACTER_KEY")
    settings = Path(os.getenv("APPDATA", "")) / "FModel/AppSettings.json"
    if not token and settings.is_file():
        entries = json.loads(settings.read_text(encoding="utf-8-sig")).get("PerDirectory") or {}
        for name, entry in entries.items():
            if Path(name) == folder:
                token = (entry.get("AesKeys") or {}).get("mainKey")
                break
    if not token or not re.fullmatch(r"(?:0[xX])?[a-fA-F0-9]{64}", token):
        raise ValueError("请检查所选游戏目录的 FModel 配置或 BP_CHARACTER_KEY")
    return folder, "0x" + token[-64:]


def extract(folder, code):
    pak_dir, token = local_game_config()
    helper=ROOT/'voice/bin/Release/net10.0/BPVoice.dll'
    if not helper.exists():
        raise FileNotFoundError("请先运行 setup-voice.cmd 安装语音组件")
    r=run_tool(["dotnet",helper,pak_dir,folder,code],input=token+"\n",text=True,
                     stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=180)
    if r.returncode:
        raise RuntimeError(f"未能定位 {code} 的日语资源，检查游戏包版本和本机 FModel 配置")
    print(r.stdout.strip(),flush=True)


def fmt(path):
    with wave.open(str(path),'rb') as wav:
        return wav.getframerate(),wav.getnchannels(),wav.getsampwidth(),wav.getnframes()


def reaction(filename,friendly_fire=False):
    m=re.fullmatch(r'([a-z]+)\d+\.wav',filename)
    if m and m[1] in EVENTS:
        return EVENTS[m[1]]
    if friendly_fire and re.fullmatch(r'(?:[a-z]+_)?friendlyfire[a-z0-9_]*\d+\.wav',filename):
        return 'Dmg_S'


def originals(game, slot, friendly_fire=False):
    speaker = 'teengirl' if slot=='teenangst' else slot
    relative=Path('sound/player/survivor/voice')/speaker
    seen=set()
    for layer in ['update','left4dead2_dlc3','left4dead2_dlc2','left4dead2_dlc1','left4dead2']:
        for path in sorted((game/layer/relative).glob("*.wav")):
            key=path.name.lower()
            event=reaction(key,friendly_fire)
            if key not in seen and event:
                seen.add(key)
                yield path, relative/key, event


def check_pcm(path,expected):
    """Reject an incomplete or silent replacement even if the WAV header looks valid."""
    if fmt(path)!=expected:
        raise ValueError("语音长度或格式不匹配 "+path.name)
    _,channels,width,n=expected
    with wave.open(str(path),'rb') as wav:
        data=wav.readframes(n)
    if len(data)!=n*channels*width or width!=2:
        raise ValueError("语音数据不完整 "+path.name)
    samples=np.frombuffer(data,dtype='<i2').astype(np.int32)
    if not samples.size or not np.any(samples):
        raise ValueError("语音为空 "+path.name)
    return int(np.max(np.abs(samples)))


def trim_padding(path):
    """Trim only quiet margins and preserve room for consonants and reverb."""
    rate,channels,width,n=fmt(path)
    if width!=2 or channels<1 or not n or rate<=0:
        return None
    with wave.open(str(path),'rb') as wav:
        pcm=wav.readframes(n)
    if len(pcm)!=2*n*channels:
        return None
    level=np.abs(np.frombuffer(pcm,dtype='<i2').reshape(n,channels).astype(np.int32)).max(1)
    active=np.flatnonzero(level>max(12,level.max()*.001))
    if not len(active):
        return None
    start=max(0,int(active[0])-round(.025*rate))
    end=min(n,int(active[-1])+1+round(.065*rate))
    if start or end<n:
        with wave.open(str(path),'wb') as wav:
            wav.setparams((channels,width,rate,0,'NONE','not compressed'))
            wav.writeframes(pcm[start*channels*2:end*channels*2])
    return (end-start)/rate,n/rate


def short_reaction(options,duration,usage):
    """Find a loud onset with a quiet release. Only used for short nonverbal hits."""
    if duration<.12:
        return None
    best=None
    for _,wav,_ in options:
        with wave.open(str(wav),'rb') as stream:
            rate=stream.getframerate()
            block=max(1,round(rate*.005))
            pcm=np.frombuffer(stream.readframes(stream.getnframes()),'<i2').astype(float)
            pcm=pcm.reshape(-1,stream.getnchannels()).mean(1)
        length=len(pcm)//block
        if length<2:
            continue
        power=(pcm[:length*block].reshape(-1,block)**2).mean(1)
        peak=power.max()
        if peak<100:
            continue
        onset=int(np.flatnonzero(power>peak*.04)[0])
        start=max(0,onset-5)
        limit=min(length,start+int(duration*rate/block*1.16))
        first=start+int(duration*rate/block*.74)
        if first>=limit or onset>=first:
            continue
        # Prefer a natural pause over a hard cut through the next syllable.
        tail=np.convolve(power/peak,np.ones(5)/5,mode='same')
        end=first+int(np.argmin(tail[first:limit]))
        score=tail[end]+.15*usage[wav]-.2*power[start:end].sum()/power.sum()
        if best is None or score<best[0]:
            best=(score,wav,start*block/rate,(end-start)*block/rate)
    return best[1:] if best else None


def balance_hit(path,reference):
    """Match the original reaction level within 6 dB and leave peak headroom."""
    def read(p):
        with wave.open(str(p),'rb') as stream:
            return np.frombuffer(stream.readframes(stream.getnframes()),'<i2').astype(float)
    pcm=read(path)
    stock=read(reference)
    if not len(pcm) or len(stock)!=len(pcm) or not np.any(pcm):
        return
    gain=np.clip(np.linalg.norm(stock)/np.linalg.norm(pcm),1.,2.)
    gain=min(gain,28000/np.abs(pcm).max())
    if gain!=1:
        params=fmt(path)
        with wave.open(str(path),'wb') as stream:
            rate,channels,width,n=params
            stream.setparams((channels,width,rate,n,'NONE','not compressed'))
            stream.writeframes(np.rint(pcm*gain).astype('<i2').tobytes())


def amplify(path,db):
    """Apply offline gain with lookahead and a slow release. No sample delay."""
    if db==0:
        return
    with wave.open(str(path),'rb') as stream:
        params=stream.getparams()
        pcm=np.frombuffer(stream.readframes(stream.getnframes()),'<i2').astype(float)
    if not len(pcm):
        return
    block=max(1,round(.005*params.framerate))
    peaks=np.maximum.reduceat(np.abs(pcm),np.arange(0,len(pcm),block))
    limit=np.minimum(10**(db/20),30000/np.maximum(1.,peaks))
    # Both endpoints of each linear span are safe for that entire block.
    levels=np.minimum(np.r_[limit[0],limit],np.r_[limit,limit[-1]])
    release=1-np.exp(-block/(.065*params.framerate))
    for i in range(1,len(levels)):
        if levels[i]>levels[i-1]:
            levels[i]=levels[i-1]+release*(levels[i]-levels[i-1])
    pcm*=np.interp(np.arange(len(pcm)),np.arange(len(levels))*block,levels)
    with wave.open(str(path),'wb') as stream:
        stream.setparams(params)
        stream.writeframes(np.rint(pcm).astype('<i2').tobytes())


def build_voice(game, slot, folder, addon, code, friendly_fire=False, gain_db=8, full=True):
    extract(folder,code)
    entries=defaultdict(list)
    for src in sorted(folder.glob("*.wem")):
        event=src.stem.rsplit('_',1)[0]
        if event not in EVENTS.values() and not (full and event in actions.ACTION_EVENTS):
            continue
        wav=src.with_suffix('.wav')
        run_tool(["vgmstream-cli.exe","-o",wav,src],check=True,stdout=subprocess.DEVNULL,timeout=20)
        lengths=trim_padding(wav)
        if lengths:
            entries[event].append((lengths[0],wav,lengths[1]))
    usage=defaultdict(int)
    converted=defaultdict(int)
    skipped=[]
    peaks=[]
    reasons=defaultdict(list)
    recovered=0
    shortened=[]
    coverage={}
    def keep(src,reason):
        skipped.append(src.name)
        reasons[reason].append(src.name)
    for src,rel,event in originals(game,slot,friendly_fire):
        group='friendlyfire' if 'friendlyfire' in rel.name else re.sub(r'\d+$','',rel.stem)
        tally=coverage.setdefault(group,dict(total=0,replaced=0))
        tally['total']+=1
        try:
            rate,channels,width,n=fmt(src)
        except (wave.Error,EOFError):
            keep(src,'invalid_wav')
            continue
        if width!=2 or channels!=1 or n<=0 or rate<=0:
            keep(src,'unsupported_format')
            continue
        duration=n/rate
        options=[item for item in entries[event] if item[0]<=duration*1.33]
        start=0.
        if options:
            recovered+=int(all(item[2]>duration*1.33 for item in entries[event]))
            length,wav,_=min(options,key=lambda it:abs(it[0]-duration)+.22*usage[it[1]])
        else:
            clip=short_reaction(entries[event],duration,usage) if event.startswith('Dmg_') else None
            if not clip:
                keep(src,'too_long' if entries[event] else 'missing_event')
                continue
            wav,start,length=clip
            shortened.append(rel.name)
        dest=addon/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        speed=max(1,length/duration*1.025)
        fade=max(0,min(length/speed,duration)-.025)
        filters=(f"atrim=start={start:.7f}:duration={length:.7f},asetpts=PTS-STARTPTS,"
                 f"atempo={speed:.5f},aresample={rate},afade=t=out:st={fade:.5f}:d=0.025,apad=whole_len={n},atrim=end_sample={n}")
        run_tool(["ffmpeg","-nostdin","-v","error","-y","-i",wav,"-af",filters,
                        "-ar",str(rate),"-ac","1","-c:a","pcm_s16le","-bitexact",dest],check=True,timeout=20)
        if event.startswith('Dmg_'):
            balance_hit(dest,src)
        amplify(dest,gain_db)
        tally['replaced']+=1
        peaks.append(check_pcm(dest,(rate,channels,width,n)))
        usage[wav]+=1
        converted[event]+=1
    if not converted:
        raise ValueError("没有可用的原版语音，检查游戏及 DLC 安装路径")
    extra={}
    if full:
        groups=actions.action_banks(addon,slot,entries,gain_db,amplify,check_pcm,fmt)
        total,muted=actions.silence_rest(game,slot,addon)
        if total!=muted+sum(converted.values()):
            raise ValueError('原声覆盖计数不一致')
        extra=dict(actions=groups,original_slots=total,muted=muted,unmatched_reactions=skipped)
        skipped=[]
    return dict(**extra,voice=code,gain_db=gain_db,coverage=coverage,shortened_hits=shortened,friendly_fire=friendly_fire,
                files=sum(converted.values()),events=dict(converted),kept_original=skipped,
                kept_by_reason={} if full else dict(reasons),recovered_by_trim=recovered,
                unique_clips=len(usage),pcm_peak_range=[min(peaks),max(peaks)])
