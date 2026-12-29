"""Offline article extraction and evidence selection across independent batches."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import web,web_evidence as evidence
from knowledge.documents import html_codecs


URL='https://field.example/notes'


def html_page(markup,url=URL,*,encoding='utf-8'):
    raw=markup.encode('utf-8') if isinstance(markup,str) else markup
    return web.Page(url,raw,'html',encoding,'today','')


class ArticleText(unittest.TestCase):
    def test_bad_byte_in_comment_cannot_turn_article_into_other_valid_encoding(self):
        for meta,header in (('<meta charset="utf-8">',''),('','utf-8')):
            for sentence in ('清晨巡查','café résumé '):
                body=(sentence*26).strip()
                payload=f'<html>{meta}<article><p>{body}</p>'.encode()+b'<!--\xff--></article></html>'
                # A strict cp1252 decode succeeds but destroys the whole article.
                self.assertNotIn(body,payload.decode('cp1252'))
                page=html_page(payload,encoding=header)
                self.assertEqual(web.page_document(page).segments[0].body,body)
                self.assertIs(page.data,payload)

    def test_declared_damage_is_bounded_and_snapshot_keeps_original_bytes(self):
        raw='<html><meta charset="utf-8"><article>'.encode()+('清晨巡查'*50).encode()
        end=b'</article></html>'
        page=html_page(raw+b'\xff'+end)
        self.assertTrue(web.page_document(page).segments[0].body.endswith('\ufffd'))
        self.assertEqual(page.data,raw+b'\xff'+end)
        with self.assertRaises(ValueError):
            web.page_document(html_page(raw+b'\xff'*80+end))
        self.assertEqual(html_codecs(b'<meta charset=gb2312>','UTF-8'),('gb18030','utf-8-sig'))
        self.assertEqual(html_codecs(b'<meta charset=GBK>','gb18030'),('gb18030',))

    def test_strict_legacy_meta_still_wins_over_wrong_utf8_header(self):
        for label,codec,sentence in (('windows-1252','cp1252','À Montréal, le café est prêt. '),
                                     ('shift_jis','shift_jis','京都物語。朝日が海面を照らす。'),
                                     ('big5','big5','雨後晨光，如期抵達。')):
            body=(sentence*10).strip()
            raw=f'<html><meta charset="{label}"><article>{body}</article></html>'.encode(codec)
            self.assertEqual(web.page_document(html_page(raw)).segments[0].body,body)

    def test_short_embedded_cards_cannot_replace_the_article(self):
        primary='A sculptor recorded the marks left by the tools and the order in which the stone was chipped. '
        for outer,body,card in (('main',f'<p>{primary*5}</p>','<article>Another story about flowers and their colors.</article>'),
                                ('article',primary*5,'<div class="post-content">More news</div>')):
            source=html_page(f'<{outer}>{body}<a href="/record">Logbook</a>{card}</{outer}>')
            doc=web.page_document(source)
            self.assertIn(primary,doc.segments[0].body)
            self.assertEqual(doc.body_links,[('Logbook','https://field.example/record')])
            self.assertFalse(web.is_index(doc))

    def test_short_chapter_kept_when_the_rest_is_navigation(self):
        links=''.join(f'<p><a href="/{i}">Archive section {i}</a></p>' for i in range(40))
        chapter='<div id="readcontent">山后浮起一线晨光。</div>'
        doc=web.page_document(html_page(f'<main>{links}{chapter}</main>'))
        self.assertEqual(doc.segments[0].body,'山后浮起一线晨光。')
        self.assertEqual(doc.body_links,[])
        self.assertEqual(len(doc.links),40)


class Evidence(unittest.TestCase):
    def test_short_chinese_alias_needs_more_than_one_shared_bigram(self):
        topics=evidence.aspects('海上测绘航标维护',['灯塔人','守灯员','测绘船'])
        for title,body,wanted in [
            ('海边旅游','灯塔下面拍照的人很多，游客陆续走下台阶。',False),
            ('旧港','码头重新修葺，测绘人员在这里立了一块新标牌。',False),
            ('轮班笔记','守灯员在傍晚轮流上岗，检查当日的耗油记录。',True),
            ('灯塔人','两位师傅在灯塔的顶层守夜，清早六时才换班。',True)]:
            page=html_page(f'<title>{title}</title><article><p>{body}</p></article>')
            parts=list(evidence.shortlist(page,web.page_document(page),'',topics))
            accepted,leads=evidence.select([(parts,[],False)],4)
            self.assertEqual((bool(accepted),bool(leads)),(wanted,not wanted),title)
        self.assertTrue(evidence.meaningful({'灯塔'},{'灯塔','雨季'}))
        self.assertTrue(evidence.meaningful({'灯塔'},{'灯塔'}))
        self.assertTrue(evidence.meaningful({'lamp'},{'lamp','keeper'}))

    def test_heading_alone_is_a_reviewable_lead_not_a_quote(self):
        body='Thomas counted flowers in his garden before heading inside for the Sunday afternoon meal.'
        page=html_page(f'<article><h2>Harbor cranes</h2><p>{body}</p></article>')
        topics=evidence.aspects('harbor cranes',['cranes'])
        parts=list(evidence.shortlist(page,web.page_document(page),'',topics))
        self.assertEqual(parts[0].lexical,0)
        self.assertFalse(parts[0].matched)
        for scores in ([],[.00001],[.054999]):
            accepted,leads=evidence.select([(parts,scores,bool(scores))],4)
            self.assertEqual(accepted,[])
            self.assertEqual([r['url'] for r in leads],[URL])
        with patch.object(web,'fetch',return_value=page):
            result,opened=web.research('harbor cranes',urls=[URL],include_candidates=True)
        self.assertFalse(opened)
        self.assertEqual(result['leads'][0]['preview'],body)

    def test_single_term_and_translated_evidence_stay_available(self):
        text='A carved ivory shuttle still rests on the long wooden loom next to the storehouse.'
        page=html_page(f'<article><h2>旧工具</h2><p>{text}</p></article>')
        doc=web.page_document(page)
        for query,scores in (('shuttle',[]),('旧工具 织布梭子',[.98])):
            parts=list(evidence.shortlist(page,doc,'',evidence.aspects(query,[])))
            items,leads=evidence.select([(parts,scores,bool(scores))],4)
            self.assertEqual([r['excerpt'] for r in items],[text])
            self.assertFalse(leads)

    def test_later_timeout_keeps_verified_quotes_and_lexical_fallback(self):
        def fetch(url,**kw):
            number=int(url.rsplit('/',1)[1])
            title='Port diary'
            body=('The freight cranes at the dock were shut down on Wednesday for an inspection. '
                  if number==0 else 'The museum changed its evening opening hours after the annual festival. ')
            if number==6:body='港口起重机检修。'+body
            return html_page(f'<title>{title}</title><article>{number} {body}</article>',url)
        batches=[]
        def rank(query,docs):
            batches.append(len(docs))
            if len(batches)>1:raise TimeoutError()
            return [.98 if 'freight cranes' in doc else .001 for doc in docs]
        engine=SimpleNamespace(name='fixture',rerank=rank)
        entries=[dict(url=URL+'/'+str(i),title='Port diary') for i in range(7)]
        with patch.object(web,'fetch',side_effect=fetch),patch.object(web,'discover',return_value=entries):
            report,pages=web.research('港口起重机',limit=4,encoder=engine)
        self.assertEqual(batches,[6,1])
        self.assertEqual([p.url for p,_ in pages],[URL+'/0',URL+'/6'])
        self.assertEqual(report['items'][0]['relevance'],.98)
        self.assertNotIn('relevance',report['items'][1])
        self.assertEqual([d.segments[0].body for _,d in pages],[r['excerpt'] for r in report['items']])

    def test_transport_timeout_in_a_large_frontier_preserves_completed_batch(self):
        parts=[evidence.Passage(URL+'/'+str(i),'Log','today','section '+str(i),'',i,0) for i in range(17)]
        def rank(query,docs):
            if len(docs)<16:raise TimeoutError()
            return [.99]+[.001]*15
        engine=SimpleNamespace(name='fixture',rerank=rank)
        scores,calibrated=evidence.semantic('灯塔',parts,engine,lambda:False)
        self.assertTrue(calibrated)
        self.assertIsNone(scores[-1])
        items,_=evidence.select([(parts,scores,calibrated)],5)
        self.assertEqual([r['url'] for r in items],[URL+'/0'])

    def test_mixed_encoder_score_families_use_independent_thresholds(self):
        parts=[evidence.Passage(URL+'/'+str(i),'Notes','today',str(i),'',i,0) for i in range(4)]
        items,leads=evidence.select([(parts[:2],[.4,.001],True),(parts[2:],[.87,.4],False)],4)
        self.assertEqual({r['url'] for r in items},{URL+'/0',URL+'/2'})
        self.assertEqual({r['relevanceMethod'] for r in items},{'rerank','cosine'})
        self.assertEqual({r['url'] for r in leads},{URL+'/1',URL+'/3'})

    def test_large_unicode_batch_is_split_without_dropping_a_passage(self):
        ideograph=chr(0x20123)
        parts=[evidence.Passage(URL,ideograph*110,'today',ideograph*800,ideograph*105,i,0)
               for i in range(16)]
        calls=[]
        def rank(query,docs):
            payload={'op':'passages','kind':'rerank','q':query,'docs':docs}
            self.assertLessEqual(len(json.dumps(payload,ensure_ascii=False).encode())+1,65535)
            calls.append(len(docs))
            return [.9]*len(docs)
        engine=SimpleNamespace(name='fixture',rerank=rank)
        scores,calibrated=evidence.semantic(ideograph*500,parts,engine,lambda:False)
        self.assertEqual((scores,calibrated),([.9]*16,True))
        self.assertEqual(calls,[15,1])


if __name__=='__main__':unittest.main()
