"""Build a local read-only wardrobe index using the installed item table and icons."""
from pathlib import Path
import csv
import json
import os
import sys
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))
from bp_assets.paths import CACHE
from bp_garments.garment_asset import read_clothing

SLOTS = {2:'上装', 4:'下装', 3:'手套', 5:'鞋靴', 1:'帽子', 14:'内搭',
         6:'头饰', 7:'眼饰', 8:'面饰', 9:'耳饰', 10:'指饰', 12:'背饰', 13:'尾饰'}
CLOTHES = {1,2,3,4,5,14}


def catalog(pack, output):
    def read(path):
        return json.loads((pack / path).read_text(encoding='utf-8-sig'))
    items = read('DecryptedData/BF88559D.json')
    names = {t['id']:t['text'] for group in read('zh_texts.json')
             if group['name']=='costume_text' for t in group['texts']}
    icons = read('item_icons/index.json')
    physical = {}
    for path in (CACHE/'garment-physics').rglob('SK_CH_*.uasset'):
        for asset in read_clothing(path):
            physical[path.stem[6:]] = len(asset.xyz)
    result=[]
    for item in items:
        ident, slot = item['id'],item['protector_category']
        gender = {2:'男',3:'女'}[item['equipable_gender']]
        part = item['costume_parts_name']
        particle_count = physical.get(('F000_' if gender=='女' else 'M000_')+part,0)
        icon = pack/'item_icons'/icons[f'3:{ident}']
        if not icon.is_relative_to(pack/'item_icons') or '..' in icon.parts:
            raise ValueError(icon)
        with icon.open('rb') as f:
            if f.read(8)!=b'\x89PNG\r\n\x1a\n':
                raise ValueError(icon)
        path = quote(Path(os.path.relpath(icon,output)).as_posix())
        result.append(dict(id=ident, name=names[item['name']], slot=SLOTS[slot], gender=gender,
                           part=part, image=path, clothing=slot in CLOTHES, count=particle_count,
                           occupies='、'.join(SLOTS[k] for k in item['occupies_slots'] if k!=slot and k in SLOTS)))
    if len({r['id'] for r in result})!=len(items):
        raise ValueError('重复的物品编号')
    return sorted(result,key=lambda r:(list(SLOTS.values()).index(r['slot']),r['id']))


def build():
    target = ROOT/'output'
    target.mkdir(exist_ok=True)
    rows = catalog(ROOT.parent/'data/pack',target)
    data = json.dumps(rows,ensure_ascii=False,separators=(',',':')).replace('<',r'\u003c')
    page = Path(__file__).with_suffix('.html').read_text(encoding='utf-8')
    (target/'BP-Wardrobe.html').write_text(page.replace('/*DATA*/',data),encoding='utf-8')
    with (target/'BP-Wardrobe.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['物品编号','中文名','部位','体型','存档款式','额外占用部位','本地已读布料粒子数'])
        for row in rows:
            w.writerow([row[k] or '' for k in ('id','name','slot','gender','part','occupies','count')])
    print('items',len(rows),'clothes',sum(r['clothing'] for r in rows),'cloth data',sum(bool(r['count']) for r in rows))


if __name__=='__main__':
    build()
