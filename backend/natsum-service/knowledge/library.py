"""One host-owned library across workspaces, with cancellable intake and lazy indexing."""
from __future__ import annotations

import base64
from dataclasses import dataclass,field
import json
import os
from pathlib import Path
from queue import Queue,Empty
import re
import sqlite3
import stat
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

import host_fs as fs
from .documents import MAX_BYTES,SUPPORTED
from .store import Store,epoch,identifier,scope,title,private_directory
from host_platform import lock_exclusive
from .neural import embed_pending
from .plugin import Engines,E5
from . import web
from .tor import Onion


def file_paths(workspace,names):
    """Only explicit selections. Never follow a link or ingest private profiles."""
    if not isinstance(names,list) or len(names)>256:raise ValueError('每批最多选择 256 个路径')
    output=[]
    def visit(parts,depth):
        if (not parts or len(output)>=512 or depth>12 or
                any(p.startswith('.') or p.casefold() in ('node_modules','appdata','library','__pycache__') for p in parts)):
            raise ValueError('请选择工作区内的文档或较小的资料目录')
        try:
            directory=workspace._open(parts,True)
        except (NotADirectoryError,OSError):
            if Path(parts[-1]).suffix.lower().lstrip('.') in SUPPORTED:
                output.append('/'.join(parts))
            return
        try:
            with fs.scandir(directory) as entries:
                for item in entries:
                    if item.name.startswith('.') or item.name.lower() in ('node_modules','__pycache__','library','appdata'):
                        continue
                    if fs.is_link(item):continue
                    if item.is_dir(follow_symlinks=False):
                        visit([*parts,item.name],depth+1)
                    elif item.is_file(follow_symlinks=False) and Path(item.name).suffix.lower().lstrip('.') in SUPPORTED:
                        if len(output)>=512:raise ValueError('一次最多导入 512 份文档')
                        output.append('/'.join([*parts,item.name]))
        finally:fs.close(directory)
    for name in names:
        if not isinstance(name,str) or len(name)>4096:raise ValueError('文件路径无效')
        try:
            parts=workspace._components(name)
            visit(parts,0)
        except Exception as exc:
            if isinstance(exc,ValueError):raise
            raise ValueError('无法读取所选工作区路径') from exc
    return list(dict.fromkeys(sorted(output)))


def file_bytes(workspace,name):
    try:
        fd=workspace._open(workspace._components(name),False)
        with os.fdopen(fd,'rb') as file:
            info=fs.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or not 0<info.st_size<=MAX_BYTES:
                raise ValueError('请选择不超过 64 MiB 的普通文件')
            return file.read(MAX_BYTES+1)
    except Exception as exc:
        raise ValueError('所选文档不可读取、过大或不是普通文件') from exc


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
    detail:dict=field(default_factory=lambda:{'items':[],'errors':[]})
    cancel:threading.Event=field(default_factory=threading.Event)
    finished:threading.Event=field(default_factory=threading.Event)


def public_job(row):
    return {**dict(row),'detail':json.loads(row['detail'])}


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
        self.lock=threading.RLock()
        self.encoder=Engines(root,self.wake.set)
        self.store=Store(root,self.encoder)
        self.onion=Onion(root)
        self.index_status='idle'
        self.interactive=threading.Semaphore(3)
        self.waiting=0
        with self.store.db(True) as db:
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
        self.lease.close()

    def _index(self):
        while not self.closing.is_set():
            self.wake.wait(60)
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
                    self.closing.wait(.12)
                self.index_status='idle'
            except Exception:
                self.index_status='deferred'

    def search(self,*args,**kwargs):
        with self.lock:self.waiting+=1
        try:
            with self.interactive:return self.store.search(*args,**kwargs)
        finally:
            with self.lock:self.waiting-=1

    def _save(self,job):
        with self.store.db(True) as db:
            db.execute('INSERT OR REPLACE INTO jobs VALUES(?,?,?,?,?,?,?)',(job.id,job.book,job.started,
                       job.state,job.done,job.total,json.dumps(job.detail,ensure_ascii=False)))
            if job.state not in ('running','waiting'):
                db.execute("DELETE FROM jobs WHERE book=? AND state IN ('completed','cancelled') AND id NOT IN "
                           "(SELECT id FROM jobs WHERE book=? ORDER BY started DESC LIMIT 40)",(job.book,job.book))

    def submit(self,book,params,workspace=None):
        job=Job(book,params,workspace)
        with self.lock:
            if self.closing.is_set():raise ValueError('正在关闭知识库')
            with self.store.db() as db:scope(db,book,[])
            if self.pending.full():raise ValueError('导入队列已满')
            self._save(job)
            self.jobs[job.id]=job
            self.pending.put_nowait(job)
        return job

    def job(self,ident,*,book=None):
        with self.store.db() as db:
            row=db.execute('SELECT * FROM jobs WHERE id=?',(identifier(ident),)).fetchone()
            if not row or book and row['book']!=book:raise ValueError('导入任务不存在')
            return public_job(row)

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
                job.detail['errors'].append(str(exc)[:180] if isinstance(exc,ValueError) else '导入失败，请检查来源')
            finally:
                if job.params.get('upload'):
                    (self.store.staging/identifier(job.params['upload'])).unlink(missing_ok=True)
                try:self._save(job)
                except (sqlite3.Error,OSError):pass
                with self.lock:self.jobs.pop(job.id,None)
                job.finished.set()
                self.pending.task_done()
                self.wake.set()

    def _collect(self,job):
        opts=job.params
        book=job.book
        urls=opts.get('urls',[])
        if not isinstance(urls,list) or len(urls)>64:raise ValueError('一次最多导入 64 个链接')
        requested=opts.get('paths',[])
        if requested and not job.workspace:raise ValueError('文件须通过本机工作区选择')
        paths=file_paths(job.workspace,requested) if requested else []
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
            page=web.fetch(next(iter(links)),sites=sites,check=crawl.check,cancel=cancel)
            doc=web.page_document(page)
            links=dict(web.chapters(doc,page.url,first,last))
        items=[('path',name,None) for name in paths]+[('web',url,label) for url,label in links.items()]
        if opts.get('query'):
            report,sources=web.research(opts['query'],questions=opts.get('questions'),limit=opts.get('limit',4),
                    sites=sites,encoder=self.encoder,cancel=cancel,crawl=crawl)
            items.extend(('opened',page.url,(page,doc)) for page,doc in sources if page.url not in links)
            job.detail['candidates']=report['candidates']
            job.detail['directories']=report['directories']
            if not sources and not links:
                raise ValueError('未找到可核实的正文，请选择原文或指定章节目录')
        if opts.get('upload'):items.append(('upload',opts['name'],opts['upload']))
        if opts.get('replace') and len(items)!=1:raise ValueError('请选择一个要替换的来源')
        job.total=len(items)
        self._save(job)
        received=0
        for kind,name,value in items:
            if cancel():raise InterruptedError()
            try:
                options={'cancel':cancel,'replace':opts.get('replace')}
                if kind=='path':
                    data=file_bytes(job.workspace,name)
                elif kind=='upload':
                    data=(self.store.staging/identifier(value)).read_bytes()
                else:
                    if kind=='web':
                        if opts.get('onion'):
                            page=self.onion.read(name,cancel=cancel)
                        else:page=web.fetch(name,sites=sites,check=crawl.check,cancel=cancel)
                        doc=web.page_document(page,value)
                        if web.is_index(doc):raise ValueError('这是目录或摘要，需选择章节范围或原文')
                    else:page,doc=value
                    options.update(document=doc,origin=page.url)
                    data=page.data
                received+=len(data)
                if received>512*1024**2:raise ValueError('此批资料超过 512 MiB，请分批导入')
                item=self.store.ingest(book,data,name,**options)
                job.detail['items'].append(item)
                self.wake.set()
            except InterruptedError:raise
            except Exception as exc:
                reason=str(exc)[:160] if isinstance(exc,ValueError) else '读取失败'
                job.detail['errors'].append(name[:120]+' · '+reason)
            job.done+=1
            self._save(job)
            if received>512*1024**2:break

    def _upload(self,op,params):
        with self.lock,self.store.db(True) as db:
            if op=='beginUpload':
                book=params.get('book')
                scope(db,book,[])
                name=title(params.get('name'))
                size=params.get('size')
                if type(size)!=int or not 0<size<=MAX_BYTES:raise ValueError('文件为空或超过 64 MiB')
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
                    out.write(raw)
                return {'offset':offset+len(raw)}
            if op=='abortUpload':
                db.execute('DELETE FROM uploads WHERE id=?',(token,))
                path.unlink(missing_ok=True)
                return {'cancelled':True}
            if path.stat().st_size!=row['expected']:raise ValueError('文件尚未上传完整')
            if self.pending.full():raise ValueError('导入队列已满')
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
                with self.store.db() as db:
                    jobs=[public_job(r) for r in db.execute('SELECT * FROM jobs WHERE book=? ORDER BY started DESC LIMIT 20',(key,))]
            return {**result,'book':key,'selection':current,'jobs':jobs,'indexStatus':self.index_status}
        if op=='selection':return self.store.selection(workspace.root,sid)
        if op=='bind':return self.store.bind(workspace.root,sid,book,params.get('sources'))
        if op in ('removeSource','removeBook'):
            with self.lock:
                if any(j.book==book for j in self.jobs.values()):raise ValueError('请先等待导入结束或取消')
                if op=='removeSource':return self.store.remove(book,identifier(source))
                with self.store.db() as db:
                    if db.execute('SELECT 1 FROM uploads WHERE book=?',(book,)).fetchone():
                        raise ValueError('仍有文件正在上传')
                return self.store.remove(book)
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
        if op=='job':return self.job(params.get('job'))
        if op=='cancel':return self.cancel(params.get('job'))
        if op=='dismiss':
            with self.store.db(True) as db:
                db.execute("DELETE FROM jobs WHERE id=? AND state NOT IN ('waiting','running')",(identifier(params.get('job')),))
            return {'ok':True}
        if op=='read':
            return self.store.read(params.get('cid'),source=source,seq=params.get('seq',0),
                                   before=params.get('before',1),after=params.get('after',1))
        if op=='outline':return self.store.outline(book,source,params.get('offset',0),params.get('limit',200))
        if op=='search':
            from .retrieval import match_span
            query=params.get('query','')
            result=self.search(book,query,**{k:params[k] for k in
                ('sources','questions','mode','limit','start','end') if k in params})
            if query and result['mode'] not in ('overview','style'):
                for item in result['items']:
                    if match:=match_span(query,item['body']):item['match']=match
            return result
        if op=='discover':
            return {'items':web.discover(params.get('query'),sites=params.get('sites'),limit=params.get('limit',8))}
        raise ValueError('未知的知识库操作')
