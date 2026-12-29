"""Isolated exercise. --measure for 66 MiB, --measure 4096 --documents 8 for the multi-file run."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
from statistics import median
import sys
import tempfile
from time import perf_counter
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge.store import Store
from knowledge import study


def exercise(target,shard_bytes):
    with tempfile.TemporaryDirectory(prefix='natsum-corpus-scale-') as directory:
        root=Path(directory)
        source=root/'collection.MD'
        # No external work, test fixture or network request is required.
        words=['雪夜','夏日','春汛','荒原','浅湾','雨林','沙丘','潮汐','山川','岩洞','南风']
        number=0
        with source.open('wb') as file:
            while file.tell()<target:
                number+=1
                file.write(f'# 第{number}章 笔记\n本章记录 chronicle{number}。\n'.encode())
                for k in range(48):
                    first=words[(number+k)%len(words)]
                    second=words[(number*7+k)%len(words)]
                    file.write((f'他在{first}里举起灯，看着影子逐渐移向岸边。'
                                f'“{second}的船已经走了。”记录员收回空白的地图，写下第 {number*48+k} 行。\n').encode())
        size=source.stat().st_size
        def disk():
            return sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
        last=peak=0
        def progress(read,total):
            nonlocal last,peak
            if not (last<=read<=total==size):raise AssertionError('progress')
            last=read
            peak=max(peak,disk())
            if peak>800*1024**2:raise AssertionError('temporary disk budget')
        store=Store(root,SimpleNamespace(name=None))
        book=store.create('规模验收')['id']
        start=perf_counter()
        with source.open('rb') as file:
            item=store.ingest_stream(book,file,source.name,size=size,shard_bytes=shard_bytes,progress=progress)
        imported=perf_counter()-start
        store=Store(root,SimpleNamespace(name=None))
        start=perf_counter()
        target=max(1,number*9//10)
        found=study.search(store,book,f'chronicle{target}',mode='quote',neural=False)
        searched=perf_counter()-start
        first=found['items'][0]
        actual=store.read(first['cid'],source=item['id'],book=book,before=0,after=0)['items'][0]
        if first['chapter']!=target or actual['body']!=first['body']:raise AssertionError('citation drift')
        start=perf_counter()
        sampled=store.sample(book,limit=24)
        sampled_time=perf_counter()-start
        used=disk()
        peak=max(peak,used)
        if (not sampled or sampled[0]['chapter']!=1 or sampled[-1]['chapter']!=number or
                item['shards']<=found['corpus']['shardsOpened'] or last!=size):
            raise AssertionError('incomplete coverage or unbounded lookup')
        store.remove(book)
        if any(store.corpus.iterdir()) or any(store.files.iterdir()):raise AssertionError('not retired')
        return {'inputBytes':size,'chars':item['chars'],'segments':item['segments'],'sections':item['sections'],
                'shards':item['shards'],'shardTargetBytes':shard_bytes,'opened':found['corpus']['shardsOpened'],
                'candidates':found['corpus']['candidates'],'chapterFound':target,'sampled':len(sampled),
                'importSeconds':round(imported,3),'lookupMs':round(searched*1000,2),
                'sampleMs':round(sampled_time*1000,2),'libraryBytes':used-size,'testDiskBytes':peak}


class SizeSmoke(unittest.TestCase):
    def test_many_shards_small_budget(self):
        result=exercise(480*1024,32*1024)
        self.assertGreater(result['shards'],12)
        self.assertEqual(result['opened'],1)


def _generate(file,target,index):
    words=('浓雾 岩壁 瓦房 窑洞 水井 栈道 炉火 棕榈 山谷 云层 松林 碎石 寒风 溪流 小巷 拱桥 白鹭 '
           '干草 黄昏 灯光 晨曦 花岗岩 旧墙 石阶 西岭 北坡 南门 东风 大雁 鹅卵石 重楼 石榴').split()
    subjects='行人 司机 艺人 学者 木匠 画家 邮差 船工 诗人 教师 商人 渔夫 仓管员 园丁 铁匠'.split()
    chapter=0
    while file.tell()<target:
        chapter+=1
        rows=[f'# 第{chapter}章 旅行日志\n本次记录 ref{index:02d}sec{chapter:06d}。']
        for k in range(42):
            a=words[(index*3+chapter+k*5)%len(words)]
            b=words[(index*11+chapter*7+k*3)%len(words)]
            subject=subjects[(index+chapter*5+k*7)%len(subjects)]
            rows.append(f'{subject}在{a}边上停下脚步，望见远处的{b}。'
                        f'“明天还会有人来吗？”记录员放下地图，写下 {chapter*42+k} 号的见闻。')
        file.write(('\n'.join(rows)+'\n').encode())
    return chapter


def measure_many(mib,documents):
    """Measure with the runtime defaults. Never reuse a real library or model."""
    from knowledge.corpus import SHARD_BYTES
    if not 1<=documents<=16 or not documents*2<=mib<=8192:raise ValueError('invalid measurement size')
    target=mib*1024**2
    with tempfile.TemporaryDirectory(prefix='natsum-corpus-mix-') as directory:
        root=Path(directory)
        if shutil.disk_usage(root).free<target*8+5*1024**3:raise RuntimeError('insufficient space')
        store=Store(root,SimpleNamespace(name=None))
        book=store.create('混合集合')['id']
        normal=store.ingest(book,'记录员见过 liminalgarden 的候鸟。'.encode(),'候鸟.txt')
        def disk():return sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
        peak=0
        def watch(read,total):
            nonlocal peak
            if read==total or read%(8*1024**2)<1024**2:
                peak=max(peak,disk()+total)
                if peak>target*8+128*1024**2:raise AssertionError('temporary disk budget')
        start=perf_counter()
        items=[]
        chapters=[]
        for index in range(documents):
            with tempfile.TemporaryFile(dir=root) as file:
                chapters.append(_generate(file,target//documents,index))
                size=file.tell()
                file.seek(0)
                items.append(store.ingest_stream(book,file,f'第{index+1}册.MD',size=size,progress=watch))
        imported=perf_counter()-start
        store=Store(root,SimpleNamespace(name=None))
        probes=[]
        def query(text,**kwargs):
            start=perf_counter()
            data=study.search(store,book,text,neural=False,**kwargs)
            ms=round((perf_counter()-start)*1000,2)
            probes.append((ms,data['corpus']['shardsOpened'],data['corpus']['candidates']))
            return data['items']
        rare=[]
        for i,n in enumerate(chapters):
            for chapter in (1,n//2,n):
                target_text=f'ref{i:02d}sec{chapter:06d}'
                found=query(target_text,mode='quote')
                if len(found)!=1 or found[0]['chapter']!=chapter or found[0]['source']!=items[i]['id']:
                    raise AssertionError('rare hit')
                if store.read(found[0]['ref'],book=book,before=0,after=0)['items'][0]['body']!=found[0]['body']:
                    raise AssertionError('wrong passage')
                rare.append(probes[-1])
        common=[]
        sites=[]
        for text in ('记录员','地图','旅行日志','停下脚步','明天','见闻','远处','写下','有人','放下'):
            hits=query(text)
            if not hits:raise AssertionError('missing common term')
            common.append(probes[-1])
            sites.append(len({r['source'] for r in hits}))
        queries=['liminalgarden','ref00sec000001',f'ref{documents-1:02d}sec{chapters[-1]:06d}']
        mixed=query(' '.join(queries),questions=queries,limit=8)
        if (not all(any(q in hit['body'] for hit in mixed) for q in queries)
                or normal['id'] not in {r['source'] for r in mixed}):
            raise AssertionError('mixed sources or multiple questions lost')
        begin=perf_counter()
        samples=store.sample(book,limit=65)
        sampled=round((perf_counter()-begin)*1000,2)
        spans=[]
        for item,n in zip(items,chapters):
            values=[r['chapter'] for r in samples if r['source']==item['id']]
            if not values or min(values)!=1 or max(values)!=n:raise AssertionError('sampling did not span sources')
            spans.append([len(values),min(values),max(values)])
        counter=0
        def stop():
            nonlocal counter
            counter+=1
            return counter>=5
        begin=perf_counter()
        try:study.search(store,book,'记录员',cancel=stop,neural=False)
        except InterruptedError:cancel_ms=round((perf_counter()-begin)*1000,2)
        else:raise AssertionError('search did not cancel')
        used=disk()
        try:
            import resource
            peak_rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*(1 if sys.platform=='darwin' else 1024)
        except ImportError:peak_rss=None
        begin=perf_counter()
        store.remove(book)
        removed=round(perf_counter()-begin,3)
        if any(store.corpus.iterdir()) or any(store.files.iterdir()):raise AssertionError('not retired')
        def summary(values):
            return {'hits':len(values),'medianMs':round(median(v[0] for v in values),2),
                    'maxMs':max(v[0] for v in values),'maxShards':max(v[1] for v in values),
                    'maxCandidates':max(v[2] for v in values)}
        return {'inputBytes':sum(item['bytes'] for item in items),'chars':sum(i['chars'] for i in items),
                'segments':sum(i['segments'] for i in items),'shards':sum(i['shards'] for i in items),
                'shardTargetBytes':SHARD_BYTES,'chapters':chapters,'documents':documents,
                'generateAndImportSeconds':round(imported,3),'rare':summary(rare),'common':summary(common),
                'commonSourceCounts':sites,'multiNeedleMs':probes[-1][0],'mixedHits':len(mixed),
                'sampleSpans':spans,'sampleMs':sampled,'cancelMs':cancel_ms,
                'libraryBytes':used,'testDiskBytes':peak,'rssBytes':peak_rss,'removeSeconds':removed}


if __name__=='__main__':
    if '--measure' in sys.argv:
        parser=argparse.ArgumentParser()
        parser.add_argument('--measure',type=int,nargs='?',const=66)
        parser.add_argument('--documents',type=int,default=1)
        args=parser.parse_args()
        result=(exercise(66*1024**2,1024**2) if (args.measure,args.documents)==(66,1)
                else measure_many(args.measure,args.documents))
        print(json.dumps(result,ensure_ascii=False,sort_keys=True))
    else:unittest.main()
