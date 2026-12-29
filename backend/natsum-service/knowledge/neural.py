"""Local-only embeddings. Never fall through to a chat or internet endpoint."""
from array import array
import base64
import json
import math
import os
from pathlib import Path
import socket
import stat
import sys

from .documents import BREAK

QWEN = 'qwen3-embedding-8b:bf16:desktop-v1'


def gateway_path():
    if not hasattr(socket,'AF_UNIX') or not hasattr(os,'getuid'):
        return None
    path = Path(os.environ.get('NATSUM_RETRIEVAL_SOCKET') or
                Path.home()/'AI/state/local-retrieval/gateway.sock')
    try:
        info = path.lstat()
        if stat.S_ISSOCK(info.st_mode) and info.st_uid==os.getuid() and not info.st_mode & 0o077:
            return path
    except OSError:
        pass
    return None


def gateway(message,timeout=26):
    path=gateway_path()
    if not path:raise OSError('无本机检索服务')
    data=json.dumps(message,ensure_ascii=False,allow_nan=False).encode()+b'\n'
    if len(data)>65535:raise ValueError('请求超出本机检索批次上限')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(str(path))
        s.sendall(data)
        with s.makefile('rb') as f:
            raw=f.readline(600001)
    if not raw.endswith(b'\n') or len(raw)>600000:
        raise ValueError('本机检索响应无效')
    reply=json.loads(raw)
    if not isinstance(reply,dict) or reply.get('error'):
        raise OSError('本机检索服务繁忙')
    return reply


def unit(values):
    norm=math.sqrt(sum(x*x for x in values))
    if not math.isfinite(norm) or norm<1e-9:
        raise ValueError('无效的检索向量')
    return array('f',(x/norm for x in values))


def prefix(vec):
    return unit(vec[:min(384,len(vec))])


class LocalEncoder:
    """The unix-socket passages RPC accepts only text, never a URL operation or a user id."""
    @property
    def name(self):
        return QWEN if gateway_path() else None

    def _call(self,kind,query,documents):
        count=len(documents)+int(bool(query) and kind=='embed')
        if not 1<=count<=16:raise ValueError('检索批次超出上限')
        payload=gateway({'op':'passages','kind':kind,'q':query[:900],'docs':[d[:1150] for d in documents]})
        shape=payload.get('shape')
        if shape!=([count] if kind=='rerank' else [count,4096]):
            raise ValueError('检索向量形状不匹配')
        vec=array('f')
        vec.frombytes(base64.b64decode(payload['matrix'],validate=True))
        if sys.byteorder!='little':vec.byteswap()
        if len(vec)!=math.prod(shape) or not all(map(math.isfinite,vec)):
            raise ValueError('本机向量无效')
        if kind=='rerank':return list(vec)
        return [vec[i:i+4096] for i in range(0,len(vec),4096)]

    def embed(self,documents):
        return self._call('embed','',documents)

    def query(self,text):
        return self._call('embed',text,[])[0]

    def rerank(self,query,documents):
        return self._call('rerank',query,documents)

    def close(self):
        pass


def embedding_body(text):
    """Limit repetitive headers and OCR echoes in the encoder's input only."""
    if len(text)<120:return text
    chunks=[]
    start=0
    for boundary in BREAK.finditer(text):
        chunks.append(text[start:boundary.end()])
        start=boundary.end()
    if start<len(text):chunks.append(text[start:])
    if len(chunks)<4:return text
    counts={}
    result=[]
    for sentence in chunks:
        key=sentence.strip()
        if len(key)>=5:
            counts[key]=counts.get(key,0)+1
            if counts[key]>2:continue
        result.append(sentence)
    return ''.join(result)


def passage_views(row, name):
    """One citation can contain several E5 contexts. Keep offsets out of source IDs."""
    body=embedding_body(row['body'])
    title=row['title'][:100]
    heading=row['heading'][:100]
    if not name.startswith('multilingual-e5') or len(body)<=400 or (
            len(body)<750 and sum(ord(ch)>0x2ff for ch in body)<120):
        return ['\n'.join(filter(None,(title,heading,body)))]
    # Keep a complete sentence across window boundaries when possible. The
    # chunks in documents.py are at most 800 characters, hence <=3 views.
    max_width,overlap=360,64
    count=math.ceil((len(body)-overlap)/(max_width-overlap))
    width=math.ceil((len(body)+overlap*(count-1))/count)
    header='\n'.join(dict.fromkeys(filter(None,(title,heading))))[:100]
    starts=(round((len(body)-width)*i/(count-1)) for i in range(count))
    return ['\n'.join(filter(None,(header,body[start:start+width]))) for start in starts]


def encode_rows(store,name,rows,cancel):
    """Shared encoder path for ordinary chunks and sampled disk passages."""
    views=[passage_views(row,name) for row in rows]
    docs=[text for group in views for text in group]
    vectors=[]
    # Never lower precision or silently switch encoders. A busy local worker
    # may be able to complete a smaller batch. Retry once per subdivision,
    # within a fixed limit, without publishing half a passage or a stale ID.
    start=0
    capacity=16
    while start<len(docs):
        if name!=store.encoder.name or cancel and cancel():return []
        inputs=docs[start:start+capacity]
        try:
            encoded=store.encoder.embed(inputs)
        except OSError:
            if name!=store.encoder.name or cancel and cancel():return []
            if len(inputs)<=1 or name!=QWEN:raise
            capacity=(len(inputs)+1)//2
            continue
        if len(encoded)!=len(inputs):raise ValueError('向量批次缺失')
        vectors.extend(encoded)
        start+=len(inputs)
    if name!=store.encoder.name or cancel and cancel():return []
    offset=0
    result=[]
    for group in views:
        batch_views=vectors[offset:offset+len(group)]
        offset+=len(group)
        head=b''.join(prefix(vec).tobytes() for vec in batch_views)
        full=b''.join(vec.tobytes() for vec in batch_views)
        result.append((head,full))
    return result


def _ordinary_batch(store,db,name,source,batch,marker):
    """Seek past committed work instead of rescanning the prefix every batch."""
    if source:
        # UNIQUE(source,seq) starts from zero again after replacement. Scope
        # this hint to one catalog generation; never advance the global queue.
        previous,after=getattr(store,'_ordinary_source',(None,-1))
        if previous!=(marker,source):after=-1
        field,first='c.seq',-1
    else:
        # Stable AUTOINCREMENT ids also survive process restarts and deletes.
        cursor=db.execute('SELECT value FROM index_state WHERE key=?',('vector-after:'+name,)).fetchone()
        value=cursor[0] if cursor else None
        after=int(value) if isinstance(value,str) and len(value)<=19 and value.isdecimal() else 0
        if after>=2**63:after=0
        field,first='c.idx',0
    clause='c.source=? AND ' if source else ''
    scope=[source] if source else []
    sql=('''SELECT c.idx,c.cid,c.seq,s.title,c.heading,c.body FROM chunks c
             JOIN sources s ON s.id=c.source LEFT JOIN vectors v ON c.idx=v.idx AND v.encoder=?
             WHERE v.idx IS NULL AND '''+clause+field+'>? ORDER BY '+field+' LIMIT ?')
    rows=list(db.execute(sql,[name,*scope,after,batch]))
    if not rows and after>first:
        # A removed encoder or an interrupted repair can leave older holes.
        # The cursor is only a hint. Consult per-source counts before paying
        # for another walk, and ignore sharded sources with no ordinary rows.
        missing=db.execute('''SELECT coalesce(sum(max(0,s.segments-coalesce(v.indexed,0))),0)
            FROM sources s LEFT JOIN vector_counts v ON v.source=s.id AND v.encoder=?
            WHERE '''+('s.id=? AND ' if source else '')+
            'EXISTS(SELECT 1 FROM chunks WHERE source=s.id)',[name,*scope]).fetchone()[0]
        if missing:
            # Stop as soon as the last hole is found, keeping the high-water
            # mark when this batch repairs the entire prefix.
            rows=list(db.execute(sql,[name,*scope,first,min(batch,missing)]))
            if len(rows)==missing:return rows,after
    return rows,rows[-1]['seq' if source else 'idx'] if rows else after


def embed_pending(store,*,source=None,batch=5,cancel=None):
    """Index one bounded batch. No transaction held while an encoder is running."""
    name=store.encoder.name
    if not name or batch<1 or cancel and cancel():return 0
    marker=(name,store.revision)
    rows=[]
    if source or getattr(store,'_ordinary_done',None)!=marker:
        with store.db() as db:
            db.execute('BEGIN')
            rows,position=_ordinary_batch(store,db,name,source,batch,marker)
    if not rows:
        from .corpus_semantic import advance
        done=advance(store,name,source,batch,cancel)
        # Do not repeat a full ordinary backlog check for every shard batch.
        if not source:store._ordinary_done=marker if done else None
        return done
    blobs=encode_rows(store,name,rows,cancel)
    if not blobs:return 0
    written=0
    with store.db(True) as db:
        if name!=store.encoder.name or cancel and cancel():return 0
        for row,(head,full) in zip(rows,blobs):
            # A refresh, removal, or cancellation can race a long inference.
            written+=db.execute('''INSERT OR IGNORE INTO vectors(idx,encoder,head,full)
                      SELECT idx,?,?,? FROM chunks WHERE idx=? AND cid=?''',
                      (name,head,full,row['idx'],row['cid'])).rowcount
        if written and not source:
            db.execute('INSERT OR REPLACE INTO index_state(key,value) VALUES(?,?)',
                       ('vector-after:'+name,str(position)))
    if written:
        if source:store._ordinary_source=((marker,source),position)
        store._route_sweep=(None,0)
    return written
