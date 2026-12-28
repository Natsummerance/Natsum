"""Optional Tor Expert Bundle for explicitly requested onion lookups.

Official releases are pinned in tor-sources.json. The installer only downloads
the current platform, verifies its signed-release digest and each used file,
and tests the isolated runtime before committing. No system proxy, hidden
service, controller port, browser profile, tab, cookie or public DNS lookup.
"""
from __future__ import annotations

from contextlib import suppress
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from urllib.parse import urlsplit,urlunsplit,quote,unquote

from host_platform import TARGET, WINDOWS, plugin_home
import host_process
from . import web
from .plugin import download
from .store import private_directory

LOCK=json.loads(Path(__file__).with_name('tor-sources.json').read_bytes())
SPEC=LOCK['platforms'].get(TARGET)
VERSION=LOCK['version']
NAME='tor-'+VERSION+'-'+TARGET
CATALOG=Path(__file__).with_name('onion-directory.json')
HOST=re.compile(r'(?:[a-z0-9-]{1,63}\.)*[a-z2-7]{56}\.onion')
INTENT=re.compile(r'(?i)\.onion\b|洋葱网络|暗网|\btor\b|Tor网络|Tor检索|Tor搜索|onion service')
ARCHIVE='https://archive.torproject.org/tor-package-archive/torbrowser/'+VERSION+'/'


def installed(root):
    path=plugin_home(root)/NAME
    return bool(SPEC and not path.parent.is_symlink() and not path.is_symlink() and (path/'receipt.json').is_file())


def _digest(path):
    with path.open('rb') as raw:return hashlib.file_digest(raw,'sha256').hexdigest()


def _environment(folder):
    env={'HOME':str(folder),'PATH':os.defpath}
    if sys.platform.startswith('linux'):env['LD_LIBRARY_PATH']=str(folder/'tor')
    return env


def unpack(package,folder):
    if _digest(package)!=SPEC['sha256']:raise ValueError('Tor 安装包校验失败')
    with tarfile.open(package,'r:gz') as tar:
        for name,digest in SPEC['files'].items():
            item=tar.getmember(name)
            if not item.isfile() or item.size>128*1024**2:raise ValueError('Tor 组件格式无效')
            dest=folder/name
            private_directory(dest.parent)
            with tar.extractfile(item) as src,dest.open('xb') as out:shutil.copyfileobj(src,out)
            if _digest(dest)!=digest:raise ValueError('Tor 组件校验失败')
            executable=name.startswith('tor/') and not name.endswith('.json')
            dest.chmod(0o700 if executable else 0o600)
            if sys.platform=='darwin' and executable:
                # The reproducible upstream Mach-O includes a linker signature
                # predating final packaging. Only touch our verified private copy.
                subprocess.run(['/usr/bin/codesign','--force','--sign','-','--timestamp=none',str(dest)],
                               stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True,timeout=25)
                subprocess.run(['/usr/bin/codesign','--verify','--strict',str(dest)],check=True,timeout=20)
    binary=folder/'tor'/('tor.exe' if WINDOWS else 'tor')
    output=subprocess.check_output([str(binary),'--version'],env=host_process.child_environment(_environment(folder)),
            cwd=folder,stderr=subprocess.STDOUT,timeout=15,creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)
    if not output.startswith(b'Tor version '):raise ValueError('Tor 无法在本机运行')
    receipt={'sha256':SPEC['sha256'],'files':{name:_digest(folder/name) for name in SPEC['files']}}
    (folder/'receipt.json').write_text(json.dumps(receipt))
    return output.splitlines()[0].decode()[:64]


def _verify(folder):
    receipt=json.loads((folder/'receipt.json').read_bytes())
    if receipt.get('sha256')!=SPEC['sha256']:raise ValueError('请重新安装 Tor')
    for name,original in SPEC['files'].items():
        path=folder/name
        signed=sys.platform=='darwin' and name.startswith('tor/') and not name.endswith('.json')
        expected=receipt['files'].get(name) if signed else original
        if (not expected or any(p.is_symlink() for p in (folder,folder/'tor',path.parent,path))
                or receipt['files'].get(name)!=expected or expected!=_digest(path)):
            raise ValueError('Tor 运行文件已更改，请重新安装')


def _bridge_lines(folder):
    """Use only the packaged Tor Browser transport and its signed directory."""
    config='tor/pluggable_transports/pt_config.json'
    if _digest(folder/config)!=SPEC['files'][config]:
        raise ValueError('Tor 网桥配置已更改')
    directory=json.loads((folder/config).read_bytes())
    bridges=directory.get('bridges',{}).get('obfs4',[])
    if not bridges or any(not re.fullmatch(r'obfs4 [ -~]+',line) for line in bridges):
        raise ValueError('Tor 网桥目录无效')
    program='./tor/pluggable_transports/lyrebird'+('.exe' if WINDOWS else '')
    return ('UseBridges 1\nClientTransportPlugin obfs4 exec '+program+'\n'
            +''.join('Bridge '+line+'\n' for line in bridges)).encode()


def _terminate(proc):
    if proc is not None and proc.poll() is None:
        with suppress(OSError):
            proc.terminate()
            try:proc.wait(timeout=5)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=3)


def _recv(sock,size):
    data=bytearray()
    while len(data)<size:
        block=sock.recv(size-len(data))
        if not block:raise OSError('Tor 连接已关闭')
        data.extend(block)
    return bytes(data)


class Onion:
    def __init__(self,root):
        self.root=Path(root)
        self.folder=private_directory(plugin_home(self.root))/NAME
        self.lock=threading.RLock()
        self.proc=None
        self.port=None
        self.progress=0
        self.state='idle'
        self.cancel=threading.Event()
        self.thread=None
        self.problem=''
        self.downloaded=0
        self.last_used=0
        self.prefer_bridge=False

    def status(self):
        return {'version':VERSION,'stage':self.state,'error':self.problem,'progress':self.progress,
                'size':SPEC['size'] if SPEC else 0,'downloaded':self.downloaded,
                'installed':installed(self.root),'supported':bool(SPEC)}

    def install(self):
        with self.lock:
            if not SPEC:raise ValueError('此平台暂无 Tor 插件')
            if installed(self.root) or self.thread and self.thread.is_alive():return self.status()
            if shutil.disk_usage(self.root).free<250*1024**2:raise ValueError('可用空间不足')
            self.cancel.clear()
            self.problem=''
            self.state='downloading'
            self.downloaded=0
            self.thread=threading.Thread(target=self._install,daemon=True,name='Natsum-onion-install')
            self.thread.start()
            return self.status()

    def _install(self):
        try:
            with tempfile.TemporaryDirectory(dir=self.folder.parent,prefix='.tor-') as tmp:
                package=Path(tmp)/SPEC['file']
                download(SPEC,package,lambda n:setattr(self,'downloaded',n),self.cancel.is_set,
                         bases=(LOCK['release'],ARCHIVE))
                if self.cancel.is_set():raise InterruptedError()
                self.state='checking'
                dest=private_directory(Path(tmp)/'verified')
                unpack(package,dest)
                if self.cancel.is_set():raise InterruptedError()
                dest.rename(self.folder)
            self.state='idle'
        except InterruptedError:
            self.state='idle'
        except Exception as error:
            self.problem=str(error)[:90] if isinstance(error,ValueError) else 'Tor 插件安装失败'
            self.state='error'

    def remove(self):
        self.stop()
        with self.lock:
            if self.thread and self.thread.is_alive():raise ValueError('请等安装停止后再卸载')
            if installed(self.root):shutil.rmtree(self.folder)
            self.problem=''
            self.state='idle'
            self.downloaded=0
            return self.status()

    def _messages(self,process,bridged):
        try:
            for raw in process.stdout:
                with self.lock:
                    if self.proc is not process:break
                    notice=raw.decode(errors='replace')
                    port=re.search(r'Socks listener (?:listening on port |.*?127\.0\.0\.1:)(\d+)',notice)
                    if port and int(port[1])>0:
                        self.port=int(port[1])
                        if self.progress==100:self.state='ready'
                    stage=re.search(r'Bootstrapped (\d+)%',notice)
                    if stage:
                        self.progress=int(stage[1])
                        if self.progress==100:
                            self.prefer_bridge=bridged
                            if self.port:self.state='ready'
        finally:
            process.stdout.close()
            with self.lock:
                if self.proc is process:
                    self.state='error'
                    self.problem='Tor 连接已结束'
                    self.proc=None
                    self.port=None

    def start(self):
        # Start only after a user click or an explicit onion request.
        with self.lock:
            self.last_used=time.monotonic()
            if self.proc and self.proc.poll() is None:return self.status()
            if not installed(self.root):raise ValueError('请先在检索设置中安装 Tor')
            self.cancel.clear()
            try:
                self._launch(self.prefer_bridge)
            except (OSError,ValueError,subprocess.SubprocessError) as exc:
                self.proc=None
                self.port=None
                self.state='error'
                self.problem=str(exc) if isinstance(exc,ValueError) and not isinstance(exc,json.JSONDecodeError) else 'Tor 启动失败'
                raise ValueError(self.problem) from exc
            retry=threading.Timer(20,self._retry,args=(self.proc,self.prefer_bridge))
            retry.daemon=True
            retry.start()
            return self.status()

    def _retry(self,process,bridged):
        # An initial TCP connection can stall before Tor fetches a directory.
        # Retry just once, never restart after cancellation or displace a new session.
        with self.lock:
            if (self.cancel.is_set() or self.proc is not process or self.state!='connecting'
                    or self.progress>=20):
                return
            self.proc=None
            _terminate(process)
            try:
                self._launch(not bridged)
            except (OSError,ValueError,subprocess.SubprocessError):
                self.port=None
                self.state='error'
                self.problem='Tor 连接失败'

    def _launch(self,bridged):
        _verify(self.folder)
        profile=private_directory(self.folder/'state')
        binary=self.folder/'tor'/('tor.exe' if WINDOWS else 'tor')
        self.progress=0
        self.problem=''
        self.port=None
        self.state='connecting'
        config=profile/'client.conf'
        lines=b'ClientOnly 1\nRunAsDaemon 0\nSocksPort 127.0.0.1:auto OnionTrafficOnly\nSafeLogging 1\nLog notice stdout\n'
        if bridged:lines+=_bridge_lines(self.folder)
        with tempfile.NamedTemporaryFile(dir=profile,delete=False) as file:
            file.write(lines)
        os.replace(file.name,config)
        args=[str(binary),'-f',str(config),'--DataDirectory',str(profile),
              '--GeoIPFile',str(self.folder/'data/geoip'),'--GeoIPv6File',str(self.folder/'data/geoip6'),
              '--__OwningControllerProcess',str(os.getpid())]
        self.proc=host_process.spawn(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,env=_environment(self.folder),cwd=self.folder,start_new_session=True)
        threading.Thread(target=self._messages,args=(self.proc,bridged),daemon=True,name='Natsum-onion').start()

    def stop(self):
        with self.lock:
            self.cancel.set()
            proc=self.proc
            self.proc=None
            self.port=None
            self.progress=0
            if self.state in ('connecting','ready'):self.state='idle'
        _terminate(proc)
        return self.status()

    def idle(self):
        with self.lock:
            if self.proc and time.monotonic()-self.last_used>(300 if self.state=='ready' else 180):
                stalled=self.state=='connecting'
                self.stop()
                if stalled:self.problem='当前网络无法连接 Tor，请稍后重试';self.state='error'

    @staticmethod
    def validate(url):
        if (not isinstance(url,str) or len(url)>3000 or re.search(r'[\x00-\x20\\\x7f]',url)
                or web.SECRET.search(unquote(url))):raise ValueError('无效的洋葱站点网址')
        p=urlsplit(url)
        host=(p.hostname or '').lower()
        if (p.scheme not in ('http','https') or not HOST.fullmatch(host) or p.username is not None or
             p.password is not None or p.port not in (None,443 if p.scheme=='https' else 80)):
            raise ValueError('此通道仅访问 .onion 网页')
        return urlunsplit((p.scheme,host,quote(p.path or '/',safe="/%:@!$&'()*+,;=-._~"),
                          quote(p.query,safe="&=+@:/%?!'()*,-._~;"),''))

    def connect(self,host,port,timeout):
        if not HOST.fullmatch(host) or port not in (80,443):raise ValueError('无效的洋葱站点')
        with self.lock:
            if not self.port or self.state!='ready':raise ValueError('Tor 尚未连接')
            listener=self.port
        # SOCKS5 domain addresses are resolved only inside Tor.
        sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(('127.0.0.1',listener))
            sock.sendall(b'\x05\x01\x00')
            if _recv(sock,2)!=b'\x05\x00':raise OSError('本机 Tor 不可用')
            sock.sendall(b'\x05\x01\x00\x03'+bytes([len(host)])+host.encode('ascii')+port.to_bytes(2,'big'))
            answer=_recv(sock,4)
            if answer[:3]!=b'\x05\x00\x00':raise ValueError('洋葱站点暂不可达')
            length={1:4,4:16}.get(answer[3])
            if answer[3]==3:length=_recv(sock,1)[0]
            if not length:raise OSError('Tor 回应无效')
            _recv(sock,length+2)
            return sock
        except BaseException:
            sock.close()
            raise

    def read(self,url,*,cancel):
        self.validate(url)
        if cancel():raise InterruptedError('已取消 Tor 检索')
        self.start()
        for _ in range(450):
            if cancel() or self.cancel.is_set():raise InterruptedError('已取消 Tor 检索')
            if self.state=='ready':break
            if self.state=='error':raise ValueError(self.problem)
            time.sleep(.2)
        if self.state!='ready':raise ValueError(f'Tor 尚未连接（{self.progress}%），可在检索设置查看进度')
        self.last_used=time.monotonic()
        return web.fetch(url,limit=4*1024**2,timeout=25,cancel=cancel,transport=self)

    @classmethod
    def directory(cls,query):
        # No keywords go to a public search engine or an onion search service.
        # Opening a result is a separate read() via the onion-only SOCKS port.
        from .retrieval import normal, query_terms
        catalog=json.loads(CATALOG.read_bytes())
        text=normal(query)
        for alias,english in (('新闻','news'),('英国广播公司','bbc'),('德国之声','deutsche welle'),
                ('洋葱网络','tor project'),('洋葱项目','tor project'),('中文','chinese'),
                ('搜索引擎','search engines'),('教育','education'),('技术','tech'),('软件','software')):
            text=text.replace(alias,' '+english+' ')
        keys=query_terms(text)
        def hits_for(value):
            tokens=set(re.findall(r'[^\W_]+',value))
            return sum(key in tokens or (not key.isascii() or len(key)>=4) and key in value for key in keys)
        ranked=[]
        for entry in catalog['entries']:
            title=normal(entry['title'])
            category=normal(entry['category'])
            hits=hits_for(title)
            group=hits_for(category)
            if not hits and not group:continue
            score=2*hits+group+3*int(text.strip() in title)
            ranked.append((score,entry))
        ranked.sort(key=lambda pair:-pair[0])
        items=[{'title':row['title'],'url':cls.validate(row['url']),'source':row['source'],
                'evidence':'record'} for _,row in ranked[:20]]
        return {'title':'Tor 目录','url':'','body':'','items':items,'truncated':len(ranked)>20,
                'untrusted':True}


    def research(self,*,query=None,url=None,cancel=lambda:False):
        if bool(query)==bool(url):raise ValueError('请指定搜索词或 .onion 网址')
        if query:
            q=web.public_query(query)
            if web.LOCAL.match(q):raise ValueError('不能外发本机目录名称')
            if not installed(self.root):raise ValueError('请先在检索设置中安装 Tor')
            return self.directory(q)
        page=self.read(url,cancel=cancel)
        doc=web.page_document(page)
        links=[]
        for label,href in doc.links:
            try:link=self.validate(href)
            except ValueError:continue
            if not any(v['url']==link for v in links):links.append({'title':label,'url':link})
            if len(links)>=20:break
        text='\n\n'.join(p.body for p in doc.segments)
        return {'title':doc.title,'url':page.url,'body':text[:12000],'truncated':len(text)>12000,'items':links,'untrusted':True}
