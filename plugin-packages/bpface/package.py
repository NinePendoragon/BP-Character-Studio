"""Package our launcher and source only. Pass the compiled .exe path."""
from hashlib import sha256
from pathlib import Path
import json
import sys
from zipfile import ZIP_DEFLATED, ZipFile

here = Path(__file__).resolve().parent
exe = Path(sys.argv[1])
assert exe.name == 'BP-Face-Studio.exe'
files = {p.name: p.read_bytes() for p in (exe, here/'Studio.cs', here/'README.txt', here/'package.py')}
package = here.with_suffix('.zip')
with ZipFile(package, 'w', ZIP_DEFLATED) as archive:
    for name, data in files.items():
        archive.writestr(name, data)
spec = dict(id='bpface', version='0.2.2', title='PluginBPFace', description='PluginBPFaceHelp',
            entry=exe.name, sha256=sha256(package.read_bytes()).hexdigest(),
            files={name: sha256(data).hexdigest() for name, data in files.items()})
package.with_suffix('.json').write_text(json.dumps(spec, indent=2)+'\n', encoding='utf-8')
