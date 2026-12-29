"""One host-owned library across workspaces, with cancellable intake and lazy indexing."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from dataclasses import dataclass,field,replace
from itertools import chain
import json
import os
from pathlib import Path
from queue import Queue,Empty
import re
import shutil
import sqlite3
import stat
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

import host_fs as fs
from .corpus import DISK_RESERVE,MAX_SOURCE_BYTES,should_stream
from .documents import MAX_BYTES,SUPPORTED
from .store import Store,epoch,identifier,scope,title,private_directory
from host_platform import lock_exclusive
from .neural import embed_pending
from .plugin import Engines,E5
from . import web,collection_scope,study
from .tor import Onion


@contextmanager
def _manifest(workspace,names,cancel):
    """External sort for folders. SQLite owns and removes the temporary file."""
    if not isinstance(names,list) or len(names)>256:raise ValueError('每批最多选择 256 个路径')
    if not names:
        yield None
        return
    db=sqlite3.connect('')
    try:
        db.execute('CREATE TABLE files(path TEXT PRIMARY KEY) WITHOUT ROWID')
        db.execute('CREATE TABLE seen(id TEXT PRIMARY KEY) WITHOUT ROWID')
        _scan(workspace,names,cancel,db)
        yield db
    finally:
        db.close()


def file_paths(workspace,names):
    with _manifest(workspace,names,lambda:False) as db:
        return [row[0] for row in db.execute('SELECT path FROM files ORDER BY path')] if db else []


def _scan(workspace,names,cancel,db):
    """Only explicit selections. Never follow a link or ingest private profiles."""
    def add(parts):
        db.execute('INSERT OR IGNORE INTO files VALUES(?)',('/'.join(parts),))

    def visit(parts,depth):
        if cancel():raise InterruptedError()
        if (not parts or depth>12 or
                any(p.startswith('.') or p.casefold() in ('node_modules','appdata','library','__pycache__') for p in parts)):
            raise ValueError('请选择工作区内的文档或较小的资料目录')
        try:
            directory=workspace._open(parts,True)
        except (NotADirectoryError,OSError):
            if Path(parts[-1]).suffix.lower().lstrip('.') in SUPPORTED:
                add(parts)
            return
        try:
            with fs.scandir(directory) as entries:
                for item in entries:
                    if cancel():raise InterruptedError()
                    if item.name.startswith('.') or item.name.lower() in ('node_modules','__pycache__','library','appdata'):
                        continue
                    if fs.is_link(item):continue
                    if item.is_dir(follow_symlinks=False):
                        visit([*parts,item.name],depth+1)
                    elif item.is_file(follow_symlinks=False) and Path(item.name).suffix.lower().lstrip('.') in SUPPORTED:
                        add([*parts,item.name])
        finally:fs.close(directory)
    for name in names:
        if not isinstance(name,str) or len(name)>4096:raise ValueError('文件路径无效')
        try:
            parts=workspace._components(name)
            visit(parts,0)
        except (InterruptedError,ValueError):raise
        except Exception as exc:
            raise ValueError('无法读取所选工作区路径') from exc


def check_size(name,size):
    if type(size)!=int or size<=0:raise ValueError('文件为空或长度无效')
    if should_stream(name,size):
        if size>MAX_SOURCE_BYTES:raise ValueError('单份语料超过 1 TiB，请分卷导入')
    elif size>MAX_BYTES:
        raise ValueError('此格式超过 64 MiB，请分卷或使用纯文本')


@contextmanager
def local_file(workspace,name,staged=None):
    """Open once under the workspace handle or the host's own staging token."""
    try:
        if staged is None:
            file=os.fdopen(workspace._open(workspace._components(name),False),'rb')
        else:
            if staged.is_symlink():raise ValueError('上传文件无效')
            file=staged.open('rb')
    except Exception as exc:
        raise ValueError('所选文档不可读取或不是普通文件') from exc
    with file:
        info=fs.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
            raise ValueError('请选择非链接的普通文件')
        check_size(name,info.st_size)
        yield file,info.st_size


def file_bytes(workspace,name):
    with local_file(workspace,name) as (file,size):
        if size>MAX_BYTES:raise ValueError('此文档须流式导入')
        return file.read(MAX_BYTES+1)


@dataclass
class Job:
    book:str
    params:dict
    workspace:object=None
    id:str=field(default_factory=lambda:uuid4().hex)
    started:int=field(default_factory=epoch)
    state:str='waiting'
    total:int=0
    done:int=0
    detail:dict=field(default_factory=lambda:{'items':[],'errors':[],'duplicates':[],'saved':0})
    reviewed:dict=field(default_factory=dict,repr=False)
    cancel:threading.Event=field(default_factory=threading.Event)
    finished:threading.Event=field(default_factory=threading.Event)
    entries:list=field(default_factory=list,repr=False)

    def record(self,item=None,duplicate=None,error=None):
        # For folders keep a bounded summary on the shelf. Write the full
        # history in independent rows, together with each progress checkpoint.
        entry={}
        for key,value,limit in (('items',item,40),('duplicates',duplicate,24),('errors',error,10)):
            if value is None:continue
            if not self.detail.get('paged') or len(self.detail[key])<limit:
                self.detail[key].append(value)
            entry[key]=value
        if self.detail.get('paged'):
            self.entries.append((self.id,self.done,json.dumps(entry,ensure_ascii=False)))
        self.done+=1


def public_job(row):
    return {**dict(row),'detail':json.loads(row['detail'])}


def _receipt_page(db,info,offset,buffered=()):
    """One cursor for all receipt kinds, including pre-pagination jobs."""
    detail=info['detail']
    limits={'items':40,'duplicates':24,'errors':10}
    if not detail.get('paged'):
        size=max(len(detail.get(key,())) for key in limits)
        step=min([40]+[n for key,n in limits.items() if len(detail.get(key,()))>offset+n])
        for key in limits:
            if key in detail:detail[key]=detail[key][offset:offset+step]
        if offset+step<size:info['nextOffset']=offset+step
        return info
    page={key:[] for key in limits}
    if offset==0 and detail.get('failure'):page['errors'].append(detail['failure'])
    rows=db.execute('SELECT n,entry FROM job_entries WHERE job=? AND n>=? ORDER BY n LIMIT 40',
                    (info['id'],offset))
    start=offset
    for n,raw in chain(rows,((n,data) for _,n,data in buffered)):
        if n<offset:continue
        if n!=offset:break
        for key,value in json.loads(raw).items():
            page[key].append(value)
        offset=n+1
        if offset-start>=40 or any(len(page[k])>=cap for k,cap in limits.items()):break
    detail.update(page)
    if start<offset<info['done']:info['nextOffset']=offset
    return info


def _selected_pages(params,reviewed):
    """Pin bytes inspected by this turn, never accept page contents from tool arguments."""
    urls=params.get('urls')
    if not reviewed or not urls or params.get('onion') or params.get('replace'):
        return {}
    if not isinstance(urls,list) or len(urls)>64:
        raise ValueError('一次最多导入 64 个链接')
    sites,_=web.sites_for('',params.get('sites'))
    excluded=params.get('excludedSites') or ()
    selected={}
    for url in urls:
        link=web.canonical(url,sites)
        if excluded and web.permitted(urlsplit(link).hostname,excluded):
            raise ValueError('所选网址在排除范围内')
        page=reviewed.get(link)
        if (isinstance(page,web.Page) and page.url==link and isinstance(page.data,bytes)
                and 0<len(page.data)<=MAX_BYTES):
            # The data are immutable. Freeze the URL, MIME and other metadata too.
            selected[link]=replace(page)
    return selected


class Library:
    def __init__(self,root):
        # Workspace subprocesses, CLI and desktop may overlap during an upgrade.
        # Never reap an upload or reset an import owned by another host.
        folder=private_directory(Path(root)/'knowledge')
        name=folder/'library.lock'
        if name.is_symlink() or (name.exists() and not name.is_file()):
            raise ValueError('知识库锁路径无效')
        self.lease=name.open('ab')
        try:
            lock_exclusive(self.lease,blocking=False)
            self._start(root)
        except BaseException as error:
            self.lease.close()
            if isinstance(error,BlockingIOError):
                raise ValueError('本机知识库已在另一 Natsum 窗口运行') from error
            raise

    def _start(self,root):
        self.wake=threading.Event()
        self.closing=threading.Event()
        self.pending=Queue(maxsize=128)
        self.jobs={}
        self.unflushed={}
        self.lock=threading.RLock()
        self.encoder=Engines(root,self.wake.set)
        self.store=Store(root,self.encoder)
        self.onion=Onion(root)
        self.index_status='idle'
        self.interactive=threading.Semaphore(3)
        self.waiting=0
        with self.store.db(True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS job_entries('
                       'job TEXT REFERENCES jobs(id) ON DELETE CASCADE,n INTEGER,entry TEXT NOT NULL,'
                       'PRIMARY KEY(job,n)) WITHOUT ROWID')
            db.execute('CREATE TABLE IF NOT EXISTS job_completion('
                       'job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,finished INTEGER NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS jobs_by_book ON jobs(book,started DESC)')
            # A second process cannot own the launch lease. Surface an unfinished
            # import instead of automatically reissuing web requests on startup.
            db.execute("UPDATE jobs SET state='interrupted' WHERE state IN ('waiting','running')")
            # endUpload removes the upload row before handing ownership to
            # the import job, so also reclaim private staging files left in flight.
            for path in self.store.staging.iterdir():
                if re.fullmatch('[0-9a-f]{32}',path.name) and path.is_file():
                    path.unlink(missing_ok=True)
            db.execute('DELETE FROM uploads')
            keep={r[0] for r in db.execute('SELECT file FROM sources')}
            for path in self.store.files.iterdir():
                if path.name not in keep:
                    self.store._discard(path.name)
                    if re.fullmatch(r'\.write-[\w-]{8}',path.name):path.unlink(missing_ok=True)
        self.threads=[]
        for name,fn in (('import',self._process),('index',self._index)):
            thread=threading.Thread(target=fn,daemon=True,name='Natsum-knowledge-'+name)
            self.threads.append(thread)
            thread.start()
        self.wake.set()

    def close(self):
        self.closing.set()
        self.wake.set()
        with self.lock:
            for job in self.jobs.values():job.cancel.set()
        self.onion.stop()
        self.encoder.close()
        for thread in self.threads:thread.join(timeout=1)
        if any(thread.is_alive() for thread in self.threads):
            threading.Thread(target=self._release,daemon=True,name='Natsum-knowledge-close').start()
        else:self._release()

    def _release(self):
        for thread in self.threads:thread.join()
        with self.lock:self._flush()
        self.lease.close()

    def _index(self):
        failures=0
        while not self.closing.is_set():
            # An interrupted encoder leaves the last committed batch intact.
            # Recover promptly after a transient failure, then yield resources.
            self.wake.wait((60,3,12,30,60)[min(failures,4)])
            self.wake.clear()
            if self.closing.is_set():return
            try:
                self.encoder.worker.idle()
                self.onion.idle()
                while not self.closing.is_set() and self.encoder.name:
                    if self.waiting:
                        self.closing.wait(.25)
                        continue
                    self.index_status='indexing'
                    if not embed_pending(self.store,batch=5,cancel=self.closing.is_set):break
                    failures=0
                    self.closing.wait(.12)
                failures=0
                self.index_status='idle'
            except Exception:
                failures+=1
                self.index_status='deferred'

    def search(self,*args,**kwargs):
        with self.lock:self.waiting+=1
        try:
            with self.interactive:return study.search(self.store,*args,**kwargs)
        finally:
            with self.lock:self.waiting-=1

    def _save(self,job):
        with self.store.db(True) as db:
            db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET '
                       'state=excluded.state,done=excluded.done,total=excluded.total,detail=excluded.detail',
                       (job.id,job.book,job.started,job.state,job.done,job.total,json.dumps(job.detail,ensure_ascii=False)))
            if job.entries:db.executemany('INSERT OR IGNORE INTO job_entries VALUES(?,?,?)',job.entries)
            if job.state in ('completed','cancelled'):
                # A backlog of waiting jobs must not prune a just-finished one.
                # Allow outstanding polling clients two minutes, even in bursts.
                now=epoch()
                db.execute('INSERT OR REPLACE INTO job_completion VALUES(?,?)',(job.id,now))
                db.execute("""DELETE FROM jobs WHERE id IN (
                    SELECT j.id FROM jobs j LEFT JOIN job_completion c ON c.job=j.id
                    WHERE j.book=? AND j.state IN ('completed','cancelled')
                    ORDER BY coalesce(c.finished,j.started) DESC,j.rowid DESC LIMIT -1 OFFSET 40)
                    AND NOT EXISTS (SELECT 1 FROM job_completion c WHERE c.job=jobs.id AND c.finished>=?)""",
                           (job.book,now-120000))
        job.entries.clear()

    def _flush(self,book=None,ident=None):
        """Called with the queue lock. Never repeat the actual import."""
        for key,job in list(self.unflushed.items()):
            if (ident and ident!=key) or (book and book!=job.book):continue
            try:self._save(job)
            except (sqlite3.Error,OSError):break
            del self.unflushed[key]

    def _finish(self,job):
        job.reviewed.clear()
        if job.params.get('upload'):
            # On Windows an antivirus scanner can briefly hold the file.
            # Leftovers are reclaimed by the next owner of the launch lease.
            try:(self.store.staging/identifier(job.params['upload'])).unlink(missing_ok=True)
            except OSError:pass
        for delay in (0,.04,.16):
            if delay:time.sleep(delay)
            try:
                self._save(job)
                return
            except (sqlite3.Error,OSError):pass
        with self.lock:
            # Even a persistent write failure must not leave clients polling
            # a stale 'running' state when their sources are already on disk.
            self.unflushed[job.id]=replace(job,params={},workspace=None)

    def submit(self,book,params,workspace=None,*,reviewed=None):
        if isinstance(params.get('urls'),list):
            params={**params,'urls':list(params['urls'])}
        job=Job(book,params,workspace,reviewed=_selected_pages(params,reviewed))
        with self.lock:
            if self.closing.is_set():raise ValueError('正在关闭知识库')
            with self.store.db() as db:scope(db,book,[])
            if self.pending.full():raise ValueError('导入队列已满')
            self._save(job)
            self.jobs[job.id]=job
            self.pending.put_nowait(job)
        return job

    def job(self,ident,*,book=None,offset=0):
        if type(offset)!=int or not 0<=offset<2**63:raise ValueError('偏移量无效')
        ident=identifier(ident)
        with self.lock:
            self._flush(book,ident)
            pending=self.unflushed.get(ident)
            buffered=tuple(pending.entries) if pending else ()
        with self.store.db() as db:
            db.execute('BEGIN')
            row=db.execute('SELECT * FROM jobs WHERE id=?',(ident,)).fetchone()
            if not row or book and row['book']!=book:raise ValueError('导入任务不存在')
            info=public_job(row)
            if pending:
                info.update(state=pending.state,done=pending.done,total=pending.total,
                            detail={**pending.detail,'pendingSave':True})
                return _receipt_page(db,info,offset,buffered)
            return _receipt_page(db,info,offset)

    def cancel(self,ident):
        with self.lock:
            job=self.jobs.get(identifier(ident))
            if job:job.cancel.set()
        return self.job(ident)

    def _process(self):
        while not self.closing.is_set() or not self.pending.empty():
            try:job=self.pending.get(timeout=.4)
            except Empty:continue
            try:
                if job.cancel.is_set():raise InterruptedError()
                job.state='running'
                self._save(job)
                self._collect(job)
                job.state='partial' if job.detail['errors'] else 'completed'
                if not job.detail['items']:
                    job.state='failed'
                    if not job.detail['errors']:job.detail['errors'].append('未找到可导入的正文')
            except InterruptedError:job.state='cancelled'
            except Exception as exc:
                job.state='failed'
                job.detail['failure']=str(exc)[:180] if isinstance(exc,ValueError) else '导入失败，请检查来源'
                job.detail['errors'].insert(0,job.detail['failure'])
            finally:
                try:self._finish(job)
                finally:
                    with self.lock:self.jobs.pop(job.id,None)
                    job.finished.set()
                    self.pending.task_done()
                    self.wake.set()

    def _import_file(self,job,name,staged,options):
        with local_file(job.workspace,name,staged) as (stream,size):
            if not should_stream(name,size):
                data=stream.read(MAX_BYTES+1)
                if len(data)!=size:raise ValueError('文件在读取时已变化')
                return self.store.ingest(job.book,data,name,**options)
            receipt=None
            if staged is not None:
                receipt=(staged.name,fs.fstat(stream.fileno()))
                # Windows cannot rename a file held open by the current reader.
                stream.close()
            last=0.0
            def progress(done,total,phase='indexing'):
                nonlocal last
                now=time.monotonic()
                if (now-last<.5 and done!=total and
                        job.detail.get('progress',{}).get('phase')==phase):return
                last=now
                job.detail['progress']={'bytes':done,'totalBytes':total,'phase':phase}
                self._save(job)
            def checking(done,total):progress(done,total,'checking')
            checking(0,size)
            try:
                return self.store.ingest_stream(job.book,None if receipt else stream,name,size=size,
                                                progress=progress,checking=checking,upload=receipt,**options)
            finally:
                job.detail.pop('progress',None)

    def _collect(self,job):
        opts=job.params
        urls=opts.get('urls',[])
        if not isinstance(urls,list) or len(urls)>64:raise ValueError('一次最多导入 64 个链接')
        requested=opts.get('paths',[])
        if requested and not job.workspace:raise ValueError('文件须通过本机工作区选择')
        with _manifest(job.workspace,requested,job.cancel.is_set) as files:
            self._ingest(job,files,urls)

    def _ingest(self,job,files,urls):
        opts=job.params
        book=job.book
        paths=files.execute('SELECT count(*) FROM files').fetchone()[0] if files else 0
        cancel=job.cancel.is_set
        crawl=web.Crawl(cancel,excluded=opts.get('excludedSites',()))
        sites,_=web.sites_for('',opts.get('sites'))
        if opts.get('onion'):
            if opts.get('query') or opts.get('sites') or paths or not urls or opts.get('fromChapter') or opts.get('toChapter'):
                raise ValueError('请单独选择 .onion 网页')
            links={self.onion.validate(url):'' for url in urls}
        else:links={web.canonical(url,sites):'' for url in urls}
        first,last=opts.get('fromChapter'),opts.get('toChapter')
        if first is not None or last is not None:
            if len(links)!=1 or paths or opts.get('query'):raise ValueError('请选择一个目录链接和起止章节')
            directory=next(iter(links))
            page=job.reviewed.pop(directory,None) or web.fetch(directory,sites=sites,check=crawl.check,cancel=cancel)
            doc=web.page_document(page)
            links=dict(web.chapters(doc,page.url,first,last))
        items=[('web',url,label) for url,label in links.items()]
        if opts.get('query'):
            report,sources=web.research(opts['query'],questions=opts.get('questions'),limit=opts.get('limit',4),
                    sites=sites,encoder=self.encoder,cancel=cancel,crawl=crawl)
            items.extend(('opened',page.url,(page,doc)) for page,doc in sources if page.url not in links)
            job.detail['candidates']=report['candidates']
            job.detail['directories']=report['directories']
            if not sources and not links:
                raise ValueError('未找到可核实的正文，请选择原文或指定章节目录')
        if opts.get('upload'):items.append(('upload',opts['name'],opts['upload']))
        if opts.get('replace') and paths+len(items)!=1:raise ValueError('请选择一个要替换的来源')
        job.total=paths+len(items)
        if job.total>512:job.detail['paged']=True
        self._save(job)
        checkpoint=time.monotonic()
        received=0
        seen=set()
        paths_iter=(('path',path,None) for path, in files.execute('SELECT path FROM files ORDER BY path')) if paths else ()
        for kind,name,value in chain(paths_iter,items):
            if cancel():raise InterruptedError()
            try:
                options={'cancel':cancel,'replace':opts.get('replace')}
                if kind in ('path','upload'):
                    staged=self.store.staging/identifier(value) if kind=='upload' else None
                    item=self._import_file(job,name,staged,options)
                else:
                    if kind=='web':
                        if opts.get('onion'):
                            page=self.onion.read(name,cancel=cancel)
                        else:
                            page=job.reviewed.pop(name,None) or web.fetch(name,sites=sites,check=crawl.check,cancel=cancel)
                        doc=web.page_document(page,value)
                        if web.is_index(doc):raise ValueError('这是目录或摘要，需选择章节范围或原文')
                    else:page,doc=value
                    if opts.get('excludeReferences') and collection_scope.encyclopedia(page.url):
                        raise ValueError('百科仅用于查找原始出处，未收录')
                    options.update(document=doc,origin=page.url,requested_url=name)
                    received+=len(page.data)
                    if received>512*1024**2:raise ValueError('此批网页超过 512 MiB，请分批导入')
                    item=self.store.ingest(book,page.data,name,**options)
                    if name!=page.url:item['requestedUrl']=name
                skipped=None
                if item['duplicate']:
                    skipped={'id':item['id'],'reason':item.get('reason','identical')}
                    if not item.get('changed'):
                        skipped.update({k:item[k] for k in ('cid','ref','refKind') if k in item})
                    if kind in ('web','opened'):
                        skipped.update(origin=page.url,title=doc.title)
                        if name!=page.url:skipped['requestedUrl']=name
                else:
                    job.detail['saved']+=1
                if files:
                    first=files.execute('INSERT OR IGNORE INTO seen VALUES(?)',(item['id'],)).rowcount
                else:
                    first=item['id'] not in seen
                    seen.add(item['id'])
                job.record(item if first else None,skipped)
                self.wake.set()
            except InterruptedError:raise
            except Exception as exc:
                reason=str(exc)[:160] if isinstance(exc,ValueError) else '读取失败'
                job.record(error=name[:120]+' · '+reason)
            if not paths or job.total<=32 or job.done%32==0 or time.monotonic()-checkpoint>=.5:
                self._save(job)
                checkpoint=time.monotonic()
            if received>512*1024**2:break

    def _upload(self,op,params):
        with self.lock,self.store.db(True) as db:
            if op=='beginUpload':
                book=params.get('book')
                scope(db,book,[])
                name=title(params.get('name'))
                size=params.get('size')
                check_size(name,size)
                if size+DISK_RESERVE>shutil.disk_usage(self.store.staging).free:
                    raise ValueError('暂存空间不足')
                if Path(name).suffix.lower().lstrip('.') not in SUPPORTED:raise ValueError('文件格式不受支持')
                if db.execute('SELECT count(*) FROM uploads').fetchone()[0]>=64:raise ValueError('等待上传的文件过多')
                token=uuid4().hex
                db.execute('INSERT INTO uploads VALUES(?,?,?,?,?)',(token,book,name,epoch(),size))
                (self.store.staging/token).touch(mode=0o600,exist_ok=False)
                return {'upload':token}
            token=identifier(params.get('upload'))
            row=db.execute('SELECT * FROM uploads WHERE id=?',(token,)).fetchone()
            if not row:raise ValueError('导入任务已失效')
            path=self.store.staging/token
            if op=='appendUpload':
                data=params.get('data')
                if not isinstance(data,str):raise ValueError('数据块无效')
                raw=base64.b64decode(data,validate=True)
                offset=params.get('offset')
                with path.open('ab') as out:
                    if (type(offset)!=int or offset!=out.tell() or not raw or
                            len(raw)>1024**2 or offset+len(raw)>row['expected']):
                        raise ValueError('上传顺序或长度无效')
                    if (offset//(32*1024**2)!=(offset+len(raw))//(32*1024**2)
                            and shutil.disk_usage(self.store.staging).free<len(raw)+DISK_RESERVE):
                        raise ValueError('暂存空间不足')
                    out.write(raw)
                return {'offset':offset+len(raw)}
            if op=='abortUpload':
                db.execute('DELETE FROM uploads WHERE id=?',(token,))
                path.unlink(missing_ok=True)
                return {'cancelled':True}
            if path.stat().st_size!=row['expected']:raise ValueError('文件尚未上传完整')
            if self.pending.full():
                # Keep both the upload and its token until a slot opens or the
                # client cancels. Never block the intake worker under this lock.
                if params.get('waitForSlot') is True:return {'waiting':True}
                raise ValueError('导入队列已满')
            db.execute('DELETE FROM uploads WHERE id=?',(token,))
            db.commit()
            try:job=self.submit(row['book'],{'upload':token,'name':row['name'],'replace':params.get('replace')})
            except BaseException:
                path.unlink(missing_ok=True)
                raise
            return {'job':job.id}

    def call(self,workspace,params):
        if self.closing.is_set():raise ValueError('正在关闭知识库')
        op=params.get('op')
        book=params.get('book')
        sid=params.get('sessionId')
        source=params.get('source')
        if op in ('beginUpload','appendUpload','endUpload','abortUpload'):
            return self._upload(op,params)
        if op in ('browser','setBrowser'):
            from .browser import consent
            if op=='setBrowser' and type(params.get('enabled'))!=bool:raise ValueError('浏览器设置无效')
            return {'enabled':consent(self.store.root.parent,params.get('enabled') if op=='setBrowser' else None)}
        if op=='tor':return self.onion.status()
        if op=='installTor':return self.onion.install()
        if op=='stopTor':return self.onion.stop()
        if op=='startTor':return self.onion.start()
        if op=='removeTor':return self.onion.remove()
        if op=='onionSearch':return self.onion.research(query=params.get('query'),url=params.get('url'))
        if op=='engines':return self.encoder.status()
        if op=='setEngine':return self.encoder.select(params.get('engine'))
        if op=='installEngine':return self.encoder.start()
        if op=='stopInstall':
            self.encoder.cancel.set()
            return self.encoder.status()
        if op=='removeEngine':
            result=self.encoder.remove()
            with self.store.db(True) as db:db.execute('DELETE FROM vectors WHERE encoder=?',(E5,))
            from .corpus_semantic import clear
            clear(self.store,E5)
            return result
        if op=='create':return self.store.create(params.get('name'))
        if op=='rename':return self.store.rename(book,params.get('name'))
        if op=='list':
            current=self.store.selection(workspace.root,sid) if sid else None
            key=book or (current or {}).get('book')
            result=self.store.list(key)
            if not key and result['books']:
                key=result['books'][0]['id']
                result=self.store.list(key)
            jobs=[]
            if key:
                with self.lock:
                    self._flush(key)
                    pending=self.unflushed.copy()
                with self.store.db() as db:
                    jobs=[public_job(r) for r in db.execute("""SELECT * FROM jobs WHERE book=?
                         ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'waiting' THEN 1 ELSE 2 END,
                         started DESC,rowid DESC LIMIT 20""",(key,))]
                for entry in jobs:
                    if job:=pending.get(entry['id']):
                        entry.update(state=job.state,done=job.done,total=job.total,
                                     detail={**job.detail,'pendingSave':True})
            return {**result,'book':key,'selection':current,'jobs':jobs,'indexStatus':self.index_status}
        if op=='selection':return self.store.selection(workspace.root,sid)
        if op=='bind':
            return self.store.bind(workspace.root,sid,book,params.get('sources'),
                                   start=params.get('start'),end=params.get('end'))
        if op in ('removeSource','removeBook'):
            with self.lock:
                if any(j.book==book for j in self.jobs.values()):raise ValueError('请先等待导入结束或取消')
                if op=='removeSource':return self.store.remove(book,identifier(source))
                with self.store.db() as db:
                    if db.execute('SELECT 1 FROM uploads WHERE book=?',(book,)).fetchone():
                        raise ValueError('仍有文件正在上传')
                result=self.store.remove(book)
                for key,job in list(self.unflushed.items()):
                    if job.book==book:del self.unflushed[key]
                return result
        if op=='note':
            value=params.get('text')
            if not isinstance(value,str) or not value.strip() or len(value)>500000:raise ValueError('笔记内容无效')
            name=title(params.get('name'))
            result=self.store.ingest(book,value.encode(),name+'.md',label=name,kind='md',replace=params.get('replace'))
            self.wake.set()
            return result
        if op=='collect':
            # Never honor server paths, upload handles or file names passed as web arguments.
            allowed=('query','questions','sites','urls','fromChapter','toChapter','limit','onion')
            job=self.submit(book,{k:params[k] for k in allowed if k in params})
            return {'job':job.id}
        if op=='refresh':
            with self.store.db() as db:
                scope(db,book,[source])
                origin, kind = db.execute('SELECT origin,kind FROM sources WHERE id=?',(source,)).fetchone()
                if kind == 'browser':raise ValueError('请使用原浏览器更新来源')
            if not origin.startswith(('https://','http://')):raise ValueError('请重新选择本机文件进行更新')
            job=self.submit(book,{'urls':[origin],'replace':source,'onion':(urlsplit(origin).hostname or '').endswith('.onion')})
            return {'job':job.id}
        if op=='job':return self.job(params.get('job'),offset=params.get('offset',0))
        if op=='cancel':return self.cancel(params.get('job'))
        if op=='dismiss':
            key=identifier(params.get('job'))
            with self.lock:
                with self.store.db(True) as db:
                    db.execute("DELETE FROM jobs WHERE id=? AND (state NOT IN ('waiting','running') OR ?)",
                               (key,key in self.unflushed))
                self.unflushed.pop(key,None)
            return {'ok':True}
        if op=='read':
            # Native clicks may supply a passage citation or a whole-source link.
            # Respect an explicit shelf or subset without binding a new chat.
            return self.store.read(params.get('cid'),ref=params.get('ref'),book=book,sources=params.get('sources'),
                                   source=source,seq=params.get('seq',0),
                                   before=params.get('before',1),after=params.get('after',1))
        if op=='outline':return self.store.outline(book,source,params.get('offset',0),params.get('limit',200))
        if op=='search':
            from .retrieval import match_span
            query=params.get('query','')
            result=self.search(book,query,**{k:params[k] for k in
                ('sources','questions','mode','limit','start','end','draft') if k in params})
            if query and result['mode'] not in ('overview','style'):
                for item in result['items']:
                    if match:=match_span(query,item['body']):item['match']=match
            return result
        if op=='discover':
            return {'items':web.discover(params.get('query'),sites=params.get('sites'),limit=params.get('limit',8))}
        raise ValueError('未知的知识库操作')
