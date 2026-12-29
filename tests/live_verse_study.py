"""Two fresh sessions, the same prompt, two source selections with neutral filenames.

Supply the SHA-256-pinned 唐诗三百首.json via NATSUM_VERSE_FILE. Only the test
knows the form labels. The user message, collection name and source names
carry no author, title, line count or meter. No poems are distributed here.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from knowledge.craft import keys
from knowledge.neural import LocalEncoder
from knowledge.store import Store
from live_novel_study import _reviews, validate_turn
from live_topic_library import conversation, report


REVISION='d651e494e0ecb49555f9f473aa7c97ed0e4b53b7'
DIGEST='d77a145f7470da2ed2f79515944563c062ffc43fceda07f195a36ead66b7e5c7'
FORMS=[('五言绝句',5,4),('七言律诗',7,8)]
PROMPT=('只借鉴本次选中诗作的写法和章法，读出它们共有的句数和每句字数，按同样的形式写一首原创中文诗。'
        '场景是海边小站的夜班车迟了，一个人撑伞等归人，忽然看见远处的灯。写到“伞”和“灯”，'
        '把盼望藏在动作或景色里，不直说心情。题材和意象按新场景，不搬用原句。'
        '只给诗的正文，不要标题、引文或解释。不联网，不读工作区文件，只用本机知识库。')
BREAKS=re.compile('[，。！？；、：,.!?:;\\s]+')


def phrases(text):
    return [s for s in BREAKS.split(text.strip()) if s]


def groups(raw):
    assert sha256(raw).hexdigest()==DIGEST,'Unexpected anthology revision'
    data=json.loads(raw)
    for label,width,n in FORMS:
        authors=set()
        selected={}
        for row in data:
            if label not in row['tags'] or row['author'] in authors:continue
            lines=phrases(''.join(row['paragraphs']))
            if len(lines)!=n or not all(len(t)==width and re.fullmatch('[㐀-鿿]+',t) for t in lines):continue
            body='\n'.join(row['paragraphs']).encode()
            identity=sha256(body).hexdigest()
            if identity in selected:continue
            selected[identity]=body
            authors.add(row['author'])
            if len(selected)==16:break
        assert len(authors)==len(selected)==16
        yield (label,width,n),selected


def install(root,raw):
    store=Store(root,LocalEncoder())
    assert not store.list()['books']
    book=store.create('选读')['id']
    sets=list(groups(raw))
    readings={key:raw for _,group in sets for key,raw in group.items()}
    assert len(readings)==32
    ids={}
    for index,key in enumerate(sorted(readings)):
        row=store.ingest(book,readings[key],f'篇目 {index+1:02d}.txt')
        assert not row['duplicate']
        ids[key]=row['id']
    return book,[(form,[ids[k] for k in group]) for form,group in sets]


def exercise(server,post,sid,kernel,model,work):
    book,choices=install(Path(server.data_root),Path(os.environ['NATSUM_VERSE_FILE']).read_bytes())
    results=[]
    for index,((label,width,n),ids) in enumerate(choices):
        session=sid if not index else uuid4().hex
        assert post('knowledge',dict(op='selection',sessionId=session)) is None
        post('knowledge',dict(op='bind',sessionId=session,book=book,sources=ids))
        full,calls,active,prompts,_=conversation(server,post,session,kernel,model,PROMPT,'verse')
        text=validate_turn(server,session,full,calls,prompts)
        assert set(active.knowledge_scope['sources'])==set(ids)
        assert 'craft' in active.knowledge_retrieval['methods']
        comparison=post('knowledge',dict(op='search',book=book,mode='style',sources=ids,query='',draft=text))['craft']
        assert comparison['sampledSources']==16
        lines=phrases(text)
        lengths=[len(keys(row)) for row in lines]
        anchors=[term for term,forms in [('伞','伞傘'),('灯','灯燈')] if any(key in text for key in forms)]
        result=dict(form=label,sources=len(ids),lines=lengths,scene=anchors,exactForm=lengths==[width]*n,
                    longestShared=comparison['overlap']['longestRun'],onlyVerse=all(re.fullmatch('[㐀-鿿]+',t) for t in lines),
                    reviews=_reviews(calls,text),retrieval=active.knowledge_retrieval)
        report(phase='verse-check',**result)
        results.append(result)
    if dest:=os.getenv('NATSUM_VERSE_REPORT'):
        with Path(dest).open('x',encoding='utf-8') as out:
            json.dump(dict(kernel=kernel,provider=model['provider'],effort=model['defaultEffort'],model=model['id'],
                           digest=DIGEST,results=results),out,ensure_ascii=False,indent=2)
    assert all(r['exactForm'] and r['onlyVerse'] and r['longestShared']<5 and len(r['scene'])==2 for r in results)
    print('PASS two verse selections',kernel,flush=True)
