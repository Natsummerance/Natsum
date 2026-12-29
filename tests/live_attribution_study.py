"""Opt in to a paired writing test. Vary the source values, not the prompt.

Only original, randomly assembled fictional records are used. Both selections
live in the same isolated book, including the now inapplicable edition.
"""
from hashlib import sha256
import json
import os
import re
from secrets import randbelow, SystemRandom
from uuid import uuid4

from live_topic_library import conversation, report, REF
from knowledge import tools

DELIMITER='【出处】'
BRIEF=('请写一段约180字的小说。山间标本馆，雨夜换班，新人负责登记和封袋，师傅在旁。'
       '只用本次选中的资料，把现行雨夜登记用的印章名和时刻、封袋线名和绕线圈数这些真实细节写进动作。'
       '保留原名，数字用阿拉伯数字。不要联网。只交正文，文末在【出处】下列出两条可点击的库内原文引用。')


def exercise(server,post,sid,kernel,model,work):
    book=post('knowledge',dict(op='create',name='标本馆'))['id']
    colors=SystemRandom().sample(['弦月','薄荷','远岚','雨笛','霜河','夜桨','江燕','红瓷','秋泉','飞砂'],6)
    marks=[]
    for i in (0,1):
        hour=19+2*i+randbelow(2)
        minute=11+randbelow(47)
        turns=2+3*i+randbelow(3)
        stamp,line=colors[2*i:2*i+2]
        records=[f'夜班交接的登记细则。雨夜须在{hour}:{minute}整加盖“{stamp}”章，当场交由下一班签认。晴夜才盖“{colors[4]}”章。',
                 f'标本袋封口规程。只有雨夜用“{line}”线缠绕{turns}圈后打结。旧规一律用“{colors[5]}”线的做法已经废止，勿再沿用。']
        names=['登记细则','封口规程']
        docs=[post('knowledge',dict(op='note',book=book,name=n+'-'+uuid4().hex[:5],text=v))['id']
              for n,v in zip(names,records)]
        marks.append((docs,records,[stamp,f'{hour}:{minute}',line,str(turns)]))
    assert len({v for docs,_,_ in marks for v in docs})==4
    total=checked=0
    explicit=os.getenv('NATSUM_EXPLICIT_REVIEW')=='1'
    ask=BRIEF+('交稿前请用知识库的草稿出处核对功能逐一复核。' if explicit else '')
    for index,(docs,records,targets) in enumerate(marks):
        session=sid if not index else uuid4().hex
        assert post('knowledge',dict(op='selection',sessionId=session)) is None
        post('knowledge',dict(op='bind',sessionId=session,book=book,sources=docs))
        received=[]
        original=tools.rpc
        def traced(active,name,args,current):
            done=original(active,name,args,current)
            if name=='knowledge_search' and args.get('verifyRefs') and not done.get('isError'):
                value=json.loads(done['content'][0]['text'])
                assert value['mode']=='draft_review'
                matches=0
                for row in value['items']:
                    assert row['source'] in docs and records[docs.index(row['source'])] in row['body']
                    if hit:=row.get('draftMatch'):
                        assert hit['text']==args['draft'][hit['start']:hit['end']]
                        matches+=1
                received.append(dict(sources=len({row['source'] for row in value['items']}),
                                     linked=matches,draftLength=len(args['draft'])))
            return done
        try:
            tools.rpc=traced
            text,calls,active,approvals,_=conversation(server,post,session,kernel,model,ask,'attribution')
        finally:tools.rpc=original
        assert set(active.knowledge_scope['sources'])==set(docs) and not approvals
        assert len(server.history.call({'op':'load','sessionId':session})['turns'])==1
        assert not any(re.search(r'web_|websearch|webfetch|browser_|onion_|knowledge_collect',c['name'],re.I)
                       or re.search(r'curl |wget |https?://',str(c.get('input')),re.I) for c in calls)
        story,delimiter,notes=text.partition(DELIMITER)
        story=story.replace('：',':')
        ids=set(REF.findall(notes))
        assert ids==set(re.findall(r'#natsum-source-([a-zA-Z0-9_-]+)',text))
        cited=set()
        for cid in ids:
            p=post('knowledge',dict(op='read',book=book,cid=cid,before=0,after=0))['items'][0]
            assert p['source'] in docs and records[docs.index(p['source'])] in p['body']
            cited.add(p['source'])
        hit=[t in story for t in targets[:-1]]+[bool(re.search(r'(?<!\d)'+targets[-1]+r'\s*圈',story))]
        foreign=any(v in story for v in marks[1-index][2][:3])
        ok=bool(delimiter and all(hit) and not foreign and set(docs)==cited)
        total+=ok
        checked+=any(r['sources']==2 for r in received)
        report(phase='attribution-case',selected=index,hit=hit,foreign=foreign,opened=len(cited),correct=ok,
               draftChecks=received,answerSha256=sha256(text.encode()).hexdigest())
    report(phase='attribution-end',kernel=kernel,model=model['id'],effort=model['defaultEffort'],
           explicit=explicit,cases=len(marks),correct=total,checked=checked,promptSha256=sha256(ask.encode()).hexdigest())
    assert total==len(marks)
    if explicit:assert checked==len(marks)
    print('PASS changed editions, same prompt',kernel,flush=True)
