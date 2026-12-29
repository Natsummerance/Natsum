"""Real SQLite / disk regressions, isolated from user data and model runtimes."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import corpus, corpus_quotes, corpus_search, study
from knowledge.store import Store


def chapters(count=38):
    return '\n'.join(f'# 第{i}章 入港\n潮水在港口退去。船名 vessel{i}。' for i in range(1,count+1)).encode()


class Chopped:
    def __init__(self,data):self.stream=io.BytesIO(data)
    def read(self,n):
        if not 0<n<=corpus.BLOCK_BYTES:raise AssertionError('unbounded read')
        return self.stream.read(min(n,13))


class LargeCorpus(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=Store(self.root,SimpleNamespace(name=None))
        self.book=self.store.create('甲')['id']

    def ingest(self,raw=None,name='旅行.MD',**kwargs):
        data=chapters() if raw is None else raw
        kwargs.setdefault('shard_bytes',1)
        return self.store.ingest_stream(self.book,Chopped(data),name,size=len(data),**kwargs)

    def test_routing_reopen_citation_and_cross_shard_window(self):
        first=self.ingest()
        self.assertEqual(first['shards'],38)
        info=self.store.list(self.book)['sources'][0]
        self.assertEqual(info['ref'],first['ref'])
        self.assertEqual(info['bytes'],len(chapters()))
        self.assertTrue(info['sharded'])
        self.assertEqual(info['indexed'],0)
        with self.store.db() as db:
            self.assertFalse(db.execute('SELECT 1 FROM chunks').fetchone())
            self.assertFalse(db.execute('SELECT 1 FROM vectors').fetchone())
        again=Store(self.root,SimpleNamespace(name=None))
        found=again.search(self.book,'vessel29',mode='quote')
        self.assertEqual(found['corpus']['shardsOpened'],1)
        row=found['items'][0]
        self.assertEqual((row['seq'],row['chapter'],row['line']),(28,29,58))
        original=again.read(ref=row['ref'],source=first['id'],book=self.book,before=2,after=2)
        self.assertEqual([r['chapter'] for r in original['items']],[27,28,29,30,31])
        self.assertEqual(original['items'][2],row)
        self.assertEqual(again.read(first['id'])['cid'],first['cid'])
        self.assertEqual(again.outline(self.book,first['id'],offset=28,limit=1)[0]['cid'],row['cid'])
        self.assertEqual(again.search(self.book,'vessel29',end=28)['items'],[])
        self.assertLessEqual(again.search(self.book,'港口')['corpus']['shardsOpened'],corpus_search.MAX_ROUTES)
        forged=row['cid'][:16]+'ffffffff'
        with self.assertRaises(ValueError):again.read(forged)
        with self.assertRaises(ValueError):again.read(source=first['id'],seq=38)

    def test_mixed_ranking_source_scope_and_cross_session_binding(self):
        one=self.ingest()
        old=self.store.ingest(self.book,'船名 bluecurrant，停靠码头。'.encode(),'摘录.txt')
        other=self.store.create('乙')['id']
        outside=self.store.ingest_stream(other,Chopped(chapters()),'同版.txt')
        self.assertNotEqual(one['id'],outside['id'])
        results=self.store.search(self.book,'bluecurrant vessel32',questions=['bluecurrant','vessel32'])
        self.assertEqual({r['source'] for r in results['items']},{one['id'],old['id']})
        self.assertEqual(self.store.search(self.book,'vessel32',sources=[old['id']])['items'],[])
        self.assertEqual(self.store.search(self.book,'bluecurrant',sources=[one['id']])['items'],[])
        with self.assertRaises(ValueError):self.store.read(one['cid'],sources=[old['id']])
        with self.assertRaises(ValueError):self.store.read(one['cid'],book=other)
        with self.assertRaises(ValueError):self.store.read(one['cid'],source=old['id'])
        with self.assertRaises(ValueError):self.store.outline(other,one['id'])
        with self.assertRaises(ValueError):self.store.sample(self.book,sources=[outside['id']])
        with self.assertRaises(ValueError):self.store.search(other,'港口',sources=[one['id']])
        self.store.bind(self.root,'new-session',self.book,[one['id']])
        fresh=Store(self.root,SimpleNamespace(name=None))
        active=fresh.selection(self.root,'new-session')
        self.assertEqual(fresh.search(active['book'],'vessel19',sources=active['sources'])['items'][0]['chapter'],19)
        self.assertIsNone(fresh.selection(self.root,'unrelated'))
        sampled=fresh.sample(self.book,limit=5)
        self.assertEqual({r['source'] for r in sampled},{one['id'],old['id']})
        self.assertEqual(fresh.search(self.book,'文风',mode='style')['style']['sampledSources'],2)

    def test_chapter_rules_section_bounds_and_non_contiguous_chapters(self):
        raw=('序言\n引言正文。\n第一回\n--------------\n花开西岭山 叶落东坡村\n'
             '第一回中既提到一枚青铜印\n第三回说过此事．\n'
             '第三回 归程\n第三回的正文在此。serialflag\n# 附录\n解密。').encode('utf-8-sig')
        item=self.ingest(raw)
        toc=self.store.outline(self.book,item['id'])
        self.assertEqual([(r['section'],r['chapter']) for r in toc],[(1,0),(2,1),(3,3),(4,3)])
        self.assertEqual(toc[1]['heading'],'第一回 花开西岭山 叶落东坡村')
        self.assertIn('第一回中既',self.store.read(toc[1]['cid'],before=0)['items'][0]['body'])
        self.assertFalse(self.store.search(self.book,'serialflag',section_end=2)['items'])
        self.assertFalse(self.store.search(self.book,'serialflag',start=3,section_start=4)['items'])
        self.assertEqual(self.store.search(self.book,'serialflag',start=3,section_end=3)['items'][0]['chapter'],3)
        self.assertEqual([r['section'] for r in self.store.sample(self.book,start=3,section_start=4)],[4])
        plain=self.store.ingest(self.book,'# 一\nabc\n# 二\ndef\n'.encode(),'小书.md')
        self.assertFalse(self.store.search(self.book,'def',sources=[plain['id']],section_end=1)['items'])
        self.assertEqual(self.store.sample(self.book,sources=[plain['id']],section_start=2)[0]['body'],'def')
        with self.assertRaises(ValueError):self.store.search(self.book,'x',section_start=3,section_end=1)

    def test_sparse_numbered_routes_count_only_true_section_intersections(self):
        # Matching words in records from chapters 1 and 32 make each of the
        # first 66 shards look eligible, beyond both lexical and quote limits.
        numbers=[1,32]*66+[2]
        raw='\n'.join(json.dumps({'text':'harbor','chapter':n}) for n in numbers).encode()
        src=self.ingest(raw,'parts.jsonl',shard_bytes=12)
        self.assertEqual(src['shards'],67)
        for mode in ('answer','quote'):
            for end in (2,3,31):
                result=self.store.search(self.book,'harbor',mode=mode,start=2,end=end,neural=False)
                self.assertEqual([r['seq'] for r in result['items']],[132])
                self.assertEqual(result['corpus']['shardsOpened'],1)
                self.assertFalse(result['corpus']['truncated'])
            empty=self.store.search(self.book,'harbor',mode=mode,start=2,end=2,section_end=132)
            self.assertFalse(empty['items'])
            self.assertEqual(empty['corpus']['shardsOpened'],0)
        # One extreme is a real witness only if it survives the section cut.
        for opts in (dict(start=32,section_end=1),dict(end=1,section_start=2,section_end=2),dict(start=3,end=31)):
            self.assertEqual(self.store.search(self.book,'harbor',**opts)['corpus']['shardsOpened'],0)
        with self.store.db() as db:
            routes=corpus_search._routes(self.store,db,self.book,[src['id']],(2,2,None,None),[],1)
            self.assertEqual([r['first_seq'] for r in routes],[132])
            with self.assertRaises(InterruptedError):
                corpus_search._routes(self.store,db,self.book,[],(2,2,None,None),[],1,cancel=lambda:True)

    def test_interior_balanced_samples_for_both_stores(self):
        body='\n'.join(f'第{n}章\n'+'\n'.join(f'page{i} '+('柳树枝梢，'*102)+'。' for i in range(12))
                       for n in range(1,121))
        streamed=self.ingest(body.encode(),shard_bytes=500000)
        normal=self.store.ingest(self.book,(body+'\n结尾。').encode(),'另一本.md')
        for src in [streamed,normal]:
            rows=self.store.sample(self.book,sources=[src['id']],limit=160)
            self.assertEqual(len(rows),160)
            self.assertEqual(len({r['section'] for r in rows}),120)
            self.assertEqual((rows[0]['seq'],rows[-1]['seq']),(0,src['segments']-1))
            self.assertEqual(len({r['cid'] for r in rows}),160)
            self.assertGreater(sum(0<r['seq']%12<11 for r in rows),100)
            repeat=self.store.sample(self.book,sources=[src['id']],limit=160)
            self.assertEqual(rows,repeat)

    def test_jsonlines_metadata_utf8_and_no_unbounded_reads(self):
        records=[{'text':'野鹤穿行','author':'南北','url':'https://example.test','id':42},
                 {'body':'hello bluebell','chapter':9,'title':'题目'},'第三条记载']
        raw=('\n\n'.join(json.dumps(item,ensure_ascii=False) for item in records)).encode('utf-8-sig')
        self.assertTrue(corpus.should_stream('A.NDJSON',1))
        self.assertTrue(corpus.should_stream('A.txt',corpus.STREAM_THRESHOLD))
        self.assertFalse(corpus.should_stream('A.pdf',corpus.STREAM_THRESHOLD))
        src=self.ingest(raw,'记录.NDJSON')
        rows=self.store.read(src['id'],after=2)['items']
        self.assertEqual([r['line'] for r in rows],[1,3,5])
        self.assertEqual(rows[0]['metadata']['id'],'42')
        self.assertEqual(rows[1]['chapter'],9)
        self.assertEqual(rows[2]['body'],records[2])
        self.assertEqual(self.store.search(self.book,'野鹤')['items'][0]['metadata'],rows[0]['metadata'])
        self.assertEqual(self.store.search(self.book,'南北')['items'][0]['cid'],rows[0]['cid'])
        self.assertFalse(self.store.search(self.book,'南北',mode='quote')['items'])
        self.assertEqual(self.store.sample(self.book,limit=3)[1]['metadata']['title'],'题目')
        self.assertTrue(self.store.ingest(self.book,raw,'other.jsonl')['duplicate'])
        long='甲乙丙丁🚢'*34000
        doc=self.ingest(long.encode(),name='long.txt',shard_bytes=50000)
        self.assertEqual(doc['chars'],len(long))
        self.assertEqual(doc['sections'],1)
        self.assertEqual(self.store.outline(self.book,doc['id'])[0]['segments'],doc['segments'])

    def test_chapter_locator_preserves_relevant_shard_among_question_text(self):
        noise=['请问船在第几回靠岸，下一回讲什么？']*26
        raw='\n'.join(json.dumps(t,ensure_ascii=False) for t in [*noise,'守夜人推窗，认出松林归舟的影子。'])
        salt=self.ingest(raw.encode(),'events.jsonl')
        for prompt in ('松林归舟','请问松林归舟是在哪一回？'):
            found=self.store.search(self.book,prompt,sources=[salt['id']],mode='answer',limit=2)
            self.assertEqual(found['items'][0]['seq'],len(noise))

    def test_literal_survives_frequent_disconnected_terms(self):
        rows=['north and south, east and west. 北岸、岸灯、灯台。']*42
        rows.append('运输员把信从北岸灯台寄出。The operator requested north east and then signed off for the night.')
        raw='\n'.join(json.dumps(r,ensure_ascii=False) for r in rows).encode()
        self.ingest(raw,'notes.jsonl',shard_bytes=1024**2)
        for phrase in ('north east','北岸灯台'):
            result=self.store.search(self.book,phrase,mode='quote')
            self.assertEqual([r['seq'] for r in result['items']],[42])
            self.assertFalse(self.store.search(self.book,phrase,mode='quote',section_end=42)['items'])

    def test_exact_phrase_uses_a_bounded_positional_pass_beyond_lexical_routes(self):
        target='An evening message directed the pilot north east near the island.'
        def ingest(count,name):
            raw='\n'.join(json.dumps(r) for r in ['north to the west and east']*count+[target])
            return self.ingest(raw.encode(),name)
        def find(source,**opts):
            return self.store.search(self.book,'north east',sources=[source['id']],mode='quote',**opts)
        first=ingest(25,'first.jsonl')
        result=find(first)
        self.assertEqual([r['seq'] for r in result['items']],[25])
        self.assertFalse(result['corpus']['truncated'])
        self.assertFalse(find(first,section_end=25)['items'])
        self.assertEqual(find(first,section_start=26)['corpus']['shardsOpened'],1)
        late=ingest(corpus_quotes.MAX_ROUTES+3,'late.jsonl')
        cut=find(late)
        self.assertTrue(cut['partial'])
        self.assertTrue(cut['corpus']['truncated'])
        self.assertLessEqual(cut['corpus']['shardsOpened'],corpus_quotes.MAX_ROUTES)
        self.assertLessEqual(cut['corpus']['literalChecks'],corpus_quotes.MAX_ROWS)
        narrow=find(late,section_start=late['sections'])
        self.assertEqual(narrow['items'][0]['body'],target)
        self.assertFalse(narrow['corpus']['truncated'])
        calls=0
        def stop():
            nonlocal calls
            calls+=1
            return calls>=8
        with self.assertRaises(InterruptedError):find(late,cancel=stop)

    def test_exact_route_intersects_separate_frequent_terms_before_budget(self):
        distractors=['north']*corpus_quotes.MAX_ROUTES+['east']*corpus_quotes.MAX_ROUTES
        target='An evening message directed the pilot north east near the island.'
        raw='\n'.join(json.dumps(t) for t in distractors+[target])
        self.ingest(raw.encode(),'separate.jsonl')
        result=self.store.search(self.book,'north east',mode='quote')
        self.assertEqual([r['body'] for r in result['items']],[target])
        self.assertEqual(result['corpus']['shardsOpened'],1)
        self.assertFalse(result['corpus']['truncated'])

    def test_unrelated_pack_preserves_ordinary_quote_below_lexical_cutoff(self):
        target='An evening message directed the pilot north east near the island.'
        data='\n'.join(f'# item{i}\n{r}' for i,r in enumerate(['north to the west and east']*150+[target]))
        ordinary=self.store.ingest(self.book,data.encode(),'ordinary.md')
        def exact(**opts):return self.store.search(self.book,'north east',mode='quote',**opts)
        expected=exact()['items']
        self.assertEqual([r['seq'] for r in expected],[150])
        other=self.ingest(b'{"text":"unrelated"}','other.jsonl')
        self.assertEqual(exact()['items'],expected)
        self.assertEqual(exact(sources=[ordinary['id']])['items'],expected)
        self.assertFalse(exact(sources=[other['id']])['items'])
        self.assertFalse(exact(section_end=150)['items'])
        self.assertEqual(self.store.search(self.book,'north east')['items'][0]['cid'],expected[0]['cid'])

    def test_ordinary_tail_can_be_found_when_common_postings_exceed_window(self):
        rows=['north to the west and east']*(corpus_quotes.PLAIN_WINDOW*2+30)
        rows.append('A message directed the pilot north to east near the island.')
        data='\n'.join(f'# item{i}\n{r}' for i,r in enumerate(rows))
        self.store.ingest(self.book,data.encode(),'long.md')
        self.ingest(b'"unrelated"','other.jsonl')
        for mode in ('auto','quote'):
            result=self.store.search(self.book,'north to east',mode=mode,limit=1)
            self.assertEqual(result['items'][0]['seq'],len(rows)-1)
            self.assertTrue(result['partial'])
            self.assertLessEqual(result['corpus']['literalChecks'],2*corpus_quotes.PLAIN_WINDOW)
        self.assertFalse(self.store.search(self.book,'north to east',section_end=len(rows)-1,mode='quote')['items'])

    def test_crossing_quotes_reference_real_neighbors_and_offsets(self):
        text='甲'*759+'铜火漆'+'乙'*180
        for raw,name,size in [(text.encode(),'cut.txt',1),
                            (json.dumps({'content':text,'id':'a'}).encode(),'long.jsonl',100000)]:
            src=self.ingest(raw,name,shard_bytes=size)
            def search(**opts):return self.store.search(self.book,'铜火漆',sources=[src['id']],**opts)
            result=search(mode='quote')
            self.assertIn('adjacent',result['methods'])
            self.assertEqual(result['corpus']['candidates'],2)
            rows=result['items']
            self.assertEqual([r['seq'] for r in rows],[0,1])
            span=rows[0]['quoteSpan']
            self.assertEqual(span['text'],'铜火漆')
            pieces=[]
            for row,part in zip(rows,span['parts']):
                original=self.store.read(ref=part['ref'],source=src['id'],book=self.book,before=0,after=0)['items'][0]
                self.assertEqual((part['cid'],row['body']),(original['cid'],original['body']))
                self.assertEqual(row['match'],[part['start'],part['end']])
                self.assertEqual(row['quoteSpan'],span)
                pieces.append(row['body'][part['start']:part['end']])
            self.assertEqual(pieces,['铜','火漆'])
            for mode in ('auto','quote'):
                brief=search(limit=1,mode=mode)['items']
                self.assertEqual(len(brief),1)
                self.assertEqual(brief[0]['quoteSpan'],span)

    def test_crossing_quotes_keep_separators_and_obey_chapter_boundaries(self):
        real=self.ingest(('甲'*750+' north east'+'乙'*180).encode(),'space.txt')
        self.ingest(b'"north"\n"east"','records.jsonl')
        self.ingest(b'# first\nnorth\n# second\neast','nested.md')
        for query in ('northeast','north\neast'):
            self.assertFalse(self.store.search(self.book,query,mode='quote')['items'])
        matches=self.store.search(self.book,'north east',mode='quote')['items']
        self.assertEqual([r['source'] for r in matches],[real['id'],real['id']])
        self.assertEqual(matches[0]['quoteSpan']['text'],'north east')
        self.assertFalse(self.store.search(self.book,'north east',mode='quote',section_start=2)['items'])

    def test_validation_rollback_capacity_and_cancellation(self):
        src=self.ingest(chapters(3))
        for raw,kind in ((b'bad\xff','txt'),(b'\0abc','txt'),(b'\n \t','md'),(b'{"foo":"no body"}','jsonl'),
                          (b'"a"\ninvalid','jsonl'),(b'abc','pdf')):
            with self.subTest(kind=kind,raw=raw):
                with self.assertRaises(ValueError):self.ingest(raw,'bad.'+kind,replace=src['id'])
        with self.assertRaises(ValueError):self.ingest(max_bytes=5)
        with self.assertRaises(ValueError):self.store.ingest_stream(self.book,Chopped(chapters()),'abc.txt',max_bytes=10)
        with self.assertRaises(ValueError):self.store.ingest_stream(self.book,Chopped(b'hi'),'abc.txt',size=4)
        with patch.object(corpus.shutil,'disk_usage',return_value=SimpleNamespace(free=3)):
            with self.assertRaisesRegex(ValueError,'空间'):self.ingest()
        stop=False
        def progress(done,total):
            nonlocal stop
            if done==total:stop=True
        with self.assertRaises(InterruptedError):
            self.ingest(chapters(5),replace=src['id'],progress=progress,cancel=lambda:stop)
        self.assertEqual(self.store.read(src['cid'])['focus'],0)
        self.assertEqual(len(list(self.store.corpus.iterdir())),1)
        calls=0
        def cancelled():
            nonlocal calls
            calls+=1
            return calls>=5
        with self.assertRaises(InterruptedError):self.store.search(self.book,'港口',cancel=cancelled)
        with self.assertRaises(InterruptedError):self.store.sample(self.book,cancel=lambda:True)
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM corpus_packs').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count(*) FROM corpus_ranges').fetchone()[0],3)

    def test_idempotent_parallel_import_replacements_and_retirement(self):
        barrier=Barrier(2)
        def concurrent(_):
            return self.ingest(chapters(4),progress=lambda *_:barrier.wait(timeout=10))
        with ThreadPoolExecutor(max_workers=2) as pool:
            first,second=pool.map(concurrent,range(2))
        self.assertNotEqual(first['duplicate'],second['duplicate'])
        self.assertEqual(first['cid'],second['cid'])
        self.assertEqual(len(list(self.store.corpus.iterdir())),1)
        source=first['id']
        self.store.bind(self.root,'bound',self.book,[source])
        new=self.ingest(chapters(3),replace=source)
        with self.assertRaises(ValueError):self.store.read(first['cid'])
        self.assertFalse(self.store.search(self.book,'vessel4')['items'])
        with corpus.reading(self.store):
            ordinary=self.store.ingest(self.book,b'replacement','new.txt',replace=source)
            self.assertEqual(len(list(self.store.corpus.iterdir())),1)
            self.assertEqual(self.store.read(ordinary['cid'])['items'][0]['body'],'replacement')
        self.assertFalse(list(self.store.corpus.iterdir()))
        with self.assertRaises(ValueError):self.store.read(new['cid'])
        self.ingest(chapters(5),replace=source)
        self.assertEqual(self.store.selection(self.root,'bound')['sources'],[source])
        self.assertEqual(self.store.remove(self.book,source),{'removed':1})
        self.assertIsNone(self.store.selection(self.root,'bound'))
        self.assertFalse(list(self.store.files.iterdir()))
        self.assertFalse(list(self.store.corpus.iterdir()))

    def test_interrupted_pack_recovery_and_foreign_file_protection(self):
        with patch.object(corpus,'retire',return_value=None):
            with self.assertRaises(InterruptedError):
                self.ingest(chapters(3),progress=lambda *_:(_ for _ in ()).throw(InterruptedError()))
        self.assertEqual(self.store.list(self.book)['sources'],[])
        self.assertFalse(self.store.search(self.book,'港口')['items'])
        orphan=next(self.store.corpus.iterdir())
        foreign=self.store.corpus/('pack-'+'f'*32)
        foreign.mkdir()
        (foreign/'original').write_bytes(b'unowned')
        reopened=Store(self.root,SimpleNamespace(name=None))
        self.assertFalse(orphan.exists())
        self.assertEqual((foreign/'original').read_bytes(),b'unowned')
        with reopened.db() as db:
            self.assertFalse(db.execute('SELECT 1 FROM corpus_ranges').fetchone())

    def test_same_file_refresh_repairs_missing_shard_without_redirecting_old_cids(self):
        raw=chapters(4)
        src=self.ingest(raw)
        duplicate=self.ingest(raw,replace=src['id'])
        self.assertTrue(duplicate['duplicate'])
        self.assertEqual(duplicate['cid'],src['cid'])
        folder=next(self.store.corpus.iterdir())
        (folder/(src['cid'][:16]+'.sqlite3')).unlink()
        with self.assertRaisesRegex(ValueError,'分片'):self.store.read(src['cid'])
        repaired=self.ingest(raw,replace=src['id'])
        self.assertFalse(repaired['duplicate'])
        self.assertEqual(repaired['id'],src['id'])
        self.assertNotEqual(repaired['cid'],src['cid'])
        self.assertEqual(next(self.store.files.iterdir()).read_bytes(),raw)
        self.assertIn('vessel1',self.store.read(repaired['cid'])['items'][0]['body'])
        with self.assertRaises(ValueError):self.store.read(src['cid'])

    def test_missing_or_corrupt_match_does_not_hide_healthy_lexical_hits(self):
        damaged=self.ingest(b'"harbor damaged"','bad.jsonl')
        path=next(self.store.corpus.iterdir())/(damaged['cid'][:16]+'.sqlite3')
        healthy=self.ingest(b'"harbor healthy"','good.jsonl')
        ordinary=self.store.ingest(self.book,b'harbor ordinary','notes.txt')
        expected={healthy['id'],ordinary['id']}
        for action in (lambda:path.write_bytes(b'not a valid database'),path.unlink):
            action()
            for mode in ('answer','quote','overview','style'):
                with self.subTest(mode=mode,exists=path.exists()):
                    result=self.store.search(self.book,'harbor',mode=mode)
                    self.assertTrue(result['degraded'])
                    self.assertTrue(result['partial'])
                    self.assertTrue(result['corpus']['missing'])
                    self.assertEqual({r['source'] for r in result['items']},expected)
            scoped=self.store.search(self.book,'harbor',mode='quote',sources=list(expected))
            self.assertFalse(scoped.get('partial'))
            with self.assertRaises(corpus.ShardUnavailable):self.store.read(damaged['cid'])
            with self.assertRaises(corpus.ShardUnavailable):self.store.sample(self.book)
        other=self.store.create('其余')['id']
        with self.assertRaisesRegex(ValueError,'所选来源'):
            self.store.search(other,'harbor',sources=[damaged['id']])
        with self.assertRaisesRegex(ValueError,'结束章节'):
            self.store.search(self.book,'harbor',section_start=2,section_end=1)

    def test_study_partial_across_damaged_and_intact_sources(self):
        damaged=self.ingest(b'"harbor damaged"','bad.jsonl')
        path=next(self.store.corpus.iterdir())/(damaged['cid'][:16]+'.sqlite3')
        healthy=self.ingest(b'"harbor healthy"','good.jsonl')
        ordinary=self.store.ingest(self.book,b'harbor ordinary','notes.txt')
        path.unlink()
        for mode in ('style','explore'):
            with self.subTest(mode=mode):
                draft='harbor healthy' if mode=='style' else ''
                result=study.search(self.store,self.book,'harbor',mode=mode,draft=draft)
                self.assertTrue(result['corpus']['missing'])
                self.assertTrue(result['degraded'] and result['partial'])
                self.assertEqual({r['source'] for r in result['items']},{ordinary['id'],healthy['id']})
                field='craft' if draft else 'synthesis'
                self.assertIn(field,result)
                self.assertNotIn('damaged',str(result[field]))
                if draft:self.assertEqual(result[field]['sampledSections'],2)
        # A missing shard in a source outside the selection has no effect.
        scoped=study.search(self.store,self.book,'harbor',mode='style',sources=[healthy['id']])
        self.assertFalse(scoped.get('partial'))
        self.assertEqual(scoped['craft']['sampledSections'],1)
        with self.assertRaises(corpus.ShardUnavailable):self.store.sample(self.book)
        with self.assertRaises(InterruptedError):
            study.search(self.store,self.book,'harbor',mode='style',cancel=lambda:True)

    def test_missing_left_neighbor_cannot_fabricate_a_crossing_quote(self):
        damaged=self.ingest(('甲'*759+'铜火漆'+'乙'*180).encode(),'cut.txt')
        path=next(self.store.corpus.iterdir())/(damaged['cid'][:16]+'.sqlite3')
        ordinary=self.store.ingest(self.book,'另一处铜火漆。'.encode(),'note.md')
        path.unlink()
        result=self.store.search(self.book,'铜火漆',mode='quote')
        self.assertTrue(result['corpus']['missing'])
        self.assertEqual([row['cid'] for row in result['items']],[ordinary['cid']])
        self.assertNotIn('quoteSpan',result['items'][0])

    def test_fallback_term_index_survives_fts_runtime_upgrade(self):
        class Basic(sqlite3.Connection):
            def execute(self,sql,*args):
                if 'temp.kb_test' in sql:raise sqlite3.OperationalError('no such module: fts5')
                return super().execute(sql,*args)
        real=sqlite3.connect
        with patch('sqlite3.connect',lambda *args,**kwargs:real(*args,**kwargs,factory=Basic)):
            self.store=Store(self.root,SimpleNamespace(name=None))
            source=self.ingest(chapters(3))
            found=self.store.search(self.book,'vessel3')
            self.assertIn('terms',found['methods'])
            self.assertEqual(found['items'][0]['source'],source['id'])
            raw='\n'.join(json.dumps({'text':'runner','chapter':n}) for n in [1,4]*14+[2]).encode()
            self.ingest(raw,'parts.ndjson',shard_bytes=12)
            self.assertEqual(self.store.search(self.book,'runner',start=2,end=2)['items'][0]['seq'],28)
            self.ingest(('甲'*759+'铜火漆'+'乙'*180).encode(),'cut.txt')
            self.assertEqual(self.store.search(self.book,'铜火漆',mode='quote')['items'][0]['quoteSpan']['text'],'铜火漆')
        again=Store(self.root,SimpleNamespace(name=None))
        self.assertEqual(again.search(self.book,'vessel3')['items'][0]['cid'],found['items'][0]['cid'])
        self.assertEqual(again.search(self.book,'runner',start=2,end=2)['items'][0]['seq'],28)
        self.assertEqual(again.search(self.book,'铜火漆',mode='quote')['items'][0]['quoteSpan']['text'],'铜火漆')


if __name__=='__main__':unittest.main()
