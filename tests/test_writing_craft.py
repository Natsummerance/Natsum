"""Reproducible local writing analysis with original, synthetic passages."""
import json
from pathlib import Path
from random import Random
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import craft
from knowledge.store import Store


def source(body,seq=0,name='a',section=1,chapter=1):
    cid=name+str(seq).zfill(23)
    return dict(body=body,seq=seq,section=section,chapter=chapter,source=name,title='Book '+name,
                cid=cid,ref='#natsum-source-'+cid,location=f'第 {seq+1} 段')


def dimensions(report):
    return {d['key']:d for d in report['dimensions']}


class WritingCraft(unittest.TestCase):
    @staticmethod
    def contrasts():
        # Individual sentences are either very short or long, but each scene
        # has a similar median. The old aggregate lower quartile is only 2.
        return [source(f'第{i}站。'+('天亮。女孩问：“你昨夜可曾听见船上的那一阵铃声？”'
                                       '开船。水面上那两条银白的长痕顷刻便不见了。')*6,i)
                for i in range(8)]

    def test_draft_compares_sections_not_individual_sentences(self):
        rows=self.contrasts()
        text='门闩开了。街灯亮了。树叶黄了。车轮响了。'*10
        r=craft.analyze(rows,draft=text)
        self.assertLessEqual(r['stats']['p25Sentence'],r['draftStats']['medianSentence'])
        review=r['comparison']
        self.assertEqual(review['passages'],8)
        self.assertLessEqual(len(review['differences']),3)
        self.assertEqual([item['action'] for item in review['differences']],r['guidance'])
        selected={item['measure'] for item in review['differences']}
        self.assertTrue(selected & {'spread','medianSentence'})
        self.assertIn('quoted',selected)
        self.assertTrue(all(row['draft']<row['p25'] for row in review['differences']))

    def test_draft_does_not_force_changes_or_turn_reprints_into_evidence(self):
        rows=self.contrasts()
        same=rows[0]['body']
        match=craft.analyze(rows,draft=same)
        self.assertEqual(match['comparison']['differences'],[])
        self.assertEqual(len(match['guidance']),1)
        self.assertIn('重合',match['guidance'][0])
        target='等了很久。没听见什么。'*25
        many=craft.analyze([source(same,i) for i in range(14)],draft=target)
        self.assertNotIn('comparison',many)
        self.assertEqual(many['guidance'],[])
        self.assertNotIn('comparison',craft.analyze(rows,draft='一日。两日。三日。'))

    def test_cross_language_and_vastly_different_length_do_not_imply_style_errors(self):
        en=[source(f'Number {i}. '+('The passage was very quiet and she left the table without a word. '*14),i)
            for i in range(8)]
        french='Il fait nuit sur la route et une ombre danse sur le mur de la maison. '*10
        for rows,target in ((en,french),(self.contrasts(),french),(self.contrasts(),'风来了。灯亮了。'*500)):
            report=craft.analyze(rows,draft=target)
            self.assertEqual(report['guidance'],[])
            self.assertNotIn('comparison',report)
        self.assertIsNotNone(craft.analyze(en,draft='The birds left. It was the right hour for all of them. '*13).get('comparison'))

    def test_printed_couplets_and_variable_forms_count_clauses(self):
        # No titles or numeric descriptions are used to infer the form.
        ready=['灯火移江面，船工叩旧门。\n前沙留雁印，凉意满蓑衣。',
               '月亮沉山后，篷窗照远灯。\n小舟冲细雨，半夜过盐城。',
               '楼上钟声短，长桥远水寒。\n行人来又去，纸伞两三开。']
        pieces=[source(text,i) for i,text in enumerate(ready)]
        draft='渡口落潮迟，满城云影。\n船回人未见，灯下夜如何。'
        a=craft.analyze(pieces,draft=draft)
        self.assertEqual(a['clauseLayout'],dict(passages=3,lengths=[5]*4,draftLengths=[5,4,5,5],
                                                draftClauses=4,aligned=False))
        self.assertIn('第 2 个分句',a['guidance'][0])
        self.assertEqual(a['stats']['lineCount'],6)
        self.assertNotIn('clauseLayout',craft.analyze([source(ready[1],i) for i in range(9)]))
        mixed=[source('晓色，'+t.split('，',1)[1],i) for i,t in enumerate(ready)]
        self.assertNotIn('clauseLayout',craft.analyze(pieces+[dict(r,cid='',ref='') for r in mixed]))
        self.assertEqual(craft.analyze(mixed)['clauseLayout']['lengths'],[2,5,5,5])

    def test_supplementary_ideographs_including_folded_han_are_single_characters(self):
        text='橋\U00030000\U00031350\U000323b0\U00033479。'
        a=craft.analyze([source(text)])
        self.assertEqual(a['stats']['unit'],'字')
        self.assertEqual(a['stats']['units'],5)
        self.assertEqual([len(t) for t in craft.keys(text)],[1]*5)

    def test_repeated_actions_are_inspectable_draft_offsets_not_citations(self):
        sample=source('门前有一片落叶。')
        for text,label in [("🌧️ 头天晚上，她把风灯挂在了旧门边。几声橹响，船篷上落下雨点。清晨她从木箱里取出风灯，沿着石板路去了渡口。",'风灯'),
                           ("Before dawn he put the compass in the drawer beside his bunk. The wind turned as he closed the cabin door. At midnight she took the compass from the captain’s coat, then returned to the deck.",'compass')]:
            report=craft.analyze([sample],draft=text)
            trail=next(row for row in report['continuity'] if row['term']==label)
            self.assertEqual([hit['sentence'] for hit in trail['anchors']],[1,3])
            for hit in trail['anchors']:
                self.assertEqual(text[hit['termStart']:hit['termEnd']],label)
                self.assertLessEqual(hit['start'],hit['termStart'])
                self.assertGreaterEqual(hit['end'],hit['termEnd'])
                self.assertIn(hit['cue'],text[hit['start']:hit['end']])
                self.assertNotIn('ref',hit)
        for negative in ("借口总是一样。老周说他早就放好了东西。小周说他早就放好了东西。他们都不再往下说。",
                         '走到门口，看看远处静静的山岗。'*9,
                         '他们都在等这一趟车。'*10+'老张把外套放在旧皮箱里。'):
            self.assertNotIn('continuity',craft.analyze([sample],draft=negative))

    def check_offsets(self,report,rows):
        originals={row['ref']:row['body'] for row in rows}
        def verify(example):
            text=originals[example['ref']]
            self.assertGreaterEqual(example['start'],0)
            self.assertLessEqual(example['end'],len(text))
            self.assertGreater(example['end'],example['start'])
            self.assertLessEqual(len(example['excerpt']),76)
            self.assertEqual(text[example['start']:example['end']],example['excerpt'])
        for item in report['dimensions']:
            for evidence in item['examples']:verify(evidence)
        for match in report.get('overlap',{}).get('matches',[]):
            verify(match)
            if 'endRef' in match:
                self.assertEqual(match['endRef'],match['endEvidence']['ref'])
                verify(match['endEvidence'])
        json.dumps(report,allow_nan=False)

    def test_sequences_show_complete_turns_without_carrying_names_into_patterns(self):
        from knowledge.study import citations,context
        # Mix dialogue, changing narration and strictly patterned lines.
        rows=[source(f'旅客{i}笑道：“这可好？”她放下杯子，摇头道：“再等一等。”',i,section=i)
              for i in range(1,6)]
        rows.extend(source(f'东屋开了第{i}扇窗。便有香气飘进来。过一会儿，灯也熄了。',i,section=i)
                    for i in range(6,10))
        rows.extend(source(f'西村云过岭，东城雨满塘。岸柳低垂叶，沙鸥破晓翔。{i}',i,section=i)
                    for i in range(10,14))
        report=craft.analyze(rows)
        sequences=report['sequences']
        notes=''.join(sequences['observations'])
        self.assertIn('笑道',notes)
        self.assertIn('问号',notes)
        self.assertNotIn('旅客',notes)
        examples=sequences['examples']
        self.assertEqual({e['feature'] for e in examples},{'连续引语','连续叙述','分行与停顿'})
        self.assertEqual(len({e['ref'] for e in examples}),3)
        for e in examples:
            full=next(r['body'] for r in rows if r['ref']==e['ref'])
            self.assertEqual(e['excerpt'],full[e['start']:e['end']])
            if e['feature']=='连续引语':self.assertEqual(len(list(craft.quoted_spans(e['excerpt']))),2)
        seen=set()
        result={'craft':report}
        _,lines=context(result,4500,references=seen)
        self.assertLessEqual(sum(len(line)+1 for line in lines),4500)
        self.assertIn('引语间夹叙',''.join(lines))
        self.assertLessEqual({e['ref'] for e in examples},seen)
        self.assertLessEqual(seen,{x['ref'] for x in citations(result)})
        clean=craft.analyze(reversed(rows),draft='某人说：“不准这么写。”')['sequences']
        self.assertNotIn('不准',str(clean))
        self.assertEqual(notes,''.join(clean['observations']))

    def test_sequences_dont_join_missing_paragraphs_or_assume_all_text_is_dialogue(self):
        rows=[source('He said, “Go down?”\n\nAfter dinner she asked, “Did you?”',i) for i in range(8)]
        report=craft.analyze(rows)
        self.assertFalse(report['sequences']['examples'])
        self.assertIn('said',str(report['sequences']['observations']))
        regular=craft.analyze([source('The cold came in. Frost covered the window. There was nobody left outside.')])
        sample=regular['sequences']['examples'][0]
        self.assertEqual(sample['feature'],'连续叙述')
        self.assertTrue(sample['excerpt'].endswith('.'))
        self.assertFalse(craft.analyze([source('江')])['sequences']['examples'])

    def test_mixed_print_quotes_fullwidth_stops_and_narrator_only_markers(self):
        passage=source('她问道：“我在这里．你何时回来？"她却移开灯，答道：“明日自会回来．"')
        report=craft.analyze([passage])
        stats=report['stats']
        self.assertEqual(stats['quoteCount'],2)
        self.assertEqual(stats['quotedUnits'],15)
        self.assertEqual(stats['medianQuote'],7.5)
        self.assertAlmostEqual(stats['quotedShare'],.6)
        self.assertEqual(stats['personMarkers'],{'三':2})
        self.assertEqual(stats['cueCounts'],{'转折':1})
        self.assertEqual(stats['interwovenQuotes'],1)
        self.assertEqual(stats['sentenceCount'],3)
        self.assertEqual(stats['medianSentence'],7)
        self.check_offsets(report,[passage])

    def test_wrapped_outer_pair_nested_quotes_and_malformed_paragraphs(self):
        text=('“残行\r\n \r\n下一段”他道：“把「帐本」\n拿来．"她道：＂我已取来。”'
              '她说：“残缺的一句。他问：“何时？"')
        self.assertEqual([text[a:b] for a,b in craft.quoted_spans(text)],
                         ['“把「帐本」\n拿来．"','＂我已取来。”','“何时？"'])
        self.assertEqual(craft.analyze([source('水深３．５尺．船重４．２斤．')])['stats']['sentenceCount'],2)
        edge='“'*2000+'开门？”'
        self.assertEqual(craft.analyze([source(edge)])['stats']['quotedUnits'],2)

    def test_representative_citations_and_sparse_features_in_long_prose(self):
        rows=[source('她说：“在这里。”门外忽然响起了一阵急促的脚步声。钟声已经停了。',i)
              for i in range(10)]
        rows[5]['body']=rows[5]['body'].replace('门','□')
        rows[0]['body']+='乌云如同一群燕子。门前雾气仿佛起伏的潮水。'+'雪落满阶。窗下压弯了枝条。'*100
        report=craft.analyze(rows,draft='她独自走过长长的石板路。')
        chosen=dimensions(report)['dialogue']['examples'][0]
        self.assertNotIn(chosen['ref'],(rows[0]['ref'],rows[5]['ref']))
        self.assertFalse(any('喻体' in note or '共用' in note for note in report['guidance']))
        self.check_offsets(report,rows)

    def test_contractions_size_marks_nesting_and_alternate_scripts(self):
        text='“I wouldn’t go,” she said, "because I can\'t.” “Fine!” He held two 8" and 9" nails.'
        stats=craft.analyze([source(text)])['stats']
        self.assertEqual(stats['quoteCount'],3)
        self.assertEqual(stats['personMarkers'],{'三':2})
        self.assertEqual(stats['unit'],'词')
        self.assertEqual(stats['interwovenQuotes'],1)
        self.assertEqual(craft.analyze([source('„Guten Tag“, sagte er. « Bonsoir ! »')])['stats']['quoteCount'],2)
        self.assertEqual(craft.analyze([source('「彼は『月』と答えた」')])['stats']['quoteCount'],1)
        self.assertEqual(craft.analyze([source('„Wo bist du?“, hörst du mich?')])['stats']['personMarkers'],{'二':1})

    def test_one_work_close_reading_and_revision_without_cross_work_plot(self):
        paragraphs=['我踩上栈桥。铜铃裹着青布。于是我停住脚。','我推开漆门。铜铃沉在水底，恍若一条金鱼。',
                    '我拐过城角。谁在摇铜铃？我先回头。','她却停住：“我方才已经听见了。”她低声问：“你在等谁？”',
                    '她敲了敲木门，问：“门外下雨了吗？”他轻声答：“还在下呢。”',
                    '他提灯：“不走了？”她却站起：“我想去山上看看。”']
        rows=[source(text,i,chapter=i+1) for i,text in enumerate(paragraphs)]
        report=craft.analyze(reversed(rows),draft='我一阵风似的冲过只有细雨跟得上我的山岗打算在最远处将这件事说清楚。')
        dims=dimensions(report)
        self.assertEqual(report['stats']['quoteCount'],6)
        self.assertEqual(report['draftStats']['quoteCount'],0)
        self.assertEqual(len(dims['progression']['examples']),2)
        self.assertEqual(len(dims['recurrence']['examples']),2)
        self.assertIn('铜铃',dims['recurrence']['observations'][0])
        self.assertEqual(report['stats']['cueCounts'],{'转折':2,'承接':1,'比拟':1})
        self.assertTrue(any('第 1 句' in note for note in report['guidance']))
        self.assertTrue(any('引语' in note for note in report['guidance']))
        self.assertEqual(report['overlap']['matches'],[])
        self.check_offsets(report,rows)
        unrelated=[source(text,i,'a' if i<3 else 'b') for i,text in enumerate(paragraphs)]
        self.assertNotIn('progression',dimensions(craft.analyze(unrelated)))
        duplicates=[source('我推开漆门。',i) for i in range(3)]
        self.assertNotIn('recurrence',dimensions(craft.analyze(duplicates)))

    def test_poem_short_measure_and_overlap_even_when_the_next_word_also_matches(self):
        poem=source('雪入寒江白，云扶一叶舟。\n风从江岸起，风从石上收。\n乌篷闻短笛，碧水照新秋。\n谁复携双桨？霜灯落小楼。')
        report=craft.analyze([poem],draft='乌篷闻短笛，碧莲入池塘。')
        self.assertEqual(report['stats']['lineCount'],4)
        self.assertEqual(report['stats']['equalPairs'],7)
        self.assertEqual(report['stats']['echoPairs'],1)
        self.assertEqual(report['overlap']['longestRun'],6)
        self.assertEqual(report['overlap']['matches'][0]['excerpt'],'乌篷闻短笛')
        self.assertTrue(any('等长' in note for note in report['guidance']))
        self.check_offsets(report,[poem])

    def test_non_chinese_keys_unicode_offsets_and_quoted_evidence(self):
        original=source('À la tombée du jour, les lanternes oscillent entre les feuilles mortes. « Qui te suit ? »')
        draft='⚓ A\u0300 LA TOMBE\u0301E DU JOUR / les lanternes oscillent entre les feuilles mortes !'
        report=craft.analyze([original],draft=draft)
        match=report['overlap']['matches'][0]
        self.assertEqual(report['stats']['personMarkers'],{})
        self.assertEqual(match['length'],12)
        self.assertEqual(match['draftStart'],2)
        self.assertEqual(craft.keys(draft[match['draftStart']:match['draftEnd']]),craft.keys(match['excerpt']))
        self.assertEqual(craft.keys('學習號碼ＡＢ學１'),craft.keys('学习号码 ab 学 1'))
        self.check_offsets(report,[original])

    def test_extra_checks_are_excluded_from_the_sample_and_matched_by_reference(self):
        row=source('田野的晚风悄悄拂过窗棂。河畔的炊烟，沿着水面刚好遮住了归来的小舟。我等了很久。')
        extra=source('忽然听见窗外的雨声渐渐消散在竹林之间。',1)
        draft='他走下楼。忽然听见，窗外的雨声渐渐消散在竹林之间！'
        before=craft.analyze([row])
        unchanged=craft.analyze([row],draft=draft)
        report=craft.analyze([row,row],draft=draft,checks=iter([extra,row,extra]))
        self.assertEqual(report['stats'],before['stats'])
        self.assertEqual(report['dimensions'],unchanged['dimensions'])
        self.assertEqual(report['sampledPassages'],1)
        self.assertEqual(report['overlap']['checkedPassages'],2)
        self.assertEqual(report['overlap']['additionalPassages'],1)
        self.assertEqual(report['overlap']['matches'][0]['ref'],extra['ref'])
        self.assertFalse(unchanged['overlap']['matches'])
        self.assertIsNone(report['draftStats']['lexicalDiversity'])
        self.check_offsets(report,[row,extra])

    def test_do_not_create_sequences_across_sources_chapters_or_skipped_chunks(self):
        a,b='连廊外的青石板上','长出一列矮小的野竹'
        first=source('我进了会堂。'+a)
        last=source(b+'。她独自走上连廊。',1)
        draft='一眼望去，'+a+b+'。'
        report=craft.analyze([last],draft=draft,checks=[first])
        match=report['overlap']['matches'][0]
        self.assertEqual(match['excerpt'],a)
        self.assertEqual(match['endEvidence']['excerpt'],b)
        self.assertEqual(match['length'],len(a+b))
        self.check_offsets(report,[first,last])
        for changed in (dict(seq=2),dict(section=2),dict(chapter=2),dict(source='b')):
            with self.subTest(changed):
                invalid=craft.analyze([first,dict(last,**changed)],draft=draft)
                self.assertEqual(invalid['overlap']['longestRun'],len(b))
                self.assertFalse(invalid['overlap']['matches'])

    def test_repetition_and_fixed_window_lexical_measure(self):
        row=source('暖暖的灯照着门。细细的雨洒在门。薄薄的纸贴着门。'*2)
        result=craft.analyze([row],draft='月亮'*22)
        self.assertEqual(result['stats']['doubles'],6)
        self.assertEqual(result['stats']['window'],32)
        self.assertEqual(result['draftStats']['window'],32)
        self.assertAlmostEqual(result['draftStats']['lexicalDiversity'],2/32)
        self.assertGreater(result['stats']['lexicalDiversity'],result['draftStats']['lexicalDiversity'])
        self.assertTrue(any('句收在' in item for item in dimensions(result)['lexicon']['observations']))

    def test_exact_run_against_brute_force_oracle(self):
        rand=Random(41)
        for _ in range(80):
            text=''.join(rand.choices('左右上下',k=rand.randrange(1,55)))
            draft=''.join(rand.choices('左右上下',k=rand.randrange(1,40)))
            lengths=[j-i for i in range(len(draft)) for j in range(i+1,len(draft)+1) if draft[i:j] in text]
            found=craft.analyze([source(text)],draft=draft)['overlap']['longestRun']
            self.assertEqual(found,max(lengths,default=0))

    def test_empty_cancel_and_no_unrequested_access(self):
        def forbidden():
            raise AssertionError('A style-only request should not read extra checks.')
            yield
        result=craft.analyze([source('。…？')],checks=forbidden())
        self.assertFalse(result['dimensions'])
        self.assertEqual(result['stats']['units'],0)
        self.assertIsNone(result['stats']['quotedShare'])
        self.assertNotIn('overlap',result)
        with self.assertRaises(InterruptedError):craft.analyze([],cancel=lambda:True)
        with self.assertRaises(ValueError):craft.analyze([],draft=123)
        result=craft.analyze([],draft='小径尽头的路灯都照在我的雨伞上',checks=[source('小径尽头的路灯都照在我的雨伞上')])
        self.assertEqual(result['sampledPassages'],0)
        self.assertEqual(result['overlap']['additionalPassages'],1)
        self.assertTrue(result['overlap']['matches'])

    def test_real_store_sampling_scope_and_verifiable_readback(self):
        with TemporaryDirectory() as directory:
            store=Store(Path(directory),SimpleNamespace(name=None))
            book=store.create('手记')['id']
            manuscript='\n'.join(f'# 第{i}章\n行至第{i}座桥，我望着远处的渡船。船夫招手道：“请上船。”' for i in range(1,9))
            selected=store.ingest(book,manuscript.encode(),'手记.md')['id']
            store.ingest(book,'门前下过一场大雪。'.encode(),'别篇.md')
            rows=store.sample(book,sources=[selected],start=2,end=7,limit=6)
            report=craft.analyze(rows)
            self.assertEqual(report['sampledSources'],1)
            self.assertEqual(report['sampledPassages'],6)
            self.assertEqual(report['stats']['quoteCount'],6)
            self.check_offsets(report,rows)
            for row in rows:
                self.assertTrue(2<=row['chapter']<=7)
                original=store.read(row['cid'],book=book,sources=[selected],before=0,after=0)['items'][0]
                self.assertEqual(original,row)
