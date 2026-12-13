"""Summarize the local Blender, Unity and SDK probes without bundling game files."""
import csv
import math
import json
from collections import Counter
from pathlib import Path

OUT = Path(__file__).resolve().parents[1]/'output'
WORK = OUT/'skirt-all'


def load(file):
    return json.loads(file.read_text(encoding='utf-8-sig'))


def latest(*patterns):
    results = {}
    for pattern in patterns:
        for file in sorted(WORK.glob(pattern)):
            for row in map(json.loads,file.read_text(encoding='utf8').splitlines()):
                results[row['ref']] = row
    return results


def main():
    catalog = load(WORK/'catalog.json')
    physical = latest('physics.jsonl')
    render = latest('render.jsonl')
    profiles = latest('profiles_v2.jsonl')
    motions = latest('motion*.jsonl','retest.jsonl','trial.jsonl')
    repeat = latest('final*.jsonl','band.jsonl','contact*.jsonl')
    skin = latest('skin*.jsonl')
    parts = {r['cp']:r for r in map(json.loads,(WORK/'parts.jsonl').read_text(encoding='utf8').splitlines())}
    missing_limits = {}
    if (WORK/'missing.log').is_file():
        for line in (WORK/'missing.log').read_text(encoding='utf8').splitlines():
            if not line.startswith('SK_CH_'):
                continue
            mesh,root,kind,bone = line.split()
            if bone == 'None' or 'Leg_J' not in bone:
                missing_limits.setdefault(mesh,[]).append(f'{kind} {root} → {bone}')
    records, counters = [], Counter()
    labels, available = set(), set()
    for ref, items in sorted(catalog.items()):
        name = ref.split('/')[-1]
        names = sorted({tuple(label) for item in items for label in item['labels']})
        labels.update(names)
        row = dict(模型=name,角色=items[0]['body'],部位='上装' if items[0]['slot']=='upper' else '下装',
                   物品编号=' / '.join(n[0] for n in names),名称=' / '.join(n[1] for n in names),
                   部件=' / '.join(sorted({r['part'] for r in items})))
        records.append(row)
        if not all(parts.get(r['part'],{}).get('ok') for r in items):
            raise ValueError('部件引用未验证 '+name)
        if not physical[ref]['ok']:
            row.update(核验='游戏包缺少网格',备注=physical[ref].get('reason',''),资源引用=ref)
            counters['missing']+=1
            continue
        assert render[ref]['ok'],name
        available.update(names)
        profile = profiles.get(ref,{})
        if profile and not profile.get('ok'):
            raise ValueError('体型或骨链失败 '+name)
        cloth = bool(physical[ref]['assets'])
        chains = profile.get('chains',0)
        counters['cloth' if cloth else 'skin']+=1
        counters['both']+=int(cloth and chains>0)
        counters['blueprint']+=int(bool(chains))
        counters['chains']+=chains
        notes=[]
        if name in missing_limits:
            notes.append('未绑定限制 ' + ' / '.join(missing_limits[name]))
        row.update(核验='原生布料' if cloth else '蒙皮',原始布料记录=len(physical[ref]['assets']),
                   动画蓝图=profile.get('blueprint',''),骨链数=chains,骨链关键帧=profile.get('frames',''),
                   曲线骨链=profile.get('profiles',''),平面数=profile.get('planes',''),
                   跨部件碰撞引用=profile.get('shared',0))
        if profile.get('blueprint') and not chains:
            notes.append('该蓝图在本款无匹配骨链根节点')
            counters['empty']+=1
        if chains:
            path = WORK/'chains'/name/'GarmentChainCheck.json'
            audit = load(path)
            assert not audit['skipped'] and len(audit['roots'])==chains,name
            row['SDK骨链回读']=len(audit['roots'])
            row['SDK碰撞组件']=audit['uniqueColliders']
        if not cloth:
            assert skin[ref]['ok'],name
            row.update(蒙皮采样帧数=8,回位差mm=round(skin[ref]['loop']*1000,4))
        else:
            if not repeat.get(ref,{}).get('ok'):
                raise ValueError('缺少动态复测 '+name)
            row['体型检查数']=len(profile['fit'])
            assert len(profile['fit'])==2,name
            row['体型表']=profile['fit'][0]['package']
            row['布料粒子数']=profile['fit'][0]['count']
            row['小体型宽度mm']=round(profile['fit'][0]['extent'][0]*1000,2)
            row['大体型宽度mm']=round(profile['fit'][1]['extent'][0]*1000,2)
            m=repeat.get(ref)
            row['复测']='已完成' if m and m['ok'] else '待核对'
            if m and m['ok']:
                counters['repeat']+=1
                for key,title in [('live','实时'),('baked','烘焙')]:
                    data=m[key]
                    peak,step,late,ratio,initial=data
                    samples=load(WORK/'recheck'/name/(key+'.json'))
                    assert [s['frame'] for s in samples]==list(range(1,98)),name
                    assert all(math.isfinite(x) for x in data),name
                    for field, expected in [('step_mm',step),('displacement_mm',peak)]:
                        assert max(s[field] for s in samples)==expected,(name,key,field)
                    row[title+'帧数']=len(samples)
                    row[title+'最大帧差所在帧']=max(samples,key=lambda x:x['step_mm'])['frame']
                    row[title+'最大拉伸所在帧']=max(samples,key=lambda x:x['initial_ratio_p99'] or 0.)['frame']
                    row[title+'最大偏移mm']=peak
                    row[title+'最大帧差mm']=step
                    row[title+'末12帧最大帧差mm']=late
                    row[title+'相对首帧边长比P99']=initial
                    row[title+'相对蒙皮边长比P99']=ratio
                    if initial>2.5 or late>8 or step>120:
                        notes.append(title+'待目测')
            directory=WORK/'unity'/name
            layers=[directory] if (directory/'bend.dat').exists() else sorted(directory.parent.glob(name+'-layer*'))
            assert layers and len(layers)==len(motions[ref]['unity']),name
            stats=[load(folder/'metrics.json') for folder in layers]
            modes=[load(folder/'GarmentCheck.json')['garments'][0]['status'] for folder in layers]
            assert all(r['count']>0 and r['frames']==(97 if 'winter' in mode else 241)
                       for r,mode in zip(stats,modes)),name
            counters['areas']+=len(stats)
            counters['winter']+=modes.count('winter hem R3 (skinning + PhysBone)')
            row.update(Unity分区=len(stats),Unity模式=' / '.join(modes),
                       Unity帧数=' / '.join(str(t['frames']) for t in stats),
                       Unity低于地面采样数=sum(t['below'] for t in stats),
                       Unity最低点mm=round(min(t['minY'] for t in stats)*1000,2))
            residual=[t['residual'] for t in stats if t['frames']==241]
            if residual:
                row['Unity末段最大帧差mm']=round(max(residual)*1000,3)
                if max(residual)>.005:
                    notes.append('Unity 末段待目测')
            if row['Unity低于地面采样数']:
                notes.append('Unity 有低于地面的点')
            if name=='SK_CH_M000_bdu_oct_001_05':
                notes.append('活动顶点与同源 02 款一致，复用绑定')
            if name=='SK_CH_M000_bdu_off_001_04':
                notes.append('蒙皮使用下装补足 4 根骨骼')
        row.update(备注='，'.join(notes),资源引用=ref)
    keys=list(dict.fromkeys(k for r in records for k in r))
    keys=[k for k in keys if k not in ('备注','资源引用')]+['备注','资源引用']
    with (OUT/'BP-Skirt-All.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=keys)
        writer.writeheader()
        writer.writerows(records)
    print(counters,'items',len(available),len(labels),'review',sum('待目测' in r['备注'] for r in records))


if __name__=='__main__':
    main()
