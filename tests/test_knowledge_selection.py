"""A model can inspect chapters and correct its choice before anything is saved."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import chapter_review, tools, web
from knowledge.library import Library
from service import Workspace


INDEX = 'https://example.org/book'
ONE = 'https://example.org/harbor'
TWO = 'https://example.org/lighthouse'
BODY = {
    INDEX: '<title>夜航</title><main><ul><li><a href="/harbor">第一回</a>　雾港来信</li>'
           '<li><a href="/lighthouse">第二回</a>　灯塔交接</li></ul></main>',
    ONE: '<title>第一回</title><p>'+'天已向晚，信使走过堤岸。'*15+'</p>',
    TWO: '<title>第二回</title><p>'+'灯塔旁，信使终于把钥匙交给了船长。'*12+'</p>',
}


def page(url, **kwargs):
    return web.Page(url, BODY[url].encode(), 'html','utf-8','','')


class ChoosingChapters(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name).resolve()
        self.workspace=Workspace(str(root))
        self.addCleanup(self.workspace.close)
        env=patch.dict(os.environ,NATSUM_RETRIEVAL_SOCKET=str(root/'missing'))
        env.start()
        self.addCleanup(env.stop)
        self.library=Library(root)
        self.addCleanup(self.library.close)
        owner=SimpleNamespace(knowledge=self.library,data_root=root,workspace=self.workspace)
        self.active=SimpleNamespace(native_owner=owner,remote_client=False,cancelled=Event(),
                                    runtime_context={'sessionId':'test','permission':'workspace-write'})
        tools.prepare(self.active,'帮我新建「远航」知识库，查清钥匙交给船长在哪一回，只收这一回。')
        hook=patch.object(web,'fetch',side_effect=page)
        self.fetch=hook.start()
        self.addCleanup(hook.stop)
        discover=patch.object(web,'discover',side_effect=AssertionError('unexpected public search'))
        discover.start()
        self.addCleanup(discover.stop)

    def read(self, **kwargs):
        return tools.call(self.active,'web_research',dict(query='灯塔 船长 钥匙',urls=[INDEX],**kwargs),lambda:self.active)

    def save(self, **kwargs):
        args={'create':True,'book':'远航','urls':[INDEX],**kwargs}
        return tools.call(self.active,'knowledge_collect',args,lambda:self.active)

    def saved(self):
        self.assertIsNone(self.library.store.selection(self.workspace.root,'test'))
        return self.library.store.list(self.active.knowledge_created)['sources']

    def empty(self):
        self.assertFalse(self.library.store.list()['books'])
        self.assertIsNone(self.library.store.selection(self.workspace.root,'test'))

    def test_outline_pairs_titles_outside_links_with_original_chapter_number(self):
        result=self.read()
        self.assertFalse(result['items'])
        self.assertEqual(result['directories'][0]['outline'],'1 第一回 雾港来信\n2 第二回 灯塔交接')
        self.assertEqual(self.read(outlineStart=2)['directories'][0]['outline'],'2 第二回 灯塔交接')
        self.empty()

    def test_wrong_guess_is_a_preview_then_model_chooses_different_chapter(self):
        wrong=self.save(fromChapter=1,toChapter=1)
        self.assertEqual(wrong['state'],'select_sources')
        self.assertEqual(wrong['saved'],0)
        self.assertEqual(wrong['arguments']['urls'],[ONE])
        self.assertIn('第二回 灯塔交接',wrong['directories'][0]['outline'])
        self.empty()
        choice=self.read(fromChapter=2)
        self.assertEqual(choice['items'][0]['url'],TWO)
        self.assertIn('船长',choice['items'][0]['excerpt'])
        self.empty()
        receipt=self.save(fromChapter=2,toChapter=2)
        self.assertEqual(receipt['state'],'completed')
        self.assertEqual(len(receipt['items']),1)
        self.assertEqual(self.saved()[0]['origin'],TWO)
        repeat=self.save(urls=[TWO])
        self.assertEqual(repeat['job'],receipt['job'])
        with self.assertRaisesRegex(ValueError,'已提交'):self.save(urls=[ONE])
        self.assertEqual([r['origin'] for r in self.saved()],[TWO])

    def test_direct_unread_page_requires_model_choice_without_a_user_prompt(self):
        preview=self.save(urls=[TWO],sites=['example.org'])
        self.assertEqual(preview['saved'],0)
        self.empty()
        with self.assertRaises(ValueError):self.save(urls=['https://elsewhere.org/2'])
        receipt=tools.call(self.active,'knowledge_collect',preview['arguments'],lambda:self.active)
        self.assertEqual(receipt['state'],'completed')
        self.assertEqual(self.saved()[0]['origin'],TWO)

    def test_single_request_does_not_import_a_batch_or_follow_offsite_urls(self):
        for args in ({'fromChapter':1,'toChapter':2},{'urls':[ONE,TWO]},{'urls':[ONE],'sites':['elsewhere.org']}):
            with self.assertRaises(ValueError):self.save(**args)
        self.fetch.assert_not_called()
        self.empty()

    def test_explicit_range_still_imports_both(self):
        tools.prepare(self.active,'帮我建立「远航」知识库，收集第一回到第二回。')
        result=self.save(fromChapter=1,toChapter=2)
        self.assertEqual([i['id'] for i in result['items']],[r['id'] for r in self.saved()])
        self.assertEqual([i['origin'] for i in self.saved()],[ONE,TWO])

    def test_preview_never_searches_and_respects_bounds(self):
        for args in ({'fromChapter':0},{'fromChapter':1,'toChapter':4},{'toChapter':1},
                     {'fromChapter':2,'outlineStart':1},{'outlineStart':-1},{'fromChapter':True}):
            with self.assertRaises(ValueError):self.read(**args)
        self.fetch.assert_not_called()
        with self.assertRaises(ValueError):self.read(fromChapter=3)
        self.assertEqual(self.fetch.call_count,1)
        self.empty()

    def test_compact_outline_is_paged_and_bounded(self):
        url='https://example.org/a'
        doc=SimpleNamespace(title='长篇',links=[(f'Chapter {i} the title','/'+str(i)) for i in range(1,301)])
        first=web.directory(doc,url)
        self.assertLessEqual(len(first['outline']),4600)
        next_num=first['nextOutlineStart']
        self.assertTrue(web.directory(doc,url,next_num)['outline'].startswith(f'{next_num} Chapter {next_num} '))

    def test_turn_review_state_is_not_reused(self):
        self.read(fromChapter=1)
        tools.prepare(self.active,'新建「远航」知识库，只收这回。')
        again=self.save(urls=[ONE])
        self.assertEqual(again['saved'],0)
        self.empty()
        self.assertTrue(chapter_review.ONE.search('Please collect only that chapter.'))
        self.assertFalse(chapter_review.ONE.search('请只收第一回至第二回'))
        self.assertFalse(chapter_review.ONE.search('请只回答问题'))
        self.assertFalse(chapter_review.ONE.search('只收这一回和第七回'))
        self.assertFalse(chapter_review.ONE.search('只收章节目录'))
        self.assertFalse(chapter_review.ONE.search('Only save chapters 2 and 3.'))
        self.assertTrue(chapter_review.ONE.search('请只把这一回加入库。'))


if __name__=='__main__':
    unittest.main()
