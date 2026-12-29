"""A name in a leading passage can link two otherwise separate references."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import io
import json
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import reading_links, study, terminology
from knowledge.store import Store


SOURCES=[
    '北门移交录\n接管渡船和检查闸板均由春潮队负责，事项已经移交。',
    '春潮队\n值班员应在周二清早检查闸板，周四归档。',
    '河面检修\n检查闸板时务必停船并停机，船长在交班时核对。',
    '闸板巡查\n接管渡船时的入场事项，检查闸板分三步。',
    '上游联络站\n各单位检查闸板要在入汛前，交接另见细则。',
]
QUERY='根据北门移交录，接管渡船的单位什么时候检查闸板？'


def entries(group):
    return [dict(source=str(n),body=SOURCES[i],seq=0,cid=str(i)) for n,i in enumerate(group)]


class ReadingLinks(unittest.TestCase):
    def test_both_stores_and_all_selectors(self):
        for sharded in (False,True):
            with self.subTest(sharded=sharded),TemporaryDirectory() as tmp:
                store=Store(Path(tmp),SimpleNamespace(name=None))
                book=store.create('水文')['id']
                docs=[]
                for i,source in enumerate(SOURCES):
                    if sharded:
                        data=(json.dumps(source,ensure_ascii=False)+'\n').encode()
                        doc=store.ingest_stream(book,io.BytesIO(data),f'资料{i}.jsonl',shard_bytes=1)
                    else:doc=store.ingest(book,source.encode(),f'资料{i}.txt')
                    docs.append(doc['id'])
                def search(**options):
                    return study.search(store,book,QUERY,**dict(dict(neural=False,mode='answer',limit=3),**options))
                old=store.search(book,QUERY,neural=False,mode='answer',limit=3)['items']
                self.assertNotIn(docs[1],[r['source'] for r in old])
                result=search()
                self.assertIn('reading_links',result['methods'])
                items=result['items']
                self.assertEqual(len(items),3)
                self.assertEqual(items[0]['cid'],old[0]['cid'])
                self.assertTrue(items[2]['related'])
                self.assertEqual(items[2]['contextHint'],'reference')
                self.assertEqual(items[2]['source'],docs[1])
                article=store.read(book=book,ref=items[2]['ref'],before=0,after=0)['items'][0]
                self.assertEqual(article['body'],SOURCES[1])
                for result in [search(limit=1),search(limit=2),search(sources=docs[:1]+docs[2:]),
                               search(mode='quote'),search(mode='style'),search(questions=['检查闸板'])]:
                    self.assertNotIn('reading_links',result['methods'])
                store.remove(book,docs[1])
                self.assertNotIn('reading_links',search()['methods'])

    def test_duplicate_ambiguous_negated_and_unselected_titles(self):
        for case in ('ambiguous','negation','unrelated','later chapter','same source','partial'):
            rows=entries([0,3,4,1,2])
            query=QUERY
            if case=='ambiguous':rows[-1]['title']='春潮队'
            if case=='negation':rows[0]['body']=rows[0]['body'].replace('均由','并非由')
            if case=='unrelated':rows[0]['body']=rows[0]['body'].replace('春潮队','南江组')
            if case=='later chapter':rows[3]['seq']=5
            if case=='same source':rows[3]['source']=rows[0]['source']
            if case=='partial':query='上游联络站和北门移交录里的渡船安排是否相同？'
            with self.subTest(case=case):
                self.assertFalse(reading_links.prefer_links(query,rows))
                self.assertEqual([r['cid'] for r in rows],['0','3','4','1','2'])

    def test_latin_word_edges_and_context_must_match(self):
        self.assertFalse(reading_links._mentions('wren','wrenches'))
        self.assertTrue(reading_links._mentions('wren','the wren.'))
        self.assertFalse(reading_links._mentions('java','javascript case'))
        self.assertTrue(reading_links._mentions('the theatre','the theatre’s entrance'))
        self.assertFalse(reading_links.prefer_links('观测',entries([0,1,2,3])))

    def test_find_usage_when_definition_already_won(self):
        rows=[dict(source='a',body=s) for s in (
            '缆绳保管室的旧称是“南栈”。','缆绳保管室暂未开放。',
            '运输班每周交接两次。','南栈每周的钥匙由当值船长保管。')]
        query='缆绳保管室的钥匙每周交给谁？'
        self.assertTrue(terminology.prefer_context(query,rows))
        self.assertEqual(rows[2].get('contextHint'),'alias')
        self.assertIn('钥匙',rows[2]['body'])
        rows[2],rows[3]=rows[3],rows[2]
        rows[3]['source']='another'
        self.assertFalse(terminology.prefer_context(query,rows))

    def test_one_unmarked_bigram_or_tied_clue_is_insufficient(self):
        lead=(0,'河渡的旧称是石山')
        words=terminology._words('河渡谁来送货')
        rows=[dict(source='a',body=v) for v in ('河渡的旧称是石山','一','二','石山送货由阿海安排')]
        self.assertIsNone(terminology._other_endpoint(lead,words,rows))
        rows.append(dict(source='a',body='石山送货由阿梅安排'))
        self.assertIsNone(terminology._other_endpoint((0,'河渡的旧称是“石山”'),words,rows))


if __name__=='__main__':unittest.main()
