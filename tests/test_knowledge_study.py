"""Native tools and UI share a strictly selected, bounded set of passages."""
from __future__ import annotations
from pathlib import Path
import io
import json
import os
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import study,tools,transfer
from knowledge.library import Library
from knowledge.store import Store
from service import Workspace


class Study(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name).resolve()
        e=patch.dict(os.environ,NATSUM_RETRIEVAL_SOCKET=str(self.root/'missing'))
        e.start()
        self.addCleanup(e.stop)
        self.workspace=Workspace(str(self.root))
        self.addCleanup(self.workspace.close)
        self.library=Library(self.root)
        self.addCleanup(self.library.close)
        self.store=self.library.store
        self.book=self.store.create('航海日记')['id']
        self.sea=self.add('夜航','第一回 预告\n“今天夜里起雾。”她说。船工停了笔，指着旧风向标。'
                          '\n第二回 迟到的航班\n天将亮，北坡有人送来一份急件，信封上画着金色蜻蜓。'
                          '\n第三回 离开\n潮水慢慢地退了下去。')
        self.river=self.add('渡口','第一回 守船\n旧风向标朝西转，船工放下一块告示牌。')
        self.secret=self.add('仓库','第一回 铁门\n锚链零件在西北角的水池下。')
        self.owner=SimpleNamespace(knowledge=self.library,workspace=self.workspace,data_root=self.root)

    def add(self,name,text):
        return self.store.ingest(self.book,text.encode(),name+'.txt')['id']

    def bind(self,**options):
        return self.library.call(self.workspace,dict(op='bind',book=self.book,sessionId='check',
                                                    sources=[self.sea,self.river],**options))

    def active(self,query):
        turn=SimpleNamespace(native_owner=self.owner,remote_client=False,cancelled=threading.Event(),
                             runtime_context={'sessionId':'check','permission':'workspace-write'})
        tools.prepare(turn,query)
        self.addCleanup(tools.release,turn)
        return turn

    def search(self,active,**args):
        return tools.call(active,'knowledge_search',args,lambda:active)

    def read(self,active,**args):
        return tools.call(active,'knowledge_read',args,lambda:active)

    def test_ranges_apply_to_neighbors_examples_guide_and_scope_changes(self):
        bound=self.bind(start=1,end=2)
        self.assertEqual(bound,Store(self.root,self.library.encoder).selection(self.workspace.root,'check'))
        active=self.active('只参考前一回，借鉴文风写一段日记。')
        result=self.search(active,mode='style',draft='风向标随风向北转了半圈。')
        evidence=tools.evidence(active)
        self.assertIn('craft',active.knowledge_retrieval['methods'])
        self.assertEqual(result['craft']['sampledSections'],2)
        self.assertEqual(result['craft']['overlap']['scope']['inspected'],2)
        for name in ('金色蜻蜓','西北角','慢慢地退','迟到的航班'):
            self.assertNotIn(name,evidence)
            self.assertNotIn(name,json.dumps(result,ensure_ascii=False))
        self.assertIn('风向标',evidence)
        self.assertEqual([r['chapter'] for r in self.read(active,source=self.sea)['outline']],[1])
        self.assertEqual(len(self.read(active,source=self.sea,seq=0,after=8)['items']),1)
        with self.assertRaises(ValueError):self.read(active,source=self.sea,seq=1)
        with self.assertRaises(ValueError):self.search(active,query='蜻蜓',start=2)
        self.bind(end=3)
        with self.assertRaisesRegex(ValueError,'已更改'):self.search(active,query='风向标')
        self.assertNotIn('end',self.bind())
        self.assertIsNone(self.store.selection(self.workspace.root,'other'))
        uncapped=self.active('对比守船和夜航时的情形')
        self.assertEqual(len(self.read(uncapped,source=self.sea,seq=0,sectionOnly=True)['items']),1)
        self.assertEqual(len(self.read(uncapped,source=self.sea,seq=0,after=2)['items']),3)

    def test_bound_limit_cannot_be_expanded_and_clears_on_rebinding(self):
        for invalid in [dict(start=True),dict(end=-1),dict(start=8,end=6),dict(start=2**62)]:
            with self.assertRaises(ValueError):self.bind(**invalid)
        self.bind(start=2)
        turn=self.active('只用第1至2回探讨夜航')
        result=self.search(turn,mode='overview')
        self.assertEqual([row['chapter'] for row in result['items']],[2])
        self.assertIn('金色蜻蜓',result['items'][0]['body'])
        with self.assertRaises(ValueError):self.search(self.active('只看第一回'),mode='overview')
        self.store.remove(self.book,self.sea)
        self.assertEqual(self.store.selection(self.workspace.root,'check')['start'],2)
        self.store.remove(self.book,self.river)
        self.assertIsNone(self.store.selection(self.workspace.root,'check'))
        with self.store.db() as db:self.assertFalse(db.execute('SELECT * FROM binding_ranges').fetchall())

    def test_reading_limits_are_not_ordinary_mentions_or_quoted_orders(self):
        for text,l,h in [('只参考前八十回',1,80),('仅用第3—第5章',3,5),('只读第十回',10,10),
                         ('只用第三章至第五章',3,5),('Only use the first 26 chapters.',1,26),
                         ('Only read chapters 4 through 21',4,21),
                         ('只使用本书的前两回',1,2),('只参考《小镇小说》的第3至5章',3,5),
                         ('仅阅读这本书里的前十章',1,10),('Only use chapter 5 to chapter 8.',5,8),
                         ('only consult chapter six through chapter nine',6,9),
                         ('Only read the first twenty-five chapters.',1,25)]:
            self.assertEqual(study.chapter_scope(text),(l,h),text)
        for text in ['第一回到第四回如何照应其他篇章？','不要只看前六章','讲讲“只看前三回”这句话',
                     'I did not only read chapters 1 through 20.','只是讨论典故，不确定章号','不只限于前三章','只看第二章和第三章',
                     'Only read chapters 1 and 5','I never only use chapter 4.']:
            self.assertIsNone(study.chapter_scope(text),text)

    def test_index_progress_is_transactional_per_source_and_encoder(self):
        engine=SimpleNamespace(name='test-one')
        store=Store(self.root,engine)
        def count():
            return next(s['indexed'] for s in store.list(self.book)['sources'] if s['id']==self.sea)
        def add_vectors(db):
            db.execute('''INSERT OR IGNORE INTO vectors
                SELECT idx,?,zeroblob(4),zeroblob(4) FROM chunks WHERE source=?''',(engine.name,self.sea))
        with store.db(True) as db:
            add_vectors(db)
            add_vectors(db)
        self.assertEqual(count(),3)
        engine.name='test-two'
        self.assertEqual(count(),0)
        with store.db(True) as db:
            add_vectors(db)
            db.execute("DELETE FROM vectors WHERE encoder='test-one'")
        self.assertEqual(count(),3)
        with store.db(True) as db:
            db.execute('DELETE FROM vector_counts')
            db.execute("DELETE FROM index_state WHERE key='vector_counts_v1'")
        store=Store(self.root,engine)
        self.assertEqual(count(),3)
        engine.name='test-one'
        self.assertEqual(count(),0)
        engine.name='test-two'
        with self.assertRaises(ValueError),store.db(True) as db:
            db.execute('DELETE FROM vectors')
            raise ValueError('rollback')
        self.assertEqual(count(),3)
        store.ingest(self.book,'另一本日记'.encode(),'改写.txt',replace=self.sea)
        self.assertEqual(count(),0)
        with store.db(True) as db:add_vectors(db)
        self.assertEqual(count(),1)
        store.ingest_stream(self.book,io.BytesIO('第一次搬家'.encode()),'迁移.txt',replace=self.sea)
        self.assertEqual(count(),0)
        store.remove(self.book,self.sea)
        with store.db() as db:
            self.assertFalse(db.execute('SELECT * FROM vector_counts WHERE source=?',(self.sea,)).fetchone())

    def test_directory_links_and_pagination_respect_boundaries(self):
        story='\n'.join(f'第{i}回 夜行记\n正文写到树下的脚印和无人居住的旧屋。' for i in range(1,171))
        text=self.add('沿岸录',story)
        records='\n'.join(json.dumps(dict(title='潮候',chapter=i,text='潮汐褪去，石阶渐渐露了出来。'))
                            for i in range(1,171))
        streamed=self.store.ingest_stream(self.book,io.BytesIO(records.encode()),'潮汐.jsonl',shard_bytes=2048)['id']
        wrong=self.add('保密附页','第一百七十一回 守灯人\n失落的钥匙归还了。')
        self.library.call(self.workspace,dict(op='bind',book=self.book,sessionId='check',
                                             sources=[text,streamed,wrong],start=82,end=169))
        active=self.active('只参考《小镇小说》的第85至166章。')
        page=self.search(active)
        self.assertEqual(page['total'],2)
        self.assertNotIn('保密附页',json.dumps(page,ensure_ascii=False))
        for row in page['sources']:
            self.assertIn(row['id'],(text,streamed))
            self.assertEqual(row['refKind'],'section-start')
            self.assertEqual(row['chapter'],85)
            opened=self.read(active,ref=row['ref'])
            self.assertEqual(opened['items'][0]['chapter'],85)
            first=self.read(active,source=row['id'])
            self.assertEqual([r['chapter'] for r in first['outline']],list(range(85,165)))
            self.assertEqual(first['outline'][0]['ref'],row['ref'])
            last=self.read(active,source=row['id'],offset=first['nextOffset'])
            self.assertEqual([r['chapter'] for r in last['outline']],[165,166])
            self.assertNotIn('nextOffset',last)
        self.assertEqual(self.search(active,start=150,offset=1)['sources'][0]['chapter'],150)
        self.assertEqual(self.read(active,source=wrong)['outline'],[])
        receipt=dict(id='d'*32,state='completed',done=3,total=3,detail=dict(
            items=[dict(id=text,title='旧版附页',ref='first-chapter'),dict(id=wrong)],
            duplicates=[dict(id=streamed,ref='old')],directories=['秘密目录'],errors=['错误位置']))
        with patch.object(self.library,'job',return_value=receipt):
            check=self.search(active,job=receipt['id'])
        self.assertEqual(check['sourceCount'],2)
        self.assertEqual(check['saved'],1)
        self.assertEqual(check['items'][0]['chapter'],85)
        self.assertEqual(check['duplicates'][0]['chapter'],85)
        for private in ('秘密目录','错误位置','旧版附页',wrong,'first-chapter'):
            self.assertNotIn(private,json.dumps(check,ensure_ascii=False))
        with self.assertRaises(ValueError):self.search(active,end=1)

    def test_open_questions_keep_their_citations_and_do_not_disclose_other_sources(self):
        self.bind()
        active=self.active('对比船工如何使用旧风向标，并应用到新场景。')
        data=self.search(active,mode='explore',query='旧风向标',questions=['船工','从什么时候起用太阳能'])
        self.assertEqual(data['mode'],'explore')
        review=data['synthesis']
        self.assertEqual({r['source'] for r in review['evidence']},{self.sea,self.river})
        self.assertIn('cross_source',{r['kind'] for r in review['relations']})
        self.assertTrue(review['gaps'])
        self.assertNotIn('西北角',json.dumps(data,ensure_ascii=False))
        self.assertNotIn('西北角',tools.evidence(active))
        self.assertIn('synthesis',active.knowledge_retrieval['methods'])
        rpc=tools.rpc(active,'knowledge_search',dict(mode='explore',query='旧风向标'),lambda:active)
        self.assertFalse(rpc.get('isError'))
        for row in json.loads(rpc['content'][0]['text'])['synthesis']['evidence']:
            part=self.read(active,cid=row['cid'][:14],before=0,after=0)['items'][0]
            self.assertEqual(part['body'][row['start']:row['end']],row['body'])
        with self.assertRaises(ValueError):self.search(active,mode='explore',query='水池',sources=[self.secret])

    def test_transfer_preserves_condition_and_exception_without_asserting_equivalence(self):
        trial='把屋顶晾晒经验迁移到山路沿线的染布工坊，该怎么做对照试验？'
        self.assertEqual(transfer.source_focus(trial),'屋顶晾晒')
        self.assertEqual(transfer.source_focus('Apply the clay drying method to silk.'),'clay drying')
        for text in ('将这种经验分享给同事','把这些经验迁移到外地','apply this to cards','文风'):
            self.assertFalse(transfer.source_focus(text))
        first=self.add('屋顶工序','下雨期间，先将屋顶晾晒的布匹收进廊下。这样可以避免布匹受潮。')
        second=self.add('返查','屋顶晾晒时，若晾架背风，不宜密排，否则中间干得慢。')
        self.library.call(self.workspace,dict(op='bind',book=self.book,sessionId='check',sources=[first,second]))
        active=self.active(trial)
        reply=self.search(active,query=trial)
        report=reply['synthesis']
        refs={p['ref']:p for p in report['evidence']}
        self.assertEqual({p['source'] for p in refs.values()},{first,second})
        self.assertFalse(report['transfer']['unseen'])
        cues=report['transfer']['cues']
        self.assertEqual({cue['role'] for cue in cues},set(transfer.LABELS))
        for cue in cues:
            self.assertIn(cue['role'],transfer.cues(refs[cue['ref']]['body']))
            self.assertEqual(cue['cid'],refs[cue['ref']]['cid'])
        projected=tools.evidence(active)
        self.assertIn('不可照搬',projected)
        self.assertIn('不宜密排',projected)
        self.assertNotIn('西北角',projected)
        self.assertIn('synthesis',active.knowledge_retrieval['methods'])
        self.assertNotIn('transfer',self.search(active,mode='explore',query='屋顶晾晒')['synthesis'])
        self.assertEqual(transfer.route([])['cues'],[])

    def test_revision_is_offered_for_writing_only_and_user_opt_out_wins(self):
        self.bind(start=1,end=1)
        for trial in ('借鉴书中的写作风格，写一篇短篇。不要回目、评语或创作说明。不要联网。',
                      '请仿写一段，不提原来的人物。','Write a story in the style of this book.'):
            active=self.active(trial)
            with self.subTest(trial=trial):
                prompt=tools.evidence(active)
                self.assertIn('draft=',prompt)
                self.assertIn('当前范围',prompt)
                self.assertNotIn('金色蜻蜓',prompt)
        for trial in ('分析这篇小说的文风。','只分析写作风格，勿仿写。','如何写出该书的叙事手法？',
                      '请模仿文风写一段，不要使用工具。','Write in the style of the book without tools.',
                      '请写一段关于风向标的说明。'):
            with self.subTest(trial=trial):
                self.assertNotIn('draft=',tools.evidence(self.active(trial)))

    def test_draft_rpc_puts_advice_before_passages_and_respects_bounds(self):
        self.bind(start=1,end=1)
        active=self.active('请模仿文风写一段')
        args=dict(mode='style',draft='风过了，窗外的云很低。')
        value=tools.rpc(active,'knowledge_search',args,lambda:active)
        self.assertNotIn('isError',value)
        text=value['content'][0]['text']
        self.assertLess(text.index('guidance'),text.index('dimensions'))
        self.assertNotIn('金色蜻蜓',text)
        self.assertNotIn(args['draft'],text)
        self.assertIn('draftStats',json.loads(text)['craft'])

    def test_writing_instructions_respect_genre_and_user_goals(self):
        profile={'sampledPassages':12,'dimensions':[],'clauseLayout':dict(passages=10,lengths=[4,5,6])}
        poetry,records=study.context({'craft':profile},200,query='仿写一首现代诗，沿用原作的停顿。')
        self.assertIn('意象',poetry)
        self.assertIn('clauseLayout',records[0])
        self.assertNotIn('物件位置',poetry)
        article,_=study.context({'craft':profile},200,query='仿照这份报告的文风写一篇讲稿。')
        self.assertIn('适用条件',article)
        self.assertNotIn('平仄',article)
        self.assertNotIn('物件位置',article)
        story,_=study.context({'craft':profile},200,query='请借鉴文风再写一个现代故事，结尾留白。')
        self.assertIn('物件位置',story)
        self.assertNotIn('平仄',story)

    def test_story_review_keeps_real_offsets_and_is_not_a_source(self):
        self.bind(start=1,end=1)
        active=self.active('请按原作文风仿写一篇短篇小说，结尾含蓄。')
        draft=('🌧️ 昨晚她说，“明早再来。”\n一条四米的长毡卷在桌边。\n天亮了，他把长毡移到库房。\n'
               '半夜，小船回到了渡口。')
        args=dict(mode='style',draft=draft)
        result=tools.rpc(active,'knowledge_search',args,lambda:active)
        raw=result['content'][0]['text']
        review=json.loads(raw)['craft']['sceneReview']
        self.assertLess(raw.index('sceneReview'),raw.index('dimensions'))
        self.assertIn('结尾',review['check'])
        self.assertIn('四米',review['measurements'][0]['draftExcerpt'])
        self.assertGreaterEqual(len(review['chronology']),2)
        for trail in [review['measurements'],review['chronology']]:
            self.assertEqual(trail,sorted(trail,key=lambda p:p['start']))
            for mark in trail:
                self.assertEqual(set(mark),{'start','end','draftExcerpt'})
                self.assertEqual(mark['draftExcerpt'],draft[mark['start']:mark['end']])
        self.assertNotIn('长毡',str(self.store.list(self.book)))
        for prompt in ['写一篇工作报告。','仿写一首关于远行的叙事诗。','只分析故事，不要校对。']:
            self.assertIsNone(study.scene_review(prompt,draft))
        english=study.scene_review('Write a story in the style of this book.',
                                  ('At dawn the basket went missing. It weighed 20 pounds.\n'
                                   'Tonight the search must stop.\n')*50)
        self.assertEqual(len(english['chronology']),5)
        self.assertEqual(len(english['measurements']),3)
        self.assertNotIn('结尾',english['check'])

    def test_draft_trails_never_promote_draft_links_to_originals(self):
        self.bind(start=1,end=1)
        active=self.active('仿写一段')
        draft="🌧️ 头天晚上，她把风灯挂在了旧门边。几声橹响，船篷上落下雨点。清晨她从木箱里取出风灯，沿着石板路去了渡口。"+'[资料](#natsum-source-'+'8'*24+')'
        reply=tools.rpc(active,'knowledge_search',dict(mode='style',draft=draft),lambda:active)
        data=json.loads(reply['content'][0]['text'])
        marks=data['craft']['continuity'][0]['anchors']
        self.assertEqual(len(marks),2)
        for mark in marks:
            self.assertEqual(mark['draftExcerpt'],draft[mark['start']:mark['end']])
        for evidence in study.citations(data):
            self.assertNotIn('8'*24,evidence['ref'])
        self.assertNotIn('draftExcerpt',json.dumps(self.store.list(self.book)))

    def test_small_projection_carries_only_shown_identifiers(self):
        values=['#natsum-source-'+str(n)*24 for n in [1,2]]
        def entry(n,body):
            return {'cid':str(n)*24,'ref':values[n-1],'title':'题录','location':'首段','body':body}
        rows=[entry(1,'记录里出现的字符串 '+values[1]),entry(2,'无关句。'*200)]
        report=dict(synthesis=dict(evidence=rows,relations=[],gaps=[],followUps=[]))
        shown=set()
        _,lines=study.context(report,320,references=shown)
        self.assertEqual(shown,{values[0]})
        self.assertLessEqual(sum(len(s)+1 for s in lines),320)

    def test_no_weak_graph_on_unrelated_question_and_heading_context_not_a_quote(self):
        self.add('手记','第七回 霜降夜察水尺\n北坡的水尺上结了一层霜，村长发动村民改造河道。')
        self.add('日记','一只旧水尺不见了，使用水桶另测。船工从西岭买回木头，守着材料。')
        for query in ['怎样维修喷气式发动机','如何维修发动机','如何应用量子力学材料']:
            result=self.library.search(self.book,query,mode='explore')
            self.assertEqual(result['items'],[],query)
            self.assertEqual(result['synthesis']['evidence'],[],query)
        self.assertEqual(self.library.search(self.book,'霜降夜察水尺')['items'][0]['chapter'],7)
        self.assertEqual(self.library.search(self.book,'霜降夜察水尺',mode='quote')['items'],[])
        self.assertTrue(self.library.search(self.book,'水尺')['items'])

    def test_draft_matches_unsampled_passage_and_not_unselected_corpus(self):
        body='\n'.join(f'第{i}章 山路\n这一天出发经过第{i}号路碑。终于遇到了樵夫{i}。' for i in range(1,331))
        novel=self.add('群山',body)
        selected=self.store.sample(self.book,limit=160,sources=[novel])
        taken={r['chapter'] for r in selected}
        missing=next(i for i in range(100,321) if i not in taken)
        first=self.library.search(self.book,'',mode='style',sources=[novel])
        probe=f'这一天出发经过第{missing}号路碑。终于遇到了樵夫{missing}。'
        with_draft=self.library.search(self.book,'',mode='style',draft=probe,sources=[novel])
        details=with_draft['craft']
        self.assertEqual(details['stats'],first['craft']['stats'])
        self.assertEqual(details['overlap']['scope']['inspected'],330)
        self.assertGreater(details['overlap']['additionalPassages'],0)
        self.assertGreaterEqual(details['overlap']['longestRun'],18)
        match=details['overlap']['matches'][0]
        page=self.store.read(ref=match['ref'],before=0,after=0)
        self.assertEqual(page['items'][0]['chapter'],missing)
        self.assertTrue(all(row['source']==novel for row in with_draft['items']))
        with self.assertRaises(ValueError):self.library.search(self.book,'',mode='style',draft='x'*17000)
        with self.assertRaises(ValueError):self.library.search(self.book,'a',mode='explore',draft='wrong')

    def test_draft_window_keeps_an_unsampled_short_tail_only_in_the_same_section(self):
        from knowledge import craft
        text='寒潮将至前灯塔点亮了海堤尽头的雾灯'
        # One chunk has fewer than five shared units. The next may already
        # be part of the balanced style sample. Neither case loses the tail.
        def pair(**change):
            rows=[dict(cid=f'{i:024x}',seq=i,source='a',section=2,chapter=2,page=None,
                      heading='海堤',body=t) for i,t in enumerate(('他们约定'+text[:4],text[4:]+'，引船回来。'))]
            rows[1].update(change)
            return rows
        for preselected in (False,True):
            rows=pair()
            known={rows[1]['cid']} if preselected else set()
            checks,coverage=study._shortlist(rows,known,study._grams(text),None)
            self.assertEqual(coverage['inspected'],2)
            self.assertEqual(len(checks),2-len(known))
            selected=[dict(rows[1],ref='#natsum-source-'+rows[1]['cid'])] if preselected else []
            report=craft.analyze(selected,draft=text,checks=checks)
            match=report['overlap']['matches'][0]
            self.assertEqual(match['length'],len(text))
            self.assertTrue(match['ref'].endswith(rows[0]['cid']))
            self.assertTrue(match['endRef'].endswith(rows[1]['cid']))
        for boundary in (dict(source='b'),dict(section=3),dict(chapter=3),dict(seq=3)):
            rows=pair(**boundary)
            checks,_=study._shortlist(rows,set(),study._grams(text),None)
            self.assertEqual([row['cid'] for row in checks],[rows[1]['cid']])

    def test_indexed_overlap_keeps_short_lead_but_does_not_join_jsonl_records(self):
        import io
        phrase='清晓开门，隔墙有谁正轻声唱着一段老曲'
        records=['风'*756+phrase[:4]+phrase[5:]+'云'*100,'唱着一段老曲，铜铃应声']
        raw='\n'.join(json.dumps({'text':t},ensure_ascii=False) for t in records)
        source=self.store.ingest_stream(self.book,io.BytesIO(raw.encode()),'小巷.jsonl')['id']
        checks,coverage=study._checks(self.store,self.book,phrase,dict(sources=[source],end=1),[])
        self.assertEqual(coverage['mode'],'indexed')
        self.assertEqual({p['seq'] for p in checks},{0,1})
        self.assertEqual({p['section'] for p in checks},{1})
        from knowledge import craft
        match=craft.analyze([],draft=phrase,checks=checks)['overlap']['matches'][0]
        self.assertEqual(match['length'],len(phrase)-1)
        self.assertIn('endRef',match)

    def test_jsonl_checks_use_the_scoped_index_and_cancel(self):
        import io
        records='\n'.join(json.dumps(dict(text=f'稀有记录{i}号。独立校正星光频率。')) for i in range(20))
        item=self.store.ingest_stream(self.book,io.BytesIO(records.encode()),'频率.jsonl')
        result=self.library.search(self.book,'',sources=[item['id']],mode='style',draft='独立校正星光频率。')
        self.assertEqual(result['craft']['overlap']['scope']['mode'],'indexed')
        self.assertGreater(result['craft']['overlap']['longestRun'],6)
        with self.assertRaises(InterruptedError):
            self.library.search(self.book,'',sources=[item['id']],mode='style',cancel=lambda:True)


if __name__=='__main__':unittest.main()
