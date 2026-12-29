"""Bounded literal verification for mixed and sharded collections.

The first lexical page is a relevance shortlist, not an exhaustive phrase
index. Probe positions separately and report any budget that cut the walk
short. Each returned citation still points at one immutable original row.
"""
from __future__ import annotations

from . import corpus, retrieval

MAX_ROUTES=64
MAX_ROWS=2048
PER_SHARD=96
PLAIN_WINDOW=512
MAX_MATCHES=96


def _crossing(left,right,gap,literal):
    """Map the normalized match back to original Unicode code-point offsets."""
    from .store import REF_PREFIX
    if (left['source']!=right['source'] or left['seq']+1!=right['seq'] or
            left['chapter']!=right['chapter'] or left['section']!=right['section']):
        return None
    start=left['body']
    end=right['body']
    text=start+gap+end
    boundary=len(start)+len(gap)
    folded=[retrieval.normal(c) for c in text]
    normalized=''.join(folded)
    if normalized!=retrieval.normal(text):return None
    lo=sum(map(len,folded[:len(start)]))
    hi=sum(map(len,folded[:boundary]))
    at=normalized.find(literal,max(0,hi-len(literal)+1))
    if at<0 or at>=lo:return None
    offsets=[i for i,s in enumerate(folded) for _ in s]
    a,b=offsets[at],offsets[at+len(literal)-1]+1
    if a>=len(start) or b<=boundary or retrieval.normal(text[a:b])!=literal:return None
    def part(row,first,last):
        return {'cid':row['cid'],'ref':REF_PREFIX+row['cid'],'seq':row['seq'],'start':first,'end':last}
    return {'text':text[a:b],'parts':[part(left,a,len(start)),part(right,0,b-boundary)]}


class Probe:
    def __init__(self,store,db,book,ids,ranges,literal,opened,cancel):
        self.store=store
        self.db=db
        self.book=book
        self.ids=ids
        self.ranges=ranges
        self.literal=literal
        self.opened=opened
        self.cancel=cancel
        self.matches={}
        self.pairs=[]
        self.problems={}
        self.truncated=False
        self.inspected=0
        self.route_limit=MAX_ROUTES

    def full(self):
        corpus._check(self.cancel)
        if self.inspected>=MAX_ROWS or len(self.matches)+len(self.pairs)>=MAX_MATCHES:
            self.truncated=True
            return True
        return False

    def ordinary(self,keys):
        from .store import COLUMNS
        from .corpus_search import source_scope,_bounds,_expression
        where,args=source_scope(self.book,self.ids)
        fields,params=_bounds(self.ranges,'coalesce(c.chapter,c.section)','c.section')
        # Preserve the regular store's punctuation and substring lookup for
        # small documents. Never let a single unrelated pack hide an exact
        # passage merely because it ranked below the normal lexical cutoff.
        sql=('SELECT '+COLUMNS+' FROM sources s CROSS JOIN chunks c ON c.source=s.id WHERE '+
             where+fields+' LIMIT ?')
        seen=set()
        for row in self.db.execute(sql,[*args,*params,PLAIN_WINDOW+1]):
            if self.full():return
            if len(self.matches)>=MAX_MATCHES//2:
                self.truncated=True
                return
            if len(seen)==PLAIN_WINDOW:break
            self.inspected+=1
            seen.add(row['idx'])
            if self.literal in retrieval.normal(row['body']):self.matches[row['cid']]=dict(row)
        else:return
        # The ordinary index has column-level, not positional, postings.
        # Intersect the terms and read from the other end of the book. A
        # BM25 cutoff here would repeat the first page of lexical distractors.
        # Infix matches can be absent, so do not assert completeness.
        self.truncated=True
        if not keys:return
        budget=min(PLAIN_WINDOW,MAX_ROWS-self.inspected)
        if self.store.fts:
            table,idx,clause='lex','lex.rowid','lex MATCH ?'
            param='terms : ('+_expression(keys,require_all=True)+')'
        else:
            table,idx,clause='terms t','t.idx','t.t=?'
            param=keys[-1]
        sql=('SELECT '+COLUMNS+' FROM '+table+' JOIN chunks c ON c.idx='+idx+
             ' JOIN sources s ON s.id=c.source WHERE '+clause+' AND '+where+fields+
             ' ORDER BY '+idx+' DESC LIMIT ?')
        for row in self.db.execute(sql,[param,*args,*params,budget]):
            if self.full() or len(self.matches)>=MAX_MATCHES//2:return
            if row['idx'] in seen:continue
            self.inspected+=1
            if self.literal in retrieval.normal(row['body']):self.matches[row['cid']]=dict(row)

    def pair(self,local,shard,right,gap):
        # Only open a preceding shard after the right-hand prefix agrees.
        prefix=retrieval.normal(right['body'])
        if not prefix or not any(prefix.startswith(self.literal[i:])
                for i in range(max(1,len(self.literal)-len(prefix)),len(self.literal))
                if self.literal[i]==prefix[0]):return
        if self.full():return
        prev=right['seq']-1
        if prev>=shard['first_seq']:
            row=local.execute('SELECT * FROM chunks WHERE seq=?',(prev,)).fetchone()
            if not row:raise corpus.ShardUnavailable()
            left=corpus.passage(shard,shard,row)
        else:
            if len(self.opened)>=self.route_limit:
                previous=self.db.execute('SELECT prefix FROM corpus_ranges WHERE pack=? AND first_seq<=? '
                    'ORDER BY first_seq DESC LIMIT 1',(shard['pack'],prev)).fetchone()
                if not previous or previous[0] not in self.opened:
                    self.truncated=True
                    return
            rows=corpus.window(self.store,self.db,shard,prev,prev)
            if not rows:raise corpus.ShardUnavailable()
            left=rows[0]
            self.opened.add(left['cid'][:16])
        self.inspected+=1
        span=_crossing(left,right,gap,self.literal)
        if span:self.pairs.append((left,right,span))

    def check_shard(self,shard,keys):
        from .corpus_search import _bounds,_phrase_expression
        fields,args=_bounds(self.ranges,'coalesce(c.chapter,0)' if shard['numbered'] else 'c.section','c.section')
        with corpus.opened(self.store,shard['pack'],shard['prefix']) as local,corpus.interruptible(local,self.cancel):
            can_join=any(r[1]=='leading' for r in local.execute('PRAGMA table_info(chunks)'))
            if not can_join:self.truncated=True
            expr=_phrase_expression(self.literal) if shard['fts'] else ''
            if expr:
                if can_join:expr=expr.replace('terms : ','{terms edge} : ',1)
                # Long quotes may extend outside the small positional overlap.
                # In that case include the right boundary's last indexed atom.
                if can_join and len(self.literal)>corpus.EDGE_CHARS:
                    self.truncated=True
                    if keys:expr='('+expr+') OR terms : "'+keys[-1].replace('"','""')+'"'
                sql='SELECT c.* FROM lex JOIN chunks c ON c.seq=lex.rowid WHERE lex MATCH ?'
                args=[expr,*args]
            elif keys and not shard['fts']:
                sql=('SELECT c.* FROM chunks c WHERE c.seq IN (SELECT idx FROM terms WHERE t IN ('+
                     ','.join('?'*len(keys))+'))')
                args=[*keys,*args]
            else:
                sql='SELECT c.* FROM chunks c WHERE 1'
            for i,row in enumerate(local.execute(sql+fields+' LIMIT ?',[*args,PER_SHARD+1])):
                if self.full():return
                if i==PER_SHARD:
                    self.truncated=True
                    break
                self.inspected+=1
                item=corpus.passage(shard,shard,row)
                if self.literal in retrieval.normal(item['body']):self.matches[item['cid']]=item
                elif can_join and row['leading'] is not None:
                    try:self.pair(local,shard,item,row['leading'])
                    except corpus.ShardUnavailable as exc:
                        exc.mark(self.problems)
                        self.truncated=True

    def find(self,selected=None):
        from .corpus_search import _routes
        if not self.literal:return
        fits=len(self.literal)<=corpus.EDGE_CHARS
        keys=(list(dict.fromkeys(retrieval.terms(self.literal)))[:48] if fits
              else retrieval.query_terms(self.literal))
        if not keys:keys=list(dict.fromkeys(retrieval.terms(self.literal,index=True)))[:48]
        self.ordinary(keys)
        if self.full():return
        # Load only route metadata, then visit matching positional indexes.
        # A sparse hit may be well beyond the first twelve lexical routes.
        if selected is None:
            routes=_routes(self.store,self.db,self.book,self.ids,self.ranges,keys,MAX_ROUTES+1,require_all=fits)
        else:
            from .corpus_search import MAX_ROUTES as typical
            self.route_limit=typical
            routes=selected
        for shard in routes:
            key=shard['prefix']
            if self.full() or key not in self.opened and len(self.opened)>=self.route_limit:
                self.truncated=True
                break
            self.opened.add(key)
            try:self.check_shard(shard,keys)
            except corpus.ShardUnavailable as exc:
                exc.mark(self.problems)
                self.truncated=True

    def include_matches(self,reply,limit):
        from .store import quote
        # The shared ranker intentionally skips long unquoted substrings
        # once it has lexical candidates. Keep a verified hit in that case.
        if self.matches and not any(row['cid'] in self.matches for row in reply['items']):
            reply['items']=[quote(next(iter(self.matches.values()))),*reply['items'][:limit-1]]
        if not self.pairs:return
        extra=[]
        seen=set()
        for left,right,span in self.pairs:
            for row,part in zip((left,right),span['parts']):
                if row['cid'] in seen:continue
                seen.add(row['cid'])
                extra.append({**quote(row),'quoteSpan':span,'match':[part['start'],part['end']]})
        direct=[row for row in reply['items'] if row['cid'] not in seen]
        combined=direct+extra if self.matches else extra+direct
        reply['items']=combined[:limit]
        reply['methods'].append('adjacent')
