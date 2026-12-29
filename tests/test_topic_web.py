"""Topic-only web research. No credentials, user libraries or live network."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
import json
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend/natsum-service"))
from knowledge import channels, web, web_evidence as evidence


def page(url,title,body,links=''):
    html=f'<title>{title}</title><main><article><h1>{title}</h1><p>{body}</p>{links}</article></main>'
    return web.Page(url,html.encode(),'html','utf-8','2026-01-01','')


def response(status,body=b'',**headers):
    return SimpleNamespace(status=status,length=0,read1=Mock(side_effect=[body,b'']),
                           getheader=lambda key,default=None:headers.get(key,default))


class Discovery(unittest.TestCase):
    def test_long_mixed_questions_keep_one_short_literal_chinese_subject(self):
        queries=['制琴师 演奏厅 访谈 乐器保养 老作坊',
                 '提琴制琴师 乐器保养 演奏厅 工具 记录','制琴师 乐器保养 访谈 工作流程']
        mixed=queries+['Instrument makers interview watch list','violin repair workshop','violin maintenance']
        phrases=channels.press_terms(mixed,[],[])
        self.assertEqual(phrases,channels.press_terms(queries,[],[]))
        self.assertEqual(len(phrases),2)
        self.assertIn('制琴师',phrases[0].split())
        self.assertLessEqual(len(phrases[0].replace(' ','')),10)
        self.assertEqual(phrases[1],'制琴师')
        self.assertEqual(channels.press_terms(['NASA 发射'],[],[])[0].split(),['发射','NASA'])
        self.assertFalse(channels.press_terms(mixed,['publisher.example'],[]))
        self.assertFalse(channels.press_terms(mixed,[],['chinanews.com.cn']))

    def test_short_press_queries_stay_complementary_and_obey_site_scope(self):
        q=['手工陶瓷 作坊','传统陶瓷 瓷釉 高温','陶瓷 瓷釉 高温 作坊','木雕 site:museum.example']
        phrases=channels.press_terms(q,[],[])
        self.assertEqual({frozenset(x.split()) for x in phrases},
                         {frozenset(('手工陶瓷','作坊')),frozenset(('传统陶瓷','瓷釉','高温'))})
        self.assertEqual(channels.press_terms(['民俗 技艺'],[],[]),['民俗 技艺'])

    def test_press_budget_and_deduplication_across_short_and_specific_lookups(self):
        shared='https://www.chinanews.com.cn/cul/2026/03-16/180.shtml'
        new='https://www.chinanews.com.cn/cul/2026/03-18/189.shtml'
        def result(rows):
            return SimpleNamespace(data=('var docArr = '+json.dumps(rows)+';').encode())
        first=result([dict(url=shared,title='乐器工坊',content_without_tag='修理')])
        second=result([dict(url=shared,title='乐器工坊',content_without_tag='修理的步骤'),
                       dict(url=new,title='手工制作')])
        with patch.dict(channels.PAUSED,{},clear=True),patch.object(web,'fetch',side_effect=[first,second]) as post:
            rows=channels.press(['制琴师 访谈','制琴师','应忽略'],lambda:False)
            self.assertEqual([(c.args[0],c.kwargs['search_term']) for c in post.call_args_list],
                             [(web.CHINANEWS_SEARCH,'制琴师 访谈'),(web.CHINANEWS_SEARCH,'制琴师')])
            self.assertEqual([row['url'] for row in rows],[shared,new])
            self.assertEqual(rows[0]['snippet'],'修理的步骤')
            self.assertTrue(all(row['evidence']=='snippet' for row in rows))

    def test_gateway_rows_are_filtered_before_fallback_for_quick_and_deep_modes(self):
        query='estuary site:coast.example -site:private.coast.example'
        permitted='https://journal.coast.example/field'
        good={'title':'estuary','url':permitted}
        invalid=[dict(url='https://elsewhere.example/article'),
                 dict(url='https://mirror.private.coast.example/profile'),
                 dict(url='https://user@coast.example/profile'),None]
        for mode in ('quick','deep'):
            with self.subTest(mode=mode),patch.object(web,'gateway_search') as gateway,\
                 patch.object(channels,'search',return_value=[*invalid,good]) as fallback:
                gateway.return_value={'results':[dict(good,url=permitted+'?utm_source=x#cover'),good,*invalid]}
                self.assertEqual(web.search_channels(query,8,mode)['results'],[good])
                fallback.assert_not_called()
                gateway.return_value={'results':invalid}
                self.assertEqual(web.search_channels(query,8,mode)['results'],[good])
                fallback.assert_called_once()
                self.assertFalse(fallback.call_args.kwargs['include_anonymous'])
                gateway.return_value={'results':[dict(url='file:///offline/notes')]}
                self.assertEqual(web.search_channels('local-docs: title',8,mode),gateway.return_value)

    def test_excluded_hosts_never_count_as_coverage_or_hide_a_working_gateway(self):
        allowed=dict(title='dune sand storm',url='https://park.example/journal')
        others=[dict(title='dune sand storm',url=f'https://paper{i}.blocked.example/notes') for i in range(3)]
        with patch.object(web,'gateway_search',return_value={'results':[allowed,*others]}),\
             patch.object(channels,'search',side_effect=web.SearchUnavailable()) as fallback:
            result=web.search_channels('dune sand storm -site:blocked.example',4,'deep')
            self.assertEqual(result['results'],[allowed])
            fallback.assert_called_once()

    def test_chinese_press_obeys_inline_and_explicit_sites_without_a_gateway(self):
        host='www.chinanews.com.cn'
        valid={'url':'https://'+host+'/cul/2023/06-11/128.shtml','title':'陶瓷传承'}
        wrong={'url':'https://elsewhere.example/report','title':'陶瓷传承'}
        with patch('knowledge.neural.gateway_path',return_value=None),\
             patch.object(web,'gateway_search',return_value={}),patch.object(web,'portable',return_value=[]),\
             patch.object(channels,'press',return_value=[valid,wrong]) as press:
            for q,sites in [('陶瓷 传承 site:'+host,None),('陶瓷 传承',[host])]:
                hits=web.discover(q,sites=sites)
                self.assertEqual([item['url'] for item in hits],[valid['url']])
                self.assertEqual(press.call_args.args[0],['陶瓷 传承'])
            self.assertEqual(press.call_count,2)
            self.assertFalse(web.discover('陶瓷 传承 -site:'+host,sites=['chinanews.com.cn']))
            self.assertEqual(press.call_count,2)

    def test_offline_error_differs_from_a_successful_empty_response(self):
        q='estuary trade'
        with patch.dict(channels.PAUSED,{},clear=True),patch('knowledge.neural.gateway_path',return_value=None),\
             patch.object(web,'gateway_search',return_value={}),patch.object(web,'portable',side_effect=OSError()),\
             patch.object(web,'fetch',side_effect=OSError()):
            for mode in ('quick','deep'):
                with self.assertRaisesRegex(web.SearchUnavailable,'公开搜索暂不可用'):
                    web.search_channels(q,6,mode)
            with self.assertRaises(web.SearchUnavailable):web.research(q,questions=['harbor'])
            with self.assertRaises(web.SearchUnavailable):web.discover('陶瓷 传承 site:www.chinanews.com.cn')
            with patch.object(channels,'records',return_value=[]) as index:
                self.assertEqual(web.research(q)[0]['items'],[])
                example=dict(url='https://museum.example/record',title=q)
                index.return_value=[example]
                self.assertEqual(web.lookup(q,4),[example])

    def test_disabled_or_inapplicable_channels_do_not_count_as_success(self):
        with patch.dict(channels.PAUSED,{'anysearch':float('inf')},clear=True),\
             patch('knowledge.neural.gateway_path',return_value=None),\
             patch.object(web,'gateway_search',return_value={}),patch.object(web,'portable',side_effect=OSError()),\
             patch.object(web,'fetch',side_effect=AssertionError('no request outside the selected domains')):
            for q in ('python site:docs.python.org','novel site:publisher.example',
                      'harbor -site:wikipedia.org','novel -site:wikipedia.org -site:wikisource.org -site:gutenberg.org'):
                with self.subTest(query=q),self.assertRaises(web.SearchUnavailable):web.discover(q)

    def test_institution_results_must_not_hide_common_subject(self):
        q='研究所 海洋测绘员 航线'
        brief=['海洋测绘 渔船 声呐','另一家研究所 海洋测绘员 培训']
        unrelated=[dict(title='船舶研究所 航线 机构地址',url='https://inst%d.example/'%i) for i in range(4)]
        useful=dict(title='海洋测绘员现场记录',url='https://harbor.example/sonar')
        self.assertFalse(channels.needs_more(q,unrelated,4))
        with patch.object(web,'lookup',return_value=unrelated),patch.object(channels,'press',return_value=[]),\
             patch.object(channels,'heading_search',return_value=[useful]) as headings:
            hits=web.discover(q,questions=brief,limit=8)
            self.assertEqual(headings.call_args.args[0][0],'海洋测绘')
            self.assertTrue(any(r['url']==useful['url'] for r in hits))
        self.assertFalse(channels._recurring_terms(['竹刻师 单问']))
        self.assertFalse(channels._recurring_terms(['水族馆 鱼','茶馆 戏台','水族馆员 技艺','湿地','海洋']))

    def test_repeated_subject_respects_site_scope_and_exclusions(self):
        with patch.object(web,'lookup',return_value=[]),patch.object(channels,'press',return_value=[]),\
             patch.object(channels,'heading_search',side_effect=AssertionError('unscoped search')):
            for rule in ('site:harbor.example','-site:inst.example'):
                self.assertEqual(web.discover('海洋测绘员 '+rule,questions=['海洋测绘员 航线']),[])

    def test_restricted_subquestion_cannot_seed_a_broader_heading_lookup(self):
        def search(q,*args):
            if q.startswith('陶瓷'):return [dict(title='陶瓷器',url='https://zh.wikipedia.org/wiki/陶瓷器')]
            return []
        with patch.object(web,'lookup',side_effect=search),patch.object(channels,'press',return_value=[]) as press,\
             patch.object(channels,'heading_search',side_effect=AssertionError('no broader search')):
            results=web.discover('民俗 技艺',questions=['陶瓷 site:zh.wikipedia.org'])
        self.assertEqual(len(results),1)
        self.assertEqual(press.call_args.args[0],['民俗 技艺'])

    def test_public_form_accepts_only_search_terms_and_reads_static_article_links(self):
        term='景德镇 陶瓷'
        valid='http://www.chinanews.com.cn/cul/2026/06-08/10468.shtml'
        docs=[{'url':valid,'title':['<em>陶瓷</em>工艺'],'content_without_tag':'博物馆'},
              {'url':'https://news.example/cul/2026/06-08/10468.shtml','title':'other'},
              {'url':valid+'?next=other.example','title':'query'},
              {'url':'https://www.chinanews.com.cn/redirect','title':'form'}]
        data=('<script>var docArr = '+json.dumps(docs)+'; irrelevant();</script>').encode()
        with patch.object(web.http.client,'HTTPSConnection') as https:
            https.return_value.getresponse.side_effect=[response(200,data),response(307,location='https://elsewhere.example/')]
            body=web.fetch(web.CHINANEWS_SEARCH,search_term=term)
            call=https.return_value.request.call_args
            self.assertEqual(call.args,('POST','/search/news'))
            self.assertEqual(parse_qs(call.kwargs['body'].decode()),{'q':[term]})
            self.assertRaisesRegex(ValueError,'307',web.fetch,web.CHINANEWS_SEARCH,search_term=term)
            self.assertEqual(https.call_count,2)
        self.assertEqual(channels.press_records(body),[dict(url=valid.replace('http:','https:'),title='陶瓷工艺',
                         snippet='博物馆',source='chinanews',evidence='snippet')])

    def test_short_terms_retain_the_shared_subject_without_forwarding_web_text(self):
        queries=['传统陶瓷 作坊 陶土 工艺 匠人口述','手工陶瓷 作坊 陶土','陶瓷 匠人 口述']
        topics=evidence.aspects(queries[0],queries[1:])
        self.assertEqual(evidence.shared_subject(topics),{'陶瓷'})
        self.assertFalse(channels.press_terms(queries,['example.com'],[]))
        self.assertFalse(channels.press_terms(queries,[],['chinanews.com.cn']))
        searches=channels.press_terms(queries,[],[])
        self.assertIn('手工陶瓷 作坊 陶土',searches)
        self.assertLessEqual(len(searches),2)
        results=[dict(url=url,snippet='无关词语',title='网页标题') for url in (
            'https://zh.wikipedia.org/wiki/陶瓷器','https://other.example/wiki/陶瓷砖',
            'https://zh.wikipedia.org/wiki/陶瓷与陌生标题','https://zh.wikipedia.org/wiki/陶瓷?query=words')]
        self.assertEqual(channels.heading_terms(queries,topics,results),['陶瓷器'])
        with patch.object(web,'portable',return_value=[dict(url=f'https://publisher{i}.example/clay',title='陶瓷器')
                                                      for i in range(3)]) as native:
            channels.heading_search(['陶瓷器','陶瓷厂'],lambda:False)
            native.assert_called_once_with('陶瓷器',8)
        heading=dict(url='https://zh.wikipedia.org/wiki/陶瓷器',title='陶瓷器',snippet='传统陶瓷的制作')
        with patch.object(channels,'records',return_value=[heading]):
            records=channels.focused_records('中国传统陶瓷 作坊 抄录',lambda:False)
            self.assertEqual(records[0]['url'],heading['url'])

    def test_anonymous_transport_sends_only_an_explicit_public_term(self):
        data={'code':0,'data':{'results':[{'url':'https://harbor.example/article',
              'title':'<b>Harbor</b>', 'snippet':'weekly', 'content':'unverified text'},None]}}
        with patch.dict(channels.PAUSED,{},clear=True),\
             patch.object(web.http.client,'HTTPSConnection') as connect:
            conn=connect.return_value
            conn.getresponse.return_value=response(200,json.dumps(data).encode())
            result=channels.anonymous('harbor beacon',lambda:False)
            self.assertEqual(result,[{'url':'https://harbor.example/article','title':'Harbor',
                                      'snippet':'weekly','source':'anysearch','evidence':'snippet'}])
            self.assertEqual(connect.call_args.args[0],urlsplit(web.ANONYMOUS_SEARCH).hostname)
            self.assertEqual(conn.request.call_args.args,('POST',urlsplit(web.ANONYMOUS_SEARCH).path))
            payload=conn.request.call_args.kwargs
            self.assertEqual(json.loads(payload['body']),{'query':'harbor beacon','max_results':10})
            self.assertFalse({'authorization','cookie'} & {k.lower() for k in payload['headers']})
            conn.getresponse.return_value=response(302,location='https://unrelated.example/post')
            self.assertRaisesRegex(ValueError,'HTTP 302',web.fetch,web.ANONYMOUS_SEARCH,search_term='harbor')
            for url,term in ((web.ANONYMOUS_SEARCH,'token=secret'),(web.ANONYMOUS_SEARCH,'local-docs: garage'),
                             ('https://elsewhere.example/','harbor'),(web.ANONYMOUS_SEARCH,'vault.intranet')):
                self.assertRaises(ValueError,web.fetch,url,search_term=term)
            self.assertEqual(connect.call_count,2)

    def test_anonymous_cooldown_and_stale_https_permalink(self):
        with patch.dict(channels.PAUSED,{},clear=True),\
             patch.object(web.http.client,'HTTPConnection',side_effect=AssertionError('no http')),\
             patch.object(web.http.client,'HTTPSConnection') as connect:
            conn=connect.return_value
            conn.getresponse.side_effect=[response(429,**{'Retry-After':'600'}),response(301,location='http://press.example/new'),
                                          response(200,b'body'),response(302,location='http://other.example/new')]
            for _ in range(2):self.assertFalse(channels.anonymous('harbor',lambda:False))
            self.assertEqual(connect.call_count,1)
            self.assertGreater(channels.PAUSED['anysearch']-channels.time.monotonic(),590)
            original='https://press.example/old'
            self.assertEqual(web.fetch(original).url,'https://press.example/new')
            self.assertRaisesRegex(ValueError,'降级',web.fetch,original)
            self.assertEqual(connect.call_count,4)

    def test_gateway_only_wiki_retrieves_other_sites_without_repeating_provider(self):
        q='dune sand storm'
        wiki=[dict(title=q,url='https://'+lang+'.wikipedia.org/wiki/Dune') for lang in ('zh','en','de')]
        topic=dict(title='Sand storm field notes',url='https://shelter.example/dunes')
        with patch.object(web,'gateway_search',return_value={'results':wiki}),\
             patch.object(channels,'search',return_value=[topic]) as addon:
            result=web.lookup(q,6,deep=False)
            self.assertIn(topic['url'],[r['url'] for r in result])
            self.assertFalse(addon.call_args.kwargs['include_anonymous'])
            addon.reset_mock()
            web.lookup('local-docs: diary',6)
            web.search_channels(q,6,'quick')
            addon.assert_not_called()
        with patch.object(web,'gateway_search',return_value={}),\
             patch('knowledge.neural.gateway_path',return_value=None),\
             patch.object(channels,'search',return_value=[topic]) as addon:
            self.assertEqual(web.lookup(q,4),[topic])
            self.assertTrue(addon.call_args.kwargs['include_anonymous'])

    def test_multilingual_grouping_and_distinct_sites(self):
        for host in ('www.zh-cn.example.com.cn','en.example.com.cn','m.example.com.cn'):
            self.assertEqual(evidence.site('https://'+host+'/guide'),'example.com.cn')
        self.assertNotEqual(evidence.site('https://green.co.uk'),evidence.site('https://blue.co.uk'))
        self.assertEqual(evidence.site('https://de.m.wikipedia.org/title'),'wikipedia.org')
        self.assertEqual(evidence.site('https://research.journal.ac.uk/paper'),
                         evidence.site('https://press.journal.ac.uk/news'))
        self.assertEqual(evidence.site('https://city.news.example.org/a'),'example.org')
        q='湖边 石桥'
        def find(query,limit,deep,cancel,anonymous):
            if query==q:
                return [dict(title=q,url=f'https://{lang}.example.org/page') for lang in ('en','zh','de')]
            return [dict(title='stone bridges',url='https://museum.example/bridges'),
                    dict(title='stone bridges',url='https://skip.example/unwanted')]
        with patch.object(web,'lookup',side_effect=find),patch.object(channels,'press',return_value=[]):
            found=web.discover(q,questions=['stone bridges -site:skip.example'],limit=2)
        self.assertEqual({evidence.site(r['url']) for r in found},{'museum.example','example.org'})

    def test_requested_sources_include_later_sites_and_never_escape_scope(self):
        sites=[f'news{i}.example' for i in range(8)]
        def find(q,limit,deep,cancel,anonymous):
            domain=q.split('site:')[-1]
            return [dict(url=f'https://{domain}/post',title='harbor'),dict(url='https://other.example/post')]
        with patch.object(web,'lookup',side_effect=find):
            found=web.discover('harbor',sites=sites)
            self.assertEqual({urlsplit(r['url']).hostname for r in found},set(sites))
            self.assertRaises(ValueError,web.discover,'harbor',questions=['site:outside.example'],sites=sites)

    def test_dictionary_is_a_lead_for_a_topic_but_surfaces_for_a_language_question(self):
        q='cranes migratory paths at night'
        reading=dict(title='Cranes and migratory paths',url='https://park.example/route',snippet='Night flights')
        dictionaries=[dict(title='crane 是什么意思_翻译_例句',url=f'https://words{i}.example/crane',
                           snippet='Cranes migratory paths at night') for i in range(9)]
        self.assertTrue(channels.needs_more(q,dictionaries,5))
        self.assertEqual(channels.ranked(q,[dictionaries,[reading]],2)[0],reading)
        self.assertFalse(evidence.word_lookup(dictionaries[0]['title'],evidence.aspects('crane 英文 释义',[])))

    def test_compounds_do_not_join_terms_across_distinct_questions(self):
        joined=evidence.joined_terms(evidence.aspects('night watch', ['light house']))
        self.assertTrue({'night','watch','light','house'}<=evidence.words_in('Nightwatch lighthouses',joined))
        self.assertNotIn('night',evidence.words_in('nightlight',joined))


class Research(unittest.TestCase):
    def test_subquestion_domains_apply_to_every_redirect_but_not_siblings(self):
        first='https://coast.example/report'
        second='https://museum.example/report'
        third='https://private.example/public'
        def search(q,*args):
            if q.startswith('north'):return [dict(url=first)]
            if q.startswith('east'):return [dict(url=second)]
            if q.startswith('south'):return [dict(url=third)]
            return []
        crawl=Mock()
        def fetch(url,**kw):
            kw['check'](url)
            if url in (first,second):
                kw['check']('https://edge.private.example/redirect')
                self.fail('the out-of-scope redirect must be stopped before fetching')
            return page(url,'River trade','The river trade resumed when ice cleared the waterway after several cold nights.')
        questions=['north site:coast.example','east -site:private.example','south site:private.example']
        with patch.object(web,'lookup',side_effect=search),patch.object(web,'fetch',side_effect=fetch):
            report,opened=web.research('river trade',questions=questions,crawl=crawl)
        self.assertEqual({p.url for p,_ in opened},{third})
        self.assertEqual({r['url'] for r in report['unavailable']},{first,second})
        self.assertEqual({c.args[0] for c in crawl.check.call_args_list},{first,second,third})

    def test_subquestion_scope_follows_outgoing_citations_and_their_redirects(self):
        first='https://coast.example/field'
        second='https://museum.example/index'
        linked='https://estuary.example/field'
        external='https://outside.example/notes'
        valid='https://journal.example/entry'
        denied='https://blocked.example/skip'
        def link(url):return f'<a href="{url}">River trade survey</a>'
        def search(q,*args):
            if q.startswith('north'):return [dict(url=first)]
            if q.startswith('east'):return [dict(url=second)]
            return []
        body='River trade in autumn resumes below the sluice when small barges can navigate again. '
        pages={first:page(first,'First',body+'North bank.',link(linked)+link(external)),
               second:page(second,'Second',body+'East bank.',link(valid)+link(denied)),
               valid:page(valid,'Survey',body+'Third report.')}
        crawl=Mock()
        def fetch(url,**kw):
            self.assertNotIn(url,(external,denied))
            kw['check'](url)
            if url==linked:
                kw['check'](external)
                self.fail('an in-scope citation must not redirect outside its parent scope')
            return pages[url]
        with patch.object(web,'lookup',side_effect=search),patch.object(web,'fetch',side_effect=fetch):
            report,opened=web.research('river trade',questions=['north site:coast.example site:estuary.example','east -site:blocked.example'],
                                       crawl=crawl,include_candidates=True)
        self.assertEqual({p.url for p,_ in opened},{first,second,valid})
        self.assertEqual([r['url'] for r in report['unavailable']],[linked])
        self.assertEqual(next(r['via'] for r in report['items'] if r['url']==valid),second)
        self.assertNotIn(external,json.dumps(report))
        self.assertNotIn(denied,json.dumps(report))

    def test_repeated_url_cannot_switch_scopes_mid_chain(self):
        root='https://publisher.example/start'
        red='https://red.example/article'
        blue='https://blue.example/end'
        def search(q,*args):return [dict(url=root)] if '-site:' in q else []
        def fetch(url,**kw):
            for hop in (url,red,blue):kw['check'](hop)
            self.fail('neither query allowed the whole chain')
        crawl=Mock()
        with patch.object(web,'lookup',side_effect=search),patch.object(web,'fetch',side_effect=fetch):
            report,opened=web.research('river',questions=['east -site:red.example','west -site:blue.example'],crawl=crawl)
        self.assertEqual(opened,[])
        self.assertEqual([r['url'] for r in report['unavailable']],[root])
        self.assertEqual([c.args[0] for c in crawl.check.call_args_list],[root,red])

    def test_numeric_public_pdf_uses_an_unambiguous_original_heading(self):
        p=web.Page('https://papers.example/1700203000000.pdf',b'%PDF-test','pdf','','','')
        with patch('knowledge.documents.pdf',return_value=[('', '23\n·纪实·\n传统陶瓷制作技艺初探\n佚名\n摘要：作坊调研。',1)]):
            self.assertEqual(web.page_document(p).title,'传统陶瓷制作技艺初探')

    def test_legacy_article_region_wins_over_content_sidebar_and_title_is_one_line(self):
        for region in ('contentMain','articleContent'):
            html=('<title>候鸟迁徙，让我们一路守护 \n_光明网</title>'
                  f'<div id="{region}">南迁的途中经过了河流和山脉，沿途记录迁徙数量。'
                  '今年我们看到更多雁群平安抵达。</div>'
                  '<div class="content_hd">'+'别的栏目 '*50+'</div>')
            doc=web.page_document(web.Page('https://paper.example/news',html.encode(),'html','utf-8','',''))
            self.assertEqual(doc.title,'候鸟迁徙，让我们一路守护 _光明网')
            self.assertIn('南迁的途中',doc.segments[0].body)
            self.assertNotIn('别的栏目',doc.segments[0].body)

    def test_remote_html_damage_does_not_modify_snapshot_or_accept_binary_and_login_pages(self):
        url='https://publisher.example/legacy'
        def damaged(label,codec,title='匠人口述',defects=1):
            start=f'<html><meta charset="{label}"><title>{title}</title><main><p>'
            payload=(start+'山上送来一车陶土。'*80).encode(codec)+b'\x81 '*defects
            return web.Page(url,payload+b'</p></main></html>','html','utf-8','','')
        for label,codec in [('gb2312','gb18030'),('utf-8','utf-8')]:
            original=damaged(label,codec)
            raw=original.data
            doc=web.page_document(original)
            self.assertIs(original.data,raw)
            self.assertIn('一车陶土',doc.segments[0].body)
            self.assertIn('\ufffd',doc.segments[0].body)
        self.assertRaisesRegex(ValueError,'登录',web.page_document,damaged('utf-8','utf-8','登录后阅读'))
        self.assertRaises(ValueError,web.page_document,damaged('utf-8','utf-8',defects=80))
        binary=damaged('utf-8','utf-8')
        binary.data+=b'\0'
        self.assertRaises(ValueError,web.page_document,binary)
        plain=damaged('utf-8','utf-8')
        plain.kind='txt'
        self.assertRaises(ValueError,web.page_document,plain)

    def test_six_subquestions_and_twelve_readings(self):
        topics=[f'field station {i}' for i in range(6)]
        def find(q,limit,deep,cancel,anonymous):
            self.assertLessEqual(limit,12)
            return [dict(title=q,url=f'https://site{i}.example/log') for i in range(limit)]
        def read(url,**kwargs):
            return page(url,'Survey',f'Field station 5 reported that the winter geese finally left. '
                        f'The record was independently logged by {urlsplit(url).hostname}.')
        with patch.object(web,'lookup',side_effect=find) as search,patch.object(web,'fetch',side_effect=read):
            report,opened=web.research('winter geese',questions=topics,limit=12)
            self.assertEqual(search.call_count,7)
            self.assertEqual(sum(c.args[4] for c in search.call_args_list),2)
            self.assertEqual(len(opened),12)
            self.assertEqual(len(report['items']),12)
            self.assertRaises(ValueError,web.research,'geese',limit=13)
            self.assertRaises(ValueError,web.research,'geese',questions=topics+['one more'])
            self.assertRaises(ValueError,web.discover,'geese',questions=topics+['one more'])

    def test_original_urls_preview_each_page_and_keep_snapshots_without_scoring(self):
        data={f'https://river.example/{i}':page(f'https://river.example/{i}',f'Notes {i}',
                   f'At mile {i} we set a marker on the high bank. By evening the water had dropped by two feet.')
              for i in range(12)}
        encoder=Mock(name='no-scoring')
        with patch.object(web,'discover',side_effect=AssertionError('no search')),\
             patch.object(web,'fetch',side_effect=lambda url,**kw:data[url]),\
             patch.object(web,'related',side_effect=AssertionError('no follow-up')):
            report,docs=web.research('原文',urls=list(data),encoder=encoder,include_candidates=True)
        self.assertEqual([p for p,_ in docs],list(data.values()))
        self.assertEqual(len(report['items']),12)
        for i,item in enumerate(report['items']):
            self.assertEqual(item['type'],'preview')
            self.assertIn(f'mile {i}',item['excerpt'])
            self.assertNotIn('lexical',item)
            self.assertNotIn('relevance',item)
        encoder.rerank.assert_not_called()

    def test_repeated_document_is_not_an_independent_source(self):
        a,b,c=('https://'+host+'.example/report' for host in ('bridge','mirror','harbor'))
        body='After midnight our boat crossed the harbor. At three, a gale stripped all the painted signs from the dock. '
        copies={a:page(a,'First account',body*4), b:page(b,'New title',body.replace(' ','  ')*4),
                c:page(c,'Another account',body.replace('three','four')*4)}
        with patch.object(web,'fetch',side_effect=lambda url,**kw:copies[url]):
            report,rows=web.research('boat harbor',urls=[a,b,c],include_candidates=True)
        self.assertEqual([p.url for p,_ in rows],[a,c])
        self.assertEqual(report['duplicates'],[{'url':b,'duplicateOf':a}])
        self.assertFalse(report['alternatives'])

    def test_related_only_follows_public_topical_sources_once_and_validates_redirects(self):
        start,article,canonical='https://index.example/story','https://journal.example/route','https://journal.example/field'
        body='In autumn the volunteers started counting geese at dawn and recorded the observations in notebooks. '
        links=''.join(f'<a href="{u}">Autumn geese counts</a>' for u in
                       (article,'https://denied.example/route','https://store.example/share?text=idea',
                        'https://office.local/news','https://index.example/more'))
        docs={start:page(start,'Seasonal notes',body,links),
              article:page(canonical,'Geese counts',body+'An independent survey confirmed a second flight in late July.',
                           '<a href="https://next.example/report">Autumn geese counts</a>')}
        with patch.object(web,'discover',return_value=[dict(url=start,title='autumn')]),\
             patch.object(web,'fetch',side_effect=lambda url,**kw:docs[url]) as fetch:
            report,opened=web.research('雁群 秋天 -site:denied.example',questions=['autumn geese counts'],
                                       include_candidates=True,limit=4)
        self.assertEqual([c.args[0] for c in fetch.call_args_list],[start,article])
        self.assertEqual({p.url for p,_ in opened},{start,canonical})
        journal=next(r for r in report['items'] if r['url']==canonical)
        self.assertEqual((journal['requestedUrl'],journal['via']),(article,start))
        self.assertEqual(journal['matchedQuestions'],[1])

    def test_dead_citation_can_be_replaced_by_another_explicit_link_to_the_same_work(self):
        start='https://field.example/overview'
        old='https://history.example/river-trade'
        alt='https://history.example/index/51'
        links=f'<a href="{old}">River trade</a><a href="{alt}">River trade</a>'
        intro='In early spring the river trade resumed, starting with the shallow barges nearest the city. '
        original='Historical field reports discuss river trade, ice formation and the final crossing before winter.'
        for error in (404,403):
            def visit(url,**kwargs):
                if url==old:raise ValueError(f'HTTP {error}')
                if url==start:return page(url,'Waterways',intro,links)
                self.assertEqual(url,alt)
                return page(url,'River trade',original)
            with patch.object(web,'discover',return_value=[dict(url=start,title='notes')]),\
                 patch.object(web,'fetch',side_effect=visit) as fetch:
                report,opened=web.research('river trade',limit=3)
            self.assertEqual(fetch.call_count,3 if error==404 else 2)
            self.assertEqual({p.url for p,_ in opened},{start,alt} if error==404 else {start})
            self.assertEqual(report['unavailable'][0]['url'],old)


if __name__=='__main__':unittest.main()
