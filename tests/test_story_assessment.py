"""Regression tests for side-by-side writing assessment. No real drafts or model calls."""
from copy import deepcopy
import json
from pathlib import Path
from random import Random
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
from story_assessment import _fragments,craft,measure


def row(body,seq=0,chapter=1,source='a'):
    cid=source+str(seq).zfill(23)
    return dict(body=body,source=source,section=chapter,chapter=chapter,seq=seq,
                cid=cid,ref='#natsum-source-'+cid)


def by_key(report):
    return {item['key']:item for item in report['dimensions']}


class StoryAssessment(unittest.TestCase):
    def setUp(self):
        self.original='她拿起瓷壶，轻轻地摇了摇．“还剩多少水？"他却转身道：“你别急。”'
        self.plain='我在仓库里走了一整天，核对岛上送来的每件新货物，还是少了一箱。'
        self.other='她收了风帆，慢慢地绕过礁石。“走远了吗？”他却答：“你听潮声。”'
        self.reference=[row(self.original)]
        self.held=[row(self.other.replace('她','我'),i,2) for i in range(1,9)]

    def test_same_holdout_and_symmetry_under_swapping_the_drafts(self):
        inputs=deepcopy((self.reference,self.held))
        first=measure(*inputs,self.plain,self.other)
        second=measure(*inputs,self.other,self.plain)
        self.assertEqual(inputs,(self.reference,self.held))
        self.assertEqual(first['coverage'],second['coverage'])
        self.assertEqual(first['baseline'],second['result'])
        self.assertEqual(first['result'],second['baseline'])
        self.assertEqual(first['coverage']['heldOutWindows'],8)
        self.assertEqual(first['coverage']['heldOutCoveredUnits'],first['coverage']['heldOutUnits'])
        for a,b in zip(first['dimensions'],second['dimensions']):
            for key in ('reference','heldOut','heldOutGap','group','label','key'):self.assertEqual(a[key],b[key])
            self.assertEqual(a['baseline'],b['result'])
            self.assertEqual(a['resultGap'],b['baselineGap'])
            self.assertEqual(a['closer'],{'result':'baseline','baseline':'result'}.get(b['closer'],b['closer']))
        self.assertNotIn('score',first)
        self.assertGreaterEqual(len({m['group'] for m in first['dimensions']}),6)
        self.assertGreaterEqual(len(first['sources']),5)
        serialized=json.dumps(first,ensure_ascii=False,allow_nan=False)
        for s in (self.original,self.plain,self.other):self.assertNotIn(s,serialized)

    def test_independent_cues_and_missing_quote_value(self):
        report=measure(self.reference,self.held,self.plain,self.other)
        dims=by_key(report)
        self.assertEqual(dims['quotedShare']['closer'],'result')
        self.assertEqual(dims['thirdPerson']['closer'],'result')
        self.assertGreater(dims['questions']['reference'],0)
        self.assertEqual(dims['quotedShare']['baseline'],0)
        self.assertIsNone(dims['medianQuote']['baseline'])
        self.assertIsNone(dims['medianQuote']['closer'])
        self.assertEqual(dims['medianQuote']['reference'],4)
        self.assertEqual(dims['secondPerson']['reference'],0)
        self.assertEqual(dims['turns']['baseline'],0)
        self.assertEqual(dims['functionDistance']['reference'],0)
        self.assertEqual(dims['repetitions']['closer'],'result')
        self.assertAlmostEqual(dims['quotedShare']['reference'],8/len(craft.keys(self.original)))

    def test_print_cut_does_not_turn_spoken_pronouns_into_narration(self):
        first='她问道：“我在街上找你'
        second='你为何不回来？”她没有说话。'
        single=measure([row(first+second)],[],self.plain,self.other)
        cut=measure([row(second,1),row(first)],[],self.plain,self.other)
        self.assertEqual(cut['coverage']['referenceBridgedQuotes'],1)
        dims=by_key(cut)
        self.assertAlmostEqual(dims['quotedShare']['reference'],.6)
        self.assertEqual(dims['medianQuote']['reference'],12)
        self.assertEqual(dims['firstPerson']['reference'],0)
        self.assertEqual(dims['secondPerson']['reference'],0)
        for key in ('quotedShare','quoteRate','medianQuote','firstPerson','secondPerson','thirdPerson'):
            self.assertEqual(dims[key]['reference'],by_key(single)[key]['reference'])

    def test_every_print_cut_preserves_voice_in_a_mixed_edition(self):
        text='她轻声道：“我看见灯光了．你别慌。"他问：“你何时回来？"我转过身。'
        keys=('quotedShare','quoteRate','medianQuote','firstPerson','secondPerson','thirdPerson')
        def values(rows):
            dims=by_key(measure(rows,[],self.plain,self.other))
            return tuple(dims[key]['reference'] for key in keys)
        expected=values([row(text)])
        for i in range(1,len(text)):
            with self.subTest(cut=i):
                self.assertEqual(values([row(text[:i]),row(text[i:],1)]),expected)

    def test_quotation_continues_across_rows_without_repairing_missing_delimiters(self):
        chunks=['他叫道：“','我只借你的伞','不带别的东西。','"她笑道：“还我就是。”我替他关门。']
        joined=measure([row(''.join(chunks))],[],self.plain,self.other)
        split=measure([row(s,i) for i,s in enumerate(chunks)],[],self.plain,self.other)
        self.assertEqual(split['coverage']['referenceBridgedQuotes'],1)
        for key in ('quotedShare','quoteRate','medianQuote','firstPerson','secondPerson','thirdPerson'):
            self.assertEqual(by_key(split)[key]['reference'],by_key(joined)[key]['reference'])
        unfinished=measure([row(s,i) for i,s in enumerate(chunks[:3])],[],self.plain,self.other)
        self.assertEqual(unfinished['coverage']['referenceBridgedQuotes'],0)
        self.assertEqual(by_key(unfinished)['quotedShare']['reference'],0)
        self.assertIsNone(by_key(unfinished)['medianQuote']['reference'])

    def test_no_voice_bridge_over_skipped_rows_sources_sections_or_blank_paragraphs(self):
        left=row('她问：“我来时')
        right=row('你在哪里？”',1)
        for a,b in ((left,dict(right,seq=3)),(left,dict(right,section=2)),
                    (left,dict(right,chapter=2)),(left,dict(right,source='b')),
                    (left,dict(right,seq=None)),(dict(left,body=left['body']+'\n\n'),right)):
            with self.subTest(a=a,b=b):
                report=measure([a,b],[],self.plain,self.other)
                self.assertEqual(report['coverage']['referenceBridgedQuotes'],0)
                self.assertEqual(by_key(report)['quotedShare']['reference'],0)

    def test_cut_holdout_counts_quoted_words_without_inventing_complete_turns(self):
        first='“我替你关好门了吗'
        second='你还在窗前等我吗？”'
        draft='雪落在屋瓦上无声。'
        report=measure(self.reference,[row(first,3,2),row(second,4,2)],draft,draft)
        coverage=report['coverage']
        self.assertEqual(coverage['heldOutWindows'],2)
        self.assertEqual(coverage['heldOutBridgedQuotes'],1)
        self.assertEqual(coverage['clippedQuoteWindows'],2)
        dims=by_key(report)
        self.assertEqual(dims['quotedShare']['heldOut']['median'],1.)
        self.assertEqual(dims['quoteRate']['heldOut']['median'],0)
        for key in ('medianQuote','firstPerson','secondPerson','thirdPerson'):
            self.assertEqual(dims[key]['heldOut']['n'],0)

    def test_cut_spanning_speech_inside_one_holdout_window_is_counted_once(self):
        halves=['她问：“我在码头等你，','你却上哪儿去了？”他停住脚。']
        draft=''.join(halves)
        report=measure(self.reference,[row(s,i+1,2) for i,s in enumerate(halves)],draft,draft)
        self.assertEqual(report['coverage']['heldOutWindows'],1)
        self.assertEqual(report['coverage']['clippedQuoteWindows'],0)
        for key in ('quotedShare','quoteRate','medianQuote','firstPerson','secondPerson','thirdPerson'):
            metric=by_key(report)[key]
            self.assertEqual(metric['heldOut']['median'],metric['baseline'])

    def test_all_reference_rows_contribute_by_units_not_equal_row_weight(self):
        reference=[row('把把把把'),row('在'*36,1)]
        report=measure(reference,[],'把'*40,'在'*40)
        dims=by_key(report)
        self.assertEqual(report['coverage']['referenceUnits'],40)
        self.assertAlmostEqual(dims['functionRate']['reference'],100)
        self.assertEqual(dims['functionDistance']['closer'],'result')
        self.assertAlmostEqual(dims['lexicalDiversity']['reference'],1/32)
        self.assertEqual(dims['lexicalDiversity']['closer'],'tie')
        self.assertIsNone(dims['medianSentence']['heldOut']['median'])

    def test_real_keyword_alternatives_preserve_word_boundaries_and_original_offsets(self):
        constraints={'交接地点':['灯塔','碼頭'],'信物':['蓝色印章','旧信封'],'port':['port'],'短语':['船灯']}
        story='她拿着旧信封，站在码头边的船。灯亮着，屏幕上写着 Report。'
        report=measure(self.reference,[],self.plain,story,constraints=constraints)
        facts=report['result']['facts']
        self.assertEqual(facts['matched'],2)
        self.assertEqual(facts['groups'],4)
        self.assertAlmostEqual(facts['share'],.5)
        self.assertEqual(facts['missing'],['port','短语'])
        self.assertEqual([story[m['start']:m['end']] for m in facts['hits']],['码头','旧信封'])
        self.assertEqual(report['baseline']['facts']['matched'],0)
        iterator=(iter(group) for group in [['pier','码头'],['信封','letter']])
        report=measure([],[],story,story,constraints=iterator)
        self.assertEqual(report['baseline']['facts'],report['result']['facts'])
        self.assertEqual(report['baseline']['facts']['matched'],2)

    def test_holdout_excludes_duplicate_rows_and_flags_chapter_leakage(self):
        report=measure(self.reference*2,self.reference+[row(self.other,3)]*2,self.plain,self.other)
        coverage=report['coverage']
        self.assertEqual(coverage['referenceRows'],1)
        self.assertEqual(coverage['repeatedReferenceRows'],1)
        self.assertEqual(coverage['heldOutRows'],1)
        self.assertEqual(coverage['excludedRows'],2)
        self.assertEqual(coverage['sharedChapters'],1)
        self.assertTrue(any('相同来源' in message for message in report['limitations']))
        copy=measure(self.reference,[row(self.original,8,8,'b')],self.plain,self.other)
        self.assertEqual(copy['coverage']['sharedBodies'],1)
        self.assertEqual(copy['coverage']['heldOutRows'],1)

    def test_fragment_boundaries_are_nonoverlapping_and_quote_aware(self):
        text='我先问：“大雨落下来了吗？”她道：“落下来了。”'*7
        fragments=list(_fragments([craft._Passage(row(text))],17,10,24))
        self.assertGreater(len(fragments),3)
        self.assertTrue(all(10<=len(f.tokens)<=24 for f in fragments))
        self.assertEqual(''.join(f.body for f in fragments),text)
        self.assertEqual(sum(len(f.quotes) for f in fragments),14)
        draft='雪'*40
        small=[row('青'*18,1,2),row('蓝'*18,3,2)]
        report=measure(self.reference,small,draft,draft)
        self.assertEqual(report['coverage']['heldOutWindows'],0)
        report=measure(self.reference,[small[0],row('蓝'*18,2,2)],draft,draft)
        self.assertEqual(report['coverage']['heldOutWindows'],1)

    def test_exact_near_and_unrelated_reuse_are_distinct(self):
        text='我把青铜钥匙藏进旧书架的暗格里，天亮前独自来到东边的村子。'
        near=text.replace('钥匙','门锁').replace('东边','西边')
        report=measure([row(text)],[],near,text)
        changed=report['baseline']['overlap']['reference']
        exact=report['result']['overlap']['reference']
        self.assertEqual(exact['longestRun'],len(craft.keys(text)))
        self.assertEqual(exact['shingles']['8']['share'],1)
        self.assertLess(changed['longestRun'],exact['longestRun'])
        self.assertGreater(changed['shingles']['8']['share'],0)
        self.assertLess(changed['shingles']['8']['share'],1)
        self.assertEqual(report['result']['overlap']['heldOut']['longestRun'],0)
        self.assertFalse(report['result']['overlap']['heldOut']['checked'])
        self.assertIsNone(report['result']['overlap']['heldOut']['shingles']['3']['share'])
        loc=changed['location']
        self.assertEqual(craft.keys(near[loc['draftStart']:loc['draftEnd']]),
                         craft.keys(text[loc['sourceStart']:loc['sourceEnd']]))

    def test_no_stitching_across_discontinuous_or_unrelated_sources(self):
        a,b='玻璃柜边堆着','没有撬开的锁'
        joined=measure([row(b,1),row(a)],[],a+b,a+b)['result']['overlap']['reference']
        self.assertEqual(joined['longestRun'],len(a+b))
        self.assertNotEqual(joined['location']['ref'],joined['location']['endRef'])
        self.assertEqual(joined['shingles']['8']['share'],1)
        for bad in (row(b,2),row(b,1,2),row(b,1,1,'b')):
            part=measure([row(a),bad],[],a+b,a+b)['result']['overlap']['reference']
            self.assertEqual(part['longestRun'],max(len(a),len(b)))
            self.assertEqual(part['shingles']['8']['share'],0)

    def test_longest_match_and_set_containment_against_direct_enumeration(self):
        rng=Random(15)
        for _ in range(35):
            sample=''.join(rng.choices('风雨云霜',k=40))
            draft=''.join(rng.choices('风雨云霜',k=30))
            echo=measure([row(sample)],[],draft,draft)['baseline']['overlap']['reference']
            lengths=[j-i for i in range(len(draft)) for j in range(i+1,len(draft)+1) if draft[i:j] in sample]
            self.assertEqual(echo['longestRun'],max(lengths,default=0))
            for n in (3,8):
                grams={draft[i:i+n] for i in range(len(draft)-n+1)}
                share=sum(k in sample for k in grams)/len(grams)
                self.assertAlmostEqual(share,echo['shingles'][str(n)]['share'])

    def test_no_closer_claim_on_incomparable_drafts_or_absent_reference(self):
        for refs,first,second in (([],self.other,self.plain),(self.reference,'水',self.plain),
                                  (self.reference,'The rain falls and we wait. '*4,self.plain)):
            report=measure(refs,self.held,first,second)
            self.assertFalse(report['coverage']['comparable'])
            self.assertTrue(all(item['closer'] is None for item in report['dimensions']))
            self.assertIsNone(report['result']['facts']['share'])
            json.dumps(report,allow_nan=False)
        for invalid in ([''],[['好','。']],[[]],[None]):
            with self.assertRaises(ValueError):measure([],[],self.plain,self.other,constraints=invalid)
        with self.assertRaises(ValueError):measure([],[],self.plain,'！？')
        with self.assertRaises(ValueError):measure([],[],None,self.other)
