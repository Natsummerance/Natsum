"""Fetch only the named target's locked inputs. No install scripts or global caches."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from urllib.parse import urlparse
from urllib.request import getproxies

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT / 'docs/desktop-assets-lock.json').read_text())
VC_LOCK = Path(__file__).with_name('windows-vc-runtime.json')
VC_RUNTIME = json.loads(VC_LOCK.read_text())
FILES = {**LOCK['files'], 'win32-x64/vc-runtime': VC_RUNTIME['asset']}
CACHE = ROOT / '.release/cache'
TARGETS = ('win32-x64', 'darwin-x64', 'linux-x64', 'darwin-arm64')
HOSTS = {'github.com', 'registry.npmjs.org', 'nodejs.org', 'files.pythonhosted.org',
         'download.visualstudio.microsoft.com'}


def checked(path, spec):
    algorithm = 'sha512' if 'sha512' in spec else 'sha256'
    if not path.is_file() or path.is_symlink():
        return False
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, algorithm).hexdigest() == spec[algorithm]


def asset(key, fetch=False, cache=CACHE):
    spec = FILES[key]
    url = urlparse(spec['url'])
    if (url.scheme != 'https' or url.hostname not in HOSTS or url.username or url.password
            or Path(spec['file']).name != spec['file']):
        raise ValueError('Unexpected asset origin: ' + key)
    result = cache / spec['file']
    if checked(result, spec):
        return result
    if not fetch:
        raise FileNotFoundError('Missing or unverified asset: ' + key)
    cache.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        dest = Path(tmp) / 'download'
        proxies = ['', getproxies().get('https', '')]
        for proxy in dict.fromkeys(proxies):
            run = subprocess.run([
                'curl', '--disable', '--proto', '=https', '--proto-redir', '=https',
                '--fail', '--location', '--silent', '--show-error', '--retry', '3',
                '--connect-timeout', '16', '--max-time', '900', '--proxy', proxy,
                '--output', str(dest), spec['url']])
            if run.returncode == 0:
                if not checked(dest, spec):
                    raise ValueError('Archive digest mismatch: ' + key)
                os.replace(dest, result)
                return result
    raise RuntimeError('Could not fetch ' + key)


def prepare(targets, fetch=False, workers=4):
    keys = ['zcode/koffi']
    if 'win32-x64' in targets:
        keys.extend(['nsis', 'winCodeSign'])
    keys.extend(k for k in FILES if k.partition('/')[0] in targets)

    def run(key):
        path = asset(key, fetch)
        print(f'Checked {key} ({path.stat().st_size:,} bytes)', flush=True)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(run, keys))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('targets', nargs='+', choices=TARGETS)
    cli.add_argument('--fetch', action='store_true')
    cli.add_argument('--workers', type=int, default=4)
    args = cli.parse_args()
    prepare(args.targets, args.fetch, args.workers)
