"""Disk-backed local text. A single catalog pointer publishes immutable SQLite shards.

A builder has no active source until its last transaction. Readers always filter
on the currently selected source, so an interrupted pack cannot contribute hits.
Independent databases are never ATTACHed or committed as one WAL transaction.
"""
from __future__ import annotations

from contextlib import closing, contextmanager, ExitStack
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import threading
from uuid import uuid4

from host_platform import lock_exclusive
from .corpus_text import passages
from . import terminology
from .documents import clean
from .retrieval import tokenize

STREAM_KINDS=frozenset(('txt','text','md','markdown','mdx','log','jsonl','ndjson'))
STREAM_THRESHOLD=8*1024**2
MAX_SOURCE_BYTES=1024**4
SHARD_BYTES=8*1024**2
MAX_SHARD_ROWS=16384
EDGE_CHARS=48
DISK_RESERVE=128*1024**2
BLOCK_BYTES=1024**2

SCHEMA="""
CREATE TABLE IF NOT EXISTS corpus_packs(
 pack TEXT PRIMARY KEY, source TEXT UNIQUE REFERENCES sources(id) ON DELETE SET NULL,
 bytes INTEGER NOT NULL, shards INTEGER NOT NULL, numbered INTEGER NOT NULL,
 fts INTEGER NOT NULL, first_cid TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS corpus_ranges(
 id INTEGER PRIMARY KEY AUTOINCREMENT, pack TEXT NOT NULL REFERENCES corpus_packs(pack) ON DELETE CASCADE,
 prefix TEXT UNIQUE NOT NULL, first_seq INTEGER NOT NULL, last_seq INTEGER NOT NULL,
 first_section INTEGER NOT NULL, last_section INTEGER NOT NULL,
 min_chapter INTEGER NOT NULL, max_chapter INTEGER NOT NULL, UNIQUE(pack,first_seq));
CREATE INDEX IF NOT EXISTS corpus_by_section ON corpus_ranges(pack,last_section);
CREATE TABLE IF NOT EXISTS corpus_gate(
 term TEXT NOT NULL, shard INTEGER REFERENCES corpus_ranges(id) ON DELETE CASCADE,
 PRIMARY KEY(term,shard)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS corpus_gate_shard ON corpus_gate(shard);
"""
SHARD_SCHEMA="""
CREATE TABLE chunks(seq INTEGER PRIMARY KEY, section INTEGER NOT NULL,
 heading TEXT NOT NULL,line INTEGER NOT NULL,body TEXT NOT NULL,chapter INTEGER,metadata TEXT NOT NULL,leading TEXT);
"""
PACK_NAME=re.compile(r'pack-([a-f0-9]{32})')
OWN_FILE=re.compile(r'(?:original|(?:[a-f0-9]{16}|sections)\.sqlite3(?:-journal)?)')
MARKER=b'Natsum corpus 1\n'
_guard=threading.RLock()
_readers={}
_deferred={}


class ShardIdentityError(ValueError):
    """Untrusted path or mismatched pack. Never downgrade a scope violation."""


class ShardUnavailable(ValueError):
    """An individual physical index could not be read."""
    def __init__(self,temporary=False):
        self.temporary=temporary
        super().__init__('语料分片暂时不可用，请稍后重试' if temporary else '语料分片缺失或损坏，请重新导入')

    def mark(self,status):
        if status is None:raise self
        status['busy' if self.temporary else 'missing']=True


def read_error(exc):
    """Only missing or corrupt index data may advance an indexing cursor."""
    if isinstance(exc,ShardUnavailable):return exc
    code=getattr(exc,'sqlite_errorcode',0)&255
    if isinstance(exc,InterruptedError):raise exc
    if code==sqlite3.SQLITE_INTERRUPT or isinstance(exc,sqlite3.Error) and str(exc)=='interrupted':
        raise InterruptedError('已取消') from exc
    if (isinstance(exc,FileNotFoundError) or code in (sqlite3.SQLITE_CORRUPT,sqlite3.SQLITE_NOTADB,
            sqlite3.SQLITE_FORMAT) or isinstance(exc,sqlite3.DatabaseError) and
            str(exc).startswith(('no such table:','no such column:','database disk image is malformed'))):
        return ShardUnavailable()
    if isinstance(exc,OSError) or code in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED,sqlite3.SQLITE_IOERR,
            sqlite3.SQLITE_CANTOPEN,sqlite3.SQLITE_NOMEM) or not code and isinstance(exc,sqlite3.OperationalError):
        return ShardUnavailable(temporary=True)
    raise exc


def should_stream(name,size):
    kind=Path(name).suffix.lower().lstrip('.')
    return kind in ('jsonl','ndjson') or kind in STREAM_KINDS and size>=STREAM_THRESHOLD


def setup(db,fts):
    if not fts:
        db.execute('DROP TRIGGER IF EXISTS corpus_cleanup')
        return
    # Contentless delete is available from SQLite 3.43. On older builds
    # retain the token dictionary so FTS can delete a retired shard.
    options=",content='',contentless_delete=1" if sqlite3.sqlite_version_info>=(3,43,0) else ''
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS corpus_lex USING fts5(words,tokenize='unicode61'"+options+")")
    db.execute('''CREATE TRIGGER IF NOT EXISTS corpus_cleanup AFTER DELETE ON corpus_ranges
                  BEGIN DELETE FROM corpus_lex WHERE rowid=old.id; END''')


def _check(cancel):
    if cancel and cancel():raise InterruptedError('已取消')


@contextmanager
def interruptible(db,cancel):
    """Check large posting walks even before SQLite yields its first result."""
    if not cancel:
        yield
        return
    db.set_progress_handler(lambda: int(bool(cancel())),16384)
    try:yield
    except sqlite3.OperationalError as exc:
        if getattr(exc,'sqlite_errorcode',None)==sqlite3.SQLITE_INTERRUPT:
            raise InterruptedError('已取消') from exc
        raise
    finally:db.set_progress_handler(None,0)


def heading_terms(heading,metadata):
    if not metadata:return tokenize(heading)
    # A record identifier or author can locate the text, but neither may
    # become part of an exact quotation or the prose used for style analysis.
    if isinstance(metadata,str):metadata=json.loads(metadata)
    labels=[heading,*(metadata.get(key,'') for key in ('title','author','id'))]
    return tokenize(' '.join(dict.fromkeys(labels)))


def _space(root,extra=0):
    if shutil.disk_usage(root).free<DISK_RESERVE+extra:
        raise ValueError('语料索引空间不足，请保留至少 128 MiB 可用空间')


def _regular(path,*,directory=False):
    info=path.lstat()
    if ((not stat.S_ISDIR(info.st_mode) if directory else
         not stat.S_ISREG(info.st_mode) or info.st_nlink!=1)
            or getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT
            or hasattr(os,'getuid') and info.st_uid!=os.getuid()):
        raise ShardIdentityError('语料分片路径异常')
    return path


def _folder(store,pack):
    if not re.fullmatch('[a-f0-9]{32}',pack):raise ShardIdentityError('语料分片编号无效')
    return _regular(store.corpus,directory=True)/('pack-'+pack)


def _sync(path):
    if os.name=='nt' and path.is_dir():return
    fd=os.open(path,os.O_RDWR if os.name=='nt' else os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)


@contextmanager
def reading(store):
    """Do not unlink a previous generation while a WAL reader still needs it."""
    key=store.corpus
    with _guard:_readers[key]=_readers.get(key,0)+1
    try:yield
    finally:
        ready=()
        with _guard:
            _readers[key]-=1
            if not _readers[key]:
                del _readers[key]
                ready=_deferred.pop(key,())
        if ready:retire(store,ready)


def _collect(store,pack):
    folder=_folder(store,pack)
    with ExitStack() as stack:
        if os.path.lexists(folder):
            _regular(folder,directory=True)
            marker=folder/'lease'
            if not os.path.lexists(marker):return
            lease=stack.enter_context(_regular(marker).open('r+b'))
            lock_exclusive(lease,blocking=False)
            if lease.read(64)!=MARKER+pack.encode():return
        while True:
            with store.db(True) as db:
                active=db.execute('SELECT source FROM corpus_packs WHERE pack=?',(pack,)).fetchone()
                if active and active[0] is not None:return
                # Bound each write transaction, including FTS deletion and
                # foreign-key maintenance for very large retired generations.
                removed=db.execute('DELETE FROM corpus_ranges WHERE id IN '
                        '(SELECT id FROM corpus_ranges WHERE pack=? LIMIT 64)',(pack,)).rowcount
                if removed<64:
                    db.execute('DELETE FROM corpus_packs WHERE pack=?',(pack,))
                    break
        if not os.path.lexists(folder):return
        for path in folder.iterdir():
            if OWN_FILE.fullmatch(path.name):_regular(path).unlink()
    if os.path.lexists(marker):_regular(marker).unlink()
    folder.rmdir()


def retire(store,packs):
    if not packs:return
    with _guard:
        if _readers.get(store.corpus):
            _deferred.setdefault(store.corpus,set()).update(packs)
            return
    for pack in packs:
        try:
            _collect(store,pack)
            with _guard:store._damaged_packs.discard(pack)
        except (OSError,sqlite3.Error,ValueError):
            # Busy builders, read-only disks and foreign files are never
            # force-removed. Revisit only our disposable packs on next open.
            pass


def recover(store):
    with store.db() as db:
        known=dict(db.execute('SELECT pack,source FROM corpus_packs'))
    abandoned={pack for pack,source in known.items() if not source}
    for path in store.corpus.iterdir():
        name=PACK_NAME.fullmatch(path.name)
        if name and name[1] not in known:abandoned.add(name[1])
    retire(store,abandoned)


def detach(db,source):
    row=db.execute('SELECT pack FROM corpus_packs WHERE source=?',(source,)).fetchone()
    if not row:return []
    db.execute('UPDATE corpus_packs SET source=NULL WHERE pack=?',(row[0],))
    return [row[0]]


def metadata(db,source):
    row=db.execute('SELECT shards,bytes FROM corpus_packs WHERE source=?',(source,)).fetchone()
    return {'sharded':True,**dict(row)} if row else {}


def _claim_upload(store,root,receipt,expected,limit,cancel,checking):
    """Consume one finished host upload. Never rename a workspace file."""
    from .store import identifier
    token,opened=receipt
    staged=_regular(store.staging/identifier(token))
    if not os.path.samestat(staged.lstat(),opened) or not expected or expected!=opened.st_size:
        raise ValueError('暂存文件已变化，请重新导入')
    _check(cancel)
    _space(root)
    target=root/'original'
    try:
        os.replace(staged,target)
    except OSError as exc:
        # Separate mounted volumes cannot transfer ownership by rename.
        if exc.errno!=errno.EXDEV:raise
        with staged.open('rb') as stream:
            if not os.path.samestat(os.fstat(stream.fileno()),opened):
                raise ValueError('暂存文件已变化，请重新导入')
            return _stage(root,stream,expected,limit,cancel,checking)
    digest=hashlib.sha256()
    size=0
    with _regular(target).open('r+b') as stream:
        current=os.fstat(stream.fileno())
        if not os.path.samestat(current,opened) or current.st_size!=expected:
            raise ValueError('暂存文件已变化，请重新导入')
        while True:
            _check(cancel)
            block=stream.read(min(BLOCK_BYTES,limit-size+1))
            if not block:break
            size+=len(block)
            if size>expected or size>limit:raise ValueError('暂存文件长度不符')
            digest.update(block)
            if checking:checking(size,expected)
        if size!=expected or os.fstat(stream.fileno()).st_mtime_ns!=current.st_mtime_ns:
            raise ValueError('暂存文件已变化，请重新导入')
        os.fsync(stream.fileno())
    return size,digest.hexdigest()


def _stage(root,stream,expected,limit,cancel,checking=None):
    _space(root,expected or 0)
    size=0
    sha=hashlib.sha256()
    with open(root/'original','xb',opener=lambda p,flags:os.open(p,flags,0o600)) as out:
        while True:
            _check(cancel)
            block=stream.read(min(BLOCK_BYTES,limit-size+1))
            if not isinstance(block,(bytes,bytearray)):raise ValueError('请选择二进制文件流')
            if not block:break
            size+=len(block)
            if size>limit:raise ValueError('语料超过单个来源容量限制')
            if expected is not None and size>expected:raise ValueError('文件大小已变化，请重新导入')
            if size//(16*BLOCK_BYTES)!=(size-len(block))//(16*BLOCK_BYTES):_space(root)
            out.write(block)
            sha.update(block)
            if checking and expected:checking(size,expected)
        if not size or expected is not None and size!=expected:
            raise ValueError('语料为空或文件大小已变化，请重新导入')
        out.flush()
        os.fsync(out.fileno())
    return size,sha.hexdigest()


def _broken_generation(store,source,cancel):
    """On an explicit same-file refresh, allow repair of missing/foreign shards.

    Ordinary duplicate imports do not walk the shard directory. Probe the
    boundaries of each immutable file, never all passages or posting lists.
    """
    with reading(store),store.db() as db:
        db.execute('BEGIN')
        pack=db.execute('SELECT p.pack,p.shards,p.fts,s.sections,s.segments FROM corpus_packs p '
                        'JOIN sources s ON s.id=p.source WHERE p.source=?',(source,)).fetchone()
        if not pack:return None
        key=pack['pack']
        with _guard:
            if key in store._damaged_packs:return key
        # An explicit refresh can repair an older skipped index even after
        # the underlying file has become readable again.
        if db.execute('SELECT 1 FROM corpus_progress WHERE pack=? AND skipped>0 LIMIT 1',(key,)).fetchone():
            return key
        try:
            with opened(store,key) as toc:
                for section in {1,pack['sections']}:
                    if not toc.execute('SELECT cid FROM sections WHERE section=?',(section,)).fetchone():return key
            count=expected=0
            for prefix,first,last in db.execute('SELECT prefix,first_seq,last_seq FROM corpus_ranges '
                                                'WHERE pack=? ORDER BY first_seq',(key,)):
                _check(cancel)
                if first!=expected or last<first:return key
                with opened(store,key,prefix) as local:
                    for seq in {first,last}:
                        if not local.execute('SELECT body FROM chunks WHERE seq=?',(seq,)).fetchone():return key
                    if pack['fts']:
                        if not store.fts:return key
                        local.execute('SELECT rowid FROM lex WHERE lex MATCH ? LIMIT 1',('probe',)).fetchone()
                    else:local.execute('SELECT t FROM terms LIMIT 1').fetchone()
                expected=last+1
                count+=1
            if count!=pack['shards'] or expected!=pack['segments']:return key
        except ShardUnavailable as exc:
            if exc.temporary:raise
            return key
        except ValueError:
            return key
    return None


@contextmanager
def _new_db(path,pack):
    # A crash can discard the entire unreferenced file. Sync once on seal,
    # before exposing it to any catalog reader.
    os.close(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600))
    with closing(sqlite3.connect(path)) as db:
        db.executescript('PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA temp_store=FILE;'
                         'CREATE TABLE identity(pack TEXT,filename TEXT);')
        db.execute('INSERT INTO identity VALUES(?,?)',(pack,path.name))
        yield db
        db.commit()
    _sync(path)


def _route(store,pack,prefix,first,last,low,high,chapters,db,cancel,names):
    _check(cancel)
    if store.fts:
        db.execute("CREATE VIRTUAL TABLE temp.vocab USING fts5vocab(main,lex,'row')")
        words=db.execute("SELECT group_concat(term,' ') FROM temp.vocab").fetchone()[0] or ''
    _check(cancel)
    with store.db(True) as directory:
        terminology.save(directory,names,pack=pack)
        shard=directory.execute('''INSERT INTO corpus_ranges(pack,prefix,first_seq,last_seq,
                      first_section,last_section,min_chapter,max_chapter) VALUES(?,?,?,?,?,?,?,?)''',
                      (pack,prefix,first,last,low,high,*chapters)).lastrowid
        if store.fts:
            directory.execute('INSERT INTO corpus_lex(rowid,words) VALUES(?,?)',(shard,words))
        else:
            directory.executemany('INSERT INTO corpus_gate VALUES(?,?)',
                    ((row[0],shard) for row in db.execute('SELECT DISTINCT t FROM terms')))
        _check(cancel)


def _build(store,root,pack,kind,title,size,shard_bytes,cancel,progress):
    def check():_check(cancel)
    def advanced(value):progress(min(size,value),size)
    total=count=section=shards=0
    numbered=False
    title_terms=tokenize(title)
    tail=''
    iterator=passages(root/'original',kind,title,check,advanced if progress else None)
    with closing(iterator),_new_db(root/'sections.sqlite3',pack) as toc:
        toc.execute('CREATE TABLE sections(section INTEGER PRIMARY KEY, seq INTEGER, chapter INTEGER,'
                    'heading TEXT,cid TEXT,segments INTEGER)')
        toc.execute('CREATE INDEX by_chapter ON sections(coalesce(chapter,0),section)')
        part=next(iterator,None)
        while part is not None:
            check()
            _space(root)
            prefix=secrets.token_hex(8)
            first,low=count,part.section
            start_chapter=end_chapter=part.chapter or 0
            filled=0
            names=[]
            with _new_db(root/(prefix+'.sqlite3'),pack) as db:
                db.execute(SHARD_SCHEMA)
                if store.fts:
                    db.execute("CREATE VIRTUAL TABLE lex USING fts5(title,heading,terms,edge,tokenize='unicode61',content='')")
                else:
                    db.execute('CREATE TABLE terms(t TEXT,idx INTEGER,tf INTEGER,PRIMARY KEY(t,idx)) WITHOUT ROWID')
                while part is not None and filled<shard_bytes and count-first<MAX_SHARD_ROWS:
                    cid=prefix+f'{count-first:08x}'
                    if not count:first_cid=cid
                    for a,b in terminology.definitions(part.body):names.append((a,b,cid))
                    if part.section!=section:
                        if section:
                            toc.execute('INSERT INTO sections VALUES(?,?,?,?,?,?)',(*header,count-header[1]))
                        section=part.section
                        header=(section,count,part.chapter,part.heading,cid)
                        heading_index=heading_terms(part.heading,part.metadata)
                    chapter=part.chapter or 0
                    numbered|=part.chapter is not None
                    start_chapter=min(start_chapter,chapter)
                    end_chapter=max(end_chapter,chapter)
                    db.execute('INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?)',
                               (count,section,part.heading,part.line,part.body,part.chapter,part.metadata,part.leading))
                    # A small positional overlap is searchable, including at a
                    # physical shard boundary. Never duplicate quoted prose.
                    edge=tokenize(tail+part.leading+part.body[:EDGE_CHARS]) if part.leading is not None else ''
                    if store.fts:
                        db.execute('INSERT INTO lex(rowid,title,heading,terms,edge) VALUES(?,?,?,?,?)',
                                   (count,title_terms,heading_index,tokenize(part.body),edge))
                    else:
                        store._terms(db,count,title_terms,heading_index,tokenize(part.body)+' '+edge)
                    tail=part.body[-EDGE_CHARS:]
                    total+=len(part.body)
                    filled+=len(part.body.encode())+len(part.metadata.encode())
                    count+=1
                    part=next(iterator,None)
                db.commit()
                _route(store,pack,prefix,first,count-1,low,section,(start_chapter,end_chapter),db,cancel,names)
            shards+=1
        if not count:raise ValueError('未发现可检索的正文')
        toc.execute('INSERT INTO sections VALUES(?,?,?,?,?,?)',(*header,count-header[1]))
    if progress:progress(size,size)
    check()
    return total,count,section,shards,numbered,first_cid


def ingest(store,book,stream,name,*,size=None,label='',kind=None,replace=None,cancel=None,progress=None,
           shard_bytes=SHARD_BYTES,max_bytes=MAX_SOURCE_BYTES,upload=None,checking=None):
    from .store import epoch,index_link,scope
    if not isinstance(name,str) or not name.strip():raise ValueError('来源名无效')
    leaf=Path(name.replace('\\','/')).name
    kind=(kind or Path(leaf).suffix or 'txt').lower().lstrip('.')
    if kind not in STREAM_KINDS:raise ValueError('大型语料须为 UTF-8 纯文本、Markdown 或 JSONL')
    if (type(max_bytes)!=int or not 0<max_bytes<=MAX_SOURCE_BYTES or
            size is not None and (type(size)!=int or not 0<size<=max_bytes)):
        raise ValueError('语料为空或超过单个来源容量限制')
    if type(shard_bytes)!=int or not 1<=shard_bytes<=64*1024**2:raise ValueError('分片容量无效')
    title=clean(label or Path(leaf).stem or '未命名')[:200]
    source=replace or uuid4().hex
    with store.db() as db:
        scope(db,book,[replace] if replace is not None else [])
        old=db.execute('SELECT sha,file FROM sources WHERE id=?',(source,)).fetchone()
    _check(cancel)
    pack=uuid4().hex
    root=_folder(store,pack)
    published=False
    retired=[]
    destination=None
    with _guard:
        root.mkdir(mode=0o700)
        lease=(root/'lease').open('xb')
        try:
            lease.write(MARKER+pack.encode())
            lease.flush()
            os.fsync(lease.fileno())
            lock_exclusive(lease)
        except BaseException:
            lease.close()
            raise
    try:
        if upload is not None:
            if stream is not None:raise ValueError('导入来源冲突')
            size,sha=_claim_upload(store,root,upload,size,max_bytes,cancel,checking)
        else:
            size,sha=_stage(root,stream,size,max_bytes,cancel,checking)
        repair=_broken_generation(store,source,cancel) if replace and old and old[0]==sha else None
        def existing(db):
            scope(db,book,[replace] if replace is not None else [])
            item=store._duplicate(db,book,'file:'+sha,sha,replace,None,None)
            if item:
                if repair and db.execute('SELECT 1 FROM corpus_packs WHERE pack=? AND source=?',
                                         (repair,source)).fetchone():
                    return None
                item.update(metadata(db,item['id']))
                return item
            if old and old[0]!=db.execute('SELECT sha FROM sources WHERE id=?',(source,)).fetchone()[0]:
                raise ValueError('来源已被更新，请重试')
        with store.db(True) as db:
            duplicate=existing(db)
            if duplicate:return duplicate
            db.execute('INSERT INTO corpus_packs VALUES(?,NULL,?,0,0,?,?)',(pack,size,int(store.fts),''))
        chars,count,sections,shards,numbered,cid=_build(
            store,root,pack,kind,title,size,shard_bytes,cancel,progress)
        _sync(root)
        _sync(store.corpus)
        _check(cancel)
        with store.db(True) as db:
            duplicate=existing(db)
            if duplicate:return duplicate
            _check(cancel)
            file=source+'-'+sha+'.'+kind
            values=(book,title,kind,leaf[:255],sha,'file:'+sha,file,epoch(),chars,count,sections)
            if replace:
                retired=detach(db,replace)
                db.execute('DELETE FROM chunks WHERE source=?',(source,))
                db.execute('DELETE FROM page_keys WHERE source=?',(source,))
                db.execute('DELETE FROM page_aliases WHERE source=?',(source,))
                db.execute('UPDATE sources SET book=?,title=?,kind=?,origin=?,sha=?,locator=?,file=?,added=?,'
                           'chars=?,segments=?,sections=? WHERE id=?',(*values,source))
            else:
                db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(source,*values))
            db.execute('UPDATE corpus_packs SET source=?,shards=?,numbered=?,first_cid=? WHERE pack=?',
                       (source,shards,int(numbered),cid,pack))
            os.replace(root/'original',store.files/file)
            if not old or old[1]!=file:destination=store.files/file
            _sync(store.files)
            _check(cancel)
        published=True
    except sqlite3.OperationalError as exc:
        if getattr(exc,'sqlite_errorcode',None)==sqlite3.SQLITE_FULL:
            raise ValueError('语料索引磁盘空间不足') from exc
        raise
    finally:
        lease.close()
        if not published:
            if destination:destination.unlink(missing_ok=True)
            retire(store,[pack])
    store.revision+=1
    if old and old[1]!=file:store._discard(old[1])
    retire(store,retired)
    return {'id':source,'title':title,'segments':count,'sections':sections,'chars':chars,'duplicate':False,
            'sharded':True,'shards':shards,'bytes':size,**index_link(cid)}


@contextmanager
def opened(store,pack,prefix='sections'):
    if prefix!='sections' and not re.fullmatch('[a-f0-9]{16}',prefix):raise ShardIdentityError('语料分片编号无效')
    try:
        root=_regular(_folder(store,pack),directory=True)
        path=_regular(root/(prefix+'.sqlite3'))
        with closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            if db.execute('SELECT pack,filename FROM identity').fetchone()!=(pack,path.name):
                raise ShardIdentityError('语料分片与索引不匹配，请重新导入')
            db.row_factory=sqlite3.Row
            yield db
    except InterruptedError:
        raise
    except (OSError,sqlite3.DatabaseError) as exc:
        error=read_error(exc)
        # A damaged interior page may not appear in the boundary probes.
        # Remember it for an explicit refresh without writing inside a read.
        if not error.temporary:
            with _guard:store._damaged_packs.add(pack)
        raise error from exc


def resolve(db,cid):
    if len(cid)==32:
        return db.execute('SELECT source,0 AS seq FROM corpus_packs WHERE source=?',(cid,)).fetchone()
    row=db.execute('''SELECT p.source,r.first_seq,r.last_seq FROM corpus_ranges r
                      JOIN corpus_packs p USING(pack) WHERE r.prefix=? AND p.source IS NOT NULL''',
                   (cid[:16],)).fetchone()
    if row:
        seq=row[1]+int(cid[16:],16)
        if seq<=row[2]:return {'source':row[0],'seq':seq}


def passage(source,shard,row):
    entry=dict(row)
    entry.pop('leading',None)
    metadata=entry.pop('metadata')
    if metadata:
        try:entry['metadata']=json.loads(metadata)
        except json.JSONDecodeError as exc:raise ShardUnavailable() from exc
    if source['numbered'] and entry['chapter'] is None:entry['chapter']=0
    cid=shard['prefix']+f"{row['seq']-shard['first_seq']:08x}"
    entry.update(source=source['id'],title=source['title'],book=source['book'],kind=source['kind'],
                 origin=source['origin'],ordinal=source['ordinal'],page=0,cid=cid)
    return entry


def window(store,db,source,first,last):
    result=[]
    while first<=last:
        shard=db.execute('SELECT * FROM corpus_ranges WHERE pack=? AND first_seq<=? ORDER BY first_seq DESC LIMIT 1',
                         (source['pack'],first)).fetchone()
        if not shard or shard['last_seq']<first:break
        with opened(store,source['pack'],shard['prefix']) as local:
            result.extend(passage(source,shard,row) for row in local.execute(
                'SELECT * FROM chunks WHERE seq BETWEEN ? AND ? ORDER BY seq',(first,last)))
        first=shard['last_seq']+1
    return result


def outline(store,row,offset,limit,bounds=None):
    from .store import index_link
    if bounds:
        # Page the selected chapters, not the first pages of the entire book.
        # Numbered packs use zero for a preface. Untitled sources fall back
        # to their physical section number, as in the search and read paths.
        field='coalesce(chapter,0)' if row['numbered'] else 'coalesce(chapter,section)'
        sql=f'SELECT * FROM sections WHERE {field} BETWEEN ? AND ? ORDER BY section LIMIT ? OFFSET ?'
        params=(*bounds,limit,offset)
    else:
        sql='SELECT * FROM sections WHERE section>? ORDER BY section LIMIT ?'
        params=(offset,limit)
    with opened(store,row['pack']) as local:
        return [{**dict(item),'chapter':item['chapter'] if item['chapter'] is not None
                 else (0 if row['numbered'] else None),'page':0,**index_link(item['cid'],'section-start')}
                for item in local.execute(sql,params)]
