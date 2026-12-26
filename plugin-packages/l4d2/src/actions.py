"""Stage survivor-specific silence, action voice banks and a shared event listener."""
from pathlib import Path
from collections import defaultdict
import json
import re
from worker import run_tool
import wave

LOADER=Path('scripts/vscripts/mapspawn_addon.nut')
ROLES=('teenangst','namvet','biker','manager','producer','mechanic','gambler','coach')
JOBS=('bls','bsk','mgc','rbl','sma')
ACTION_EVENTS={'Versatile_Heal':'heal'}
for job in JOBS:
    ACTION_EVENTS[job+'_Attack_S']='shove'
    for take in ('01','02'):
        ACTION_EVENTS[job+'_Ult_'+take]='ult'


def originals_all(game,slot):
    if slot not in ROLES:
        raise ValueError('未知角色')
    speaker='teengirl' if slot=='teenangst' else slot
    base=Path('sound/player/survivor/voice')/speaker
    found={}
    for layer in ['update','left4dead2_dlc3','left4dead2_dlc2','left4dead2_dlc1','left4dead2']:
        for path in (game/layer/base).glob('*.wav'):
            key=path.name.lower()
            if not re.fullmatch(r'[a-z0-9_ -]+(?:\.w)?\.wav',key):
                raise ValueError('不支持的语音路径 '+key)
            found.setdefault(base/key,path)
    return found


def silence_rest(game,slot,addon):
    stock=originals_all(game,slot)
    muted=0
    for rel,src in stock.items():
        dest=addon/rel
        if dest.is_file():
            continue
        with wave.open(str(src),'rb') as original:
            params=original.getparams()
        if params.sampwidth!=2 or params.nchannels!=1 or params.nframes<1:
            raise ValueError('不支持的原声格式 '+src.name)
        dest.parent.mkdir(parents=True,exist_ok=True)
        with wave.open(str(dest),'wb') as wav:
            wav.setparams(params)
            wav.writeframes(bytes(params.nframes*2))
        muted+=1
    return len(stock),muted


def scripts(slot,groups):
    config='clips <- {\n'+''.join('    '+name+' = '+json.dumps(groups[name],separators=(',',':'))+',\n'
                                   for name in ('heal','shove','ult'))+'}\n'
    return {LOADER:Path(__file__).with_name(LOADER.name).read_bytes(),
            LOADER.parent/'bpstudio'/(slot+'.nut'):config.encode('ascii')}


def action_banks(addon,slot,entries,gain,amplify,check_pcm,fmt):
    banks=defaultdict(lambda:defaultdict(list))
    seen=set()
    for event,action in ACTION_EVENTS.items():
        group=event.split('_')[0] if action=='ult' else 'all'
        for _,wav,_ in entries[event]:
            media=wav.stem.rsplit('_',1)[1]
            if (action,media) in seen:
                continue
            seen.add((action,media))
            clips=banks[action][group]
            name=f'bpstudio/{slot}/{action}_{group}_{len(clips):02d}.wav'
            dest=addon/'sound'/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            run_tool(['ffmpeg','-nostdin','-v','error','-y','-i',wav,'-ar','44100','-ac','1',
                            '-c:a','pcm_s16le','-bitexact',dest],check=True,timeout=20)
            amplify(dest,gain)
            check_pcm(dest,(44100,1,2,fmt(dest)[3]))
            clips.append(name)
    if not banks['heal'] or not banks['shove'] or len(banks['ult'])<2:
        raise ValueError('动作语音库不完整，请更新本地语音组件')
    groups={key:list(bank.values()) for key,bank in banks.items()}
    for path,content in scripts(slot,groups).items():
        (addon/path).parent.mkdir(parents=True,exist_ok=True)
        (addon/path).write_bytes(content)
    return groups


def allowed_actions(slot,groups):
    paths=set()
    for action in ('heal','shove','ult'):
        for group in groups[action]:
            for name in group:
                if not re.fullmatch(r'bpstudio/'+slot+'/'+action+r'_(?:all|bls|bsk|mgc|rbl|sma)_\d{2}\.wav',name):
                    raise ValueError('非法动作语音路径')
                paths.add(Path('sound')/name)
    return paths
