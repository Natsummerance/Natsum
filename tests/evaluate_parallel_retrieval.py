"""Cross-language retrieval using the unmodified Google DeepMind XQuAD data.

Supply a local copy of xquad.en.json and xquad.zh.json from
https://github.com/google-deepmind/xquad/tree/7d30520c717524000f0d9d2f9c10a069acd9d285
No dataset or downloaded weights are bundled. This measures retrieval of
the annotated paragraph in a different language, not QA accuracy or F1.
"""
import argparse
from collections import Counter
from contextlib import closing
import sqlite3
import sys
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import time

from live_corpus_retrieval import Store, embed_pending, engine_options, isolated_engine
from knowledge import study

REVISION='7d30520c717524000f0d9d2f9c10a069acd9d285'
DIGESTS={
    'en':'e4c57d1c9143aaa1c5d265ba5987a65f4e69528d2a98f29d6e75019b10344f29',
    'zh':'691d0b3359bc6b8faa8de931dfdfe21d50a65861ae348e32a0d1a0190b0c8835',
}


def load(folder,language):
    data=(folder/f'xquad.{language}.json').read_bytes()
    if sha256(data).hexdigest()!=DIGESTS[language]:
        raise ValueError('Expected XQuAD revision '+REVISION)
    contexts=[]
    questions={}
    for topic in json.loads(data)['data']:
        for paragraph in topic['paragraphs']:
            index=len(contexts)
            contexts.append(paragraph['context'])
            for pair in paragraph['qas']:
                # Neither answers nor translated questions are indexed.
                questions[pair['id']]=(index,pair['question'])
    assert len(set(contexts))==len(contexts)==240 and len(questions)==1190
    return contexts,questions


def fingerprint(engine):
    """Don't combine results from different rankers, runtimes or revisions."""
    code=Path(__file__).resolve()
    package=code.parents[1]/'backend/natsum-service/knowledge'
    h=sha256(json.dumps([REVISION,engine.name,sys.version,sqlite3.sqlite_version]).encode())
    modules='store retrieval corpus_search corpus_text corpus neural identity documents plugin corpus_semantic corpus_quotes terminology reading_links study transfer synthesis craft revision sequences'
    for path in [code,code.with_name('live_corpus_retrieval.py'),
                 *(package/(module+'.py') for module in modules.split()),package/'kSimplifiedVariant.txt']:
        h.update(sha256(path.read_bytes()).digest())
    return h.hexdigest()


def checkpoint(db):
    # The database only holds measurements for completed public questions.
    # Interrupted queries, unanswered RPCs, passage text and secrets stay out.
    db.execute('''CREATE TABLE IF NOT EXISTS results(
        stamp TEXT,lang TEXT,key TEXT,rank INTEGER,related INTEGER,seconds REAL,
        PRIMARY KEY(stamp,lang,key))''')


def interrogate(store,book,query,answer_sources,ident,engine):
    start=time.monotonic()
    result=study.search(store,book,query,limit=8,neural=bool(engine.name))
    elapsed=time.monotonic()-start
    if result.get('degraded') or result.get('indexPending'):
        raise RuntimeError('Incomplete index or retrieval engine unavailable: '+','.join(result.get('methods',())))
    for i,hit in enumerate(result['items'],1):
        if hit['source']!=answer_sources[ident]:continue
        exact=store.read(book=book,ref=hit['ref'],before=0,after=0)['items']
        assert len(exact)==1 and exact[0]['source']==answer_sources[ident] and exact[0]['body']==hit['body']
        return i,bool(hit.get('related')),elapsed
    return 0,False,elapsed


def run(root,engine,source,target,fixtures,sample,db):
    stamp=fingerprint(engine)
    selected=engine.name
    contexts,answers=fixtures[target]
    questions=fixtures[source][1]
    assert answers.keys()==questions.keys()
    store=Store(root,engine)
    book=store.create(target)['id']
    sources=[]
    for text in contexts:
        raw=text.encode()
        label=sha256(raw).hexdigest()[:20]+'.txt'
        sources.append(store.ingest(book,raw,label)['id'])
    assert len(set(sources))==240
    if engine.name:
        while embed_pending(store,batch=8):pass
        assert all(r['segments']==r['indexed'] for r in store.list(book)['sources'])
    if stamp!=fingerprint(engine):raise RuntimeError('Retrieval code changed during indexing')
    print('ready',source,target,len(sources),flush=True)
    refs={key:sources[n] for key,(n,_) in answers.items()}
    order=sorted(refs,key=lambda key:sha256(key.encode()).digest())
    chosen=set()
    ranks=Counter()
    partial=Counter()
    times=[]
    reused=0
    for key in order:
        if sample and refs[key] in chosen:continue
        chosen.add(refs[key])
        params=stamp,source,key
        previous=db.execute('SELECT rank,related,seconds FROM results WHERE stamp=? AND lang=? AND key=?',params).fetchone()
        if previous:
            pos,indirect,elapsed=previous
            assert 0<=pos<=8 and indirect in (0,1) and (pos or not indirect) and elapsed>=0
            reused+=1
        else:
            try:pos,indirect,elapsed=interrogate(store,book,questions[key][1],refs,key,engine)
            except RuntimeError:
                print('incomplete',source,len(times)+1,sha256(key.encode()).hexdigest()[:12],flush=True)
                raise
            if engine.name!=selected:raise RuntimeError('Engine changed during evaluation')
            with db:db.execute('INSERT INTO results VALUES (?,?,?,?,?,?)',(*params,pos,indirect,elapsed))
        times.append(elapsed)
        ranks[pos]+=1
        if indirect:partial[pos]+=1
        if len(times)%100==0:print('queries',source,len(times),flush=True)
    if stamp!=fingerprint(engine):raise RuntimeError('Retrieval code changed during evaluation')
    assert len(chosen)==240 and len(times)==(240 if sample else 1190)
    hits=len(times)-ranks[0]
    report=dict(revision=REVISION,stamp=stamp,reused=reused,engine=engine.name or 'lexical',queryLanguage=source,documentLanguage=target,
                documents=len(sources),questions=len(times),top1=ranks[1],top3=sum(ranks[i] for i in range(1,4)),
                top8=hits,top8Direct=hits-sum(partial.values()),indirect=sum(partial.values()),verifiedLinks=hits,
                mrr8=round(sum(ranks[i]/i for i in range(1,9))/len(times),4),
                medianMs=round(median(times)*1000,2),sample=sample,retries=getattr(engine,'retries',0))
    print(json.dumps(report),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    engine_options(parser).add_argument('--lexical',action='store_true')
    parser.add_argument('--sample',action='store_true',help='One question per passage, chosen by stable ID hash')
    parser.add_argument('--checkpoint',type=Path,help='Optional local results database for resuming a full run')
    args=parser.parse_args()
    fixtures={k:load(args.folder,k) for k in DIGESTS}
    with isolated_engine(args) as (root,engine),closing(sqlite3.connect(args.checkpoint or ':memory:')) as db:
        checkpoint(db)
        for source,target in [('zh','en'),('en','zh')]:
            if hasattr(engine,'retries'):engine.retries=0
            run(root,engine,source,target,fixtures,args.sample,db)


if __name__=='__main__':main()
