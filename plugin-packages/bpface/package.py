"""Package only the Studio adapter and its own source, never the upstream workbench."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def package(exe, dest):
    if exe.name != 'BP-Face-Studio.exe':
        raise ValueError('Expected BP-Face-Studio.exe')
    here = Path(__file__).resolve().parent
    files = {p.name: p.read_bytes() for p in (exe, here/'Studio.cs', here/'README.txt', here/'package.py')}
    dest.mkdir(exist_ok=True, parents=True)
    target = dest / 'bpface.zip'
    with ZipFile(target, 'w') as archive:
        for name, data in files.items():
            info = ZipInfo(name)
            info.create_system = 0
            archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    spec = dict(id='bpface', version='0.2.3', title='PluginBPFace', description='PluginBPFaceHelp',
                entry=exe.name, sha256=sha256(target.read_bytes()).hexdigest(),
                files={name: sha256(data).hexdigest() for name, data in files.items()})
    target.with_suffix('.json').write_bytes((json.dumps(spec, indent=2)+'\n').encode('utf-8'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('exe', type=Path)
    parser.add_argument('--out-dir', type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    package(args.exe, args.out_dir)
