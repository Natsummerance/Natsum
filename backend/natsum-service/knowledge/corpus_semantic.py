"""Optional, bounded semantic routing over immutable local corpus generations.

Only real passages are embedded. Walsh sign bands are a *shortlist* for large
collections. The final score always uses the encoder's original float vectors.
"""
from __future__ import annotations

from collections import defaultdict
import math
import random
import sqlite3

from . import corpus, retrieval
from .neural import prefix

REPRESENTATIVES=8
# At most 1.5 MiB of single-view float prefixes at this crossover.
# Exact prefix scoring avoids missing multilingual neighbours in small pools.
DIRECT=1024
SIGNATURE_SCAN=4*DIRECT
HEAD_LIMIT=768
LEXICAL_HEADS=192
FULL_LIMIT=40
SHARD_LIMIT=6
ROUTE_HITS=18
SCOPE_SAMPLES=4
BANDS=8
BITS=16
BUCKET=40
PROBES=4
MAX_PROBES=40
EXPANDED_PROBES=64
BAND_NAMES=','.join(f'b{i}' for i in range(BANDS))
# Change when the projection or the E5 centering inputs change. Query-only
# weights and probe budgets do not change stored signatures.
SIGNATURE_VERSION=1
REKEY_BATCH=64
SCHEMA=f"""
CREATE TABLE IF NOT EXISTS corpus_signatures(
 id INTEGER PRIMARY KEY,book TEXT NOT NULL,encoder TEXT NOT NULL,source TEXT NOT NULL,
 kind INTEGER NOT NULL,shard INTEGER REFERENCES corpus_ranges(id) ON DELETE CASCADE,
 idx INTEGER,seq INTEGER NOT NULL,section INTEGER NOT NULL,chapter INTEGER NOT NULL,
 {','.join(f'b{i} INTEGER NOT NULL' for i in range(BANDS))},
 UNIQUE(shard,encoder,seq),UNIQUE(encoder,idx),
 FOREIGN KEY(encoder,idx) REFERENCES vectors(encoder,idx) ON DELETE CASCADE,
 CHECK((kind=0 AND idx IS NOT NULL AND shard IS NULL) OR
       (kind=1 AND idx IS NULL AND shard IS NOT NULL)));
CREATE INDEX IF NOT EXISTS corpus_scope ON corpus_signatures(book,encoder,kind,source,section);
CREATE INDEX IF NOT EXISTS corpus_chapter ON corpus_signatures(book,encoder,kind,source,chapter);
CREATE INDEX IF NOT EXISTS corpus_section_all ON corpus_signatures(book,encoder,kind,section);
CREATE INDEX IF NOT EXISTS corpus_chapter_all ON corpus_signatures(book,encoder,kind,chapter);
CREATE TABLE IF NOT EXISTS corpus_vectors(
 id INTEGER PRIMARY KEY REFERENCES corpus_signatures(id) ON DELETE CASCADE,
 head BLOB NOT NULL,full BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS corpus_progress(
 pack TEXT NOT NULL REFERENCES corpus_packs(pack) ON DELETE CASCADE,encoder TEXT NOT NULL,
 next_seq INTEGER NOT NULL,indexed INTEGER NOT NULL,skipped INTEGER NOT NULL,
 PRIMARY KEY(pack,encoder)) WITHOUT ROWID;
""" + ''.join(f'CREATE INDEX IF NOT EXISTS corpus_band{i} ON corpus_signatures(book,encoder,kind,b{i});\n'
              for i in range(BANDS))

# A fixed signed permutation followed by a fast Walsh-Hadamard transform.
# Use an isolated generator and random() only, so saved keys reproduce on
# other machines. No learned vocabulary, global RNG state or external model.
_rng=random.Random(174329)
_PERM=sorted(range(512),key=lambda _:_rng.random())[:384]
_SIGNS=tuple(1 if _rng.random()>.5 else -1 for _ in _PERM)
_BITS=sorted(range(512),key=lambda _:_rng.random())[:BANDS*BITS]
del _rng


def _center(encoder,name):
    # Concentration in E5's common direction creates very crowded buckets.
    # Use the same fixed, content-free centre at index and query time. The
    # original vectors and all exact similarities remain unmodified.
    if not name.startswith('multilingual-e5'):return None
    method=getattr(encoder,'routing_center',None)
    return method() if callable(method) else None


def _bands(head,probe=False,center=None):
    vec=memoryview(head).cast('f')
    width=len(center) if center is not None else min(384,len(vec))
    if not 1<=width<=384 or len(vec) not in (width,2*width,3*width):
        raise ValueError('检索向量维度无效')
    # Multiple E5 views share their routing key. Exact scoring below takes
    # the maximum across the separate, intact views.
    data=[0.0]*512
    for i in range(width):
        value=vec[i] if width==len(vec) else sum(vec[i::width])
        if center is not None:value-=center[i]*(len(vec)//width)
        data[_PERM[i]]=_SIGNS[i]*value
    step=1
    while step<len(data):
        for start in range(0,len(data),step*2):
            for i in range(start,start+step):
                a,b=data[i],data[i+step]
                data[i]=a+b
                data[i+step]=a-b
        step*=2
    bands=[]
    for j in range(BANDS):
        v=0
        for i in _BITS[j*BITS:(j+1)*BITS]:v=(v<<1)|int(data[i]>=0)
        bands.append(v)
    if probe:return bands,[abs(data[i]) for i in _BITS]
    return bands


def _insert(db,name,row,bands,blobs=None):
    shard=row['shard']
    written=db.execute('INSERT OR IGNORE INTO corpus_signatures(book,encoder,source,kind,shard,idx,seq,section,chapter,'+
        BAND_NAMES+') VALUES('+','.join('?'*(9+BANDS))+')',
        (row['book'],name,row['source'],int(shard is not None),shard,row['idx'],
         row['seq'],row['section'],row['chapter'],*bands))
    if blobs and written.rowcount:
        db.execute('INSERT INTO corpus_vectors VALUES(?,?,?)',(written.lastrowid,*blobs))
    return written.rowcount


def _stopped(store,name,cancel):
    return bool(cancel and cancel()) or name!=store.encoder.name


def _version(db,name):
    row=db.execute('SELECT value FROM index_state WHERE key=?',('corpus-signatures:'+name,)).fetchone()
    return row[0] if row else '0'


def _cursor(value):
    """An unknown version is read-only. Never downgrade another client."""
    if not isinstance(value,str):return None
    fields=value.split(':')
    if len(fields) not in (1,3) or any(not f.isascii() or not f.isdigit() or len(f)>19 for f in fields):
        return None
    generation,*positions=map(int,fields)
    if generation>SIGNATURE_VERSION or any(p>=2**63 for p in positions):return None
    return positions if generation==SIGNATURE_VERSION and positions else (0,0)


def _safe_bands(head,center):
    # A malformed old prefix must not poison the migration of its neighbours.
    # Negative codes sit outside every valid band, without deleting vectors.
    try:
        if not head or len(head)>3*384*4 or not all(map(math.isfinite,memoryview(head).cast('f'))):raise ValueError()
        return _bands(head,center=center)
    except (TypeError,ValueError):return [-1]*BANDS


def _upgrade(store,name,version,cancel):
    """Rekey existing heads in bounded pages. Model and source IDs are stable.

    The existing (encoder,idx) index orders NULL entries by rowid, followed
    by ordinary chunks by idx. No startup table rewrite or full vector read.
    """
    cursor=_cursor(version)
    if cursor is None:return 0
    shard_pos,plain_pos=cursor
    with store.db() as db:
        columns='''SELECT l.id,l.shard,l.idx,l.seq,
                   CASE WHEN typeof(v.head)='blob' AND length(v.head)<=4608 THEN v.head END
                   FROM corpus_signatures l '''
        rows=list(db.execute(columns+'''
            LEFT JOIN corpus_vectors v ON v.id=l.id WHERE l.encoder=? AND l.idx IS NULL AND l.id>?
            ORDER BY l.id LIMIT ?''',(name,shard_pos,REKEY_BATCH)))
        if len(rows)<REKEY_BATCH:
            rows.extend(db.execute(columns+'''
                LEFT JOIN vectors v ON v.encoder=l.encoder AND v.idx=l.idx WHERE l.encoder=? AND l.idx>?
                ORDER BY l.idx LIMIT ?''',(name,plain_pos,REKEY_BATCH-len(rows))))
    if _stopped(store,name,cancel):return 0
    center=_center(store.encoder,name) if rows else None
    prepared=[]
    for key,shard,idx,seq,head in rows:
        if cancel and cancel():return 0
        prepared.append((*_safe_bands(head,center),key,name,shard,idx,seq))
        if idx is None:shard_pos=key
        else:plain_pos=idx
    next_version=str(SIGNATURE_VERSION)
    if len(rows)==REKEY_BATCH:next_version+=f':{shard_pos}:{plain_pos}'
    with store.db(True) as db:
        if _stopped(store,name,cancel) or _version(db,name)!=version:return 0
        assignments=','.join(f'b{i}=?' for i in range(BANDS))
        db.executemany('UPDATE corpus_signatures SET '+assignments+
                       ' WHERE id=? AND encoder=? AND shard IS ? AND idx IS ? AND seq=?',prepared)
        db.execute('INSERT OR REPLACE INTO index_state VALUES(?,?)',('corpus-signatures:'+name,next_version))
    # A fresh library may start ordinary indexing in the very same pass.
    return len(rows) or None


def _ordinary_keys(store,name,cancel):
    """Index existing ordinary vector prefixes, never re-embed a mixed book.

    The transient cursor only saves a repeated walk of processed keys. SQLite
    is authoritative across restarts. New documents invalidate the cursor.
    """
    marker=(name,store.revision)
    previous,after=getattr(store,'_route_sweep',(None,0))
    if marker!=previous:after=0
    if after is None:return 0
    with store.db() as db:
        rows=list(db.execute('''SELECT v.idx,v.head,c.source,c.seq,c.section,coalesce(c.chapter,c.section) AS chapter,
                s.book,NULL AS shard FROM vectors v JOIN chunks c ON c.idx=v.idx JOIN sources s ON s.id=c.source
                LEFT JOIN corpus_signatures l ON l.encoder=v.encoder AND l.idx=v.idx
                WHERE v.encoder=? AND v.idx>? AND l.id IS NULL AND s.book IN
                (SELECT z.book FROM corpus_packs p JOIN sources z ON z.id=p.source)
                ORDER BY v.idx LIMIT 64''',(name,after)))
    if not rows:
        store._route_sweep=(marker,None)
        return 0
    prepared=[]
    center=_center(store.encoder,name) if rows else None
    for row in rows:
        if _stopped(store,name,cancel):return 0
        prepared.append((row,_safe_bands(row['head'],center)))
    count=0
    with store.db(True) as db:
        if _stopped(store,name,cancel) or _version(db,name)!=str(SIGNATURE_VERSION):return 0
        for row,bands in prepared:
            if db.execute('SELECT 1 FROM vectors WHERE encoder=? AND idx=?',(name,row['idx'])).fetchone():
                count+=_insert(db,name,row,bands)
    store._route_sweep=(marker,rows[-1]['idx'])
    return count


def _pending(store,db,name,source,batch,cancel):
    # A corpus can consist of many independent volumes. Do not scan all
    # previously finished packs on every batch. A changed catalog, model or
    # restart rechecks the persistent progress rather than trusting this hint.
    marker=(name,store.revision)
    previous,after=getattr(store,'_pack_scan',(None,0))
    if marker!=previous:after=0
    src=db.execute('''SELECT p.rowid AS ordinal,s.id,s.book,s.title,s.segments,p.pack,p.numbered,
        coalesce(x.next_seq,0) AS cursor
        FROM corpus_packs p JOIN sources s ON s.id=p.source
        LEFT JOIN corpus_progress x ON x.pack=p.pack AND x.encoder=?
        WHERE coalesce(x.next_seq,0)<s.segments '''+('AND p.source=? ' if source else 'AND p.rowid>=? ')+
        'ORDER BY p.rowid LIMIT 1',[name,source or after]).fetchone()
    if not source:store._pack_scan=(marker,src['ordinal'] if src else 0)
    if not src and not source and after:
        # Revisit a temporarily unavailable pack after giving other packs a turn.
        return _pending(store,db,name,source,batch,cancel)
    if not src:return None
    first=src['cursor']
    parts=[]
    skipped=0
    # Walk the (pack,first_seq) B-tree, not all previously indexed shards.
    shards=db.execute('''SELECT * FROM corpus_ranges WHERE pack=? AND first_seq>=coalesce((
        SELECT max(first_seq) FROM corpus_ranges WHERE pack=? AND first_seq<=?),0)
        ORDER BY first_seq LIMIT ?''',(src['pack'],src['pack'],first,batch))
    for shard in shards:
        if cancel and cancel():return None
        lo,hi=shard['first_seq'],shard['last_seq']
        if first<lo:skipped+=1
        positions=[seq for seq in retrieval._even(range(lo,hi+1),REPRESENTATIVES) if seq>=first][:batch-len(parts)]
        if not positions:
            first=hi+1
            continue
        for attempt in range(2):
            if cancel and cancel():return None
            try:
                with corpus.opened(store,src['pack'],shard['prefix']) as local:
                    rows=list(local.execute('SELECT seq,section,chapter,heading,body FROM chunks WHERE seq IN ('+
                       ','.join('?'*len(positions))+') ORDER BY seq',positions))
                    if len(rows)!=len(positions):raise corpus.ShardUnavailable()
                break
            except corpus.ShardIdentityError:
                if not source:store._pack_scan=(marker,src['ordinal']+1)
                raise
            except (OSError,sqlite3.DatabaseError,corpus.ShardUnavailable) as exc:
                fault=corpus.read_error(exc)
                if not fault.temporary:
                    rows=[]
                    break
                # Do not commit the cursor past a busy or temporarily
                # inaccessible file. The existing worker backs off on failure.
                if attempt:
                    if parts or skipped:return src,parts,first,skipped
                    if not source:store._pack_scan=(marker,src['ordinal']+1)
                    raise fault
        if not rows:
            skipped+=1
            first=hi+1
            continue
        for row in rows:
            chapter=(row['chapter'] or 0) if src['numbered'] else row['section']
            parts.append(dict(row,book=src['book'],title=src['title'],source=src['id'],chapter=chapter,
                              idx=None,shard=shard['id']))
        first=positions[-1]+1
        if len(parts)>=batch:break
    if first==src['cursor']:
        first=src['segments']
        skipped+=1
    return src,parts,first,skipped


def advance(store,name,source,batch,cancel):
    """Seal one batch after checking the exact generation and resume point."""
    from .neural import encode_rows
    if _stopped(store,name,cancel) or batch<1:return 0
    with store.db() as db:
        if not db.execute('SELECT 1 FROM corpus_packs WHERE source IS NOT NULL LIMIT 1').fetchone():return 0
        version=_version(db,name)
    if version!=str(SIGNATURE_VERSION):
        changed=_upgrade(store,name,version,cancel)
        if changed is not None:return changed
    if not source:
        done=_ordinary_keys(store,name,cancel)
        if done:return done
    with corpus.reading(store),store.db() as db:
        db.execute('BEGIN')
        pending=_pending(store,db,name,source,min(batch,16),cancel)
    if not pending:return 0
    src,parts,first,skipped=pending
    # No SQLite connection or generation lease crosses the model call.
    blobs=encode_rows(store,name,parts,cancel) if parts else []
    if len(blobs)!=len(parts) or _stopped(store,name,cancel):return 0
    center=_center(store.encoder,name) if blobs else None
    keys=[_bands(head,center=center) for head,_ in blobs]
    with store.db(True) as db:
        if _version(db,name)!=str(SIGNATURE_VERSION):return 0
        current=db.execute('''SELECT coalesce(x.next_seq,0) FROM corpus_packs p
            LEFT JOIN corpus_progress x ON x.pack=p.pack AND x.encoder=?
            WHERE p.pack=? AND p.source=?''',(name,src['pack'],src['id'])).fetchone()
        if not current or current[0]!=src['cursor'] or _stopped(store,name,cancel):return 0
        for row,bands,vec in zip(parts,keys,blobs):_insert(db,name,row,bands,vec)
        db.execute('''INSERT INTO corpus_progress VALUES(?,?,?,?,?) ON CONFLICT(pack,encoder) DO UPDATE SET
                   next_seq=excluded.next_seq,indexed=indexed+excluded.indexed,skipped=skipped+excluded.skipped''',
                   (src['pack'],name,first,len(parts),skipped))
    return len(parts) or skipped


def clear(store,name):
    with store.db(True) as db:
        if _cursor(_version(db,name)) is None:return
        db.execute('DELETE FROM corpus_progress WHERE encoder=?',(name,))
    while True:
        with store.db(True) as db:
            if _cursor(_version(db,name)) is None:return
            count=db.execute('DELETE FROM corpus_signatures WHERE id IN '
                             '(SELECT id FROM corpus_signatures WHERE encoder=? LIMIT 256)',(name,)).rowcount
        if count<256:break
    store._route_sweep=(None,0)
    store._pack_scan=(None,0)
    store._ordinary_done=None


def _selection(book,ids,name,kind,ranges):
    from .corpus_search import _bounds
    where='l.book=? AND l.encoder=? AND l.kind=?'
    args=[book,name,kind]
    if ids:
        where+=' AND l.source IN ('+','.join('?'*len(ids))+')'
        args.extend(ids)
    fields,params=_bounds(ranges,'l.chapter','l.section')
    if kind:
        # Retired labels can outlive their source while a reader still has
        # an old WAL snapshot. Only the generation in this snapshot qualifies.
        where+=(' AND EXISTS(SELECT 1 FROM corpus_ranges r JOIN corpus_packs p ON p.pack=r.pack'
                ' WHERE r.id=l.shard AND p.source=l.source)')
    return where+fields,[*args,*params]


def _ordinary_ids(db,book,ids,ranges,name,exclude_invalid=False):
    """Existing ordinary embeddings are usable even before their keys are built."""
    from .corpus_search import _bounds,source_scope
    where,args=source_scope(book,ids)
    fields,params=_bounds(ranges,'coalesce(c.chapter,c.section)','c.section')
    sql=('SELECT v.idx FROM vectors v WHERE v.encoder=? AND v.idx IN (SELECT c.idx FROM sources s '
         'CROSS JOIN chunks c ON c.source=s.id WHERE '+where+fields+' LIMIT ?)')
    if exclude_invalid:
        sql+=' AND NOT EXISTS(SELECT 1 FROM corpus_signatures l WHERE l.encoder=v.encoder AND l.idx=v.idx AND l.b0<0)'
    return [r[0] for r in db.execute(sql,[name,*args,*params,DIRECT+1])]


def _masks(margins,width,depth):
    """Visit the cheapest perturbations first, including multi-bit flips."""
    weak=sorted(range(width),key=margins.__getitem__)[:7]
    choices=[(0,0)]
    for bit in weak:
        choices.extend((cost+margins[bit]**2,mask|(1<<(BITS-1-bit))) for cost,mask in choices[:])
    probes=[mask for cost,mask in sorted(choices)[:depth]]
    if depth<=PROBES:return probes
    # An outlier on one confident bit must not exclude an otherwise close
    # neighbour from every band. Complement the cheapest perturbations with
    # a short Hamming-radius search. Keep a fixed bound even on 16-bit keys.
    singles=[1<<(BITS-1-i) for i in range(width)]
    pairs=sorted((margins[i]**2+margins[j]**2,singles[i]|singles[j])
                 for i in range(width) for j in range(i+1,width))
    return list(dict.fromkeys([*probes,*singles,*(mask for _,mask in pairs)]))[:EXPANDED_PROBES]


def _candidates(db,scope,kind,estimated,query,cancel,expand,center=None,*,current=True):
    """Enumerate small pools and probe indexed band ranges on larger ones."""
    where,args=scope
    key='l.id' if kind else 'l.idx'
    index='' if current else ' INDEXED BY corpus_scope'
    initial=[r[0] for r in db.execute('SELECT '+key+' FROM corpus_signatures l'+index+' WHERE '+where+' LIMIT ?',
                                      [*args,DIRECT+1])]
    if len(initial)<=DIRECT:return initial,False
    if not current:return initial[:DIRECT],True
    bands,distances=_bands(prefix(query()).tobytes(),True,center)
    width=min(BITS,max(6,math.ceil(math.log2(max(1,estimated)/16))))
    shift=BITS-width
    # Wide keys need more probes for translated questions with no lexical
    # anchors. Do not impose those extra reads on ordinary keyword searches.
    depth=min(MAX_PROBES,max(24,PROBES*2**max(0,(width-4)//3))) if expand else PROBES
    # A sign close to zero can change with a very small angular perturbation.
    # Penalise mismatches in proportion to the query projection magnitude.
    # Build byte tables lazily so each candidate takes 16 lookups, with
    # bounded memory even in a large or unusually crowded bucket.
    tables=[{0:0.} for _ in range(2*BANDS)]
    def margin(byte,index):
        table=tables[index]
        if byte not in table:
            cost=0.
            v=byte
            while v:
                bit=v.bit_length()
                cost+=distances[index*8+8-bit]
                v^=1<<(bit-1)
            table[byte]=cost
        return table[byte]
    def distance(row):
        score=0.
        for j,x in enumerate(bands):
            diff=x^row[1+j]
            score+=margin(diff>>8,2*j)+margin(diff&255,2*j+1)
        return score
    budget=HEAD_LIMIT if expand else LEXICAL_HEADS
    # A few thousand compact signatures are cheaper to read in a single
    # pass than many overlapping buckets. Avoid losing an angular neighbour
    # just because it differs in every band. The heavy vector budget stays
    # the same. Never enumerate an unbounded or untrusted population.
    if expand and estimated<=SIGNATURE_SCAN:
        sql='SELECT '+key+','+BAND_NAMES+' FROM corpus_signatures l WHERE '+where+' LIMIT ?'
        ranked=[]
        for i,row in enumerate(db.execute(sql,[*args,SIGNATURE_SCAN+1])):
            if not i%64:corpus._check(cancel)
            ranked.append((distance(row),row[0]))
        if len(ranked)<=SIGNATURE_SCAN:
            return [k for _,k in sorted(ranked)[:budget]],True
    hits={}
    for i,word in enumerate(bands):
        corpus._check(cancel)
        # Probe adjacent buckets on the least certain hyperplanes first.
        masks=_masks(distances[i*BITS:(i+1)*BITS],width,depth)
        sql=('SELECT '+key+','+BAND_NAMES+' FROM corpus_signatures l INDEXED BY corpus_band'+str(i)+
             ' WHERE '+where+' AND b'+str(i)+' BETWEEN ? AND ? LIMIT ?')
        for mask in masks:
            lo=((word^mask)>>shift)<<shift
            for row in db.execute(sql,[*args,lo,lo+(1<<shift)-1,BUCKET]):
                if row[0] not in hits:
                    hits[row[0]]=distance(row)
    result=sorted(hits,key=lambda k:(hits[k],k))[:budget]
    if len(result)<FULL_LIMIT:
        result.extend(k for k in initial[:FULL_LIMIT] if k not in hits)
    return result,True


def _nearest(db,name,kind,keys,query,cancel):
    if not keys:return [],False
    if kind:
        sql='SELECT id,{} FROM corpus_vectors WHERE id IN ('
        args=[]
    else:
        sql='SELECT idx,{} FROM vectors WHERE encoder=? AND idx IN ('
        args=[name]
    def scores(field,indices,vec):
        ranks=[]
        for start in range(0,len(indices),384):
            chunk=indices[start:start+384]
            statement=sql.format(field)+','.join('?'*len(chunk))+')'
            for i,(key,blob) in enumerate(db.execute(statement,[*args,*chunk])):
                if not i%16:corpus._check(cancel)
                score=retrieval._similarity(blob,vec)
                if score is not None and math.isfinite(score):ranks.append((score,key))
        return [key for _,key in sorted(ranks,key=lambda pair:(-pair[0],pair[1]))]
    vec=query()
    shortlist=scores('head',keys,prefix(vec))[:FULL_LIMIT]
    if not shortlist:return [],True
    return scores('full',shortlist,vec),len(keys)>len(shortlist)


class Routing:
    """One request, one query embedding shared with retrieval.retrieve."""
    def __init__(self,encoder,cancel):
        self.engine=encoder
        self.model=encoder.name
        self.cancel=cancel
        self.text=None
        self.vector=None
        self.vectors={}
        self.failed=False
        self.pending=False
        self.partial=False
        self.stats={'sampled':False,'approximate':False,'ordinary':0,'representatives':0,
                    'heads':0,'shards':0}

    @property
    def name(self):
        return self.model if not self.failed and self.model==self.engine.name else None

    def __getattr__(self,key):
        return getattr(self.engine,key)

    def query(self,text):
        corpus._check(self.cancel)
        if self.failed or not self.name:raise OSError('本机语义路由不可用')
        if text!=self.text:
            if not callable(getattr(self.engine,'query',None)):raise ValueError('检索引擎无查询接口')
            vector=self.engine.query(text)
            corpus._check(self.cancel)
            if not self.name or not len(vector):raise ValueError('检索引擎已变化')
            self.vector=vector
            self.text=text
        return self.vector

    def _passages(self,store,db,keys,book,ids,ranges,opened,candidates):
        from .corpus_search import SOURCE_FIELDS,source_scope,_bounds
        if not keys:return
        where,args=source_scope(book,ids)
        selected=db.execute('SELECT '+SOURCE_FIELDS+',r.prefix,r.first_seq,r.last_seq,l.seq,l.id AS key '
             'FROM corpus_signatures l JOIN corpus_ranges r ON r.id=l.shard JOIN corpus_packs p ON p.pack=r.pack '
             'JOIN sources s ON s.id=p.source WHERE s.id=l.source AND '+where+' AND l.encoder=? AND l.id IN ('+
             ','.join('?'*len(keys))+')',[*args,self.model,*keys])
        routes={r['key']:r for r in selected}
        groups=defaultdict(dict)
        for key in keys:
            row=routes.get(key)
            if not row:continue
            prefix_id=row['prefix']
            if prefix_id not in groups and len(groups)>=SHARD_LIMIT:
                self.partial=True
                continue
            groups[prefix_id][row['seq']]=key
            if sum(map(len,groups.values()))>=ROUTE_HITS:
                self.partial|=len(keys)>ROUTE_HITS
                break
        for prefix_id,seqs in groups.items():
            corpus._check(self.cancel)
            shard=routes[next(iter(seqs.values()))]
            fields,bounds=_bounds(ranges,'coalesce(chapter,0)' if shard['numbered'] else 'section','section')
            try:
                with corpus.opened(store,shard['pack'],prefix_id) as local:
                    rows=list(local.execute('SELECT * FROM chunks WHERE seq IN ('+
                              ','.join('?'*len(seqs))+')'+fields,[*seqs,*bounds]))
                if len(rows)!=len(seqs):raise corpus.ShardUnavailable()
                entries=[corpus.passage(shard,shard,row) for row in rows]
            except corpus.ShardUnavailable as exc:
                self.partial=True
                exc.mark(self.stats)
                continue
            opened.add(prefix_id)
            self.stats['shards']+=1
            for item in entries:
                key=seqs[item['seq']]
                vec=db.execute('SELECT head,full FROM corpus_vectors WHERE id=?',(key,)).fetchone()
                if not vec:continue
                candidates[item['cid']]=item
                self.vectors[item['cid']]=tuple(vec)
                self.stats['representatives']+=1

    def _scoped(self,store,db,book,ids,ranges,opened,candidates):
        """A narrowly selected chapter may contain no persisted representative.

        Use the search's read-only snapshot. Never publish these transient
        vectors, or substitute a representative from outside the selection.
        """
        from .corpus_search import _samples,_routes
        from .neural import encode_rows
        if not callable(getattr(self.engine,'embed',None)):return
        selected=_routes(store,db,book,ids,ranges,[],SCOPE_SAMPLES)
        relevant=list(dict.fromkeys(row['id'] for row in selected))
        if not relevant:return
        passages=_samples(store,db,book,relevant,ranges,SCOPE_SAMPLES,self.cancel,opened,self.stats)
        if not passages:return
        vectors=encode_rows(store,self.model,passages,self.cancel)
        corpus._check(self.cancel)
        if not self.name or len(vectors)!=len(passages):raise OSError('检索引擎已变化')
        for row,vec in zip(passages,vectors):
            candidates[row['cid']]=row
            self.vectors[row['cid']]=vec
        self.stats['scopeSamples']=len(passages)
        self.stats['sampled']=self.partial=True

    def collect(self,store,db,book,ids,ranges,focus,questions,opened,candidates,*,no_anchor=False):
        from .store import COLUMNS
        from .corpus_search import source_scope,_bounds
        where,args=source_scope(book,ids)
        fields,params=_bounds(ranges,'coalesce(c.chapter,c.section)','c.section')
        counts=db.execute('''SELECT coalesce(sum(CASE WHEN p.source IS NULL THEN s.segments ELSE 0 END),0),
                      coalesce(sum(CASE WHEN p.source IS NOT NULL THEN s.segments ELSE 0 END),0),
                      coalesce(sum(x.indexed),0),coalesce(sum(x.skipped),0),
                      max(CASE WHEN p.source IS NOT NULL AND coalesce(x.next_seq,0)<s.segments THEN 1 ELSE 0 END)
                      FROM sources s LEFT JOIN corpus_packs p ON p.source=s.id LEFT JOIN corpus_progress x
                      ON x.pack=p.pack AND x.encoder=? WHERE '''+where,[self.model,*args]).fetchone()
        self.pending=bool(counts[4])
        if counts[3]:self.stats['missing']=True
        self.stats['sampled']=counts[2]<counts[1]
        self.partial=self.pending or self.stats['sampled'] or bool(counts[3])
        version=_version(db,self.model)
        current=version==str(SIGNATURE_VERSION)
        if not current and counts[1]:
            self.partial=True
            if _cursor(version) is None:self.stats['incompatible']=True
            else:self.pending=self.stats['routingPending']=True
        queries=list(dict.fromkeys([focus,*(q.strip() for q in questions or [])]))
        query='\n'.join(q[:900//len(queries)-1] for q in queries) if len(queries)>1 else focus
        def encoded():return self.query(query)
        def scoring_query():
            # Rank the bounded E5 shortlist by the same contrast used in
            # final selection. Keep the unmodified query for hashing and
            # independent raw-cosine verification.
            vector=encoded()
            if no_anchor and not questions and self.model.startswith('multilingual-e5'):
                reference=getattr(self.engine,'query_reference',None)
                base=reference(query) if callable(reference) else None
                if base is not None and len(base)==len(vector):
                    from .neural import unit
                    return unit([x-.5*y for x,y in zip(vector,base)])
            return vector
        represented=False
        for kind,estimate in ((0,counts[0]),(1,counts[2])):
            if not estimate:continue
            corpus._check(self.cancel)
            scope=_selection(book,ids,self.model,kind,ranges)
            if current:
                clause,values=scope
                if db.execute('SELECT 1 FROM corpus_signatures l INDEXED BY corpus_band0 WHERE '+
                              clause+' AND l.b0<0 LIMIT 1',values).fetchone():
                    self.stats['invalidSignatures']=self.partial=True
                    scope=(clause+' AND l.b0>=0',values)
            pool,approximate=_candidates(db,scope,kind,estimate,encoded,self.cancel,no_anchor,
                                          _center(self.engine,self.model) if current and estimate>DIRECT else None,
                                          current=current)
            if not kind and not approximate and len(pool)<estimate:
                live=_ordinary_ids(db,book,ids,ranges,self.model,self.stats.get('invalidSignatures'))
                pool=list(dict.fromkeys([*pool,*live]))
                approximate=len(pool)>DIRECT
                pool=pool[:DIRECT]
                # Quarantined prefixes are not outstanding encoder jobs.
                if (all(v is None for v in ranges) and len(pool)<estimate
                        and not self.stats.get('invalidSignatures')):
                    self.pending=True
                    self.partial=True
            self.stats['approximate']|=approximate
            self.stats['heads']+=len(pool)
            top,cut=_nearest(db,self.model,kind,pool,scoring_query,self.cancel)
            self.partial|=approximate or cut
            if kind:
                represented=bool(pool)
                self._passages(store,db,top,book,ids,ranges,opened,candidates)
            else:
                rows=retrieval._rows(db,top[:ROUTE_HITS],where+fields,[*args,*params],COLUMNS)
                for row in rows.values():candidates[row['cid']]=row
                self.stats['ordinary']=len(rows)
                self.partial|=len(top)>ROUTE_HITS
        if no_anchor and counts[1] and not represented and any(v is not None for v in ranges):
            self._scoped(store,db,book,ids,ranges,opened,candidates)
        if self.stats.get('busy') or self.stats.get('missing'):self.partial=True
        if not self.name:raise OSError('检索引擎已变化')
