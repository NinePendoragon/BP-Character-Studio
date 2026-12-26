"""Discover replacement PAKs and give UModel a deterministic last-writer view."""
import hashlib
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def _priority(name):
    # Normal packages first, then patch packages in numeric order.
    patch = re.search(r"(?:_(\d{1,10}))?_p\.pak$", name, re.I)
    return (int(patch[1] or 0) + 1 if patch else 0, name.casefold(), name)


class _Index:
    """Bounded UE index reader for diagnostics only. Never unpack entries to disk."""
    def __init__(self, stream, offset, size, checksum):
        if not 0 < size <= 32 << 20 or offset < 0:
            raise ValueError
        stream.seek(offset)
        self.data = stream.read(size)
        if len(self.data) != size or hashlib.sha1(self.data).digest() != checksum:
            raise ValueError
        self.pos = 0

    def get(self, fmt):
        values = struct.unpack_from("<" + fmt, self.data, self.pos)
        self.pos += struct.calcsize("<" + fmt)
        return values

    def count(self):
        n, = self.get("i")
        if not 0 <= n <= 200000:
            raise ValueError
        return n

    def string(self):
        n, = self.get("i")
        if abs(n) > 2048:
            raise ValueError
        length = n if n >= 0 else -2 * n
        raw, = self.get(str(length) + "s")
        return raw.decode("utf-8" if n >= 0 else "utf-16le").rstrip("\0")


def _names(stream):
    stream.seek(0, 2)
    stream.seek(max(0, stream.tell() - 512))
    tail = stream.read()
    start = tail.rfind(b"\xe1\x12\x6f\x5a")
    if start < 0:
        raise ValueError
    version, offset, size, checksum = struct.unpack_from("<iqq20s", tail, start + 4)
    if not 3 <= version <= 11 or (version >= 4 and tail[start - 1]):
        raise ValueError
    index = _Index(stream, offset, size, checksum)
    mount = index.string()
    count = index.count()
    if version >= 10:
        index.get("Q")
        if index.get("I")[0]:
            index.get("qq20s")
        if not index.get("I")[0]:
            raise ValueError
        directory = _Index(stream, *index.get("qq20s"))
        for _ in range(directory.count()):
            folder = directory.string()
            for _ in range(directory.count()):
                yield mount.rstrip("/") + "/" + folder.strip("/") + "/" + directory.string()
                directory.get("I")
    else:
        # Version 8 had two layouts, differing in the compression method field.
        method = "B" if version == 8 and len(tail) - start == 172 else "I"
        for _ in range(count):
            name = index.string()
            compressed = index.get("qqq" + method + "20s")[3]
            if compressed:
                blocks = index.count()
                index.pos += 16 * blocks
            index.get("BI")
            yield mount.rstrip("/") + "/" + name.lstrip("/")
        if index.pos != len(index.data):
            raise ValueError


def package_names(path):
    """Return virtual /Game paths, or None when only UModel can read the index."""
    try:
        with path.open("rb") as stream:
            result = set()
            for name in _names(stream):
                name = re.sub("/+", "/", name.replace("\\", "/"))
                match = re.search(r"(?:^|/)Content/(.+)\.(?:uasset|uexp|ubulk|uptnl)$", name, re.I)
                if match and not any(ord(c) < 32 for c in name):
                    result.add("Game/" + match[1])
            return sorted(result)
    except (ValueError, struct.error, OverflowError):
        return None


class ModSet:
    def __init__(self, pak, *, enabled=True):
        self.enabled = enabled
        self._base_checked = False
        self.pak = pak.absolute()
        self.files = {}
        self.owners = {}
        self.unindexed = []
        self.conflicts = {}
        self.detected = []
        self._temp = None
        if not enabled:
            return
        folders = [p for p in pak.iterdir() if p.name.casefold() == "~mods" and p.is_dir()] if pak.is_dir() else []
        for folder in folders:
            candidates = (p for p in folder.rglob("*") if p.suffix.lower() == ".pak" and p.is_file())
            for path in sorted(candidates, key=lambda p: _priority(p.relative_to(folder).as_posix())):
                name = path.relative_to(folder).as_posix()
                self.detected.append(name)
                packages = package_names(path)
                # Pure UI mods never feed the character pipeline. Preserve existing
                # warm caches for players who have only interface replacements.
                if packages and all(p.casefold().startswith(("game/ui/", "game/blueprints/ui/")) for p in packages):
                    continue
                self.files[name] = (path.absolute(), _digest(path))
                if packages is None:
                    self.unindexed.append(name)
                for resource in packages or ():
                    key = resource.casefold()
                    previous = self.owners.get(key)
                    if previous and previous != name:
                        self.conflicts.setdefault(key, [previous]).append(name)
                    self.owners[key] = name

    def fingerprint(self, digest):
        if self.files:
            digest.update(b"bp-mod-overlay-v1\0")
            for name, (_, checksum) in self.files.items():
                digest.update(name.encode("utf-8") + b"\0" + checksum)

    def _stage(self, root):
        if root.resolve().is_relative_to(self.pak.resolve()):
            raise ValueError("临时目录不能位于 Paks 内，请更换 TEMP 目录。")
        for i, (name, (source, checksum)) in enumerate(self.files.items()):
            staged = root / f"bpmod{i:06d}.pak"
            shutil.copyfile(source, staged)
            if _digest(staged) != checksum:
                raise ValueError(f"MOD 在导出期间被修改，请重新导出：{name}")
        # UModel visits subdirectories before loose PAK files. A junction keeps
        # the original base and patches together even across Windows volumes.
        base = root / "base"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.pak), str(base))
        else:
            base.symlink_to(self.pak, target_is_directory=True)

    def _check_order(self, output):
        order = []
        for line in output.replace(b"\\", b"/").lower().splitlines():
            if not line.startswith(b"pak "):
                continue
            if b"/base/" in line and b".pak:" in line:
                order.append(-1)
            elif m := re.search(rb"/bpmod(\d+)\.pak: \d+ files?", line):
                order.append(int(m[1]))
        expected = list(range(len(self.files)))
        loaded = set(order)
        missing = [name for i, name in enumerate(self.files) if i not in loaded]
        if missing:
            raise ValueError("UModel 未确认加载以下 MOD，请检查文件格式和 UModel 版本：" + "、".join(missing))
        if not order or order[0] != -1 or order[-len(expected):] != expected:
            raise ValueError("UModel 未按预期加载原版包和 MOD，请检查 Paks 目录及 UModel 版本。")

    def check_base_order(self, output):
        # UModel walks subfolders before the main archive directory. Since the
        # last provider wins, every ~mods package must precede the base set.
        base_seen = False
        for line in output.replace(b"\\", b"/").lower().splitlines():
            if not line.startswith(b"pak ") or b".pak:" not in line:
                continue
            if b"/~mods/" in line:
                if base_seen:
                    raise ValueError("UModel 未优先使用原版资源，请检查 ~mods 加载顺序。")
            else:
                base_seen = True
        if not base_seen:
            raise ValueError("UModel 未确认加载原版游戏包，请检查 Paks 目录。")

    def _probe(self, args, root, work):
        # Probe an absent package before publishing anything to the cache.
        probe = [args[0], "-save", "-game=ue4.27", "-path=" + str(root),
                 *(s for s in args if s.startswith("-aes=")), "/Game/__BPStudio_MountCheck__"]
        return subprocess.run(probe, cwd=work,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout

    def view(self, args):
        if not self.enabled:
            if not self._base_checked and (self.pak / "~mods").is_dir():
                with tempfile.TemporaryDirectory(prefix="bp-base-") as work:
                    self.check_base_order(self._probe(args, self.pak, work))
                self._base_checked = True
            return str(self.pak)
        if self._temp is None:
            temp = tempfile.TemporaryDirectory(prefix="bpm-")
            root = Path(temp.name)
            try:
                self._stage(root)
                self._check_order(self._probe(args, root, root))
            except BaseException:
                temp.cleanup()
                raise
            self._temp = temp
        return self._temp.name

    def close(self):
        if self._temp is not None:
            self._temp.cleanup()
            self._temp = None

    def report(self, resources):
        matches = {}
        for relative in resources:
            key = relative.replace("\\", "/").lstrip("/")
            folder, _, name = key.rpartition("/")
            key = folder + "/" + name.partition(".")[0]
            if owner := self.owners.get(key.casefold()):
                matches[key] = owner
        conflicts = {key.casefold(): self.conflicts[key.casefold()] for key in matches
                     if key.casefold() in self.conflicts}
        return dict(detected=self.detected, priority=list(self.files), unindexed=self.unindexed,
                    conflicts=conflicts, matched=matches)


def _section_slots(data, start, model, count):
    """Match UE4 cooked LOD sections by index ranges, independent of glTF material order."""
    meshes = model["meshes"]
    if len(meshes) != 1:
        raise ValueError("无法唯一确定 LOD 网格")
    sections = meshes[0]["primitives"]
    if not 0 < len(sections) <= 256:
        raise ValueError("LOD 分区数无效")
    # UE4.27 FSkelMeshRenderSection: strip flags, uint16 MaterialIndex,
    # uint32 BaseIndex, uint32 NumTriangles. LOD begins with a section count.
    slots = {}
    base = 0
    for i, prim in enumerate(sections):
        indices = model["accessors"][prim["indices"]]["count"]
        if indices <= 0 or indices % 3 or prim.get("mode", 4) != 4:
            raise ValueError("LOD 分区不是索引三角面")
        signature = struct.pack("<II", base, indices // 3)
        pos = data.find(signature, start + (4 if i else 8))
        while pos >= 0:
            flags, slot = struct.unpack_from("<HH", data, pos - 4)
            if flags == 1 and slot < count and (i or struct.unpack_from("<I", data, pos-8)[0] == len(sections)):
                break
            pos = data.find(signature, pos + 1)
        if pos < 0:
            raise ValueError(f"第 {i+1} 个分区与原网格不一致")
        index = prim["material"]
        if slots.setdefault(index, slot) != slot:
            raise ValueError("同一占位材质关联多个原始槽位")
        start = pos + 8
        base += indices
    return slots


def mod_material_candidate(name):
    return name.startswith("dummy_material_") or bool(
        re.fullmatch(r"M_CH_(?:[FM]\d{3}_)?(?:bdu|bdl|cloak)_[\w-]+", name, re.I))


def _skeletal_table(asset):
    from bp_garments.garment_asset import package_exports
    from bp_assets.part_presets import names_from_header
    from bp_assets.player_parts import properties
    header = asset.read_bytes()
    names = names_from_header(header)
    exports = package_exports(header, names, asset.with_suffix(".uexp").read_bytes())
    data, = [raw for kind, name, raw in exports.values()
             if kind == "SkeletalMesh" and name == asset.stem]
    _, pos = properties(names, data)
    # UObject GUID flag, strip flags, FBoxSphereBounds, FSkeletalMaterial array.
    guid, flags, count = struct.unpack_from("<iH28xI", data, pos)
    pos += 38
    if guid or flags != 1 or not 0 < count <= 256:
        raise ValueError("不支持的骨骼网格材质表布局")
    return header, names, data, pos, count


def disabled_sections(asset, model):
    """Skip only disabled, unassigned UE4.27 costume sections exported as placeholders."""
    _, _, data, table, count = _skeletal_table(asset)
    mesh, = model["meshes"]
    sections = mesh["primitives"]
    if not 1 < len(sections) <= 256:
        return set()
    first = model["accessors"][sections[0]["indices"]]["count"]
    # Match the whole LOD0 section table. A dummy slot by itself may be a
    # missing MOD material, and physical mesh data need not be present.
    pos = data.find(struct.pack("<IH", len(sections), 1), table + count * 40)
    while pos >= 0 and struct.unpack_from("<II", data, pos + 8) != (0, first // 3):
        pos = data.find(struct.pack("<IH", len(sections), 1), pos + 1)
    if pos < 0:
        return set()
    pos += 4
    hidden = set()
    base = vertex = 0
    for i, prim in enumerate(sections):
        flags, slot, offset, triangles, _, _, _, start, mappings = struct.unpack_from(
            "<HHIIIBIII", data, pos)
        vertices = model["accessors"][prim["attributes"]["POSITION"]]["count"]
        if (flags != 1 or slot >= count or offset != base or start != vertex
                or not triangles or prim.get("mode", 4) != 4
                or triangles * 3 != model["accessors"][prim["indices"]]["count"]
                or mappings not in (0, vertices, 5 * vertices)):
            return set()
        # FMeshToMeshVertData, BoneMap, vertex metadata, FClothingSectionData,
        # then the two arrays of FDuplicatedVerticesBuffer before bDisabled.
        pos += 29 + mappings * 64
        bones, = struct.unpack_from("<I", data, pos)
        pos += 4 + 2 * bones
        size, duplicates = struct.unpack_from("<I26xI", data, pos)
        pos += 34 + 4 * duplicates
        pairs, = struct.unpack_from("<I", data, pos)
        pos += 4 + 8 * pairs
        disabled, = struct.unpack_from("<I", data, pos)
        pos += 4
        if size != vertices or pairs != vertices or disabled not in (0, 1):
            return set()
        ref, = struct.unpack_from("<i", data, table + slot * 40)
        name = model["materials"][prim["material"]].get("name", "")
        if disabled and ref == 0 and name.startswith("dummy_material_"):
            hidden.add(i)
        base += 3 * triangles
        vertex += vertices
    return hidden if len(hidden) < len(sections) else set()


def skeletal_materials(asset, model):
    """Verify glTF placeholders and NPC variant slots against FSkeletalMaterial imports."""
    from bp_garments.garment_asset import override_reference
    header, names, data, pos, count = _skeletal_table(asset)
    slots = _section_slots(data, pos + count * 40, model, count)
    result = {}
    for index, slot in slots.items():
        imported = model["materials"][index].get("name", "")
        if not mod_material_candidate(imported):
            continue
        ref, = struct.unpack_from("<i", data, pos + slot * 40)
        if ref >= 0:
            continue  # Null material or a local export, not an external package.
        package, name = override_reference(header, names, ref)
        if not imported.startswith("dummy_material_"):
            # A repacked mesh can retain the base slot name while referencing an
            # _exNN instance. Never replace an unrelated named material.
            if not (package.startswith("/Game/Character/Enpc/") and
                    (re.fullmatch(re.escape(imported) + r"_ex\d+", name, re.I) or
                     (imported == "M_CH_bdl_gca_000" and name == imported + "_1"))):
                continue
        if (not re.fullmatch(r"/Game/(?:[\w-]+/)+[\w-]+", package)
                or package.rsplit("/", 1)[1] != name):
            raise ValueError("MOD 材质引用路径无效")
        result[index] = package
    return result
