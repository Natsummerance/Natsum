"""Restore Pi's fixed npm dependency tree locally; never use global npm install."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--npm',default='npm')
    parser.add_argument('--check',action='store_true',help='Check an existing project-local tree without installing')
    args=parser.parse_args()
    lock=ROOT/'docs/pi-native-package-lock.json'
    pinned=json.loads(lock.read_text())
    receipt=json.loads((ROOT/'docs/pi-runtime-lock.json').read_text())
    directory=ROOT/'backend/natsum-pi'
    if not args.check:
        package={'name':pinned['name'],'private':True,**pinned['packages']['']}
        (directory/'package.json').write_text(json.dumps(package,indent=2)+'\n')
        shutil.copyfile(lock,directory/'package-lock.json')
        subprocess.run([args.npm,'ci','--ignore-scripts','--no-audit','--no-fund'],cwd=directory,check=True)
    for name,digest in receipt['sha256'].items():
        path=directory/'node_modules'/name
        with path.open('rb') as source:actual=hashlib.file_digest(source,'sha256').hexdigest()
        if actual!=digest:raise ValueError('Pinned Pi file differs: '+name)
    print(json.dumps({'version':receipt['version'],'checked_files':len(receipt['sha256']),'global_install':False}))


if __name__=='__main__':main()
