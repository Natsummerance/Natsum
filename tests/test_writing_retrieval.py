"""Exercise the on-disk index and passage selection without network or model access."""
from pathlib import Path
from math import sqrt
import json
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge.store import Store
from knowledge.neural import embed_pending, unit


class WritingRetrieval(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=Store(self.root,SimpleNamespace(name=None))
        self.book=self.store.create('手记')['id']

    def add(self,label,text,url):
        result=self.store.ingest(self.book,text.encode(),label+'.md',origin='https://'+url)
        self.assertFalse(result['duplicate'])
        return result['id']

    def test_scene_anchors_use_only_evidence_within_one_chapter_and_book(self):
        from knowledge import retrieval as engine
        rows={i:dict(source="book",seq=i,section=i//3,chapter=i//3+1,
                     heading="港口拾记",body="沿岸轻舟进港。") for i in range(36)}
        def hints(text):
            tokens={k:set(engine.terms(r['body'])) for k,r in rows.items()}
            return engine._chapter_witnesses(rows,text,set(engine.query_terms(text)),tokens)
        for i in range(3):rows[i]['heading']="瑶姐护书"
        rows[1]['body']="瑶姐轻轻收起残卷。瑶姐又把书匣掩上。"
        self.assertEqual(hints("唐青瑶护书"),{1:"heading"})
        rows[1]['body']="只有书匣倒在门外。"
        self.assertFalse(hints("唐青瑶护书"))
        action="清泉约好要访客，先拜访了朋友，又跑去山中访问。白鹭已经离家多日。"
        rows[5]['body']=rows[6]['body']=action
        self.assertFalse(hints("清泉访白鹭"))
        rows[7]['body']=action
        self.assertEqual(hints("清泉访白鹭"),{6:"local"})
        rows[7]['source']="another"
        self.assertFalse(hints("清泉访白鹭"))

    def test_distinguish_disjoint_source_mentions_without_rejecting_paraphrases(self):
        from knowledge import study
        a=self.add('塔台','夜巡员在东港瞭望塔登记交接单。','lighthouse.example/a')
        b=self.add('客运站','北岸客运站风大停运。','harbor.example/b')
        query='东港瞭望塔与北岸客运站'
        hits=study.search(self.store,self.book,query,neural=False)
        self.assertEqual({r['source'] for r in hits['items']},{a,b})
        self.assertEqual(set(hits['splitMentions']),{'东港瞭望塔','北岸客运站'})
        self.assertNotIn('unmatchedTerms',hits)
        for opts in [dict(sources=[a]),dict(mode='style'),dict(mode='overview')]:
            self.assertNotIn('splitMentions',study.search(self.store,self.book,query,neural=False,**opts))
        self.add('合订','东港瞭望塔与北岸客运站未曾联合值班。','island.example/c')
        self.assertNotIn('splitMentions',study.search(self.store,self.book,query,neural=False))
        parts=[dict(source='a',chapter=1,body='单号 y8326 已入库'),
               dict(source='a',chapter=2,body='单号 y83261 已出库')]
        self.assertEqual(study._separate_mentions('y8326 与 y83261',parts),['y83261','y8326'])
        parts[1]['chapter']=1
        self.assertFalse(study._separate_mentions('y8326 与 y83261',parts))
        parts[1]['chapter']=2
        parts[0]['body']='单号 y8326k 已入库'
        self.assertFalse(study._separate_mentions('y8326 与 y83261',parts))

    def hits(self,query,**options):
        return self.store.search(self.book,query,neural=False,**options)['items']

    def test_reopen_in_another_session_keep_selected_sources_and_exact_evidence(self):
        a=self.add('日报','1998年通信终端启用了WMO技术协议。','news.example/a')
        b=self.add('访谈','记录员说，通信终端必须人工校时。','interview.example/b')
        c=self.add('捐赠','通信终端已经运抵博物馆。','museum.example/c')
        self.store.bind(self.root,'collect',self.book,[c])
        self.store=Store(self.root,SimpleNamespace(name=None))
        self.assertIsNone(self.store.selection(self.root,'write'))
        bound=self.store.bind(self.root,'write',self.book,[a,b])
        rows=self.hits('请结合资料写一段关于通信终端启用及技术协议的小说，风格克制。',sources=bound['sources'])
        self.assertEqual({row['source'] for row in rows},{a,b})
        self.assertEqual(self.store.selection(self.root,'collect')['sources'],[c])
        for row in rows:
            self.assertEqual(row['ref'],'#natsum-source-'+row['cid'])
            original=self.store.read(row['cid'],book=self.book,sources=[a,b],before=0,after=0)
            self.assertEqual(original['items'],[row])
        self.assertEqual(self.hits('WMO技术是什么？',sources=[a])[0]['body'],'1998年通信终端启用了WMO技术协议。')
        self.assertEqual(self.hits('技术协议',sources=[b]),[])

    def test_writing_does_not_return_template_or_unrelated_style_samples(self):
        noise='这里是小说写作的参考资料与来源说明。点击网站链接，附上文末引用。'
        self.add('使用说明',noise,'guide.example/doc')
        found=self.add('访谈','档案员每月对旧胶片做一次复检。','memoir.example/day')
        task='请参考本次会话选中的资料，写一篇220字的小说，风格克制。文末附上可点击的原文引用，来自两个网站。'
        about=task.replace('的小说','关于旧胶片复检的小说')
        self.assertEqual([r['source'] for r in self.hits(about)],[found])
        self.assertEqual(self.hits(about.replace('旧胶片复检','马术训练')),[])
        self.assertEqual(self.hits('写一则关于“来源说明”的短文。')[0]['body'],noise)
        self.assertIsNotNone(self.store.search(self.book,'分析写作风格',neural=False).get('style'))

    def test_whole_collection_writing_has_coverage_with_no_keyword(self):
        ids=[self.add(str(i),body,site) for i,(body,site) in enumerate([
            ('梭子往返于经线之间。','weaving.example/week'),
            ('柴窑火色渐白。','kiln.example/day'),
            ('材料取自旧木船。','tools.example/craft')])]
        for prompt in ('参考已选资料写一段故事，引用两个独立来源。',
                       'Write a paragraph using selected sources.'):
            rows=self.hits(prompt,limit=3)
            self.assertEqual({r['source'] for r in rows},set(ids))
            self.assertEqual({r['source'] for r in self.hits(prompt,sources=ids[1:])},set(ids[1:]))

    def crowded(self):
        # More than the lexical and literal caps can come from a single long document.
        text='\n'.join(f'# 第{i}章\n应急播报，灾情预警，系统维护，周边通知，第{i}批号样本。' for i in range(1,139))
        a=self.add('日报',text,'radio.example/daily')
        b=self.add('回访','第一章\n采访记录，遇到设备故障时需人工播报。','visits.example/report')
        c=self.add('现场','第一章\n前线记者抵达后开始播报。','news.example/field')
        query='根据知识库中不同来源的资料，写一段关于播报的小说，注明出处。'
        for prompt in ('播报',query):
            self.assertEqual({r['source'] for r in self.hits(prompt,limit=3)},{a,b,c})
            self.assertEqual({r['source'] for r in self.hits(prompt,sources=[a,b],limit=3)},{a,b})
            bounded=self.hits(prompt,start=2,end=135,limit=3)
            self.assertEqual({r['source'] for r in bounded},{a})
            self.assertTrue(all(2<=r['chapter']<=135 for r in bounded))

    def test_publisher_groups_cannot_grant_access_or_rewrite_citations(self):
        from knowledge import retrieval,web,web_evidence
        for first,other in [('chinanews.com','chinanews.com.cn'),('xinhuanet.com','news.cn')]:
            url='https://www.'+first+'/story'
            self.assertEqual(web_evidence.site(url),other)
            self.assertEqual(retrieval.source_site('https://mobile.'+other+'/news'),other)
            self.assertFalse(web.permitted('www.'+first,[other]))
            self.assertNotEqual(web_evidence.site(url),web_evidence.site(url.replace(first,first+'.example.org')))
        self.assertNotEqual(retrieval.source_site('https://localpress.com'),
                            retrieval.source_site('https://localpress.com.cn'))

    def test_article_and_passage_diversity_group_the_same_publisher(self):
        from knowledge import retrieval, web_evidence
        domains=['en.harbor.org.uk','m.harbor.org.uk','watch.org.uk']
        rows={i:dict(origin='https://'+host+'/journal',source='s'+str(i),section=1,
                     body='Field observations '+str(i)) for i,host in enumerate(domains)}
        self.assertEqual([retrieval._site(r) for r in rows.values()],
                         ['harbor.org.uk','harbor.org.uk','watch.org.uk'])
        self.assertEqual([web_evidence.site(r['origin']) for r in rows.values()],
                         [retrieval._site(r) for r in rows.values()])
        # The other publisher wins a near-tie, while a very weak hit does not.
        for third,winner in ((.92,2),(.1,1)):
            ranked=[(1,0),(.98,1),(third,2)]
            selected=retrieval._mmr(rows,ranked,{k:{str(k)} for k in rows},set(),2,'auto',writing=True)
            self.assertEqual(selected,[0,winner])

    def test_only_the_first_confirmed_angle_gets_a_diversity_bonus(self):
        from knowledge import retrieval
        rows={i:dict(origin='',source='s',section=i,body='Scene '+str(i)) for i in range(4)}
        ranked=[(1.,0),(.93,1),(.88,2),(.85,3)]
        tokens={i:{str(i)} for i in rows}
        def choose(hints):
            return retrieval._mmr(rows,ranked,tokens,set(),3,'answer',corroborated=set(hints))
        self.assertEqual(choose([]),[0,1,2])
        self.assertEqual(choose([2,3]),[0,2,1])
        self.assertEqual(choose([0,3]),[0,1,2])

    def test_content_routes_match_for_short_and_polite_locator_without_changing_neural_input(self):
        from knowledge import retrieval as r
        prompt='請問 追蹤海鷗是在哪一節？'
        self.assertEqual(r.chapter_subject(prompt,'answer',False,None),'追蹤海鷗')
        for mode,writing,questions in [('quote',False,None),('answer',True,None),('answer',False,['另一段话'])]:
            self.assertEqual(r.chapter_subject(prompt,mode,writing,questions),prompt)
        self.assertEqual(r.chapter_subject('请问“山中来信”是哪一章？','answer',False,None),
                         '请问“山中来信”是哪一章？')
        self.add('港城工作日志','凌晨时分追蹤海鷗的船开到了近海。','birds.example.org/harbour')
        seen=[]
        self.store.encoder=SimpleNamespace(name='multilingual-e5-small:fp32:v1')
        def capture(db,where,args,encoder,q,*rest):
            seen.append(q)
            return {}
        with patch.object(r,'dense',side_effect=capture):
            response=self.store.search(self.book,prompt,mode='answer')
        self.assertEqual(seen,[prompt])
        self.assertEqual(response['items'][0]['title'],'港城工作日志')

    def test_hybrid_e5_does_not_reward_common_cosine_offset(self):
        from knowledge import retrieval as r
        from knowledge.neural import QWEN
        from knowledge.plugin import E5
        data={1:.83,2:.85,3:.85,4:.86,5:.97}
        corrected=r._fusion_scores(E5,data,True)
        self.assertEqual(corrected[1],0)
        self.assertEqual(corrected[2],0)
        self.assertAlmostEqual(corrected[5],.8)
        self.assertGreater(corrected[5],corrected[4])
        self.assertIs(r._fusion_scores(E5,data,False),data)
        self.assertIs(r._fusion_scores(QWEN,data,True),data)
        self.assertTrue(all(x==0 for x in r._fusion_scores(E5,{i:1. for i in range(9)},True).values()))
        self.assertEqual(data[1],.83)

    def test_dominant_source_cannot_crowd_out_other_sites(self):
        self.crowded()

    def test_dominant_source_without_fts5(self):
        class Basic(sqlite3.Connection):
            def execute(self,sql,*args):
                if 'temp.kb_test' in sql:raise sqlite3.OperationalError('no such module: fts5')
                return super().execute(sql,*args)
        connect=sqlite3.connect
        with patch('sqlite3.connect',lambda *a,**k:connect(*a,**k,factory=Basic)):
            self.store=Store(self.root,SimpleNamespace(name=None))
            self.assertFalse(self.store.fts)
            self.crowded()

    def test_repeated_passage_skipped_without_dropping_reversed_facts(self):
        self.add('证词甲','# 现场\nAnne thanked Carl.\n# 备注\nA blue notebook.','witness.example/one')
        self.add('证词乙','# 引用\nAnne thanked Carl.\n# 旁注\nA red basket.','bystander.example/two')
        self.add('证词丙','Carl thanked Anne.','third.example/record')
        hits=self.hits('Anne thanked Carl')
        self.assertEqual([r['body'] for r in hits],['Anne thanked Carl.','Carl thanked Anne.'])
        self.assertEqual([r['body'] for r in self.hits('Anne thanked Carl',mode='quote')],['Anne thanked Carl.'])

    def test_translated_subquestions_cover_multiple_facets(self):
        for i in range(12):
            self.add(str(i),f'Archaeology record {i} at an excavation. Science news {i}.',f'news.example/{i}')
        a=self.add('分离','Flotation separated seeds from the soil.','field.example/wet')
        b=self.add('年份','Radiocarbon dates place the site in use in 1250.','lab.example/tests')
        query=['flotation','radiocarbon']
        rows=self.hits('archaeology',questions=query,limit=3)
        self.assertIn('archaeology',rows[0]['body'].lower())
        self.assertEqual({r['source'] for r in rows[1:]},{a,b})
        for prompt in ('参考已选资料写一段故事。','土样分离与断代'):
            hits=self.hits(prompt,questions=query,limit=2)
            self.assertEqual({r['source'] for r in hits},{a,b})

    def test_specific_timeline_with_no_evidence_does_not_sample_everything(self):
        one=self.add('农田记录','播种时间在雨后。','farm.example/first')
        two=self.add('农事表','收获在七月。','farm.example/second')
        self.assertEqual(self.hits('山顶缺氧时间线'),[])
        self.assertEqual([r['source'] for r in self.hits('收获时间线')],[two])
        self.assertEqual([r['source'] for r in self.hits('时间线')],[one,two])
        self.assertEqual([r['source'] for r in self.hits('chronology',sources=[one])],[one])

    def test_e5_leads_require_separation_and_do_not_displace_direct_support(self):
        from knowledge import retrieval as r
        engine=SimpleNamespace(name='multilingual-e5-test')
        sim={0:.795,1:.775,2:.751,3:.75,4:.749,5:.728}
        base={0:.791,1:.715,2:.751,3:.749,4:.75,5:.725}
        floor=r._cosine_floor(engine,sim)
        self.assertGreater(floor,sim[1])
        score,common,leads=r._unanchored(sim,base,floor)
        self.assertIn(0,common)
        self.assertNotIn(1,common)
        self.assertGreater(score[1],score[0])
        self.assertEqual(leads,{1})
        self.assertEqual(r._unanchored(sim,{},floor),({},set(),set()))
        flat=dict.fromkeys(sim,.78)
        self.assertFalse(r._unanchored(flat,base,r._cosine_floor(engine,flat))[2])
        # Two points cannot establish a stable local reference distribution.
        self.assertFalse(r._unanchored({0:.7,1:.69},base,.715)[2])

    def test_dual_view_only_recovers_unanchored_candidates_as_leads(self):
        from knowledge import retrieval as r
        engine=SimpleNamespace(name='multilingual-e5-test')
        sims={0:.79,1:.73,2:.72,3:.71}
        bg={0:.78,1:.76,2:.75,3:.77}
        floor=r._cosine_floor(engine,sims)
        _,generic,leads=r._unanchored(sims,bg,floor)
        self.assertEqual(leads,{0})
        self.assertIn(0,generic)
        self.assertFalse(r._unanchored(sims,{**bg,0:.79},floor)[2])
        # A close raw tie must not be rescued by the background correction.
        self.assertFalse(r._unanchored({**sims,1:.78},{**bg,1:.81},floor)[2])
        rows={k:{'body':f'passage {k}'} for k in sims}
        signals=[.021,.001,.002,.003]
        engine.reverse_affinity=lambda query,docs:signals
        self.assertEqual(r._reciprocal_lead(engine,'different language',rows,sims,bg,floor),0)
        for signals in ([.021,.022,.001,.003],[.02,.02,.02,.02],[float('nan'),0.,0.,0.],[-.1,-.2,-.2,-.2],[]):
            self.assertIsNone(r._reciprocal_lead(engine,'other',rows,sims,bg,floor))
        self.assertIsNone(r._reciprocal_lead(engine,'other',{},sims,bg,floor))

    def test_no_lexical_hit_rejected_by_qwen_is_not_direct_evidence(self):
        from knowledge.neural import QWEN
        score=[.18]
        self.store.encoder=SimpleNamespace(name=QWEN,query=lambda text:unit([1,0]),
            embed=lambda docs:[unit([.41,.912]) for _ in docs],
            rerank=lambda q,docs:[score[0]]*len(docs))
        self.store.ingest(self.book,b'A tunnel uses dim lighting.','entry.txt')
        while embed_pending(self.store):pass
        self.assertFalse(self.store.search(self.book,'训练眼神')['items'])
        self.assertTrue(self.store.search(self.book,'lighting')['items'])
        self.store.encoder.query=lambda text:unit([.41,.912])
        weak=self.store.search(self.book,'灯光')['items']
        self.assertTrue(weak[0]['related'])
        self.assertEqual(weak[0]['contextHint'],'semantic')
        score[0]=.93
        direct=self.store.search(self.book,'灯光')['items']
        self.assertNotIn('related',direct[0])
        self.assertEqual(weak[0]['ref'],direct[0]['ref'])

    def test_unrelated_flat_vectors_do_not_seed_links_or_leak_unreviewed_tail(self):
        # More records than fit in one rerank call, with a very strong common motif.
        for i in range(15):
            self.add(str(i),f'Field experiment {i} on crop treatment and soil moisture.',f'farm.example/{i}')
        # The first 12 cosine ties all belong to one website. The other
        # producer still needs a chance to pass the precision reranker.
        self.add('调查','Field experiment 15 on crop treatment and soil moisture.','survey.example/outcomes')
        for cosine in (.47,.61):
            self.store.encoder=SimpleNamespace(
                name='fixed-'+str(cosine),
                query=lambda _:unit([1.,0]),
                embed=lambda docs:[unit([cosine,sqrt(1-cosine**2)]) for _ in docs],
                rerank=lambda q,docs:[0.]*len(docs))
            self.assertEqual(embed_pending(self.store,batch=16),16)
            for prompt in ('为什么山顶缺氧','山顶缺氧时间线','写一则关于山顶缺氧的故事。'):
                report=self.store.search(self.book,prompt)
                self.assertIn('rerank',report['methods'])
                self.assertNotIn('links',report['methods'])
                self.assertEqual(report['items'],[])
            self.store.encoder.rerank=lambda q,docs:[.85 if 'experiment 15 ' in d else .0 for d in docs]
            positive=self.store.search(self.book,'土壤水分试验')
            self.assertEqual(len(positive['items']),1)
            self.assertIn('experiment 15 ',positive['items'][0]['body'])

    def test_unavailable_or_nonfinite_reranker_keeps_lexical_passages(self):
        actual=self.add('文书','出访画家在石墙上画下桦林。','artist.example/travel')
        def unavailable(q,docs):
            raise OSError('offline')
        for rerank in (unavailable,lambda q,docs:[],lambda q,docs:[float('nan')]*len(docs)):
            self.store.encoder=SimpleNamespace(name='test-unavailable',rerank=rerank)
            result=self.store.search(self.book,'写一段关于石墙上的桦林的故事。')
            self.assertTrue(result['degraded'])
            self.assertNotIn('rerank',result['methods'])
            self.assertEqual([r['source'] for r in result['items']],[actual])

    def test_cold_cross_language_search_requires_real_relevance_and_respects_scope(self):
        a=self.add('Log','# 第一章\nOil was pressed from seeds.\n# 第二章\nThe cloth was dyed indigo.','log.example/a')
        b=self.add('Notes','A dyer tested a sample of indigo.','craft.example/b')
        self.add('Index','A steam tractor on a field.','archive.example/t')
        batches=[]
        def judge(query,docs):
            batches.append(docs)
            return [.91 if '染料' in query and 'indigo' in x else .001 for x in docs]
        self.store.encoder=SimpleNamespace(name='cold',rerank=judge)
        result=self.store.search(self.book,'染料')
        self.assertTrue(result['indexPending'])
        self.assertEqual(result['methods'],['rerank'])
        self.assertEqual(len(batches),1)
        self.assertEqual({r['source'] for r in result['items']},{a,b})
        self.assertTrue(all(r['ref'].endswith(r['cid']) for r in result['items']))
        self.assertEqual(self.store.search(self.book,'茶树')['items'],[])
        limited=self.store.search(self.book,'染料',sources=[a],start=1,end=1)
        self.assertEqual(limited['items'],[])
        self.assertEqual(len(batches[-1]),1)
        self.assertIn('Oil was pressed',batches[-1][0])
        n=len(batches)
        for config in ({'neural':False},{'mode':'quote'},{'sources':[a],'start':3}):
            record=self.store.search(self.book,'染料',**config)
            self.assertNotIn('indexPending',record)
            self.assertEqual(record['items'],[])
        self.assertEqual(len(batches),n)
        self.store.encoder.rerank=lambda q,docs:None
        self.assertEqual(self.store.search(self.book,'染料')['items'],[])
        with self.store.db() as db:self.assertEqual(db.execute('SELECT count(*) FROM vectors').fetchone()[0],0)

    def test_partial_index_preserves_dense_finalists_and_samples_each_new_source(self):
        a=self.add('Museum','\n'.join(f'# Part {i}\nVintage loom number {i}.' for i in range(16)),
                   'museum.example/a')
        batches=[]
        def judge(q,docs):
            batches.append(docs)
            return [.9 if 'weaver' in x or 'number 0.' in x else .001 for x in docs]
        self.store.encoder=SimpleNamespace(name='partial',query=lambda _:unit([1.,0]),
            embed=lambda docs:[unit([.6,.8]) for _ in docs],rerank=judge)
        self.assertEqual(embed_pending(self.store,batch=16),16)
        old=self.store.search(self.book,'纺织工人')
        self.assertNotIn('indexPending',old)
        self.assertEqual(len(batches[0]),12)
        b=self.add('Diary','A weaver described a twelve-hour shift.','diary.example/b')
        c=self.add('Radio','A weaver recalled the noise of the spinning room.','radio.example/c')
        self.add('Calendar','First Monday of May.','dates.example/d')
        new=self.store.search(self.book,'纺织工人')
        self.assertTrue(new['indexPending'])
        self.assertEqual(len(batches),2)
        self.assertEqual(batches[1][:12],batches[0])
        self.assertEqual(len(batches[1]),15)
        self.assertEqual({r['source'] for r in new['items']},{a,b,c})
        self.assertNotIn('indexPending',self.store.search(self.book,'纺织工人',sources=[a]))
        self.assertEqual(embed_pending(self.store),3)
        self.assertNotIn('indexPending',self.store.search(self.book,'纺织工人'))

    def test_long_unicode_pages_fit_a_single_rerank_call_during_indexing(self):
        batches=[]
        def judge(query,docs):
            wire={'op':'passages','kind':'rerank','q':query[:900],'docs':docs}
            self.assertLessEqual(len(json.dumps(wire,ensure_ascii=False).encode())+1,65535)
            batches.append(len(docs))
            return [.95]*len(docs)
        self.store.encoder=SimpleNamespace(name='partial',query=lambda _:unit([1.,0]),
            embed=lambda docs:[unit([.6,.8]) for _ in docs],rerank=judge)
        for i in range(16):
            ideograph=chr(0x20123+i)
            self.add(ideograph*105,'# '+ideograph*110+'\n'+ideograph*800,f'pages.example/{i}')
        self.assertEqual(embed_pending(self.store,batch=12),12)
        response=self.store.search(self.book,chr(0x23094)*900)
        self.assertEqual(batches,[15])
        self.assertFalse(response['degraded'])
        self.assertIn('rerank',response['methods'])


if __name__=='__main__':
    unittest.main()
