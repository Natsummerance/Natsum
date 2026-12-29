"""Explicit names are local reading leads, not an authority for facts."""
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import corpus, study, terminology
from knowledge.store import Store

TEXT=('# 第一章 说明\n图纸留在北楼。Variable Rain Scale (VRS) 是一件刻度工具。\n'
      '# 第二章 拆箱\n隔板存入仓库。计数器每季清洁一次。\n'
      '# 第三章 抄录\n在测点暂停后，VRS 须倒置晾干五分钟。\n'
      '# 第四章 留存\n影印图纸不可装入旧木箱。').encode()


class Names(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=Store(self.root,SimpleNamespace(name=None))
        self.book=self.store.create('野外笔记')['id']

    def ingest(self,large=False,data=TEXT,**kwargs):
        if large:
            return self.store.ingest_stream(self.book,io.BytesIO(data),'野外.md',shard_bytes=1,**kwargs)
        return self.store.ingest(self.book,data,'野外.md',**kwargs)

    def search(self,**opts):
        params=dict(mode='answer',limit=4,neural=False)
        params.update(opts)
        return study.search(self.store,self.book,'Variable Rain Scale 收工后如何收放',**params)

    def count(self):
        with self.store.db() as db:
            self.assertEqual(list(db.execute('PRAGMA foreign_key_check')),[])
            return db.execute('SELECT count(*) FROM reading_names').fetchone()[0]

    def test_parse_explicit_names_only(self):
        for text,pair in (
            ('此人姓岳，名闻，字素清。',('岳闻','素清')),
            ('“石桥”是何春华的笔名。',('何春华','石桥')),
            ('半月泉，又名冷泉。',('半月泉','冷泉')),
            ('Lower Altitude Camera (LAC)',('lower altitude camera','lac')),
            ('MCU stands for Museum Control Unit.',('mcu','museum control unit')),
            ('《海岸线》的英文名是 The Coast。',('海岸线','the coast'))):
            with self.subTest(text=text):
                self.assertIn(pair,terminology.definitions(text))
        for text in ('看清字迹模糊之处。','怎么叫作“写作”？','吉祥物的名片上有画。','别名册由我保管。',
                     '错把瓷瓶误称为“小筝”。','屋内，叫“拿伞来”。','此人并非石玉，字雨田。',
                     'Early Reader (OW)', 'Night Reading is not called Blank Days.'):
            with self.subTest(text=text):self.assertFalse(terminology.definitions(text))

    def test_real_pairs_both_layouts_and_cascade(self):
        for large in (False,True):
            with self.subTest(large=large):
                src=self.ingest(large)
                self.assertEqual(self.count(),2)
                self.store=Store(self.root,SimpleNamespace(name=None))
                r=self.search()
                self.assertIn('terminology',r['methods'])
                self.assertTrue({1,3}<={x['chapter'] for x in r['items']})
                for item in r['items']:
                    self.assertEqual(item['source'],src['id'])
                    if item.get('contextHint')=='alias':self.assertTrue(item['related'])
                    actual=self.store.read(book=self.book,ref=item['ref'],before=0,after=0)['items'][0]
                    self.assertEqual(actual['body'],item['body'])
                self.store.remove(self.book,src['id'])
                self.assertEqual(self.count(),0)

    def test_definition_and_target_both_obey_user_selection(self):
        for large in (False,True):
            src=self.ingest(large)
            extra=self.store.ingest(self.book,b'Variable Rain Scale is offline.','aside.txt')
            for opts in (dict(end=2),dict(start=2),dict(section_end=2),dict(section_start=2),
                         dict(sources=[extra['id']]),dict(mode='quote'),dict(limit=1)):
                with self.subTest(large=large,scope=opts):
                    self.assertNotIn('terminology',self.search(**opts)['methods'])
            self.assertIn('terminology',self.search(sources=[src['id']],start=1,end=3)['methods'])
            self.store.remove(self.book,src['id'])
            self.store.remove(self.book,extra['id'])

    def test_preupgrade_ordinary_source_refresh_adds_names_without_moving_text(self):
        item=self.ingest()
        with self.store.db(True) as db:db.execute('DELETE FROM reading_names')
        self.assertEqual(self.count(),0)
        self.ingest()
        self.assertEqual(self.count(),0)
        other=self.ingest(replace=item['id'])
        self.assertTrue(other['duplicate'])
        self.assertEqual(other['cid'],item['cid'])
        self.assertEqual(self.count(),2)
        self.assertIn('terminology',self.search()['methods'])
        self.ingest(replace=item['id'])
        self.assertEqual(self.count(),2)

    def test_refresh_does_not_mix_versions(self):
        src=self.ingest(True)
        other=self.store.create('后记')['id']
        study.search(self.store,other,'VRS',mode='answer')
        self.assertNotIn('terminology',study.search(self.store,other,'Variable Rain Scale 收放')['methods'])
        self.ingest(False,data=b'new edition',replace=src['id'])
        self.assertEqual(self.count(),0)
        self.ingest(False,replace=src['id'])
        self.assertEqual(self.count(),2)
        self.ingest(True,data=b'last edition',replace=src['id'])
        self.assertEqual(self.count(),0)

    def test_ambiguous_and_negated_aliases_do_not_expand(self):
        conflict=TEXT+b'\n# Erratum\nVRS stands for Vertical Radiation System.\n'
        self.ingest(data=conflict)
        self.assertEqual(self.count(),4)
        r=study.search(self.store,self.book,'VRS 安装时注意什么',mode='answer')
        self.assertNotIn('terminology',r['methods'])
        self.assertFalse(terminology._has('civilisation','iv'))
        self.assertFalse(terminology._has('sunrise','sun'))

    def test_name_lookup_keeps_identity_failures_and_cancellation(self):
        self.ingest(True)
        with patch.object(self.store,'read',side_effect=corpus.ShardIdentityError('wrong pack')):
            with self.assertRaises(corpus.ShardIdentityError):self.search()
        with patch.object(self.store,'read',side_effect=InterruptedError('cancelled')):
            with self.assertRaises(InterruptedError):self.search()


if __name__=='__main__':unittest.main()

