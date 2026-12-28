"""Persistent shelves, citations and cross-kernel scope. No user's files or models."""
import base64
import io
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend/natsum-service"))
from knowledge.documents import parse
from knowledge.library import Library, file_bytes, file_paths
from knowledge.neural import embed_pending, unit
from knowledge.store import Store
from knowledge import tools
from service import Workspace


STORY="""序章
雾中，钟楼的倒影摇晃。
第一章 故港
“让人把这枚铜火漆送去北岸。”宁汐把密封的信递给了驿卒。
第三章 来信
海潮带来一只鲸。司灯人从驿卒手中接过信件，拆开了铜火漆。
第肆章 钟声
司灯人收好旧纸，轻声说：“时间到了！”"""


class Knowledge(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        work=self.root/'work'
        work.mkdir()
        self.workspace=Workspace(str(work))
        self.addCleanup(self.workspace.close)
        self.store=Store(self.root,SimpleNamespace(name=None))
        self.book=self.store.create('雾港')['id']
        self.item=self.store.ingest(self.book,STORY.encode(),'航路.md')
        self.source=self.item['id']

    def run_library(self):
        env=patch.dict(os.environ,NATSUM_RETRIEVAL_SOCKET=str(self.root/'missing'))
        env.start()
        self.addCleanup(env.stop)
        service=Library(self.root)
        self.addCleanup(service.close)
        return service

    def test_source_identity_scope_and_refresh(self):
        saved=self.store
        first=saved.search(self.book,'“铜火漆”',mode='quote')['items']
        self.assertEqual([1,3],sorted(i['chapter'] for i in first))
        self.assertEqual(saved.read(first[0]['cid'])['focus'],first[0]['seq'])
        self.assertEqual(first[0]['ref'],'#natsum-source-'+first[0]['cid'])
        self.assertTrue(saved.ingest(self.book,STORY.encode(),'different-name.md')['duplicate'])
        self.assertEqual(saved.list(self.book)['books'][0]['sources'],1)
        second=saved.create('第二个库')['id']
        other=saved.ingest(second,b'Only in second collection','reference.txt')['id']
        with self.assertRaises(ValueError):saved.search(self.book,'only',sources=[other])
        with self.assertRaises(ValueError):saved.read(first[0]['cid'],book=second)
        self.assertEqual(saved.search(self.book,'collection')['items'],[])
        saved.bind(self.root,'shared',self.book,[self.source])
        self.assertIsNone(saved.selection(self.root/'other','shared'))
        updated=saved.ingest(self.book,'第一章\n金色风帆'.encode(),'new.md',replace=self.source)
        self.assertEqual(updated['id'],self.source)
        with self.assertRaises(ValueError):saved.read(first[0]['cid'])
        self.assertFalse(saved.search(self.book,'火漆')['items'])
        self.assertEqual(saved.search(self.book,'风帆')['items'][0]['body'],'金色风帆')
        self.assertEqual(saved.selection(self.root,'shared')['sources'],[self.source])
        saved.remove(self.book,self.source)
        self.assertIsNone(saved.selection(self.root,'shared'))
        self.assertEqual(len(list(saved.files.iterdir())),1)
        saved.remove(second)
        self.assertFalse(list(saved.files.iterdir()))

    def test_chapter_ranges_style_and_timeline(self):
        hits=self.store.search(self.book,'铜火漆',start=3,end=3)['items']
        self.assertEqual([i['chapter'] for i in hits],[3])
        self.assertFalse(self.store.search(self.book,'铜火漆',start=2,end=2)['items'])
        with self.assertRaises(ValueError):self.store.search(self.book,'铜火漆',start=3,end=2)
        outline=self.store.outline(self.book,self.source)
        self.assertEqual([i['chapter'] for i in outline],[0,1,3,4])
        self.assertEqual(self.store.search(self.book,'原文中没有的七十封信',mode='quote')['items'],[])
        self.store.ingest(self.book,'第五章 终点\n会合后，大家在废塔顶上看日出。'.encode(),'尾声.md')
        report=self.store.search(self.book,'分析写法与文风')
        self.assertEqual(report['mode'],'style')
        self.assertEqual(report['style']['sampledSources'],2)
        self.assertEqual(report['style']['sampledPassages'],5)
        self.assertGreater(report['style']['quotedCharShare'],0)
        self.assertGreater(report['style']['p90SentenceChars'],0)
        timeline=self.store.search(self.book,'时间线')
        self.assertEqual([r['chapter'] for r in timeline['items']],[0,1,3,4,5])
        self.assertNotIn('ordinal',timeline['items'][0])

    def test_rollback_and_reopen(self):
        count=0
        def cancel():
            nonlocal count
            count+=1
            return count>=3
        with self.assertRaises(InterruptedError):
            self.store.ingest(self.book,b'updated','x.txt',cancel=cancel,replace=self.source)
        self.assertTrue(self.store.search(self.book,'火漆')['items'])
        with self.store.db(True) as db:
            db.execute("UPDATE index_state SET value='previous-index'")
            if self.store.fts:db.execute('DELETE FROM lex')
            else:db.execute('DELETE FROM terms')
        restored=Store(self.root,SimpleNamespace(name=None))
        self.assertTrue(restored.search(self.book,'火漆')['items'])
        self.assertEqual(len(list(restored.files.iterdir())),1)

    def test_fallback_sqlite_and_fts_restore(self):
        class Basic(sqlite3.Connection):
            def execute(self,sql,*args):
                if 'temp.kb_test' in sql:raise sqlite3.OperationalError('no such module: fts5')
                return super().execute(sql,*args)
        real=sqlite3.connect
        with patch('sqlite3.connect',lambda *args,**kwargs:real(*args,**kwargs,factory=Basic)):
            store=Store(self.root,SimpleNamespace(name=None))
            self.assertFalse(store.fts)
            self.assertIn('terms',store.search(self.book,'来信')['methods'])
            store.ingest(self.book,'盛夏气泡'.encode(),'new.md',replace=self.source)
            self.assertTrue(store.search(self.book,'气泡')['items'])
        store=Store(self.root,SimpleNamespace(name=None))
        self.assertFalse(store.search(self.book,'密封')['items'])
        self.assertTrue(store.search(self.book,'气泡')['items'])

    def test_desktop_match_offsets_use_original_codepoints(self):
        from knowledge.retrieval import match_span
        text='🌊　鐵錨停在碼頭，遠處有白帆。'
        start,end=match_span('码头',text)
        self.assertEqual(text[start:end],'碼頭')
        self.assertIsNone(match_span('无关话题',text))
        prose='《石頭記》'+'林中有條窄路。'*45+'先說來歷，女媧氏煉石補天。'
        a,b=match_span('女娲补天剩下的石头是什么来历？',prose)
        self.assertEqual(prose[a:b],'女媧')
        self.assertEqual(match_span('ffi','✐ﬃ'),[1,2])
        service=self.run_library()
        def search(**kwargs):
            return service.call(self.workspace,{'op':'search','book':self.book,**kwargs})
        first=search(query='北岸')['items'][0]
        a,b=first['match']
        self.assertEqual(first['body'][a:b],'北岸')
        self.assertNotIn('match',service.search(self.book,'北岸')['items'][0])
        self.assertTrue(search(mode='timeline')['items'])
        self.assertTrue(search(mode='style')['style']['sampledPassages'])

    def test_simplified_traditional_and_noise(self):
        book=self.store.create('珍本')['id']
        text='女媧煉石補天，山間餘下多少奇石。'
        old=self.store.ingest(book,text.encode(),'舊書.txt')
        self.store.ingest(book,'小舟停在码头，渔火照亮了船舱。'.encode(),'新书.txt')
        form=self.store.search(book,'女娲补天剩下的石头是什么来历？')['items']
        self.assertEqual(form[0]['source'],old['id'])
        self.assertEqual(form[0]['body'],text)
        self.assertIn('码头',self.store.search(book,'碼頭')['items'][0]['body'])
        self.assertFalse(self.store.search(book,'现代涡轮喷气式发动机的转速是多少？')['items'])
        self.assertFalse(self.store.search(book,'女娲',mode='quote')['items'])
        self.assertEqual(self.store.search(book,'女媧',mode='quote')['items'][0]['body'],text)
        with self.store.db(True) as db:
            db.execute("UPDATE index_state SET value='old' WHERE key='lexical'")
            db.execute('DELETE FROM '+('lex' if self.store.fts else 'terms'))
        reopened=Store(self.root,SimpleNamespace(name=None))
        self.assertEqual(reopened.search(book,'女娲')['items'][0]['cid'],form[0]['cid'])

    def test_role_evidence_is_scoped_and_not_a_fact(self):
        book=self.store.create('行记')['id']
        first=self.store.ingest(book,'陆清川曾遇见一位老师。清川的老师姓张。'.encode(),'游记.txt')
        second=self.store.ingest(book,'旅客清川下车时，学生小宋撑着伞在车站外等他。'.encode(),'归途.txt')
        self.store.ingest(book,'另一位学生曾在车站打过伞。'.encode(),'见闻.txt')
        result=self.store.search(book,'陆清川是谁的老师？')
        self.assertEqual(result['items'][0]['source'],second['id'])
        self.assertIn('roles',result['methods'])
        self.assertEqual(result['items'][0]['body'],'旅客清川下车时，学生小宋撑着伞在车站外等他。')
        restricted=self.store.search(book,'陆清川是谁的老师？',sources=[first['id']])
        self.assertNotIn('roles',restricted['methods'])
        self.assertEqual({row['source'] for row in restricted['items']},{first['id']})


    def test_multiview_retrieval_preserves_original_and_identity(self):
        class Encoder:
            name='multilingual-e5-test'
            def embed(_,docs):
                self.assertLessEqual(len(docs),16)
                return [unit([int('棱镜' in doc),int('棱镜' not in doc)]) for doc in docs]
            def query(_,text):return unit([1,0])
            def rerank(_,query,docs):return None
        self.store.encoder=Encoder()
        book=self.store.create('长文档')['id']
        body=''.join(f'航程{i:03d}里。' for i in range(105))+'棱镜'
        for i in range(7):
            self.store.ingest(book,((body if not i else body[:-2])+str(i)).encode(),str(i)+'.txt')
        self.assertEqual(embed_pending(self.store,batch=20),11)
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT max(length(full)) FROM vectors').fetchone()[0],3*2*4)
        results=self.store.search(book,'optical glass')['items']
        self.assertEqual([row['body'] for row in results],[body+'0'])
        self.assertEqual(self.store.read(results[0]['cid'])['focus'],0)
        self.assertFalse(embed_pending(self.store))


    def test_stale_vectors_and_resilience(self):
        class Encoder:
            name='test-only'
            def embed(_,docs):
                self.store.ingest(self.book,b'new text','v2.md',replace=self.source)
                return [unit([1.,0.])]*len(docs)
            def query(_,text):raise OSError('offline')
            def rerank(_,text,docs):raise OSError('offline')
        self.store.encoder=Encoder()
        self.assertEqual(embed_pending(self.store),0)
        self.assertEqual(self.store.list(self.book)['sources'][0]['indexed'],0)
        r=self.store.search(self.book,'new text')
        self.assertTrue(r['degraded'])
        self.assertEqual(r['items'][0]['body'],'new text')

    def test_upload_lease_and_shutdown(self):
        lib=self.run_library()
        send=lambda op,**args:lib.call(self.workspace,dict(op=op,**args))
        raw='铜钉'.encode()
        upload=send('beginUpload',book=self.book,name='施工记.txt',size=len(raw))['upload']
        with self.assertRaises(ValueError):Library(self.root)
        data=base64.b64encode(raw).decode()
        with self.assertRaises(ValueError):send('appendUpload',upload=upload,data=data,offset=3)
        with self.assertRaises(ValueError):send('endUpload',upload=upload)
        send('appendUpload',upload=upload,data=data,offset=0)
        job=send('endUpload',upload=upload)['job']
        lib.pending.join()
        self.assertEqual(send('job',job=job)['state'],'completed')
        self.assertEqual(send('search',book=self.book,query='铜钉')['items'][0]['body'],'铜钉')
        orphan=send('beginUpload',book=self.book,name='未传完.txt',size=7)['upload']
        self.assertTrue((lib.store.staging/orphan).is_file())
        lib.close()
        other=self.run_library()
        self.assertFalse((lib.store.staging/orphan).exists())
        self.assertEqual(other.job(job)['state'],'completed')

    def test_model_picks_a_source_before_any_book_is_created(self):
        lib=self.run_library()
        owner=SimpleNamespace(knowledge=lib,data_root=self.root,workspace=self.workspace)
        active=SimpleNamespace(native_owner=owner,runtime_context={'sessionId':'choose','permission':'workspace-write'},
                               remote_client=False,cancelled=Event())
        tools.prepare(active,'新建「原稿」知识库，收集《雾港》第一和二章')
        selected='https://example.org/novel'
        options={'directories':[{'url':selected},{'url':'https://example.org/adaptation'}]}
        task={'query':'《雾港》目录 -site:review.example.org','sites':['example.org'],
              'book':'原稿','create':True,'fromChapter':1,'toChapter':2}
        with patch('knowledge.web.research',return_value=(options,[])) as look:
            before=lib.store.list()['books']
            result=tools.call(active,'knowledge_collect',task,lambda:active)
            self.assertEqual(result['state'],'select_sources')
            self.assertEqual(result['directories'],options['directories'])
            self.assertEqual(result['arguments'],{'book':'原稿','create':True,'fromChapter':1,'toChapter':2,
                                                  'sites':['example.org']})
            for wrong in ('https://review.example.org/1','https://elsewhere.example/1'):
                with self.assertRaises(ValueError):
                    tools.call(active,'knowledge_collect',{'urls':[wrong]},lambda:active)
            self.assertEqual(before,lib.store.list()['books'])
            self.assertEqual(before,lib.store.list()['books'])
            self.assertIsNone(lib.store.selection(self.workspace.root,'choose'))
            self.assertTrue(look.call_args.kwargs['include_candidates'])
            with self.assertRaisesRegex(ValueError,'章节范围'):
                tools.call(active,'knowledge_collect',{'urls':[selected],'toChapter':8},lambda:active)
            with patch.object(lib,'submit') as submit:
                submit.return_value=SimpleNamespace(finished=Event(),id='stub')
                submit.return_value.finished.set()
                done=dict(id='stub',state='completed',done=2,total=2,detail={'items':[],'errors':[]})
                with patch.object(lib,'job',return_value=done):
                    tools.call(active,'knowledge_collect',{'book':'原稿','urls':[selected]},lambda:active)
                    self.assertIsNone(active.knowledge_pending_source)
                submitted=submit.call_args.args[1]
                self.assertEqual(submitted['urls'],[selected])
                self.assertEqual(submitted['excludedSites'],['review.example.org'])
                self.assertNotIn('query',submitted)
                self.assertEqual((submitted['fromChapter'],submitted['toChapter']),(1,2))
                look.assert_called_once()

    def test_read_full_reference_preserves_session_scope(self):
        lib=self.run_library()
        owner=SimpleNamespace(knowledge=lib,data_root=self.root,workspace=self.workspace)
        active=SimpleNamespace(native_owner=owner,runtime_context={'sessionId':'source-ref','permission':'read-only'},
                               remote_client=False,cancelled=Event())
        lib.store.bind(self.workspace.root,'source-ref',self.book,[self.source])
        tools.prepare(active,'铜火漆')
        ref=lib.store.search(self.book,'铜火漆')['items'][0]['ref']
        for field in ('ref','cid'):
            result=tools.call(active,'knowledge_read',{field:ref},lambda:active)
            self.assertTrue(any(r['ref']==ref for r in result['items']))
        other=lib.store.ingest(self.book,'只用于另一个会话的版本'.encode(),'另一版.md')['id']
        foreign=lib.store.search(self.book,'另一',sources=[other])['items'][0]['ref']
        with self.assertRaises(ValueError):tools.call(active,'knowledge_read',{'ref':foreign},lambda:active)


    def test_session_not_account_scope_and_remote_disabled(self):
        service=self.run_library()
        owner=SimpleNamespace(knowledge=service,data_root=self.root,workspace=self.workspace)
        active=SimpleNamespace(native_owner=owner,runtime_context={'sessionId':'isolated','permission':'workspace-write'},
                               remote_client=False,cancelled=Event())
        service.store.bind(self.workspace.root,'isolated',self.book,[self.source])
        tools.prepare(active,'铜火漆')
        wire={'messages':[{'role':'user','content':'question'}]}
        first=tools.ground(active,'/v1/chat/completions',wire)
        self.assertIn('#natsum-source-',first['messages'][-1]['content'])
        self.assertEqual(wire['messages'][-1]['content'],'question')
        self.assertIs(tools.ground(active,'/v1/responses/compact',wire),wire)
        owner.account_token='other-account'
        self.assertEqual(tools.ground(active,'/v1/chat/completions',wire),first)
        active.knowledge_query='木星轨道'
        self.assertNotIn('铜火漆',tools.ground(active,'/v1/chat/completions',wire)['messages'][-1]['content'])
        active.runtime_context['planMode']=True
        self.assertNotIn('knowledge_collect',{t['name'] for t in tools.definitions(active)})
        service.store.bind(self.workspace.root,'isolated',None)
        with self.assertRaises(ValueError):tools.resolve(active,service.store)
        active.remote_client=True
        self.assertFalse(tools.definitions(active))
        self.assertIs(tools.ground(active,'/v1/responses',wire),wire)

    def test_only_workspace_documents(self):
        work=Path(self.workspace.root)
        (work/'safe').mkdir()
        (work/'safe/entry.txt').write_text('a')
        (work/'safe/other.bin').write_bytes(b'not a text file')
        (work/'safe/.secret.txt').write_text('not to import')
        if os.name!='nt':
            (work/'safe/link.txt').symlink_to(work/'safe/entry.txt')
            with self.assertRaises(ValueError):file_bytes(self.workspace,'safe/link.txt')
        self.assertEqual(file_paths(self.workspace,['safe']),['safe/entry.txt'])
        self.assertEqual(file_bytes(self.workspace,'safe/entry.txt'),b'a')
        for path in ('../escape.txt','.hidden/text.md','safe/.secret.txt'):
            with self.assertRaises(ValueError):file_paths(self.workspace,[path])

    def test_epub_spine_and_persisted_source_scope(self):
        data=io.BytesIO()
        with ZipFile(data,'w') as z:
            z.writestr('mimetype','application/epub+zip')
            z.writestr('META-INF/container.xml',
                       '<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>')
            z.writestr('OPS/book.opf',
                       '<package xmlns="http://www.idpf.org/2007/opf"><manifest>'
                       '<item id="b" href="chap/a%20b.xhtml" media-type="application/xhtml+xml"/>'
                       '<item id="a" href="chap/z.xhtml" media-type="application/xhtml+xml"/>'
                       '</manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>')
            z.writestr('OPS/chap/a b.xhtml','<html><body><h1>第二章</h1><p>信里只有紫藤的种子。</p></body></html>')
            z.writestr('OPS/chap/z.xhtml','<html><body><h1>第一章</h1><p>那是以前航海用的罗盘。</p></body></html>')
        source=self.store.ingest(self.book,data.getvalue(),'拾遗.epub')['id']
        saved=Store(self.root,SimpleNamespace(name=None))
        self.assertEqual([r['chapter'] for r in saved.outline(self.book,source)],[1,2])
        for chapter,phrase in enumerate(('航海用的罗盘','紫藤的种子'),1):
            hit,=saved.search(self.book,phrase,mode='quote',neural=False)['items']
            self.assertEqual((hit['source'],hit['chapter']),(source,chapter))
            page=saved.read(hit['cid'],book=self.book,before=0,after=0)
            self.assertIn(phrase,page['items'][0]['body'])
            self.assertFalse(saved.search(self.book,phrase,sources=[self.source],mode='quote',neural=False)['items'])

    def test_encoding_chunks_html_and_office(self):
        for enc in ['gb18030','utf-16','utf-8-sig']:
            data='第四章 晚安\n鹦鹉收起了深蓝色的翅膀。'.encode(enc)
            self.assertIn('深蓝色',parse(data,'test.txt').segments[0].body)
        doc=parse(('第一回\n'+'很长的句子。'*600).encode(),'test.md')
        self.assertTrue(all(0<len(r.body)<=800 for r in doc.segments))
        self.assertEqual(''.join(r.body for r in doc.segments),'很长的句子。'*600)
        doc=parse(b'<meta charset=utf-8><head><title>Title</title></head><article>Page <script>Ignore</script>text</article>','a.html')
        self.assertNotIn('Ignore',doc.segments[0].body)
        buf=io.BytesIO()
        with ZipFile(buf,'w') as z:
            z.writestr('word/document.xml','<w:document xmlns:w="urn:test"><w:p><w:r><w:t>测试内容</w:t></w:r></w:p></w:document>')
        self.assertIn('测试内容',parse(buf.getvalue(),'test.docx').segments[0].body)


if __name__=='__main__':unittest.main()
