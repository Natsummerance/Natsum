"""Read genuine page bytes in memory. No search, inference or library writes."""
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import collection_scope as scope, research_turn as turn, source_review, web


def page(url,title,body):
    data=('<html><head><title>'+title+'</title></head><body>'
          '<nav>今日促销，立即抢购</nav><article><p>'+body+'</p></article></body></html>').encode()
    return web.Page(url,data,'html','utf-8','','')


def review(brief,*documents,**kwargs):
    pages={p.url:p for p in documents}
    before={k:sha256(p.data).digest() for k,p in pages.items()}
    with patch.object(web,'fetch',side_effect=AssertionError('must never reopen the network')):
        report=source_review.review(brief,pages,**kwargs)
    assert before=={k:sha256(p.data).digest() for k,p in pages.items()}
    assert list(pages)==[r['url'] for r in report['items']]
    return report


def resident(brief,*documents):
    shelf=turn.Reading()
    active=SimpleNamespace(knowledge_query=brief,knowledge_reading=shelf,knowledge_created='current',
                           knowledge_searches=SimpleNamespace(cancel=lambda:False))
    for p in documents:
        doc=web.page_document(p)
        shelf.remember({'items':[dict(url=p.url,title=doc.title)]},[(p,doc)],brief)
    return active


class SourceReview(unittest.TestCase):
    def test_one_publisher_triggers_editable_critique_without_reopening_pages(self):
        query='请新建手工艺写作资料库，题材是传统纺织。范围是洗麻与捻线，排除广告和百科。'
        a=page('https://journal.example.org/a','纺织现场','工人把麻洗净后，分成两把摊在架子上。'*9)
        b=page('https://m.example.org/b','工艺记录','捻线师傅向我们展示如何检查细线的粗细。'*9)
        c=page('https://field.example.net/c','晒麻日记','晒麻后顺着纤维捻线，太干就会断开。'*9)
        d=page('https://other.example.com/d','排除项','不得从这个站点推荐补充内容。'*9)
        active=resident(query,a,b,c,d)
        shelf=active.knowledge_reading
        opts=dict(urls=[a.url,b.url])
        with patch.object(web,'fetch',side_effect=AssertionError('network')):
            preview=turn.check_selection(active,None,opts,'纺线',True,[],{'other.example.com'})
            self.assertEqual(preview['saved'],0)
            self.assertIn('仅一个站点',preview['review']['risks'])
            self.assertEqual(preview['arguments']['picks'],[shelf.identifiers[a.url],shelf.identifiers[b.url]])
            self.assertEqual([r['pick'] for r in preview['alternatives']],[shelf.identifiers[c.url]])
            self.assertIn(preview['alternatives'][0]['excerpt'],web.page_document(c).segments[0].body)
            self.assertEqual(opts['urls'],[a.url,b.url])
            self.assertIsNone(turn.check_selection(active,None,opts,'纺线',True,[],{'other.example.com'}))

    def test_user_single_source_and_count_constraints_win(self):
        for prompt in ('题材为纺织，范围只限这家官网','范围限于 site:example.org',
                       '题材为纺织，收一篇报道','按题材收集《流水》全本',
                       '范围由我指定 https://example.org/book','只看这一篇，题材是渔业',
                       '围绕林业，1站1篇','主题是林业，一站一篇','主题是林业，只从一家媒体收集',
                       '主题是林业，只用我提供的文件','题材是林业，结合本机文档与网络材料',
                       '主题是林业，不要联网','Topic: forestry. One site, one article.'):
            self.assertFalse(turn.open_topic(prompt,scope.requested(prompt)),prompt)
        for prompt in ('题材是海岛上的邮递员，范围只要真实工作报道。','主题是林业，每站1篇',
                       '主题是林业，-site:sample.org','主题是林业，不要只用一个网站',
                       '主题是林业，不要用我提供的文件','取名「1站1篇」，主题是林业。'):
            self.assertTrue(turn.open_topic(prompt,scope.requested(prompt)),prompt)

    def test_existing_page_cannot_mask_review_and_retry_preserves_the_entire_choice(self):
        a=page('https://press.example.org/old','画师访谈','画师用松枝在山间观察树木的轮廓。'*12)
        b=page('https://promo.example.net/visit','古镇网红打卡攻略','这里也有画师，立即抢购畅游套餐。'*12)
        db=SimpleNamespace(execute=lambda *args:[dict(origin=a.url),dict(origin='/personal/document.txt')])
        service=SimpleNamespace(store=SimpleNamespace(db=lambda:nullcontext(db)))
        for brief in ('新建知识库，主题是山水画，不要收集营销页。','建个写作资料库，研究山水画，剔除商业广告。',
                      '建立写作资料库，别用商业广告。','新建资料库，题材是山水画，排除广告和虚构。'):
            with self.subTest(brief=brief),patch.object(web,'fetch',side_effect=AssertionError('network')):
                active=resident(brief,a,b)
                shelf=active.knowledge_reading
                original=dict(urls=[a.url,b.url])
                reply=turn.web_selection(active,service,original,'绘画',False,set())
                self.assertEqual((reply['state'],reply['saved']),('select_sources',0))
                self.assertEqual(reply['review']['articleCount'],2)
                self.assertEqual([r['url'] for r in reply['review']['items']],[b.url])
                self.assertIn('标题含推广线索',reply['review']['items'][0]['risks'])
                self.assertNotIn(shelf.identifiers[a.url],shelf.audited)
                args=reply['arguments']
                self.assertEqual(shelf.selected(args)['urls'],[a.url,b.url])
                revised,_=turn.resume_selection(active,shelf.selected(dict(picks=args['picks'][:1])))
                self.assertEqual(revised['urls'],[a.url])
                self.assertIsNone(turn.web_selection(active,service,shelf.selected(args),'绘画',False,set()))
                changed=page(b.url,'限时优惠','新一期宣传册，折扣与日期都变了。'*15)
                shelf.remember({'items':[dict(url=b.url)]},[(changed,web.page_document(changed))],brief)
                with self.assertRaisesRegex(ValueError,'pick'):shelf.selected(args)
                self.assertIsNotNone(turn.web_selection(active,service,original,'绘画',False,set()))

    def test_named_url_does_not_exempt_a_shorter_path_or_get_lost_on_retry(self):
        fixed='https://press.example.org/10'
        b=page('https://press.example.org/1','网红打卡古镇','画师现场演示，立即抢购体验券。'*12)
        active=resident(f'新建资料库，保留 {fixed}，主题是绘画，排除广告。')
        shelf=active.knowledge_reading
        probe=Mock(return_value=({'items':[dict(url=b.url)]},[(b,web.page_document(b))]))
        active.knowledge_searches.research=probe
        opts=dict(urls=[fixed,b.url])
        preview=turn.web_selection(active,None,opts,'绘画',True,set())
        self.assertEqual(probe.call_args.args[0]['urls'],[b.url])
        self.assertEqual(preview['arguments']['urls'],[fixed])
        check=turn.web_selection(active,None,opts,'绘画',True,set())
        self.assertEqual(check['arguments']['urls'],[fixed])
        self.assertEqual(check['arguments']['picks'],[shelf.identifiers[b.url]])
        self.assertIsNone(turn.web_selection(active,None,shelf.selected(check['arguments']),'绘画',True,set()))
        probe.assert_called_once()

    def test_site_constraint_keeps_review_but_never_prompts_a_different_site(self):
        a=page('https://press.example.org/1','传承访谈','画师讲述学徒生活，早晨先整理砚台。'*10)
        b=page('https://press.example.org/2','品牌推广','画师现场演示，立即抢购体验券。'*12)
        for prefix in ('','仅限site:example.org，'):
            brief=f'新建知识库，{prefix}主题是绘画，避免使用广告。'
            active=resident(brief,a,b)
            check=turn.web_selection(active,None,dict(urls=[a.url,b.url],sites=['example.org']),'绘画',True,set())
            self.assertNotIn('仅一个站点',check['review']['risks'])
            self.assertNotIn('alternatives',check)
            self.assertIn('标题含推广线索',check['review']['items'][1]['risks'])
            self.assertEqual(check['arguments']['sites'],['example.org'])

    def test_exclusions_are_local_to_the_requested_category_and_ignore_quoted_instructions(self):
        p=page('https://ads.example/story','网红打卡广告','本广告收录的是旧报刊上印的商品介绍。'*14)
        for brief in ('不要用个人文件，主题是营销广告。','不要排除广告。','不必过滤掉广告。',
                      '只排除虚构，但保留广告。','研究“拒绝商业广告”的公益宣传。',
                      '研究广告，不要只用营销网站。','Exclude fiction, but keep ads.',
                      "Don't exclude sponsored articles.",'Do not exclude ads.'):
            self.assertNotIn('标题含推广线索',review(brief,p)['items'][0]['risks'],brief)
        self.assertIn('标题含推广线索',review('排除广告、虚构，但保留采访。',p)['items'][0]['risks'])
        quoted=page('https://craft.example/report','工艺故事','他在作坊里做活。'*72+'梅花刺绣需要绷紧绣面。')
        evidence=review('主题是“梅花刺绣”。',quoted)['items'][0]
        self.assertIn('梅花刺绣',evidence['excerpt'])
        self.grounded(quoted,evidence)

    def grounded(self,p,row):
        doc=web.page_document(p)
        self.assertEqual(row['title'],doc.title)
        for witness in [row,*row.get('otherExcerpts',())]:
            block=next(part.body for part in doc.segments if part.seq==witness['seq'])
            self.assertEqual(witness['excerpt'],block[witness['start']:witness['end']])
        if row.get('opening'):
            self.assertTrue(doc.segments[0].body.startswith(row['opening']))

    def test_topics_in_distant_sections_keep_inspectable_excerpts(self):
        brief='建立资料库。范围只要育苗、移栽、采种。排除商业广告。'
        p=page('https://nursery.example/diary','野外育苗日记',
               '育苗从春季开始。'+'苗圃的地块需要提前准备。'*120+'秋季移栽之前，留出一周缓苗。')
        report=review(brief,p)
        self.assertEqual(report['angles'],['育苗','移栽','采种'])
        self.assertEqual(report['unmatchedAngles'],['采种'])
        a=report['items'][0]
        self.grounded(p,a)
        self.assertEqual(a['matchedAngles'],['育苗','移栽'])
        self.assertIn('移栽',a['otherExcerpts'][0]['excerpt'])
        self.assertFalse(a.get('cue'))
        self.assertTrue(report['untrusted'])

    def test_promo_and_incidental_match_are_review_cues_not_vetoes(self):
        p=page('https://guide.example/travel','小镇新开网红打卡地','逛街后可去江边散步。'*85+
               '小院内可体验搪瓷烧制。'+'河边的栈道很长。'*80)
        report=review('建个素材库。范围是搪瓷烧制。排除广告、营销及虚构。',p)
        a=report['items'][0]
        self.grounded(p,a)
        self.assertEqual(a['cue'],'网红打卡')
        self.assertIn('标题含推广线索',a['risks'])
        self.assertTrue(any('局部' in reason for reason in a['risks']))
        self.assertIn('搪瓷烧制',a['excerpt'])
        self.assertNotIn('搪瓷烧制',a['opening'])
        self.assertNotIn('reject',a)
        for brief in ('建立旅游营销素材库。不要排除广告。','Collect travel marketing examples. Do not exclude ads.'):
            self.assertNotIn('标题含推广线索',review(brief,p)['items'][0]['risks'])

    def test_title_alone_does_not_prove_body_coverage(self):
        p=page('https://news.example/regatta','帆船训练日志','山林中有清泉，泉眼附近草木苍翠。'*12)
        report=review('建库，范围是帆船训练。',p)
        self.assertEqual(report['unmatchedAngles'],['帆船训练'])
        self.assertIn('题名命中，正文待核',report['items'][0]['risks'])

    def test_nonliteral_cross_language_material_survives_with_optional_translated_angle(self):
        p=page('https://nautical.example/museum','Research centre',
               'The observatory was built close to an uninhabited island. '*9+
               'Each night the astronomers cleaned the mirror before calibration. '*4)
        brief='帮我建立知识库，范围是镜面清洁。'
        first=review(brief,p)['items'][0]
        self.assertIn('跨语种待核',first['risks'])
        report=review(brief,p,questions=['astronomers mirror cleaned calibration'])
        a=report['items'][0]
        self.grounded(p,a)
        self.assertIn('mirror',a['excerpt'])
        self.assertNotIn('跨语种待核',a['risks'])
        self.assertEqual(report['angles'],['镜面清洁'])
        self.assertEqual(report['unmatchedAngles'],['镜面清洁'])

    def test_equivalent_language_editions_and_already_saved_sources(self):
        a=page('https://zh.wikipedia.org/wiki/a','甲','桌上的珐琅工艺样本由工人带来。'*9)
        b=page('https://en.wikipedia.org/wiki/b','B','A different manual on enamel glazing. '*5)
        report=review('为珐琅建资料库。',a,b,existing=[a.url,'https://museum.example/enamel'])
        self.assertEqual(report['articleCount'],3)
        self.assertEqual(report['siteCount'],2)
        self.assertEqual(report['referenceCount'],2)
        self.assertEqual(report['nonReferenceSiteCount'],1)
        self.assertIn('百科占比高',report['risks'])
        self.assertTrue(all(row['sourceType']=='encyclopedia' for row in report['items']))
        only=review('建资料库，只收采访。',a,b)
        self.assertIn('指定来源范围不含百科',only['risks'])
        self.assertIn('仅一个站点',only['risks'])
        allowed=review('建立百科版本对照资料库 site:wikipedia.org',a,b)
        self.assertNotIn('百科占比高',allowed['risks'])
        self.assertNotIn('仅一个站点',allowed['risks'])

    def test_cross_site_reprint_is_marked_not_removed(self):
        text=' '.join(f'Measurement {i} was taken at site {i+1} with sample {i+2}.' for i in range(22))
        a=page('https://one.example/document','Methodology',text)
        b=page('https://two.example/document','Research briefing',text+' A footnote.')
        c=page('https://news.one.example/document','Methodology',text)
        report=review('Build a collection focusing on measurement methods.',a,b,c)
        self.assertIn('跨站疑似转载',report['risks'])
        self.assertEqual(report['items'][1]['similarTo'],a.url)
        self.assertIn('正文高度重合',report['items'][1]['risks'])
        self.assertIn('页面字节相同',report['items'][2]['risks'])
        self.assertEqual(report['siteCount'],2)
        self.assertEqual(report['articleCount'],3)

    def test_homepage_and_sponsorship_are_distinct_cues(self):
        home=page('https://festival.example/','Archive','Recent performances are listed for the concert series. '*6)
        item=page('https://events.example/?article=32','Sponsored content: Concert series',
                  'A concert series for children. Book now to see the show. '*7)
        report=review('Create a collection focusing on concert series. Exclude ads and fiction.',home,item)
        a,b=report['items']
        self.assertTrue(any('站点入口' in r for r in a['risks']))
        self.assertFalse(any('站点入口' in r for r in b['risks']))
        self.assertEqual(b['cue'],'Sponsored content')
        self.assertEqual(report['unmatchedAngles'],[])

    def test_short_mirrors_with_different_templates_do_not_create_independent_support(self):
        text='The specimen was weighed before being placed into cold storage overnight.'
        a=page('https://original.example/note','Field description',text)
        b=page('https://archive.example/note','Archived specimen notes',text)
        report=review('Build a collection on cold storage.',a,b)
        self.assertIn('跨站疑似转载',report['risks'])
        self.assertEqual(report['items'][1]['similarTo'],a.url)

    def test_long_article_rare_aspect_between_structural_samples_is_still_visible(self):
        paragraphs=['年表摘要。'*70 for _ in range(330)]
        paragraphs[177]='单独一份修复记录提到显影液的配比。'
        p=page('https://chronicle.example/1982','大事年表','</p><p>'.join(paragraphs))
        report=review('写作资料库，范围是显影液。',p)
        r=report['items'][0]
        self.grounded(p,r)
        self.assertIn('显影液',r['excerpt'])
        self.assertEqual(report['unmatchedAngles'],[])
        self.assertLess(r['sampledSegments'],r['totalSegments'])

    def test_stale_or_mismatched_snapshots_cannot_attest_new_content(self):
        p=page('https://field.example/article','研究日志','轮作试验，第一年小麦种植。'*16)
        cache={p.url:source_review.snapshot(p,web.page_document(p))}
        with patch.object(web,'page_document',side_effect=AssertionError('reparsed warm cache')):
            report=review('建库，范围是轮作。',p,snapshots=cache)
        self.assertIn('小麦',report['items'][0]['excerpt'])
        updated=page(p.url,'更正','轮作试验，第一年种植豆类。'*14)
        revised=review('建库，范围是轮作。',updated,snapshots=cache)
        self.assertNotIn('小麦',revised['items'][0]['excerpt'])
        self.assertIn('豆类',revised['items'][0]['excerpt'])
        wrong=source_review.review('轮作',{'https://wrong.example/a':p},snapshots=cache)
        self.assertEqual(wrong['items'][0]['risks'],['无可复核正文'])
        self.assertEqual(wrong['items'][0]['excerpt'],'')

    def test_unreadable_and_interrupted_pages(self):
        p=page('https://trial.example/restricted','Access','请登录后阅读本次更新。'*15)
        report=review('仅看实地调查',p)
        self.assertEqual(report['items'][0]['excerpt'],'')
        self.assertIn('无可复核正文',report['items'][0]['risks'])
        with self.assertRaises(InterruptedError):review('test',p,cancel=lambda:True)
        with patch.object(web,'page_document',side_effect=InterruptedError('已取消')):
            with self.assertRaises(InterruptedError):review('test',p)


if __name__=='__main__':unittest.main()
