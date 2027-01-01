"""Exercise turn-scoped web selection without any network or model calls."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import chapter_review, relay, research_turn, tools, web
from knowledge.library import Library


ARCHIVE='https://archive.example.org/log'
PAPER='https://newspaper.example.org/news'
AD='https://ads.example.org/article'
OTHER='https://observer.net/field'
BRIEF='请新建山地救援资料库，仅限 site:example.org ，排除 -site:ads.example.org 的转载。'


def page(url,text='搜救队在山坡架设无线电台，天黑后收到应答。'):
    body=('<title>电台日志</title><article><p>'+text*10+'</p></article>').encode()
    return web.Page(url,body,'html','utf-8','','')


def remember(reading,response,requested=None):
    doc=web.page_document(response)
    row={'url':response.url,'title':doc.title,'requestedUrl':requested or response.url}
    reading.remember({'items':[row]},[(response,doc)])
    return row['pick']


class Choices(unittest.TestCase):
    def test_targeted_exclusions_do_not_turn_a_new_library_into_an_append(self):
        for text in ('建立一个写作资料库，题材是候鸟撞楼，不要使用营销号。',
                     '帮我建个写作资料库，范围是候鸟撞楼，不要收集营销页。',
                     '请用不同网站的材料为我搭建知识库，避免使用转载。','新建资料库，别用百科，别用商业广告。',
                     '不要使用旧的知识库，新建知识库，搜索新闻报道。',
                     'Build a local collection on bird migration. Do not use promotional sites.',
                     'Do not use the previous library. Build a new library.'):
            with self.subTest(text=text):
                self.assertTrue(research_turn.new_book_request(text))
                self.assertTrue(research_turn.new_public_book(text))
                self.assertTrue(research_turn.action_request(text))
                self.assertFalse(research_turn.declines_read(text))
        for text in ('不要新建资料库，排除广告','请勿创建知识库','教我如何建立一个资料库',
                     '请分析“帮我建立资料库”这句话','> 新建资料库\n请点评这段话',
                     'Do not create a corpus. Avoid reprints.'):
            self.assertFalse(research_turn.new_public_book(text),text)
        for text in ('只用本机文件建立资料库','新建资料库，不要联网。','新建资料库不要联网。','不要联网新建资料库。',
                     'Create a library. Use local files only.'):
            self.assertTrue(research_turn.new_book_request(text),text)
            self.assertFalse(research_turn.new_public_book(text),text)

    def test_offline_is_an_explicit_research_instruction(self):
        for text in ('新建知识库，本轮不要联网。','不用联网，只查阅资料库。','请不要联网建库。',
                     '不要使用网络或知识库。','建库，不上网。','仅用本机的文件建库。',
                     '不要查阅外网，按知识库写一段。','只用本地资料建库。',
                     'Use the library. Do not search the web.','Create a library offline only.'):
            self.assertTrue(research_turn.declines_network(text),text)
        for text in ('新建知识库，题目是“不联网”，去网上检索。',
                     '知识库，现在如果不能联网，就先用本地文件。','知识库为什么不能联网？',
                     '如果本机资料够用，就不要联网，否则联网补充知识库。',
                     '新建资料库，不是不能联网，去网站查吧。','新建资料库，不要只用本机文件，联网查验。',
                     '新建资料库，不要联网搜索广告页。','建立知识库，避免使用网上广告。',
                     '只用本机模型联网查找资料并建库。','我打算只用本地文件和网上公开资料建立知识库。',
                     '新建资料库，第一部分只用本地文件，第二部分再联网补充。','仅用本地文件，联网补全知识库。',
                     '本次修改按钮，不用联网。','Build a corpus. If you cannot use the web, report it.',
                     'Build a library and only use local files plus online news.'):
            self.assertFalse(research_turn.declines_network(text),text)
        self.assertTrue(research_turn.declines_network('本轮不要联网',bound=True))
        self.assertFalse(research_turn.declines_network('查阅知识库，解释 \x60不要联网\x60 的含义'))

    def test_offline_relay_retains_local_document_search(self):
        brief='只用本机文件创建资料库，不要联网。'
        with patch.object(web,'fetch') as fetch, patch.object(web,'search_channels',return_value={'results':[]}) as search:
            for args in ({'op':'fetch','url':PAPER,'reviewIfCollecting':True},{'op':'search','query':'电台'}):
                with self.assertRaisesRegex(ValueError,'未联网'):
                    relay.request(args,lambda:False,True,brief=brief)
            fetch.assert_not_called()
            search.assert_not_called()
            relay.request({'op':'search','query':'本地文档:电台'},lambda:False,True,brief=brief)
            self.assertEqual(search.call_count,1)

    def test_single_article_applies_to_the_whole_selection_only(self):
        for text in ('只收这一回','仅选一篇','只收一章','Only save one chapter.',
                     '只选一篇，其余都不要。','只选择1篇，另外请附链接。'):
            self.assertTrue(chapter_review.single(text),text)
        for text in ('共三篇原文，只选一篇日记，其余两篇选访谈。',
                     '每个站点只收一篇','不要只选一篇','只选一篇访谈和两篇报道'):
            self.assertFalse(chapter_review.single(text),text)
        request=SimpleNamespace(knowledge_query='知识库叫“只选一篇”，请收集三篇原文。')
        self.assertIsNone(chapter_review.for_turn(request))

    def test_read_opt_out_applies_to_material_not_unrelated_writing_preferences(self):
        for text in ('不要使用知识库','这轮不用之前的资料','不要查阅外网或知识库','Do not use the library',
                     '不要查阅「旧库」知识库','不用本机已勾选的语料库','Do not search the web or the local corpus.'):
            self.assertTrue(research_turn.declines_read(text),text)
        for text in ('参考知识库写小说，不要使用套话','只用资料库，不用联网','不使用外部资料，只从本机素材库取材。',
                     '把这句“不要查阅知识库”存入我选好的资料库。',
                     '不要使用资料库以外的来源。','本次不要停用知识库。',
                     '不要访问网页，查阅知识库「救援档案」。','Do not use the web. Read the library.',
                     'Use my knowledge base but do not use cliches.'):
            self.assertFalse(research_turn.declines_read(text),text)

    def test_sites_are_intersected_not_inferred_from_urls_or_sent_as_private_text(self):
        scope=research_turn.site_scope
        self.assertEqual(scope('只查site:Example.ORG的材料，-site:ADs.example.org', ['archive.example.org']),
                         (['archive.example.org'],{'ads.example.org'}))
        self.assertEqual(scope('website:demo.org https://example.org/path/site:outside.net?q=site:other.net'),([],set()))
        self.assertEqual(scope('限定 SITE:例子.中国'),(['xn--fsqu00a.xn--fiqs8s'],set()))
        with self.assertRaises(ValueError):scope(BRIEF,['observer.net'])
        with self.assertRaises(ValueError):scope('site:internal.example.local')
        brief=BRIEF+' 仅本机处理 /Users/fixture/my-private-notes ，别传草稿。'
        args={'query':'mountain rescue -site:blog.example.org','questions':['山地搜救']}
        with patch.object(web,'research',return_value=({'items':[]},[])) as call:
            research_turn.Searches(lambda:False).research(args,None,brief=brief)
        params=call.call_args.kwargs
        self.assertEqual(params['sites'],['example.org'])
        self.assertEqual(params['query'],'mountain rescue -site:blog.example.org -site:ads.example.org')
        self.assertEqual(set(params['crawl'].excluded),{'blog.example.org','ads.example.org'})
        self.assertEqual(params['questions'],['山地搜救'])
        self.assertEqual(args['query'],'mountain rescue -site:blog.example.org')

    def test_shared_bytes_are_not_enough_and_old_turn_picks_cannot_select_a_new_page(self):
        with patch.object(research_turn.secrets,'randbelow',side_effect=[16,17]):
            first=research_turn.Reading()
            second=research_turn.Reading()
        response=page(ARCHIVE)
        one=remember(first,response)
        self.assertRegex(one,r'^s[0-9]+$')
        self.assertEqual(remember(first,page(ARCHIVE)),one)
        response.kind='txt'
        two=remember(first,response)
        self.assertNotEqual(one,two)
        with self.assertRaises(ValueError):first.selected({'picks':[one]})
        remember(second,page(PAPER))
        with self.assertRaises(ValueError):second.selected({'picks':[one]})


class WebSelection(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        env=patch.dict(os.environ,NATSUM_RETRIEVAL_SOCKET=str(root/'no-socket'))
        env.start()
        self.addCleanup(env.stop)
        self.lib=Library(root)
        self.addCleanup(self.lib.close)
        owner=SimpleNamespace(knowledge=self.lib,data_root=root,workspace=SimpleNamespace(root=root))
        self.active=SimpleNamespace(native_owner=owner,remote_client=False,cancelled=Event(),
                                    runtime_context={'sessionId':'current','permission':'workspace-write'})
        tools.prepare(self.active,BRIEF)
        self.reading=self.active.knowledge_reading
        for operation in ('fetch','discover'):
            network=patch.object(web,operation,side_effect=AssertionError('unexpected network access'))
            network.start()
            self.addCleanup(network.stop)

    def call(self,name,**args):
        return tools.call(self.active,name,args,lambda:self.active)

    def save(self,pick):
        return self.call('knowledge_collect',book='山路',create=True,picks=[pick])

    def test_new_library_never_inherits_a_previous_shelf_from_a_negative_clause(self):
        store=self.lib.store
        old=store.create('账本')['id']
        pair=tools.binding(self.active)
        previous=store.bind(*pair,old)
        tools.prepare(self.active,'建立一个写作资料库，题材是候鸟撞楼，不要使用营销号。')
        self.assertIsNone(self.active.knowledge_scope)
        with self.assertRaisesRegex(ValueError,'请指定 book'):
            self.call('knowledge_collect',urls=[PAPER])
        with self.assertRaisesRegex(ValueError,'另拟'):
            self.call('knowledge_collect',book='账本',create=True,urls=[PAPER])
        self.assertEqual(store.selection(*pair),previous)
        self.assertFalse(store.list(old)['sources'])
        pick=remember(self.active.knowledge_reading,page(PAPER,'候鸟夜间迁徙，志愿者沿着外墙记录鸟撞事件。'))
        self.assertEqual(self.save(pick)['saved'],1)
        self.assertEqual(store.selection(*pair),previous)
        self.assertEqual(self.active.knowledge_scope['name'],'山路')
        self.assertFalse(store.list(old)['sources'])
        web.fetch.assert_not_called()

    def test_offline_hidden_and_stale_calls_blocked_before_preview_or_creation(self):
        store=self.lib.store
        pair=tools.binding(self.active)
        old=store.create('旧库')['id']
        previous=store.bind(*pair,old)
        tools.prepare(self.active,'新建「本机」资料库，不要联网。')
        self.active.onion_enabled=self.active.browser_research=True
        names={item['name'] for item in tools.definitions(self.active)}
        self.assertIn('knowledge_collect',names)
        self.assertFalse(names & {'browser_search','onion_research','web_research'})
        for op,args in (('web_research',dict(query='天气')),('browser_search',dict(url=PAPER)),
                        ('onion_research',dict(query='电台')),('knowledge_collect',dict(book='本机',urls=[PAPER])),
                        ('knowledge_collect',dict(book='本机',query='电台',create=True)),
                        ('knowledge_collect',dict(book='本机',browserUrl=PAPER))):
            with self.subTest(op=op,args=args),self.assertRaisesRegex(ValueError,'未联网'):self.call(op,**args)
        self.assertEqual(store.selection(*pair),previous)
        self.assertEqual(len(store.list()['books']),1)
        web.fetch.assert_not_called()
        web.discover.assert_not_called()

    def test_single_preview_reuses_redirected_bytes_and_retries_the_same_job(self):
        tools.set_query(self.active,'新建救援资料库，只选一篇。')
        original=page(PAPER)
        with patch.object(web,'fetch',side_effect=[original]) as network:
            preview=self.call('knowledge_collect',book='电台',create=True,urls=[ARCHIVE])
            self.assertEqual(preview['state'],'select_sources')
            self.assertEqual(preview['arguments']['urls'],[PAPER])
            self.assertEqual(preview['items'][0]['pick'],preview['arguments']['picks'][0])
            self.assertFalse(self.lib.store.list()['books'])
            with self.assertRaises(ValueError):
                self.call('knowledge_collect',book='电台',urls=[ARCHIVE],sites=['archive.example.org'])
            original.data=page(PAPER,'网页已换成另一个题材。').data
            saved=self.call('knowledge_collect',**preview['arguments'])
            self.assertEqual(saved['saved'],1)
            item=saved['items'][0]
            self.assertEqual(item['origin'],PAPER)
            self.assertIn('架设无线电台',self.lib.store.read(item['cid'])['items'][0]['body'])
            repeat=self.call('knowledge_collect',book='电台',urls=[ARCHIVE])
            self.assertEqual(repeat['job'],saved['job'])
            self.assertTrue(repeat['alreadySubmitted'])
            self.assertEqual(repeat['saved'],0)
            self.assertEqual(network.call_count,1)

    def test_a_changed_single_preview_cannot_save_new_bytes_via_an_old_pick(self):
        tools.set_query(self.active,'建立资料库，只收一篇。')
        with patch.object(web,'fetch',return_value=page(PAPER)):
            pending=self.call('knowledge_collect',book='记录',create=True,urls=[PAPER])
        new=remember(self.active.knowledge_reading,page(PAPER,'现场日志更正了电台呼号与人员名单。'))
        with self.assertRaisesRegex(ValueError,'pick'):
            self.call('knowledge_collect',**pending['arguments'])
        self.assertFalse(self.lib.store.list()['books'])
        saved=self.call('knowledge_collect',book='记录',picks=[new])
        self.assertEqual(saved['saved'],1)
        self.assertIn('更正了电台呼号',self.lib.store.read(saved['items'][0]['cid'])['items'][0]['body'])
        web.fetch.assert_not_called()

    def test_redirect_retires_old_direct_pick_even_when_destination_was_already_open(self):
        initial=remember(self.reading,page(ARCHIVE))
        current=page(PAPER,'另一份日志记录搜救队收到的摩斯信号。')
        right=remember(self.reading,current)
        self.assertEqual(remember(self.reading,current,ARCHIVE),right)
        self.assertNotIn(ARCHIVE,self.reading.pages)
        with self.assertRaisesRegex(ValueError,'pick'):self.save(initial)
        self.assertFalse(self.lib.store.list()['books'])
        result=self.save(right)
        self.assertEqual(result['items'][0]['origin'],PAPER)
        web.fetch.assert_not_called()

    def test_new_charset_replaces_snapshot_and_the_new_bytes_are_decoded_as_reviewed(self):
        text='春山'*60
        data=('<title>Notes</title><article><p>'+text+'</p></article>').encode('gbk')
        response=web.Page(ARCHIVE,data,'html','iso-8859-1','','')
        original=remember(self.reading,response)
        response.encoding='gb18030'
        corrected=remember(self.reading,response)
        self.assertNotEqual(original,corrected)
        with self.assertRaisesRegex(ValueError,'pick'):self.save(original)
        response.encoding='iso-8859-1'
        item=self.save(corrected)['items'][0]
        self.assertEqual(self.lib.store.read(item['cid'])['items'][0]['body'],text)
        web.fetch.assert_not_called()

    def test_direct_urls_picks_and_redirects_respect_original_site_operators(self):
        for url in (OTHER,AD):
            with self.subTest(url=url):
                denied=remember(self.reading,page(url),ARCHIVE)
                with self.assertRaises(ValueError):self.call('web_research',query='救援',urls=[url])
                with self.assertRaises(ValueError):self.save(denied)
                with self.assertRaises(ValueError):self.call('knowledge_collect',book='山路',urls=[ARCHIVE])
        with self.assertRaises(ValueError):
            self.call('web_research',query='救援 site:observer.net')
        with self.assertRaises(ValueError):
            self.call('knowledge_collect',book='山路',sites=['observer.net'],urls=[OTHER])
        self.assertFalse(self.lib.store.list()['books'])
        web.fetch.assert_not_called()
        web.discover.assert_not_called()

    def test_retry_and_incremental_batches_keep_user_scope_and_query_filters_separate(self):
        with patch.object(web,'research',return_value=({'items':[]},[])) as discovery:
            retry=self.call('knowledge_collect',book='唯一',query='救援 -site:newspaper.example.org')
        self.assertEqual(retry['state'],'select_sources')
        self.assertEqual(discovery.call_args.kwargs['sites'],['example.org'])
        self.assertIn('-site:ads.example.org',discovery.call_args.kwargs['query'])
        query_only=remember(self.reading,page(PAPER,'队员准备在车站换班。'))
        with self.assertRaises(ValueError):
            self.call('knowledge_collect',picks=[query_only])
        chosen=remember(self.reading,page(ARCHIVE))
        self.assertEqual(self.call('knowledge_collect',picks=[chosen])['saved'],1)
        blocked=remember(self.reading,page(AD))
        with self.assertRaises(ValueError):self.call('knowledge_collect',book='唯一',picks=[blocked])
        self.assertEqual(self.call('knowledge_collect',book='唯一',picks=[query_only])['saved'],1)
        web.fetch.assert_not_called()


if __name__=='__main__':
    unittest.main()
