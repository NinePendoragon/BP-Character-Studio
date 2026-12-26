"""Resolve all upper/lower game mesh references and inspect LOD0 independently of display name."""
import csv
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))
from character import resource_tools
from bp_garments.garment_asset import read_clothing
from bp_garments.garment_bones import animation_class
from bp_assets.part_presets import extract, names_from_header
from bp_assets.paths import unique_asset
from bp_assets.player_parts import MAIN_TABLE, read_part_table, read_part

OUT = ROOT / "output"
WORK = OUT / "skirt-all"


def inventory(cache, exe, pak):
    labels = defaultdict(list)
    with (OUT / "BP-Wardrobe.csv").open(encoding="utf-8-sig") as f:
        for row in list(csv.reader(f))[1:]:
            if row[2] in ("上装", "下装"):
                labels[row[4], "F" if row[3] == "女" else "M"].append(row[:2])
    table = read_part_table(unique_asset(cache / "body-shape", MAIN_TABLE + ".uasset"))
    definitions = {}
    result = defaultdict(list)
    for code, (slot, refs) in table.items():
        if slot not in ("Upper", "Lower"):
            continue
        for body, cp in refs.items():
            if cp not in definitions:
                key = f"/Game/Character/CharaParts/Player/{slot}/{cp}"
                actual = extract([key], cache / "part-presets", exe, pak)[key]
                part = read_part(actual)
                meshes = sorted(set(filter(None, part.meshes + part.mirrored)))
                definitions[cp] = dict(cp=cp, ok=bool(meshes), anim=animation_class(actual), meshes=meshes)
                if not meshes:
                    raise ValueError(f"Missing model references for {cp}")
            for ref in definitions[cp]['meshes']:
                result[ref].append(dict(code=code, body=body, part=cp, slot=slot.lower(),
                                        labels=labels.get((code,body[0]),[]), local=True))
    with (WORK / "parts.jsonl").open("w", encoding="utf8") as stream:
        for row in definitions.values():
            print(json.dumps(row, ensure_ascii=False), file=stream)
    return result


def main():
    exe, cache, pak, _ = resource_tools()
    WORK.mkdir(exist_ok=True, parents=True)
    folder = cache / "garment-physics"
    folder.mkdir(exist_ok=True)
    rows = inventory(cache, exe, pak)
    manifest = WORK / "catalog.json"
    manifest.write_text(json.dumps(rows,ensure_ascii=False),encoding="utf8")
    done = WORK / "physics.jsonl"
    checked = {}
    if done.exists():
        checked = {r["ref"]:r for r in map(json.loads,done.read_text(encoding="utf8").splitlines())
                   if r.get("ok")}
    def inspect(ref):
        if ref in checked:
            return checked[ref]
        if shutil.disk_usage(WORK).free < 1800 * 1024**2:
            raise RuntimeError("Insufficient free space for garment cache")
        try:
            path = extract([ref], folder, exe, pak)[ref]
            names = names_from_header(path.read_bytes())
            cloth = read_clothing(path)
            profile = [dict(name=c.name, count=len(c.xyz), fixed=int((c.inverse_masses==0).sum()),
                            shapes=c.collider,override=c.override) for c in cloth]
            return dict(ref=ref, ok=True, assets=profile,
                        secondary=[n for n in names if "OPT" in n and "Pectoral" not in n])
        except Exception as exc:
            return dict(ref=ref,ok=False,reason=repr(exc))
    def priority(ref):
        label = " ".join(name for r in rows[ref] for _,name in r["labels"])
        return (not (folder/"UmodelSaved"/(ref[1:]+".uasset")).is_file(),
                "_pkt_" not in ref, "裙" not in label, ref)
    print("MODELS",len(rows),"READY",len(checked),flush=True)
    with ThreadPoolExecutor(max_workers=3) as pool, done.open("a",encoding="utf8") as stream:
        for i,r in enumerate(pool.map(inspect,sorted(rows,key=priority)),1):
            if r["ref"] not in checked:
                print(json.dumps(r,ensure_ascii=False),file=stream,flush=True)
            if i%10==0 or not r["ok"]:
                print("INSPECT",i,len(rows),r["ref"].split("/")[-1],r.get("reason",""),flush=True)


if __name__=="__main__":
    main()
