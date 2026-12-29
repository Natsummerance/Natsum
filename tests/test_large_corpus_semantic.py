"""Disk-backed corpus routing with controlled float vectors, no model or network."""
from __future__ import annotations

from contextlib import contextmanager
import io
import json
import math
from pathlib import Path
import random
import sqlite3
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import corpus,corpus_semantic
from knowledge.neural import QWEN,embed_pending,unit
from knowledge.store import Store


class Encoder:
    name='test-local'
    limit=16
    fail=False
    after=None
    def __init__(self):
        self.embeds=[]
        self.queries=[]

    def embed(self,docs):
        self.embeds.append(len(docs))
        if self.after:
            action,self.after=self.after,None
            action()
        if self.fail or len(docs)>self.limit:raise OSError('busy')
        return [unit([int('harbor' in d),int('orchid' in d),
                      int('harbor' not in d and 'orchid' not in d)]) for d in docs]

    def query(self,text):
        self.queries.append(text)
        if self.fail:raise OSError('offline')
        return unit([int('港口' in text),int('兰花' in text),int('港口' not in text and '兰花' not in text)])

    def rerank(self,text,docs):return None


class CorpusSemantic(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.encoder=Encoder()
        self.store=Store(self.root,self.encoder)
        self.book=self.store.create('小说')['id']

    def ingest(self,rows,shard_bytes=1,book=None,**kwargs):
        raw='\n'.join(json.dumps(row,ensure_ascii=False) for row in rows).encode()
        return self.store.ingest_stream(book or self.book,io.BytesIO(raw),'stories.jsonl',
                                        shard_bytes=shard_bytes,**kwargs)

    def drain(self,**options):
        for _ in range(500):
            if not embed_pending(self.store,**options):return
        self.fail('index cursor did not advance')

    def count(self,table):
        with self.store.db() as db:return db.execute('SELECT count(*) FROM '+table).fetchone()[0]

    def test_ordinary_tail_seeks_by_encoder_across_reopen_and_scoped_batches(self):
        body='\n'.join(f'# item{i}\nharbor code{i}' for i in range(784)).encode()
        src=self.store.ingest(self.book,body,'bulk.md')
        self.assertEqual(src['segments'],784)
        for source in (None,src['id']):
            self.encoder.name+='-next'
            for _ in range(41):self.assertEqual(embed_pending(self.store,source=source,batch=19),19)
            if not source:self.store=Store(self.root,self.encoder)
            # Count VM operations, independent of machine speed and file cache.
            calls=0
            def tick():
                nonlocal calls
                calls+=1
                return 0
            real=self.store.db
            @contextmanager
            def checked(*args,**kwargs):
                with real(*args,**kwargs) as db:
                    db.set_progress_handler(tick,100)
                    yield db
            with patch.object(self.store,'db',checked):
                self.assertEqual(embed_pending(self.store,source=source,batch=5),5)
                self.assertLess(calls,60)  # Rewalking the previous 779 takes >100 calls.
            self.assertFalse(embed_pending(self.store,source=source))
            # A gap behind the saved cursor must be repaired for this model only.
            with self.store.db(True) as db:
                db.execute('DELETE FROM vectors WHERE idx=8 AND encoder=?',(self.encoder.name,))
            calls=0
            with patch.object(self.store,'db',checked):
                self.assertEqual(embed_pending(self.store,source=source),1)
                self.assertFalse(embed_pending(self.store,source=source))
                self.assertLess(calls,60)
        self.assertEqual(self.count('vectors'),1568)

    def test_scoped_ordinary_work_does_not_skip_earlier_sources_or_replacements(self):
        self.store.ingest(self.book,b'harbor','early.txt')
        late=self.store.ingest(self.book,b'# one\nfirst\n# two\nsecond','late.md')
        self.assertEqual(embed_pending(self.store,source=late['id'],batch=1),1)
        self.assertEqual(embed_pending(self.store,batch=1),1)
        with self.store.db() as db:
            self.assertEqual([r[0] for r in db.execute('SELECT idx FROM vectors ORDER BY idx')],[1,2])
        self.store.ingest(self.book,b'# one\norchid\n# two\ngarden','late.md',replace=late['id'])
        self.assertEqual(embed_pending(self.store,source=late['id']),2)
        self.assertFalse(embed_pending(self.store))
        self.assertEqual(self.count('vectors'),3)

    def test_mixed_multiselect_scope_and_cross_session_zero_lexical_hit(self):
        ordinary=self.store.ingest(self.book,b'orchid garden','garden.md')
        self.assertEqual(embed_pending(self.store),1)
        data=[{'text':f'field {i}','chapter':i+100} for i in range(64)]
        data[47]['text']='harbor signal'
        target=self.ingest(data)
        decoy=self.ingest(['harbor in another country'])
        other=self.store.create('外部')['id']
        self.ingest(['harbor outside selection'],book=other)
        scope=[target['id'],ordinary['id']]
        self.assertEqual(self.store.search(self.book,'兰花',sources=scope)['items'][0]['source'],ordinary['id'])
        self.drain(batch=5)
        self.assertEqual(self.count('vectors'),1)
        self.assertEqual(self.count('corpus_vectors'),66)
        self.assertEqual(self.count('corpus_signatures'),67)
        self.assertEqual(sum(self.encoder.embeds),67)
        info=self.store.list(self.book)['sources'][1]
        self.assertFalse(info['representativePending'])
        self.assertEqual(info['representativeVectors'],64)
        self.store.bind(self.root,'novel',self.book,scope)
        again=Store(self.root,self.encoder)
        active=again.selection(self.root,'novel')
        self.encoder.queries.clear()
        result=again.search(active['book'],'港口',sources=active['sources'])
        self.assertEqual(self.encoder.queries,['港口'])
        self.assertIn('dense',result['methods'])
        self.assertNotIn('bm25',result['methods'])
        self.assertTrue(result['partial'])
        self.assertLessEqual(result['corpus']['shardsOpened'],corpus_semantic.SHARD_LIMIT)
        self.assertEqual([(r['seq'],r['body']) for r in result['items']],[(47,'harbor signal')])
        hit=result['items'][0]
        self.assertEqual(again.read(hit['ref'],sources=scope,before=0,after=0)['items'][0],hit)
        self.assertEqual(again.search(self.book,'兰花')['items'][0]['source'],ordinary['id'])
        self.assertFalse(again.search(self.book,'港口',sources=scope,end=146)['items'])
        self.assertFalse(again.search(self.book,'港口',sources=scope,section_end=47)['items'])
        self.assertEqual(again.search(self.book,'港口',sources=scope,section_start=48,start=147,
                                     section_end=48,end=147)['items'][0]['cid'],hit['cid'])
        self.assertEqual(again.search(self.book,'港口',sources=[decoy['id']])['items'][0]['source'],decoy['id'])
        self.assertFalse(again.search(self.book,'兰花',sources=[target['id']])['items'])
        self.assertNotIn('外部',str(result))

    def test_bounded_representatives_and_ordinary_bands_return_original_rows(self):
        rows=[f'field {i:04d}' for i in range(2860)]
        rows[-1]='harbor signal'
        src=self.ingest(rows,shard_bytes=200)
        plain='\n'.join(f'# item{i}\nfield {i}' for i in range(365))+'\n# tail\norchid garden'
        self.store.ingest(self.book,plain.encode(),'botany.md')
        self.drain(batch=16)
        self.assertGreater(self.count('corpus_vectors'),corpus_semantic.DIRECT)
        self.assertLessEqual(self.count('corpus_vectors'),src['shards']*corpus_semantic.REPRESENTATIVES)
        self.assertLess(self.count('corpus_vectors'),src['segments']//2)
        self.assertEqual(sum(self.encoder.embeds),self.count('corpus_vectors')+self.count('vectors'))
        for query,body in (('港口','harbor signal'),('兰花','orchid garden')):
            result=self.store.search(self.book,query)
            self.assertEqual(result['items'][0]['body'],body)
            stats=result['corpus']['semantic']
            self.assertTrue(stats['approximate'])
            self.assertTrue(stats['sampled'])
            self.assertTrue(stats['partial'])
            self.assertLessEqual(stats['heads'],2*corpus_semantic.HEAD_LIMIT)
            self.assertLessEqual(stats['shards'],corpus_semantic.SHARD_LIMIT)
        self.assertLessEqual(self.store.search(self.book,'field')['corpus']['shardsOpened'],
                             12+corpus_semantic.SHARD_LIMIT)
        self.assertEqual(len(self.encoder.queries),3)

    def test_near_vector_with_no_identical_band_reaches_real_source(self):
        # A controlled angular neighbor checks the routing math independently
        # of embedding quality. This fixture does not measure a language model.
        sentence='At dusk the keeper watched two boats entering the harbor.'
        query='黄昏时守塔人看见两条船驶入港湾。'
        rng=random.Random(179)
        def direction():return unit([rng.gauss(0,1) for _ in range(384)])
        a,b=direction(),direction()
        dot=sum(x*y for x,y in zip(a,b))
        perpendicular=unit([y-dot*x for x,y in zip(a,b)])
        similarity=.72
        q=unit([x*similarity+y*math.sqrt(1-similarity**2) for x,y in zip(a,perpendicular)])
        left,right=(corpus_semantic._bands(v.tobytes()) for v in (a,q))
        self.assertTrue(all(x!=y for x,y in zip(left,right)))
        self.assertAlmostEqual(sum(x*y for x,y in zip(a,q)),similarity)
        self.encoder.embed=lambda docs:[a if sentence in doc else direction() for doc in docs]
        self.encoder.query=lambda text:q
        rows=[f'field {i:04d}' for i in range(2287)]+[sentence]
        self.ingest(rows,shard_bytes=160)
        self.drain(batch=16)
        self.assertGreater(self.count('corpus_vectors'),corpus_semantic.DIRECT)
        self.assertLessEqual(self.count('corpus_vectors'),corpus_semantic.SIGNATURE_SCAN)
        self.assertFalse(self.store.search(self.book,query,neural=False)['items'])
        with patch.object(corpus_semantic,'_masks',wraps=corpus_semantic._masks) as probes:
            ranked=self.store.search(self.book,query,limit=1)
            probes.assert_not_called()
            with patch.object(corpus_semantic,'SIGNATURE_SCAN',0):
                probed=self.store.search(self.book,query,limit=1)
            self.assertTrue(probes.called)
        for result in (ranked,probed):
            semantic=result['corpus']['semantic']
            self.assertTrue(semantic['approximate'])
            self.assertLessEqual(semantic['heads'],corpus_semantic.HEAD_LIMIT)
            self.assertEqual([r['body'] for r in result['items']],[sentence])

    def test_resume_shrink_batches_cancellation_and_model_changes(self):
        self.encoder.name=QWEN
        src=self.ingest(['harbor']+[f'shore {i}' for i in range(8)])
        self.encoder.fail=True
        with self.assertRaises(OSError):embed_pending(self.store,source=src['id'],batch=6)
        self.assertEqual(self.encoder.embeds,[6,3,2,1])
        self.assertEqual(self.count('corpus_progress'),0)
        self.encoder.fail=False
        self.encoder.limit=2
        self.assertEqual(embed_pending(self.store,batch=6),6)
        self.assertTrue(self.store.list(self.book)['sources'][0]['representativePending'])
        self.assertTrue(self.store.search(self.book,'港口')['indexPending'])
        self.store=Store(self.root,self.encoder)
        stopped=[]
        self.encoder.after=lambda:stopped.append(True)
        self.assertFalse(embed_pending(self.store,cancel=lambda:bool(stopped)))
        self.assertEqual(self.count('corpus_vectors'),6)
        self.encoder.after=lambda:setattr(self.encoder,'name','other')
        self.assertFalse(embed_pending(self.store))
        self.assertEqual(self.count('corpus_vectors'),6)
        self.assertEqual(self.store.list(self.book)['sources'][0]['representativeVectors'],0)
        self.assertFalse(self.store.search(self.book,'港口')['items'])
        self.encoder.limit=16
        self.drain()
        self.assertEqual(self.count('corpus_vectors'),15)
        self.encoder.name=QWEN
        self.assertEqual(embed_pending(self.store),3)
        self.assertFalse(embed_pending(self.store))
        self.assertEqual(self.count('corpus_vectors'),18)
        corpus_semantic.clear(self.store,QWEN)
        self.assertEqual(self.count('corpus_vectors'),9)
        self.assertFalse(self.store.search(self.book,'港口')['items'])
        self.encoder.name='other'
        self.assertEqual(self.store.search(self.book,'港口')['items'][0]['body'],'harbor')

    def test_live_index_thread_with_isolated_encoder_and_fresh_shelf(self):
        from knowledge.library import Library
        self.encoder.worker=SimpleNamespace(idle=lambda:None)
        self.encoder.close=lambda:None
        with patch('knowledge.library.Engines',return_value=self.encoder):
            library=Library(self.root/'runner')
        self.addCleanup(library.close)
        book=library.store.create('线程')['id']
        library.store.ingest_stream(book,io.BytesIO(b'"harbor basin"\n"orchid"\n'),'rows.jsonl',shard_bytes=1)
        plain=library.store.ingest(book,b'orchid garden','notes.txt')
        library.wake.set()
        deadline=monotonic()+5
        while monotonic()<deadline:
            with library.store.db() as db:
                if db.execute('SELECT count(*) FROM corpus_signatures').fetchone()[0]==3:break
            library.closing.wait(.02)
        else:self.fail('worker did not index the mixed library')
        self.assertEqual(library.store.search(book,'港口')['items'][0]['body'],'harbor basin')
        library.store.remove(book,plain['id'])
        with library.store.db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM corpus_signatures WHERE kind=0').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM corpus_vectors').fetchone()[0],2)

    def test_pending_generation_ignored_and_refresh_during_embedding(self):
        counts=[]
        src=self.ingest(['harbor signal'],progress=lambda *_:counts.append(embed_pending(self.store)))
        self.assertTrue(counts)
        self.assertFalse(any(counts))
        self.assertFalse(self.encoder.embeds)
        # This callback must be able to take an immediate write transaction.
        self.encoder.after=lambda:self.ingest(['orchid petal'],replace=src['id'])
        self.assertFalse(embed_pending(self.store))
        self.assertEqual(self.count('corpus_vectors'),0)
        self.drain()
        self.assertEqual(self.count('corpus_vectors'),1)
        self.assertFalse(self.store.search(self.book,'港口')['items'])
        with corpus.reading(self.store):
            self.ingest(['harbor light'],replace=src['id'])
            self.assertFalse(self.store.search(self.book,'兰花')['items'])
            self.drain()
            self.assertEqual(self.count('corpus_vectors'),2)
        self.assertEqual(self.count('corpus_vectors'),1)
        self.assertEqual(self.store.search(self.book,'港口')['items'][0]['body'],'harbor light')
        self.store.remove(self.book,src['id'])
        for table in ('corpus_vectors','corpus_signatures','corpus_progress'):
            self.assertEqual(self.count(table),0)
        with self.store.db() as db:self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())

    def test_broken_generation_and_busy_engine_do_not_block_ordinary_or_lexical_paths(self):
        damaged=self.ingest(['missing'])
        folder=next(self.store.corpus.iterdir())
        (folder/(damaged['cid'][:16]+'.sqlite3')).unlink()
        self.ingest(['harbor signal'])
        self.store.ingest(self.book,b'orchid garden','oracle.md')
        self.drain()
        self.assertEqual(self.store.list(self.book)['sources'][0]['skippedShards'],1)
        self.assertEqual(self.store.search(self.book,'兰花')['items'][0]['body'],'orchid garden')
        self.encoder.queries.clear()
        self.encoder.fail=True
        result=self.store.search(self.book,'signal')
        self.assertTrue(result['degraded'])
        self.assertEqual(result['items'][0]['body'],'harbor signal')
        self.assertEqual(len(self.encoder.queries),1)
        self.assertFalse(self.store.search(self.book,'港口',neural=False)['items'])
        self.assertTrue(self.store.search(self.book,'signal',mode='quote')['items'])
        self.assertEqual(len(self.encoder.queries),1)
        self.encoder.fail=False
        self.encoder.name=None
        lexical=self.store.search(self.book,'signal')
        self.assertEqual(lexical['items'][0]['body'],'harbor signal')
        self.assertNotIn('semantic',lexical['corpus'])

    def test_one_busy_read_retries_without_advancing_past_the_representation(self):
        src=self.ingest(['harbor'])
        original=corpus.opened
        calls=[]
        def busy_once(*args):
            calls.append(args[2])
            if len(calls)==1:raise sqlite3.OperationalError('database is locked')
            return original(*args)
        with patch.object(corpus,'opened',busy_once):
            self.assertEqual(embed_pending(self.store),1)
        self.assertEqual(calls,[src['cid'][:16]]*2)
        self.assertEqual(self.count('corpus_vectors'),1)
        self.assertEqual(self.store.list(self.book)['sources'][0]['skippedShards'],0)
        self.assertEqual(self.store.search(self.book,'港口')['items'][0]['source'],src['id'])

    def test_persistent_busy_read_preserves_cursor_and_allows_other_packs(self):
        first=self.ingest(['field','harbor'])
        other=self.ingest(['orchid'])
        filename=self.store.read(first['id'],after=1)['items'][1]['cid'][:16]+'.sqlite3'
        check=corpus._regular
        def temporarily_locked(path,**options):
            if path.name==filename:raise sqlite3.OperationalError('database is locked')
            return check(path,**options)
        with patch.object(corpus,'_regular',temporarily_locked):
            self.assertEqual(embed_pending(self.store),1)  # Progress before the busy shard.
            with self.assertRaises(corpus.ShardUnavailable) as exc:embed_pending(self.store)
            self.assertTrue(exc.exception.temporary)
            self.assertEqual(embed_pending(self.store),1)
            with self.store.db() as db:
                progresses=dict(db.execute('SELECT p.source,x.next_seq FROM corpus_progress x JOIN corpus_packs p USING(pack)'))
                self.assertEqual(progresses,{first['id']:1,other['id']:1})
            info=self.store.list(self.book)['sources'][0]
            self.assertTrue(info['representativePending'])
            self.assertEqual(info['skippedShards'],0)
            result=self.store.search(self.book,'harbor',neural=False)
            self.assertTrue(result['corpus']['busy'])
            self.assertNotIn('missing',result['corpus'])
            with self.assertRaises(corpus.ShardUnavailable):self.ingest(['field','harbor'],replace=first['id'])
        self.store=Store(self.root,self.encoder)
        self.assertEqual(embed_pending(self.store),1)
        self.assertEqual(self.count('corpus_vectors'),3)
        self.assertEqual(self.store.search(self.book,'港口')['items'][0]['source'],first['id'])

    def test_missing_then_restored_shard_can_be_repaired_with_same_file(self):
        damaged=self.ingest(['harbor signal'])
        folder=next(self.store.corpus.iterdir())
        path=folder/(damaged['cid'][:16]+'.sqlite3')
        held=path.rename(self.root/'held')
        self.drain()
        self.assertEqual(self.store.list(self.book)['sources'][0]['skippedShards'],1)
        held.rename(path)
        repaired=self.ingest(['harbor signal'],replace=damaged['id'])
        self.assertFalse(repaired['duplicate'])
        self.drain()
        self.assertEqual(self.store.list(self.book)['sources'][0]['skippedShards'],0)
        self.assertEqual(self.store.search(self.book,'港口')['items'][0]['cid'],repaired['cid'])

    def test_interruption_and_mismatched_identities_are_never_partial_successes(self):
        src=self.ingest(['harbor'])
        for failure in (InterruptedError('cancelled'),sqlite3.OperationalError('interrupted')):
            with patch.object(corpus,'_regular',side_effect=failure):
                with self.assertRaises(InterruptedError):embed_pending(self.store)
                with self.assertRaises(InterruptedError):self.store.search(self.book,'harbor')
            self.assertEqual(self.count('corpus_progress'),0)
        path=next(self.store.corpus.iterdir())/(src['cid'][:16]+'.sqlite3')
        with sqlite3.connect(path) as db:db.execute("UPDATE identity SET pack='another'")
        db.close()
        with self.assertRaises(corpus.ShardIdentityError):embed_pending(self.store)
        with self.assertRaises(corpus.ShardIdentityError):self.store.search(self.book,'harbor')
        with self.assertRaises(corpus.ShardIdentityError):self.store.search(self.book,'harbor',mode='quote')
        self.assertEqual(self.count('corpus_progress'),0)

    def test_neutral_direction_only_affects_hash_keys(self):
        from array import array
        from knowledge import retrieval
        center=unit([4,1,0])
        vec=unit([3,2,1])
        raw=vec.tobytes()
        residual=array('f',(a-b for a,b in zip(vec,center)))
        self.assertEqual(corpus_semantic._bands(raw,center=center),
                         corpus_semantic._bands(residual.tobytes()))
        self.assertEqual(corpus_semantic._bands(raw*2,center=center),
                         corpus_semantic._bands(residual.tobytes()))
        self.assertAlmostEqual(retrieval._similarity(raw*2,vec),1.,places=5)
        self.assertEqual(raw,vec.tobytes())
        self.assertIsNone(corpus_semantic._center(self.encoder,QWEN))

    def test_unversioned_mixed_routing_migrates_in_resumable_pages_from_original_heads(self):
        self.encoder.name='multilingual-e5-legacy'
        self.encoder.embed=lambda docs:[unit([1,.3 if 'harbor' in d else -.3,0]) for d in docs]
        self.encoder.query=lambda text:unit([1,.3,0])
        long='\n'.join(f'# item{i}\nfield {i}' for i in range(corpus_semantic.DIRECT+16))+'\n# tail\nharbor signal'
        ordinary=self.store.ingest(self.book,long.encode(),'mixed.md')
        self.ingest(['ordinary unrelated'])
        other=self.store.create('other')['id']
        outside=self.ingest(['another harbor'],book=other)
        self.drain(batch=16)
        key='corpus-signatures:'+self.encoder.name
        def snapshot():
            with self.store.db() as db:
                ordinary=list(map(tuple,db.execute('SELECT c.cid,v.head,v.full FROM chunks c JOIN vectors v '
                                                    'ON c.idx=v.idx ORDER BY c.idx')))
                reps=list(map(tuple,db.execute('SELECT * FROM corpus_vectors ORDER BY id')))
                return ordinary,reps
        before=snapshot()
        with self.store.db(True) as db:
            self.assertEqual(corpus_semantic._version(db,self.encoder.name),str(corpus_semantic.SIGNATURE_VERSION))
            db.execute('DELETE FROM index_state WHERE key=?',(key,))
        self.encoder.embed=lambda _:self.fail('migration must not re-embed existing documents')
        center=unit([1,0,0])
        self.encoder.routing_center=lambda:center
        self.assertEqual(embed_pending(self.store),corpus_semantic.REKEY_BATCH)
        with self.store.db() as db:cursor=corpus_semantic._version(db,self.encoder.name)
        self.assertIn(':',cursor)
        self.store=Store(self.root,self.encoder)
        with patch.object(corpus_semantic,'_bands',side_effect=AssertionError('mixed-version hash lookup')):
            pending=self.store.search(self.book,'港口')
            self.assertTrue(pending['indexPending'])
            self.assertTrue(pending['corpus']['semantic']['routingPending'])
        clock=[]
        def cancel():
            clock.append(1)
            return len(clock)>9
        self.assertFalse(embed_pending(self.store,cancel=cancel))
        with self.store.db() as db:self.assertEqual(corpus_semantic._version(db,self.encoder.name),cursor)
        self.drain()
        self.assertEqual(snapshot(),before)
        with self.store.db() as db:
            self.assertEqual(corpus_semantic._version(db,self.encoder.name),str(corpus_semantic.SIGNATURE_VERSION))
            for row in db.execute('SELECT coalesce(v.head,c.head),'+corpus_semantic.BAND_NAMES+
                    ' FROM corpus_signatures l LEFT JOIN vectors v ON v.encoder=l.encoder AND v.idx=l.idx '
                    'LEFT JOIN corpus_vectors c ON c.id=l.id'):
                self.assertEqual(list(row[1:]),corpus_semantic._bands(row[0],center=center))
        result=self.store.search(self.book,'港口')
        self.assertFalse(result.get('indexPending'))
        self.assertEqual([r['source'] for r in result['items']],[ordinary['id']])
        self.assertEqual(self.store.search(other,'港口')['items'][0]['source'],outside['id'])

    def test_newer_signature_formats_are_read_only_and_invalid_old_heads_are_isolated(self):
        self.ingest(['field','harbor'])
        self.store.ingest(self.book,b'field notes','ordinary.md')
        self.drain()
        key='corpus-signatures:'+self.encoder.name
        def metadata():
            with self.store.db() as db:
                return (corpus_semantic._version(db,self.encoder.name),
                        list(map(tuple,db.execute('SELECT * FROM corpus_signatures ORDER BY id'))),
                        list(map(tuple,db.execute('SELECT * FROM corpus_vectors ORDER BY id'))))
        for value in ('future',str(corpus_semantic.SIGNATURE_VERSION+1)):
            with self.store.db(True) as db:db.execute('UPDATE index_state SET value=? WHERE key=?',(value,key))
            before=metadata()
            self.store=Store(self.root,self.encoder)
            self.assertFalse(embed_pending(self.store))
            corpus_semantic.clear(self.store,self.encoder.name)
            result=self.store.search(self.book,'港口')
            self.assertTrue(result['corpus']['semantic']['incompatible'])
            self.assertTrue(result['degraded'])
            self.assertEqual(result['items'][0]['body'],'harbor')
            self.assertEqual(metadata(),before)
        with self.store.db(True) as db:
            db.execute("UPDATE index_state SET value='0' WHERE key=?",(key,))
            db.execute('UPDATE corpus_vectors SET head=zeroblob(3) WHERE id=(SELECT min(id) FROM corpus_vectors)')
            db.execute('UPDATE vectors SET head=zeroblob(3)')
        before=metadata()[2]
        self.drain()
        self.assertEqual(metadata()[2],before)
        result=self.store.search(self.book,'港口')
        self.assertTrue(result['corpus']['semantic']['invalidSignatures'])
        self.assertFalse(result.get('indexPending'))
        self.assertTrue(result['partial'])
        self.assertEqual(result['items'][0]['body'],'harbor')
        self.assertFalse(self.store.search(self.book,'港口',section_start=2)['corpus']['semantic'].get('invalidSignatures'))

    def test_e5_views_share_reference_and_keep_unmodified_body(self):
        self.encoder.name='multilingual-e5-test'
        text=''.join(f'水边{i:03d}灯。' for i in range(104))+'harbor'
        self.ingest([text])
        self.drain()
        self.assertEqual(self.encoder.embeds,[3])
        with self.store.db() as db:
            self.assertEqual(db.execute('SELECT length(full) FROM corpus_vectors').fetchone()[0],3*3*4)
        self.assertEqual(self.store.search(self.book,'港口')['items'][0]['body'],text)

    def test_explicit_narrow_scope_without_target_rep_only_embeds_scoped_rows(self):
        data=[f'field {i}' for i in range(32)]
        data[5]='harbor signal'
        src=self.ingest(data,shard_bytes=50000)
        self.drain()
        count=self.count('corpus_vectors')
        self.assertEqual(count,corpus_semantic.REPRESENTATIVES)
        self.encoder.embeds.clear()
        scope=dict(sources=[src['id']],section_start=6,section_end=6)
        self.assertTrue(self.store.search(self.book,'signal',**scope)['items'])
        self.assertFalse(self.store.search(self.book,'港口')['items'])
        self.assertFalse(self.encoder.embeds)
        self.encoder.after=lambda:self.store.create('允许独立写入')
        result=self.store.search(self.book,'港口',**scope)
        self.assertEqual(result['items'][0]['seq'],5)
        self.assertEqual(result['corpus']['semantic']['scopeSamples'],1)
        self.assertEqual(self.encoder.embeds,[1])
        self.assertEqual(self.count('corpus_vectors'),count)
        self.assertFalse(self.store.search(self.book,'港口',section_start=7,section_end=7)['items'])
        self.assertFalse(self.store.search(self.book,'港口',section_start=6,section_end=6,neural=False)['items'])
        self.assertEqual(self.encoder.embeds,[1,1])
        stopped=[]
        self.encoder.after=lambda:stopped.append(True)
        with self.assertRaises(InterruptedError):
            self.store.search(self.book,'港口',cancel=lambda:bool(stopped),**scope)


if __name__=='__main__':unittest.main()
