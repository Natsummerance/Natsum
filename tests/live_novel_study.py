"""Opt-in public edition, complete native turns, held-out chapters and local-only analysis.

Set NATSUM_NOVEL_FILE to the verified plain-text edition. Optionally provide
NATSUM_NOVEL_CACHE, an *isolated* previously indexed copy of exactly that edition.
No original or generated prose is committed to the source distribution.
"""
from __future__ import annotations
from collections import Counter
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
from knowledge.craft import keys
from uuid import uuid4

from knowledge.store import Store,COLUMNS,quote
from knowledge.neural import LocalEncoder
from native_projection import text_segments
from live_topic_library import conversation,report,REF
from story_assessment import measure

EDITION='https://www.gutenberg.org/cache/epub/24264/pg24264.txt'
DIGEST='ff1526996bf4b81807651921a85e5c1c0f1d1d123c9fa4553057ba6a3ec72011'
BRIEFS={
    'lantern':(
        '南方一处丝坊雨夜停工，掌柜之女阿绫发现账簿里夹着一片桑叶，'
        '老织工田嫂错以为她来追究短少的蓝线。结尾让读者从一个细节猜出桑叶另有来历，不明说。'
        '人物要有身份差别，动作、语气和周围声息要参与叙事，埋下伏笔并照应。',
        dict(女儿=['阿绫','阿綾'],织工=['田嫂'],桑叶=['桑叶','桑葉'],蓝线=['蓝线','藍線'],账簿=['账','帳','賬'],雨夜=['雨'])),
    'museum':(
        '现代海岛气象站撤站前夜，实习生周岸发现交接本里夹着一枚旧车票，误以为观测员惠姐另谋了工作。'
        '次日接驳船因雾停航，读者才从一处细节察觉票的用意，两人都没有说破。保留现代器物与职业习惯。'
        '对话要显出两人的处境，动作承接语气，物件要有前后照应。',
        dict(实习生=['周岸'],观测员=['惠姐'],交接=['交接','交班'],车票=['车票','車票'],船=['船','渡轮','渡輪'],雾=['雾','霧'])),
    'stage':(
        '北方小城一座剧院临时停演，后台的青年灯光师小简来取一双旧戏靴，'
        '以为守夜的邱师傅不肯借给她。次日上午儿童剧团来排练，读者才从一处细节看出是谁在相让。'
        '不明说原委，保留当代后台的职业细节。以对白显出辈分，动作和物件要有前后照应。',
        dict(灯光师=['小简','小簡'],守夜人=['邱师傅','邱師傅'],戏靴=['靴'],停演=['停演','取消','停了','演不成','不演','停戏','停戲'],
             儿童=['儿童','兒童','孩子','小孩','娃娃'],排练=['排练','排練','排戏','排戲','走台','走臺','联排','彩排'])),
}
SEPARATOR='【取法】'


def setup(root):
    file=Path(os.environ['NATSUM_NOVEL_FILE']).resolve(strict=True)
    raw=file.read_bytes()
    assert sha256(raw).hexdigest()==DIGEST,'Unexpected edition'
    store=Store(root,LocalEncoder())
    assert not store.list()['books']
    book=store.create('红楼梦研读')['id']
    source=store.ingest(book,raw,'紅樓夢.txt')['id']
    outline=store.outline(book,source)
    assert [ch['chapter'] for ch in outline]==list(range(1,121))
    # Reuse only the embeddings of this exact public edition. Never import
    # old bindings, chapter labels, chat messages, metadata or identities.
    cache=os.environ.get('NATSUM_NOVEL_CACHE')
    if cache:
        uri=Path(cache).resolve(strict=True).as_uri()+'?mode=ro'
        with closing(sqlite3.connect(uri,uri=True)) as previous,store.db(True) as db:
            assert previous.execute('SELECT sha FROM sources').fetchall()==[(DIGEST,)]
            assert previous.execute('SELECT count(*) FROM bindings').fetchone()[0]==0
            cursor=previous.execute('SELECT c.seq,c.heading,c.body,v.head,v.full FROM chunks c '
                    'JOIN vectors v ON c.idx=v.idx WHERE v.encoder=? ORDER BY c.seq',(store.encoder.name,))
            for row in db.execute('SELECT idx,seq,heading,body FROM chunks ORDER BY seq'):
                known=next(cursor)
                assert tuple(row)[1:]==known[:3]
                db.execute('INSERT OR REPLACE INTO vectors VALUES(?,?,?,?)',
                           (row['idx'],store.encoder.name,known[3],known[4]))
    with store.db() as db:
        rows=[quote(r) for r in db.execute('SELECT '+COLUMNS+' FROM chunks c JOIN sources s ON c.source=s.id ORDER BY c.seq')]
    assert len(rows)==sum(r['segments'] for r in outline)
    report(phase='edition',source=EDITION,digest=DIGEST,chapters=len(outline),passages=len(rows),
           indexed=store.list(book)['sources'][0]['indexed'])
    return book,source,rows


def validate_turn(server,sid,answer,calls,approvals):
    stored=server.history.call({'op':'load','sessionId':sid})['turns']
    assert not approvals and len(stored)==1 and stored[0]['answer']==answer
    assert not any(re.search('web_|websearch|webfetch|search_web|browser_|onion_|knowledge_collect|shell|bash|exec_command',
                             t['name'],re.I) for t in calls),[t['name'] for t in calls]
    # Use exactly the last substantive text row presented by the client.
    # Earlier text can describe a tool action. Never trim prose by guessing.
    return next(part['answer'] for part in reversed(text_segments(stored[0])) if part.get('answer','').strip())


def check_refs(post,book,rows,text,lo,hi):
    refs=set(REF.findall(text))
    positions=[]
    assert refs==set(re.findall(r'#natsum-source-([\w-]+)',text))
    # Compare the quoted words with that particular passage, not another
    # chapter containing similar wording. Keep just the lengths and hashes.
    cited={}
    start=0
    for mark in REF.finditer(text):
        snippets=re.findall(r'[「“《『"]([^」”》』"\r\n]{4,45})[」”》』"]',text[start:mark.start()])
        cited.setdefault(mark[1],[]).extend(snippets)
        start=mark.end()
    for cid in refs:
        value=post('knowledge',dict(op='read',book=book,cid=cid,before=0,after=0))
        row=value['items'][0]
        assert row['cid']==cid and rows[row['seq']]['body']==row['body']
        assert lo<=row['chapter']<=hi,(row['chapter'],lo,hi)
        original=keys(row['body'])
        matches=[]
        for sample in cited.get(cid,()):
            words=keys(sample)
            if not 5<=len(words)<=36:continue
            if any(original[i:i+len(words)]==words for i in range(len(original)-len(words)+1)):
                matches.append((len(words),sha256(sample.encode()).hexdigest()))
        length,digest=max(matches,default=(0,None))
        positions.append({'chapter':row['chapter'],'seq':row['seq'],'matchedUnits':length,'quoteSHA256':digest})
    return sorted(positions,key=lambda p:p['seq'])


def _reviews(calls,story):
    # Verify native tool calls. A local post-run measurement is not evidence
    # that the model invoked the tool before writing its final response.
    reviewed=[]
    for call in calls:
        if not call['name'].endswith('knowledge_search') or call.get('state')!='succeeded':continue
        args=call.get('input')
        if isinstance(args,str):
            try:args=json.loads(args)
            except ValueError:continue
        if not isinstance(args,dict) or not isinstance(args.get('draft'),str):continue
        draft=args['draft'].strip()
        if draft:
            reviewed.append(dict(mode=args.get('mode','auto'),characters=len(draft),different=keys(draft)!=keys(story)))
    return reviewed


def _observed_novel(*args):
    # Inspect the actual RPC response without adding any instructions or
    # changing the model input. Don't retain excerpts or prompts as evidence.
    from knowledge import tools
    original=tools.rpc
    delivered=[]
    def traced(active,name,arguments,current):
        result=original(active,name,arguments,current)
        if name=='knowledge_search' and arguments.get('draft') and not result.get('isError'):
            payload=json.loads(result['content'][0]['text'])
            scene=payload.get('craft',{}).get('sceneReview',{})
            counts={}
            for group in ('chronology','measurements'):
                for row in scene.get(group,[]):
                    assert arguments['draft'][row['start']:row['end']]==row['draftExcerpt']
                counts[group]=len(scene.get(group,[]))
            delivered.append(dict(sceneReview=bool(scene.get('check')),**counts))
        return result
    tools.rpc=traced
    try:return conversation(*args),delivered
    finally:tools.rpc=original


def exercise(server,post,sid,kernel,model,work):
    name=os.getenv('NATSUM_NOVEL_SCENARIO','lantern')
    brief,constraints=BRIEFS[name]
    stop=int(os.environ.get('NATSUM_NOVEL_END','80'))
    assert 1<=stop<=119
    task=('请借鉴《红楼梦》的写作风格，写一篇约900字的原创小说。只写故事，不要回目、评语或创作说明。'
          '保留以下新人物和情节，不能挪用原书的人名、事件或照抄原句。'+brief+'不要联网，不读任何工作区文件。')
    base,calls,active,prompts,_=conversation(server,post,sid,kernel,model,task,'baseline')
    base=validate_turn(server,sid,base,calls,prompts)
    assert not getattr(active,'knowledge_scope',None)
    book,source,rows=setup(Path(server.data_root))
    bound=uuid4().hex
    assert post('knowledge',dict(op='selection',sessionId=bound)) is None
    selection=post('knowledge',dict(op='bind',sessionId=bound,book=book,start=1,end=stop,sources=[source]))
    assert selection['end']==stop
    request=(task+f'写作只参考会话所选的前{stop}回。小说之后单独一行写“{SEPARATOR}”，'
             '在其后另列两个不同回目的写法依据，每条单独一行，用「」标出该段一小段连续原文（6至16字），'
             '紧跟该段的库内原文链接。先完成资料核对，再给出完整正文和取法。')
    explicit=os.getenv('NATSUM_NOVEL_REVIEW')=='1'
    if explicit:request+='请调用本机知识库的草稿对照功能检查一次试稿，再按实际需要修订。'
    (answer,calls,active,prompts,_),delivered=_observed_novel(server,post,bound,kernel,model,request,'novel')
    complete=answer
    answer=validate_turn(server,bound,complete,calls,prompts)
    assert active.knowledge_scope['book']==book and 'craft' in active.knowledge_retrieval['methods']
    story,separator,notes=answer.partition(SEPARATOR)
    if not separator:
        split=re.split(r'\n(?=[#*\s]*取法)',answer,maxsplit=1)
        if len(split)==2:story,notes=split
    story=story.strip().strip('#-* \n')
    positions=check_refs(post,book,rows,answer,1,stop)
    assert len(story)>350 and len(base)>350
    reference=[p for p in rows if p['chapter']<=stop]
    held_out=[p for p in rows if p['chapter']>stop]
    metrics=measure(reference,held_out,base,story,constraints=constraints)
    compare=post('knowledge',dict(op='search',book=book,mode='style',sources=[source],start=1,end=stop,
                                  query='',draft=story))['craft']
    inspected=compare['overlap']['scope']
    assert inspected['inspected']==len(reference)
    assert compare['sampledSections']==min(stop,160)
    assert metrics['coverage']['sharedChapters']==0
    counts=Counter(i['closer'] for i in metrics['dimensions'])
    ui=None
    if server.frontend and len(positions)>=2:
        expected=[dict(cid=rows[p['seq']]['cid'],probe=' '.join(rows[p['seq']]['body'].split())[:90]) for p in positions]
        check=subprocess.run(['node',str(Path(__file__).with_name('live-topic-reader.cjs'))],
                             input=json.dumps(dict(origin=server.origin,session=bound,expected=expected,expectBound=True)),
                             text=True,check=True,stdout=subprocess.PIPE,timeout=90)
        ui=json.loads(check.stdout.strip().splitlines()[-1])
        assert ui['verified_clicks']==len(expected) and not ui['errors']
    reviews=_reviews(calls,story)
    record=dict(kernel=kernel,scenario=name,chapters=120,stop=stop,digest=DIGEST,
                reviews=reviews,delivered=delivered,explicitReview=explicit,comparison=compare.get('comparison'),
                provider=model['provider'],effort=model['defaultEffort'],model=model['id'],
                pages=positions,sampledSections=compare['sampledSections'],scope=inspected,
                precedingCharacters=len(complete)-len(answer),retrieval=active.knowledge_retrieval,renderer=ui,
                metrics=metrics)
    if target:=os.environ.get('NATSUM_NOVEL_REPORT'):
        with Path(target).open('x',encoding='utf8') as out:json.dump(record,out,ensure_ascii=False,indent=2)
    report(phase='evaluation',kernel=kernel,scenario=name,scope=inspected,anchors=positions,reviews=reviews,delivered=delivered,
           dimensions={str(k):v for k,v in counts.items()},facts=metrics['result']['facts'],
           checks=compare['overlap']['checkedPassages'],longest=compare['overlap']['longestRun'])
    assert len({row['chapter'] for row in positions})>=2,'Need independent chapter references'
    assert notes.strip() and not REF.search(story)
    if explicit:assert reviews and any(row['characters']>=120 for row in reviews),reviews
    assert len({p['chapter'] for p in positions if p['matchedUnits']>=5})>=2,'Need two verifiable written examples'
    print('PASS live held-out novel',name,kernel,flush=True)
