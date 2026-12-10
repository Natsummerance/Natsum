"""Prepare the two pinned fd assets in Natsum's own runtime; reuse its bundled rg."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--mirror', choices=['https://gh-proxy.com/'], help='Optional per-download fallback; official SHA-256 remains required')
    args=parser.parse_args()
    lock = json.loads((ROOT / 'docs/file-tools-lock.json').read_text())
    fd = lock['fd']
    cache = ROOT / '.release/cache'
    cache.mkdir(parents=True, exist_ok=True)
    for platform, asset in fd['assets'].items():
        archive = cache / asset['name']
        official_url = f"https://github.com/sharkdp/fd/releases/download/v{fd['version']}/{asset['name']}"
        downloaded_from = None
        def verified(path):
            if not path.is_file():
                return False
            with path.open('rb') as stream:
                return hashlib.file_digest(stream, 'sha256').hexdigest() == asset['sha256']
        if not verified(archive):
            partial = archive.with_suffix('.partial')
            url = official_url
            urls=[url]+([args.mirror+url] if args.mirror else [])
            for candidate in urls:
                result=subprocess.run(['curl', '--proxy', '', '-fLsS', '--connect-timeout', '12',
                                       '--max-time', '35', '-o', str(partial), candidate])
                if result.returncode==0:
                    downloaded_from=candidate
                    break
            else:raise RuntimeError('fd download did not complete: '+platform)
            if not verified(partial):
                partial.unlink(missing_ok=True)
                raise ValueError('Official fd SHA-256 mismatch: ' + platform)
            partial.replace(archive)
        destination = ROOT / 'runtime/deps/file-tools' / platform
        destination.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive) as bundle:
            for name in ('fd', 'LICENSE-MIT', 'LICENSE-APACHE'):
                member = next((entry for entry in bundle.getmembers()
                               if entry.isfile() and Path(entry.name).name == name), None)
                if member is None:
                    raise ValueError('fd archive is missing ' + name)
                with bundle.extractfile(member) as source, (destination / name).open('wb') as sink:
                    shutil.copyfileobj(source, sink)
        (destination / 'fd').chmod(0o755)
        record = {'upstream':fd['source'], 'version':fd['version'], 'platform':platform,
                  'archive':asset, 'official_url':official_url, 'license':fd['license']}
        if downloaded_from:
            record['download_url']=downloaded_from
        else:
            try:record['download_url']=json.loads((destination/'SOURCE.json').read_text()).get('download_url',official_url)
            except (OSError,ValueError):record['download_url']=official_url
        (destination/'SOURCE.json').write_text(json.dumps(record,indent=2)+'\n')
        print(platform + ': verified fd ' + fd['version'],flush=True)


if __name__ == '__main__':
    main()
