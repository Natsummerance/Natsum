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
    docs=['\n'.join(filter(None,(r['title'][:100],r['heading'][:100],r['body']))) for r in rows]
    vectors=store.encoder.embed(docs)
    if len(rows)!=len(vectors):raise ValueError('向量批次缺失')
    if name!=store.encoder.name or cancel and cancel():return 0
    written=0
    with store.db(True) as db:
        for row,vec in zip(rows,vectors):
            # A refresh, removal, or cancellation can race a long inference.
            written+=db.execute('''INSERT OR IGNORE INTO vectors(idx,encoder,head,full)
                      SELECT idx,?,?,? FROM chunks WHERE idx=? AND cid=?''',
                      (name,prefix(vec).tobytes(),vec.tobytes(),row['idx'],row['cid'])).rowcount
    return written
