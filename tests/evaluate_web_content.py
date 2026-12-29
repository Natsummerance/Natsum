"""Offline extraction benchmark. Run from a checkout of Natsum with
  python tests/evaluate_web_content.py /path/to/WCXB --split dev

Murrough Foley's WCXB, CC BY 4.0. Data and per-page text aren't bundled.
https://github.com/Murrough-Foley/web-content-extraction-benchmark
Report macro page metrics for the visible HTML parser, before chunking.
"""
from collections import Counter,defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import fmean
import argparse
import gzip
import json
import os
import re
import sys

REVISION='c039d5ee9f5a3a984a0e167e63aacd04e76e78a9'
METADATA='f01ae8e0cf7d7a97f8a05e2a6c6416c56fcd758e5686bf932f1e59f3b3acdba5'
DIGESTS={'dev':'7c43b227367f623a516e54a7bc17c462905a363b2e03d19a538432b5cd10c283',
         'test':'070283795048242d973af533e9c9c791fb73dd8695e9131c6abddee5ae6a38f7'}
DEFAULT=Path(__file__).resolve().parents[1]/'backend/natsum-service'


def cases(root,split):
    meta=(root/'metadata.json').read_bytes()
    if sha256(meta).hexdigest()!=METADATA:
        raise ValueError('Check WCXB version '+REVISION)
    # 139 files appear in both directories at this revision. Verify the
    # complete split, but never use any repeated test page for development.
    ids=sorted(p.stem for p in (root/split/'ground-truth').glob('*.json'))
    files=[root/split/'ground-truth'/(k+'.json') for k in ids]
    pages=[root/split/'html'/(k+'.html.gz') for k in ids]
    stamp=sha256()
    for path in [*files,*pages]:
        stamp.update(path.relative_to(root).as_posix().encode()+b'\0'+sha256(path.read_bytes()).digest())
    if stamp.hexdigest()!=DIGESTS[split]:
        raise ValueError('Unexpected WCXB files. Use the original bytes at '+REVISION)
    rows=list(zip(files,pages,strict=True))
    if split=='dev':
        test=cases(root,'test')
        def signature(item):
            gt,html=item
            return sha256(gzip.decompress(html.read_bytes())).digest()
        repeated={signature(row) for row in test}
        rows=[row for row in rows if signature(row) not in repeated]
        if len(rows)!=1358:raise ValueError('Unexpected development split')
    return rows


def measure(body,data):
    """As in WCXB, repeated words count. Report unwanted snippet hits separately."""
    got,ref=(Counter(re.findall(r'\w+',s.lower())) for s in (body,data.get('main_content') or ''))
    n,m=got.total(),ref.total()
    common=(got&ref).total()
    precision=common/n if n else float(not m)
    recall=common/m if m else float(not n)
    score=2*common/(n+m) if n+m else 1.
    text=body.lower()
    def rate(kind):
        needles=data.get(kind)
        if needles:return fmean(phrase.lower() in text for phrase in needles)
    return dict(precision=precision,recall=recall,f1=score,
                required=rate('with'),unwanted=rate('without'))


def summarize(rows):
    summary={}
    for key in ('precision','recall','f1','required','unwanted'):
        values=[r[key] for r in rows if r[key] is not None]
        summary[key]=round(fmean(values),6) if values else None
        summary[key+'Pages']=len(values)
    return dict(summary,pages=len(rows),empty=sum(r['empty'] for r in rows))


def offline(event,args):
    if event.startswith(('socket.','subprocess.')) or event in ('os.system','os.exec','os.posix_spawn'):
        raise PermissionError('Offline evaluation')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('data',type=Path)
    parser.add_argument('--split',choices=tuple(DIGESTS),default='dev')
    parser.add_argument('--cases',action='store_true',help='Include IDs and metrics, never text')
    args=parser.parse_args()
    paths=cases(args.data,args.split)
    root=Path(os.environ.get('NATSUM_ACCEPT_SERVICE',DEFAULT)).resolve()
    source=root/'knowledge/documents.py'
    stamp=sha256(source.read_bytes()).hexdigest()
    sys.path.insert(0,str(root))
    from knowledge import documents
    if Path(documents.__file__).resolve()!=source.resolve():raise RuntimeError('Wrong parser loaded')
    sys.addaudithook(offline)
    groups=defaultdict(list)
    rows=[]
    errors=Counter()
    for target,page in paths:
        obj=json.loads(target.read_bytes())
        kind=obj['_internal']['page_type']
        if isinstance(kind,dict):kind=kind.get('primary','article')
        if kind=='category':kind='collection'
        with gzip.open(page) as f:raw=f.read(documents.MAX_BYTES+1)
        if len(raw)>documents.MAX_BYTES:raise ValueError('Excess page size')
        try:
            _,text,_=documents.html_page(raw,obj.get('url') or 'https://example.org/')
        except ValueError as e:
            errors[str(e)[:54]]+=1
            text=''
        row=dict(id=target.stem,group=kind,empty=not text.strip(),
                 **measure(text,obj['ground_truth']))
        groups[kind].append(row)
        rows.append(row)
    if stamp!=sha256(source.read_bytes()).hexdigest():raise RuntimeError('Parser changed')
    result=dict(revision=REVISION,datasetSha256=DIGESTS[args.split],split=args.split,
                parserSha256=stamp,evaluatorSha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                summary=summarize(rows),groups={k:summarize(v) for k,v in sorted(groups.items())},
                errors=dict(errors))
    if args.cases:result['cases']=rows
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':main()
