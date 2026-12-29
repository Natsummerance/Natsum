"""Local web intake tests. No real account, network request or inference."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import web
from knowledge.documents import parse
from knowledge.identity import equivalent, fingerprint
from knowledge.library import Library
from knowledge.store import Store

A = 'https://archive.example.org/papermaking'
B = 'https://magazine.example.net/news/edition'
C = 'https://museum.example.com/article/print'
TEXT = ('学徒把煮好的楮皮捞入石臼，用木杵捣成细茸。纸槽里的水温是 12.5 度。'
        '师傅扶着竹帘的一角，缓慢提起，水流从帘缝滑落，纤维交织成潮湿的纸页。'
        '每叠满二十张，才送到廊下沥干。')


def article(url, body=TEXT, title='造纸手记', *, markup='article'):
    html=f'<html><title>{title}</title><{markup}>{body}</{markup}></html>'
    return web.Page(url,html.encode(),'html','utf-8','2026-01-01','')


def key(page):
    return fingerprint(web.page_document(page))


class Prose(unittest.TestCase):
    def test_named_sources_without_title_tag_keep_explicit_chapter_labels(self):
        body=f'<main><h1>旧纸新用</h1><p>{TEXT}</p></main>'
        meta='<meta property="og:title" content="手工业档案">'
        hidden='<div hidden><meta name="citation_title" content="隐藏文字"></div>'
        def title(raw, **kwargs):
            return parse(raw.encode(),'3987.htm',url=A,**kwargs).title
        self.assertEqual(title(body),'旧纸新用')
        self.assertEqual(title(hidden+meta+body),'手工业档案')
        self.assertEqual(title('<title>纸坊口述史</title>'+meta+body),'纸坊口述史')
        self.assertEqual(title(meta+body,title='第二章'),'第二章')
        repeated='<title> </title><title>工坊   手记</title><title>工坊 手记</title>'
        self.assertEqual(title(repeated+body),'工坊 手记')

    def test_presentation_and_credits_do_not_mask_reposts(self):
        source=article(A)
        body=TEXT.replace('纸','紙').replace('。','。</p><p>').replace('石臼','石 臼')
        copy=article(B,f'<p>来源：地方文史馆</p><p>{body}</p><p>分享本文</p>','异地转载',markup='main')
        self.assertTrue(equivalent(key(source),key(copy)))
        self.assertIn('紙',web.page_document(copy).segments[0].body)
        english='Most sheets went to the “Old Port” office. A dozen were left for the village school. '
        one=article(A,english*4,'The mill')
        other=article(B,'<div>Source: Town Archive</div>'+(english.replace('“','"').replace('”','"')*4),'Reprint')
        self.assertTrue(equivalent(key(one),key(other)))

    def test_minor_factual_edits_negation_units_and_chapters_stay_distinct(self):
        main=TEXT*18
        original=key(article(A,main))
        for a,b in (('12.5','125'),('12.5','-12.5'),('度','寸'),('水温是','水温不是'),
                    ('学徒','师傅'),('二十','二十一')):
            with self.subTest(change=b):
                self.assertFalse(equivalent(original,key(article(B,main.replace(a,b,1)))))
        self.assertFalse(equivalent(key(article(A,title='第三章')),key(article(B,title='第四章'))))
        self.assertFalse(equivalent(key(article(A,title='春季实录 1928')),key(article(B,title='春季实录 1929'))))
        self.assertFalse(equivalent(key(article(A,'<h2>Chapter IV</h2>'+main)),
                                    key(article(B,'<h2>Chapter V</h2>'+main))))
        self.assertFalse(equivalent(key(article(A,'This is nowhere.'*10)),
                                    key(article(B,'This is now here.'*10))))
        self.assertFalse(equivalent(key(article(A,TEXT+'<p>来源：甲报</p>'+TEXT)),
                                    key(article(B,TEXT+'<p>来源：乙报</p>'+TEXT))))

    def test_only_visible_in_article_anchors_count_as_evidence_links(self):
        menus=''.join(f'<a href="/index/{i}">更多栏目和长菜单项 {i}</a>' for i in range(35))
        html=(f'<nav>{menus}</nav><main>{menus}<article><h1>造纸</h1>'
              f'<p>{TEXT}</p><a href="/tools">木杵</a><aside>{menus}</aside>'
              f'<div class="related-posts">{menus}</div></article>{menus}</main>')
        doc=parse(html.encode(),'paper.html',url=A)
        self.assertGreater(len(doc.links),100)
        self.assertEqual(doc.body_links,[('木杵','https://archive.example.org/tools')])
        self.assertNotIn('菜单项',doc.segments[0].body)
        self.assertFalse(web.is_index(doc))
        index=parse(('<main><div class="entry-content">'+menus+'</div></main>').encode(),'a.htm',url=A)
        self.assertEqual(len(index.body_links),35)
        self.assertTrue(web.is_index(index))
        wiki=parse((f'<main><p>{TEXT}</p><ol class="references">{menus}</ol></main>').encode(),
                   'a.htm',url='https://zh.wikipedia.org/wiki/Paper')
        self.assertEqual(wiki.body_links,[])
        self.assertEqual(len(wiki.links),35)


class WebCollection(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        env=patch.dict(os.environ,NATSUM_RETRIEVAL_SOCKET=str(self.root/'no-socket'))
        env.start()
        self.addCleanup(env.stop)
        network=patch.object(web,'fetch',side_effect=AssertionError('No live network access'))
        self.fetch=network.start()
        self.addCleanup(network.stop)
        self.lib=Library(self.root)
        self.addCleanup(self.lib.close)
        self.store=self.lib.store
        self.book=self.store.create('民间技艺')['id']

    def save(self, page, *, book=None, replace=None):
        return self.store.ingest(book or self.book,page.data,'paper.html',origin=page.url,
                                 document=web.page_document(page),replace=replace)

    def submit(self, urls, pages, **options):
        job=self.lib.submit(self.book,dict(urls=urls,**options),reviewed=pages)
        self.assertTrue(job.finished.wait(4))
        self.assertEqual(job.reviewed,{})
        self.assertNotIn('reviewed',job.params)
        info=self.lib.job(job.id,book=self.book)
        self.assertEqual(info['state'],'completed',info)
        return info['detail']

    def test_reviewed_subset_repost_cross_session_and_restart(self):
        first=article(A)
        copies={A:first,B:article(B,'<p>来源：旧报</p>'+TEXT,'一份转载'),C:article(C,TEXT+'最后不收。')}
        detail=self.submit([A+'?utm_source=news',B],copies)
        self.assertEqual(len(detail['items']),1)
        self.assertEqual(detail['saved'],1)
        self.assertEqual(detail['duplicates'][0]['origin'],B)
        self.assertEqual(detail['duplicates'][0]['reason'],'same-text')
        source=detail['items'][0]['id']
        self.assertEqual(detail['items'][0]['origin'],A)
        self.assertNotIn(TEXT,str(detail))
        self.fetch.assert_not_called()
        saved=list(self.store.files.iterdir())
        self.assertEqual(len(saved),1)
        self.assertEqual(saved[0].read_bytes(),first.data)
        self.store.bind(self.root,'collect',self.book,[source])
        reopened=Store(self.root,SimpleNamespace(name=None))
        self.assertIsNone(reopened.selection(self.root,'writing'))
        self.assertEqual(reopened.bind(self.root,'writing',self.book)['sources'],[])
        rows=reopened.list(self.book)['sources']
        self.assertEqual([(s['origin'],s['aliases']) for s in rows],[(A,[B])])
        result=reopened.search(self.book,'竹帘',mode='quote')['items']
        self.assertEqual(len(result),1)
        ref=result[0]
        self.assertEqual((ref['source'],ref['origin']),(source,A))
        for entry in (*detail['items'],*detail['duplicates'],*rows):
            self.assertEqual((entry['refKind'],entry['cid'],entry['ref']),('source-start',ref['cid'],ref['ref']))
            self.assertEqual(reopened.read(entry['ref'])['items'][0]['origin'],A)
        self.assertEqual(reopened.read(ref['cid'],book=self.book)['items'][0]['body'],TEXT)
        self.assertFalse(reopened.search(self.book,'最后不收',mode='quote')['items'])
        self.assertEqual(reopened.selection(self.root,'collect')['sources'],[source])
        again=self.submit([A,B],copies)
        self.assertEqual((again['saved'],len(again['duplicates'])),(0,2))

    def test_exact_alias_scope_and_delete(self):
        first=self.save(article(A))
        clone=self.save(article(B))
        self.assertEqual((clone['id'],clone['reason']),(first['id'],'identical'))
        second=self.store.create('第二本')['id']
        other=self.save(article(B),book=second)
        self.assertFalse(other['duplicate'])
        self.assertNotEqual(other['id'],first['id'])
        self.assertEqual(self.store.list(self.book)['sources'][0]['aliases'],[B])
        self.assertNotIn('aliases',self.store.list(second)['sources'][0])
        self.store.remove(self.book,first['id'])
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_aliases').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM page_keys').fetchone()[0],1)
        self.assertEqual(self.store.list(second)['sources'][0]['origin'],B)

    def test_redirect_keeps_selected_url_and_cites_final_page(self):
        self.fetch.side_effect=lambda link,**kwargs:article(B)
        result=self.submit([A],{})
        item,=result['items']
        self.assertEqual((item['requestedUrl'],item['origin']),(A,B))
        duplicate=self.submit([C],{})
        self.assertEqual(duplicate['duplicates'][0]['requestedUrl'],C)
        self.assertEqual(duplicate['duplicates'][0]['origin'],B)
        self.assertEqual(duplicate['saved'],0)
        record,=self.store.list(self.book)['sources']
        self.assertEqual((record['origin'],record['aliases']),(B,[A,C]))
        self.assertEqual(self.store.read(source=item['id'])['items'][0]['origin'],B)

    def test_reviewed_data_is_an_immutable_selection_not_a_public_argument(self):
        blocked,release=Event(),Event()
        collect=self.lib._collect
        def hold(job):
            blocked.set()
            release.wait(3)
            collect(job)
        pages={A:article(A),B:article(B)}
        urls=[A]
        with patch.object(self.lib,'_collect',hold):
            job=self.lib.submit(self.book,{'urls':urls},reviewed=pages)
            try:
                self.assertTrue(blocked.wait(2))
                self.assertEqual(set(job.reviewed),{A})
                urls[0]=B
                pages[A].data=b'changed later'
                pages.clear()
            finally:
                release.set()
            self.assertTrue(job.finished.wait(3))
        self.assertEqual(job.state,'completed')
        self.fetch.assert_not_called()
        self.assertEqual(job.reviewed,{})
        self.assertEqual(self.store.list(self.book)['sources'][0]['origin'],A)
        self.fetch.side_effect=lambda link,**kwargs:article(link,TEXT.replace('木杵','石杵'))
        injected=self.lib.call(None,{'book':self.book,'op':'collect','urls':[B],
                                     'reviewed':{B:article(B)}})
        self.lib.pending.join()
        self.fetch.assert_called_once()
        self.assertEqual(self.lib.job(injected['job'])['detail']['saved'],1)
        self.assertEqual(len(self.store.list(self.book)['sources']),2)

    def test_changed_copy_becomes_independent_without_rebinding_old_source(self):
        original=self.save(article(A))['id']
        self.save(article(B))
        self.store.bind(self.root,'story',self.book,[original])
        updated=self.save(article(B,TEXT.replace('二十','三十')))
        self.assertNotEqual(original,updated['id'])
        self.assertNotIn('aliases',self.store.list(self.book)['sources'][0])
        self.assertEqual(self.store.selection(self.root,'story')['sources'],[original])
        self.assertFalse(self.store.search(self.book,'三十张',sources=[original],mode='quote')['items'])
        with self.assertRaises(ValueError):
            self.save(article(A,TEXT.replace('二十','三十')),replace=original)
        self.assertEqual(len(list(self.store.files.iterdir())),2)

    def test_explicit_refresh_replaces_version_not_old_citation_or_alias(self):
        source=self.save(article(A))['id']
        self.save(article(B))
        self.store.bind(self.root,'story',self.book,[source])
        cid=self.store.search(self.book,'纸槽',mode='quote')['items'][0]['cid']
        fresh=article(A,TEXT.replace('12.5','22.5'))
        self.assertTrue(self.save(fresh)['changed'])
        self.assertEqual(self.store.read(cid)['items'][0]['body'],TEXT)
        updated=self.save(fresh,replace=source)
        self.assertEqual(updated['id'],source)
        self.assertNotEqual(updated['cid'],cid)
        opened=self.store.read(ref='#natsum-source-'+source)
        self.assertEqual(opened['ref'],updated['ref'])
        self.assertIn('22.5',opened['items'][0]['body'])
        self.assertNotIn('aliases',self.store.list(self.book)['sources'][0])
        self.assertEqual(self.store.selection(self.root,'story')['sources'],[source])
        with self.assertRaisesRegex(ValueError,'引用已失效'):
            self.store.read(cid)
        with self.assertRaisesRegex(ValueError,'引用已失效'):
            self.store.read(ref='#natsum-source-'+cid,source=source)
        self.assertEqual(len(list(self.store.files.iterdir())),1)

    def test_failed_refresh_rolls_back_aliases_and_reference(self):
        source=self.save(article(A))['id']
        self.save(article(B,TEXT,'旧报转载'))
        cid=self.store.read(source=source)['items'][0]['cid']
        with patch.object(self.store,'_terms',side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                self.save(article(A,TEXT.replace('12.5','21.5')),replace=source)
        self.assertEqual(self.store.list(self.book)['sources'][0]['aliases'],[B])
        self.assertEqual(self.store.read(cid)['items'][0]['body'],TEXT)
        self.assertEqual(len(list(self.store.files.iterdir())),1)

    def test_legacy_upgrade_preserves_raw_inputs_bindings_and_refs(self):
        source=self.save(article(A))['id']
        cid=self.store.search(self.book,'纸槽',mode='quote')['items'][0]['cid']
        self.store.bind(self.root,'old',self.book,[source])
        with self.store.db(True) as db:
            db.execute('DROP TABLE page_aliases')
            db.execute('DROP TABLE page_keys')
            db.execute('PRAGMA user_version=2')
            db.execute("UPDATE index_state SET value='fts5:unihan-17' WHERE key='lexical'")
        new=Store(self.root,SimpleNamespace(name=None))
        self.assertEqual(new.selection(self.root,'old')['sources'],[source])
        self.assertEqual(new.read(cid)['items'][0]['body'],TEXT)
        self.assertEqual(new.search(self.book,'纸槽',mode='quote')['items'][0]['cid'],cid)
        self.assertEqual(self.save(article(B,TEXT,'不同标题'))['id'],source)
        with new.db() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],3)
            self.assertTrue(db.execute("SELECT value FROM index_state WHERE key='lexical'").fetchone()[0]
                            .endswith(':unihan-17-script2'))

    def test_one_copy_for_concurrent_submissions(self):
        urls=[A,B,C]
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows=list(pool.map(lambda u:self.save(article(u,TEXT,u.split('/')[2])),urls))
        self.assertEqual(len({r['id'] for r in rows}),1)
        self.assertEqual(sum(not r['duplicate'] for r in rows),1)
        saved,=self.store.list(self.book)['sources']
        self.assertEqual({saved['origin'],*saved['aliases']},set(urls))
        self.assertEqual(len(list(self.store.files.iterdir())),1)

    def test_reviewed_miss_wrong_origin_and_refresh_use_network(self):
        self.fetch.side_effect=lambda link,**kwargs:article(link,TEXT.replace('水温','水深'))
        detail=self.submit([A,B],{A:article(C),C:article(C)})
        self.assertEqual([c.args[0] for c in self.fetch.call_args_list],[A,B])
        source=detail['items'][0]['id']
        self.submit([A],{A:article(A)},replace=source)
        self.assertEqual(self.fetch.call_count,3)
        self.assertIn('水深',self.store.read(source=source)['items'][0]['body'])
        with self.assertRaises(ValueError):
            self.submit([A],{A:article(A)},sites=['example.net'])
        with self.assertRaises(ValueError):
            self.submit([A],{A:article(A)},excludedSites=['example.org'])
        self.assertEqual(self.fetch.call_count,3)

    def test_local_or_authenticated_text_is_not_a_public_alias(self):
        self.store.ingest(self.book,TEXT.encode(),'private.txt',origin='https://portal.example.org/member',
                          via_browser=True)
        self.store.ingest(self.book,(TEXT+'\n').encode(),'copy.txt')
        self.assertFalse(self.save(article(A))['duplicate'])
        self.assertEqual(len(self.store.list(self.book)['sources']),3)
        self.assertFalse(any(row.get('aliases') for row in self.store.list(self.book)['sources']))

    def test_native_citation_uses_explicit_scope_without_changing_a_fresh_chat(self):
        first=self.save(article(A))['id']
        second=self.save(article(B,TEXT.replace('木杵','石杵')))['id']
        another=self.store.create('第二本')['id']
        outside=self.save(article(C,TEXT.replace('木杵','木锤')),book=another)['id']
        workspace=SimpleNamespace(root=self.root)
        self.store.bind(self.root,'original',self.book,[first])
        cid=self.store.read(source=first)['items'][0]['cid']
        def read(**params):
            return self.lib.call(workspace,dict(op='read',sessionId='fresh',cid=cid,**params))
        for params in ({'book':another},{'sources':[second]},{'book':self.book,'sources':[outside]},
                       {'sources':first},{'source':second},{'book':''}):
            with self.subTest(scope=params), self.assertRaises(ValueError):
                read(**params)
        self.assertEqual(read(book=self.book,sources=[first])['items'][0]['origin'],A)
        self.assertEqual(read()['items'][0]['source'],first)
        other_cid=self.store.read(source=outside)['items'][0]['cid']
        self.assertEqual(self.lib.call(workspace,dict(op='read',sessionId='fresh',cid=other_cid))
                         ['items'][0]['source'],outside)
        self.assertIsNone(self.store.selection(self.root,'fresh'))
        self.assertEqual(self.store.selection(self.root,'original')['sources'],[first])

    def test_outline_and_import_links_resolve_to_actual_first_passages(self):
        data=('# 制浆\n'+TEXT*26+'\n# 抄纸\n水从纸帘间漏下。\n'+TEXT*11).encode()
        item=self.store.ingest(self.book,data,'纸坊笔记.md')
        duplicate=self.store.ingest(self.book,data,'手记.md')
        first,second=self.store.outline(self.book,item['id'])
        self.assertGreater(second['seq'],1)
        self.assertTrue(duplicate['duplicate'])
        self.assertEqual(item['cid'],first['cid'])
        for entry in (item,duplicate,first,second):
            self.assertEqual(entry['refKind'],'section-start' if 'section' in entry else 'source-start')
            self.assertRegex(entry['ref'],r'^#natsum-source-[0-9a-f]{24}$')
            page=self.lib.call(None,dict(op='read',ref=entry['ref'],book=self.book,before=0,after=0))
            self.assertEqual(page['focus'],entry.get('seq',0))
            self.assertEqual(page['items'][0]['cid'],entry['cid'])
            self.assertEqual(page['items'][0]['source'],item['id'])
        self.assertIn('纸帘间漏下',page['items'][0]['body'])
        self.assertEqual(self.store.outline(self.book,item['id'],1,1),[second])

    def test_exact_source_links_have_the_same_scope_as_passage_links(self):
        first=self.save(article(A,TEXT*18))
        second=self.save(article(B))['id']
        other=self.store.create('异地史料')['id']
        source=first['id']
        reference='#natsum-source-'+source
        workspace=SimpleNamespace(root=self.root)
        def read(**params):
            return self.lib.call(workspace,dict(op='read',sessionId='fresh',**params))
        for params in ({'cid':source},{'ref':reference},{'cid':reference,'source':source},
                       {'ref':reference,'book':self.book,'sources':[source]}):
            result=read(**params)
            self.assertEqual((result['refKind'],result['focus'],result['ref']),('source-start',0,first['ref']))
            self.assertEqual(result['items'][0]['source'],source)
            self.assertEqual(result['items'][0]['cid'],first['cid'])
        self.assertIsNone(self.store.selection(self.root,'fresh'))
        for params in ({'book':other},{'sources':[second]},{'source':second},{'cid':first['cid']},{'seq':1}):
            with self.subTest(scope=params), self.assertRaises(ValueError):
                read(ref=reference,**params)
        for bad in (self.book,'0'*32,source[:25],source[:31],source+'f',reference+'#other'):
            with self.subTest(link=bad), self.assertRaises(ValueError):
                read(cid=bad,source=source)
        self.store.remove(self.book,source)
        with self.assertRaisesRegex(ValueError,'引用已失效'):
            read(ref=reference)

    def test_whole_source_link_never_guesses_the_first_surviving_row(self):
        item=self.save(article(A,TEXT*18))
        self.assertGreater(item['segments'],1)
        with self.store.db(True) as db:
            db.execute('DELETE FROM chunks WHERE source=? AND seq=0',(item['id'],))
        source,=self.store.list(self.book)['sources']
        self.assertFalse({'cid','ref','refKind'} & source.keys())
        with self.assertRaisesRegex(ValueError,'引用已失效'):
            self.store.read(ref='#natsum-source-'+item['id'])
        self.assertEqual(self.store.read(source=item['id'],seq=1)['focus'],1)

    def test_whole_source_link_from_the_tool_respects_session_selection(self):
        from knowledge import tools
        selected=self.save(article(A))
        other=self.save(article(B,TEXT+'等到水干。'))
        self.store.bind(self.root,'writing',self.book,[selected['id']])
        owner=SimpleNamespace(data_root=self.root,workspace=SimpleNamespace(root=self.root),knowledge=self.lib)
        active=SimpleNamespace(native_owner=owner,cancelled=Event(),remote_client=False,
                               runtime_context={'sessionId':'writing','permission':'read-only'})
        tools.prepare(active,'读原文')
        def open_source(item):
            return tools.call(active,'knowledge_read',{'ref':'#natsum-source-'+item['id']},lambda:active)
        self.assertEqual(open_source(selected)['ref'],selected['ref'])
        with self.assertRaises(ValueError):
            open_source(other)
        self.store.bind(self.root,'writing',self.book,[other['id']])
        with self.assertRaises(ValueError):
            open_source(selected)


if __name__=='__main__':
    unittest.main()
