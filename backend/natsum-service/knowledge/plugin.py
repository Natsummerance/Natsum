"""Verified, optional multilingual retrieval plugin. No network access on discovery."""
from __future__ import annotations

from array import array
import base64
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import URLError,HTTPError
from http.client import HTTPException
import zipfile

from host_platform import TARGET, WINDOWS, node_executable, plugin_home
import host_process
from .neural import LocalEncoder, QWEN, gateway_path
from .store import private_directory

PACKS=json.loads(Path(__file__).with_name('packs.json').read_bytes())
E5='multilingual-e5-small:fp32:v1'
BASES=('https://ai.iphone5.cn/assets/releases/natsum-plugins/',
       'https://github.com/Natsummerance/Natsum/releases/latest/download/')
HOSTS={'dist.torproject.org','archive.torproject.org','ai.iphone5.cn','github.com','objects.githubusercontent.com',
       'release-assets.githubusercontent.com','github-releases.githubusercontent.com'}


def memory_bytes():
    try:
        if WINDOWS:
            import ctypes
            info=(ctypes.c_uint64*8)()
            info[0]=ctypes.sizeof(info)
            return info[1] if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)) else 0
        if sys.platform=='darwin':
            return int(subprocess.check_output(['/usr/sbin/sysctl','-n','hw.memsize'],timeout=3))
        return os.sysconf('SC_PHYS_PAGES')*os.sysconf('SC_PAGE_SIZE')
    except (AttributeError,ValueError,OSError,subprocess.SubprocessError):return 0


def _verify_path(url):
    parsed=urlsplit(url)
    if (parsed.scheme!='https' or parsed.hostname not in HOSTS or parsed.username or
            parsed.password or parsed.port not in (443,None)):
        raise ValueError('插件来源无效')


class Redirects(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        _verify_path(newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def download(spec,path,progress,cancelled,*,bases=BASES):
    """Resume a partial file only on an exact range. A full-file SHA is mandatory."""
    for base in bases:
        url=base+spec['file']
        _verify_path(url)
        for attempt in range(3):
            if cancelled():raise InterruptedError('已取消')
            n=path.stat().st_size if path.exists() else 0
            if n>spec['size']:path.unlink();n=0
            try:
                if n<spec['size']:
                    headers={'Accept':'application/octet-stream','Accept-Encoding':'identity','User-Agent':'Natsum-Retrieval/1'}
                    if n:headers['Range']=f'bytes={n}-'
                    request=Request(url,headers=headers)
                    with build_opener(Redirects()).open(request,timeout=35) as stream:
                        _verify_path(stream.url)
                        if stream.status==206:
                            expected=f"bytes {n}-{spec['size']-1}/{spec['size']}"
                            if stream.headers.get('Content-Range')!=expected:break
                        elif stream.status==200:n=0
                        else:break
                        with path.open('ab' if n else 'wb') as file:
                            progress(n)
                            while data:=stream.read(256*1024):
                                if cancelled():raise InterruptedError()
                                n+=len(data)
                                if n>spec['size']:break
                                file.write(data)
                                progress(n)
                        if n>spec['size']:
                            path.unlink()
                            break
                if n==spec['size']:
                    with path.open('rb') as file:
                        if hashlib.file_digest(file,'sha256').hexdigest()==spec['sha256']:return
                    path.unlink()
                    break
            except InterruptedError:raise
            except HTTPError as error:
                if error.code<500 and error.code!=429:break
            except (OSError,URLError,ValueError,HTTPException):
                pass
            if attempt<2 and not cancelled():time.sleep(.5*(attempt+1))
    raise ValueError('插件下载未完成或校验失败')


def extract(path,folder,spec):
    with path.open('rb') as stream:
        if os.fstat(stream.fileno()).st_size!=spec['size'] or hashlib.file_digest(stream,'sha256').hexdigest()!=spec['sha256']:
            raise ValueError('插件包校验失败')
    with zipfile.ZipFile(path) as z:
        for item in z.infolist():
            key=PurePosixPath(item.filename)
            if (key.is_absolute() or not key.parts or '..' in key.parts or '\\' in item.filename or
                    ':' in item.filename or key.parts[0] not in ('model','licenses','node_modules') or
                    not stat.S_ISREG(item.external_attr>>16) or item.compress_type!=zipfile.ZIP_STORED):
                raise ValueError('无效的插件包')
            dest=folder.joinpath(*key.parts)
            dest.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            with z.open(item) as source,dest.open('xb') as out:
                shutil.copyfileobj(source,out,1024**2)


def verify(folder,target=TARGET):
    groups={target:{},'e5-fp32':{}}
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError('未安装本地检索插件')
    for parent,dirs,files in os.walk(folder):
        for name in [*dirs,*files]:
            path=Path(parent)/name
            info=path.lstat()
            if path.is_symlink() or getattr(info,'st_file_attributes',0)&stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError('无效的插件路径')
            if stat.S_ISDIR(info.st_mode):continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:
                raise ValueError('无效的插件文件')
            key=path.relative_to(folder).as_posix()
            group='e5-fp32' if key.startswith('model/') or key=='licenses/E5.txt' else target
            with path.open('rb') as source:groups[group][key]=hashlib.file_digest(source,'sha256').hexdigest()
    for group,items in groups.items():
        if hashlib.sha256(json.dumps(items,sort_keys=True).encode()).hexdigest()!=PACKS[group]['contents']:
            raise ValueError('检索插件不完整，请重新安装')


class Worker:
    """Lazy process under the app's own Node. Kill after idle, never stall the UI."""
    def __init__(self,folder):
        self.folder=folder
        self.lock=threading.RLock()
        self.proc=None
        self.last=0
        self.dead=False

    def _read(self):
        if not host_process.readable(self.proc.stdout,75):
            raise OSError('本机嵌入任务超时')
        line=self.proc.stdout.readline(128*1024)
        if not line.endswith(b'\n'):raise OSError('本机检索进程已退出')
        return json.loads(line)

    def close(self,final=False):
        with self.lock:
            if final:self.dead=True
            p,self.proc=self.proc,None
            if p:
                try:
                    p.stdin.close()
                    p.wait(2)
                except (subprocess.TimeoutExpired,OSError):
                    p.kill()
                    p.wait()
                finally:p.stdout.close()

    def idle(self):
        if self.proc and time.monotonic()-self.last>150:
            with self.lock:
                if time.monotonic()-self.last>150:self.close()

    def call(self,texts,query=False):
        with self.lock:
            if self.dead:raise OSError('本机检索已停止')
            try:
                if self.proc is None or self.proc.poll() is not None:
                    self.close()
                    verify(self.folder)
                    entry=Path(__file__).with_name('e5.mjs')
                    self.proc=host_process.spawn([node_executable(),str(entry),str(self.folder)],
                        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd=self.folder,
                        env={k:os.environ[k] for k in ('PATH','SYSTEMROOT','WINDIR','TEMP','TMP','TMPDIR','LANG')
                             if k in os.environ})
                    if self._read()!={'ready':True,'dimension':384}:raise OSError('E5 未就绪')
                self.proc.stdin.write(json.dumps({'query':query,'texts':texts},ensure_ascii=False).encode()+b'\n')
                self.proc.stdin.flush()
                values=self._read()
                if not isinstance(values,list) or len(values)!=len(texts):
                    raise ValueError('E5 结果缺失')
                result=[]
                for value in values:
                    vec=array('f')
                    vec.frombytes(base64.b64decode(value,validate=True))
                    if len(vec)!=384 or not all(map(math.isfinite,vec)):raise ValueError('E5 向量无效')
                    result.append(vec)
                self.last=time.monotonic()
                return result
            except Exception:
                self.close()
                raise


class Engines:
    """One physical library, separate vector namespaces per encoder generation."""
    def __init__(self,root,changed):
        self.root=private_directory(private_directory(plugin_home(root))/'retrieval')
        self.folder=self.root/('e5-fp32-1-'+TARGET)
        self.settings=self.root/'settings.json'
        self.local=LocalEncoder()
        self.memory=memory_bytes()
        self.cores=os.cpu_count() or 1
        self.changed=changed
        self.worker=Worker(self.folder)
        self.references={}
        self.lock=threading.RLock()
        self.cancel=threading.Event()
        self.thread=None
        self.stage='idle'
        self.downloaded=0
        self.size=(PACKS['e5-fp32']['size']+PACKS.get(TARGET,{}).get('size',0))
        self.problem=''
        try:
            self.choice=json.loads(self.settings.read_bytes()).get('engine','auto')
        except (FileNotFoundError,ValueError,AttributeError):
            self.choice='auto'

    @property
    def installed(self):
        return TARGET in PACKS and self.folder.is_dir() and not self.folder.is_symlink()

    @property
    def name(self):
        if self.choice=='lexical':return None
        if self.choice in ('auto','qwen') and gateway_path():return QWEN
        if self.choice in ('auto','e5') and self.installed:return E5
        return None

    def status(self):
        free=shutil.disk_usage(self.root).free
        memory_ok=not self.memory or self.memory>=3*1024**3
        capable=TARGET in PACKS and memory_ok and (self.installed or free>self.size*2+256*1024**2)
        available=bool(gateway_path())
        return {'platform':TARGET,'cores':self.cores,'memory':self.memory,'disk':free,'choice':self.choice,
                'selected':self.name,'qwen':available,'installed':self.installed,'supported':capable,
                'recommended':'qwen' if available else 'e5' if capable else 'lexical',
                'stage':self.stage,'error':self.problem,'downloaded':self.downloaded,'size':self.size}

    def select(self,engine):
        if engine not in ('auto','qwen','e5','lexical'):raise ValueError('未知的检索方式')
        if engine=='qwen' and not gateway_path() or engine=='e5' and not self.installed:
            raise ValueError('所选检索引擎不可用')
        with self.lock:
            with tempfile.NamedTemporaryFile(dir=self.root,delete=False) as temp:
                temp.write(json.dumps({'engine':engine}).encode())
            os.replace(temp.name,self.settings)
            self.choice=engine
            if self.name!=E5:self.worker.close()
            self.changed()
        return self.status()

    def start(self):
        with self.lock:
            if self.thread and self.thread.is_alive():return self.status()
            if self.installed:return self.status()
            if not self.status()['supported']:raise ValueError('当前系统、内存或可用空间不足')
            self.cancel.clear()
            self.downloaded=0
            self.problem=''
            self.stage='downloading'
            self.thread=threading.Thread(target=self._install,daemon=True,name='Natsum-E5-install')
            self.thread.start()
        return self.status()

    def _install(self):
        try:
            with tempfile.TemporaryDirectory(prefix='.install-',dir=self.root) as tmp:
                base=Path(tmp)
                dest=private_directory(base/'extension')
                for key in (TARGET,'e5-fp32'):
                    spec=PACKS[key]
                    path=base/spec['file']
                    offset=self.downloaded
                    download(spec,path,lambda n:setattr(self,'downloaded',offset+n),self.cancel.is_set)
                    if self.cancel.is_set():raise InterruptedError()
                    extract(path,dest,spec)
                    path.unlink()
                self.stage='checking'
                test=Worker(dest)
                try:
                    vec=test.call(['检索插件 / local retrieval'],True)[0]
                    if abs(1-sum(x*x for x in vec))>.001:raise ValueError('E5 测试失败')
                finally:test.close(final=True)
                if self.cancel.is_set():raise InterruptedError()
                dest.rename(self.folder)
                self.changed()
            self.stage='idle'
        except InterruptedError:
            self.stage='idle'
            self.downloaded=0
        except Exception as error:
            self.problem=str(error)[:90] if isinstance(error,ValueError) else '检索插件安装失败'
            self.stage='error'

    def remove(self):
        with self.lock:
            if self.thread and self.thread.is_alive():raise ValueError('请先取消安装')
            self.worker.close()
            if self.folder.exists():
                private_directory(self.folder)
                shutil.rmtree(self.folder)
            self.stage='idle'
            self.problem=''
            self.downloaded=0
            return self.select('auto' if self.choice=='e5' else self.choice)

    def embed(self,docs):
        if self.name==E5:return self.worker.call(docs)
        if self.name==QWEN:return self.local.embed(docs)
        raise OSError('未启用语义检索')

    def query(self,text):
        if self.name==E5:return self.worker.call([text],True)[0]
        if self.name==QWEN:return self.local.query(text)
        raise OSError('未启用语义检索')

    def routing_center(self):
        """Local E5 centre for hashing only. No user text enters this cache."""
        prompts=('', '?', '？', '。', '.')
        with self.lock:
            if self.name!=E5:return None
            if prompts not in self.references:
                vectors=self.worker.call(prompts)+self.worker.call(prompts,True)
                self.references[prompts]=array('f',(sum(col)/len(vectors) for col in zip(*vectors)))
            return self.references[prompts]

    def _reference(self,text,as_query):
        if any('\u3400'<=c<='\u9fff' for c in text):
            prompts=('问题','什么','为什么？','如何？','怎么样？')
        elif text.isascii():
            prompts=('question','what','why?','how?','which?')
        else:return None
        key=(as_query,*prompts)
        with self.lock:
            if self.name!=E5:return None
            if key not in self.references:
                vectors=self.worker.call(prompts,as_query)
                self.references[key]=array('f',(sum(col)/len(vectors) for col in zip(*vectors)))
            return self.references[key]

    def query_reference(self,text):
        """A local, input-independent estimate of E5's generic question bias."""
        return self._reference(text,True)

    def reverse_affinity(self,text,docs):
        """Check a bounded shortlist with the E5 query/passage roles exchanged."""
        if not 1<=len(docs)<=8:return None
        with self.lock:
            control=self._reference(text,False)
            if control is None:return None
            target=self.worker.call([text[:900]],False)[0]
            delta=array('f',(x-y for x,y in zip(target,control)))
            passages=self.worker.call([doc[:1000] for doc in docs],True)
            return [sum(x*y for x,y in zip(vec,delta)) for vec in passages]

    def rerank(self,query,docs):
        return self.local.rerank(query,docs) if self.name==QWEN else None

    def close(self):
        self.cancel.set()
        self.worker.close(final=True)
