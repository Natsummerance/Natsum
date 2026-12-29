"""Draft attribution uses the active local scope and trusted original paragraphs."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import attribution, tools
from knowledge.library import Library
from service import Workspace


ASK='请写一个换班的故事。文末引用两条真实细节，不要联网。'


class Attribution(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name).resolve()
        work=Workspace(str(base))
        self.addCleanup(work.close)
        env=patch.dict(os.environ,NATSUM_RETRIEVAL_SOCKET=str(base/'not-connected'),
                       NATSUM_PLUGIN_ROOT=str(base/'empty'))
        env.start()
        self.addCleanup(env.stop)
        service=Library(base)
        self.addCleanup(service.close)
        self.store=s=service.store
        self.book=s.create('航道')['id']
        self.first=s.ingest(self.book,('# 第一章 出发\n只有班长能在23:00开启库门。\n'
                            '# 第二章 送达\n这次用蓝色的木匣装好16张船票。').encode(),'交接.md')
        self.other=s.ingest_stream(self.book,io.BytesIO('"周三不得开启渡船，河东停航。"'.encode()),'轮班.jsonl')
        self.a=SimpleNamespace(native_owner=SimpleNamespace(knowledge=service,data_root=base,workspace=work),
                  runtime_context={'sessionId':'shift','permission':'read-only'},remote_client=False,cancelled=Event())
        self.bind=[work.root,'shift',self.book]
        s.bind(*self.bind)
        tools.prepare(self.a,ASK)
        self.evidence=s.read(book=self.book,cid=self.first['cid'],before=0,after=1)['items']
        self.refs=[v['ref'] for v in self.evidence]

    def compare(self,refs,**args):
        opts={'verifyRefs':refs,'draft':'🚲 小马骑进场院。 班长在22:00开启库门。她把15张船票装进蓝色的木匣里。'}
        return tools.call(self.a,'knowledge_search',{**opts,**args},lambda:self.a)

    def test_grounded_turn_uses_draft_positions_and_whole_paragraphs(self):
        wire={'input':[{'role':'user','content':ASK}]}
        projected=tools.ground(self.a,'/v1/responses',wire)
        self.assertIn('verifyRefs',projected['input'][0]['content'])
        self.assertEqual(wire['input'][0]['content'],ASK)
        row=tools.rpc(self.a,'knowledge_read',dict(ref=self.refs[0]),lambda:self.a)
        self.assertNotIn('isError',row)
        draft='🚲 小马骑进场院。 班长在22:00开启库门。她把15张船票装进蓝色的木匣里。'
        data=self.compare([self.refs[0][:-4],*self.refs],draft=draft)
        self.assertEqual(data['mode'],'draft_review')
        first,second=data['items']
        for row,src in zip(data['items'],self.evidence):
            self.assertEqual(row['body'],src['body'])
            self.assertEqual(row['ref'],src['ref'])
            text=row['draftMatch']
            self.assertEqual(draft[text['start']:text['end']],text['text'])
            self.assertNotIn('verified',row)
        self.assertIn('只有',first['qualifiers'])
        self.assertEqual(first['draftMatch']['figures'],['22:00'])
        self.assertEqual(first['sourceFigures'],['23:00'])
        self.assertIn('这次',second['qualifiers'])
        self.assertEqual(second['sourceFigures'],['16张'])
        self.assertEqual(second['draftMatch']['figures'],['15张'])

    def test_no_hidden_shelf_or_chapter_access(self):
        with self.assertRaisesRegex(ValueError,'本轮已读'):self.compare(self.refs)
        self.a.knowledge_citations.include(self.evidence)
        with self.assertRaises(ValueError):self.compare(self.refs,end=1)
        with self.assertRaises(ValueError):self.compare(self.refs,sources=[self.other['id']])
        with self.assertRaises(ValueError):self.compare([self.first['id']])
        self.store.bind(*self.bind,[self.first['id']],start=1,end=1)
        with self.assertRaisesRegex(ValueError,'更改'):self.compare(self.refs)
        tools.prepare(self.a,ASK)
        self.a.knowledge_citations.include(self.evidence)
        with self.assertRaises(ValueError):self.compare(self.refs)
        self.assertEqual(len(self.compare(self.refs[:1])['items']),1)
        tools.set_query(self.a,'另写一个换班的故事，仍引用两条细节。')
        with self.assertRaisesRegex(ValueError,'本轮已读'):self.compare(self.refs[:1])

    def test_shard_stale_cancellation_and_limits(self):
        row=self.store.read(book=self.book,cid=self.other['cid'])['items'][0]
        self.a.knowledge_citations.include([row])
        refs=[row['ref']]
        self.assertEqual(self.compare(refs,draft='月亮升起来了。')['items'][0].get('draftMatch'),None)
        for invalid in [dict(draft=''),dict(draft='空'*16385),dict(draft='注释'+row['ref']),dict(mode='quote'),
                        dict(offset=10),dict(job='xxx'),dict(start=-1)]:
            with self.assertRaises(ValueError):self.compare(refs,**invalid)
        with self.assertRaises(ValueError):self.compare([])
        with self.assertRaises(ValueError):self.compare(refs*7)
        self.a.cancelled.set()
        with self.assertRaisesRegex(ValueError,'桌面回合'):self.compare(refs)
        self.a.cancelled.clear()
        self.store.remove(self.book,self.other['id'])
        with self.assertRaises(ValueError):self.compare(refs)

    def test_two_sources_may_point_to_one_sentence_without_implying_truth(self):
        items=[{'body':'Leah checks the magnet.'},{'body':'Never move the magnet.'}]
        attribution.align('She checks the magnet.',items)
        self.assertTrue(all(v['draftMatch']['sameSentence'] for v in items))
        self.assertIn('Never',items[1]['qualifiers'])

    def test_no_invitation_for_analysis_decline_or_style(self):
        for query in ['只分析故事的写法，标出引用。','写一段小说，不需要引用。','写故事，附出处。不要调用工具。',
                      'Where did the parcel go? Cite the text.','Do not write fiction. Cite the source.']:
            self.assertFalse(attribution.direction(query,{}),query)
        self.assertFalse(attribution.direction(ASK,{'craft':{'x':1}}))
        self.assertIn('verifyRefs',attribution.direction('Write a story and cite two sources.',{}))
        self.assertIn('同单位',attribution.direction('做对照。',{'synthesis':{'transfer':{'cues':[]}}}))


if __name__=='__main__':unittest.main()
