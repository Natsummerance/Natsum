"""Snapshot an explicit source allowlist; no git staging, network or runtime state."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile

ROOT = Path(__file__).resolve().parents[1]


def collect():
    policy=json.loads((ROOT/'packaging/source-manifest.json').read_text())
    for name in policy.get('removed_files',[]):
        if (ROOT/name).exists():raise ValueError('Removed source unexpectedly exists: '+name)
    excluded=tuple(Path(p) for p in policy['exclude_trees']+policy.get('exclude_files',[]))
    files={}
    def add(path):
        relative=path.relative_to(ROOT)
        if path.is_symlink():raise ValueError('Source symlink must be reviewed: '+str(relative))
        if (any(relative.is_relative_to(item) for item in excluded)
            or any(part in policy['exclude_names'] for part in relative.parts)
            or str(relative).endswith(tuple(policy['exclude_suffixes']))):return
        if (path.name.startswith('.env') and path.name!='.env.example') or path.suffix in {'.db','.sqlite','.sqlite3','.pem','.key'}:
            raise ValueError('Private state is not a source input: '+str(relative))
        if path.is_file():files[relative.as_posix()]=path
    for name in policy['files']:
        path=ROOT/name
        if not path.is_file():raise FileNotFoundError(name)
        add(path)
    for name in policy['trees']:
        start=ROOT/name
        if not start.is_dir():raise FileNotFoundError(name)
        for parent,dirs,names in os.walk(start,followlinks=False):
            dirs[:]=[d for d in dirs if d not in policy['exclude_names']
                     and not any((Path(parent)/d).relative_to(ROOT).is_relative_to(p) for p in excluded)]
            for filename in names:add(Path(parent)/filename)
    for name in policy['required']:
        if name not in files:raise FileNotFoundError('Missing required source: '+name)
    rows=[]
    for name,path in sorted(files.items()):
        with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        rows.append({'path':name,'size':path.stat().st_size,'sha256':digest})
    return policy,files,rows


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--write',action='store_true',help='Write the source tarball after code freeze')
    parser.add_argument('--manifest-out',type=Path,help='Optional exact per-file manifest for review/isolated checkout')
    args=parser.parse_args()
    policy,files,rows=collect()
    manifest={'version':policy['version'],'files':rows,'removedFiles':policy.get('removed_files',[]),'separateAssets':policy['separate_assets']}
    payload=(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n').encode()
    if args.manifest_out:
        args.manifest_out.parent.mkdir(parents=True,exist_ok=True)
        args.manifest_out.write_bytes(payload)
    result={'version':policy['version'],'files':len(rows),'bytes':sum(r['size'] for r in rows),'archive_written':False}
    if args.write:
        target=ROOT/'.release/artifacts'/('Natsum-'+policy['version']+'-source.tar.gz')
        target.parent.mkdir(parents=True,exist_ok=True)
        partial=target.with_suffix('.partial')
        recorded={row['path']:row for row in rows}
        with partial.open('wb') as sink,gzip.GzipFile(fileobj=sink,mode='wb',filename='',mtime=0) as zipped,tarfile.open(fileobj=zipped,mode='w|') as archive:
            for name,path in sorted(files.items()):
                content=path.read_bytes()
                if len(content)!=recorded[name]['size'] or hashlib.sha256(content).hexdigest()!=recorded[name]['sha256']:
                    raise ValueError('Source changed during snapshot; freeze and retry: '+name)
                info=archive.gettarinfo(str(path),arcname='Natsum/'+name)
                info.uid=info.gid=0;info.uname=info.gname='';info.mtime=0
                archive.addfile(info,io.BytesIO(content))
            info=tarfile.TarInfo('Natsum/SOURCE-MANIFEST.json');info.size=len(payload);info.mtime=0;info.mode=0o644
            archive.addfile(info,io.BytesIO(payload))
        os.replace(partial,target)
        with target.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        result.update(archive_written=True,archive=str(target.relative_to(ROOT)),sha256=digest)
    print(json.dumps(result))


if __name__=='__main__':main()
