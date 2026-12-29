"""Citation discovery uses only local HTML fixtures and never performs a search."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import web, web_evidence


ROOT='https://archive.example/field'
PAPER='https://press.example/record'


def candidates(query,title,excerpt,links,*,questions=(),**opts):
    doc=SimpleNamespace(title=title,body_links=links)
    row=dict(url=ROOT,site='archive.example',excerpt=excerpt)
    topics=web_evidence.aspects(query,questions)
    return web.related([row],{ROOT:(None,doc)},topics,[],[],{ROOT},lambda:False,**opts)


def page(url,title,body,links=()):
    refs=''.join(f'<a href="{href}">{label}</a>' for label,href in links)
    raw=f'<html><title>{title}</title><article><p>{body}</p>{refs}</article></html>'.encode()
    return web.Page(url,raw,'html','utf-8','today','')


class ReferenceFollowing(unittest.TestCase):
    def test_short_titles_need_a_topic_and_an_independent_anchor(self):
        cases=[('染色工艺 织物','织物染色','染色工艺的记载来自手稿。','染色','织物工艺'),
               ('ice survey','Ice survey','Winter survey.','Ice','ice-survey')]
        for query,title,excerpt,label,slug in cases:
            links=[(label,PAPER+'/'+slug),('无关','https://other.example/notes')]
            selected=candidates(query,title,excerpt,links)
            self.assertEqual([r['title'] for r in selected],[label])
        self.assertFalse(candidates('绘图','专题','另一个主题。',[('绘图',PAPER)]))

    def test_secondary_inflections_preserve_strong_original_link_and_source_label(self):
        links=[('Etching on glass',PAPER),('Etched glass archives','https://catalog.example/log'),
               ('Etching a different material','https://other.example/item')]
        found=candidates('etched glass archives','Etched glass','A survey of etched glass.',links)
        self.assertEqual([r['title'] for r in found],['Etched glass archives','Etching on glass'])
        self.assertEqual(found[1]['evidence'],'link')
        self.assertEqual(found[1]['via'],ROOT)
        single=candidates('harvesting','Harvest','The harvest was recorded in June.',
                          [('Harvested in June',PAPER+'/harvest')])
        self.assertEqual(len(single),1)

    def test_cross_language_bridge_uses_the_opened_parent(self):
        links=[('River traffic through the delta',PAPER),('Nearby delta','https://map.example/info')]
        title='River traffic – Northern archive'
        found=candidates('古代水运',title,'River traffic often stopped during winter.',links)
        self.assertEqual([r['url'] for r in found],[PAPER])
        self.assertFalse(candidates('古代水运',title,'A page without matching evidence.',links))
        self.assertFalse(candidates('古代水运','Other notes','River traffic in the delta.',links))
        self.assertFalse(candidates('古代水运','旧物','外文附录（river traffic）与主题无关。',links))

    def test_long_article_bibliography_and_constraints(self):
        internal=[('A list of other works',ROOT+'/chapter')]*1201
        links=[('A movable type handbook',url) for url in (
            ROOT,'https://denied.example/report','https://other.example/report',
            PAPER+'?search=test','https://press.example/','http://press.example/record')]
        routes={ROOT:(web.SiteRule.for_query('site:press.example site:archive.example'),)}
        refs=candidates('活字印刷','印刷史','活字印刷（movable type）曾经影响制版技术。',
                        internal+links,routes=routes)
        self.assertEqual([r['url'] for r in refs],[PAPER])

    def test_followed_link_is_verified_and_cannot_spawn_another_hop(self):
        false='https://notes.example/item'
        next_url='https://more.example/entry'
        parent='活字印刷（movable type）是这次记录的对象。'+('这篇文章概述历年的发现与早期出版机构的资料，列举可供查阅的原始文献。'*3)
        original='A printer describes how each character was cut, set into a frame, inked and put away after printing.'
        unrelated='Opening hours for the cafeteria changed last month. The museum garden will be closed next Monday.'
        pages={ROOT:page(ROOT,'出版史',parent,[('Movable type handbook',PAPER),('Movable type news',false)]),
               PAPER:page(PAPER,'Field manual',original,[('Movable type log',next_url)]),
               false:page(false,'New timetable',unrelated)}
        def judge(q,docs):
            return [.95 if original in d or '活字印刷' in d else .0001 for d in docs]
        with patch.object(web,'discover',return_value=[dict(url=ROOT,title='出版史')]) as discover,\
             patch.object(web,'fetch',side_effect=lambda url,**kw:pages[url]) as fetch:
            report,opened=web.research('活字印刷',limit=4,include_candidates=True,
                encoder=SimpleNamespace(name='offline-fixture',rerank=judge))
        discover.assert_called_once()
        self.assertCountEqual([c.args[0] for c in fetch.call_args_list],list(pages))
        self.assertEqual({p.url for p,_ in opened},{ROOT,PAPER})
        item=next(r for r in report['items'] if r['url']==PAPER)
        self.assertEqual(item['via'],ROOT)
        self.assertIn(original,item['excerpt'])
        self.assertEqual([r['url'] for r in report['leads']],[false])

    def test_many_new_leads_do_not_expand_the_request_budget(self):
        links=[('The history of glass etching',f'https://field{i}.example/record') for i in range(80)]
        def fetch(url,**kw):
            if url!=ROOT:raise ValueError('HTTP 404')
            return page(ROOT,'Etched glass','A note on etched glass and the materials used by artisans. '*32,links)
        with patch.object(web,'discover',return_value=[dict(url=ROOT,title='Workshop')]),\
             patch.object(web,'fetch',side_effect=fetch) as call:
            result,opened=web.research('etched glass',limit=4)
        # One initial reading, at most six citations, then three missing sites.
        self.assertEqual(call.call_count,10)
        self.assertEqual([p.url for p,_ in opened],[ROOT])
        self.assertEqual(result['candidates'],10)


if __name__=='__main__':unittest.main()
