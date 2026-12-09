"""Restore Linux native files pruned from the existing official Mac ZCode runtime."""
import base64
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

ROOT=Path(__file__).resolve().parents[1]


def main():
    lock=json.loads((ROOT/'docs/zcode-linux-native-lock.json').read_text())
    cache=ROOT/'.release/cache';cache.mkdir(exist_ok=True)
    overlay=ROOT/'runtime/deps/zcode-linux'
    plugins=['node-repl-host','browser-use-plugin','zcode-cua-plugin']
    for row in lock['packages']:
        archive=cache/(row['name'].replace('@','').replace('/','-')+'-'+row['version']+'.tgz')
        algorithm,encoded=row['integrity'].split('-',1)
        expected=base64.b64decode(encoded)
        def valid(path):
            if not path.is_file():return False
            with path.open('rb') as stream:return hashlib.file_digest(stream,algorithm).digest()==expected
        if not valid(archive):
            partial=archive.with_suffix('.partial')
            subprocess.run(['curl','--proxy','','-fLsS','--connect-timeout','12','--max-time','90',
                            '-o',str(partial),row['tarball']],check=True)
            if not valid(partial):raise ValueError('Official npm integrity mismatch: '+row['name'])
            partial.replace(archive)
        selected=plugins if row['name'].startswith('@img/') else ['zcode-cua-plugin']
        with tarfile.open(archive) as bundle:
            for entry in bundle:
                if not entry.isfile() or not entry.name.startswith('package/'):continue
                relative=Path(entry.name).relative_to('package')
                if relative.is_absolute() or '..' in relative.parts:raise ValueError('Invalid npm entry')
                if row['name']=='koffi' and not (re.match(r'^build/koffi/linux_x64[^/]*/',str(relative)) or relative.name.startswith('LICENSE')):continue
                for plugin in selected:
                    target=overlay/'packages'/plugin/'node_modules'/row['name']/relative
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with bundle.extractfile(entry) as source,target.open('wb') as sink:shutil.copyfileobj(source,sink)
        print(row['name']+' '+row['version']+': official integrity verified',flush=True)
    (overlay/'LINUX-NATIVE-SOURCE.json').write_text(json.dumps(lock,indent=2)+'\n')


if __name__=='__main__':main()
