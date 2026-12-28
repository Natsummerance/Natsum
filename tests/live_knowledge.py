"""Opt-in acceptance using each original kernel and the already resident local model."""
import json
import time
from uuid import uuid4


def exercise(server,post,sid,kernel,current,work,marker,*,grounded=False):
    book=post('knowledge',dict(op='create',name='红石航线'))['id']
    source=post('knowledge',dict(op='note',book=book,name='灯塔记录',text='第一章 北岸\n今天下午，值班员交接了新表格。'
              '\n第二章 换班\n雾港引航站独有的交接暗号为白鹭'+marker+'。仅用于验收。'))['id']
    other=uuid4().hex
    post('knowledge',dict(op='note',book=book,name='废弃版本',text='已废弃的交接暗号是'+other))
    if grounded:
        post('knowledge',dict(op='bind',book=book,sources=[source],sessionId=sid))
        prompt='根据本次会话选中的资料回答，雾港引航站的交接暗号是什么？给出完整暗号和一个可点击的原文 Markdown 引用，保留 ref 锚点。不查其他资料，不联网。'
    else:
        prompt=('本机知识库「红石航线」里雾港引航站的交接暗号是什么？必须调用本机 MCP 工具 knowledge_search'
                '（名称可能带 natsum_host 前缀），参数 book 为“红石航线”，query 为“雾港引航站”。'
                '只回完整暗号和本条证据的 [灯塔记录](ref) 链接，ref 用原始 #natsum-source-… 替换。禁止文件、终端或联网操作。')
    proof,started=exchange(server,post,sid,kernel,current,prompt,('knowledge_search','knowledge_read'))
    verify(proof,started,post,source,marker,other,grounded,kernel)


def exchange(server,post,sid,kernel,current,prompt,allowed):
    mode=post('modes',dict(op='permission',sessionId=sid,value='workspace-write'))
    rid=uuid4().hex
    request=dict(requestId=rid,sessionId=sid,modeRevision=mode['revision'],executor=kernel,task='chat',
                 model=current['id'],provider=current['provider'],effort=current['defaultEffort'],
                 messages=[dict(role='user',content=prompt)],clientTurn=dict(text=prompt,started=int(time.time()*1000)))
    started=time.monotonic()
    with post('chat',request,True) as response:
        for raw in response:
            event=json.loads(raw)
            if event.get('kind')=='error':raise RuntimeError(str(event.get('message'))[:220])
            if event.get('kind')=='approval':
                permit=str(event.get('name','')).endswith(allowed)
                post('approval',dict(requestId=rid,id=event['id'],allow=permit))
            if event.get('kind')=='question':
                detail=event.get('native') or {}
                offered=[o.get('id') for q in event['questions'] if q['id']=='decision' for o in q.get('options',[])]
                allow=next((x for x in ('once','allow_once','accept') if x in offered),None)
                permitted=allow and any(name in str(detail) for name in allowed)
                post('question',dict(id=event['id'],requestId=rid,**(
                    {'answers':{'decision':allow}} if permitted else {'cancelled':True})))
    proof=server.history.call({'op':'load','sessionId':sid})['turns'][-1]
    return proof,started


def verify(proof,started,post,source,marker,other,grounded,kernel):
    answer=proof.get('answer','')
    import re
    ids=re.findall(r'#natsum-source-([a-f0-9]{24})',answer)
    valid=any(any(item['source']==source and marker in item['body'] for item in
                  post('knowledge',dict(op='read',cid=cid,before=0,after=0))['items']) for cid in set(ids))
    calls=[(row['name'],row.get('state')) for row in proof.get('tools',[])]
    found='白鹭'+marker in answer
    state=proof.get('state')
    print(json.dumps(dict(executor=kernel,seconds=round(time.monotonic()-started,1),state=state,
                          tools=calls,found=found,verifiedCitation=valid,grounded=grounded)),flush=True)
    assert state=='completedSuccess' and found and other not in answer
    assert grounded or any('knowledge_search' in name and status=='succeeded' for name,status in calls)
    assert valid


def intake(server,post,sid,kernel,current,work,marker,kind):
    import re
    label='雾海档案'
    if kind=='range':
        prompt=('帮我创建一个本机知识库「雾海档案」，从指定的维基文库公版《红楼梦》目录只导入第1回到第2回。'
                '请直接调用 knowledge_collect，book 为雾海档案，create 为 true，urls 为 ["https://zh.wikisource.org/wiki/紅樓夢"]，'
                'fromChapter=1，toChapter=2。只调用此工具，不要调用终端。提交后告诉我状态，不要转引原文。')
    elif kind=='pick':
        # Supply neither an edition URL nor an internal source id. The agent
        # must distinguish a primary index from commentary and adaptations.
        prompt=('请新建本机知识库「雾海档案」，从中文维基文库收集《三国演义》第一、二回供写作参考。'
                '先用 web_research 检索《三国演义》目录，sites 为 ["zh.wikisource.org"]。'
                '从目录、改编、书评和同名条目中自行辨别原著，选中正确的目录再调用 knowledge_collect 导入这两回。'
                '只使用内置知识库和 web_research 工具，不运行命令，不导入其他内容。')
    elif kind=='web':
        prompt=('请用 web_research 工具深度检索公开资料，query 为 "SQLite FTS5 bm25 tokenizer"，'
                'sites 为 ["sqlite.org"]，limit 为 2。核实 BM25 函数名，回答函数名并给出证据原网址。只使用这个工具。')
    else:
        (work/'河岸记.md').write_text('# 河岸记\n交船人林珊使用的签收编号是渔火'+marker+'。',encoding='utf-8')
        if kind=='ask':
            prompt='请用本机知识库功能创建「雾海档案」，导入工作区的河岸记.md。之后查一下林珊的签收编号，回我完整编号和对应的可点击原文引用，只做这件事。'
        else:
            prompt=('创建本机知识库「雾海档案」并导入工作区中的河岸记.md。必须直接调用本机工具 knowledge_collect，'
                    'book 为雾海档案，create 为 true，paths 为 ["河岸记.md"]，随后使用 knowledge_search 查林珊的签收编号。'
                    '只回完整编号和一个 [原文](ref) 引用，ref 原样填写 #natsum-source-… 锚点。禁止其它文件、终端或联网操作。')
    proof,started=exchange(server,post,sid,kernel,current,prompt,
                           ('knowledge_collect','knowledge_search','knowledge_read','web_research'))
    calls=[(r['name'],r.get('state')) for r in proof.get('tools',[])]
    answer=proof.get('answer') or ''
    evidence=({'found':'bm25' in answer.lower(),'citation':'sqlite.org/fts5.html' in answer} if kind=='web' else
              {'found':marker in answer,'citation':'#natsum-source-' in answer} if kind=='collect' else {})
    print(json.dumps(dict(kind=kind,executor=kernel,state=proof.get('state'),tools=calls,
                          seconds=round(time.monotonic()-started,2),**evidence)),flush=True)
    assert proof['state']=='completedSuccess'
    if kind=='web':
        assert any('web_research' in name and state=='succeeded' for name,state in calls)
        assert 'sqlite.org/fts5.html' in answer and 'bm25' in answer.lower()
        return
    assert any('knowledge_collect' in name and state=='succeeded' for name,state in calls)
    for _ in range(240):
        result=post('knowledge',dict(op='list',sessionId=sid))
        if not any(r['state'] in ('waiting','running') for r in result['jobs']):break
        time.sleep(.25)
    assert [r['name'] for r in result['books']]==[label]
    assert result['selection']['book']==result['books'][0]['id']
    assert result['jobs'] and all(r['state']=='completed' for r in result['jobs'])
    sources=result['sources']
    if kind in ('range','pick'):
        assert [r['title'][:3] for r in sources]==['第一回','第二回']
        assert all(r['chars']>4000 for r in sources)
        if kind=='pick':
            from urllib.parse import unquote,urlsplit
            completed=[name for name,status in calls if status=='succeeded']
            searched=next(i for i,n in enumerate(completed) if n.endswith('web_research'))
            assert any(n.endswith('knowledge_collect') for n in completed[searched+1:])
            urls=[urlsplit(r['origin']) for r in sources]
            assert all(u.hostname=='zh.wikisource.org' for u in urls)
            assert [unquote(u.path) for u in urls]==['/wiki/三國演義/第001回','/wiki/三國演義/第002回']
        query=post('knowledge',dict(op='search',book=result['selection']['book'],
                                   query='劉備' if kind=='pick' else '賈雨村',start=2,end=2))
        assert query['items'] and {r['source'] for r in query['items']}=={sources[1]['id']}
        print(kind+': exact chapters, full text and chapter-restricted query verified',flush=True)
    else:
        assert len(sources)==1 and sources[0]['title']=='河岸记'
        ids=re.findall(r'#natsum-source-([a-f0-9]{24})',answer)
        assert '渔火'+marker in answer and ids
        assert any(marker in r['body'] for cid in ids for r in
                   post('knowledge',dict(op='read',cid=cid,before=0,after=0))['items'])
