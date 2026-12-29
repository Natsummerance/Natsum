"""Offline retrieval on a checksum-pinned public edition and synthetic logs.

Pass pg24264.txt. The default needs neither a network nor a model.
Optionally use --gateway (an existing local retrieval service) or
--plugin <archive directory> --node <binary> for a fresh private E5 index.
Positive labels mark potentially relevant chapters, not validated answers.
"""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import median
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import retrieval as R
from knowledge.store import Store
from live_novel_study import DIGEST
from live_corpus_retrieval import embed_pending, isolated_engine
from knowledge import study

EVENTS=[('女娲补天剩下的石头搁在什么地方',1),('冷子兴谈荣国府',2),('林黛玉进贾府',3),('刘姥姥一进荣国府',6),('贾宝玉梦游太虚幻境',5),('元妃省亲',18),('黛玉葬花',27),('宝玉挨打',33),('海棠诗社',37),('刘姥姥吃茄鲞',41),('香菱学诗',48),('晴雯补雀金裘',52),('探春理家',56),('群芳夜宴掣花签',63),('抄检大观园',74),('黛玉焚稿断痴情',97),('宝玉出家',120)]
# labels supplied from the public chapter headings and corresponding episodes
# before running variants. Honor names, titles and conventional retellings.
HELD=[
 ('贾雨村判葫芦案',4),('宝玉会秦钟',7),('顽童闹学堂',9),('张太医给秦可卿看病',10),('王熙凤害贾瑞',12),
 ('凤姐协理宁国府',13),('宝玉见北静王',14),('王熙凤弄权铁槛寺',15),('元春入宫',16),('大观园题匾额',17),
 ('宝玉黛玉共读西厢记',23),('林黛玉听牡丹亭',23),('马道婆施法',25),('宝钗扑蝶',27),('蒋玉菡赠茜香罗',28),
 ('龄官画蔷',30),('晴雯撕扇',31),('金钏投井',32),('莺儿打络子',35),('林黛玉夺菊花诗魁',38),
 ('鸳鸯牙牌令',40),('刘姥姥游大观园',40),('王熙凤泼醋',44),('鸳鸯拒婚',46),('薛蟠被打',47),
 ('芦雪庵联诗',50),('宝琴怀古诗',51),('宁国府祭祖',53),('紫鹃试宝玉',57),('湘云醉卧芍药',62),
 ('尤三姐自刎',66),('凤姐大闹宁国府',68),('尤二姐吞金',69),('黛玉重建桃花社',70),('凹晶馆联诗',76),
 ('宝玉祭晴雯',78),('迎春出嫁',79),('贾母赏海棠',94),('元妃病逝',95),('贾母散财',107),
 ('贾母去世',110),('鸳鸯殉主',111),('妙玉被劫',112),('贾宝玉中举',119)]
# Independently worded task prompts from the headings. Each has two anchors.
LONG=[
 ('冷子兴讲述荣国府家族兴衰是在哪一回',2),('贾宝玉初见林黛玉时为什么摔玉',3),
 ('为秦可卿办丧事时王熙凤怎么帮忙料理宁国府',13),('元妃省亲在园子里怎么给各处题名',18),
 ('林黛玉在园中听到牡丹亭唱词后有什么反应',23),('素日爱打扮的晴雯为什么在院子里撕扇子',31),
 ('贾政为什么吩咐小厮打宝玉的板子',33),('史湘云邀请大家吃螃蟹作菊花诗',38),
 ('刘姥姥看着贾府里一道茄子菜问起做法',41),('鸳鸯拒绝给贾赦做妾当众剪发',46),
 ('香菱跟黛玉学写诗最后作成咏月诗',48),('宝玉到栊翠庵向妙玉讨红梅',50),
 ('凤姐生病后探春改革大观园管理开支',56),('史湘云喝醉酒以后独自睡在芍药丛里',62),
 ('尤三姐为柳湘莲用鸳鸯剑自尽',66),('探春为什么在抄检大观园时打王善保家的',74),
 ('晴雯死后宝玉写了什么样的芙蓉女儿诔',78),('贾府的通灵宝玉丢失在什么场合',94),
 ('贾宝玉和薛宝钗成婚时林黛玉正在做什么',97),('贾政在大雪天的船上见到光头的宝玉',120)]
NEGATIVE=['怎样维修喷气式发动机','伽利略望远镜','怎样训练神经网络','沿海渔船的柴油机滤芯','火星着陆器的温控器','保温电池蜂鸣','卫星诊断码','红外光谱仪','原子钟校时','实验室避震柜']
# Adversarial negatives include one genuine actor or topic, but a missing
# event. Do not infer support or absence of an episode from one shared noun.
HARD_NEG=['宝玉开车','探春发电','林黛玉登月','贾政开飞机','薛宝钗修理柴油机','晴雯编程','大观园的无线电设备','黛玉冰箱','刘姥姥发短信','王熙凤早上搭高铁']
# Entirely invented maintenance notebook, different vocabulary and scales.
NONBOOK=[
 ('卸货台称重','工人把天平的砝码拿走，再给秤盘擦拭除尘。'),
 ('厂区检修记录','林越拆开水泵，取下密封圈，把新的圈压了回去。复查水泵不再漏水。'),
 ('车间照明','水泵房装过的日光管没有再闪。林越带着水泵记录去照明组。'),
 ('仓库交接','采购新电机的合同刚刚签署。旧电机由后勤领取。'),
 ('电机维修','更换轴承后，原本振动的电机恢复运转。电机绕组温度也下降了。'),
 ('维修费用','林越交来水泵和电机的预算，本月还要追加两套洁净用具。'),
 ('潮汐站观测','风暴过后，周颖给海岸的潮位计校准时钟。潮位计漂移减小。'),
 ('湿地记录','周颖在木桥上装了照相机，观察水鸟夜间进食。照相机内存储了十一张照片。'),
 ('河道水质','采样瓶的上盖已损坏。周颖准备更换上盖。水质采样因风浪延迟。'),
 ('工作船整修','船长负责把照相机搬回岸上，记录电池容量。校准服务排到下个月。'),
 ('旧表检验','检修工拿到了一台老式潮位计，校验潮位计的水压读数。'),
 ('船体检验','两条工作船被拖上岸。更换干船坞的轨枕需要两人。'),
 ('造纸工艺','吕松把竹料一遍遍切细，竹料切完就放进碓里。竹丝切成短节后再打浆。'),
 ('档案修复','吕松摊平潮湿的信纸，用吸水纸缓缓吸干纸面上的水。'),
 ('制浆培训','师傅讲解打浆时的姿势，吕松记录课程表。'),
 ('路边摊档','摊主给小朋友切开蜜瓜，又卖了三包信纸。'),
]
NONQUERIES=[
 ('水泵漏水',2),('水泵密封圈',2),('照明日光管',3),('电机轴承',5),('电机温度下降',5),
 ('水泵预算',6),('周颖校准潮位计',7),('潮位计时钟',7),('周颖观察水鸟',8),('照相机拍摄水鸟',8),
 ('周颖更换上盖',9),('周颖水质采样',9),('潮位计水压',11),('工作船上岸',12),('吕松切竹',13),('吕松打浆',13),
 ('吕松修复信纸',14),('吕松上课',15),('摊主切蜜瓜',16)]
NONNEG=['卫星导航信号','给直升机更换螺旋桨','深海潜艇失速','上帝粒子探测器','大气层异常电离','发射延迟告警','无人机固件升级']


def other_headings(lib):
    store,book,sid=lib
    used={ch for _,ch in EVENTS+HELD}
    suffixes=[]
    for row in store.outline(book,sid):
        if row['chapter'] in used:continue
        title=R.normal(row['heading']).translate(R.HAN_FOLD)
        for part in title.split(' ')[1:]:
            if 7<=len(part)<=10 and all(R.CJK.match(c) for c in part):
                suffixes.append((part[:2]+part[-2:],row['chapter']))
                break
    return suffixes


def diagnostics(big=False):
    entries=list(NONBOOK)
    if big:
        entries.append(('信标值守','信标的时钟每日都要核对。把信标发出的脉冲与标准时间逐一校正。'))
        entries.extend((f'校验台 {i}',f'送检登记 {i}。仪器须交给计量室校准，由值班员签名。') for i in range(14))
        entries.extend((f'日常清点 {i}',f'清点表 {i}。水泵、电机、照相机、潮位计、采样瓶和信标均已确认。') for i in range(150))
    return '\n'.join(f'# 第{i}章 {heading}\n{body}' for i,(heading,body) in enumerate(entries,1)).encode()


def negative(items):
    return [(s,None) for s in items]


def library(root,data,name,engine):
    store=Store(root,engine)
    book=store.create('独立对照')['id']
    source=store.ingest(book,data,name)['id']
    if engine.name:
        while embed_pending(store,batch=8):pass
        info=store.list(book)['sources'][0]
        if info['segments']!=info['indexed']:raise RuntimeError('Incomplete source index')
    return store,book,source


def evaluate(lib,cases):
    store,book,source=lib
    result=[]
    for query,chapter in cases:
        start=time.perf_counter()
        data=study.search(store,book,query,neural=bool(store.encoder.name),limit=8)
        if store.encoder.name and (data.get('degraded') or data.get('indexPending')):
            raise RuntimeError('Retrieval unavailable or indexing pending')
        elapsed=round((time.perf_counter()-start)*1000,2)
        items=data['items']
        assert all(r['source']==source for r in items)
        assert all(r.get('related') for r in items if r.get('contextHint'))
        chapters=[r['chapter'] for r in items]
        rank=chapters.index(chapter)+1 if chapter is not None and chapter in chapters else 0
        if rank:
            row=items[rank-1]
            opened=store.read(book=book,ref=row['ref'],before=0,after=0)['items']
            assert len(opened)==1 and opened[0]['source']==source and opened[0]['body']==row['body']
        result.append(dict(rank=rank,returned=bool(items),ms=elapsed,flagged=bool(data.get('unmatchedTerms')),
                           direct=bool(rank and not items[rank-1].get('related')),
                           unmarked=any(not r.get('related') for r in items),
                           indirect=sum(bool(r.get('contextHint')) for r in items)))
    ms=sorted(r['ms'] for r in result)
    out=dict(n=len(result),medianMs=round(median(ms),2),p90Ms=ms[int(len(ms)*.90)],
             needsVerification=sum(r['flagged'] for r in result),indirect=sum(r['indirect'] for r in result))
    if cases[0][1] is None:
        out.update(returned=sum(r['returned'] for r in result),
                   directWithoutWarning=sum(r['unmarked'] and not r['flagged'] for r in result),
                   withoutWarning=sum(r['returned'] and not r['flagged'] for r in result))
    else:
        out.update({'hit'+str(k):sum(0<r['rank']<=k for r in result) for k in (1,3,5,8)})
        out['rank']=[r['rank'] for r in result]
        out['direct']=sum(r['direct'] for r in result)
    return out


def main(args):
    raw=args.edition.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=DIGEST:raise ValueError('Unexpected edition')
    with isolated_engine(args) as (root,engine):
        novel=library(root/'novel',raw,'紅樓夢.txt',engine)
        assert [r['chapter'] for r in novel[0].outline(*novel[1:])]==list(range(1,121))
        technical=library(root/'technical',diagnostics(),'手册.md',engine)
        stress=library(root/'stress',diagnostics(True),'混合记录.md',engine)
        groups={
            'seed':(novel,EVENTS),
            'queries':(novel,[('请问'+q+'是在哪一回？',ch) for q,ch in EVENTS]),
            'events':(novel,HELD),'questions':(novel,LONG),'headings':(novel,other_headings(novel)),
            'negative':(novel,negative(NEGATIVE)),'hard':(novel,negative(HARD_NEG)),
            'technical':(technical,NONQUERIES),'tech_neg':(technical,negative(NONNEG)),
            'stress':(stress,NONQUERIES+[('信标校准',17)]),
            'stress_neg':(stress,negative(NONNEG+['信标充电','潮位计炒股','水泵上网']))}
        report={}
        for name,values in groups.items():
            report[name]=evaluate(*values)
            if engine.name:
                print('completed',engine.name,name,len(values[1]),file=sys.stderr,flush=True)
        print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('edition',type=Path)
    runtime=p.add_mutually_exclusive_group()
    runtime.add_argument('--plugin',type=Path)
    runtime.add_argument('--gateway',action='store_true')
    p.add_argument('--node',type=Path)
    args=p.parse_args()
    args.lexical=not (args.plugin or args.gateway)
    main(args)
