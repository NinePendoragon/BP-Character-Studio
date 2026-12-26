"""Build the bundled C# plugins in a new directory and compare their payloads."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from zipfile import ZipFile

if __package__:
    from .package_l4d2_plugin import DEST, rebuild
else:
    from package_l4d2_plugin import DEST, rebuild


def build_identity(data):
    """Locate the two variable fields emitted by the Framework C# compiler.

    This is only for comparing these two small managed launchers. Installer
    digests always cover every byte of both the archive and its entries.
    """
    pe = struct.unpack_from('<I', data, 0x3c)[0]
    if data[:2] != b'MZ' or data[pe:pe+4] != b'PE\0\0':
        raise ValueError('Expected a Windows launcher')
    if data.count(b'BSJB') != 1 or data.count(b'#GUID\0') != 1:
        raise ValueError('Unexpected CLR metadata layout')
    root = data.index(b'BSJB')
    stream = data.index(b'#GUID\0')
    offset, size = struct.unpack_from('<II', data, stream-8)
    guid = root + offset
    if not (pe + 12 < root < stream - 8 and stream + 8 <= guid <= len(data)-16 and size == 16):
        raise ValueError('Expected a single module GUID')
    return pe + 8, guid


def check_launcher(reference, built):
    # Use identical offsets in both images. Any other difference needs review.
    timestamp, guid = build_identity(reference)
    if build_identity(built) != (timestamp, guid) or (
            reference[:timestamp] != built[:timestamp] or
            reference[timestamp+4:guid] != built[timestamp+4:guid] or
            reference[guid+16:] != built[guid+16:]):
        raise ValueError('Launcher differs outside the COFF timestamp and module GUID')


def read_bundle(folder, name):
    spec = json.loads((folder / f'{name}.json').read_bytes())
    path = folder / f'{name}.zip'
    if sha256(path.read_bytes()).hexdigest() != spec['sha256']:
        raise ValueError(f'{name}: incorrect archive hash')
    with ZipFile(path) as archive:
        if archive.namelist() != list(spec['files']):
            raise ValueError(f'{name}: incorrect archive contents or order')
        payload = {key: archive.read(key) for key in spec['files']}
    for key, data in payload.items():
        if sha256(data).hexdigest() != spec['files'][key]:
            raise ValueError(f'{name}: incorrect hash for {key}')
    return spec, payload


def compare(dest, name):
    reference, files = read_bundle(DEST, name)
    rebuilt, outputs = read_bundle(dest, name)
    for key in ('files', 'sha256'):
        del reference[key], rebuilt[key]
    if reference != rebuilt or files.keys() != outputs.keys():
        raise ValueError(f'{name}: package manifest differs')
    for key, data in files.items():
        if key == reference['entry']:
            check_launcher(data, outputs[key])
        elif data != outputs[key]:
            raise ValueError(f'{name}: source differs for {key}')
    print(f'{name}: verified {len(files)} files including rebuilt launcher')


def build(dest):
    windows = Path(os.environ['SystemRoot'])
    csc = windows / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    gac = windows / 'Microsoft.NET/assembly/GAC_MSIL/System.Management.Automation'
    automation, = gac.glob('v4.0_*/System.Management.Automation.dll')
    dest.mkdir(parents=True, exist_ok=False)
    common = [csc, '/nologo', '/codepage:65001', '/target:winexe', '/optimize+']
    face = dest / 'BP-Face-Studio.exe'
    l4d2 = dest / 'BP-L4D2-Studio.exe'
    subprocess.run([*common, f'/out:{face}', DEST / 'bpface/Studio.cs'], check=True)
    subprocess.run([*common, '/platform:x64', f'/reference:{automation}', f'/out:{l4d2}',
                    DEST / 'l4d2/launcher/Studio.cs'], check=True)
    subprocess.run([sys.executable, DEST / 'bpface/package.py', face, '--out-dir', dest], check=True)
    rebuild(l4d2, dest)
    for name in ('bpface', 'l4d2'):
        compare(dest, name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path, help='New output folder outside the source tree')
    build(parser.parse_args().destination.resolve())
