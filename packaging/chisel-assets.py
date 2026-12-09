"""Prepare exact official Chisel releases; no global installation or configuration."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--mirror',choices=['https://gh-proxy.com/'])
    args=parser.parse_args()
    lock=json.loads((ROOT/'docs/chisel-runtime-lock.json').read_text())
    cache=ROOT/'.release/cache';cache.mkdir(exist_ok=True)
    for platform,asset in lock['assets'].items():
        archive=cache/asset['name']
        def verified(path):
            if not path.is_file():return False
            with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()==asset['sha256']
        url=f"https://github.com/jpillora/chisel/releases/download/v{lock['version']}/{asset['name']}"
        if not verified(archive):
            partial=archive.with_suffix('.partial')
            for candidate in [url]+([args.mirror+url] if args.mirror else []):
                result=subprocess.run(['curl','--proxy','','-fLsS','--connect-timeout','12','--max-time','35','-o',str(partial),candidate])
                if result.returncode==0 and verified(partial):partial.replace(archive);break
            else:raise RuntimeError('Official Chisel asset did not pass SHA-256: '+platform)
        target=ROOT/'runtime/deps/chisel'/platform;target.mkdir(parents=True,exist_ok=True)
        with gzip.open(archive,'rb') as source,(target/'chisel').open('wb') as sink:shutil.copyfileobj(source,sink)
        (target/'chisel').chmod(0o755)
        license_file=target/'LICENSE'
        subprocess.run(['curl','--proxy','','-fLsS','--connect-timeout','12','--max-time','25','-o',str(license_file),f"https://raw.githubusercontent.com/jpillora/chisel/v{lock['version']}/LICENSE"],check=True)
        (target/'SOURCE.json').write_text(json.dumps({**lock,'platform':platform,'asset':asset},indent=2)+'\n')
        print(platform+': verified Chisel '+lock['version'],flush=True)


if __name__=='__main__':main()
