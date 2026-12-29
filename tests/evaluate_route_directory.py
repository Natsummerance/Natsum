"""Opt-in stress test for the real on-disk FTS directory, without article bodies.

python tests/evaluate_route_directory.py --rows 1048576
The rows use a tiny synthetic vocabulary. This measures routing, not ingestion,
passage quality or storage of the underlying text. No model or network access.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from time import perf_counter
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import corpus_search
from knowledge.store import Store

VOLUMES=16


def directory(db,book,size):
    length=size//VOLUMES
    for volume in range(1,VOLUMES+1):
        source=f'{volume:032x}'
        db.execute('INSERT INTO sources(id,book,title,kind,origin,sha,locator,file,added,chars,segments,sections) '
                   'VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                   (source,book,'目录样本'+str(volume),'txt','',source,source,source,1,0,length,length))
        db.execute('INSERT INTO corpus_packs(pack,source,bytes,shards,numbered,fts,first_cid) VALUES(?,?,?,?,?,?,?)',
                   (source,source,0,length,1,1,source[:24]))
        start=(volume-1)*length+1
        db.execute('''WITH RECURSIVE s(x) AS (SELECT 0 UNION ALL SELECT x+1 FROM s WHERE x+1<?)
            INSERT INTO corpus_ranges(pack,prefix,first_seq,last_seq,first_section,last_section,min_chapter,max_chapter)
            SELECT ?,printf('%016x',x+?),x,x,x+1,x+1,x+1,x+1 FROM s''',(length,source,start))
        db.execute("""INSERT INTO corpus_lex(rowid,words)
            SELECT id, '港口 航线 海风 夜航 泊位 时间 码头 载货 海岸 ' || printf('mark%d',id%8192)
            || CASE WHEN id=? THEN ' anchorlast' ELSE '' END
            || CASE WHEN id%761=0 THEN ' 灯塔' ELSE '' END
            FROM corpus_ranges WHERE id>=?""",(size,start))
    db.execute("INSERT INTO corpus_lex(corpus_lex) VALUES('optimize')")


def exercise(size):
    if not 32768<=size<=2097152 or size%VOLUMES:raise ValueError('Choose a multiple of 16 in 32768..2097152')
    with tempfile.TemporaryDirectory(prefix='natsum-directory-') as scratch:
        root=Path(scratch)
        if shutil.disk_usage(root).free<3*1024**3:raise RuntimeError('Insufficient scratch space')
        store=Store(root,SimpleNamespace(name=None))
        if not store.fts:raise RuntimeError('Requires SQLite FTS5')
        book=store.create('目录测试')['id']
        start=perf_counter()
        with store.db(True) as db:directory(db,book,size)
        result={'rows':size,'volumes':VOLUMES,'sqlite':sqlite3.sqlite_version,'bodies':0,
                'buildSeconds':round(perf_counter()-start,2),
                'directoryBytes':sum(p.stat().st_size for p in root.rglob('*') if p.is_file()),'queries':{}}
        length=size//VOLUMES
        tail=[f'{VOLUMES:032x}']
        scenarios=[('single',['anchorlast'],False,(),None),
                   ('scoped',['港口'],False,tail,(length-45,length)),
                   ('common',['港口'],False,(),None),
                   ('intersect',['港口','灯塔'],True,(),None),
                   ('union',['港口','灯塔'],False,(),None),
                   ('selective',['港口','anchorlast'],False,(),None)]
        with store.db() as db:
            for name,words,exact,scope,span in scenarios:
                timings=[]
                for _ in range(2):
                    counter=0
                    def steps():
                        nonlocal counter
                        counter+=1000
                        return 0
                    db.set_progress_handler(steps,1000)
                    try:
                        start=perf_counter()
                        rows=corpus_search._routes(store,db,book,scope,(*(span or [None,None]),None,None),
                                                  words,13,require_all=exact)
                        timings.append(round((perf_counter()-start)*1000,2))
                    finally:db.set_progress_handler(None,0)
                    assert len(rows)==(1 if name=='single' else 13)
                    indices=[int(r['prefix'],16) for r in rows]
                    if name in ('single','selective'):assert indices[0]==size
                    if name=='scoped':assert all(size-45<=pos<=size for pos in indices)
                    if name in ('intersect','union'):assert all(pos%761==0 for pos in indices)
                result['queries'][name]=dict(ms=timings,approxSteps=counter,first=indices[0],returned=len(rows))
        return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows',type=int,default=1048576)
    print(json.dumps(exercise(parser.parse_args().rows)))
