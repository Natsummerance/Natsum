"""A single per-machine source store. No account, browser or model credentials."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time
from urllib.parse import urlsplit
from uuid import uuid4

from .documents import clean, parse
from .chapter import label_id
from . import corpus, corpus_search, corpus_semantic, terminology
from .identity import fingerprint, fingerprint_parts, page_labels
from .retrieval import tokenize, retrieve

SCHEMA = """
CREATE TABLE IF NOT EXISTS books(
 id TEXT PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sources(
 id TEXT PRIMARY KEY, book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
 title TEXT NOT NULL, kind TEXT NOT NULL, origin TEXT NOT NULL, sha TEXT NOT NULL,
 locator TEXT NOT NULL, file TEXT NOT NULL, added INTEGER NOT NULL,
 chars INTEGER NOT NULL, segments INTEGER NOT NULL, sections INTEGER NOT NULL,
 UNIQUE(book,sha), UNIQUE(book,locator));
CREATE TABLE IF NOT EXISTS page_keys(
 source TEXT PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE,
 sha TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS matching_pages ON page_keys(body);
CREATE TABLE IF NOT EXISTS page_aliases(
 book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
 source TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
 origin TEXT NOT NULL, title TEXT NOT NULL, sha TEXT NOT NULL,
 PRIMARY KEY(book,origin));
CREATE INDEX IF NOT EXISTS page_alias_source ON page_aliases(source);
CREATE TABLE IF NOT EXISTS chunks(
 idx INTEGER PRIMARY KEY AUTOINCREMENT, cid TEXT UNIQUE NOT NULL,
 source TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE, seq INTEGER NOT NULL,
 section INTEGER NOT NULL, heading TEXT NOT NULL, page INTEGER NOT NULL,
 line INTEGER NOT NULL, body TEXT NOT NULL, chapter INTEGER, UNIQUE(source,seq));
CREATE TABLE IF NOT EXISTS index_state(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS chapters ON chunks(source,section,seq);
CREATE TABLE IF NOT EXISTS vectors(
 idx INTEGER NOT NULL REFERENCES chunks(idx) ON DELETE CASCADE,
 encoder TEXT NOT NULL, head BLOB NOT NULL, full BLOB NOT NULL, PRIMARY KEY(encoder,idx));
CREATE INDEX IF NOT EXISTS vectors_idx ON vectors(idx);
-- Reading the shelf while indexing must not re-count every embedded
-- passage on every refresh. Keep counts in the same transaction as vectors.
CREATE TABLE IF NOT EXISTS vector_counts(
 source TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
 encoder TEXT NOT NULL, indexed INTEGER NOT NULL, PRIMARY KEY(source,encoder)) WITHOUT ROWID;
CREATE TRIGGER IF NOT EXISTS count_vector AFTER INSERT ON vectors BEGIN
 INSERT INTO vector_counts(source,encoder,indexed)
   SELECT source,NEW.encoder,1 FROM chunks WHERE idx=NEW.idx
   ON CONFLICT(source,encoder) DO UPDATE SET indexed=indexed+1;
END;
CREATE TRIGGER IF NOT EXISTS uncount_vector AFTER DELETE ON vectors BEGIN
 UPDATE vector_counts SET indexed=indexed-1
   WHERE source=(SELECT source FROM chunks WHERE idx=OLD.idx) AND encoder=OLD.encoder;
END;
-- On replacement the source survives. Remove its vectors while the mapping
-- from chunk to source still exists, before foreign-key cascade runs.
CREATE TRIGGER IF NOT EXISTS discard_chunk_vectors BEFORE DELETE ON chunks BEGIN
 DELETE FROM vectors WHERE idx=OLD.idx;
END;
CREATE TABLE IF NOT EXISTS bindings(
 workspace TEXT NOT NULL, session TEXT NOT NULL,
 book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE, sources TEXT NOT NULL,
 PRIMARY KEY(workspace,session));
CREATE TABLE IF NOT EXISTS binding_ranges(
 workspace TEXT NOT NULL, session TEXT NOT NULL, first INTEGER, last INTEGER,
 PRIMARY KEY(workspace,session),
 FOREIGN KEY(workspace,session) REFERENCES bindings(workspace,session) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
 started INTEGER NOT NULL, state TEXT NOT NULL, done INTEGER NOT NULL,
 total INTEGER NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS uploads(
 id TEXT PRIMARY KEY, book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
 name TEXT NOT NULL, started INTEGER NOT NULL, expected INTEGER NOT NULL);
"""
COLUMNS = 'c.idx,c.cid,c.seq,c.section,c.heading,c.page,c.line,c.body,c.chapter,s.rowid AS ordinal,s.id AS source,s.title,s.origin,s.kind,s.book'
FIRST_CID = ('coalesce((SELECT c.cid FROM chunks c WHERE c.source=s.id AND c.seq=0),'
             '(SELECT p.first_cid FROM corpus_packs p WHERE p.source=s.id)) AS cid')
IDENTIFIER = re.compile(r'[0-9a-f]{24,32}')
REF_PREFIX = '#natsum-source-'


def epoch():
    return int(time.time()*1000)


def title(value):
    if not isinstance(value,str) or len(value)>200 or not clean(value):
        raise ValueError('请输入 1–200 字名称')
    return clean(value).replace('\n',' ').replace('\r',' ')


def identifier(value):
    if not isinstance(value,str) or not IDENTIFIER.fullmatch(value):
        raise ValueError('知识库编号无效')
    return value


def private_directory(base):
    base.mkdir(parents=True,exist_ok=True,mode=0o700)
    info=base.lstat()
    if (not stat.S_ISDIR(info.st_mode) or
            getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT or
            hasattr(os,'getuid') and info.st_uid!=os.getuid()):
        raise ValueError('知识库目录无效')
    if os.name!='nt' and info.st_mode&0o077:base.chmod(0o700)
    return base


def digest(data):
    return hashlib.sha256(data).hexdigest()


def public_page(origin,kind):
    # Public research must not learn about a page in an authenticated browser
    # or a private Tor session through a normalized-text match.
    if kind=='browser' or not origin.startswith(('https://','http://')):
        return False
    return not (urlsplit(origin).hostname or '').endswith('.onion')


def index_link(cid,kind='source-start'):
    """An entry point into a document, not evidence for a claim elsewhere."""
    if not cid:return {}
    return {'cid':cid,'ref':REF_PREFIX+cid,'refKind':kind}


def reference_id(value):
    token=identifier(value.removeprefix(REF_PREFIX) if isinstance(value,str) else value)
    if len(token) not in (24,32):raise ValueError('引用编号无效')
    return token


def quote(row):
    item=dict(row)
    item.pop('idx',None)
    item.pop('ordinal',None)
    item['location']=' · '.join(x for x in (
        item['heading'],f"第 {item['page']} 页" if item['page'] else '',
        f"第 {item['seq']+1} 段") if x)
    item['ref']=REF_PREFIX+item['cid']
    return item


def scope(db,book,sources):
    if not db.execute('SELECT 1 FROM books WHERE id=?',(identifier(book),)).fetchone():
        raise ValueError('知识库不存在')
    if not isinstance(sources,list) or len(sources)>4096:
        raise ValueError('来源选择无效')
    ids=list(dict.fromkeys(identifier(x) for x in sources))
    if ids:
        placeholders=','.join('?'*len(ids))
        count=db.execute('SELECT COUNT(*) FROM sources WHERE book=? AND id IN ('+
                         placeholders+')',[book,*ids]).fetchone()[0]
        if count!=len(ids):
            raise ValueError('所选来源不在这个知识库中')
    return ids


def chapter_numbers(title,headings,inherited=()):
    # Chapters and navigation sections differ. Keep volume headings, subheads
    # and front matter readable without shifting the requested chapter range.
    labels={h:label_id(h) for h in set(headings)}
    named=label_id(title)
    numbered=any(inherited) or any(n and n[0] for n in labels.values())
    current=named[1] if named and named[0] else (0 if numbered else None)
    result=[]
    for i,heading in enumerate(headings):
        n=labels[heading]
        if inherited and inherited[i] is not None:current=inherited[i]
        elif n and n[0]:current=n[1]
        result.append(current)
    return result


def _page_matches(db,row,signature):
    # Use the same indexed body digest as older clients. Fetch only the
    # opening heading of a possible match, never rescan all archived pages.
    if not signature or row['body']!=signature.key:return False
    first=db.execute('SELECT heading FROM chunks WHERE source=? AND seq=0',(row['id'],)).fetchone()
    return bool(first and page_labels(row['title'],first[0])==signature.labels)


def _repair_chapters(db,item,doc,chapters,cancel):
    """Explicit same-file refresh only. Do not move or reinterpret a citation."""
    if item['segments']!=len(chapters) or item['title']!=doc.title:return False
    backfill=not db.execute('SELECT 1 FROM chunks c JOIN reading_names n ON n.chunk=c.idx '
                            'WHERE c.source=? LIMIT 1',(item['id'],)).fetchone()
    pending=[]
    rows=db.execute('SELECT idx,chapter,seq,section,heading,page,line,body,cid FROM chunks '
                    'WHERE source=? ORDER BY seq',(item['id'],))
    changes=[]
    for part,number in zip(doc.segments,chapters):
        if not part.seq%128:corpus._check(cancel)
        row=next(rows,None)
        if not row or row['seq']!=part.seq or row[4:8]!=(part.heading,part.page,part.line,part.body):
            return False
        if backfill:
            anchors=[(a,b,row['cid']) for a,b in terminology.definitions(part.body)]
            if anchors:pending.append((row['idx'],anchors))
        if row['chapter']!=number or row['section']!=part.section:
            changes.append((number,row['idx'],part.section))
    if next(rows,None):return False
    # Old versions have no name links. Only rebuild the selected document
    # on an explicit refresh, after matching the entire original in order.
    for idx,anchors in pending:
        corpus._check(cancel)
        terminology.save(db,anchors,chunk=idx)
    if not changes:return False
    db.execute('UPDATE sources SET sections=? WHERE id=?',
               (len({part.section for part in doc.segments}),item['id']))
    for i,(number,idx,section) in enumerate(changes):
        if not i%128:corpus._check(cancel)
        db.execute('UPDATE chunks SET chapter=?,section=? WHERE idx=?',(number,section,idx))
        # Seek via (encoder,idx). Keep all original vectors and signatures.
        for name, in db.execute('SELECT encoder FROM vectors WHERE idx=?',(idx,)):
            db.execute('UPDATE corpus_signatures SET chapter=?,section=? WHERE encoder=? AND idx=? AND kind=0',
                       (number if number is not None else section,section,name,idx))
    corpus._check(cancel)
    return True


class Store:
    def __init__(self,root,encoder):
        self.root=private_directory(Path(root)/'knowledge')
        self.files=private_directory(self.root/'sources')
        self.staging=private_directory(self.root/'incoming')
        self.corpus=private_directory(self.root/'corpus')
        self.path=self.root/'index.sqlite3'
        self.encoder=encoder
        self.revision=0
        self._damaged_packs=set()
        if not os.path.lexists(self.path):
            try:
                fd=os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                os.close(fd)
            except FileExistsError:pass
        for name in ('','-wal','-shm','-journal'):
            p=Path(str(self.path)+name)
            if not os.path.lexists(p):continue
            info=p.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or (
                    hasattr(os,'getuid') and info.st_uid!=os.getuid()):
                raise ValueError('知识库索引路径异常')
        with self.db() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA+corpus.SCHEMA+corpus_semantic.SCHEMA+terminology.SCHEMA)
            db.execute('BEGIN IMMEDIATE')
            if 'chapter' not in {r['name'] for r in db.execute('PRAGMA table_info(chunks)')}:
                db.execute('ALTER TABLE chunks ADD COLUMN chapter INTEGER')
                for source,label in db.execute('SELECT id,title FROM sources'):
                    headings=[r[0] for r in db.execute('SELECT heading FROM chunks WHERE source=? ORDER BY seq',(source,))]
                    db.executemany('UPDATE chunks SET chapter=? WHERE source=? AND seq=?',
                                   ((n,source,i) for i,n in enumerate(chapter_numbers(label,headings))))
            if not db.execute("SELECT 1 FROM index_state WHERE key='vector_counts_v1'").fetchone():
                db.execute('DELETE FROM vector_counts')
                db.execute('''INSERT INTO vector_counts(source,encoder,indexed)
                           SELECT c.source,v.encoder,count(*) FROM vectors v JOIN chunks c USING(idx)
                           GROUP BY c.source,v.encoder''')
                db.execute("INSERT INTO index_state VALUES('vector_counts_v1','1')")
            self._open_lexical(db)
            corpus.setup(db,self.fts)
            self._open_page_keys(db)
            db.execute('PRAGMA user_version=3')
        corpus.recover(self)

    @staticmethod
    def _open_page_keys(db):
        # Older libraries retain every source ID and citation, even where two
        # existing sources are now recognized as copies. Only new imports merge.
        for source,name,origin,kind,sha in db.execute('''
            SELECT s.id,s.title,s.origin,s.kind,s.sha FROM sources s
            LEFT JOIN page_keys k ON k.source=s.id
            WHERE (k.source IS NULL OR k.sha!=s.sha) AND s.locator LIKE 'http%' ''').fetchall():
            if not public_page(origin,kind):
                continue
            parts=db.execute('SELECT heading,body FROM chunks WHERE source=? ORDER BY seq',(source,))
            signature=fingerprint_parts(name,parts)
            db.execute('DELETE FROM page_aliases WHERE source=?',(source,))
            db.execute('INSERT OR REPLACE INTO page_keys VALUES(?,?,?)',(source,sha,signature.key))

    def _open_lexical(self,db):
        # Some portable SQLite builds omit FTS5. An upgrade can change
        # availability in either direction. Rebuild only the derived index.
        try:
            db.execute('CREATE VIRTUAL TABLE temp.kb_test USING fts5(x)')
            db.execute('DROP TABLE temp.kb_test')
            self.fts=True
        except sqlite3.OperationalError as error:
            if 'no such module' not in str(error):raise
            self.fts=False
        method=('fts5' if self.fts else 'terms')+':unihan-17-script2'
        previous=db.execute("SELECT value FROM index_state WHERE key='lexical'").fetchone()
        table='lex' if self.fts else 'terms'
        rebuild=(not previous or previous[0]!=method or
                 not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())
        if self.fts:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS lex USING fts5(title,heading,terms,tokenize='unicode61',detail=column)")
            db.execute('''CREATE TRIGGER IF NOT EXISTS lex_cleanup AFTER DELETE ON chunks
                          BEGIN DELETE FROM lex WHERE rowid=old.idx; END''')
        else:
            db.execute('DROP TRIGGER IF EXISTS lex_cleanup')
            db.execute('CREATE TABLE IF NOT EXISTS terms(t TEXT,idx INTEGER REFERENCES chunks ON DELETE CASCADE,tf INTEGER,PRIMARY KEY(t,idx)) WITHOUT ROWID')
            db.execute('CREATE INDEX IF NOT EXISTS terms_idx ON terms(idx)')
        if not rebuild:return
        db.execute('DELETE FROM '+table)
        for idx,label,heading,body in db.execute('SELECT c.idx,s.title,c.heading,c.body FROM chunks c JOIN sources s ON c.source=s.id ORDER BY c.idx'):
            self._terms(db,idx,tokenize(label),tokenize(heading),tokenize(body))
        db.execute("INSERT OR REPLACE INTO index_state(key,value) VALUES('lexical',?)",(method,))

    def _terms(self,db,idx,title_terms,headings,tokens):
        if self.fts:
            db.execute('INSERT INTO lex(rowid,title,heading,terms) VALUES(?,?,?,?)',
                       (idx,title_terms,headings,tokens))
        else:
            from collections import Counter
            tf=Counter((' '.join([title_terms,headings,tokens])).split())
            db.executemany('INSERT INTO terms VALUES(?,?,?)',((key,idx,value) for key,value in tf.items()))

    @contextmanager
    def db(self,write=False):
        db=sqlite3.connect(self.path,timeout=12)
        db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            if write:db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        finally:
            db.close()

    def create(self,name,*,bind_if=None):
        """Create and switch the requesting session only if its selection is unchanged."""
        book=uuid4().hex
        label=title(name)
        with self.db(True) as db:
            if bind_if is not None:
                workspace,sid,expected=bind_if
                key=self._binding(workspace,sid)
                if self._selection(db,key)!=expected:
                    raise ValueError('会话资料范围已更改，请重试')
            try:db.execute('INSERT INTO books VALUES(?,?,?)',(book,label,epoch()))
            except sqlite3.IntegrityError as exc:raise ValueError('已有同名知识库') from exc
            if bind_if is not None:
                db.execute('INSERT OR REPLACE INTO bindings VALUES(?,?,?,?)',(*key,book,'[]'))
        return {'id':book,'name':label}

    def rename(self,book,name):
        with self.db(True) as db:
            scope(db,book,[])
            try:db.execute('UPDATE books SET name=? WHERE id=?',(title(name),book))
            except sqlite3.IntegrityError as exc:raise ValueError('已有同名知识库') from exc
        return {'id':book,'name':title(name)}

    def find_book(self,ref):
        if not isinstance(ref,str) or not ref:raise ValueError('请指定一个知识库')
        with self.db() as db:
            row=db.execute('SELECT id FROM books WHERE id=? OR name=? ORDER BY id=? DESC LIMIT 1',
                           (ref,ref,ref)).fetchone()
        if not row:raise ValueError('找不到指定的知识库')
        return row['id']

    def list(self,book=None):
        encoder=self.encoder.name
        with self.db() as db:
            db.execute('BEGIN')
            books=[dict(r) for r in db.execute('''SELECT b.id,b.name,b.created,COUNT(s.id) AS sources,
                         coalesce(SUM(s.chars),0) AS chars,coalesce(SUM(s.segments),0) AS segments
                         FROM books b LEFT JOIN sources s ON b.id=s.book GROUP BY b.id ORDER BY b.created,b.id''')]
            sources=[]
            if book:
                scope(db,book,[])
                sources=[dict(r) for r in db.execute(f'''SELECT id,title,kind,origin,added,chars,segments,sections,{FIRST_CID},
                         coalesce((SELECT indexed FROM vector_counts
                          WHERE source=s.id AND encoder=?),0) AS indexed
                         FROM sources s WHERE book=? ORDER BY rowid''',(encoder,book))]
                aliases={}
                for source,url in db.execute('SELECT source,origin FROM page_aliases WHERE book=? ORDER BY rowid',(book,)):
                    aliases.setdefault(source,[]).append(url)
                packs={r[0]:{'sharded':True,'shards':r[1],'bytes':r[2],'representativeVectors':r[3] or 0,
                    'representativePending':bool(encoder and r[4]),'skippedShards':r[5] or 0} for r in db.execute(
                    '''SELECT p.source,p.shards,p.bytes,x.indexed,coalesce(x.next_seq,0)<s.segments,x.skipped
                    FROM corpus_packs p JOIN sources s ON s.id=p.source LEFT JOIN corpus_progress x
                    ON x.pack=p.pack AND x.encoder=? WHERE s.book=?''',(encoder,book))}
                for item in sources:
                    item.update(index_link(item.pop('cid')))
                    if item['id'] in aliases:item['aliases']=aliases[item['id']]
                    if item['id'] in packs:item.update(packs[item['id']])
        return {'books':books,'sources':sources,'encoder':encoder}

    @staticmethod
    def _binding(workspace,sid):
        if not isinstance(sid,str) or not sid or len(sid)>260:
            raise ValueError('会话编号无效')
        return digest(os.fsencode(os.path.normcase(os.path.realpath(workspace)))),sid

    @staticmethod
    def _selection(db,key):
        row=db.execute('SELECT book,sources,name FROM bindings JOIN books ON books.id=bindings.book '
                       'WHERE workspace=? AND session=?',key).fetchone()
        if not row:return None
        result={'book':row['book'],'sources':json.loads(row['sources']),'name':row['name']}
        bounds=db.execute('SELECT first,last FROM binding_ranges WHERE workspace=? AND session=?',key).fetchone()
        if bounds:
            if bounds[0] is not None:result['start']=bounds[0]
            if bounds[1] is not None:result['end']=bounds[1]
        return result

    def selection(self,workspace,sid):
        with self.db() as db:
            return self._selection(db,self._binding(workspace,sid))

    def bind(self,workspace,sid,book=None,sources=None,*,start=None,end=None):
        key=self._binding(workspace,sid)
        with self.db(True) as db:
            if book:
                ids=scope(db,book,[] if sources is None else sources)
                if any(x is not None and (type(x)!=int or not 0<=x<=2**31-1) for x in (start,end)):
                    raise ValueError('章节序号无效')
                if start is not None and end is not None and end<start:raise ValueError('结束章节须不小于起始章节')
                db.execute('INSERT OR REPLACE INTO bindings VALUES(?,?,?,?)',(*key,book,json.dumps(ids)))
                if start is not None or end is not None:
                    db.execute('INSERT INTO binding_ranges VALUES(?,?,?,?)',(*key,start,end))
            else:
                db.execute('DELETE FROM bindings WHERE workspace=? AND session=?',key)
        return self.selection(workspace,sid)

    def _discard(self,filename):
        # Only our own immutable copies, never the selected originals.
        if re.fullmatch(r'[a-f0-9]{32}-[a-f0-9]{64}\.[a-z0-9]+',filename):
            (self.files/filename).unlink(missing_ok=True)

    def remove(self,book,source=None):
        with self.db(True) as db:
            scope(db,book,[source] if source is not None else [])
            packs=[r[0] for r in db.execute('SELECT p.pack FROM corpus_packs p JOIN sources s ON s.id=p.source '
                    'WHERE s.book=? AND (? IS NULL OR s.id=?)',(book,source,source))]
            if source is not None:
                files=[db.execute('SELECT file FROM sources WHERE id=?',(source,)).fetchone()[0]]
                # Dropping the last selected source must not expand scope to all.
                for row in db.execute('SELECT * FROM bindings WHERE book=?',(book,)).fetchall():
                    ids=json.loads(row['sources'])
                    if source not in ids:continue
                    ids.remove(source)
                    keys=row['workspace'],row['session']
                    if ids:
                        db.execute('UPDATE bindings SET sources=? WHERE workspace=? AND session=?',
                                   (json.dumps(ids),*keys))
                    else:db.execute('DELETE FROM bindings WHERE workspace=? AND session=?',keys)
                db.execute('DELETE FROM sources WHERE id=?',(source,))
            else:
                files=[r[0] for r in db.execute('SELECT file FROM sources WHERE book=?',(book,))]
                db.execute('DELETE FROM books WHERE id=?',(book,))
        self.revision+=1
        for file in files:self._discard(file)
        corpus.retire(self,packs)
        return {'removed':len(files)}

    @staticmethod
    def _alias(db,book,source,origin,name,sha):
        # A redirect can change over time. Do not steal a primary URL from an
        # earlier source, or count the alternate spelling as a new witness.
        if db.execute('SELECT 1 FROM sources WHERE book=? AND locator=?',(book,origin)).fetchone():
            return
        db.execute('''INSERT INTO page_aliases(book,source,origin,title,sha) VALUES(?,?,?,?,?)
                      ON CONFLICT(book,origin) DO UPDATE SET source=excluded.source,
                      title=excluded.title,sha=excluded.sha''',(book,source,origin,name,sha))

    @staticmethod
    def _duplicate(db,book,locator,sha,replace,doc,signature):
        """Inspect and record copies under the same writer lock as the import."""
        columns=(f'SELECT s.id,s.title,s.segments,s.origin,s.sha,k.body,{FIRST_CID} FROM sources s '
                 'LEFT JOIN page_keys k ON k.source=s.id AND s.sha=k.sha WHERE s.book=? AND ')
        primary=db.execute(columns+'s.locator=?',(book,locator)).fetchone()
        if primary and replace and primary['id']!=replace:
            raise ValueError('库中已有相同来源')
        row=primary if primary and not replace else db.execute(columns+'s.sha=?',(book,sha)).fetchone()
        if row is None and signature and signature.length:
            # Only the same body, in this book, with matching chapter labels.
            matches=db.execute(columns+'k.body=? ORDER BY s.rowid',(book,signature.key))
            row=next((r for r in matches if _page_matches(db,r,signature)),None)
            if row and row['id']==replace:
                # User requested a refresh. The original bytes may have changed.
                return None
        if not row:
            return None
        if replace and row['id']!=replace:
            raise ValueError('库中已有相同内容')
        result={'id':row['id'],'title':row['title'],'segments':row['segments'],'duplicate':True}
        result.update(index_link(row['cid']))
        if row['sha']==sha:
            result['reason']='identical'
        elif _page_matches(db,row,signature):
            result['reason']='same-text'
        else:
            # Collect does not silently change the version underlying a citation.
            result.update(reason='changed',changed=True)
        if signature and row['body']:
            result['origin']=row['origin']
            if locator!=row['origin']:
                Store._alias(db,book,row['id'],locator,doc.title,sha)
        return result

    def ingest_stream(self,book,stream,name,*,size=None,label='',kind=None,replace=None,cancel=None,progress=None,
                      shard_bytes=corpus.SHARD_BYTES,max_bytes=corpus.MAX_SOURCE_BYTES,upload=None,checking=None):
        """The caller owns the already-authorized binary stream and closes it."""
        return corpus.ingest(self,book,stream,name,size=size,label=label,kind=kind,replace=replace,
                            cancel=cancel,progress=progress,shard_bytes=shard_bytes,max_bytes=max_bytes,
                            upload=upload,checking=checking)

    def ingest(self,book,data,name,*,origin='',kind=None,label='',replace=None,cancel=None,document=None,
               via_browser=False,requested_url=None):
        if not isinstance(name,str) or not name.strip():raise ValueError('来源名无效')
        if (not origin and not document and not via_browser and
                corpus.should_stream('x.'+kind if kind else name,len(data))):
            return self.ingest_stream(book,io.BytesIO(data),name,size=len(data),label=label,kind=kind,
                                      replace=replace,cancel=cancel)
        leaf=Path(name.replace('\\','/')).name[:255]
        sha=digest(data)
        locator=origin if origin.startswith(('http://','https://')) else 'file:'+sha
        public=public_page(origin,'browser' if via_browser else kind)
        redirected=public and requested_url and requested_url!=origin and public_page(requested_url,kind)
        with self.db() as db:
            scope(db,book,[replace] if replace is not None else [])
            if not public:
                item=db.execute(f'SELECT id,title,segments,{FIRST_CID} FROM sources s WHERE book=? AND sha=?',(book,sha)).fetchone()
                if item:
                    if replace is not None and item['id']!=replace:raise ValueError('库中已有相同内容')
                    meta=corpus.metadata(db,item['id'])
                    refresh_kind=kind or Path(leaf).suffix.lstrip('.').lower()
                    if not replace or meta or refresh_kind not in corpus.STREAM_KINDS|{'html','htm','xhtml'}:
                        return {'id':item['id'],'title':item['title'],'segments':item['segments'],
                                'duplicate':True,'reason':'identical',**index_link(item['cid']),**meta}
        doc=document or parse(data,leaf,kind=kind,title=label,url=origin)
        if cancel and cancel():raise InterruptedError('已取消')
        signature=fingerprint(doc,cancel=cancel) if public else None
        source=replace or uuid4().hex
        count=len(doc.segments)
        chunks=[]
        chapter_map=chapter_numbers(doc.title,[part.heading for part in doc.segments],
                                    [getattr(part,'chapter',None) for part in doc.segments])
        # Headings are searchable context. A quote is always the original body alone.
        for p in doc.segments:
            if cancel and p.seq%128==0 and cancel():raise InterruptedError('已取消')
            cid=digest(f'{source}:{sha}:{p.seq}'.encode())[:24]
            chunks.append((cid,p,tokenize(p.body)))
        old=None
        output=None
        retired=[]
        try:
            with self.db(True) as db:
                scope(db,book,[source] if replace is not None else [])
                if cancel and cancel():raise InterruptedError('已取消')
                duplicate=self._duplicate(db,book,locator,sha,replace,doc,signature)
                if duplicate:
                    if redirected and duplicate.get('origin') and not duplicate.get('changed'):
                        self._alias(db,book,duplicate['id'],requested_url,doc.title,sha)
                    if (replace and duplicate['reason']=='identical' and
                            _repair_chapters(db,duplicate,doc,chapter_map,cancel)):
                        db.commit()
                        self.revision+=1
                        duplicate['chaptersRepaired']=True
                    return duplicate
                if public:
                    # A formerly syndicated URL now carries a different article.
                    db.execute('DELETE FROM page_aliases WHERE book=? AND origin=?',(book,locator))
                if replace:
                    old=db.execute('SELECT file FROM sources WHERE id=?',(replace,)).fetchone()[0]
                    retired=corpus.detach(db,replace)
                    prior=db.execute('SELECT s.id,s.title,k.body FROM page_keys k JOIN sources s ON s.id=k.source '
                                     'WHERE s.id=?',(source,)).fetchone()
                    if prior and not _page_matches(db,prior,signature):
                        db.execute('DELETE FROM page_aliases WHERE source=?',(source,))
                    db.execute('DELETE FROM page_keys WHERE source=?',(source,))
                file=source+'-'+sha+'.'+doc.kind
                destination=self.files/file
                with tempfile.NamedTemporaryFile(dir=self.files,delete=False,prefix='.write-') as tmp:
                    output=Path(tmp.name)
                    tmp.write(data)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                os.replace(output,destination)
                output=destination
                values=(book,doc.title,'browser' if via_browser else doc.kind,origin or leaf,sha,locator,file,epoch(),
                        sum(len(p.body) for p in doc.segments),count,len({p.section for p in doc.segments}))
                if replace:
                    db.execute('DELETE FROM chunks WHERE source=?',(source,))
                    db.execute('UPDATE sources SET book=?,title=?,kind=?,origin=?,sha=?,locator=?,file=?,added=?,'
                               'chars=?,segments=?,sections=? WHERE id=?',(*values,source))
                else:
                    db.execute('INSERT INTO sources VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(source,*values))
                if signature:
                    db.execute('INSERT INTO page_keys VALUES(?,?,?)',(source,sha,signature.key))
                    if redirected:self._alias(db,book,source,requested_url,doc.title,sha)
                title_terms=tokenize(doc.title)
                for cid,p,tokens in chunks:
                    if cancel and p.seq%128==0 and cancel():raise InterruptedError('已取消')
                    idx=db.execute('INSERT INTO chunks(cid,source,seq,section,heading,page,line,body,chapter) VALUES(?,?,?,?,?,?,?,?,?)',
                                   (cid,source,p.seq,p.section,p.heading,p.page,p.line,p.body,chapter_map[p.seq])).lastrowid
                    headings=tokenize(p.heading)
                    self._terms(db,idx,title_terms,headings,tokens)
                    pairs=terminology.definitions(p.body)
                    if pairs:terminology.save(db,[(a,b,cid) for a,b in pairs],chunk=idx)
        except BaseException:
            if output:output.unlink(missing_ok=True)
            raise
        self.revision+=1
        if old and old!=file:self._discard(old)
        corpus.retire(self,retired)
        result={'id':source,'title':doc.title,'segments':count,'duplicate':False}
        if chunks and chunks[0][1].seq==0:result.update(index_link(chunks[0][0]))
        if public:result['origin']=origin
        return result

    def read(self,cid=None,*,ref=None,book=None,sources=None,source=None,seq=0,before=1,after=1):
        if any(type(n)!=int or n<0 for n in (seq,before,after)) or before+after>32:
            raise ValueError('段落范围无效')
        cid=reference_id(cid) if cid not in ('',None) else None
        if ref is not None:
            token=reference_id(ref)
            if cid and cid!=token:raise ValueError('引用编号不一致')
            cid=token
        # Some clients linked to a whole source. Only its exact UUID can open
        # the current first paragraph. Never retarget a stale passage citation.
        whole_source=cid is not None and len(cid)==32
        if whole_source and seq:raise ValueError('整篇来源链接不能指定其他段落')
        with corpus.reading(self),self.db() as db:
            # A concurrent refresh cannot redirect an earlier cid to newer prose.
            db.execute('BEGIN')
            if cid:
                where='source=? AND seq=0' if whole_source else 'cid=?'
                row=db.execute('SELECT source,seq FROM chunks WHERE '+where,(cid,)).fetchone()
                if not row:row=corpus.resolve(db,cid)
                if not row:raise ValueError('引用已失效，来源可能已更新或移除')
                if source is not None and source!=row['source']:raise ValueError('来源不在选定范围内')
                source,seq=row['source'],row['seq']
            origin=db.execute('SELECT '+corpus_search.SOURCE_FIELDS+' FROM sources s '
                              'LEFT JOIN corpus_packs p ON s.id=p.source WHERE s.id=?',(identifier(source),)).fetchone()
            if not origin or book is not None and origin['book']!=book:
                raise ValueError('来源不在选定范围内')
            if sources is not None:
                allowed=scope(db,origin['book'],sources)
                if allowed and source not in allowed:raise ValueError('来源不在选定范围内')
            if not seq<origin['segments']:raise ValueError('段落已不存在')
            if origin['pack']:
                rows=[quote(r) for r in corpus.window(self,db,origin,max(0,seq-before),seq+after)]
            else:
                rows=[quote(r) for r in db.execute('SELECT '+COLUMNS+' FROM chunks c JOIN sources s ON s.id=c.source '
                        'WHERE c.source=? AND c.seq BETWEEN ? AND ? ORDER BY c.seq',(source,max(0,seq-before),seq+after))]
        if not any(x['seq']==seq for x in rows):raise ValueError('段落已不存在')
        result={'items':rows,'focus':seq}
        if whole_source:result.update(index_link(rows[0]['cid']))
        return result

    def source_directory(self,book,sources,bounds,offset,limit=80,cancel=None,*,wanted=None):
        """Only return entries whose opening link resolves inside the active scope."""
        if type(offset)!=int or offset<0 or type(limit)!=int or not 1<=limit<=500:
            raise ValueError('目录范围无效')
        with corpus.reading(self),self.db() as db:
            db.execute('BEGIN')
            selected=set(scope(db,book,sources))
            entries=[]
            total=0
            for item in db.execute('''SELECT s.id,s.title,s.kind,s.origin,p.pack,p.numbered
                    FROM sources s LEFT JOIN corpus_packs p ON p.source=s.id
                    WHERE s.book=? ORDER BY s.rowid''',(book,)):
                if cancel and cancel():raise InterruptedError('已取消')
                if selected and item['id'] not in selected:continue
                if item['pack']:
                    sections=corpus.outline(self,item,0,1,bounds)
                    if not sections:continue
                    first=sections[0]
                else:
                    first=db.execute('''SELECT cid,seq,chapter,section FROM chunks
                        WHERE source=? AND coalesce(chapter,section) BETWEEN ? AND ?
                        ORDER BY seq LIMIT 1''',(item['id'],*bounds)).fetchone()
                    if not first:continue
                if ((offset<=total<offset+limit) if wanted is None else
                        (item['id'] in wanted and len(entries)<limit)):
                    entry={k:item[k] for k in ('id','title','kind','origin')}
                    entry.update(index_link(first['cid'],'section-start'))
                    entry.update({k:first[k] for k in ('seq','chapter','section')})
                    entries.append(entry)
                total+=1
            return {'sources':entries,'total':total}

    def outline(self,book,source,offset=0,limit=200,*,bounds=None):
        if type(offset)!=int or offset<0 or type(limit)!=int or not 1<=limit<=500:raise ValueError('目录范围无效')
        with corpus.reading(self),self.db() as db:
            db.execute('BEGIN')
            scope(db,book,[source])
            pack=db.execute('SELECT pack,numbered FROM corpus_packs WHERE source=?',(source,)).fetchone()
            if pack:return corpus.outline(self,pack,offset,limit,bounds)
            cond=' AND coalesce(chapter,section) BETWEEN ? AND ?' if bounds else ''
            return [{**dict(r),**index_link(r['cid'],'section-start')} for r in db.execute(f'''
                     SELECT c.cid,c.section,c.chapter,c.heading,c.page,c.seq,first.segments FROM (
                        SELECT source,min(seq) AS seq,count(*) AS segments FROM chunks
                        WHERE source=?{cond} GROUP BY section ORDER BY seq LIMIT ? OFFSET ?
                     ) first JOIN chunks c USING(source,seq) ORDER BY c.seq''',(source,*(bounds or ()),limit,offset))]

    def sample(self,book,*,sources=None,start=None,end=None,section_start=None,section_end=None,limit=64,cancel=None,status=None):
        with corpus.reading(self),self.db() as db:
            db.execute('BEGIN')
            ids=scope(db,book,[] if sources is None else sources)
            with corpus.interruptible(db,cancel):
                return corpus_search.sample(self,db,book,ids,start=start,end=end,section_start=section_start,
                                            section_end=section_end,limit=limit,cancel=cancel,status=status)

    def search(self,book,query,*,sources=None,section_start=None,section_end=None,**options):
        with corpus.reading(self),self.db() as db:
            db.execute('BEGIN')
            ids=scope(db,book,[] if sources is None else sources)
            if section_start is not None or section_end is not None or corpus_search.present(db,book,ids):
                with corpus.interruptible(db,options.get('cancel')):
                    return corpus_search.search(self,db,book,ids,query,section_start=section_start,
                                                section_end=section_end,**options)
            return retrieve(self,db,book,ids,query,columns=COLUMNS,quote=quote,**options)
