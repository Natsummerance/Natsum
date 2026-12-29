"""Regression coverage for ordinary/sharded books. No models or external I/O."""
from contextlib import closing,contextmanager
import io
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import corpus,corpus_semantic,documents,identity,study
from knowledge.store import Store


NOVEL=('# 第一回 开船\n海湾里出发。\n# 第二回 飞鸟\n## 二楼\n远处的遗迹 amberneedle。\n'
       '### 塔顶\n'+('黄昏有风。'*190)+'\n# 第三回 相聚\n返回。').encode()


class CorpusRepairs(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=Store(self.root,SimpleNamespace(name=None))
        self.book=self.store.create('小说')['id']

    def reopen(self):
        self.store=Store(self.root,SimpleNamespace(name=None))

    def test_unnumbered_sections_stay_put_when_a_markdown_grows_into_a_pack(self):
        raw='# 书名\n## 东岸\n甲渡口。\n## 西岸\n乙渡口。\n## 西岸\n丙渡口。'.encode()
        plain=self.store.ingest(self.book,raw,'河流.md')
        def verify():
            outline=self.store.outline(self.book,plain['id'])
            self.assertEqual([r['section'] for r in outline],[1,2,3])
            selected=self.store.search(self.book,'渡口',mode='overview',start=2,end=2)
            self.assertEqual([r['body'] for r in selected['items']],['乙渡口。'])
            return [r['cid'] for r in outline]
        ids=verify()
        with self.store.db(True) as db:
            # Previous versions assigned ordinal 1 to an empty parent, then
            # treated two headings with the same text as a single section.
            db.execute('UPDATE chunks SET section=min(section+1,3) WHERE source=?',(plain['id'],))
            db.execute('UPDATE sources SET sections=2 WHERE id=?',(plain['id'],))
        self.assertTrue(self.store.ingest(self.book,raw,'河流.md')['duplicate'])
        self.assertEqual(self.store.outline(self.book,plain['id'])[0]['section'],2)
        self.store.ingest(self.book,raw,'河流.md',replace=plain['id'])
        self.assertEqual(verify(),ids)
        self.assertEqual(self.store.list(self.book)['sources'][0]['sections'],3)
        # Force the streaming path on a small file; source ID remains stable.
        large=self.store.ingest_stream(self.book,io.BytesIO(raw+b'\n'),'河流.md',replace=plain['id'],shard_bytes=1)
        self.assertEqual(large['id'],plain['id'])
        self.reopen()
        verify()

    def test_empty_parent_heading_keeps_chapter_across_subheads_and_body_splits(self):
        plain=self.store.ingest(self.book,NOVEL,'book.md')
        large=self.store.ingest_stream(self.book,io.BytesIO(NOVEL+b'\n'),'book.txt',shard_bytes=1)
        for item in (plain,large):
            source=item['id']
            rows=self.store.outline(self.book,source,bounds=(2,2))
            self.assertEqual([r['heading'] for r in rows],['二楼','塔顶'])
            self.assertGreater(rows[1]['segments'],1)
            result=self.store.read(rows[0]['cid'],after=5)
            with self.assertRaises(ValueError):study.contiguous(result,(1,1))
            self.assertEqual({r['chapter'] for r in study.contiguous(result,(2,2))['items']},{2})
            sample=self.store.sample(self.book,sources=[source],start=1,end=1)
            self.assertEqual([row['body'] for row in sample],['海湾里出发。'])
        for selected in ([plain['id']],[large['id']],[]):
            found=self.store.search(self.book,'amberneedle',sources=selected,start=1,end=1,mode='quote')
            self.assertFalse(found['items'])
            allowed=self.store.search(self.book,'amberneedle',sources=selected,start=2,end=2,mode='quote')
            self.assertEqual({r['chapter'] for r in allowed['items']},{2})

    def test_explicit_refresh_repairs_legacy_labels_without_rewriting_sources(self):
        original=self.store.ingest(self.book,NOVEL,'book.md')
        source=original['id']
        self.store.bind(self.root,'read',self.book,[source],start=1,end=1)
        with self.store.db(True) as db:
            idx,cid,seq,section=db.execute('SELECT idx,cid,seq,section FROM chunks WHERE source=? AND seq=1',
                                            (source,)).fetchone()
            db.execute('UPDATE chunks SET chapter=1 WHERE source=? AND chapter=2',(source,))
            db.execute('INSERT INTO vectors VALUES(?,?,?,?)',(idx,'offline',b'head',b'vector'))
            corpus_semantic._insert(db,'offline',dict(book=self.book,source=source,idx=idx,
                                    seq=seq,section=section,chapter=1,shard=None),[0]*corpus_semantic.BANDS)
        path=next(self.store.files.iterdir())
        stat=path.stat()
        with patch('knowledge.store.parse',side_effect=AssertionError('no migration scan at startup')):
            self.reopen()
            self.assertTrue(self.store.ingest(self.book,NOVEL,'book.md')['duplicate'])
        self.assertEqual(self.store.read(cid,before=0)['items'][0]['chapter'],1)
        repair=self.store.ingest(self.book,NOVEL,'book.md',replace=source)
        self.assertTrue(repair['chaptersRepaired'])
        self.assertEqual(self.store.read(cid,before=0)['items'][0]['chapter'],2)
        self.assertEqual(repair['cid'],original['cid'])
        self.assertEqual(self.store.selection(self.root,'read')['end'],1)
        self.assertEqual((stat.st_ino,stat.st_mtime_ns),(path.stat().st_ino,path.stat().st_mtime_ns))
        self.assertEqual(path.read_bytes(),NOVEL)
        with self.store.db() as db:
            self.assertEqual(tuple(db.execute('SELECT l.chapter,v.head,v.full FROM corpus_signatures l '
                                              'JOIN vectors v USING(encoder,idx)').fetchone()),(2,b'head',b'vector'))

    def test_legacy_refresh_cancel_and_changed_segmentation_preserve_citations(self):
        source=self.store.ingest(self.book,NOVEL,'book.md')['id']
        with self.store.db(True) as db:
            db.execute('UPDATE chunks SET chapter=1 WHERE source=? AND chapter=2',(source,))
        original=self.store.db
        changed=[]
        @contextmanager
        def trace(write=False):
            with original(write) as db:
                if write:db.set_trace_callback(lambda q:changed.append(q) if q.startswith('UPDATE chunks SET chapter') else None)
                yield db
        with patch.object(self.store,'db',trace),self.assertRaises(InterruptedError):
            self.store.ingest(self.book,NOVEL,'book.md',replace=source,cancel=lambda:bool(changed))
        # A changed historical parser must not silently attach chapters to the
        # wrong paragraphs, even if only the last paragraph differs.
        with self.store.db(True) as db:
            db.execute('UPDATE chunks SET body=? WHERE idx=(SELECT max(idx) FROM chunks)',('旧版尾段',))
        result=self.store.ingest(self.book,NOVEL,'book.md',replace=source)
        self.assertFalse(result.get('chaptersRepaired'))
        self.assertEqual(self.store.read(source=source,seq=1,before=0)['items'][0]['chapter'],1)

    def test_refresh_detects_damaged_body_even_after_restart_with_valid_identity(self):
        raw=b'"harbor alpha"\n"harbor beta"\n"harbor gamma"'
        def add(**kw):
            return self.store.ingest_stream(self.book,io.BytesIO(raw),'report.jsonl',shard_bytes=1,**kw)
        item=add()
        folder=next(self.store.corpus.iterdir())
        path=folder/(item['cid'][:16]+'.sqlite3')
        with closing(sqlite3.connect(path)) as db:
            size=db.execute('PRAGMA page_size').fetchone()[0]
            page=db.execute("SELECT rootpage FROM sqlite_master WHERE name='chunks'").fetchone()[0]
        with path.open('r+b') as file:
            file.seek((page-1)*size)
            file.write(bytes(size))
        with self.assertRaises(corpus.ShardUnavailable):self.store.read(item['cid'])
        self.reopen()
        self.assertTrue(add()['duplicate'])
        repaired=add(replace=item['id'])
        self.assertFalse(repaired['duplicate'])
        self.assertEqual(repaired['id'],item['id'])
        self.assertEqual(self.store.read(repaired['cid'])['items'][0]['body'],'harbor alpha')
        with self.assertRaises(ValueError):self.store.read(item['cid'])
        self.assertTrue(add(replace=item['id'])['duplicate'])

    def test_headings_do_not_hide_different_volumes_and_years(self):
        for index,(a,b,h) in enumerate((('第一卷 第三章','第二卷 第三章','第三章'),
                                         ('卷一 第三章','卷二 第三章','第三章'),
                                         ('潮汐简报 1928','潮汐简报 1929','状态简报'))):
            book=self.store.create('档案'+str(index))['id']
            def add(title,suffix):
                url='https://example.org/'+suffix
                content='<p>'+('雾未消散，值班员没有离开灯塔。'*10)+'</p>'
                raw=f'<title>{title}</title><main><h1>{h}</h1>{content}</main>'.encode()
                doc=documents.parse(raw,'item.html',url=url)
                return identity.fingerprint(doc),self.store.ingest(book,raw,'item.html',origin=url,document=doc)
            left,one=add(a,'a')
            with patch('knowledge.store.fingerprint_parts',side_effect=AssertionError('no page rehash')):
                self.reopen()
            right,two=add(b,'b')
            self.assertFalse(identity.equivalent(left,right))
            self.assertNotEqual(one['id'],two['id'])
            # Another URL with only branding changes still matches the right
            # document, even with two candidates for the old body digest.
            other,duplicate=add(b+' · 重刊','c')
            self.assertTrue(identity.equivalent(right,other))
            self.assertEqual((duplicate['id'],duplicate['reason']),(two['id'],'same-text'))
            rows=self.store.list(book)['sources']
            self.assertEqual([r.get('aliases',[]) for r in rows],[[],['https://example.org/c']])

    def test_read_damage_is_remembered_but_interruptions_are_not(self):
        raw=b'"harbor entry"\n"light"\n"keeper"'
        def add(**kw):
            return self.store.ingest_stream(self.book,io.BytesIO(raw),'watch.jsonl',**kw)
        item=add()
        pack=next(self.store.corpus.iterdir()).name[5:]
        prefix=item['cid'][:16]
        with self.assertRaises(InterruptedError),corpus.opened(self.store,pack,prefix):
            raise sqlite3.OperationalError('interrupted')
        self.assertTrue(add(replace=item['id'])['duplicate'])
        with self.assertRaises(corpus.ShardUnavailable),corpus.opened(self.store,pack,prefix):
            raise sqlite3.DatabaseError('database disk image is malformed')
        self.assertFalse(add(replace=item['id'])['duplicate'])


if __name__=='__main__':unittest.main()
