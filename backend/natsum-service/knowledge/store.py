"""A single per-machine source store. No account, browser or model credentials."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time
from uuid import uuid4

from .documents import clean, parse
from .chapter import label_id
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
CREATE TABLE IF NOT EXISTS bindings(
 workspace TEXT NOT NULL, session TEXT NOT NULL,
 book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE, sources TEXT NOT NULL,
 PRIMARY KEY(workspace,session));
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
 started INTEGER NOT NULL, state TEXT NOT NULL, done INTEGER NOT NULL,
 total INTEGER NOT NULL, detail TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS uploads(
 id TEXT PRIMARY KEY, book TEXT NOT NULL REFERENCES books(id) ON DELETE CASCADE,
 name TEXT NOT NULL, started INTEGER NOT NULL, expected INTEGER NOT NULL);
"""
COLUMNS = 'c.idx,c.cid,c.seq,c.section,c.heading,c.page,c.line,c.body,c.chapter,s.rowid AS ordinal,s.id AS source,s.title,s.origin,s.kind,s.book'
IDENTIFIER = re.compile(r'[0-9a-f]{24,32}')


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


def quote(row):
    item=dict(row)
    item.pop('idx',None)
    item.pop('ordinal',None)
    item['location']=' · '.join(x for x in (
        item['heading'],f"第 {item['page']} 页" if item['page'] else '',
        f"第 {item['seq']+1} 段") if x)
    item['ref']='#natsum-source-'+item['cid']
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


def chapter_numbers(title,headings):
    # Chapters and navigation sections differ. Keep volume headings, subheads
    # and front matter readable without shifting the requested chapter range.
    labels={h:label_id(h) for h in set(headings)}
    named=label_id(title)
    numbered=any(n and n[0] for n in labels.values())
    current=named[1] if named and named[0] else (0 if numbered else None)
    result=[]
    for heading in headings:
        n=labels[heading]
        if n and n[0]:current=n[1]
        result.append(current)
    return result


class Store:
    def __init__(self,root,encoder):
        self.root=private_directory(Path(root)/'knowledge')
        self.files=private_directory(self.root/'sources')
        self.staging=private_directory(self.root/'incoming')
        self.path=self.root/'index.sqlite3'
        self.encoder=encoder
        self.revision=0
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
            db.executescript(SCHEMA)
            db.execute('BEGIN IMMEDIATE')
            if 'chapter' not in {r['name'] for r in db.execute('PRAGMA table_info(chunks)')}:
                db.execute('ALTER TABLE chunks ADD COLUMN chapter INTEGER')
                for source,label in db.execute('SELECT id,title FROM sources'):
                    headings=[r[0] for r in db.execute('SELECT heading FROM chunks WHERE source=? ORDER BY seq',(source,))]
                    db.executemany('UPDATE chunks SET chapter=? WHERE source=? AND seq=?',
                                   ((n,source,i) for i,n in enumerate(chapter_numbers(label,headings))))
            self._open_lexical(db)
            db.execute('PRAGMA user_version=2')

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
        method=('fts5' if self.fts else 'terms')+':unihan-17'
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

    def create(self,name):
        book=uuid4().hex
        with self.db(True) as db:
            try:db.execute('INSERT INTO books VALUES(?,?,?)',(book,title(name),epoch()))
            except sqlite3.IntegrityError as exc:raise ValueError('已有同名知识库') from exc
        return {'id':book,'name':title(name)}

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
            books=[dict(r) for r in db.execute('''SELECT b.id,b.name,b.created,COUNT(s.id) AS sources,
                         coalesce(SUM(s.chars),0) AS chars,coalesce(SUM(s.segments),0) AS segments
                         FROM books b LEFT JOIN sources s ON b.id=s.book GROUP BY b.id ORDER BY b.created,b.id''')]
            sources=[]
            if book:
                scope(db,book,[])
                sources=[dict(r) for r in db.execute('''SELECT id,title,kind,origin,added,chars,segments,sections,
                         (SELECT COUNT(*) FROM chunks c JOIN vectors v ON c.idx=v.idx
                          WHERE c.source=s.id AND v.encoder=?) AS indexed
                         FROM sources s WHERE book=? ORDER BY rowid''',(encoder,book))]
        return {'books':books,'sources':sources,'encoder':encoder}

    @staticmethod
    def _binding(workspace,sid):
        if not isinstance(sid,str) or not sid or len(sid)>260:
            raise ValueError('会话编号无效')
        return digest(os.fsencode(os.path.normcase(os.path.realpath(workspace)))),sid

    def selection(self,workspace,sid):
        with self.db() as db:
            row=db.execute('SELECT book,sources,name FROM bindings JOIN books ON books.id=bindings.book '
                           'WHERE workspace=? AND session=?',self._binding(workspace,sid)).fetchone()
            if not row:return None
            return {'book':row['book'],'sources':json.loads(row['sources']),'name':row['name']}

    def bind(self,workspace,sid,book=None,sources=None):
        key=self._binding(workspace,sid)
        with self.db(True) as db:
            if book:
                ids=scope(db,book,[] if sources is None else sources)
                db.execute('INSERT OR REPLACE INTO bindings VALUES(?,?,?,?)',(*key,book,json.dumps(ids)))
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
        return {'removed':len(files)}

    def ingest(self,book,data,name,*,origin='',kind=None,label='',replace=None,cancel=None,document=None,via_browser=False):
        if not isinstance(name,str) or not name.strip():raise ValueError('来源名无效')
        leaf=Path(name.replace('\\','/')).name[:255]
        sha=digest(data)
        locator=origin if origin.startswith(('http://','https://')) else 'file:'+sha
        with self.db() as db:
            scope(db,book,[replace] if replace is not None else [])
            item=db.execute('SELECT id,title,segments FROM sources WHERE book=? AND sha=?',(book,sha)).fetchone()
            if item:
                if replace is not None and item['id']!=replace:raise ValueError('库中已有相同内容')
                return {**dict(item),'duplicate':True}
        doc=document or parse(data,leaf,kind=kind,title=label,url=origin)
        if cancel and cancel():raise InterruptedError('已取消')
        source=replace or uuid4().hex
        count=len(doc.segments)
        chunks=[]
        chapter_map=chapter_numbers(doc.title,[part.heading for part in doc.segments])
        # Headings are searchable context. A quote is always the original body alone.
        for p in doc.segments:
            if cancel and p.seq%128==0 and cancel():raise InterruptedError('已取消')
            cid=digest(f'{source}:{sha}:{p.seq}'.encode())[:24]
            chunks.append((cid,p,tokenize(p.body)))
        old=None
        output=None
        try:
            with self.db(True) as db:
                scope(db,book,[source] if replace is not None else [])
                duplicate=db.execute('SELECT id,title,segments FROM sources WHERE book=? AND sha=?',(book,sha)).fetchone()
                if duplicate:return {**dict(duplicate),'duplicate':True}
                current=db.execute('SELECT id,file FROM sources WHERE book=? AND locator=?',(book,locator)).fetchone()
                if current and current['id']!=replace:
                    return {**dict(db.execute('SELECT id,title,segments FROM sources WHERE id=?',(current['id'],)).fetchone()),
                            'duplicate':True,'changed':True}
                if replace:
                    old=db.execute('SELECT file FROM sources WHERE id=?',(replace,)).fetchone()[0]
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
                title_terms=tokenize(doc.title)
                for cid,p,tokens in chunks:
                    if cancel and p.seq%128==0 and cancel():raise InterruptedError('已取消')
                    idx=db.execute('INSERT INTO chunks(cid,source,seq,section,heading,page,line,body,chapter) VALUES(?,?,?,?,?,?,?,?,?)',
                                   (cid,source,p.seq,p.section,p.heading,p.page,p.line,p.body,chapter_map[p.seq])).lastrowid
                    headings=tokenize(p.heading)
                    self._terms(db,idx,title_terms,headings,tokens)
        except BaseException:
            if output:output.unlink(missing_ok=True)
            raise
        self.revision+=1
        if old and old!=file:self._discard(old)
        return {'id':source,'title':doc.title,'segments':count,'duplicate':False}

    def read(self,cid=None,*,book=None,sources=None,source=None,seq=0,before=1,after=1):
        if any(type(n)!=int or n<0 for n in (seq,before,after)) or before+after>32:
            raise ValueError('段落范围无效')
        with self.db() as db:
            if cid:
                row=db.execute('SELECT source,seq FROM chunks WHERE cid=?',(identifier(cid),)).fetchone()
                if not row:raise ValueError('引用已失效，来源可能已更新或移除')
                source,seq=row
            origin=db.execute('SELECT book FROM sources WHERE id=?',(identifier(source),)).fetchone()
            if not origin or book and origin['book']!=book or sources and source not in sources:
                raise ValueError('来源不在选定范围内')
            rows=[quote(r) for r in db.execute('SELECT '+COLUMNS+' FROM chunks c JOIN sources s ON s.id=c.source '
                    'WHERE c.source=? AND c.seq BETWEEN ? AND ? ORDER BY c.seq',(source,max(0,seq-before),seq+after))]
        if not any(x['seq']==seq for x in rows):raise ValueError('段落已不存在')
        return {'items':rows,'focus':seq}

    def outline(self,book,source,offset=0,limit=200):
        if type(offset)!=int or offset<0 or type(limit)!=int or not 1<=limit<=500:raise ValueError('目录范围无效')
        with self.db() as db:
            scope(db,book,[source])
            return [dict(r) for r in db.execute('''SELECT c.cid,section,chapter,heading,page,min(seq) AS seq,count(*) AS segments
                     FROM chunks c WHERE source=? GROUP BY section ORDER BY seq LIMIT ? OFFSET ?''',
                     (source,limit,offset))]

    def search(self,book,query,*,sources=None,**options):
        with self.db() as db:
            ids=scope(db,book,[] if sources is None else sources)
            return retrieve(self,db,book,ids,query,columns=COLUMNS,quote=quote,**options)
