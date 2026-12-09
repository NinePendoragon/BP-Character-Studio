"""Resolve the primary skeletal mesh from the cooked player part definition."""
import struct
from part_presets import extract, fname, names_from_header

COSTUME = {"upper", "lower", "gloves", "shoes", "hat", "underwear"}


def primary_mesh(asset):
    names = names_from_header(asset.read_bytes())
    data = asset.with_suffix(".uexp").read_bytes()
    if not {"MeshList", "ArrayProperty", "SoftObjectProperty"} <= set(names):
        return None
    pos = data.find(fname(names, "MeshList") + fname(names, "ArrayProperty"))
    if pos < 0 or data[pos+24:pos+33] != fname(names, "SoftObjectProperty") + bytes(1):
        return None
    size, index = struct.unpack_from("<ii", data, pos+16)
    payload = data[pos+33:pos+33+size]
    if index or len(payload) < 4:
        return None
    count, = struct.unpack_from("<i", payload)
    if not 0 < count <= 256:
        return None
    selected = 0
    if {"DefaultMeshID", "IntProperty"} <= set(names):
        tag = (fname(names, "DefaultMeshID") + fname(names, "IntProperty")
               + struct.pack("<ii", 4, 0) + bytes(1))
        start = data.find(tag)
        if start >= 0:
            selected, = struct.unpack_from("<i", data, start+len(tag))
    if not 0 <= selected < count:
        return None
    cursor = 4
    for row in range(selected+1):
        if cursor+12 > len(payload):
            return None
        ref, number, length = struct.unpack_from("<iii", payload, cursor)
        cursor += 12 + abs(length)*(2 if length < 0 else 1)
        if cursor > len(payload):
            return None
    if not 0 <= ref < len(names) or number or length:
        return None
    path = names[ref]
    mesh = path.rsplit("/",1)[-1].split(".")[-1]
    return path.split(".", 1)[0] if path.startswith("/Game/") and mesh.startswith("SK_CH_") else None


def resolve_costume(appearance, parts, missing, cache, exe, pak):
    guessed = dict(parts)
    sex = "F" if appearance["gender"] == 1 else "M"
    packages = {}
    for slot in COSTUME:
        part = appearance.get(slot, {}).get("parts_name")
        if not part or part == "None":
            continue
        guess = guessed.get(slot, "SK_CH_" + sex + "000_" + part.replace("udw_", "udp_", 1))
        packages[slot] = "CP_" + guess.removeprefix("SK_")
    folder = cache / "part-presets"
    folder.mkdir(exist_ok=True)
    assets = extract(packages.values(), folder, exe, pak)
    for slot, package in packages.items():
        if package not in assets:
            continue
        try:
            ref = primary_mesh(assets[package])
        except (ValueError, OSError, struct.error) as exc:
            print(f"Cannot read {package} mesh selection: {exc}", flush=True)
            continue
        if ref:
            from paths import mesh_refs
            mesh = ref.rsplit("/", 1)[-1]
            if mesh in mesh_refs and mesh_refs[mesh] != ref:
                raise ValueError(f"同一角色包含不同路径的同名网格：{mesh}")
            mesh_refs[mesh] = ref
            parts[slot] = mesh
            if slot in missing:
                missing.remove(slot)
    return packages
