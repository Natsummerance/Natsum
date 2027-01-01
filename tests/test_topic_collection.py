"""Model-controlled public research and a separate, scoped writer session."""
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Barrier, Event, Lock
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import collection_scope, identity, relay, research_turn, tools, web
from knowledge.citations import Citations
from knowledge.library import Library
from service import Workspace

BRIEF='想写山地救援的小说，帮我建个写作资料库，去重后收四篇公开原文，来自至少三个不同网站，排除营销页。'
LINKS=['https://'+d+'/field' for d in ('de.example.org','fr.example.org','en.example.org','observer.net','field.cn')]
DETAILS=['救援电台提供天气预警','护目镜的除雾步骤','雪地保温毯的使用','搜救志愿队的夜班轮换','记录山谷回声的观测方法']


def fetch(url,**kwargs):
    index=LINKS.index(url)
    text=f'<title>山地救援笔记 {index}</title><main><p>'+('这份山地救援报告描述了'+DETAILS[index]+'。')*16+'</p></main>'
    return web.Page(url,text.encode(),'html','utf-8','','')


class TopicScope(unittest.TestCase):
    def test_mentions_are_not_persistence_requests(self):
        ordinary=[
            '收集、下载和整理五篇资料，给我链接和摘要。','帮我写一个港口故事。',
            '普通写作时，助手动不动就要建立知识库。',
            '不是每次都要建立知识库','不是什么都要建库','它又自动建库了，修一下',
            '如果需要创建知识库请先问我','解释一下如何创建知识库','不要再擅自建立知识库',
            '把“新建一个知识库”翻译成英文','> 建立知识库\n请批评这条建议。',
            '如何把资料导入当前知识库？','能不能不要每次都建库？',
            '修好这个建库失败的测试','编写 SQL 建库脚本','新建一个数据库，后续按需检索',
            'Build a Python library for web search.','How do I create a corpus?',
            'Add to the collection of unit tests.', 'Do not create a knowledge base.',
            'Collect and download the sources and write a story.',
            '不要把内容加入知识库','我没让你建立知识库','我并没有要你建库',
            '不要将结果保存到当前知识库','帮我写一篇关于建库的文章','帮我找一些关于建库的文献',
            '创建一个知识库应用','做一个知识库功能','写个自动建库的函数',
            'Write a build script for a library.','Build a knowledge base web app.',
            'Save it to my photo library.','Add this to my music collection.',
        ]
        for query in ordinary:
            with self.subTest(query=query):
                self.assertIsNone(research_turn.write_intent(query,selected=True))
        for query in (BRIEF,'请新建知识库「灯塔」','帮我建立一个本地语料库','Build a local writing corpus on tides.',
                      '请先建库后再做摘要','请先创建知识库再导入资料','不要修改代码，请新建语料库。'):
            self.assertEqual(research_turn.write_intent(query),'create',query)

    def test_only_explicit_source_limits_are_exclusive(self):
        for text in ['只根据知识库回答','仅依据所选文档','只按原文作答','Only use the selected sources.',
                     '只使用我选择的知识库','只依据这些资料']:
            self.assertEqual(research_turn.reference_mode(text),'only',text)
        for text in ['不要局限于知识库','参考知识库，独立思考','不要仅限于知识库',
                     '别只参考知识库','不要只用知识库','不必只按原文','不用只看原文',
                     'Not only the selected sources.','Use the corpus for context.']:
            self.assertNotEqual(research_turn.reference_mode(text),'only',text)

    def test_discovery_prompt_is_not_general_write_access(self):
        for text in [BRIEF,'给我新建一个语料库，收集三个网站的航海资料。',
                     '建个手工造纸资料库，了解工坊如何抄纸和晒纸。',
                     'Build a local writing corpus on bicycle messengers.']:
            self.assertTrue(research_turn.new_public_book(text),text)
        for text in ['不要自动建立资料库','教我怎么新建语料库','只用本地文件创建知识库',
                     '不用下载网页，帮我建个知识库','看这句话「帮我创建知识库」',
                     '只讨论如何建库','Do not create a library','How to create a writing corpus?',
                     '怎么建个作坊知识库？','建库有什么用？','总结这篇网页','把结果整理成表格',
                     '想查福建省图书资料库','帮我做个计划，不需要创建资料库']:
            self.assertFalse(research_turn.new_public_book(text),text)

    def test_primary_records_and_encyclopedias_are_different_user_choices(self):
        for text in ['只看真实工作记录或报道','只看实际从业记录、采访和工艺手册','排除百科和广告',
                     '请勿收录任何维基百科条目','Only collect primary sources','no Wikipedia',
                     'do not include encyclopedias','采访，不能只参考百科，排除百度百科']:
            self.assertTrue(collection_scope.reference_only(text),text)
        for text in ['优先中文的工艺记录和人物采访','范围只要迁徙季的灯光和玻璃幕墙',
                     '可以用百科','不要只看采访','不要排除百科','not only interviews',
                     '只收集百科和访谈','新建一个百科资料库']:
            self.assertFalse(collection_scope.reference_only(text),text)
        for text in ['帮我建个资料库，不要使用百科','建个语料库，不要下载百科',
                     'Build a corpus. Do not use Wikipedia.']:
            self.assertTrue(research_turn.new_public_book(text),text)
        for text in ['不要使用百科，也不要建库','不要建立百科语料库',
                     '不许下载文件。建个资料库，排除百科','Do not build a corpus. No Wikipedia.']:
            self.assertFalse(research_turn.new_public_book(text),text)
        for domain in ['en.m.wikipedia.org','baike.baidu.com','www.britannica.com/science/light']:
            self.assertTrue(collection_scope.encyclopedia('https://'+domain),domain)
        for domain in ['zh.wikisource.org','notwikipedia.org','wikipedia.org.example.cn',
                       'example.net/baike.com','en.wiktionary.org']:
            self.assertFalse(collection_scope.encyclopedia('https://'+domain),domain)

    def test_coverage_respects_independent_sites_ranges_and_qualifiers(self):
        C=collection_scope.Coverage
        goal=collection_scope.requested(BRIEF)
        self.assertEqual(goal,C(3,4))
        self.assertTrue(goal.conflict(LINKS[:3],[]))
        self.assertFalse(goal.conflict([LINKS[0],*LINKS[3:]],[LINKS[1]]))
        self.assertEqual(goal.progress(2,1)['missingSites'],2)
        self.assertEqual(collection_scope.requested('Collect four articles from at least three independent sites'),C(3,4))
        self.assertEqual(collection_scope.requested('收集十二篇原文，来自六个独立网站'),C(6,12))
        for text in ['多个网站搜索并建库','去多站收集人物报道','从多个不同网站找四篇原文',
                     'collect from multiple sites','search across different domains']:
            self.assertEqual(collection_scope.requested(text).sites,2,text)
        for text in ['不必跨站搜索','不要从多个网站收集','无需跨站','do not search across multiple sites']:
            self.assertEqual(collection_scope.requested(text).sites,0,text)
        for text in ['从至少三个不同网站收集四篇公开资料','至少 3 个独立网站，收 4 篇原文',
                     'From at least three independent sites, collect four articles',
                     '为了写故事收集四篇原文，来自三个网站']:
            self.assertEqual(collection_scope.requested(text),C(3,4),text)
        for text in ['我想建个写作资料库，我要写四篇小说','我想建库，主角要找三份工作',
                     '收集写作素材，我要改写两篇小说','收录三到五篇资料','收集三篇左右','至少找五篇文章','每个网站各选四篇',
                     '写出四篇散文','收集上百篇文章','不要超过三篇文章']:
            self.assertFalse(collection_scope.requested(text).articles,text)

    def test_titles_and_example_prompts_do_not_set_a_collection_quota(self):
        for brief in ('新建『收集三篇原文』资料库，实际范围是手工造纸。',
                      '建立资料库，题材是“跨站搜索的历史”。',
                      '> Collect four articles from three sites.\n建库，主题是篆刻。',
                      'Build a library titled "Gather three reports from several sites".'):
            self.assertEqual(collection_scope.requested(brief),collection_scope.Coverage(),brief)
        brief='建立《收集三篇原文》资料库，从两个网站收集四篇原文，主题是“田野调查”。'
        self.assertEqual(collection_scope.requested(brief),collection_scope.Coverage(2,4))

    def test_only_unique_issued_paragraph_prefixes_complete_at_the_markdown_boundary(self):
        registry=Citations()
        known='00402521a43f3a4bbc996624'
        full='#natsum-source-'+known
        short=full[:-9]
        sample='依据[资料]('+short+')，再次见[另一段]( '+short+').'
        self.assertEqual(registry.delta('',sample),sample)
        registry.include([{'body':full},{'cid':known,'ref':short}])
        self.assertEqual(registry.expand(short),short)
        registry.include([{'cid':known,'ref':full}])
        expected=sample.replace(short,full)
        for position in range(len(sample)+1):
            before=registry.delta('',sample[:position])
            after=registry.delta(before,sample[position:])
            self.assertEqual(before+after,expected,position)
        output=''
        for char in sample:output+=registry.delta(output,char)
        self.assertEqual(output,expected)
        self.assertEqual(registry.expand(known[:15]),known)
        self.assertEqual(registry.expand(full),full)
        for inert in [short,'[资料]('+full+')','['+short+'](https://example.org)',
                      '[x](#natsum-source-00402521)','[x](#natsum-source-00402521a43f3a7)']:
            self.assertEqual(registry.delta('',inert),inert)
        second=known[:15]+'012345678'
        registry.include([{'cid':second,'ref':'#natsum-source-'+second}])
        self.assertEqual(registry.delta('',sample),sample)
        self.assertEqual(registry.expand(known[:17]),known)

    def test_concurrent_searches_share_only_identical_inflight_requests(self):
        batch=research_turn.Searches(lambda:False)
        entered,release=Event(),Event()
        original={'items':[{'title':'资料'}]}
        def live(**params):
            entered.set()
            if not release.wait(5):raise AssertionError('concurrent search did not resume')
            return original,[]
        with patch.object(web,'research',side_effect=live) as network, ThreadPoolExecutor(3) as pool:
            first=pool.submit(batch.research,{'query':'灯塔','limit':2},None)
            self.assertTrue(entered.wait(3))
            waiting=Event()
            from concurrent.futures import wait as actual
            def joined(*args,**kwargs):
                waiting.set()
                return actual(*args,**kwargs)
            with patch.object(research_turn,'wait',side_effect=joined):
                second=pool.submit(batch.research,{'limit':2,'query':'灯塔'},None)
                self.assertTrue(waiting.wait(3))
                release.set()
                a,b=first.result()[0],second.result()[0]
            self.assertEqual(network.call_count,1)
            a['items'][0]['pick']='s1'
            self.assertEqual(b,original)
            batch.research({'query':'灯塔','limit':2},None)
            self.assertEqual(network.call_count,2)

    def test_parallel_capacity_cancellation_and_negative_scopes(self):
        stopped=Event()
        batch=research_turn.Searches(stopped.is_set)
        barrier=Barrier(3)
        release=Event()
        guards=[]
        lock=Lock()
        def live(**params):
            with lock:guards.append(params['crawl'])
            barrier.wait(timeout=5)
            release.wait(5)
            return {'items':[]},[]
        with patch.object(web,'research',side_effect=live) as network, ThreadPoolExecutor(4) as pool:
            one=pool.submit(batch.research,{'query':'船队 -site:example.org'},None)
            two=pool.submit(batch.research,{'query':'海雾 -site:example.net'},None)
            barrier.wait(timeout=5)
            third=pool.submit(batch.research,{'query':'船台'},None)
            stopped.set()
            release.set()
            for job in (one,two,third):
                with self.assertRaises(InterruptedError):job.result(timeout=5)
            self.assertEqual(network.call_count,2)
            self.assertEqual({g.excluded for g in guards},{('example.net',),('example.org',)})
            self.assertIs(guards[0].gates,guards[1].gates)
            self.assertFalse(batch.inflight)

    def test_model_can_distinguish_an_incidental_match_from_the_main_subject(self):
        intro='漫游山间之前，先跟记者沿观景步道参观新开的旅馆和街边餐厅。'*5
        detail='救援队员把对讲机切到约定的频道。'*9
        page=web.Page(LINKS[0],('<article><p>'+intro+'</p><p>'+detail+'</p></article>').encode(),'html','utf-8','','')
        doc=web.page_document(page)
        reader=research_turn.Reading()
        def result(excerpt):
            report={'items':[dict(url=page.url,excerpt=excerpt)]}
            reader.remember(report,[(page,doc)],BRIEF)
            return report['items'][0]
        detail_only=result(detail)
        self.assertTrue(detail_only['opening'].startswith('漫游山间之前'))
        self.assertLessEqual(len(detail_only['opening']),105)
        self.assertEqual(detail_only['excerpt'],detail)
        first=result(intro)
        self.assertNotIn('opening',first)
        self.assertEqual(first['pick'],detail_only['pick'])

    def test_partial_reprints_are_flagged_for_the_model_and_never_silently_merged(self):
        reading=research_turn.Reading()
        body=''.join(f'观测编号{n}：队员穿过山谷时，听见北侧山口传来连续{n+1}声短促鸣笛。' for n in range(24))
        def add(url,body):
            page=web.Page(url,('<article><p>'+body+'</p></article>').encode(),'html','utf-8','','')
            doc=web.page_document(page)
            report={'items':[{'url':url,'title':'山中见闻'}]}
            reading.remember(report,[(page,doc)])
            return report['items'][0],identity.fingerprint(doc)
        a,first=add(LINKS[0],body)
        b,second=add(LINKS[3],'编者按：以下是原作者增补的现场记录。'+body.replace('连续13声','连续37声'))
        other,_=add(LINKS[4],body[:40]+''.join('火山工作组的盖革计数器位于测点'+str(i)+'。' for i in range(50)))
        self.assertEqual(b['similarTo']['pick'],a['pick'])
        self.assertGreater(b['similarTo']['shingleJaccard'],.55)
        self.assertNotIn('similarTo',other)
        self.assertFalse(identity.equivalent(first,second))
        self.assertEqual(reading.selected({'picks':[a['pick'],b['pick']]})['urls'],[LINKS[0],LINKS[3]])

    def test_multiple_parallel_results_preserve_distinct_sites_and_valid_picks(self):
        reading=research_turn.Reading()
        reading.MAX_PAGES=3
        def review(links,brief=BRIEF):
            pages=[fetch(u) for u in links]
            report={'items':[{'url':p.url} for p in pages]}
            reading.remember(report,[(p,web.page_document(p)) for p in pages],brief)
            return report
        one=review([LINKS[3]])
        self.assertIn('searchHint',one)
        key=one['items'][0]['pick']
        review(LINKS[:2])
        review([LINKS[2]])
        self.assertEqual(reading.selected({'picks':[key]})['urls'],[LINKS[3]])
        self.assertNotIn(LINKS[0],reading.pages)
        three=review([LINKS[4]])
        self.assertNotIn('searchHint',three)
        self.assertEqual(len(three['reviewedSites']),3)
        reading.MAX_PAGES=1
        last=review(LINKS[:2],'只读 site:example.org 的山地救援报道，给我建一个资料库')
        self.assertNotIn('searchHint',last)
        self.assertNotIn('pick',last['items'][0])
        self.assertEqual(reading.selected({'picks':[last['items'][1]['pick']]})['urls'],[LINKS[1]])
        self.assertEqual(reading.size,len(fetch(LINKS[1]).data))

    def test_snapshot_is_bounded_and_old_pick_cannot_switch_to_new_bytes(self):
        reading=research_turn.Reading()
        reading.MAX_PAGES=1
        def keep(page):
            result={'items':[{'url':page.url,'title':'现场报道'}]}
            reading.remember(result,[(page,web.page_document(page))])
            return result['items'][0]['pick']
        first=keep(fetch(LINKS[0]))
        self.assertEqual(first,keep(fetch(LINKS[0])))
        replacement=fetch(LINKS[1])
        replacement.url=LINKS[0]
        new=keep(replacement)
        self.assertNotEqual(new,first)
        with self.assertRaises(ValueError):reading.selected({'picks':[first]})
        keep(fetch(LINKS[2]))
        with self.assertRaises(ValueError):reading.selected({'picks':[new]})
        self.assertEqual(len(reading.pages),1)
        self.assertEqual(reading.size,len(fetch(LINKS[2]).data))


class TopicCollection(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        workspace=Workspace(str(root))
        self.addCleanup(workspace.close)
        env=patch.dict(os.environ,NATSUM_RETRIEVAL_SOCKET=str(root/'not-connected'))
        env.start()
        self.addCleanup(env.stop)
        library=Library(root)
        self.addCleanup(library.close)
        self.owner=SimpleNamespace(knowledge=library,data_root=root,workspace=workspace)
        self.store=library.store
        self.turn=self.active('writer-collect',BRIEF)
        self.download=patch.object(web,'fetch',side_effect=fetch)
        self.fetch=self.download.start()
        self.addCleanup(self.download.stop)
        public=patch.object(web,'discover',side_effect=AssertionError('unexpected search'))
        public.start()
        self.addCleanup(public.stop)

    def active(self,sid,query):
        turn=SimpleNamespace(native_owner=self.owner,remote_client=False,cancelled=Event(),
                             runtime_context={'sessionId':sid,'permission':'workspace-write'})
        tools.prepare(turn,query)
        return turn

    def call(self,tool,**args):
        return tools.call(self.turn,tool,args,lambda:self.turn)

    def test_fresh_search_has_no_persistent_side_effect_or_import_suggestion(self):
        from native import turn_catalog
        self.turn=self.active('ordinary','收集并下载几份山地救援资料，写一段故事')
        names={t['name'] for t in tools.definitions(self.turn)}
        self.assertIn('web_research',names)
        self.assertFalse(any(n.startswith('knowledge_') for n in names))
        # Resident MCP tools can return in different model API formats.
        all_tools=[{'name':'knowledge_collect'},{'name':'mcp__natsum_host__knowledge_search'},
                   {'type':'function','function':{'name':'natsum_host_knowledge_collect'}},
                   {'functionDeclarations':[{'name':'knowledge_read'}]},
                   {'type':'namespace','name':'mcp__natsum_host__','tools':[{'name':'knowledge_collect'}]}]
        unrelated=[{'name':'web_research'},{'name':'mcp__other__knowledge_read'},
                   {'type':'namespace','name':'external','tools':[{'name':'knowledge_collect'}]}]
        self.assertEqual(turn_catalog(self.turn,{'tools':all_tools+unrelated})['tools'],unrelated)
        self.assertEqual(turn_catalog(self.turn,{'tools':all_tools,'tool_choice':'auto'}),{})
        self.turn.executor='claude'
        deferred=('The following deferred tools are now available via ToolSearch.\n'
                  'mcp__natsum_host__knowledge_collect\nmcp__natsum_host__web_research\nmcp__other__knowledge_collect')
        system=[{'type':'text','text':deferred}]
        payload={'messages':[{'role':'system','content':system},{'role':'user','content':deferred}],'tools':[{'name':'ToolSearch'}]}
        projected=turn_catalog(self.turn,payload)
        self.assertEqual(projected['messages'][0]['content'][0]['text'],deferred.replace('mcp__natsum_host__knowledge_collect\n',''))
        self.assertEqual(projected['messages'][1]['content'],deferred)
        self.assertEqual(system[0]['text'],deferred)
        tools.set_query(self.turn,'建一个资料库')
        self.assertEqual(turn_catalog(self.turn,payload),payload)
        tools.set_query(self.turn,'帮我查一下山地救援资料')
        result=self.call('web_research',query='山地救援',urls=LINKS[:2])
        self.assertTrue(result['items'])
        self.assertNotIn('入库',str(result))
        self.assertFalse(any('pick' in row for row in result['items']))
        attempt=tools.rpc(self.turn,'knowledge_collect',{'book':'擅自建立','create':True,'urls':LINKS},lambda:self.turn)
        self.assertTrue(attempt['isError'])
        self.assertFalse(self.store.list()['books'])

    def test_create_is_one_turn_and_selected_book_does_not_constrain_normal_tasks(self):
        sid='one-turn'
        self.turn=self.active(sid,'请建立「港口」知识库，保存这段笔记')
        self.call('knowledge_collect',book='港口',create=True,name='航标',note='北堤的航标每隔七秒闪一次。')
        book=self.turn.knowledge_created
        self.assertTrue(book)
        self.assertEqual(self.turn.knowledge_scope['book'],book)
        self.assertIsNone(self.store.selection(*tools.binding(self.turn)))
        for query in ['继续','修复脚本里的错误','写一个港口故事','搜索港口的天气']:
            tools.set_query(self.turn,query)
            self.assertIsNone(self.turn.knowledge_scope)
            self.assertEqual(tools.evidence(self.turn),'')
            self.assertIn('knowledge_collect',tools.hidden_tools(self.turn))
        self.turn=self.active(sid,'把这段资料存入知识库「港口」')
        self.call('knowledge_collect',book='港口',name='船名',note='靠港的船叫渡鸦。')
        self.store.bind(*tools.binding(self.turn),book)
        self.turn=self.active(sid,'请修复代码里的排序算法，然后写单元测试')
        self.assertEqual(tools.evidence(self.turn),'')
        self.assertIn('knowledge_collect',tools.hidden_tools(self.turn))
        with self.assertRaises(ValueError):
            self.call('knowledge_collect',book='港口',name='无关',note='未授权')
        tools.set_query(self.turn,'参考港口知识库，航标多久闪一次？')
        self.assertIn('独立推理',tools.evidence(self.turn))
        tools.set_query(self.turn,'只根据知识库回答，航标多久闪一次？')
        self.assertIn('只依据指定资料',tools.evidence(self.turn))

    def test_invalid_pick_receipt_keeps_current_choices_without_a_partial_write(self):
        import json
        rows=self.call('web_research',query='山地救援',urls=LINKS)['items']
        ids={row['url']:row['pick'] for row in rows}
        keys=list(map(ids.get,LINKS))
        self.turn.knowledge_reading.drop(LINKS[1])
        stale='expired-untrusted-id'
        args=dict(book='观察',create=True,picks=[*keys[:3],stale,*keys[3:]])
        reply=tools.rpc(self.turn,'knowledge_collect',args,lambda:self.turn)
        self.assertTrue(reply['isError'])
        raw=reply['content'][0]['text']
        self.assertNotIn(stale,raw)
        self.assertNotIn(keys[1]+'"',raw)
        receipt=json.loads(raw)
        self.assertEqual(receipt['invalidPositions'],[2,4])
        self.assertEqual(receipt['currentPicks'],keys[:1]+keys[2:])
        self.assertEqual(receipt['saved'],0)
        self.assertFalse(self.store.list()['books'])
        event=self.call('knowledge_collect',book='观察',create=True,picks=receipt['currentPicks'])
        self.assertEqual(event['saved'],4)

    def test_rpc_explains_scope_conflict_and_returns_the_edit_before_the_review(self):
        import json
        self.turn=self.active('reselect','从 site:example.org 收集公开救援资料，创建知识库')
        forbidden=LINKS[3]+'?topic=rain'
        reply=tools.rpc(self.turn,'knowledge_collect',
                        dict(create=True,book='观察',urls=[forbidden]),lambda:self.turn)
        self.assertTrue(reply['isError'])
        text=reply['content'][0]['text']
        self.assertNotIn('?topic=',text)
        issue=json.loads(text)
        self.assertEqual(issue['sites'],['example.org'])
        self.assertEqual(issue['host'],'observer.net')
        self.assertFalse(self.store.list()['books'])
        self.fetch.assert_not_called()
        self.turn=self.active('preview',BRIEF)
        found=self.call('web_research',query='山地救援',urls=LINKS)
        ids={row['url']:row['pick'] for row in found['items']}
        reply=tools.rpc(self.turn,'knowledge_collect',dict(book='山谷',create=True,
                        picks=[ids[u] for u in LINKS[:4]]),lambda:self.turn)
        self.assertFalse(reply.get('isError'))
        data=json.loads(reply['content'][0]['text'])
        self.assertEqual(data['state'],'select_sources')
        self.assertLess(list(data).index('next'),list(data).index('alternatives'))
        self.assertFalse(self.store.list()['books'])

    def test_propose_compare_choose_without_writing_or_refetching(self):
        found=self.call('web_research',query='山地救援',urls=LINKS)
        picks={row['url']:row['pick'] for row in found['items']}
        self.assertEqual(len(picks),5)
        self.assertEqual(self.fetch.call_count,5)
        self.assertFalse(self.store.list()['books'])
        issue=self.call('knowledge_collect',create=True,book='山谷',picks=[picks[u] for u in LINKS[:4]])
        self.assertEqual(issue['state'],'select_sources')
        self.assertEqual(issue['siteCount'],2)
        self.assertIn(LINKS[4],[row['url'] for row in issue['alternatives']])
        self.assertFalse(self.store.list()['books'])
        result=self.call('knowledge_collect',picks=[picks[u] for u in LINKS[1:]])
        self.assertEqual(result['saved'],4)
        self.assertEqual(result['siteCount'],3)
        self.assertEqual((result['missingSites'],result['remaining']),(0,0))
        self.assertEqual(result['book'],'山谷')
        self.assertEqual(self.fetch.call_count,5)
        self.assertNotIn(LINKS[0],{r['origin'] for r in result['items']})
        again=self.call('knowledge_collect',book='山谷',picks=[picks[LINKS[1]]])
        self.assertEqual((again['saved'],again['sourceCount']),(0,4))
        self.assertEqual(len(again['duplicates']),1)

    def test_records_only_keeps_leads_and_returns_valid_choices_without_a_write(self):
        url='https://zh.wikipedia.org/wiki/Lighthouse'
        query='帮我建个山地救援资料库，只看真实工作记录或报道。'
        tools.set_query(self.turn,query)
        def load(link,**kwargs):
            if link!=url:return fetch(link,**kwargs)
            return web.Page(url,fetch(LINKS[4]).data,'html','utf-8','','')
        self.fetch.side_effect=load
        found=self.call('web_research',query='山地救援',urls=[url,LINKS[0],LINKS[3]])
        rows={row['url']:row for row in found['items']}
        self.assertTrue(rows[url]['referenceOnly'])
        self.assertNotIn('pick',rows[url])
        self.assertNotIn('wikipedia.org',found['reviewedSites'])
        issue=self.call('knowledge_collect',create=True,book='观察哨',picks=[rows[LINKS[0]]['pick']],urls=[url])
        self.assertEqual((issue['state'],issue['outsideScope']),('select_sources',[url]))
        self.assertEqual(issue['arguments']['urls'],LINKS[:1])
        self.assertNotIn(url,[row['url'] for row in issue['alternatives']])
        self.assertFalse(self.store.list()['books'])
        args=issue['arguments']
        args['urls'].append(LINKS[3])
        self.assertEqual(self.call('knowledge_collect',**args)['saved'],2)
        self.assertEqual(self.fetch.call_count,3)
        self.turn=self.active('allows-encyclopedias','建个山地救援资料库，也收百科。')
        again=self.call('web_research',query='山地救援',urls=[url])['items'][0]
        self.assertIn('pick',again)
        self.assertEqual(again['sourceType'],'encyclopedia')
        self.assertNotIn('referenceOnly',again)

    def test_model_reconsiders_a_mixed_shortlist_once_without_user_prompts(self):
        tools.set_query(self.turn,'建个写作资料库，题材是山地救援。排除广告和营销页。')
        def load(link,**kwargs):
            page=fetch(link)
            if link==LINKS[4]:
                page.data=page.data.replace('山地救援笔记'.encode(),'小镇网红打卡地'.encode())
            return page
        self.fetch.side_effect=load
        found=self.call('web_research',query='山地救援',urls=[LINKS[0],LINKS[3],LINKS[4]])
        picks={r['url']:r['pick'] for r in found['items']}
        review=self.call('knowledge_collect',book='登山',create=True,picks=list(picks.values()))
        self.assertEqual(review['state'],'select_sources')
        self.assertEqual(review['arguments']['picks'],list(picks.values()))
        promo=next(r for r in review['review']['items'] if r['url']==LINKS[4])
        self.assertIn('标题含推广线索',promo['risks'])
        self.assertTrue(promo['excerpt'])
        self.assertFalse(self.store.list()['books'])
        choice=review['arguments']
        choice['picks'].remove(promo['pick'])
        accepted=self.call('knowledge_collect',**choice)
        self.assertEqual(accepted['saved'],2)
        self.assertEqual({row['origin'] for row in accepted['items']},{LINKS[0],LINKS[3]})
        self.assertEqual(self.fetch.call_count,3)

    def test_query_before_naming_is_read_only_and_carries_scope_into_selection(self):
        tools.set_query(self.turn,'查找山地救援公开报告，建一个写作素材库。')
        host=LINKS[3].split('/')[2]
        candidates=[dict(title='山地救援',url=LINKS[3],channel='selected')]
        with patch.object(web,'discover',return_value=candidates):
            first=self.call('knowledge_collect',query='山地救援',sites=[host])
        self.assertEqual(first['state'],'select_sources')
        self.assertEqual(first['saved'],0)
        self.assertNotIn('book',first['arguments'])
        self.assertFalse(self.store.list()['books'])
        with self.assertRaises(ValueError):
            self.call('knowledge_collect',book='山地搜救',urls=[LINKS[0]])
        pick=first['items'][0]['pick']
        with self.assertRaises(ValueError):self.call('knowledge_collect',picks=[pick])
        self.assertFalse(self.store.list()['books'])
        saved=self.call('knowledge_collect',book='山地搜救',picks=[pick])
        self.assertEqual(saved['book'],'山地搜救')
        self.assertEqual(saved['saved'],1)

    def test_unspecified_count_still_demands_a_real_preview(self):
        tools.set_query(self.turn,'查找山地救援公开报告，建一个写作素材库。')
        first=self.call('knowledge_collect',book='自拟书名',urls=[LINKS[3]])
        self.assertEqual(first['state'],'select_sources')
        self.assertFalse(self.store.list()['books'])
        pick=first['items'][0]['pick']
        saved=self.call('knowledge_collect',picks=[pick])
        self.assertEqual(saved['book'],'自拟书名')
        self.assertEqual(saved['saved'],1)
        self.assertEqual(self.fetch.call_count,1)

    def test_article_category_quota_does_not_lock_a_multi_source_book(self):
        tools.set_query(self.turn,'帮我新建山地救援资料库，共三篇原文，只选一篇日记，其余两篇选访谈。')
        first=self.call('web_research',query='山地救援',urls=[LINKS[0],*LINKS[3:]])
        picks=[row['pick'] for row in first['items']]
        saved=self.call('knowledge_collect',book='救援访谈',create=True,picks=picks)
        self.assertEqual((saved['saved'],saved['sourceCount'],saved['siteCount']),(3,3,3))
        self.assertEqual(self.fetch.call_count,3)

    def test_local_files_only_create_a_new_book_and_remain_readable_in_a_new_chat(self):
        old=self.store.create('旧资料')['id']
        self.store.ingest(old,b'other material','old.txt')
        workspace=self.owner.workspace.root
        self.store.bind(workspace,'local',old)
        (Path(workspace)/'笔记.txt').write_text('值班队员每晚测试红色应急电台。'*20,encoding='utf-8')
        self.turn=self.active('local','只用本机文件，建立「电台夜班」知识库，导入笔记.txt。')
        self.assertFalse(self.turn.knowledge_scope)
        saved=self.call('knowledge_collect',book='电台夜班',create=True,paths=['笔记.txt'])
        self.assertEqual((saved['book'],saved['saved']),('电台夜班',1))
        self.assertEqual(len(self.store.list(old)['sources']),1)
        self.turn=self.active('local-next','参考知识库「电台夜班」，写一个夜班电台的故事。不要联网。')
        self.assertIn('红色应急电台',tools.evidence(self.turn))
        self.assertEqual(self.call('knowledge_search')['total'],1)
        self.assertIsNone(self.store.selection(workspace,'local-next'))
        self.fetch.assert_not_called()

    def test_fresh_collection_never_implicitly_appends_to_the_bound_book(self):
        old=self.store.create('旧资料')['id']
        self.store.ingest(old,b'old article','old.txt')
        binding=self.owner.workspace.root,'writer-collect'
        prior=self.store.bind(*binding,old)
        self.turn=self.active(binding[1],'帮我新建一个知识库，收集山地救援资料')
        self.assertFalse(tools.evidence(self.turn))
        pick=self.call('web_research',query='山地救援',urls=[LINKS[0]])['items'][0]['pick']
        for args in ({},{'book':'旧资料','create':True},{'book':old}):
            with self.assertRaises(ValueError):self.call('knowledge_collect',picks=[pick],**args)
        self.assertEqual(self.store.selection(*binding),prior)
        result=self.call('knowledge_collect',book='新资料',create=True,picks=[pick])
        self.assertEqual(result['book'],'新资料')
        self.assertEqual(self.store.selection(*binding),prior)
        self.assertEqual(self.turn.knowledge_scope['name'],'新资料')
        self.assertEqual(len(self.store.list(old)['sources']),1)
        second=self.call('knowledge_collect',picks=[pick])
        self.assertEqual(second['saved'],0)
        self.assertEqual(second['sourceCount'],1)
        self.assertEqual(self.call('knowledge_search')['total'],1)

    def test_changed_scope_between_preview_and_creation_is_not_overwritten(self):
        original=self.store.create('甲')['id']
        other=self.store.create('乙')['id']
        pair=self.owner.workspace.root,'switch'
        self.store.bind(*pair,original)
        self.turn=self.active('switch','新建资料库，收集山地救援报道')
        preview=self.call('knowledge_collect',book='丙',urls=[LINKS[0]])
        after=self.store.bind(*pair,other)
        with self.assertRaisesRegex(ValueError,'范围已更改'):
            self.call('knowledge_collect',picks=[preview['items'][0]['pick']])
        self.assertEqual(after,self.store.selection(*pair))
        self.assertEqual(len(self.store.list()['books']),2)

    def test_declining_a_bound_book_stops_prompt_and_tools_for_one_turn(self):
        key=self.store.create('训练日记')['id']
        self.store.ingest(key,('队员使用夜班电台记录风速。'*24).encode(),'巡检.txt')
        binding=self.owner.workspace.root,'pause'
        selected=self.store.bind(*binding,key)
        query='本轮不要使用知识库，只写一段山地救援小说'
        self.turn=self.active('pause',query)
        payload={'messages':[{'role':'user','content':query}]}
        self.assertIs(tools.ground(self.turn,'/v1/chat/completions',payload),payload)
        names={t['name'] for t in tools.definitions(self.turn)}
        self.assertFalse(any(n.startswith('knowledge_') for n in names))
        self.assertIn('web_research',names)
        for args in ({},{'query':'电台'},{'book':'训练日记','query':'电台'}):
            with self.assertRaisesRegex(ValueError,'停用'):self.call('knowledge_search',**args)
        self.assertEqual(self.store.selection(*binding),selected)
        self.turn=self.active('pause','参考知识库写夜班电台，不要使用套话。')
        self.assertIn('夜班电台',tools.evidence(self.turn))
        tools.set_query(self.turn,query)
        self.assertFalse(tools.evidence(self.turn))

    def test_prior_job_receipt_only_discloses_selected_sources(self):
        tools.set_query(self.turn,'新建知识库，收集山地救援资料')
        report=self.call('web_research',query='山地救援',urls=LINKS[3:])
        job=self.call('knowledge_collect',book='救援',picks=[r['pick'] for r in report['items']])
        a,b=job['items']
        key=self.store.find_book('救援')
        self.store.bind(self.owner.workspace.root,'narrow',key,[a['id']])
        self.turn=self.active('narrow','查看知识库的进度')
        receipt=tools.rpc(self.turn,'knowledge_search',{'job':job['job']},lambda:self.turn)
        self.assertFalse(receipt.get('isError'))
        text=receipt['content'][0]['text']
        self.assertIn(a['cid'],text)
        self.assertNotIn(b['cid'],text)
        self.assertNotIn(b['origin'],text)
        self.assertEqual(self.turn.knowledge_citations.expand(b['cid'][:16]),b['cid'][:16])
        narrowed=self.call('knowledge_search',job=job['job'])
        self.assertEqual((narrowed['saved'],narrowed['sourceCount']),(1,1))
        self.assertEqual(narrowed['items'],[a])

    def test_native_web_operators_persist_without_disclosing_the_brief(self):
        prompt='保留私人手稿标题，只参考 site:example.org -site:de.example.org'
        for url in (LINKS[0],LINKS[3]):
            with self.assertRaises(ValueError):
                relay.request({'op':'fetch','url':url},lambda:False,True,brief=prompt)
        self.fetch.assert_not_called()
        with patch.object(web,'search_channels',return_value={'results':[{'url':LINKS[1]}]}) as search:
            relay.request({'op':'search','query':'山地救援 site:fr.example.org'},lambda:False,True,brief=prompt)
            self.assertEqual(search.call_args.args[0],'山地救援 site:fr.example.org -site:de.example.org')
        with patch.object(web,'search_channels',return_value={'results':[]}):
            reply=relay.request({'op':'search','query':'救援'},lambda:False,True,brief=prompt)
            self.assertEqual(reply,{'results':[],'empty':True,'scoped':True})
            self.assertTrue(relay.request({'op':'search','query':'救援 site:example.org'},lambda:False,True)['scoped'])
            self.assertFalse(relay.request({'op':'search','query':'救援'},lambda:False,True)['scoped'])
        with patch.object(web,'search_channels',return_value={'results':[],'error':'unavailable'}):
            with self.assertRaisesRegex(ValueError,'限定站点检索暂不可用'):
                relay.request({'op':'search','query':'救援'},lambda:False,True,brief=prompt)
        with patch.object(web,'search_channels',side_effect=OSError):
            with self.assertRaisesRegex(ValueError,'限定站点检索暂不可用'):
                relay.request({'op':'search','query':'救援'},lambda:False,True,brief=prompt)
            with self.assertRaises(OSError):
                relay.request({'op':'search','query':'救援'},lambda:False,True)
        with self.assertRaises(ValueError):
            relay.request({'op':'search','query':'救援 site:other.com'},lambda:False,True,brief=prompt)

    def test_multi_batch_import_is_readable_but_does_not_bind_future_turns(self):
        brief='新建知识库，收集山地救援资料'
        self.turn=self.active('batches',brief)
        found=self.call('web_research',query='山地救援',urls=LINKS[:2])
        payload={'messages':[{'role':'user','content':brief}]}
        for row in found['items']:
            saved=self.call('knowledge_collect',book='救援记录',picks=[row['pick']])
            self.assertEqual(saved['saved'],1)
            with patch.object(self.owner.knowledge,'search',side_effect=AssertionError('unrequested retrieval')):
                self.assertIs(tools.ground(self.turn,'/v1/messages',payload),payload)
            loaded=self.call('knowledge_read',cid=saved['items'][0]['cid'],before=0,after=0)
            self.assertTrue(loaded['items'][0]['body'])
        self.turn=self.active('batches','写一段关于山地救援队护目镜除雾的故事。')
        self.assertIsNone(self.turn.knowledge_scope)
        self.assertFalse(tools.evidence(self.turn))
        self.turn=self.active('batches','参考资料库「救援记录」写一段关于山地救援队护目镜除雾的故事。')
        self.assertIn('护目镜',tools.evidence(self.turn))
        self.assertEqual(self.call('knowledge_search')['total'],2)

    def test_mixed_picks_and_urls_preserve_reviewed_choices_across_a_new_preview(self):
        tools.set_query(self.turn,'建立写作资料库，收集山地救援的公开原文，去掉重复项')
        first=self.call('web_research',query='救援',urls=LINKS[:2])
        picks=[row['pick'] for row in first['items']]
        preview=self.call('knowledge_collect',book='山地',create=True,picks=picks,
                          urls=[LINKS[0]+'?utm_source=test',LINKS[3]])
        self.assertEqual(preview['state'],'select_sources')
        self.assertEqual(preview['arguments']['picks'],picks)
        self.assertEqual(self.fetch.call_count,3)
        self.assertFalse(self.store.list()['books'])
        # The model can still change its mind about the second original.
        pending=preview['arguments']
        pending['picks']=[picks[0],preview['items'][0]['pick']]
        done=self.call('knowledge_collect',**pending,urls=[LINKS[3]])
        self.assertEqual((done['saved'],done['sourceCount']),(2,2))
        self.assertEqual({r['origin'] for r in done['items']},{first['items'][0]['url'],LINKS[3]})
        self.assertEqual(self.fetch.call_count,3)

    def test_mixed_picks_do_not_extend_scope_or_accept_local_inputs(self):
        self.turn=self.active('sites','从 site:example.org 收集公开救援资料，创建知识库')
        pick=self.call('web_research',query='救援',urls=LINKS[:1])['items'][0]['pick']
        for args in ({'urls':[LINKS[4]]},{'paths':['work.md']},{'urls':['file:///work.md']},
                     {'browserUrl':LINKS[0]},{'note':'不应写入','name':'草稿'}):
            with self.assertRaises(ValueError):
                self.call('knowledge_collect',book='救援',picks=[pick],**args)
        self.assertFalse(self.store.list()['books'])
        self.assertEqual(self.fetch.call_count,1)

    def test_cross_kernel_web_fetch_owner_does_not_outlive_a_turn(self):
        server=SimpleNamespace(kernel=SimpleNamespace(current=lambda:self.turn))
        review=relay.reviewer(server,self.turn)
        command={'op':'fetch','url':LINKS[0],'reviewIfCollecting':True}
        self.assertEqual(relay.request(command,lambda:False,True,reviewed=review,brief='读网页'),{'direct':True})
        self.fetch.assert_not_called()
        reply=relay.request(command,lambda:False,True,reviewed=review,brief=BRIEF)
        self.assertIn('pick',reply)
        self.assertEqual(self.call('knowledge_collect',book='风雪',picks=[reply['pick']])['saved'],1)
        self.assertEqual(self.fetch.call_count,1)
        prior=self.turn
        self.turn=self.active('different','不要联网')
        response=relay.request({'op':'fetch','url':LINKS[2]},lambda:False,True,reviewed=review)
        self.assertNotIn('pick',response)
        self.assertNotIn(LINKS[2],prior.knowledge_reading.pages)
        self.assertFalse(self.turn.knowledge_reading.pages)
        self.turn=prior
        self.turn.cancelled.set()
        self.assertIsNone(review(LINKS[2],fetch(LINKS[2]),web.page_document(fetch(LINKS[2]))))

    def test_named_scope_matches_one_library_once_without_binding_future_sessions(self):
        book=self.store.create('救援档案')['id']
        other=self.store.create('另一份资料')['id']
        self.store.ingest(book,('山地救援队的值班员使用夜班电台。'*30).encode(),'电台.txt')
        self.store.ingest(other,b'different','other.txt')
        query='只参考本机资料库「救援档案」，写一段夜班电台的故事。不要联网。'
        self.turn=self.active('new',query)
        self.assertEqual(self.turn.knowledge_scope['book'],book)
        self.assertIsNone(self.store.selection(self.owner.workspace.root,'new'))
        self.assertIn('夜班电台',tools.evidence(self.turn))
        with self.assertRaises(ValueError):self.call('knowledge_search',book=other,query='different')
        tools.set_query(self.turn,'不再使用资料库')
        self.assertFalse(self.turn.knowledge_scope)
        self.assertFalse(tools.evidence(self.turn))
        for text in ['不要参考资料库「救援档案」','参考资料库「救援档案」和资料库「另一份资料」',
                     '有本名叫「救援档案」的小说','仅使用网页，不要使用知识库「救援档案」']:
            self.assertIsNone(self.active('new',text).knowledge_scope,text)
        for text in ['参考救援档案资料库，写夜班。','使用资料库 救援档案，写一段小说。',
                     '不用联网，只参考资料库‘救援档案’。','不要访问网页，查阅知识库「救援档案」。',
                     "Use the library '救援档案'. Do not use the web."]:
            self.assertEqual(self.active('new',text).knowledge_scope['book'],book)
        self.assertFalse(self.active('new','不要使用网络或知识库「救援档案」。').knowledge_scope)
        self.store.create('档案')
        self.assertIsNone(self.active('new','参考救援档案资料库，写夜班。').knowledge_scope)
        self.assertEqual(self.active('new',query).knowledge_scope['book'],book)
        self.store.bind(self.owner.workspace.root,'new',other)
        self.assertEqual(self.active('new',query).knowledge_scope['book'],other)

    def test_negated_library_name_does_not_grant_read_access(self):
        root=self.owner.workspace.root
        for name,requests in (
                ('救援档案',('不要参考救援档案资料库，直接写夜班。','别用「救援档案」知识库。',
                           '不要使用网络或救援档案资料库。','不要参考救援档案资料库，改用不存在的资料库。')),
                ('Field Notes',('Do not use the Field Notes library.',"Don't read the library 'Field Notes'.",
                                'Do not use the field notes library. Use the Field Notes library.'))):
            key=self.store.create(name)['id']
            self.store.ingest(key,b'fictional test content','notes.txt')
            selection=self.store.bind(root,'bound',key)
            for sid in ('fresh','bound'):
                for query in requests:
                    with self.subTest(sid=sid,query=query):
                        self.turn=self.active(sid,query)
                        self.assertTrue(self.turn.knowledge_paused)
                        self.assertIsNone(self.turn.knowledge_scope)
                        self.assertFalse(tools.evidence(self.turn))
                        with self.assertRaisesRegex(ValueError,'停用'):
                            self.call('knowledge_search',book=name)
            self.assertEqual(self.store.selection(root,'bound'),selection)
            self.assertIsNone(self.store.selection(root,'fresh'))
        for query in ('不要联网，仅参考救援档案资料库。','不用联网，只参考救援档案资料库。'):
            turn=self.active('fresh',query)
            self.assertEqual(turn.knowledge_scope['name'],'救援档案')
            self.assertTrue(tools.offline(turn))

    def test_excluding_one_book_cannot_expand_another_binding(self):
        root=self.owner.workspace.root
        for old,new,requests in (
                ('救援档案','山地手记',('不用救援档案资料库，改用山地手记资料库。',
                                       '不要参考知识库「救援档案」，只参考资料库「山地手记」。')),
                ('甲','乙',('不用甲库，改用乙库。',)),
                ('Field Notes','Mountain Notes',('Do not use the Field Notes library. Use the Mountain Notes library.',
                                                  "Avoid reading the library 'Field Notes', use the library 'Mountain Notes'."))):
            a=self.store.create(old)['id']
            b=self.store.create(new)['id']
            one=self.store.ingest(b,b'first text','1.txt')['id']
            self.store.ingest(b,b'second text','2.txt')
            before=self.store.bind(root,'other',a)
            limited=self.store.bind(root,'limited',b,[one])
            for query in requests:
                with self.subTest(query=query):
                    self.turn=self.active('other',query)
                    self.assertTrue(self.turn.knowledge_paused)
                    self.assertFalse(tools.evidence(self.turn))
                    for name in (old,new):
                        with self.assertRaisesRegex(ValueError,'停用'):self.call('knowledge_search',book=name)
                    self.assertEqual(self.store.selection(root,'other'),before)
                    for sid,count in (('fresh',2),('limited',1)):
                        self.turn=self.active(sid,query)
                        self.assertEqual(self.turn.knowledge_scope['book'],b)
                        self.assertEqual(self.call('knowledge_search')['total'],count)
                        with self.assertRaises(ValueError):self.call('knowledge_search',book=old)
                    self.assertEqual(self.store.selection(root,'limited'),limited)
                    self.assertIsNone(self.store.selection(root,'fresh'))

    def test_a_bare_replacement_in_a_draft_never_opens_a_library(self):
        a=self.store.create('甲')['id']
        b=self.store.create('乙')['id']
        root=self.owner.workspace.root
        self.store.bind(root,'old',a)
        self.store.bind(root,'new',b)
        query='不用甲，改用乙。'
        for sid in ('fresh','old'):
            self.turn=self.active(sid,query)
            self.assertFalse(self.turn.knowledge_scope)
            for name in ('甲','乙'):
                with self.assertRaises(ValueError):self.call('knowledge_search',book=name)
        self.assertEqual(self.active('new',query).knowledge_scope['book'],b)
        self.store.create('套话')
        self.assertEqual(self.active('new','写一段夜班故事，不要使用套话。').knowledge_scope['book'],b)

    def test_resident_actor_detaches_page_snapshots_at_turn_end(self):
        reply=self.call('web_research',query='山地救援',urls=[LINKS[1]])
        pick=reply['items'][0]['pick']
        self.assertTrue(self.turn.knowledge_reading.pages)
        late=relay.reviewer(SimpleNamespace(active=self.turn),self.turn)
        tools.release(self.turn)
        self.assertTrue(self.turn.knowledge_searches.closed.is_set())
        self.assertFalse(self.turn.knowledge_reading.pages)
        with self.assertRaises(ValueError):self.call('knowledge_collect',book='拒绝',picks=[pick])
        self.assertIsNone(late(LINKS[1],fetch(LINKS[1]),web.page_document(fetch(LINKS[1]))))
        self.assertFalse(self.store.list()['books'])

    def test_shared_topic_name_cannot_turn_new_book_into_an_append(self):
        old=self.store.create('山地救援')['id']
        tools.set_query(self.turn,'新建山地救援资料库，收集野外搜救资料')
        with self.assertRaisesRegex(ValueError,'另拟'):
            self.call('knowledge_collect',book='山地救援',create=True,urls=LINKS[:1])
        self.assertFalse(self.store.list(old)['sources'])
        self.assertFalse(self.fetch.called)
        self.assertIsNone(self.store.selection(self.owner.workspace.root,'writer-collect'))

    def test_open_collection_after_dedup_suggests_only_independent_read_sites(self):
        self.turn=self.active('review-more','建立知识库，主题是山地救援。联网收集公开报道，排除营销页。')
        self.addCleanup(tools.release,self.turn)
        candidates=self.call('web_research',query='山地救援',urls=LINKS)
        picks={row['url']:row['pick'] for row in candidates['items']}
        key=self.store.create('山谷')['id']
        self.turn.knowledge_created=key
        first=self.store.ingest(key,'山路上的救援'.encode(),'原文.txt',origin=LINKS[0])
        job={'id':'j','state':'completed','total':2,'done':2,
             'detail':{'items':[first],'errors':[],'saved':1,'duplicates':[first]}}
        result=tools.progress(job,self.store,key,[],self.turn)
        self.assertEqual(result['siteCount'],1)
        self.assertEqual({q['pick'] for q in result['otherSites']},{picks[url] for url in LINKS[3:]})
        self.assertEqual(self.fetch.call_count,len(LINKS))
        self.assertEqual(len(self.store.list(key)['sources']),1)
        self.turn.knowledge_query+='只从 site:example.org 选资料。'
        self.assertNotIn('otherSites',tools.progress(job,self.store,key,[],self.turn))

    def test_pending_import_receipt_does_not_prompt_immediate_resubmission(self):
        key=self.store.create('示例库')['id']
        self.turn.knowledge_created=key
        receipt={'state':'running','id':'j','total':4,'done':0,'detail':{'items':[],'errors':[]}}
        status=tools.progress(receipt,self.store,key,[],self.turn)
        self.assertIn('job',status['next'])
        self.assertEqual(status['saved'],0)
        self.assertEqual(status['remaining'],4)

    def test_existing_book_plan_and_remote_cannot_reuse_creation_grant(self):
        self.store.create('同名旧库')
        with self.assertRaises(ValueError):
            self.call('knowledge_collect',book='同名旧库',create=True,urls=[LINKS[0]])
        self.turn.runtime_context['planMode']=True
        with self.assertRaises(ValueError):self.call('knowledge_collect',book='山地',urls=[LINKS[0]])
        self.turn.remote_client=True
        with self.assertRaises(ValueError):self.call('web_research',query='观察',urls=[LINKS[0]])
        self.assertEqual(self.fetch.call_count,0)


if __name__=='__main__':
    unittest.main()
