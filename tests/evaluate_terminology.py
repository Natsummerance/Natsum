"""Compare ordinary/sharded reading and explicit terminology with an independently prepared set."""
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend/natsum-service"))
from knowledge import study
from knowledge.store import Store

DIGESTS={'development': '3e799205dc426da62222098c7916199d1efb70d3f4bed9b7e32d2d44a19bfc39', 'holdout': '66b3bd0e3dda94f218f07d6d60e8bfbd1e877433cc15d4eae81112c0e5d50c76', 'transfer':'357e987dba127e894eb8f7c4044ef49f7a4ad93fdc2872569f677fc9d3e375e2'}

def evaluate(cases,sharded,limit):
    outcomes=[]
    with TemporaryDirectory() as temp:
        store=Store(Path(temp),SimpleNamespace(name=None))
        for num,x in enumerate(cases):
            book=store.create('校对'+str(num+1))['id']
            if sharded:
                raw='\n'.join(json.dumps(v,ensure_ascii=False) for v in x['paragraphs']).encode()
                doc=store.ingest_stream(book,io.BytesIO(raw),'记录.jsonl',shard_bytes=1)
            else:
                raw='\n'.join(f'# 第{i}章 记录\n{v}' for i,v in enumerate(x['paragraphs'],1)).encode()
                doc=store.ingest(book,raw,'记录.md')
            assert doc['segments']==len(x['paragraphs'])
            args=dict(limit=limit,mode='answer',neural=False)
            direct=store.search(book,x['q'],**args)
            expanded=study.search(store,book,x['q'],**args)
            def positions(result):
                indices=[]
                for item in result['items']:
                    p=store.read(item['cid'],book=book,before=0,after=0)['items'][0]
                    assert p['body']==item['body']==x['paragraphs'][p['seq']]
                    assert p['source']==doc['id']
                    indices.append(p['seq'])
                assert len(set(indices))==len(indices)<=limit
                return indices
            base=positions(direct)
            after=positions(expanded)
            used='terminology' in expanded['methods']
            negative=x['answer'] is None
            row=dict(id=num,case=x['case'],negative=negative,used=used,base=base,after=after)
            if not negative:
                row.update(baseHasBoth=all(x[k] in base for k in ('answer','link')),
                           hasBoth=all(x[k] in after for k in ('answer','link')),
                           baseHasAnswer=x['answer'] in base,hasAnswer=x['answer'] in after)
            outcomes.append(row)
    pos=[r for r in outcomes if not r['negative']]
    neg=[r for r in outcomes if r['negative']]
    metrics={k:sum(r[k] for r in pos) for k in ('baseHasBoth','hasBoth','baseHasAnswer','hasAnswer','used')}
    return dict(sharded=sharded,limit=limit,positive=len(pos),negative=len(neg),**metrics,
                ambiguousLinks=sum(r['used'] for r in neg),cases=outcomes)


if __name__=='__main__':
    for tag,digest in DIGESTS.items():
        raw=(Path(__file__).with_name('fixtures')/f'terminology-{tag}.json').read_bytes()
        assert sha256(raw).hexdigest()==digest
        cases=json.loads(raw)
        for sharded in (False,True):
            for n in (3,8):
                out=evaluate(cases,sharded,n)
                print(json.dumps(dict(set=tag,digest=digest,**out),ensure_ascii=False),flush=True)
