"""Two-level lexical routing and bounded projection into the shared evidence ranker."""
from __future__ import annotations

from contextlib import closing, ExitStack
import sqlite3

from . import corpus, retrieval

MAX_ROUTES=12
HITS_PER_ROUTE=20
MAX_SAMPLE=512
SOURCE_FIELDS='s.rowid AS ordinal,s.id,s.book,s.title,s.kind,s.origin,s.segments,s.sections,p.pack,p.shards,p.numbered,p.fts'
SCRATCH="""
CREATE TABLE sources(id TEXT PRIMARY KEY,book TEXT,title TEXT,kind TEXT,origin TEXT,segments INTEGER);
CREATE TABLE chunks(idx INTEGER PRIMARY KEY,cid TEXT UNIQUE,source TEXT,seq INTEGER,section INTEGER,
                    heading TEXT,page INTEGER,line INTEGER,body TEXT,chapter INTEGER);
CREATE INDEX positions ON chunks(source,seq);
CREATE TABLE vectors(idx INTEGER,encoder TEXT,head BLOB,full BLOB,PRIMARY KEY(encoder,idx));
"""


def _range(start,end,section_start,section_end):
    for lo,hi in ((start,end),(section_start,section_end)):
        if any(value is not None and (type(value)!=int or not 0<=value<2**63) for value in (lo,hi)):
            raise ValueError('章节序号无效')
        if lo is not None and hi is not None and lo>hi:raise ValueError('结束章节须不小于起始章节')
    return start,end,section_start,section_end


def _bounds(ranges,chapter,section):
    sql=''
    args=[]
    for value,field,op in zip(ranges,(chapter,chapter,section,section),('>=','<=','>=','<=')):
        if value is not None:
            sql+=' AND '+field+op+'?'
            args.append(value)
    return sql,args


def source_scope(book,ids):
    return retrieval._where(book,ids,None,None)


def present(db,book,ids):
    where,args=source_scope(book,ids)
    return db.execute('SELECT 1 FROM sources s JOIN corpus_packs p ON s.id=p.source WHERE '+where+' LIMIT 1',args).fetchone()


def _section_spans(store,db,source,ranges,n):
    """Seek at evenly spaced section numbers, even with millions of records."""
    if source['pack']:
        with corpus.opened(store,source['pack']) as toc:
            clause,args=_bounds(ranges,'coalesce(chapter,0)' if source['numbered'] else 'section','section')
            query='SELECT section,seq,seq+segments-1 FROM sections WHERE 1'+clause
            first=toc.execute(query+' ORDER BY section LIMIT 1',args).fetchone()
            if not first:return []
            last=toc.execute(query+' ORDER BY section DESC LIMIT 1',args).fetchone()
            spans={}
            for pos in retrieval._even(range(first[0],last[0]+1),n):
                row=toc.execute(query+' AND section>=? ORDER BY section LIMIT 1',[*args,pos]).fetchone()
                if row:spans[row[0]]=(row[1],row[2])
            # Repeated or out-of-order natural chapter labels can leave gaps.
            if len(spans)<n and last[0]-first[0]+1>len(spans):
                for section,lo,hi in toc.execute(query+' ORDER BY section LIMIT ?',[*args,n]):
                    spans[section]=(lo,hi)
                    if len(spans)>=n:break
            return [spans[k] for k in sorted(spans)]
    clause,args=_bounds(ranges,'coalesce(chapter,section)','section')
    rows=list(db.execute('SELECT min(seq),max(seq) FROM chunks WHERE source=?'+clause+
                         ' GROUP BY section ORDER BY section',[source['id'],*args]))
    return retrieval._even(rows,n)


def _capacity(store,db,source,ranges,limit):
    if all(x is None for x in ranges):return min(limit,source['segments'])
    # Stop at the sample budget even when a chapter range spans millions
    # of records. Reserve spare slots for other sources on short ranges.
    if source['pack']:
        clause,args=_bounds(ranges,'coalesce(chapter,0)' if source['numbered'] else 'section','section')
        with corpus.opened(store,source['pack']) as toc:
            count=toc.execute('SELECT coalesce(sum(segments),0) FROM '
                              '(SELECT segments FROM sections WHERE 1'+clause+' LIMIT ?)',[*args,limit]).fetchone()[0]
            return min(limit,count)
    clause,args=_bounds(ranges,'coalesce(chapter,section)','section')
    return db.execute('SELECT count(*) FROM (SELECT 1 FROM chunks WHERE source=?'+clause+' LIMIT ?)',
                      [source['id'],*args,limit]).fetchone()[0]


def _alloc(capacities,budget):
    counts=[0]*len(capacities)
    while budget:
        available=[i for i,n in enumerate(capacities) if counts[i]<n]
        if not available:break
        for i in retrieval._even(available,min(budget,len(available))):
            counts[i]+=1
            budget-=1
    return counts


def _positions(spans,counts):
    """Stratified, repeatable interior samples with both document ends intact.

    A base-two van der Corput sequence staggers the within-stratum offset.
    Selecting one passage per chapter must not select only opening sentences.
    """
    for i,((first,last),n) in enumerate(zip(spans,counts)):
        length=last-first+1
        for j in range(n):
            if not i and not j:
                yield first
                continue
            if i==len(spans)-1 and j==n-1:
                yield last
                continue
            k=i+1+j*len(spans)
            value=0
            scale=1
            while k:
                value=(value<<1)|(k&1)
                scale<<=1
                k>>=1
            lo=first+j*length//n
            hi=first+(j+1)*length//n
            yield lo+(hi-lo)*value//scale


def _samples(store,db,book,ids,ranges,limit,cancel,opened,status=None):
    from .store import COLUMNS
    where,args=source_scope(book,ids)
    sources=list(db.execute('SELECT '+SOURCE_FIELDS+' FROM sources s LEFT JOIN corpus_packs p ON s.id=p.source '
                            'WHERE '+where+' ORDER BY s.rowid',args))
    allowed=[]
    for src in sources:
        corpus._check(cancel)
        try:capacity=_capacity(store,db,src,ranges,limit)
        except corpus.ShardUnavailable as exc:
            exc.mark(status)
            continue
        if capacity:allowed.append((src,capacity))
    groups=retrieval._even(allowed,limit)
    samples=[]
    budgets=_alloc([capacity for _,capacity in groups],limit)
    for (src,_),budget in zip(groups,budgets):
        corpus._check(cancel)
        try:spans=_section_spans(store,db,src,ranges,budget)
        except corpus.ShardUnavailable as exc:
            exc.mark(status)
            continue
        counts=_alloc([last-first+1 for first,last in spans],budget)
        positions=list(_positions(spans,counts))
        if not positions:continue
        if not src['pack']:
            rows=db.execute('SELECT '+COLUMNS+' FROM chunks c JOIN sources s ON s.id=c.source '
                            'WHERE c.source=? AND c.seq IN ('+','.join('?'*len(positions))+') ORDER BY c.seq',
                            [src['id'],*positions])
            samples.extend(dict(row) for row in rows)
            continue
        offset=0
        while offset<len(positions):
            corpus._check(cancel)
            shard=db.execute('SELECT * FROM corpus_ranges WHERE pack=? AND first_seq<=? '
                             'ORDER BY first_seq DESC LIMIT 1',(src['pack'],positions[offset])).fetchone()
            if not shard or shard['last_seq']<positions[offset]:
                corpus.ShardUnavailable().mark(status)
                offset+=1
                continue
            stop=offset+1
            while stop<len(positions) and positions[stop]<=shard['last_seq']:stop+=1
            opened.add(shard['prefix'])
            try:
                with corpus.opened(store,src['pack'],shard['prefix']) as local:
                    seqs=positions[offset:stop]
                    rows=local.execute('SELECT * FROM chunks WHERE seq IN ('+','.join('?'*len(seqs))+') ORDER BY seq',seqs)
                    found=[corpus.passage(src,shard,row) for row in rows]
                    if len(found)!=len(seqs):raise corpus.ShardUnavailable()
                    samples.extend(found)
            except corpus.ShardUnavailable as exc:exc.mark(status)
            offset=stop
    return samples


def sample(store,db,book,ids,*,start=None,end=None,section_start=None,section_end=None,limit=64,cancel=None,status=None):
    from .store import quote
    if type(limit)!=int or not 1<=limit<=MAX_SAMPLE:raise ValueError(f'采样数量须为 1–{MAX_SAMPLE}')
    ranges=_range(start,end,section_start,section_end)
    corpus._check(cancel)
    return [quote(row) for row in _samples(store,db,book,ids,ranges,limit,cancel,set(),status)]


def _expression(keys,require_all=False):
    return (' AND ' if require_all else ' OR ').join('"'+word.replace('"','""')+'"' for word in keys)


def _phrase_expression(literal):
    # Indexing stores CJK unigrams in order, then the overlapping bigrams.
    # Do not require adjacency across those extra tokens. The original body
    # still has to contain the requested literal before we cite it.
    groups=[]
    latin=[]
    for word in retrieval.WORDS.findall(literal.translate(retrieval.HAN_FOLD)):
        if retrieval.CJK.match(word):
            if latin:groups.append(latin)
            latin=[]
            groups.append(list(word[:96]))
        elif len(latin)<64:latin.append(word[:90])
        if len(groups)>=8:break
    if latin:groups.append(latin[:64])
    if not groups:return ''
    return 'terms : ('+' AND '.join('"'+ ' '.join(group)+'"' for group in groups)+')'


def _toc_overlap(toc,start,end,lo,hi):
    if end-start<16:
        # Each discrete seek uses both parts of by_chapter, even when
        # thousands of records elsewhere in the pack share that label.
        labels=range(start,end+1)
        sql=('SELECT 1 FROM sections WHERE coalesce(chapter,0) IN ('+
             ','.join('?'*len(labels))+') AND section BETWEEN ? AND ? LIMIT 1')
        return toc.execute(sql,[*labels,lo,hi]).fetchone()
    # A broad chapter range may still be empty. Otherwise bound the check
    # by this shard's section rowids, never a pack-wide matching interval.
    clause='coalesce(chapter,0) BETWEEN ? AND ?'
    if not toc.execute('SELECT 1 FROM sections WHERE '+clause+' LIMIT 1',(start,end)).fetchone():return None
    return toc.execute('SELECT 1 FROM sections NOT INDEXED WHERE section BETWEEN ? AND ? AND '+
                       clause+' LIMIT 1',(lo,hi,start,end)).fetchone()


def _take_routes(store,db,sql,args,ranges,n,cancel):
    """Count actual chapters, not just overlapping min/max intervals.

    JSONL records can repeat or skip chapter numbers. Resolve ambiguous
    intervals against the immutable table of contents before spending any
    body-shard budget. Keep at most one table of contents open.
    """
    start,end,first,last=ranges
    if start is None and end is None:
        return list(db.execute(sql+' LIMIT ?',[*args,n]))
    rows=[]
    pack=toc=None
    # Close the TOC normally even on an unrelated catalog read failure.
    with closing(ExitStack()) as stack,closing(db.execute(sql,args)) as candidates:
        for row in candidates:
            corpus._check(cancel)
            lo=max(first or 0,row['first_section'])
            hi=min(last,row['last_section']) if last is not None else row['last_section']
            if not row['numbered']:
                if start is not None:lo=max(lo,start)
                if end is not None:hi=min(hi,end)
                if lo>hi:continue
            else:
                low,high=row['min_chapter'],row['max_chapter']
                lower=start is None or low>=start
                upper=end is None or high<=end
                # With an uncut section range either extreme is a real
                # witness. With a cut range both must be inside the bounds.
                whole=lo==row['first_section'] and hi==row['last_section']
                if not (lower and upper or whole and (lower or upper)):
                    if row['pack']!=pack:
                        stack.close()
                        pack,toc=row['pack'],None
                        try:
                            toc=stack.enter_context(corpus.opened(store,pack))
                            stack.enter_context(corpus.interruptible(toc,cancel))
                        except corpus.ShardUnavailable:pass
                    if toc is not None:
                        try:
                            if not _toc_overlap(toc,low if lower else start,high if upper else end,lo,hi):
                                continue
                        except sqlite3.DatabaseError as exc:
                            # A missing TOC must not hide a usable body.
                            # The body query always repeats the exact bounds.
                            corpus.read_error(exc)
                            toc=None
            rows.append(row)
            if len(rows)>=n:break
    return rows


def _routes(store,db,book,ids,ranges,keys,n,*,require_all=False,cancel=None):
    where,args=source_scope(book,ids)
    for bound,edge,op in zip(ranges,(
        'CASE p.numbered WHEN 1 THEN r.max_chapter ELSE r.last_section END',
        'CASE p.numbered WHEN 1 THEN r.min_chapter ELSE r.first_section END',
        'r.last_section','r.first_section'),('>=','<=','>=','<=')):
        if bound is not None:
            where+=' AND '+edge+op+'?'
            args.append(bound)
    fields=SOURCE_FIELDS+',r.prefix,r.first_seq,r.last_seq,r.first_section,r.last_section,r.min_chapter,r.max_chapter'
    join=' JOIN corpus_packs p ON r.pack=p.pack JOIN sources s ON s.id=p.source WHERE '
    if not keys:
        return _take_routes(store,db,'SELECT '+fields+' FROM corpus_ranges r'+join+where+
                            ' ORDER BY r.id',args,ranges,n,cancel)
    if store.fts:
        # Short exact quotes have all their tokens in one body or edge.
        # Intersect postings before the page limit and let FTS stop on a
        # rowid boundary instead of globally rescoring a frequent term.
        order='corpus_lex.rowid' if require_all else 'rank'
        expression=_expression(keys,require_all)
        clause='corpus_lex MATCH ?'
        filters=[expression]
        restricted=bool(ids or any(value is not None for value in ranges))
        if (restricted and not require_all and db.execute(
                'SELECT rowid FROM corpus_lex WHERE corpus_lex MATCH ? LIMIT 1 OFFSET 4096',
                (expression,)).fetchone()):
            # FTS5 sorts every posting before the relational scope is applied.
            # Supply a conservative rowid window for dense, scoped searches.
            # Never infer IDs from sequence numbers: other imports can interleave.
            bounds=db.execute('SELECT min(r.id),max(r.id) FROM sources s '
                              'JOIN corpus_packs p ON p.source=s.id JOIN corpus_ranges r ON r.pack=p.pack '
                              'WHERE '+where,args).fetchone()
            if bounds[0] is None:return []
            clause+=' AND corpus_lex.rowid BETWEEN ? AND ?'
            filters.extend(bounds)
        rows=_take_routes(store,db,'SELECT '+fields+' FROM corpus_lex JOIN corpus_ranges r ON r.id=corpus_lex.rowid'+
                          join+clause+' AND '+where+' ORDER BY '+order,
                          [*filters,*args],ranges,n,cancel)
    else:rows=[]
    if len(rows)<n:
        grouping=' HAVING count(*)=? ORDER BY r.id' if require_all else ' ORDER BY count(*) DESC,r.id'
        count=[len(keys)] if require_all else []
        rows.extend(_take_routes(store,db,'SELECT '+fields+' FROM corpus_gate g JOIN corpus_ranges r ON r.id=g.shard'+
                        join+'g.term IN ('+','.join('?'*len(keys))+') AND '+where+
                        ' GROUP BY r.id'+grouping,[*keys,*args,*count],ranges,n-len(rows),cancel))
    return rows


def _lookup(store,shard,ranges,keys,cancel):
    fields,args=_bounds(ranges,'coalesce(c.chapter,0)' if shard['numbered'] else 'c.section','c.section')
    with corpus.opened(store,shard['pack'],shard['prefix']) as local,corpus.interruptible(local,cancel):
        if shard['fts']:
            sql='SELECT c.* FROM lex JOIN chunks c ON c.seq=lex.rowid WHERE lex MATCH ?'+fields+' ORDER BY rank LIMIT ?'
            params=['{title heading terms} : ('+_expression(keys)+')',*args,HITS_PER_ROUTE+1]
        else:
            sql=('SELECT c.* FROM terms t JOIN chunks c ON c.seq=t.idx WHERE t.t IN ('+','.join('?'*len(keys))+')'+
                 fields+' GROUP BY c.seq ORDER BY count(*) DESC,sum(min(tf,5)) DESC,c.seq LIMIT ?')
            params=[*keys,*args,HITS_PER_ROUTE+1]
        rows=[]
        for row in local.execute(sql,params):
            corpus._check(cancel)
            rows.append(corpus.passage(shard,shard,row))
        return rows[:HITS_PER_ROUTE],len(rows)>HITS_PER_ROUTE


def _ordinary(store,db,book,ids,ranges,keys,n):
    from .store import COLUMNS
    where,args=source_scope(book,ids)
    condition,bounds=_bounds(ranges,'coalesce(c.chapter,c.section)','c.section')
    selected=retrieval.lexical(db,store.fts,where+condition,[*args,*bounds],keys,n+1)
    return retrieval._rows(db,selected[:n],where+condition,[*args,*bounds],COLUMNS).values(),len(selected)>n


def _rank(store,db,book,ids,query,candidates,options,semantic=None):
    """Use the existing ranker, MMR, links, style and local cross-encoder.

    The ranker sometimes scans for literals and vector candidates. Its private
    SQLite view contains only the bounded shortlist, never the full corpus.
    """
    from .store import COLUMNS,quote
    from types import SimpleNamespace
    ranker=SimpleNamespace(fts=store.fts,encoder=semantic) if semantic else store
    with closing(sqlite3.connect(':memory:')) as local:
        local.row_factory=sqlite3.Row
        local.executescript(SCRATCH)
        if store.fts:
            local.execute("CREATE VIRTUAL TABLE lex USING fts5(title,heading,terms,tokenize='unicode61',detail=column)")
        else:
            local.execute('CREATE TABLE terms(t TEXT,idx INTEGER,tf INTEGER,PRIMARY KEY(t,idx)) WITHOUT ROWID')
        vectors={}
        seen=set()
        for idx,row in enumerate(sorted(candidates.values(),key=lambda r:(r['ordinal'],r['seq'])),1):
            if idx%16==1:corpus._check(options.get('cancel'))
            if row['source'] not in seen:
                seen.add(row['source'])
                local.execute('INSERT INTO sources(rowid,id,book,title,kind,origin,segments) VALUES(?,?,?,?,?,?,?)',
                              (row['ordinal'],row['source'],book,row['title'],row['kind'],row['origin'],0))
            local.execute('INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?,?)',
                          (idx,row['cid'],row['source'],row['seq'],row['section'],row['heading'],row['page'],
                           row['line'],row['body'],row['chapter']))
            store._terms(local,idx,retrieval.tokenize(row['title']),
                         corpus.heading_terms(row['heading'],row.get('metadata')),retrieval.tokenize(row['body']))
            if 'idx' in row:vectors[row['idx']]=idx
        local.execute('UPDATE sources SET segments=(SELECT count(*) FROM chunks WHERE source=sources.id)')
        pending=False
        if vectors and ranker.encoder.name and options.get('neural',True):
            rows=db.execute('SELECT idx,encoder,head,full FROM vectors WHERE encoder=? AND idx IN ('+
                            ','.join('?'*len(vectors))+')',[ranker.encoder.name,*vectors])
            local.executemany('INSERT INTO vectors VALUES(?,?,?,?)',((vectors[idx],name,head,full)
                               for idx,name,head,full in rows))
            pending=local.execute('SELECT count(*) FROM vectors').fetchone()[0]<len(vectors)
        if semantic and semantic.name and semantic.vectors:
            for cid,(head,full) in semantic.vectors.items():
                local.execute('INSERT INTO vectors SELECT idx,?,?,? FROM chunks WHERE cid=?',
                              (semantic.model,head,full,cid))
        def annotated(row):
            item=quote(row)
            metadata=candidates[row['cid']].get('metadata')
            if metadata:item['metadata']=metadata
            return item
        reply=retrieval.retrieve(ranker,local,book,ids,query,columns=COLUMNS,quote=annotated,**options)
        if not pending:reply.pop('indexPending',None)
        return reply


def search(store,db,book,ids,query,*,section_start=None,section_end=None,**options):
    ranges=_range(options.get('start'),options.get('end'),section_start,section_end)
    cancel=options.get('cancel')
    corpus._check(cancel)
    questions=options.get('questions')
    limit=options.get('limit',8)
    if (not isinstance(query,str) or len(query)>4096 or type(limit)!=int or not 1<=limit<=40 or
            questions is not None and (not isinstance(questions,list) or len(questions)>5 or
            any(not isinstance(q,str) or not q.strip() or len(q)>500 for q in questions))):
        return _rank(store,db,book,ids,query,{},options)  # shared input errors
    focus=query.strip()
    writing=None
    mode=options.get('mode','auto')
    if mode=='auto':
        writing=retrieval._writing_focus(focus) if len(focus)>2 else None
        if writing is not None:
            focus=writing or (questions[0].strip() if questions else '')
            mode='answer' if focus else 'overview'
        else:mode=retrieval.mode_for(focus)
    # Route by content, encode the original question, just as for an unsharded book.
    subject=retrieval.chapter_subject(focus,mode,writing is not None,questions)
    keys=[]
    for text in (subject,*(questions or [])):
        words=retrieval.query_terms(text)
        if not words and mode=='quote':
            words=list(dict.fromkeys(retrieval.terms(text,index=True)))[:48]
        if words and words not in keys:keys.append(words)
    if mode=='connections':
        anchors,roles=retrieval._relationship(focus)
        if anchors and roles:keys.append([*anchors,*roles][:48])
    quoted=retrieval.QUOTED.findall(focus)
    literal=retrieval.normal(focus.strip('‘’“”「」"')) if mode=='quote' else (
        retrieval.normal(quoted[0]) if len(quoted)==1 else '')
    short=not literal and mode=='answer' and 1<=len(subject)<=corpus.EDGE_CHARS
    if short:literal=retrieval.normal(subject)
    candidates={}
    opened=set()
    routes={}
    where,args=source_scope(book,ids)
    totals=db.execute('SELECT coalesce(sum(p.shards),0),max(p.fts) FROM corpus_packs p '
                      'JOIN sources s ON s.id=p.source WHERE '+where,args).fetchone()
    if not store.fts and totals[1]:raise ValueError('此语料索引需要带 FTS5 的 SQLite 运行时')
    truncated=False
    problems={}
    if mode=='quote':keys=[]
    for i,words in enumerate(keys):
        corpus._check(cancel)
        rows,cut=_ordinary(store,db,book,ids,ranges,words,96 if not i else 24)
        truncated|=cut
        for row in rows:candidates[row['cid']]=row
        budget=(MAX_ROUTES-len(routes))//(len(keys)-i)
        selected=_routes(store,db,book,ids,ranges,words,budget+1,cancel=cancel)
        truncated|=len(selected)>budget
        for shard in selected[:budget]:
            key=shard['prefix']
            if key not in routes:routes[key]=(shard,[])
            routes[key][1].extend(words)
    for key,(shard,words) in routes.items():
        corpus._check(cancel)
        opened.add(key)
        try:rows,cut=_lookup(store,shard,ranges,list(dict.fromkeys(words)),cancel)
        except corpus.ShardUnavailable as exc:
            exc.mark(problems)
            continue
        truncated|=cut
        for row in rows:candidates[row['cid']]=row
    probe=None
    if literal and (mode=='quote' or mode in ('answer','connections') and not any(
            literal in retrieval.normal(r['body']) for r in candidates.values())):
        from .corpus_quotes import Probe
        probe=Probe(store,db,book,ids,ranges,literal,opened,cancel)
        probe.find([shard for shard,_ in routes.values()] if short else None)
        problems.update(probe.problems)
        truncated|=probe.truncated
        candidates.update(probe.matches)
    semantic=None
    if (focus and mode in ('answer','connections') and
            options.get('neural',True) and store.encoder.name):
        from .corpus_semantic import Routing
        semantic=Routing(store.encoder,cancel)
        extra={}
        try:
            semantic.collect(store,db,book,ids,ranges,focus,questions,opened,extra,
                             no_anchor=not candidates and not (probe and probe.pairs))
            candidates.update(extra)
        except (InterruptedError,corpus.ShardIdentityError):raise
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error) as error:
            if getattr(error,'sqlite_errorcode',None)==sqlite3.SQLITE_INTERRUPT:
                raise InterruptedError('已取消') from error
            corpus._check(cancel)
            semantic.failed=semantic.partial=True
    sampled=0
    if mode in ('overview','style','timeline'):
        sampled=160 if mode=='style' else min(60,limit*2)
    elif (options.get('neural',True) and store.encoder.name and mode!='quote' and not candidates
            and not (semantic and semantic.failed)):
        sampled=12
    if sampled:
        for row in _samples(store,db,book,ids,ranges,sampled,cancel,opened,problems):candidates[row['cid']]=row
    reply=_rank(store,db,book,ids,query,candidates,options,semantic)
    if semantic:
        if semantic.failed or semantic.stats.get('incompatible') or semantic.stats.get('invalidSignatures'):
            reply['degraded']=True
        if semantic.pending:reply['indexPending']=True
        if semantic.stats['representatives']:reply['methods'].append('representatives')
        for key in ('busy','missing'):
            if semantic.stats.get(key):problems[key]=True
        truncated|=semantic.partial
    if problems:
        reply['degraded']=True
        truncated=True
    count=len(candidates)
    if probe:
        probe.include_matches(reply,limit)
        if probe.pairs:count+=len({row['cid'] for a,b,_ in probe.pairs for row in (a,b)}-candidates.keys())
        if probe.matches:reply['methods'].append('literal')
    if truncated:reply['partial']=True
    if totals[0] or truncated:
        if totals[0]:reply['methods'].insert(0,'shards')
        reply['corpus']={'shards':totals[0],'shardsOpened':len(opened),'candidates':count,
                         'sampled':bool(sampled),'truncated':truncated,**problems}
        if probe:reply['corpus']['literalChecks']=probe.inspected
        if semantic:
            reply['corpus']['semantic']={**semantic.stats,'partial':semantic.partial}
            reply['corpus']['sampled']|=semantic.stats['sampled']
    return reply
