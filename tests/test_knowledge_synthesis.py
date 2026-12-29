"""Grounding and negative controls across several unrelated local corpora."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge.citations import Citations
from knowledge.store import Store
from knowledge.synthesis import analyze


def row(number,text,source=None,**opts):
    cid=f'{number:012x}'+'f'*12
    return dict(cid=cid,source=f'{source or number:032x}',section=number,seq=number,
                ref='#natsum-source-'+cid,title='笔记',location=f'第 {number} 段',body=text,**opts)


class Synthesis(unittest.TestCase):
    def grounded(self,report,rows):
        by_id={r['cid']:r for r in rows}
        shown=set()
        for q in report['evidence']:
            shown.add(q['cid'])
            original=by_id[q['cid']]
            for k in ('source','title','location','ref'):
                self.assertEqual(q[k],original[k])
            self.assertEqual(q['body'],original['body'][q['start']:q['end']])
        for key in ('relations','comparisons','gaps','followUps'):
            for item in report[key]:
                self.assertTrue(set(item['cids'])<=shown)
                if 'cells' in item:
                    self.assertEqual([c['cid'] for c in item['cells']],item['cids'])
                    for c in item['cells']:
                        original=by_id[c['cid']]['body']
                        self.assertEqual(c['text'],original[c['start']:c['end']])
                        if 'value' in c:self.assertIn(c['value'],c['text'])
        self.assertEqual(json.loads(json.dumps(report,ensure_ascii=False)),report)

    def test_indirect_passage_cannot_discharge_a_second_source_requirement(self):
        from knowledge import study
        data=[row(1,'河道停航，青铜钥匙由值班人收好。'),
              row(2,'青铜钥匙虽出现在照片中，但日期未知。',related=True,contextHint='semantic')]
        result=analyze('青铜钥匙',data)
        self.grounded(result,data)
        self.assertIn('single_source',[x['kind'] for x in result['gaps']])
        _,lines=study.context({'synthesis':result},4096)
        passages={p['cid']:p for p in map(json.loads,lines) if 'cid' in p}
        self.assertTrue(passages[data[1]['cid']]['related'])
        self.assertEqual(passages[data[1]['cid']]['contextHint'],'semantic')
        self.assertNotIn('related',passages[data[0]['cid']])

    def test_indirect_matches_are_neither_scattered_terms_nor_confirmed_values(self):
        rows=[row(1,'北岸水位为10米。',related=True),row(2,'南岸水位为12米。',related=True)]
        for subset in (rows[:1],rows):
            report=analyze('水位',subset)
            self.grounded(report,subset)
            self.assertEqual(report['gaps'][0]['kind'],'indirect_only')
            self.assertCountEqual(report['gaps'][0]['cids'],[x['cid'] for x in subset])
            self.assertTrue(all(p['kind']=='contexts' for p in report['comparisons']))
        rows[0].pop('related')
        report=analyze('水位',rows)
        self.assertEqual(report['gaps'][0]['kind'],'single_source')
        self.assertEqual(report['comparisons'][0]['kind'],'contexts')

    def test_two_hop_expansion_displays_each_link_and_marks_query_local(self):
        rows=[row(1,'夜行人把青铜钥匙塞进斗篷。'),
              row(2,'青铜钥匙上刻着长河船厂的名字。'),
              row(3,'长河船厂去年从荣城迁往西港。'),
              row(4,'岛内雨季连绵不绝。'),row(5,'雨季蔬菜价格波动。')]
        result=analyze('夜行人',rows[:1],samples=rows[1:])
        self.grounded(result,rows)
        self.assertEqual({r['cid'] for r in result['evidence']},{r['cid'] for r in rows[:3]})
        self.assertEqual({r['terms'][0] for r in result['relations']},{'青铜钥匙','长河船厂'})
        bridge=next(f for f in result['followUps'] if f['kind']=='bridge')
        self.assertEqual(bridge['query'],'夜行人 长河船厂')
        self.assertEqual(bridge['cids'],[r['cid'] for r in rows[:3]])
        self.assertTrue(all(f['scope']=='local' for f in result['followUps']))
        self.assertEqual(result,analyze('夜行人',rows[:1],samples=rows[1:]))

    def test_chapter_order_uses_sequence_not_implication_or_event_order(self):
        early=row(2,'Edda had not seen the Aurora ledger.',1,chapter=2)
        late=row(19,'Edda remembered hiding the Aurora ledger.',1,chapter=19)
        result=analyze('Aurora ledger',[late,early])
        self.grounded(result,[late,early])
        self.assertEqual(result['relations'][0]['kind'],'cross_section')
        self.assertEqual(result['relations'][0]['cids'],[early['cid'],late['cid']])
        self.assertEqual(result['comparisons'][0]['kind'],'contexts')
        self.assertIn('not',result['comparisons'][0]['cells'][0]['text'])
        self.assertEqual(result['gaps'][0]['kind'],'single_source')

    def test_figures_remain_bound_to_metric_unit_and_source(self):
        for request,one,two,values in (
            ('Temperature','Temperature was 21.5 °C during filling.',
             'Temperature reached 23 °C at noon.', ['21.5 °C','23 °C']),
            ('水位','北岸的水位为12米。','雨后南岸水位约8米。',['12米','约8米']),
            ('Latency','Median latency: 11–16 ms.','Latency: 22 ms on the backup path.',
             ['11–16 ms','22 ms'])):
            with self.subTest(request=request):
                rows=[row(1,one),row(2,two)]
                report=analyze(request,rows)
                self.grounded(report,rows)
                pair=report['comparisons'][0]
                self.assertEqual(pair['kind'],'reported_values')
                self.assertCountEqual([c['value'] for c in pair['cells']],values)
                self.assertFalse(any(k in pair for k in ('winner','difference','contradiction')))

    def test_noncomparable_figures_and_multiple_candidates_keep_context_only(self):
        first=row(1,'Optics trial. Height was 10 mm.')
        for second in ('Optics trial. Height was 12 cm.',
                       'Optics trial. Width was 12 mm.',
                       'Optics trial. Height was 12 mm. Height was 13 mm.',
                       'Optics trial. Height was 12 mm/s.',
                       'Optics trial. Height was 12 mm².'):
            with self.subTest(second=second):
                report=analyze('optics',[first,row(2,second)])
                # If the only shared sentence is identical, abstain rather
                # than align two unrelated measurements in the next sentence.
                self.assertTrue(all(p['kind']=='contexts' for p in report['comparisons']))
                self.assertTrue(report['relations'])

    def test_inequalities_qualifiers_ranges_and_negative_signs_stay_in_the_value(self):
        for query,left,right in (
            ('水位','超过10米','不足 5 米'),
            ('增长率','约为 2.5%','不超过8%'),
            ('Temperature','about −3 °C','≥ 1 °C'),
            ('Latency','at most 23 ms','11–16 ms'),
            ('Speed','no more than 10 m/s','<= 12 m/s'),
        ):
            with self.subTest(query=query):
                rows=[row(1,f'{query}: {left}。'),row(2,f'{query}: {right}。')]
                report=analyze(query,rows)
                self.grounded(report,rows)
                pair=report['comparisons'][0]
                self.assertEqual(pair['kind'],'reported_values')
                self.assertEqual(pair['aspect'],query.lower())
                self.assertCountEqual([c['value'] for c in pair['cells']],[left,right])

    def test_compound_units_tolerances_and_alternatives_are_never_cut_to_a_scalar(self):
        for query,unit,tails in (
            ('Distance','m',[' / s',' per second','·s⁻¹','–25 m','²','^2','2',' × 9 m']),
            ('Duration','h',[' 30 min',' ± 15 min',' (± 3 min)',' to 60 h']),
            ('Mass','kg',[' / hour',' m−2',' m⁻³',' or 40 kg','/m²']),
            ('温度','℃',['/小时','／分钟',' 每分钟','以上','左右']),
            ('增长率','%',['/年',' ± 1%',' per decade']),
            ('水位','米',[' / 秒','以下','至40米','（±1米）']),
        ):
            for tail in tails:
                with self.subTest(query=query,tail=tail):
                    rows=[row(1,f'{query}: 10 {unit}。'),row(2,f'{query}: 20 {unit}{tail}。')]
                    report=analyze(query,rows)
                    self.grounded(report,rows)
                    pair=report['comparisons'][0]
                    self.assertEqual(pair['kind'],'contexts')
                    self.assertCountEqual([c['text'] for c in pair['cells']],[r['body'] for r in rows])

    def test_do_not_substitute_another_column_or_pick_one_of_two_readings(self):
        for one,two in (
            ('Height unknown. Weight 31 kg.','Height not supplied. Weight 41 kg.'),
            ('Height 12 mm. Height 0.2 m.','Height 13 mm.'),
            ('Height 12 mm.','Height 13 mm. Height 11 mm/year.'),
            ('Height 12 mm.','x'*(340-len(' Height 21 mm'))+' Height 21 mm/day.'),
        ):
            with self.subTest(one=one,two=two):
                rows=[row(1,one),row(2,two)]
                report=analyze('Height',rows)
                self.grounded(report,rows)
                self.assertEqual(report['comparisons'][0]['kind'],'contexts')

    def test_requested_measurement_beats_earlier_irrelevant_column(self):
        rows=[row(1,'Weight: 15 kg. Height: 11 mm. Width: 92 mm.'),
              row(2,'Weight: 18 kg. Height: 20 mm. Width: 98 mm.')]
        report=analyze('height',rows)
        self.grounded(report,rows)
        pair=report['comparisons'][0]
        self.assertEqual(pair['aspect'],'height')
        self.assertCountEqual([c['text'] for c in pair['cells']],['Height: 11 mm.','Height: 20 mm.'])

    def test_subdomains_are_distinct_documents_but_not_distinct_websites(self):
        rows=[row(1,'Report on volcanic ash.',origin='https://en.institute.example/a'),
              row(2,'Volcanic ash on offshore instruments.',origin='https://zh.institute.example/b')]
        report=analyze('volcanic ash',rows)
        self.assertEqual(report['coverage']['evidenceSources'],2)
        self.assertEqual(report['gaps'][0]['kind'],'single_site')

    def test_question_coverage_distinguishes_scattered_terms_from_no_match(self):
        rows=[row(1,'A basalt specimen arrived by sea.'),
              row(2,'The quarry contains an unusual fossil.')]
        report=analyze('basalt',rows,questions=['basalt quarry','glacier','fossil age','specimen'])
        self.grounded(report,rows)
        gaps={g['question']:g for g in report['gaps']}
        self.assertEqual(gaps['glacier']['kind'],'no_terms')
        self.assertEqual(gaps['glacier']['cids'],[])
        self.assertEqual(gaps['basalt quarry']['kind'],'separate_excerpts')
        self.assertEqual(gaps['fossil age']['kind'],'partial_terms')
        self.assertEqual(gaps['specimen']['kind'],'single_source')
        self.assertEqual(report['coverage']['scope'],'sampled_excerpts')

    def test_reprints_and_index_entries_do_not_support_a_second_source(self):
        a=row(1,'木版畫，手工上色。')
        b=row(2,'木版画， 手工上色。')
        nav=row(3,'木版画',refKind='section-start')
        bad=row(4,'木版画的制作工艺。')
        bad['ref']=nav['ref']
        report=analyze('木版画',[a,a,nav,bad],samples=[a,b])
        self.assertEqual([x['cid'] for x in report['evidence']],[a['cid']])
        self.assertEqual(report['coverage']['duplicates'],1)
        self.assertEqual(report['gaps'][0]['kind'],'single_source')
        self.assertEqual(report['relations'],[])

    def test_missing_truncated_and_whole_source_links_do_not_create_passage_evidence(self):
        missing=row(1,'台风期间的巡查。')
        missing.pop('ref')
        bad=[missing]
        for cid in ('a'*12,'b'*32,'c'*24+'x','not-a-passage'):
            bad.append(dict(row(2,'台风期间的巡查。'),cid=cid,ref='#natsum-source-'+cid))
        report=analyze('台风',bad)
        self.assertFalse(report['evidence'])
        self.assertEqual(report['gaps'][0]['kind'],'no_terms')

    def test_clipped_evidence_preserves_codepoint_offsets_and_avoids_heading_matches(self):
        text='📚 家中旧照。'*92+'书中提到雲南红茶的焙火。'+'抗潮纸。'*135
        a=row(1,text)
        b=row(2,'云南红茶的沏泡水温。')
        unrelated=row(3,'复原古代官印的泥工笔记。',heading='云南红茶')
        result=analyze('云南红茶',[a],samples=[b,unrelated])
        self.grounded(result,[a,b,unrelated])
        self.assertEqual(len(result['evidence']),2)
        original=next(r for r in result['evidence'] if r['cid']==a['cid'])
        self.assertGreater(original['start'],0)
        self.assertIn('雲南红茶',original['body'])
        self.assertIn('云南红茶',result['relations'][0]['terms'][0])

    def test_no_hits_empty_and_unrelated_samples_do_not_generate_inferences(self):
        for samples in ([],[row(1,'海床上覆盖碎石。'),row(2,'海床的等深线。')]):
            report=analyze('orchid cultivar',[],samples=samples)
            for name in ('relations','comparisons','evidence'):
                self.assertFalse(report[name])
            self.assertEqual(report['coverage']['evidenceSources'],0)
            self.assertEqual(report['gaps'][0]['kind'],'no_terms')
            self.assertTrue(all(not f['cids'] for f in report['followUps']))

    def test_budget_and_cancellation(self):
        rows=[row(i,'Local balances are recorded each day '+str(i)) for i in range(1,81)]
        report=analyze('balances',rows[:20],samples=rows[20:],limit=3)
        self.assertEqual(len(report['evidence']),3)
        self.assertLessEqual(len(report['relations']),2)
        self.assertLessEqual(len(report['followUps']),3)
        for kwargs in ({'limit':0},{'limit':True},{'questions':'bad'},{'questions':['']}):
            with self.assertRaises(ValueError):analyze('balances',rows,**kwargs)
        ticks=iter([False]*15+[True])
        with self.assertRaises(InterruptedError):
            analyze('balances',rows,cancel=lambda:next(ticks))

    def test_live_store_reopens_all_excerpts_in_scoped_book_without_embedding_service(self):
        with TemporaryDirectory() as temp:
            store=Store(Path(temp),SimpleNamespace(name=None))
            book=store.create('田野录音')['id']
            for i,t in enumerate(('录音带保存前要编号。','清单记载，录音带交接时需双签。','保密录音带。')):
                store.ingest(book,t.encode(),f'file{i}.md')
            raw=store.search(book,'录音带',neural=False)['items']
            ids=[r['source'] for r in raw if '保密' not in r['body']]
            rows=store.search(book,'录音带',sources=ids,neural=False)['items']
            result=analyze('录音带',rows[:1],samples=rows[1:])
            self.grounded(result,rows)
            self.assertEqual(result['coverage']['evidenceSources'],2)
            self.assertNotIn('保密',json.dumps(result,ensure_ascii=False))
            refs=Citations()
            refs.include(result['evidence'])
            for q in result['evidence']:
                cid=refs.expand(q['cid'][:12])
                original=store.read(cid,book=book,sources=ids,before=0,after=0)['items'][0]
                self.assertEqual(original['body'][q['start']:q['end']],q['body'])


if __name__=='__main__':unittest.main()
