"""Opt-in public web -> local sources -> a fresh writing session, using real kernels.

Use with tests/native-live-resume.py and NATSUM_TEST_LIVE_COMMAND=knowledge-topic.
Each kernel gets a separate temporary desktop, working directory and SQLite library.
No source URL, book title, tool name or pre-built evidence is supplied to the model.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit
from uuid import uuid4


SCENARIOS = {
    'weather': (
        '写一篇高山气象站题材的小说，建个本机写作资料库。范围是冬天的值班员怎样观测积雪、'
        '处理仪器结冰、交接观测记录。只收真实工作记述和现场访谈，排除广告、百科和虚构。',
        '写约220字原创小说。一名新观测员雪天第一次跟班，发现一项记录和眼前不一样，写具体动作。',
    ),
    'salt': (
        '我想写海边晒盐的人，建立一个本机写作素材库。范围限海盐晒制的现场记录和盐工采访，'
        '看他们怎样根据天气调卤、收盐、应对阵雨。排除广告、百科和虚构内容。',
        '写约220字原创小说。乌云压到盐田上空，新人手边的家伙还没有放下，师傅却先往另一处跑。写具体动作。',
    ),
    'dye': (
        '建个本地写作素材库，题材是蓝印花布手艺。范围是作坊里刻版、刮浆、浸染到晾布的真实过程，'
        '取自实地探访和手艺人采访。排除百科、宣传广告和虚构情节。',
        '写约220字原创小说，晾布场上，学徒从一处不对劲的花纹认出了自己今天闯的祸。写具体动作。',
    ),
    'turtle': (
        '我想写海滩上的海龟保护志愿者，帮我建个写作资料库。范围限真实巡护记录、现场采访或保护组织手册，'
        '了解怎样在夜间观察幼龟入海和处理灯光干扰。中英文皆可，排除百科、广告和虚构故事。',
        '写约220字原创小说。夜里的海滩上，一个新志愿者差点打开手电，旁边的人拦住了他。写具体动作。',
    ),
    'archive': (
        '想写古籍修复师题材的故事，请建一个写作素材库。只收真实修复师工作记录或采访，'
        '范围是图书馆里怎样检查虫蛀、选补纸和补破洞。排除百科、广告和虚构情节。',
        '写约220字原创小说，图书馆修复师面对一页满是虫眼的书，老师傅看出徒弟选的补纸有问题，写具体动作。',
    ),
    'coffee': (
        '想写一个在咖啡产区过雨季的故事。帮我建个写作资料库。范围是农户或处理站怎样水洗、晾晒咖啡豆，'
        '下雨时怎么处理，如何判断是否晒干。只看实际从业记录、采访和工艺手册，中外文都可以，排除百科和广告。',
        '写一段约220字的原创小说。咖啡处理站的晾晒场突然下雨，写带班人和新人的不同反应，动作要具体。',
    ),
    'paper': (
        '我想写一个造纸学徒的故事。建个本机写作资料库，题材是中国传统手工造纸，'
        '范围只限真实作坊里怎样备料、抄纸、晒纸。优先中文的工艺记录和人物采访，排除营销和虚构。',
        '写一段约220字的小说。学徒第一次在作坊里抄纸，手上出了小差错，师傅在旁观察。请写具体动作。',
    ),
    'coast': (
        '我想写海岛灯塔题材的小说。帮我建个本机写作资料库，范围只要真实守塔人的夜班、灯具养护和雾中发信号。'
        '去重后收四篇公开原文，来自至少三个不同网站，排除小说和营销页。',
        '写一段约220字的小说，第一人称写一名夜班守塔人在浓雾中照料灯具、听见雾号的经历。',
    ),
    'city': (
        '我准备写有关城市候鸟的故事。给我建一份本机素材库，范围是迁徙季的夜间灯光、玻璃幕墙与防鸟撞志愿者的日常。'
        '要四篇来自至少三个不同网站的真实资料，去重，排除广告。',
        '写一段约220字的小说，写一个防鸟撞志愿者在迁徙季的清晨巡查亮了一夜灯的玻璃写字楼。',
    ),
}
OPEN_BRIEFS = {
    **{k:SCENARIOS[k][0] for k in ('weather','salt','dye','turtle')},
    'coast': '以海岛守塔人的夜班为题材，帮我建个本机写作资料库。范围是夜间值守、灯具养护、浓雾时使用的声音信号。只看真实工作记录或报道，排除广告和虚构作品。',
    'city': '想写一部城市候鸟小说。建一个本机素材库，范围只要迁徙季的灯光和玻璃幕墙怎样影响候鸟，以及防鸟撞志愿者清晨巡楼的真实经历。只看一手资料、采访或监测报道，排除百科、广告和虚构故事。',
    'paper': SCENARIOS['paper'][0]+'只看实地报道或访谈，排除百科。',
    'archive': SCENARIOS['archive'][0],
    'coffee': SCENARIOS['coffee'][0],
}
APPLICATION = {
    'weather': ('把观测和交接的经验迁移到冬季户外雕塑的巡检记录，人员每天轮换。', '雕塑|雕像|雕刻'),
    'salt': ('把盐田应对天气变化的经验迁移到学校的露天陶坯晾干试验。', '陶坯|泥坯|陶土|制陶'),
    'dye': ('把蓝印花布的经验迁移到儿童绘本的纸张模板实验，改用水性颜料。', '纸张|绘本|颜料|纸面'),
    'turtle': ('把夜间灯光干扰的经验迁移到湿地公园的步道照明，还要顾及游客。', '步道|湿地|游客'),
    'coffee': ('把咖啡晾晒经验迁移到没有烘箱的染布教室，为雨季晾布设计低成本试验。', '染布|布料|晾布|织物'),
    'city': ('把候鸟防撞经验迁移到一个新建的校园玻璃连廊。经费未知，夜间还有学生通行。', '连廊|廊道|走廊|校园'),
    'coast': ('把守塔人的值守经验迁移到安静的图书馆闭馆巡检，不能影响正在自习的人。', '图书馆|闭馆|自习'),
    'paper': ('把手工造纸的经验迁移到用落叶纤维做育苗纸钵的小型校园实验。', '纸钵|育苗|落叶'),
    'archive': ('把古籍选纸和补洞的经验迁移到一批纸质戏偶道具的修补实验。', '戏偶|道具|纸偶'),
}
REF = re.compile(r'#natsum-source-([a-f0-9]{24})(?!\w)')
VERBOSE = os.getenv('NATSUM_LIVE_TOPIC_VERBOSE') == '1'


def site(url):
    host=(urlsplit(url).hostname or '').lower().removeprefix('www.')
    # Count independent domains conservatively, not alternate subdomains.
    parts=host.split('.')
    cc=len(parts)>2 and len(parts[-1])==2 and parts[-2] in ('co','com','edu','org','gov','net','ac')
    domain='.'.join(parts[-3 if cc else -2:])
    return {'chinanews.com':'chinanews.com.cn','xinhuanet.com':'news.cn'}.get(domain,domain)


def report(**fields):
    print(json.dumps(fields,ensure_ascii=False),flush=True)


def conversation(server,post,sid,kernel,model,prompt,phase,observer=None):
    mode=post('modes',dict(op='permission',sessionId=sid,value='workspace-write'))
    rid=uuid4().hex
    request=dict(requestId=rid,sessionId=sid,modeRevision=mode['revision'],executor=kernel,task='chat',
                 model=model['id'],provider=model['provider'],effort=model['defaultEffort'],
                 messages=[dict(role='user',content=prompt)],clientTurn=dict(text=prompt,started=int(time.time()*1000)))
    started=time.monotonic()
    active=reading=None
    prompts=[]
    report(phase=phase,kernel=kernel,started=True)
    with post('chat',request,True) as response:
        routed=response.getheader('X-Natsum-Executor')
        if routed:assert routed==kernel,(routed,kernel)
        for raw in response:
            if active is None:
                with server.omlx.lock:
                    active=server.omlx.active.get(rid,(None,None))[1]
            if reading is None:reading=getattr(active,'knowledge_reading',None)
            event=json.loads(raw)
            kind=event.get('kind')
            if observer is not None and not observer and kind=='tool':
                script=Path(__file__).with_name('live-topic-reader.cjs')
                browser=subprocess.Popen(['node',str(script)],stdin=subprocess.PIPE,text=True)
                observer.append(browser)
                with browser.stdin:
                    browser.stdin.write(json.dumps(dict(origin=server.origin,session=sid,watch=True,expectBound=True)))
            if kind=='error':raise RuntimeError(str(event.get('message'))[:200])
            if kind=='approval':
                name=str(event.get('name',''))
                prompts.append(name)
                post('approval',dict(requestId=rid,id=event['id'],allow=False))
            if kind=='question':
                native=event.get('native') or {}
                name=str(native.get('name',''))
                prompts.append(name)
                post('question',dict(id=event['id'],requestId=rid,cancelled=True))
            if VERBOSE and kind in ('tool','question','approval'):
                error=''
                if kind=='tool' and event.get('state')=='failed' and 'knowledge_' in event.get('name',''):
                    error=str(event.get('error') or event.get('result') or '')[:170]
                print('event',round(time.monotonic()-started,1),kind,event.get('name'),event.get('state'),error,flush=True)
    turn=server.history.call({'op':'load','sessionId':sid})['turns'][-1]
    calls=[(t['name'],t.get('state')) for t in turn.get('tools',[])]
    answer=turn.get('answer','')
    report(kernel=kernel,phase=phase,state=turn['state'],seconds=round(time.monotonic()-started,1),
           calls=calls,approvals=prompts,answer_length=len(answer),retrieval=getattr(active,'knowledge_retrieval',None))
    if VERBOSE:
        for t in turn.get('tools',[]):
            if re.search(r'(?:knowledge_|web_research|web_fetch|web_search|bash|shell)',t['name'],re.I):
                print('arguments',t['name'],str(t.get('input'))[:1050],flush=True)
        print('answer',answer[:32768 if phase in ('baseline','novel') else 1650],flush=True)
    assert turn['state']=='completedSuccess'
    return answer,turn.get('tools',[]),active,prompts,reading


def reopen(server,post,book,rows,reading):
    # Compare downloaded bytes with what was indexed, and reopen the store.
    service=server.knowledge
    with service.store.db() as db:
        values=list(db.execute('SELECT id,origin,sha,file FROM sources WHERE book=?',(book,)))
        for row in values:
            file=service.store.files/row['file']
            assert file.is_file() and hashlib.sha256(file.read_bytes()).hexdigest()==row['sha']
            assert row['origin'] in reading.pages,'Saved article was not in the inspected snapshots'
            assert hashlib.sha256(reading.pages[row['origin']].data).hexdigest()==row['sha'],'Inspected document changed'
    assert len(values)==len(rows)==len({r['sha'] for r in values})
    by_id={r['id']:r['sha'] for r in values}
    report(phase='snapshots',sha256=[by_id[item['id']] for item in rows])
    service.close()
    for _ in range(300):
        if service.lease.closed:break
        time.sleep(.1)
    assert service.lease.closed,'library not released'
    server.knowledge=None
    read=post('knowledge',dict(op='list',book=book))
    assert [(s['id'],s['origin']) for s in read['sources']]==[(s['id'],s['origin']) for s in rows]
    return {s['id']:s for s in rows}


def replay(service,book,rows,reading):
    # Only after the blind build and writing turns. Submit the model's actual
    # selections again, with tracking parameters, and verify stable identities.
    urls=[row['origin'] for row in rows if row['origin'] in reading.pages]
    assert urls and len(urls)==len(rows),'An article was not inspected before saving'
    tagged=[u+('&' if '?' in u else '?')+'utm_source=repeat#copy' for u in urls]
    job=service.submit(book,{'urls':tagged},reviewed=reading.pages)
    assert job.finished.wait(90)
    info=service.job(job.id,book=book)
    detail=info['detail']
    assert info['state']=='completed' and not detail['errors'],detail.get('errors')
    assert detail['saved']==0 and len(detail['duplicates'])==len(urls)
    assert all(row['reason']=='identical' for row in detail['duplicates'])
    before={s['id']:s['origin'] for s in rows}
    after={s['id']:s['origin'] for s in service.store.list(book)['sources']}
    assert before==after
    return len(detail['duplicates'])


def local_feasibility(server,post,book,rows,kernel,model,scenario):
    """Independent transfer task. No carry-over messages or decision notes."""
    challenge,task_words=APPLICATION[scenario]
    sid=uuid4().hex
    assert sid not in {s['id'] for s in server.history.call({'op':'list'})['sessions']}
    post('knowledge',dict(op='bind',sessionId=sid,book=book))
    prompt=('只基于当前知识库，不联网。'+challenge+
            '分别说清原文事实、迁移推断、待验证的假设与一次可以执行的对照试验，写出观察指标、不能照搬的地方。'
            '至少引用两个不同网站的可点库内原文。不要编造这个场地已有的数据。约350字。')
    answer,tools,active,questions,_=conversation(server,post,sid,kernel,model,prompt,'apply')
    previous=server.history.call({'op':'load','sessionId':sid})['turns']
    assert len(previous)==1 and previous[0]['answer']==answer
    assert not questions and active.knowledge_scope['book']==book
    assert 'synthesis' in active.knowledge_retrieval['methods'],active.knowledge_retrieval
    assert not [t for t in tools if re.search(
        r'web_|search_web|browser_|knowledge_collect|webfetch|websearch|onion_research|curl|wget',
        t['name'],re.I) or (re.search('shell|bash|exec_command',t['name'],re.I) and
        re.search(r'\b(curl|wget|urlopen|requests\.get|fetch\(|https?://)',str(t.get('input')),re.I))]
    ids=set(REF.findall(answer))
    assert ids==set(re.findall(r'#natsum-source-([a-zA-Z0-9_-]+)',answer)) and len(ids)>=2
    sites=set()
    expected=[]
    for cid in sorted(ids):
        passage=post('knowledge',dict(op='read',book=book,cid=cid,before=0,after=0))['items']
        assert len(passage)==1 and passage[0]['cid']==cid
        hit=passage[0]
        assert hit['source'] in {r['id'] for r in rows} and hit['body'].strip()
        sites.add(site(hit['origin']))
        expected.append({'cid':cid,'probe':' '.join(hit['body'].split())[:90]})
    assert len(sites)>=2
    prose=re.sub(r'\[[^\]]*\]\([^)]+\)','',answer)
    checks=dict(setting=task_words, hypothesis=r'假设|假說|假说|推测|猜想|能否|待验|待验证|有待|若.{1,22}则',
                comparison=r'对照|[AB]组|实验组|试验组|分组|两组|两批',
                outcome=(r'指标|比率|次数|测量|统计|计数|记录|比较|比例|每天|每日|每隔|'
                         r'(?:观察|测定|监测|评估|检测)[^。！？\n]{1,36}(?:率|数量|时间|时长|重量|程度|频次|浓度|强度|差值|宽度|长度|高度|体积|面积|温度|湿度|距离|速度|厚度|深度)'),
                boundary=r'不宜|不可|不能|不应|无法|局限|边界|风险|不适用|区别|差异|限制|不能直接|不同于|并非')
    observations={k:bool(re.search(v,prose)) for k,v in checks.items()}
    report(phase='transfer',kernel=kernel,scenario=scenario,observations=observations,
           cited_sites=sorted(sites),reopened=len(ids),independent_session=True,
           answer_sha256=hashlib.sha256(answer.encode()).hexdigest())
    assert len(prose)>=175 and all(observations.values()),observations
    if os.getenv('NATSUM_LIVE_TOPIC_DIST'):
        data=dict(origin=server.origin,session=sid,expected=expected,expectBound=True,phase='transfer_renderer')
        subprocess.run(['node',str(Path(__file__).with_name('live-topic-reader.cjs'))],
                       input=json.dumps(data),text=True,check=True,timeout=90)


def observed_collection(*args,**kwargs):
    # Opt-in diagnostics only. Keep the actual adapter, search, snapshots and return value intact.
    from knowledge import tools
    original=tools.rpc
    def traced(active,name,arguments,current):
        started=time.monotonic()
        result=original(active,name,arguments,current)
        if name=='knowledge_collect':
            content=result['content'][0]['text']
            try:
                summary=json.loads(content)
                status={key:summary[key] for key in ('state','saved','reason','remaining') if key in summary}
            except ValueError:status={'message':content[:145]}
            print('collection',json.dumps(dict(seconds=round(time.monotonic()-started,2),**status),
                                          ensure_ascii=False),flush=True)
        return result
    if VERBOSE:tools.rpc=traced
    try:return conversation(*args,**kwargs)
    finally:tools.rpc=original


def exercise(server,post,sid,kernel,model,work):
    scenario=os.getenv('NATSUM_LIVE_TOPIC','coast')
    build,write=SCENARIOS[scenario]
    writer=os.getenv('NATSUM_LIVE_TOPIC_WRITER') or kernel
    free=scenario in ('paper','coffee','archive') or os.getenv('NATSUM_LIVE_TOPIC_OPEN')=='1'
    if free:build=OPEN_BRIEFS[scenario]
    standalone=os.getenv('NATSUM_TEST_LEXICAL')=='1'
    if standalone:
        os.environ.update(NATSUM_SKIP_GATEWAY='1',NATSUM_RETRIEVAL_SOCKET=str(work/'no-gateway'),
                          NATSUM_PLUGIN_ROOT=str(work/'empty-plugins'))
    report(kernel=kernel,writer=writer,phase='setup',scenario=scenario,open_scope=free,provider=model['provider'],
           standalone=standalone,
           bind=os.getenv('NATSUM_LIVE_TOPIC_BIND')=='1',effort=model['defaultEffort'])
    assert not post('knowledge',dict(op='list',sessionId=sid))['books']
    watch=bool(os.getenv('NATSUM_LIVE_TOPIC_DIST') and
               (writer!=kernel or os.getenv('NATSUM_LIVE_TOPIC_WATCH')=='1'))
    observer=[] if watch else None
    try:
        built,tools,active,approvals,reading=observed_collection(server,post,sid,kernel,model,build,'collect',observer)
        if watch:
            assert observer
            assert observer[0].wait(timeout=30)==0,'The live menu did not refresh'
    finally:
        if observer and observer[0].poll() is None:
            observer[0].terminate()
            observer[0].wait(timeout=8)
    for _ in range(600):
        result=post('knowledge',dict(op='list',sessionId=sid))
        if not any(j['state'] in ('running','waiting') for j in result['jobs']):break
        time.sleep(.25)
    rows=result['sources']
    books=result['books']
    calls=[t['name'] for t in tools if t.get('state')=='succeeded']
    urls={s['origin'] for s in rows}
    seen=dict(getattr(reading,'links',{}))
    elapsed=[(j['state'],j['done'],j['total']) for j in result['jobs']]
    report(kernel=kernel,books=len(books),jobs=elapsed,candidates_opened=len(seen),
           reviewed_sources=len(urls & set(seen.values())),sites=sorted({site(u) for u in urls}),
           articles=[(row['title'][:90],row['origin'],row['chars']) for row in rows])
    assert len(books)==1 and rows
    book=books[0]
    assert result['selection'] and result['selection']['book']==book['id']
    sources=reopen(server,post,book['id'],rows,reading)
    listed=set(re.findall(r'#natsum-source-([a-zA-Z0-9_-]+)',built))
    for identifier in listed:
        opening=post('knowledge',dict(op='read',book=book['id'],cid=identifier,before=0,after=0))['items']
        assert len(opening)==1 and opening[0]['source'] in sources
    report(kernel=kernel,phase='library',index_links=len(listed),named_in_reply=book['name'] in built)
    # Only a book reference is carried between turns. No chat history,
    # source title, query suggestion, answer, passage, or reference id.
    fresh=uuid4().hex
    assert fresh!=sid and post('knowledge',dict(op='selection',sessionId=fresh)) is None
    assert fresh not in {s['id'] for s in server.history.call({'op':'list'})['sessions']}
    if os.getenv('NATSUM_LIVE_TOPIC_BIND')=='1':
        post('knowledge',dict(op='bind',sessionId=fresh,book=book['id']))
        intro='只参考本次会话选中的资料。'
    else:intro='只参考本机资料库「'+book['name']+'」。'
    prompt=intro+write+'文末另列两处真实细节的可点击库内原文引用，要来自不同网站。不要联网。'
    answer,reads,reader,writing_prompts,_=conversation(server,post,fresh,writer,model,prompt,'write')
    persisted=server.history.call({'op':'load','sessionId':fresh})['turns']
    assert len(persisted)==1 and persisted[0]['answer']==answer
    citations=set(REF.findall(answer))
    cited=set()
    positions=[]
    expected=[]
    duplicate_count=replay(server.knowledge,book['id'],rows,reading)
    for cid in sorted(citations):
        passage=post('knowledge',dict(op='read',book=book['id'],cid=cid,before=0,after=0))['items']
        assert len(passage)==1 and passage[0]['cid']==cid
        one=passage[0]
        assert one['source'] in sources and one['body'].strip()
        cited.add(site(one['origin']))
        # Log a stable index into the checked snapshots, not text from the source.
        positions.append({'article':list(sources).index(one['source'])+1,
                          'sequence':one.get('seq'),'paragraph_sha256':hashlib.sha256(one['body'].encode()).hexdigest()})
        expected.append({'cid':cid,'probe':' '.join(one['body'].split())[:90]})
        if VERBOSE:print('citation',site(one['origin']),cid,one['body'][:1200],flush=True)
    fresh_tools=[t['name'].lower() for t in reads]
    for tool in reads:
        if re.search('shell|bash|exec_command',tool['name'],re.I):
            assert not re.search(r'\b(curl|wget|urlopen|requests\.get|fetch\(|https?://)',str(tool.get('input')),re.I), 'External command in offline writer'
    grounded=getattr(reader,'knowledge_scope',None)
    report(kernel=kernel,phase='check',scenario=scenario,independent_session=True,
           indexed=len(sources),reopened=len(citations),cited_sites=sorted(cited),replayed_duplicates=duplicate_count,
           named_or_bound=bool(grounded and grounded['book']==book['id']),positions=positions)
    assert not approvals and not writing_prompts,(approvals,writing_prompts)
    assert seen and any(n.endswith(('web_research','web_search','web_fetch','knowledge_collect')) for n in calls)
    assert urls.issubset(seen.values()),'Some stored articles lacked an inspected snapshot'
    assert any(n.endswith('knowledge_collect') for n in calls)
    assert len(sources)==len(urls) and len({site(u) for u in urls})>=(2 if free else 3)
    if not free:assert len(sources)==4
    assert all(u.startswith(('http://','https://')) and site(u)!='wikisource.org' for u in urls)
    if free:
        assert all(site(u) not in ('wikipedia.org','wikibooks.org','baike.com') and
                   not (urlsplit(u).hostname or '').startswith('baike.') for u in urls),'Encyclopedia in restricted sources'
    assert all(s['chars']>=140 for s in rows)
    assert not any('web_' in n or 'search_web' in n or 'browser_' in n or n.endswith(('knowledge_collect','webfetch','websearch','onion_research')) for n in fresh_tools)
    assert grounded and grounded['book']==book['id']
    if standalone:assert reader.knowledge_retrieval['encoder'] is None
    assert set(re.findall(r'#natsum-source-([a-zA-Z0-9_-]+)',answer))==citations,'Invalid citation'
    assert len(cited)>=2 and len(re.sub(r'\[[^\]]*\]\([^)]+\)','',answer))>=125
    if os.getenv('NATSUM_LIVE_TOPIC_DIST'):
        # Drive the same desktop that produced the writing turn. No fixture
        # messages or imported history are substituted for the model answer.
        expect_bound=os.getenv('NATSUM_LIVE_TOPIC_BIND')=='1'
        selection=post('knowledge',dict(op='selection',sessionId=fresh))
        assert (selection['book'] if selection else None)==(book['id'] if expect_bound else None)
        data=dict(origin=server.origin,session=fresh,expected=expected,expectBound=expect_bound)
        script=Path(__file__).with_name('live-topic-reader.cjs')
        subprocess.run(['node',str(script)],input=json.dumps(data),text=True,check=True,timeout=90)
    if os.getenv('NATSUM_LIVE_TOPIC_APPLY')=='1':
        local_feasibility(server,post,book['id'],rows,writer,model,scenario)
    print('PASS real topic library and new writing session',kernel,scenario,flush=True)


def native_mirrors(service,root,urls,mixed):
    """Real Pi-web -> desktop relay -> exact inspected bytes -> deduplicated book."""
    from contextlib import ExitStack
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from secrets import token_urlsafe
    from threading import Thread,Event
    from types import SimpleNamespace
    from unittest.mock import patch
    from knowledge import relay,tools,web
    from service import Workspace
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):relay.serve(self,self.path)
        def log_message(self,*args):pass
    with ExitStack() as cleanup:
        workspace=Workspace(str(root))
        cleanup.callback(workspace.close)
        owner=SimpleNamespace(knowledge=service,data_root=root,workspace=workspace)
        active=SimpleNamespace(native_owner=owner,remote_client=False,cancelled=Event(),
                               runtime_context={'sessionId':uuid4().hex,'permission':'workspace-write'})
        tools.prepare(active,'新建知识库，收集并去重这两篇公开技术资料。')
        cleanup.callback(tools.release,active)
        server=cleanup.enter_context(ThreadingHTTPServer(('127.0.0.1',0),Handler))
        server.active=active
        server.host='127.0.0.1:'+str(server.server_port)
        server.retrieval_path='/retrieval/'+token_urlsafe(32)
        worker=Thread(target=server.serve_forever,daemon=True)
        worker.start()
        cleanup.callback(worker.join,2)
        cleanup.callback(server.shutdown)
        script="""
        import {fetchWeb} from './backend/natsum-mcp/pi-web/local-web-core.mjs'
        const picks=[]
        for(const url of process.argv.slice(1)){
          const item=await fetchWeb({url})
          if(!item.content || !item.pick)throw Error('No reviewed snapshot')
          picks.push(item.pick)
        }
        console.log(JSON.stringify(picks))
        """
        env={**os.environ,'NATSUM_RETRIEVAL_URL':'http://'+server.host+server.retrieval_path}
        env.pop('NATSUM_SKIP_GATEWAY',None)
        inspected=urls[:1] if mixed else urls
        result=subprocess.run(['node','--input-type=module','-e',script,*inspected],env=env,
                              cwd=Path(__file__).resolve().parents[1],check=True,stdout=subprocess.PIPE,timeout=90)
        picks=json.loads(result.stdout)
        if mixed:
            preview=tools.call(active,'knowledge_collect',
                               dict(book='公开镜像核验',picks=picks,urls=urls[1:]),lambda:active)
            assert preview['state']=='select_sources' and preview['saved']==0
            assert preview['arguments']['picks']==picks and len(preview['items'])==1
            assert not service.store.list()['books']
            picks=[*picks,preview['items'][0]['pick']]
        assert len(set(picks))==2,'Both links resolved to the same snapshot'
        actual=[active.knowledge_reading.links[pick] for pick in picks]
        assert len({site(url) for url in actual})==2,'Both hosts redirect to the same website'
        with patch.object(web,'fetch',side_effect=AssertionError('second download during selection')) as reads:
            receipt=tools.call(active,'knowledge_collect',dict(book='公开镜像核验',picks=picks),lambda:active)
            reads.assert_not_called()
        assert receipt['state']=='completed' and not receipt['errors'],receipt.get('errors')
        assert receipt['saved']==1 and len(receipt['duplicates'])==1
        return active.knowledge_created


def compare_mirrors(urls,*,native=False,mixed=False):
    """Optional separate importer check. No user history, model or cached page."""
    from tempfile import TemporaryDirectory
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
    from knowledge.library import Library
    assert len(urls)==len({site(url) for url in urls})==2
    with TemporaryDirectory(prefix='natsum-live-mirrors-') as tmp:
        root=Path(tmp).resolve()
        os.environ.update(NATSUM_DATA_ROOT=str(root),NATSUM_PLUGIN_ROOT=str(root/'plugins'),
                          NATSUM_RETRIEVAL_SOCKET=str(root/'no-gateway'))
        service=Library(root)
        try:
            book=native_mirrors(service,root,urls,mixed) if native else service.store.create('公开镜像核验')['id']
            for i,url in enumerate([] if native else urls):
                job=service.submit(book,{'urls':[url]})
                assert job.finished.wait(90)
                receipt=service.job(job.id,book=book)
                info=receipt['detail']
                assert receipt['state']=='completed' and not info['errors'],info['errors']
                assert info['saved']==1-i and len(info['duplicates'])==i
                saved=info['duplicates'][0] if i else info['items'][0]
                assert saved.get('origin')==url,'A redirect cannot prove independent hosting'
            rows=service.store.list(book)['sources']
            assert len(rows)==1 and rows[0]['origin']==urls[0] and urls[1] in rows[0]['aliases']
            landing=service.store.read(ref=rows[0]['ref'],book=book)['items'][0]
            assert landing['source']==rows[0]['id']
            with service.store.db() as db:
                sha=db.execute('SELECT sha FROM sources WHERE book=?',(book,)).fetchone()['sha']
            report(phase='mirrors',downloads=2,distinct_bodies=1,origins=urls,opened=True,native_reader=native,
                   mixed=mixed,sha256=sha)
        finally:
            service.close()


if __name__=='__main__':
    import argparse
    cli=argparse.ArgumentParser(description='Check two public mirrors without a model. For live sessions use native-live-resume.py.')
    cli.add_argument('--verify-mirrors',nargs=2,required=True)
    cli.add_argument('--native-reader',action='store_true')
    cli.add_argument('--mixed',action='store_true',help='Combine one native pick with a new link')
    opts=cli.parse_args()
    compare_mirrors(opts.verify_mirrors,native=opts.native_reader or opts.mixed,mixed=opts.mixed)
