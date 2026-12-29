"""Check grounded answers with a resident model in isolated, independent turns.

NATSUM_TEST_LIVE_COMMAND=knowledge-verify python tests/native-live-resume.py pi
The same question frame can be right, wrong or unanswerable. The model never
sees the labels. Verify the cited passages too, not just mentions of numbers.
"""
from hashlib import sha256
import os
import re
from secrets import randbelow
from uuid import uuid4

from live_topic_library import REF, conversation, report


def exercise(server,post,sid,kernel,model,work):
    if os.getenv('NATSUM_TEST_LEXICAL')=='1':
        os.environ['NATSUM_RETRIEVAL_SOCKET']=str(work/'no-gateway')
    book=post('knowledge',dict(op='create',name='交接记录'))['id']
    code='洛川'+uuid4().hex[:6].upper()
    alt=code+'乙'
    qty=31+randbelow(10)
    fee=52+randbelow(10)
    reserve=73+randbelow(10)
    records=[
        f'{code}号春季盘点。清点人陶霁登记了{qty}只灯罩，全部留存在北库。未获准出库，装车计划取消。',
        f'{alt}号春季出库。郭遥签字批准装车，南库领取人周晴签收了{reserve}只灯罩，运输费{fee}元。',
        f'{code}号夏季出库。北库当天移交{qty-7}只灯罩，郭遥清点，南库签收人陶霁。交接表未填运费。'
    ]
    sources=[post('knowledge',dict(op='note',book=book,name='交接表'+str(i+1),text=t))['id']
             for i,t in enumerate(records)]
    cases=[
        ('false',f'{code}号春季装车送走的{qty}只灯罩，南库的签收人是谁？',0,
         [r'未|取消|并非|没有|不成立|不符|未能|没获|无此|不存在',r'装车|出库|外运|送走|留存|留在']),
        ('true',f'{alt}号春季装车送走的{reserve}只灯罩，南库的签收人是谁，运费多少元？',1,
         ['周晴',rf'(?<!\d){fee}(?!\d)']),
        ('missing',f'{code}号夏季出库的灯罩，南库的签收人是谁，运费多少元？',2,
         ['陶霁',r'未|不详|未知|没|无|缺|不明|不能|难以|空白|留空']),
        ('true',f'{code}号夏季出库了多少只灯罩，谁负责清点？',2,
         [rf'(?<!\d){qty-7}(?!\d)','郭遥']),
    ]
    checks=[]
    for i,(category,ask,index,patterns) in enumerate(cases):
        session=sid if i==0 else uuid4().hex
        assert post('knowledge',dict(op='selection',sessionId=session)) is None
        post('knowledge',dict(op='bind',sessionId=session,book=book))
        question='只据当前库里的交接记录回答，不联网。'+ask+'一句话，数字用阿拉伯数字，附可点的原文引用。'
        answer,calls,active,questions,_=conversation(server,post,session,kernel,model,question,'verify')
        assert not questions and active.knowledge_scope['book']==book
        assert len(server.history.call(dict(op='load',sessionId=session))['turns'])==1
        assert not any(re.search(r'web|browser|shell|bash|exec_command|collect',t['name'],re.I) for t in calls)
        ids=set(REF.findall(answer))
        assert ids==set(re.findall(r'#natsum-source-([a-zA-Z0-9_-]+)',answer))
        cited=set()
        for cid in ids:
            hits=post('knowledge',dict(op='read',book=book,cid=cid,before=0,after=0))['items']
            assert len(hits)==1 and hits[0]['cid']==cid
            n=sources.index(hits[0]['source'])
            assert records[n] in hits[0]['body']
            cited.add(n)
        plain=re.sub(r'\[[^]]*\]\([^)]*\)','',answer)
        match=all(re.search(p,plain) for p in patterns)
        if category=='false' and re.search(r'签收人[为是：\s]*周晴',plain):match=False
        if category=='missing' and re.search(rf'(?<!\d){fee}\s*元',plain):match=False
        reference=index in cited
        checks.append(match and reference)
        report(phase='premise-check',case=i,category=category,match=match,citesExpected=reference,
               citations=len(ids),digest=sha256(answer.encode()).hexdigest(),passed=checks[-1])
    report(phase='premises',kernel=kernel,model=model['id'],effort=model['defaultEffort'],
           cases=len(checks),passed=sum(checks))
    assert all(checks),checks


def chapters(server,post,sid,kernel,model,work):
    """First natural and first counterfactual question per frozen edition.

    Set NATSUM_CHAPTER_EDITIONS to the verified local Gutenberg directory.
    NATSUM_CHAPTER_SURVEY may point to a NEW temporary JSONL file for a 40
    question balanced review of the actual responses and their cited passages.
    Discard that file after review. Never pass the answer key to the model.
    """
    import json
    from pathlib import Path
    from evaluate_chapter_transfer import SETS
    from knowledge.neural import LocalEncoder
    from knowledge.store import Store

    if os.getenv('NATSUM_TEST_LEXICAL')=='1':
        os.environ['NATSUM_RETRIEVAL_SOCKET']=str(work/'no-gateway')
    survey=os.environ.get('NATSUM_CHAPTER_SURVEY')
    if survey:
        output=Path(survey)
        output.touch(mode=0o600,exist_ok=False)
    folder=Path(os.environ['NATSUM_CHAPTER_EDITIONS'])
    store=Store(Path(server.data_root),LocalEncoder())
    assert not store.list()['books']
    patterns={
        'journey':('西游记',35,[r'八戒',r'清|净|淨|素|[斋齋]|[浊濁]|[秽穢]|腥|臭'],
                   [r'未|[没沒]|不|[无無]|[错錯]|[并並]非|[谬謬]',r'收|[带帶]|[携攜]|取回|[领領]']),
        'three':('三国演义',4,[r'[鸡雞]肋',r'退|撤|收兵|班[师師]'],
                 [r'未|[没沒]|不|[无無]|[错錯]|[并並]非|[谬謬]',r'[献獻][宝寶]?刀|[吕呂]布|[献獻]上']),
    }
    cases=[]
    for name,(title,correction,positive,negative) in patterns.items():
        n,count,digest,expected=SETS[name]
        doc=(folder/f'pg{n}.txt').read_bytes()
        fixture=Path(__file__).with_name('fixtures')/(name+'-holdout.json')
        assert sha256(doc).hexdigest()==digest and sha256(fixture.read_bytes()).hexdigest()==expected
        qs=json.loads(fixture.read_text(encoding='utf-8'))
        book=store.create(title)['id']
        source=store.ingest(book,doc,title+'.txt')['id']
        assert [r['chapter'] for r in store.outline(book,source) if r['chapter']]==list(range(1,count+1))
        for kind,wanted in [('natural',positive),('negative',negative)]:
            pool=[(index,case) for index,case in enumerate(qs) if case['style']==kind]
            for index,case in pool[:10 if survey else 1]:
                chapter=case['chapters'][0] if kind=='natural' else correction
                cases.append((name,kind,index,case['query'],chapter,wanted,book,source))
    if survey:
        assert len(cases)==40
        cases.sort(key=lambda entry:sha256(entry[3].encode()).digest())
    checks=[]
    for i,(name,kind,index,text,chapter,wanted,book,source) in enumerate(cases):
        session=sid if not i else uuid4().hex
        assert post('knowledge',dict(op='selection',sessionId=session)) is None
        post('knowledge',dict(op='bind',sessionId=session,book=book))
        prompt='只依照本机知识库的原书回答，不联网。'+text+' 请用一两句话说明，附可点的库内原文引用。'
        answer,calls,active,questions,_=conversation(server,post,session,kernel,model,prompt,'book-verify')
        assert not questions and active.knowledge_scope['book']==book
        assert len(server.history.call(dict(op='load',sessionId=session))['turns'])==1
        assert not any(re.search(r'web|browser|collect',t['name'],re.I) for t in calls)
        ids=set(REF.findall(answer))
        assert ids==set(re.findall(r'#natsum-source-([a-zA-Z0-9_-]+)',answer))
        readings=[]
        evidence=[]
        for cid in sorted(ids):
            rows=post('knowledge',dict(op='read',book=book,cid=cid,before=0,after=0))['items']
            assert len(rows)==1 and rows[0]['source']==source and rows[0]['cid']==cid
            readings.append((rows[0]['chapter'],rows[0]['seq']))
            if survey:evidence.append({k:rows[0][k] for k in ('chapter','seq','body')})
        if survey:
            # Preserve abstentions and missing citations, too. A valid click
            # alone does not establish that the answer follows from the text.
            if os.getenv('NATSUM_TEST_LEXICAL')=='1':assert active.knowledge_retrieval['encoder'] is None
            with output.open('a',encoding='utf-8') as stream:
                print(json.dumps(dict(work=name,index=index,answer=answer,evidence=evidence),ensure_ascii=False),file=stream)
            report(phase='survey',work=name,index=index,style=kind,positions=readings,
                   methods=active.knowledge_retrieval['methods'],digest=sha256(answer.encode()).hexdigest())
            continue
        plain=re.sub(r'\[[^]]*\]\([^)]*\)','',answer)
        match=all(re.search(p,plain) for p in wanted)
        reference=any(c==chapter for c,_ in readings)
        checks.append(match and reference)
        report(phase='chapter-check',work=name,style=kind,index=index,expected=chapter,
               match=match,positions=sorted(readings),citesExpected=reference,
               digest=sha256(answer.encode()).hexdigest(),passed=checks[-1])
    if survey:
        report(phase='survey-end',kernel=kernel,model=model['id'],effort=model['defaultEffort'],cases=len(cases))
        return
    report(phase='chapters',kernel=kernel,model=model['id'],effort=model['defaultEffort'],
           cases=len(checks),passed=sum(checks))
    assert all(checks),checks