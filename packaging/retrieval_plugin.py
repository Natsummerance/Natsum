"""Build opt-in E5 packs independently of the Natsum application archive."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
SOURCES=json.loads((ROOT/'packaging/retrieval-sources.json').read_bytes())
LOCK=ROOT/'backend/natsum-service/knowledge/packs.json'
TARGETS=('darwin-arm64','darwin-x64','linux-x64','win32-x64')


def sha(path):
    with path.open('rb') as handle:return hashlib.file_digest(handle,'sha256').hexdigest()


def obtain(base,allow):
    for name,spec in SOURCES.items():
        path=base/name
        if not path.exists() and allow:
            subprocess.run(['curl','--fail','--location','--proto','=https','--proto-redir','=https',
                            '--retry','3','--output',str(path),spec['url']],check=True)
        if path.stat().st_size!=spec['size'] or sha(path)!=spec['sha256']:
            raise ValueError('Source hash mismatch: '+name)


def pack(target,base,dest):
    name='Natsum-Retrieval-1-'+target+'.zip'
    output=dest/name
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_STORED) as z:
        def add(key,src):
            entry=zipfile.ZipInfo(key)
            entry.create_system=3
            entry.external_attr=0o100644<<16
            with z.open(entry,'w') as out:
                if hasattr(src,'read'):shutil.copyfileobj(src,out,1024**2)
                else:out.write(src)
        if target=='e5-fp32':
            for f in ('model.onnx','tokenizer.json','tokenizer_config.json'):
                with (base/f).open('rb') as stream:add('model/'+f,stream)
            add('licenses/E5.txt',b'intfloat/multilingual-e5-small\nhttps://huggingface.co/intfloat/multilingual-e5-small\n'
                +SOURCES['model.onnx']['url'].encode()+b'\n\n'+(base/'1.31.1.LICENSE').read_bytes())
        else:
            # The latest Node distribution dropped Intel Mac. Keep its last
            # supported release isolated, on every other platform use current ORT.
            suffix='-intel' if target=='darwin-x64' else ''
            version=SOURCES['onnxruntime-node'+suffix+'.tgz']['version']
            platform,arch=target.split('-')
            for package in ('onnxruntime-node','onnxruntime-common','tokenizers'):
                part=package+('' if package=='tokenizers' else suffix)
                root='node_modules/'+('@huggingface/' if package=='tokenizers' else '')+package+'/'
                with tarfile.open(base/(part+'.tgz')) as tar:
                    for info in sorted(tar,key=lambda x:x.name):
                        if not info.isfile() or not info.name.startswith('package/'):continue
                        file=info.name[len('package/'):]
                        if file.startswith('/') or '..' in file.split('/'):raise ValueError('Invalid package path')
                        keep=(file in ('package.json','LICENSE') or
                              package=='tokenizers' and file in ('dist/tokenizers.cjs','dist/tokenizers.mjs') or
                              package=='onnxruntime-node' and (
                                file.startswith('dist/') and file.endswith('.js') or
                                file.startswith('bin/napi-v6/'+platform+'/'+arch+'/')) or
                              package=='onnxruntime-common' and file.startswith('dist/cjs/') and
                                file.endswith(('.js','.json')))
                        if keep:
                            # 1.31.1 publishes two identical copies. The binding loads the ABI filename.
                            if file.endswith('/libonnxruntime.1.31.1.dylib'):
                                continue
                            with tar.extractfile(info) as stream:add(root+file,stream)
            for notice in ['LICENSE','ThirdPartyNotices.txt']:
                add('licenses/onnxruntime/'+notice,(base/(version+'.'+notice)).read_bytes())
    members={}
    with zipfile.ZipFile(output) as z:
        for entry in z.infolist():
            with z.open(entry) as f:
                members[entry.filename]=hashlib.file_digest(f,'sha256').hexdigest()
    return {'file':name,'size':output.stat().st_size,'sha256':sha(output),
            'contents':hashlib.sha256(json.dumps(members,sort_keys=True).encode()).hexdigest()}


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--source',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--fetch',action='store_true')
    p.add_argument('--write-lock',action='store_true')
    args=p.parse_args()
    for path in (args.source,args.output):path.mkdir(parents=True,exist_ok=True)
    obtain(args.source,args.fetch)
    packs={target:pack(target,args.source,args.output) for target in ('e5-fp32',*TARGETS)}
    if args.write_lock:LOCK.write_text(json.dumps(packs,indent=2)+'\n')
    elif packs!=json.loads(LOCK.read_bytes()):raise ValueError('Plugin assets do not match the release lock')
    for item in packs.values():print(item['sha256'],item['file'],item['size'])


if __name__=='__main__':main()
