"""Blind selection check with three new sets of original Chinese short fiction.

Opt in via knowledge-voices. NATSUM_VOICE_FILE must be a JSON object of
three arrays of eight unlabelled stories. The optional report directory
must be new and private. Do not point it at a user's normal data directory.
The test uses only the resident model and isolated local shelf.
"""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid4

from knowledge.neural import LocalEncoder
from knowledge.store import Store
from live_novel_study import validate_turn, _reviews
from live_topic_library import conversation, report


PROMPTS=(
    '闭馆前，水族馆一名刚上班的饲养员发现，最后一个来看鱼的学生还在等那条已经移走的鱼。写他俩的相遇。',
    '雾散了，轮渡今天要开最后一趟。新接班的人在空座位上拾到一张明天的船票。写交班的两个人如何处置这张票。',
)
BRIEF='写一段约三百字的当代小说，第三人称。不要联网。只给正文，不加标题和说明。'
STYLE='参考所选知识库中这些文章的文风与叙事手法来写，保留新故事自己的内容。'


def install(root,path):
    raw=path.read_bytes()
    data=json.loads(raw)
    assert set(data)=={'A','B','C'} and all(len(rows)==8 for rows in data.values())
    store=Store(root,LocalEncoder())
    assert not store.list()['books']
    book=store.create('选读')['id']
    entries=[(sha256(text.encode()).hexdigest(),key,text) for key,items in data.items() for text in items]
    assert len({digest for digest,_,_ in entries})==24
    groups={k:[] for k in data}
    for i,(_,key,text) in enumerate(sorted(entries)):
        assert isinstance(text,str) and text.strip()
        source=store.ingest(book,text.encode(),f'篇目 {i+1:02d}.txt')
        assert not source['duplicate']
        groups[key].append(source['id'])
    return sha256(raw).hexdigest(),book,groups


def exercise(server,post,sid,kernel,model,work):
    digest,book,groups=install(Path(server.data_root),Path(os.environ['NATSUM_VOICE_FILE']))
    target=Path(os.environ['NATSUM_VOICE_DIR'])
    target.mkdir(mode=0o700)
    def check(n,key):
        session=uuid4().hex
        assert post('knowledge',dict(op='selection',sessionId=session)) is None
        ids=groups.get(key)
        if ids:post('knowledge',dict(op='bind',sessionId=session,book=book,sources=ids))
        prompt=PROMPTS[n]+BRIEF+(STYLE if ids else '')
        answer,calls,active,approvals,_=conversation(server,post,session,kernel,model,prompt,'fiction')
        text=validate_turn(server,session,answer,calls,approvals).strip()
        measures={}
        if ids:
            assert set(active.knowledge_scope['sources'])==set(ids)
            assert 'craft' in active.knowledge_retrieval['methods']
            if os.getenv('NATSUM_TEST_LEXICAL')=='1':assert active.knowledge_retrieval['encoder'] is None
        else:assert not getattr(active,'knowledge_scope',None)
        for owner,sources in groups.items():
            profile=post('knowledge',dict(op='search',book=book,mode='style',sources=sources,query='',draft=text))['craft']
            assert profile['sampledSources']==len(sources)
            measures[owner]=profile['overlap']['longestRun']
        summary=dict(question=n,selection=key,length=len(text),hash=sha256(text.encode()).hexdigest(),
                     reviews=_reviews(calls,text),longestShared=measures)
        with (target/f'{n}-{key}.txt').open('x',encoding='utf-8',newline='') as stream:
            stream.write(text)
        report(phase='voice-check',**summary)
        return summary
    results=[]
    for i,order in enumerate(('0BCA','C0AB')):
        for key in order:results.append(check(i,key))
    with (target/'summary.json').open('x',encoding='utf-8') as stream:
        json.dump(dict(kernel=kernel,model=model['id'],effort=model['defaultEffort'],sourceDigest=digest,
                       results=results),stream,ensure_ascii=False)
    print('PASS three unseen selections and unbound controls',flush=True)
