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
from knowledge.neural import QWEN, embed_pending, unit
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

    def test_enveloped_edition_keeps_original_and_ordinary_books_intact(self):
        lines=['The Project Gutenberg Ebook of 山海渡','Title: 山海渡',
               '*** START OF THE PROJECT GUTENBERG EBOOK 山海渡 ***','','第一回 雾港',
               '-'*64,'江面起雾．','第二回','','-'*50,'寄书东去逢新雨　回棹西来见旧人',
               '第一回中既说过那来客去处，且看今日','第二回的正文．',
               '第一二零回 远航','又是一年．','*** END OF THE PROJECT GUTENBERG EBOOK 山海渡 ***',
               'Section 4. Distributors','afterword text.']
        data='\r\n'.join(lines).encode()
        parsed=parse(data,'山海渡.txt')
        self.assertEqual(len(parsed.segments),3)
        self.assertEqual(parsed.segments[0].line,7)
        self.assertIn('寄书东去',parsed.segments[1].heading)
        self.assertIn('第一回中既说过',parsed.segments[1].body)
        self.assertEqual(parsed.segments[-1].body,'又是一年．')
        saved=self.store.ingest(self.book,data,'山海渡.txt')
        self.assertEqual([x['chapter'] for x in self.store.outline(self.book,saved['id'])],[1,2,120])
        with self.store.db() as db:
            key=db.execute('SELECT file FROM sources WHERE id=?',(saved['id'],)).fetchone()[0]
        self.assertEqual((self.store.files/key).read_bytes(),data)
        malformed=parse(data.replace(b'END OF',b'END? OF'),'handbook.txt')
        self.assertIn('afterword text.',malformed.segments[-1].body)

    def test_rule_inside_the_first_words_of_printed_prose(self):
        lines=['*** START OF THE PROJECT GUTENBERG EBOOK 海湾 ***',
               '第一回　 水手夜观星　渔人朝问路　话','说两人正','-'*50,'','要上船。',
               '第二回　 江畔船将发　城头雾未消 卻說风起，','','='*50,'窗外有人。',
               '第三回　 江畔船将发　城头雾未消 附记','','-'*50,'他日又来。',
               '*** END OF THE PROJECT GUTENBERG EBOOK 海湾 ***']
        rows=parse('\n'.join(lines).encode(),'海湾.txt').segments
        self.assertEqual([s.body for s in rows],['话说两人正要上船。','卻說风起，窗外有人。','他日又来。'])
        self.assertTrue(rows[0].heading.endswith('问路'))
        self.assertTrue(rows[2].heading.endswith('附记'))
        self.assertEqual(rows[-1].line,14)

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

    def test_same_name_is_not_evidence_for_the_requested_action(self):
        book=self.store.create('机房')['id']
        self.store.ingest(book,'机房里，林牧正在给一台电机做保养。林牧拿出了工具。'.encode(),'工作记录.txt')
        possible=self.store.search(book,'林牧潜水')
        self.assertTrue(possible['items'])
        self.assertEqual(possible['unmatchedTerms'],['潜水'])
        self.assertIn('复核',possible['verification'])
        self.assertNotIn('unmatchedTerms',self.store.search(book,'林牧保养'))
        self.assertNotIn('unmatchedTerms',self.store.search(book,'林牧'))
        self.assertNotIn('unmatchedTerms',self.store.search(book,'林牧在干什么？'))
        self.assertFalse(self.store.search(book,'林牧潜水',mode='quote')['items'])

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


    def test_index_resumes_without_committing_a_partial_or_changing_encoder(self):
        calls=[]
        class Encoder:
            name=QWEN
            offline=True
            def embed(this,docs):
                calls.append(len(docs))
                if this.offline or len(docs)>2:raise OSError('busy')
                return [unit([int('03' in doc),1]) for doc in docs]
        self.store.encoder=Encoder()
        book=self.store.create('排队')['id']
        row=self.store.ingest(book,'\n'.join(f'第{i}章\n观察编号{i:02d}。' for i in range(1,9)).encode(),'观测.txt')
        def count():
            with self.store.db() as db:
                return db.execute('SELECT count(*) FROM vectors WHERE encoder=?',(QWEN,)).fetchone()[0]
        with self.assertRaises(OSError):embed_pending(self.store,source=row['id'],batch=6)
        self.assertEqual(calls,[6,3,2,1])
        self.assertEqual(count(),0)
        self.store.encoder.offline=False
        self.assertEqual(embed_pending(self.store,source=row['id'],batch=6),6)
        self.assertEqual(count(),6)
        self.assertEqual(embed_pending(self.store,source=row['id'],batch=6,cancel=lambda:True),0)
        self.assertEqual(count(),6)
        self.assertEqual(embed_pending(self.store,source=row['id'],batch=6),2)
        self.assertEqual(count(),8)
        self.assertFalse(embed_pending(self.store,source=row['id']))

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

    def test_upload_transfer_verifies_identity_and_reclaims_unpublished_data(self):
        service=self.run_library()
        store=service.store
        raw=b'{"text":"A partly frozen stream."}\n'
        files=set(store.files.iterdir())
        leaf='c'*32
        path=store.staging/leaf
        path.write_bytes(raw)
        receipt=leaf,path.stat()
        other=store.staging/('d'*32)
        other.write_bytes(raw)
        os.replace(other,path)
        with self.assertRaisesRegex(ValueError,'已变化'):
            store.ingest_stream(self.book,None,'ice.jsonl',upload=receipt,size=len(raw))
        self.assertEqual(path.read_bytes(),raw)
        done=Event()
        with self.assertRaises(InterruptedError):
            store.ingest_stream(self.book,None,'ice.jsonl',upload=(leaf,path.stat()),size=len(raw),
                                checking=lambda *_:done.set(),cancel=done.is_set)
        self.assertTrue(done.is_set())
        self.assertFalse(path.exists())
        self.assertEqual([r['id'] for r in store.list(self.book)['sources']],[self.source])
        self.assertEqual(set(store.files.iterdir()),files)
        self.assertFalse(list(store.corpus.iterdir()))

    def test_corpus_ingest_from_upload_and_workspace_selection(self):
        service=self.run_library()
        def send(op,**params):
            return service.call(self.workspace,dict(op=op,**params))
        def finished(job):
            if job:job.finished.wait(20)
            detail=send('job',job=token)
            self.assertEqual(detail['state'],'completed',detail['detail']['errors'])
            return detail['detail']
        record=b'{"id":"r1","title":"Orchard","text":"Gentle autumn winds."}\n'
        raw=record+b'{"id":"r2","chapter":2,"body":"Families gather pears."}\n'
        upload=send('beginUpload',book=self.book,name='garden.NDJSON',size=len(raw))['upload']
        send('appendUpload',upload=upload,data=base64.b64encode(raw).decode(),offset=0)
        staged=(service.store.staging/upload).stat()
        with patch('knowledge.corpus._stage',side_effect=AssertionError('upload must not be copied twice')):
            token=send('endUpload',upload=upload)['job']
            one=finished(service.jobs.get(token))
        self.assertEqual(one['saved'],1)
        with service.store.db() as db:
            leaf=db.execute('SELECT file FROM sources WHERE id=?',(one['items'][0]['id'],)).fetchone()[0]
        self.assertTrue(os.path.samestat(staged,(service.store.files/leaf).stat()))
        self.assertEqual((service.store.files/leaf).read_bytes(),raw)
        self.assertTrue(one['items'][0]['sharded'])
        self.assertFalse((service.store.staging/upload).exists())
        (self.root/'work'/'garden.jsonl').write_bytes(raw)
        job=service.submit(self.book,{'paths':['garden.jsonl']},self.workspace)
        token=job.id
        self.assertEqual(len(finished(job)['duplicates']),1)
        self.assertEqual((self.root/'work'/'garden.jsonl').read_bytes(),raw)
        found=send('search',query='pears',book=self.book,sources=[one['items'][0]['id']])
        self.assertIn('pears',found['items'][0]['body'])
        # Unsupported formats still use their bounded parsers.
        with self.assertRaises(ValueError):send('beginUpload',book=self.book,name='large.pdf',size=70*1024**2)
        with self.assertRaises(ValueError):send('beginUpload',book=self.book,name='large.txt',size=1024**4+1)
        other=send('beginUpload',book=self.book,name='large.txt',size=70*1024**2)['upload']
        self.assertTrue(send('abortUpload',upload=other)['cancelled'])

    def test_upload_can_wait_for_space_or_cancel_without_another_copy(self):
        lib=self.run_library()
        send=lambda op,**args:lib.call(self.workspace,dict(op=op,**args))
        raw='浅湾灯标'.encode()
        def ready():
            token=send('beginUpload',book=self.book,name='泊位.txt',size=len(raw))['upload']
            send('appendUpload',upload=token,offset=0,data=base64.b64encode(raw).decode())
            return token
        with patch.object(lib.pending,'full',return_value=True):
            token=ready()
            for _ in range(2):
                self.assertEqual(send('endUpload',upload=token,waitForSlot=True),{'waiting':True})
            self.assertEqual((lib.store.staging/token).read_bytes(),raw)
            with self.assertRaisesRegex(ValueError,'队列已满'):
                send('endUpload',upload=token)
            other=ready()
            self.assertTrue(send('endUpload',upload=other,waitForSlot=True)['waiting'])
            send('abortUpload',upload=other)
            self.assertFalse((lib.store.staging/other).exists())
        receipt=send('endUpload',upload=token,waitForSlot=True)
        lib.pending.join()
        self.assertEqual(lib.job(receipt['job'])['state'],'completed')
        with self.assertRaises(ValueError):send('endUpload',upload=token,waitForSlot=True)
        self.assertFalse((lib.store.staging/token).exists())

    def test_folder_past_512_has_ordered_complete_receipts_and_cleanup(self):
        lib=self.run_library()
        folder=Path(self.workspace.root)/'coast'
        folder.mkdir()
        for i in range(513):
            (folder/f'{i:04d}.txt').write_text(f'红色泊位编号 {i}。',encoding='utf8')
        for i in range(28):
            (folder/f'a{i:04d}.txt').write_bytes((folder/'0512.txt').read_bytes())
        for i in range(13):
            (folder/f'b{i:04d}.docx').write_bytes(b'invalid')
        (folder/'.secret.txt').write_bytes(b'private')
        job=lib.submit(self.book,{'paths':['coast','coast/0002.txt']},self.workspace)
        self.assertTrue(job.finished.wait(90))
        self.assertEqual((job.state,job.done,job.total,job.detail['saved']),('partial',554,554,513))
        self.assertLessEqual(len(job.detail['items']),40)
        offset=0
        items=[]
        errors=[]
        skips=[]
        while True:
            report=lib.call(self.workspace,{'op':'job','job':job.id,'offset':offset})
            detail=report['detail']
            items.extend(detail['items'])
            errors.extend(detail['errors'])
            skips.extend(detail['duplicates'])
            if 'nextOffset' not in report:break
            self.assertGreater(report['nextOffset'],offset)
            offset=report['nextOffset']
        self.assertEqual([i['title'] for i in items],[f'{n:04d}' for n in range(513)])
        self.assertEqual(len(errors),13)
        self.assertEqual(len(skips),28)
        self.assertEqual({row['id'] for row in skips},{items[-1]['id']})
        self.assertEqual(len(lib.store.list(self.book)['sources']),514)
        with self.assertRaises(ValueError):lib.job(job.id,offset=-1)
        lib.call(self.workspace,{'op':'dismiss','job':job.id})
        with lib.store.db() as db:
            self.assertFalse(db.execute('SELECT 1 FROM job_entries WHERE job=?',(job.id,)).fetchone())
        self.assertEqual(len(lib.store.list(self.book)['sources']),514)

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
            status=tools.call(active,'knowledge_search',{'book':'原稿'},lambda:active)
            self.assertEqual(status['state'],'select_sources')
            self.assertEqual(status['sources'],[])
            with self.assertRaises(ValueError):
                tools.call(active,'knowledge_search',{'book':'原稿','query':'原文'},lambda:active)
            with self.assertRaises(ValueError):
                tools.call(active,'knowledge_search',{'book':'雾港'},lambda:active)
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

    def test_collection_receipts_respect_the_same_chapters_as_follow_up_reads(self):
        lib=self.run_library()
        owner=SimpleNamespace(knowledge=lib,data_root=self.root,workspace=self.workspace)
        active=SimpleNamespace(native_owner=owner,runtime_context={'sessionId':'receipts','permission':'workspace-write'},
                               remote_client=False,cancelled=Event())
        lib.store.bind(self.workspace.root,'receipts',self.book,start=1,end=3)
        tools.prepare(active,'导入文档和笔记，只读第三章。')
        self.addCleanup(tools.release,active)
        def call(tool,**args):return tools.call(active,tool,args,lambda:active)
        def verify(row):
            self.assertEqual((row['chapter'],row['refKind']),(3,'section-start'))
            read=call('knowledge_read',ref=row['ref'])
            self.assertEqual([r['chapter'] for r in read['items']],[3])
        work=Path(self.workspace.root)
        (work/'海岸.jsonl').write_text('{"chapter":1,"text":"早晨"}\n{"chapter":3,"text":"正午"}',encoding='utf8')
        (work/'海岸副本.jsonl').write_bytes((work/'海岸.jsonl').read_bytes())
        (work/'序言.md').write_text('第一章\n沿海岸前行。',encoding='utf8')
        paths=['海岸.jsonl','海岸副本.jsonl','序言.md']
        for saved in (1,0):
            report=call('knowledge_collect',paths=paths)
            self.assertEqual(report,call('knowledge_search',job=report['job']))
            self.assertEqual((report['saved'],len(report['items']),len(report['duplicates'])),(saved,1,2-saved))
            self.assertNotIn('序言',str(report))
            for row in report['items']+report['duplicates']:verify(row)
        note=call('knowledge_collect',name='观潮',note='第一章\n月初。\n第三章\n月末。')
        verify(note)
        hidden=call('knowledge_collect',name='越界附记',note='第一章\n清晨。')
        self.assertNotIn('越界附记',str(hidden))
        for key in ('id','cid','ref'):self.assertNotIn(key,hidden)
        active.browser_research=True
        page=dict(title='游记',url='https://example.org/coast',body='第一章\n出发。\n第三章\n归航。')
        with patch('knowledge.browser.view',return_value=page):
            verify(call('knowledge_collect',browserUrl=page['url']))

    def test_chapter_receipt_counts_the_original_even_with_same_batch_repost(self):
        from knowledge import web
        lib=self.run_library()
        owner=SimpleNamespace(knowledge=lib,data_root=self.root,workspace=self.workspace)
        active=SimpleNamespace(native_owner=owner,runtime_context={'sessionId':'reposts','permission':'read-only'},
                               remote_client=False,cancelled=Event())
        lib.store.bind(self.workspace.root,'reposts',self.book,start=3,end=3)
        tools.prepare(active,'查看导入结果')
        self.addCleanup(tools.release,active)
        a,b='https://archive.example.org/port','https://journal.example.net/reprint'
        text=('傍晚潮水从河口涌入，岸边的木船顺着缆绳缓缓浮了起来。'
              '守塔人在第三层台阶放下灯盏，回身确认船尾的货箱已经逐一清点过，才把钥匙交给巡夜人。')
        def page(url,tag):
            data=f'<title>第三章 港湾</title><{tag}><p>{text}</p></{tag}>'.encode()
            return web.Page(url,data,'html','utf-8','2026-01-01','')
        pages={a:page(a,'article'),b:page(b,'main')}
        with patch.object(web,'fetch',side_effect=AssertionError('unexpected network access')) as fetch:
            job=lib.submit(self.book,{'urls':[a,b]},reviewed=pages)
            self.assertTrue(job.finished.wait(10))
            fetch.assert_not_called()
        raw=lib.job(job.id)['detail']
        self.assertEqual(raw['duplicates'][0]['reason'],'same-text')
        result=tools.call(active,'knowledge_search',dict(job=job.id),lambda:active)
        self.assertEqual((result['saved'],len(result['items']),len(result['duplicates'])),(1,1,1))
        self.assertEqual(result['items'][0]['chapter'],3)
        self.assertEqual(result['items'][0]['ref'],result['duplicates'][0]['ref'])

    def test_source_pages_advance_only_while_visible_rows_remain(self):
        lib=self.run_library()
        owner=SimpleNamespace(knowledge=lib,data_root=self.root,workspace=self.workspace)
        active=SimpleNamespace(native_owner=owner,runtime_context={'sessionId':'pages','permission':'read-only'},
                               remote_client=False,cancelled=Event())
        visible=[self.source]
        for i in range(81):
            body=f'第{1 if i==40 else 3}章\n第{i}处泊位。'
            item=lib.store.ingest(self.book,body.encode(),f'泊位{i}.md')
            if i!=40:visible.append(item['id'])
        lib.store.bind(self.workspace.root,'pages',self.book)
        tools.prepare(active,'查看来源目录')
        self.addCleanup(tools.release,active)
        for args in ({},dict(start=3,end=3)):
            def search(offset):return tools.call(active,'knowledge_search',dict(args,offset=offset),lambda:active)
            first=search(0)
            self.assertEqual(first['nextOffset'],80)
            last=search(first['nextOffset'])
            self.assertNotIn('nextOffset',last)
            ids=[row['id'] for row in first['sources']+last['sources']]
            self.assertEqual(len(set(ids)),first['total'])
            self.assertEqual(len(ids),81 if args else 82)
            if args:self.assertEqual(ids,visible)
            self.assertNotIn('nextOffset',search(first['total']-80))
        miss=tools.call(active,'knowledge_search',dict(query='不存在的标记',mode='quote',start=2,end=2),lambda:active)
        self.assertNotIn('sourceGuide',miss)
        with self.assertRaises(ValueError):tools.call(active,'knowledge_search',dict(start=4,end=3),lambda:active)

        # The shelf chooser advertises the same cursor with a 100-book page.
        browse=SimpleNamespace(native_owner=owner,runtime_context={'sessionId':'shelves','permission':'read-only'},
                               remote_client=False,cancelled=Event())
        tools.prepare(browse,'列出全部知识库')
        self.addCleanup(tools.release,browse)
        books=[{'name':f'资料{i}'} for i in range(101)]
        with patch.object(lib.store,'list',return_value={'books':books}):
            first=tools.call(browse,'knowledge_search',{},lambda:browse)
            last=tools.call(browse,'knowledge_search',dict(offset=first['nextOffset']),lambda:browse)
            self.assertEqual(first['books']+last['books'],books)
            self.assertNotIn('nextOffset',last)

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
