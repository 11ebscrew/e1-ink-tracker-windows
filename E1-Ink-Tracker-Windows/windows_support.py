"""Windows paths; never copy or print Studio account credentials."""
import os
from pathlib import Path


def configure(module):
    for base in (os.environ.get('APPDATA'), os.environ.get('LOCALAPPDATA')):
        if base:
            module.PROFILE_CANDIDATES.insert(0, str(Path(base) / 'eufyMake Studio Profile'))


def find_ca(region):
    explicit = os.environ.get('EUFY_CA_FILE')
    if explicit:
        if not Path(explicit).is_file():
            raise FileNotFoundError('EUFY_CA_FILE does not point to a certificate file.')
        return explicit
    roots = []
    if os.environ.get('EUFY_STUDIO_DIR'):
        roots.append(Path(os.environ['EUFY_STUDIO_DIR']))
    for base in ('LOCALAPPDATA', 'ProgramFiles', 'ProgramFiles(x86)'):
        if os.environ.get(base):
            for name in ('eufyMake Studio', 'AnkerMake Studio'):
                roots.append(Path(os.environ[base]) / name)
    region = (region or 'US').lower()
    names = list(dict.fromkeys([f'make-{region}.crt', 'make-us.crt']))
    for name in names:
        for root in roots:
            for sub in ('', 'resources/crt'):
                path = root / sub / name
                if path.is_file():
                    return str(path)
    raise FileNotFoundError('Studio certificate not found. Install eufyMake Studio, or set EUFY_STUDIO_DIR to its installation folder.')
