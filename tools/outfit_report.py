"""Join the local wardrobe, mesh audits and Unity playback logs without conflating coverage."""
from collections import defaultdict, Counter
from pathlib import Path
from html import escape
import csv
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'output'


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.reader(f))[1:]


def write(name, rows):
    with (OUT/name).open('w', encoding='utf-8-sig', newline='') as f:
        csv.writer(f).writerows(rows)


def run(project, mapping):
    logs = project/'Library/BPCharacterStudio'
    def unity(file):
        return [json.loads(line) for line in (logs/file).read_text(encoding='utf-8-sig').splitlines()]
    audit = unity('BPOutfitAudit.jsonl')
    playback = {r['prefab']:r for r in unity('ClothPlayback.jsonl')}
    unity_rows = [['预制体','人形','蒙皮数','姿态','脚本缺失','骨骼缺失','材质异常','PhysBone','Cloth','布料资产','方案',
                   '采样帧','可动物理点','最大帧差mm','末段最大帧差mm','错误']]
    for a in audit:
        p = a['prefab']
        path = (project/p).with_name('GarmentCheck.json')
        meta = json.loads(path.read_text(encoding='utf-8-sig'))['garments'] if path.exists() else []
        sim = playback.get(p,{})
        unity_rows.append([p,*[a[k] for k in ('human','skins','poses','missingScripts','missingBones','missingMaterials','physicsBones','cloth')],
                           *[' / '.join(g[k] for g in meta) for k in ('asset','status')],
                           *[sim.get(k,'') for k in ('frames','movable')],
                           *[round(sim[k],3) if k in sim else '' for k in ('peakStep','settledStep')],a['error']])
    write('BP-Outfit-Unity.csv',unity_rows)

    layers = read(OUT/'BP-Outfit-Layers.csv')
    checks = read(OUT/'BP-Outfit-3D.csv')
    detail = {tuple(r[:2]):r for r in read(OUT/'BP-Limb-Detail.csv')}
    pairs = defaultdict(list)
    for row in checks:
        pairs[tuple(row[2:4])].append((row[1],row[4],int(row[5]),int(row[6])))
    primary = len(pairs)
    for row in layers:
        if len(row)>7:
            pairs[tuple(row[1:3])].append((row[0],row[6],int(row[7]),int(row[8])))
    cps = Counter(cp for pair in pairs for cp in pair)
    names = defaultdict(list)
    by_style = defaultdict(set)
    mappings = read(mapping)
    styles = {row[0] for row in mappings}
    for style,slot,body,cp,*_ in mappings:
        if body in ('F000','M000') and cp in cps:
            by_style['女' if body=='F000' else '男',style].add(cp)
    wardrobe=[r for r in read(OUT/'BP-Wardrobe.csv') if r[2] in ('上装','下装','手套','鞋靴','内搭','帽子')]
    coverage = [['编号','名称','部位','体型','款式','已测基础部件','几何检测','VRChat 客户端']]
    for item,title,slot,sex,style,*_ in wardrobe:
        # Same fallback as player_parts.saved_packages for underwear.
        key = 'udp_'+style[4:] if slot=='内搭' and style.startswith('udw_') and style not in styles else style
        ids=sorted(by_style[sex,key])
        for cp in ids:
            names[cp].append(title)
        coverage.append([item,title,slot,sex,style,' / '.join(ids),'对应基础网格有配对数据' if ids else '无本轮配对数据','未实机'])
    write('BP-Wardrobe-Checks.csv',coverage)
    count=sum(bool(r[5]) for r in coverage[1:])
    def title(cp):
        return names[cp][0] if names[cp] else cp[6:]
    priority=[]
    cards=[]
    for (a,b),row in detail.items():
        if int(row[7]) and float(row[8])>=10:
            priority.append((a,b))
            label = ['静止','中度弯曲','深度弯曲'][int(row[2])]
            img='outfit-views/'+row[9]
            if not (OUT/img).is_file():
                raise FileNotFoundError(img)
            cards.append(f'<article><a href="{img}"><img alt="高精度局部投影" src="{img}"></a>'
                         f'<h3>{escape(title(a))} × {escape(title(b))}</h3>'
                         f'<p>{label} · {row[4]}° · {float(row[8]):.1f} mm²</p></article>')
    def key(k):
        return (-float(detail[k][8]) if k in detail and int(detail[k][7]) else 0,k)
    table=[]
    for pair, results in sorted(pairs.items(),key=lambda kv:key(kv[0])):
        r=detail.get(pair)
        cells=[results[0][0], *[' / '.join(names[cp]) or cp[6:] for cp in pair],
               str(len(set(a[1] for a in results))), str(max(a[2] for a in results)),str(max(a[3] for a in results))]
        tag='优先复查' if pair in priority else '局部复测' if r else '有交线' if any(a[2] for a in results) else '未检出交线'
        link = f'<a href="outfit-views/{r[9]}">{tag} ↗</a>' if r and r[9] else tag
        table.append('<tr>'+''.join('<td>'+escape(c)+'</td>' for c in cells)+'<td>'+link+'</td></tr>')
    simtable=''.join(f'<tr><td>{escape(r[9])}</td><td>{escape(Path(r[0]).parent.name.split("actions")[-1].strip("-") or "初版")}</td>'
                     +''.join(f'<td>{v}</td>' for v in r[11:15])+'</tr>' for r in unity_rows[1:] if r[11])
    html = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>服装三维复核 · BP Character Studio</title>
<style>body{{margin:auto;max-width:1110px;padding:36px 4%;background:#f4f6f6;color:#152d37;font:15px/1.7 system-ui,'Microsoft Yahei',sans-serif}}
a{{color:#076f69;text-underline-offset:4px}}header{{border-top:4px solid #15877e;padding-top:16px}}h1{{font-size:34px;margin:8px 0}}h2{{margin:30px 0 8px}}
small{{color:#376763;letter-spacing:1px}}p{{margin:6px 0 14px}}section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(245px,1fr));gap:16px}}
article{{padding:14px;background:white;border-radius:12px}}h3{{font-size:15px;margin:9px 0 0}}img{{width:100%;border-radius:6px}}article p{{margin:3px 0}}
div{{overflow:auto;max-height:560px}}table{{width:100%;text-align:left;border-collapse:collapse;background:white;font-size:14px}}
td,th{{padding:9px 12px;border-bottom:1px solid #e1e8e8}}th{{position:sticky;top:0;background:#203e48;color:white;white-space:nowrap}}
input{{font:inherit;padding:8px 12px;border:1px solid #becfcf;border-radius:6px;width:min(90%,460px);margin:0 0 14px}}nav a{{display:inline-block;margin-right:18px}}</style>
<header><small>BP CHARACTER STUDIO　 /　2026.12.12</small><h1>服装三维复核</h1>
<p>完成 {len(pairs)} 对部件的网格检测。图鉴 {len(wardrobe)} 条服装记录中，{count} 条可对应本轮测过的基础网格。未逐个验证配色、体型和 VRChat 客户端效果。</p></header>
<nav><a href="BP-Wardrobe.html">查看衣橱图鉴</a><a href="BP-Wardrobe-Checks.csv">逐件检测状态</a><a href="BP-Outfit-Unity.csv">Unity 明细</a><a href="BP-Cloth-Check.html">布料记录</a></nav>
<h2>优先复查的局部</h2><p>青色为内层，灰色为外层，橙红色标记外层包围的内层区域。点击查看局部投影。面积按一个视角估算，不代表穿透深度。图中没有应用材质、透明度、背面剔除或动态布料。三维分析基于部件网格，未模拟最终合并、全部遮挡处理及玩家体型调整。</p>
<section>{''.join(cards)}</section>
<p>按每毫米 1 个采样点，从左右两侧各扫八个角度。对 {len(detail)} 组有孤立区域的搭配，各选一处用每毫米 4 个采样点复查。优先列出粗查涉及的内层面与外层有相交、复查投影面积至少 10 mm² 的搭配。该数值仅用于排列复查顺序。</p>
<h2>Unity 播放测试</h2><p>已加载 {len(audit)} 个历史预制体，包含同套衣服的多个版本。对带 Cloth 的预制体在空场景运行 360 帧，先预热 60 帧，再左右平移三次并停下，末段取最后 60 帧。测量布料局部坐标，单位为毫米。冬装 R2 使用 PhysBone，未计入下表。此次未测试 R3 动态或 VRChat 客户端。</p>
<div><table><tr><th>布料</th><th>版本</th><th>采样帧</th><th>可动点</th><th>最大帧差</th><th>末段最大帧差</th></tr>{simtable}</table></div>
<h2>部件配对明细</h2>
<p>手脚与上下装共 {primary} 对，检查静止、中度和深度弯曲。帽子只检查静止，内搭按两件配对时的占槽状态检测。表中两列面数分别取各姿态下相交三角面对数、交线中点沿六轴方向至少一向无遮挡的对数峰值。交线可出现在正常接缝处。共面重叠、细微接触和其他服装遮挡不在判断范围内。</p>
<input type="search" aria-label="筛选" placeholder="搜索衣名、部位或优先复查" oninput="for(const r of document.querySelectorAll('#pairs tr'))r.hidden=!r.textContent.toLowerCase().includes(this.value.trim().toLowerCase())">
<div><table><thead><tr><th>部位</th><th>内层</th><th>外层</th><th>姿态数</th><th>相交</th><th>六向可见</th><th>标记</th></tr></thead><tbody id="pairs">{''.join(table)}</tbody></table></div>
<h2>检测记录</h2><nav><a href="BP-Outfit-3D.csv">三维配对</a><a href="BP-Outfit-Layers.csv">帽子与内搭</a><a href="BP-Limb-8views.csv">八向投影</a><a href="BP-Limb-8review.csv">交叉复核</a><a href="BP-Limb-Detail.csv">局部放大</a></nav>
<p>八向投影中的封闭孔指标只指投影里封闭的背景变化。手臂弯曲后与身体围出的空隙也会计入，不能据此判定衣服破洞。</p></html>"""
    (OUT/'BP-Outfit-Report.html').write_text(html,encoding='utf-8')
    print(len(wardrobe),count,len(pairs),Counter(v[0][0] for v in pairs.values()),len(priority))


if __name__=='__main__':
    run(Path(sys.argv[1]),Path(sys.argv[2]))
