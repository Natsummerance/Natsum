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


def embed_pending(store,*,source=None,batch=5,cancel=None):
    """Index one bounded batch. No transaction held while an encoder is running."""
    name=store.encoder.name
    if not name:return 0
    with store.db() as db:
        rows=list(db.execute('''SELECT c.idx,c.cid,s.title,c.heading,c.body FROM chunks c
                    JOIN sources s ON s.id=c.source LEFT JOIN vectors v ON c.idx=v.idx AND v.encoder=?
                    WHERE v.idx IS NULL '''+('AND s.id=? ' if source else '')+
                    'ORDER BY c.idx LIMIT ?', [name,*([source] if source else []),batch]))
    if not rows or cancel and cancel():return 0
    views=[passage_views(row,name) for row in rows]
    docs=[text for group in views for text in group]
    vectors=[]
    for start in range(0,len(docs),16):
        if name!=store.encoder.name or cancel and cancel():return 0
        inputs=docs[start:start+16]
        encoded=store.encoder.embed(inputs)
        if len(encoded)!=len(inputs):raise ValueError('向量批次缺失')
        vectors.extend(encoded)
    if name!=store.encoder.name or cancel and cancel():return 0
    written=offset=0
    with store.db(True) as db:
        for row,group in zip(rows,views):
            batch_views=vectors[offset:offset+len(group)]
            offset+=len(group)
            head=b''.join(prefix(vec).tobytes() for vec in batch_views)
            full=b''.join(vec.tobytes() for vec in batch_views)
            # A refresh, removal, or cancellation can race a long inference.
            written+=db.execute('''INSERT OR IGNORE INTO vectors(idx,encoder,head,full)
                      SELECT idx,?,?,? FROM chunks WHERE idx=? AND cid=?''',
                      (name,head,full,row['idx'],row['cid'])).rowcount
    return written
