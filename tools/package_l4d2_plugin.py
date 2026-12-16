"""Import a checked BP L4D2 Studio trial release without copying a development tree."""
import hashlib
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

DEST = Path(__file__).resolve().parents[1] / 'plugin-packages'
HOOK = (DEST / 'l4d2-hook.ps1').read_text(encoding='utf-8')


def package(source):
    version = re.fullmatch(r'BP-L4D2-Studio-([0-9a-z.-]+)-trial\.zip', source.name)[1]
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != source.with_suffix('.sha256').read_text(encoding='utf-8-sig').split()[0].lower():
        raise ValueError('Unexpected trial package digest')
    with ZipFile(source) as archive:
        files = {entry.filename: archive.read(entry) for entry in archive.infolist() if not entry.is_dir()}
    entry = 'BP-L4D2-Studio.exe'
    if not {entry, 'LICENSE', 'NOTICE.txt', 'launcher/Studio.cs', 'TRIAL.md'} <= files.keys():
        raise ValueError('Incomplete trial package')
    script = files['studio.ps1'].decode('utf-8-sig')
    marker = '$RunButton.Add_Click({ Start-StudioBuild })'
    if script.count(marker) != 1 or 'function Select-Blend(' not in script:
        raise ValueError('Review the Studio integration hook for this release')
    files['studio.ps1'] = script.replace(marker, marker + '\n' + HOOK).encode('utf-8-sig')
    files['NOTICE.txt'] += ('\nBP Character Studio plugin integration, 2026-12-16. '
                            'Modified studio.ps1 to accept an optional model and Blender path.\n'
                            f'Upstream {source.name} SHA-256 {digest}\n').encode()
    target = DEST / 'l4d2.zip'
    DEST.mkdir(exist_ok=True)
    with ZipFile(target, 'w', ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in files.items():
            info = ZipInfo(name)
            info.create_system = 0
            archive.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    manifest = dict(id='l4d2', version=version, title='PluginL4D2', description='PluginL4D2Help',
                    entry=entry, sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                    files={name: hashlib.sha256(data).hexdigest() for name, data in files.items()})
    target.with_suffix('.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    package(Path(sys.argv[1]))
