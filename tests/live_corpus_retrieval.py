"""Opt-in mixed-store retrieval benchmark, entirely local.

Use --plugin FILES --node NODE with the verified optional E5 archives, or
--gateway for an already running local Qwen retrieval gateway. This uses
original multilingual fixture records, no private inputs, cloud API or downloads.
"""
import argparse
from contextlib import closing,contextmanager
import io
import json
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend/natsum-service'))
from knowledge.neural import LocalEncoder,embed_pending
from knowledge.store import Store
from knowledge.corpus_semantic import DIRECT,SIGNATURE_SCAN

# The locations are fixed before ranking. Do not use question text, chapter
# numbers or the file names to find answers. Ordinary files share the book.
QUESTIONS=[
    (17,'怎样用夜空里的星星确定船只所在的纬度？',
     'Navigators at sea estimated latitude by measuring the altitude of the North Star above the horizon with a sextant.'),
    (68,'什么原因使海底的珊瑚大面积变白？',
     'During marine heat waves, corals expel the algae that live inside them, causing widespread reef bleaching.'),
    (83,'地震发生后如何用两种震波的时差估算震中距离？',
     'Seismologists use the time difference between arriving primary and secondary waves to estimate the distance to the epicenter.'),
    (149,'怎样为在黑暗洞穴里飞行的动物定位猎物？',
     'In dark caves, bats locate insects by listening to the echoes of their own high frequency calls.'),
    (173,'夜间城市的灯光对迁徙中的候鸟有什么影响？',
     'Bright artificial lights in cities at night disorient migrating birds and increase their risk of striking buildings.'),
    (197,'如何修补受损古书撕裂的书页？',
     'Book conservators repair torn pages in rare manuscripts using thin Japanese tissue and reversible wheat starch paste.'),
    (264,'为什么面团发酵以后体积会变大？',
     'Bakers let bread dough rise as yeast consumes sugars and produces bubbles of carbon dioxide.'),
    (309,'古代拱桥的石块为什么不会掉下来？',
     'A masonry arch bridge directs the weight of wedge shaped stones outward into its abutments through compression.'),
    (None,'医院为什么要把捐献的血液按类型分开保存？',
     'Hospitals separate donated blood by type to prevent dangerous immune reactions during incompatible transfusions.'),
    (None,'电动机中的线圈通电以后为什么会转动？',
     'A current carrying coil inside the magnetic field of an electric motor experiences a torque which causes rotation.'),
]
# Distinct topics and four source languages for hold-out evaluation.
HELD_OUT=[
    (9,'白光穿过三棱镜以后为何出现彩色光带？',
     'A glass prism disperses white light into a spectrum because each wavelength refracts at a slightly different angle.'),
    (43,'沙丘为什么能在风里缓慢移动？',
     'Le vent transporte des grains de sable sur la face exposée des dunes. Ils retombent sur la pente opposée, ce qui déplace la dune.'),
    (74,'陶匠怎样让泥制的容器不再渗水？',
     'El alfarero cubre la vasija de barro con esmalte y la cuece a alta temperatura para hacerla impermeable.'),
    (128,'为什么木制乐器的音高会随弦长改变？',
     'Je kürzer die schwingende Saite einer Geige bei gleicher Spannung ist, desto höher wird der erzeugte Ton.'),
    (156,'过冬前囤积坚果的小动物怎么找回食物？',
     'Squirrels remember landmarks and use their sense of smell to recover nuts they buried in autumn.'),
    (192,'老式印刷机如何在纸上印出凸版文字？',
     'A letterpress printer rolls ink across the raised surfaces of movable type and presses a sheet against them.'),
    (240,'码头涨潮时，靠岸的浮桥为什么会升高？',
     'Un ponton flottant suit les marées. Sa flottabilité lui permet de monter avec le niveau de la mer.'),
    (316,'没有指南针时，沙漠里的蚂蚁依靠什么辨别方向？',
     'Las hormigas del desierto se orientan por la posición del sol y el patrón de luz polarizada del cielo.'),
    (None,'隧道入口为什么逐渐调暗照明？',
     'Die Beleuchtung am Tunneleingang wird schrittweise reduziert, damit sich die Augen an die Dunkelheit gewöhnen können.'),
    (None,'冻土层中的冰融化对地基有什么影响？',
     'Thawing ice in permafrost can make the ground subside and damage building foundations.'),
]
PLACES=('library','museum','village','city hall','bakery','farm','woodland','station','port','river bank',
        'valley','courtyard','valley school','college','theatre','laboratory')
OBJECTS=('calendar','key','seal','fabric','glass bottle','clock','wallet','ruler','helmet','lamp',
         'camera','coat','scarf','desk','mirror','wooden box','stone','pencil','suitcase','thermometer')


TEMPLATES=(
    'The caretaker of the {place} put the {thing} next to the office window before leaving.',
    'During the inspection at the {place}, a volunteer recorded the size of a {thing} in the visitor register.',
    'The exhibition poster from the {place} features a drawing of a {thing} beside an open door.',
    'A travel guide recommended bringing a {thing} to the outdoor workshop near the {place} on Tuesday.',
    'An apprentice in the {place} found a {thing} under a tarpaulin while tidying the classroom.',
    'Our lost property office sent a {thing} back to the {place} after a caller described the markings.',
    'One photograph taken outside the {place} shows a {thing} resting on a striped tablecloth.',
    'At a meeting in the {place}, the treasurer explained why buying another {thing} was unnecessary.',
)
# There is no evidence for these questions in either corpus. Count returned
# hits as false positives even if they only occur as tentative leads.
NEGATIVES=(
    '詹姆斯望远镜的镀金镜片主要观察什么？','永磁体在什么温度下会消磁？','城市垃圾分类回收方便吗？',
    '怎么栽种苹果树苗？','如何养护屋顶防水层？','蜂王和工蜂的职责有什么差异？',
    '纸币上的水印是怎么做的？','京剧演员如何练习眼神？','管乐队的打击乐如何安排？',
    '不锈钢常用哪几种合金？','为什么河马很少在白天晒太阳？','如何搭建民俗艺术展的临时舞台？',
    '海洋塑料污染怎样监测？','关于深海发光鱼的研究有哪些？','远程教育如何预防考试焦虑？',
    '著名马拉松运动员的训练方法？','污水处理厂的曝气池怎么操作？','比较九大行星的数据。',
)


# A final direction change. Questions and every distractor change language
# together so a language-only classifier cannot solve the task. Some controls
# share a subject with a positive, but ask for a different fact.
REVERSE=[
    (3,'What makes oil stay mixed in mayonnaise?',
     '拌蛋黄酱时，卵磷脂包住细小油滴，使它们分散在水相中，不容易重新聚成一层油。'),
    (49,'Why can two instruments playing the same note sound different?',
     '乐器演奏同一音高时，基频相同，各次泛音的强弱与起音过程不同，因而音色各异。'),
    (88,'How do trailing roots let a plant climb a brick wall?',
     '常春藤的茎上长出许多细小的不定根，根毛牢牢附着在砖墙粗糙的表面，枝条便能向上伸展。'),
    (111,'Why do some old brick houses have thick walls in hot places?',
     '炎热地区的老砖屋常用厚墙延缓白天的热量传入室内，墙体积蓄的热量到夜间才逐步散出。'),
    (169,'How can a silent comic show that time has passed?',
     '无字漫画可以把同一扇窗画在相邻画格里，让窗外的树由盛夏绿叶变成积雪枯枝，暗示时光流逝。'),
    (222,'How is a raised pattern made on paper without any ink?',
     '纸张放在一对凹凸模具之间压合，纤维受到挤压便留下立体纹样，整个压花过程无须着墨。'),
    (239,'Why does a spinning skater speed up when pulling both arms in?',
     '滑冰运动员收拢手臂时，质量向旋转轴靠近，转动惯量减小。外力矩很小时，角动量近似守恒，转速随之上升。'),
    (318,'What causes a mirage on a sunlit road?',
     '烈日下的路面使贴地空气升温，折射率随高度而变。天空的光线在空气层中弯曲，远看像一滩积水。'),
    (None,'How does a potter center clay on a wheel?',
     '陶工让拉坯盘转动，用湿润的双手从侧面与上方平稳施力，直到泥团的中心与盘轴重合，转动时不再左右摆动。'),
    (None,'Why do short shadows around noon help tell time on a sundial?',
     '日晷借太阳方位的变化计时。正午前后太阳高度接近当天最大值，竖直晷针在水平面上的影子最短。'),
]
ZH_PLACES=('阅览室','车站','菜市场','旅店','戏院','仓库','广场','镇公所','货场','画室',
           '水榭','修车铺','花房','会馆','码头','展厅','邮局','杂货铺','花园','会客室')
ZH_OBJECTS=('铜锁','雨伞','银壶','木箱','铁尺','相册','茶杯','轮子','篮子','钟表','帽子','票夹','玻璃瓶','收音机','眼镜','碟子')
ZH_TEMPLATES=(
    '本周的清点记录里，{place}一栏多出了一件物品。登记员看过标签，才知道那是前一天送来的{thing}。',
    '小镇的旧报纸说，{place}每逢周末就很热闹，有人在门口摆了张桌子，上面整齐地排着{thing}。',
    '送货人把{thing}交到{place}值班员手里，在册子上签了名，又把绳子和包裹布带了回去。',
    '小林喜欢拍照。照片的一角有个{thing}，远处能看到{place}的招牌和三辆刚到的马车。',
    '信上没有写姓名，只说请收件人下星期带着{thing}到{place}门口，那里有人等着归还借书证。',
    '那天{place}正好闭门休息，来取{thing}的人吃了闭门羹，便在附近的茶座等到傍晚。',
    '关于{thing}的那笔费用，{place}一直没有收到对方开来的发票，暂时只能留在下个月的账目里。',
    '镇里的展览借用了{place}收藏的{thing}，目录上标注了出借人，归还日期则另附在借据后面。',
)
REVERSE_CONTROLS=(
    'Who invented mayonnaise?', 'What kind of ink dries the fastest?', 'How much clay does a small vase require?',
    'Who drew the first newspaper comic?', 'Where are major ice skating competitions held?',
    'What type of wood is best suited to making a clarinet?', 'When was the first sundial made?',
    'How do sea birds remove salt from their bodies?', 'How old is the oldest known tree?',
    'Which minerals form the rings of Saturn?', 'How do butterflies detect ultraviolet light?',
    'Where does the Nile enter the Mediterranean?', 'What powers a steam turbine?',
    'Why does fruit ripen faster in a bag?', 'What is the density of granite?',
    'What role does a coxswain play in rowing?', 'How does an optical fiber guide data?',
    'How many moons does Mars have?',
)


def populate(path,engine,questions,large=False):
    library=Store(path,engine)
    book=library.create('Study')['id']
    places,objects,templates=(ZH_PLACES,ZH_OBJECTS,ZH_TEMPLATES) if questions is REVERSE else (PLACES,OBJECTS,TEMPLATES)
    if large=='wide':
        # Add distinct locations so the larger index traverses the actual
        # band tables. Test the target records in both halves of the source.
        places+=('茶庄','雨廊','雕刻室','饼铺','面坊','酒馆','鞋店','织布坊','旅社','山亭',
                 '快递点','木工房','鱼市','粮铺','旧宅','农场','书局','钟楼','街口','驿站') if questions is REVERSE else (
                 'garden','cliff','orchard','kitchen','tram stop','town gate','entrance','blacksmith shop',
                 'lake','cafeteria','fairground','hotel','pathway','warehouse','ceramics studio','classroom')
    elif not large:templates=templates[:1]
    values=[text.format(place=place,thing=thing) for place in places for thing in objects for text in templates]
    for n,(i,_,record) in enumerate(questions):
        if i is not None:
            index=i*len(templates)+n%len(templates)
            if large=='wide' and n%2:index+=len(values)//2
            values[index]=record
    raw='\n'.join(json.dumps(dict(text=t)) for t in values).encode()
    # The larger set also exercises multi-record shards and approximate routing.
    source=library.ingest_stream(book,io.BytesIO(raw),'records.jsonl',shard_bytes=440 if large else 1)['id']
    for n,(i,_,record) in enumerate(questions):
        if i is None:library.ingest(book,record.encode(),f'file{n}.txt')
    start=time.monotonic()
    while embed_pending(library,batch=8):
        if time.monotonic()-start>900:raise TimeoutError('index')
    listing=library.list(book)['sources']
    index=next(r for r in listing if r['id']==source)
    assert index['representativeVectors']==len(values) and not index['representativePending'],index
    return library,book,values,source,index['shards'],round(time.monotonic()-start,2)


def exercise(path,engine,questions=QUESTIONS,large=False,controls=False):
    library,book,values,source,shards,elapsed=populate(path,engine,questions,large)
    print('indexed',engine.name,shards,elapsed,flush=True)
    return measure(library,book,source,len(values),shards,questions,controls)


def measure(library,book,source,records,shards,questions,controls):
    engine=library.encoder
    times=[]
    ranks=[]
    leads=[]
    heads=[]
    for n,(index,query,record) in enumerate(questions):
        assert not library.search(book,query,neural=False)['items'],query
        tic=time.monotonic()
        result=library.search(book,query,limit=8)
        times.append(round(1000*(time.monotonic()-tic),1))
        stats=result['corpus']['semantic']
        assert stats['approximate']==(records>DIRECT) and result['partial'] and not result.get('degraded'),stats
        heads.append(stats['heads'])
        rank=0
        for j,hit in enumerate(result['items'],1):
            if hit['body']==record:
                assert (hit['source']==source)==(index is not None)
                page=library.read(book=book,cid=hit['cid'],before=0,after=0)
                assert page['items'][0]['body']==record
                if hit.get('related'):leads.append(n)
                rank=j
                break
        ranks.append(rank)
        print(n,'ordinary' if index is None else 'shard',rank,times[-1],stats['heads'],flush=True)
    rejected=[]
    negatives=REVERSE_CONTROLS if questions is REVERSE else NEGATIVES
    for query in negatives if controls else ():
        reply=library.search(book,query,limit=8)
        assert not reply.get('degraded'),query
        rejected.append(max((1 if h.get('related') else 2 for h in reply['items']),default=0))
    info=dict(engine=engine.name,ordinary=2,shards=shards,
              retries=getattr(engine,'retries',0),records=records,approximate=records>DIRECT,
              route=('bands' if records>SIGNATURE_SCAN else 'signatures' if records>DIRECT else 'prefix'),
              synthetic=True,heldOut=questions is HELD_OUT,reverse=questions is REVERSE,ranks=ranks,
              indirect=leads,direct=sum(bool(r) for r in ranks)-len(leads),
              controls=len(rejected),falseDirect=rejected.count(2),falseLeadOnly=rejected.count(1),
              top1=ranks.count(1),top5=sum(1 for r in ranks if 1<=r<=5),
              lexicalHits=0,maxHeads=max(heads),medianMs=round(median(times),1))
    print(json.dumps(info),flush=True)
    assert any(ranks[:-2]) and all(ranks[-2:]),info
    return info


class BenchmarkGateway(LocalEncoder):
    """Retry a transient busy batch without discarding measured work."""
    retries=0
    def _call(self,kind,query,documents):
        for delay in (2,5,12,30,None):
            try:return super()._call(kind,query,documents)
            except OSError:
                if delay is None or not self.name:raise
                self.retries+=1
                time.sleep(delay)


def engine_options(cli):
    group=cli.add_mutually_exclusive_group(required=True)
    group.add_argument('--plugin',type=Path)
    group.add_argument('--gateway',action='store_true')
    cli.add_argument('--node',type=Path)
    return group


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    engine_options(cli)
    dataset=cli.add_mutually_exclusive_group()
    dataset.add_argument('--held-out',action='store_true')
    dataset.add_argument('--reverse',action='store_true')
    size=cli.add_mutually_exclusive_group()
    size.add_argument('--large',action='store_true')
    size.add_argument('--wide',action='store_true',help='Force multi-probe band search with 5,120 records')
    cli.add_argument('--controls',action='store_true')
    args=cli.parse_args()
    questions=REVERSE if args.reverse else HELD_OUT if args.held_out else QUESTIONS
    with isolated_engine(args) as (data,engine):
        exercise(data,engine,questions,'wide' if args.wide else args.large,args.controls)


@contextmanager
def isolated_engine(args):
    from unittest.mock import patch
    with tempfile.TemporaryDirectory(prefix='natsum-mixed-') as temp,patch.dict(os.environ):
        root=Path(temp)
        data=root/'state'
        data.mkdir()
        os.environ.update(NATSUM_DATA_ROOT=str(data),NATSUM_PLUGIN_ROOT=str(root/'plugin'))
        if getattr(args,'lexical',False):
            from types import SimpleNamespace
            yield data,SimpleNamespace(name=None)
            return
        if args.gateway:
            engine=BenchmarkGateway()
            if not engine.name:raise RuntimeError('No running local retrieval gateway')
        else:
            from knowledge.plugin import Engines,PACKS,TARGET,extract,E5
            if not args.node:raise ValueError('--node is required for --plugin')
            os.environ.update(NATSUM_NODE=str(args.node.resolve(strict=True)),NATSUM_RETRIEVAL_SOCKET=str(root/'none'))
            engine=Engines(data,lambda:None)
            for name in ('e5-fp32',TARGET):
                spec=PACKS[name]
                extract(args.plugin/spec['file'],engine.folder,spec)
            assert engine.select('e5')['selected']==E5
        with closing(engine):yield data,engine


if __name__=='__main__':main()
