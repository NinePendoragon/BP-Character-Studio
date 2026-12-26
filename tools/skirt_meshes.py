"""Prepare geometry only for local garment checks. Keep the production texture cache untouched."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import shutil
import sys
import tempfile
import time
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.skirt_catalog import WORK, resource_tools, extract
from character import export_mesh_package
from bp_garments.garment_asset import read_override

def main():
    exe, cache, pak, _ = resource_tools()
    registry = json.loads((WORK / 'catalog.json').read_text(encoding='utf8'))
    models = WORK/'geometry'
    models.mkdir(exist_ok=True)
    raw = cache/'garment-physics'
    checked = WORK/'render.jsonl'
    results = {}
    if checked.exists():
        results = {v['ref']:v for v in map(json.loads,checked.read_text(encoding='utf8').splitlines()) if v['ok']}
    def inspect(item):
        ref = item['ref']
        name = ref.split('/')[-1]
        if shutil.disk_usage(models).free < 1500*1024**2:
            raise RuntimeError("不再写入模型缓存，磁盘剩余空间不足")
        try:
            source = cache/(ref[1:]+'.gltf')
            path = source if source.is_file() else models/(name+'.gltf')
            if not path.is_file():
                with tempfile.TemporaryDirectory(prefix='bp-s-') as folder:
                    stage = Path(folder)
                    export_mesh_package(exe,stage,pak,ref)
                    model = stage/(ref[1:]+'.gltf')
                    if not model.exists():
                        raise FileNotFoundError(name)
                    shutil.copyfile(model.with_suffix('.bin'),path.with_suffix('.bin'))
                    shutil.copyfile(model,path)
            doc = json.loads(path.read_bytes())
            if not (path.parent/doc['buffers'][0]['uri']).is_file():
                raise ValueError('Mesh buffer absent')
            deps = {}
            for a in item['assets']:
                if a['override']:
                    key, obj = a['override']
                    f = extract([key],raw,exe,pak)[key]
                    read_override(f,obj)
                    deps[key]=str(f.relative_to(raw))
                if a['shapes']:
                    key = a['shapes']
                    dep = next(raw.rglob(key+'.uasset'),None)
                    if not dep:
                        dep = extract([key],raw,exe,pak)[key]
                    deps[key] = str(dep.relative_to(raw))
            return dict(ref=ref,ok=True,cached=source.is_file(),deps=deps)
        except Exception as e:
            return dict(ref=ref,ok=False,reason=repr(e))
    with ThreadPoolExecutor(max_workers=2) as pool, checked.open('a',encoding='utf8') as stream:
        while True:
            raw_rows = {v['ref']:v for v in map(json.loads,(WORK/'physics.jsonl').read_text(encoding='utf8').splitlines())}
            pending = [r for k,r in raw_rows.items() if r['ok'] and k not in results]
            pending.sort(key=lambda r:(not r['assets'], '裙' not in str(registry[r['ref']]),not r['secondary']))
            if not pending:
                if len(raw_rows)>=len(registry):
                    break
                time.sleep(5)
                continue
            for r in pool.map(inspect,pending[:30]):
                print(json.dumps(r,ensure_ascii=False),file=stream,flush=True)
                results[r['ref']]=r
                if len(results)%25==0 or not r['ok']:
                    print(len(results), r.get('reason',''),flush=True)
    print("DONE",len(results),flush=True)
if __name__=='__main__':
    main()
