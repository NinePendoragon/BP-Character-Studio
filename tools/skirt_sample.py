"""Reproducible offline QA sample from the local wardrobe, by slot and style family."""
import csv
import random
from collections import defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))
OUT = ROOT/'output'
SEED = 20261212


def selection():
    with (OUT/'BP-Wardrobe.csv').open(encoding='utf-8-sig') as stream:
        rows = list(csv.reader(stream))[1:]
    styles = {}
    for row in rows:
        if row[2] in ('上装','下装') and '裙' in row[1]:
            styles.setdefault((row[3], row[4]), row[1])
    families = defaultdict(list)
    for body, code in styles:
        families[body, code.rsplit('_',1)[0]].append(code)
    rng = random.Random(SEED)
    chosen = []
    for (body, family), ids in sorted(families.items()):
        pool = [k for k in sorted(ids) if k not in ('bdu_jun_000_01','bdu_drs_001_03')]
        for code in rng.sample(pool, min(len(pool), 2 if family.startswith('bdl_') else 1)):
            chosen.append((body,code,'抽样'))
    chosen.extend([('女',code,'既有对照') for code in ['bdu_drs_001_03','bdu_jun_000_01']])
    print('Catalog',len(styles),'families',len(families),'cases',len(chosen),flush=True)
    for body, code, tag in chosen:
        yield tag, styles[body,code], code, 'F000' if body=='女' else 'M000'


def prepare():
    from character import resource_tools, export_mesh_package
    from bp_assets.part_presets import extract
    from bp_assets.paths import unique_asset
    from bp_assets.player_parts import read_part_table, MAIN_TABLE, read_part
    from bp_garments.garment_asset import read_clothing
    exe, cache, pak = resource_tools()[:3]
    db = read_part_table(unique_asset(cache/'body-shape', MAIN_TABLE+'.uasset'))
    folder = cache/'garment-physics'
    folder.mkdir(exist_ok=True)
    with (OUT/'BP-Skirt-Sample.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['来源','名称','款式','部件','模型','布料分区','状态'])
        for tag,title,code,body in selection():
            cp = name = ''
            count = None
            try:
                cp = db[code][1][body]
                part = read_part(extract([cp],cache/'part-presets',exe,pak)[cp])
                name = part.meshes[part.default].split('.')[0].split('/')[-1]
                assets = extract([name],folder,exe,pak)
                sections = read_clothing(assets[name])
                count = len(sections)
                dependencies = {s.override[0] for s in sections if s.override}
                if dependencies:
                    extract(dependencies,folder,exe,pak)
                models = {s.collider for s in sections if s.collider}
                if models:
                    extract(models, folder, exe, pak)
                target = cache / (part.meshes[part.default].split('.')[0].lstrip('/')+'.gltf')
                if not target.is_file() and export_mesh_package(exe, cache, pak, name):
                    raise IOError('Missing render mesh')
                if not target.is_file():
                    raise FileNotFoundError(name)
                status = '已读' if count else '原网格未引用 NvCloth'
            except Exception as error:
                status = '未完成 '+type(error).__name__
            print(code,cp,name,count,status,flush=True)
            writer.writerow([tag,title,code,cp,name,count,status])
            stream.flush()


if __name__=='__main__':
    prepare()
