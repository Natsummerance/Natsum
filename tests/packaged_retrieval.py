"""Exercise a separately downloaded, pinned retrieval plugin using the installed runtime."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

def run(code,node,assets):
    assert 'GH_TOKEN' not in os.environ and 'GITHUB_TOKEN' not in os.environ
    sys.path.insert(0,str(code/'backend/natsum-service'))
    from knowledge.plugin import Engines, E5, PACKS, TARGET, extract
    from knowledge.neural import embed_pending
    from knowledge.store import Store
    with TemporaryDirectory(prefix='Natsum E5 ') as directory:
        data=Path(directory)/'测试资料'
        data.mkdir()
        os.environ.update(NATSUM_NODE=str(node),NATSUM_DATA_ROOT=str(data),
                          NATSUM_PLUGIN_ROOT=str(data.parent/'插件'),
                          NATSUM_RETRIEVAL_SOCKET=str(data/'none'))
        engine=Engines(data,lambda:None)
        try:
            assert not engine.installed and engine.name is None
            for part in (TARGET,'e5-fp32'):
                receipt=PACKS[part]
                extract(assets/receipt['file'],engine.folder,receipt)
            assert engine.select('e5')['selected']==E5
            library=Store(data,engine)
            book=library.create('港湾')['id']
            for i,text in enumerate(['风吹过空旷的山谷。'*78+'凌晨两点灯塔突然断电，守卫点起煤油灯。',
                                     '孩子们在河畔捡了许多石头。','自行车的车铃生锈了。',
                                     '松林中有一条很长的栈道。','老人坐在庭院里看书。']):
                library.ingest(book,text.encode(),f'笔记{i}.txt')
            count=0
            while n:=embed_pending(library):
                count+=n
            assert count==5 and len(engine.query('test'))==384
            response=library.search(book,'海岸的信号灯是何时失去电力的？')
            assert 'dense' in response['methods'] and not response['degraded']
            assert '凌晨两点' in response['items'][0]['body']
            assert not engine.remove()['installed']
            assert '凌晨两点' in library.search(book,'灯塔断电')['items'][0]['body']
            print('Verified optional FP32 E5',TARGET,'384 dimensions, native semantic retrieval and removal')
        finally:
            engine.close()

if __name__=='__main__':
    run(*(Path(path).resolve(strict=True) for path in sys.argv[1:]))
