"""Prepare the locked upstream browser runtime inside this project only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--platform',default='darwin-arm64')
    parser.add_argument('--fetch',action='store_true')
    args=parser.parse_args()
    lock=json.loads((ROOT/'docs/electron-runtime-lock.json').read_text())
    spec=lock['platforms'][args.platform]
    cache=ROOT/'.release/cache';archive=cache/spec['file']
    cache.mkdir(parents=True,exist_ok=True)
    if not archive.is_file():
        if not args.fetch:raise SystemExit('Locked Electron archive is not prepared; use --fetch')
        partial=archive.with_suffix('.partial')
        url='https://github.com/electron/electron/releases/download/v'+lock['version']+'/'+spec['file']
        subprocess.run(['curl','--fail','--location','--retry','2','--connect-timeout','10',
            '--speed-limit','1024','--speed-time','30','--continue-at','-',
            '--output',str(partial),url],check=True)
        with partial.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        if digest!=spec['sha256']:raise ValueError('Electron archive hash mismatch')
        os.replace(partial,archive)
    with archive.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    if digest!=spec['sha256']:raise ValueError('Cached Electron archive hash mismatch')
    if args.platform!='darwin-arm64' or sys.platform!='darwin':raise SystemExit('This extraction target requires macOS')
    target=ROOT/'runtime/deps/electron'/args.platform
    executable=target/'Electron.app/Contents/MacOS/Electron'
    marker=target/'NATSUM-RUNTIME.json'
    if target.exists():
        if target.is_symlink() or not marker.is_file() or json.loads(marker.read_text()).get('sha256')!=digest or not executable.is_file():
            raise ValueError('Existing Electron runtime does not match the owned installation')
    else:
        target.parent.mkdir(parents=True,exist_ok=True)
        with zipfile.ZipFile(archive) as bundle:
            if any(Path(item.filename).is_absolute() or '..' in Path(item.filename).parts for item in bundle.infolist()):
                raise ValueError('Invalid Electron archive path')
        with tempfile.TemporaryDirectory(prefix='electron-',dir=target.parent) as temporary:
            staging=Path(temporary)/'runtime';staging.mkdir()
            # ditto preserves the original framework symlinks and executable bits.
            subprocess.run(['ditto','-x','-k',str(archive),str(staging)],check=True)
            (staging/'NATSUM-RUNTIME.json').write_text(json.dumps({'version':lock['version'],
                'sha256':digest,'source':lock['release']},indent=2)+'\n')
            staging.rename(target)
    print(json.dumps({'version':lock['version'],'executable':str(executable),'sha256':digest}))


if __name__=='__main__':main()
