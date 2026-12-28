"""Account-owned device registry and native Chisel transport; no new agent protocol."""
import asyncio
from contextlib import aclosing, closing, ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import sys
import time
from uuid import uuid4

import httpx
from fastapi import Request, WebSocket
from starlette.responses import JSONResponse, RedirectResponse, Response
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException
from starlette.websockets import WebSocketDisconnect

from .core import CoreError
from . import natsum_pocket_link as link
from .dsh_pocket import code_cache, versioned_code_tag
from .dsh_pocket import pocket_user, PocketMount, SITE_COOKIE, ORIGIN, HOST, COOKIE_VALUE, mounted_cookie

DEVICE = re.compile(r'[a-f0-9]{32}\Z')
INSTALL = re.compile(r'[A-Za-z0-9_-]{8,128}\Z')


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1',0))
        return probe.getsockname()[1]


class DeviceRelay:
    def __init__(self,gateway,*,binary=None):
        self.gateway=gateway
        self.directory=Path(gateway.state)/'natsum-devices'
        self.directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.directory.chmod(0o700)
        root=Path(__file__).resolve().parents[3]
        platform='darwin-arm64' if sys.platform=='darwin' else 'linux-x64'
        self.binary=Path(binary or os.environ.get('DEEKSUCK_CHISEL_BINARY') or
                         root/'projects/Natsum/runtime/deps/chisel'/platform/'chisel')
        self.frontend=Path(os.environ.get('DEEKSUCK_NATSUM_WEB_DIST') or
                           root/'projects/Natsum/frontend/gloom-app/natsum-web-dist')
        self.channels={}
        self.links={}
        self.public_origin=os.environ.get('DEEKSUCK_PUBLIC_ORIGIN',ORIGIN).rstrip('/')
        self.lock=asyncio.Lock()
        self.attempts={}
        with gateway.store.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS natsum_devices (
              id TEXT PRIMARY KEY,user_id INTEGER NOT NULL,install_id TEXT NOT NULL,name TEXT NOT NULL,
              local_port INTEGER NOT NULL,remote_port INTEGER NOT NULL UNIQUE,session_sid TEXT NOT NULL,
              enabled INTEGER NOT NULL,updated_at REAL NOT NULL,UNIQUE(user_id,install_id))''')

    def row(self,device_id):
        if not isinstance(device_id,str) or not DEVICE.fullmatch(device_id):return None
        with self.gateway.store.db() as db:
            item=db.execute('SELECT * FROM natsum_devices WHERE id=?',(device_id,)).fetchone()
        return dict(item) if item else None

    def auth_path(self,device_id):
        if not DEVICE.fullmatch(device_id):raise CoreError('设备不存在',404,'device_not_found')
        return self.directory/(device_id+'.auth.json')

    def auth(self,row):
        try:
            value=json.loads(self.auth_path(row['id']).read_text())
            auth=next(iter(value))
            if not re.fullmatch(row['id']+r':[A-Za-z0-9_-]{43}',auth):raise ValueError()
            return auth
        except (OSError,ValueError,StopIteration):raise CoreError('设备凭据已撤销',409,'device_revoked')

    def uses_link(self,row):
        try:
            auth=self.auth(row)
            return json.loads(self.auth_path(row['id']).read_text()).get(auth)==[]
        except (OSError,ValueError,AttributeError,CoreError):
            return False

    def transport(self,row):
        if not self.uses_link(row):return None
        peer=self.links.get(row['id'])
        return peer if peer and peer.row==row else link.Offline()

    async def active_account(self,row):
        session=self.gateway.store.session_by_hash(row['session_sid'])
        if not session or not row['enabled']:raise CoreError('设备登录已失效',401,'device_session_expired')
        user=await pocket_user(self.gateway,session)
        if int(user['id'])!=row['user_id']:raise CoreError('设备归属不匹配',403,'device_owner_mismatch')
        return session

    def check_binding(self,row,request=None):
        # A new registration may reuse the same device ID and reverse port.
        # A reply belongs to the exact binding that admitted its request.
        current=self.row(row['id'])
        if not current or current['user_id']!=row['user_id']:
            raise CoreError('设备不存在',404,'device_not_found')
        if not current['enabled']:raise CoreError('设备远控已停用',409,'device_disabled')
        if current!=row:raise CoreError('设备连接已更新，请刷新后继续',409,'device_reconnected')
        if request is not None:
            phone=self.gateway.store.session(request.cookies.get(SITE_COOKIE))
            if not phone or phone['user_id']!=row['user_id']:raise CoreError('请重新登录',401,'unauthorized')
            if not self.gateway.store.session_by_hash(row['session_sid']):
                raise CoreError('设备登录已失效',401,'device_session_expired')

    async def owned(self,request,device_id):
        session=self.gateway.store.session(request.cookies.get(SITE_COOKIE))
        if not session:raise CoreError('请先登录',401,'unauthorized')
        user=await pocket_user(self.gateway,session)
        row=self.row(device_id)
        if row is None or row['user_id']!=int(user['id']):raise CoreError('设备不存在',404,'device_not_found')
        if not row['enabled']:raise CoreError('设备远控已停用',409,'device_disabled')
        await self.active_account(row)
        request.state.pocket_phone_sid=session['sid']
        return row

    async def disconnect(self,device_id):
        peer=self.links.pop(device_id,None)
        if peer:await peer.shutdown(1008)
        channel=self.channels.pop(device_id,None)
        if not channel:return
        for ws in list(channel['websockets']):
            try:await ws.close(code=1008)
            except (RuntimeError,OSError):pass
        process=channel['process']
        if process.returncode is None:
            process.terminate()
            try:await asyncio.wait_for(process.wait(),3)
            except TimeoutError:process.kill();await process.wait()
        channel['reader'].cancel()
        await asyncio.gather(channel['reader'],return_exceptions=True)

    async def close(self):
        for peer in list(self.links.values()):await peer.shutdown(1012)
        self.links.clear()
        for device_id in list(self.channels):await self.disconnect(device_id)

    async def ensure(self,row):
        channel=self.channels.get(row['id'])
        if channel and channel['process'].returncode is None:return channel
        if not self.binary.is_file():raise CoreError('远控传输尚未准备好',503,'relay_unavailable')
        key=self.directory/'host-key'
        if not key.exists():
            process=await asyncio.create_subprocess_exec(str(self.binary),'server','--keygen',str(key),
                stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
            if await process.wait()!=0:raise CoreError('远控密钥初始化失败',503,'relay_unavailable')
            key.chmod(0o600)
        port=free_port()
        with self.gateway.store.db() as db:
            reserved={item[0] for item in db.execute('SELECT remote_port FROM natsum_devices')}
        while port in reserved:port=free_port()
        process=await asyncio.create_subprocess_exec(str(self.binary),'server','--host','127.0.0.1',
            '--port',str(port),'--reverse','--authfile',str(self.auth_path(row['id'])),'--keyfile',str(key),
            '--keepalive','20s',stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.PIPE,
            # AUTH would add a wildcard user beside --authfile. Only this
            # device's exact reverse-port ACL may authenticate this child.
            env={key:value for key,value in os.environ.items() if key!='AUTH'})
        channel={'process':process,'port':port,'fingerprint':None,'websockets':set()}
        async def read_logs():
            # Only retain the public host-key fingerprint; transport logs never
            # become account/device metadata or website responses.
            async for line in process.stderr:
                match=re.search(rb'Fingerprint\s+([A-Za-z0-9+/]{43}=)',line)
                if match:channel['fingerprint']=match[1].decode('ascii')
        channel['reader']=asyncio.create_task(read_logs())
        self.channels[row['id']]=channel
        for _ in range(60):
            if process.returncode is not None:break
            if channel['fingerprint']:
                try:
                    reader,writer=await asyncio.open_connection('127.0.0.1',port)
                    writer.close();await writer.wait_closed();return channel
                except OSError:pass
            await asyncio.sleep(.05)
        await self.disconnect(row['id'])
        raise CoreError('远控传输启动失败',503,'relay_unavailable')

    async def register(self,session,user,payload):
        install_id=payload.get('installId');name=payload.get('name','Natsum');local_port=payload.get('localPort')
        built_in=payload.get('transport')==link.PROTOCOL
        if (not isinstance(install_id,str) or not INSTALL.fullmatch(install_id) or
                not isinstance(name,str) or not 1<=len(name.strip())<=80 or
                type(local_port) is not int or not 1<=local_port<=65535):
            raise CoreError('设备名称、标识或端口无效',422,'invalid_device')
        async with self.lock:
            with self.gateway.store.db() as db:
                previous=db.execute('SELECT * FROM natsum_devices WHERE user_id=? AND install_id=?',
                                    (int(user['id']),install_id)).fetchone()
                if not previous and db.execute('SELECT COUNT(*) FROM natsum_devices WHERE user_id=?',(int(user['id']),)).fetchone()[0]>=12:
                    raise CoreError('最多绑定 12 台设备，请先移除旧设备',409,'device_limit')
                device_id=previous['id'] if previous else uuid4().hex
                remote_port=previous['remote_port'] if previous else free_port()
                while not previous and db.execute('SELECT 1 FROM natsum_devices WHERE remote_port=?',(remote_port,)).fetchone():
                    remote_port=free_port()
            await self.disconnect(device_id)
            if not self.gateway.store.session_by_hash(session['sid']):
                raise CoreError('请重新登录',401,'unauthorized')
            auth=device_id+':'+secrets.token_urlsafe(32)
            path=self.auth_path(device_id);temporary=path.with_suffix('.tmp')
            descriptor=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
            with os.fdopen(descriptor,'w') as stream:json.dump({auth:[] if built_in else [r'^R:127\.0\.0\.1:'+str(remote_port)+'$']},stream)
            os.replace(temporary,path)
            with self.gateway.store.db() as db:
                db.execute('''INSERT INTO natsum_devices VALUES (?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(user_id,install_id) DO UPDATE SET name=excluded.name,
                    local_port=excluded.local_port,session_sid=excluded.session_sid,enabled=1,updated_at=excluded.updated_at''',
                    (device_id,int(user['id']),install_id,name.strip(),local_port,remote_port,session['sid'],1,time.time()))
            row=self.row(device_id)
            if built_in:
                return {'deviceId':device_id,'auth':auth,'transport':link.PROTOCOL,'revision':str(row['updated_at']),
                        'pocketUrl':'/natsum/devices/'+device_id+'/'}
            channel=await self.ensure(row)
        return {'deviceId':device_id,'auth':auth,'serverUrl':self.public_origin+'/api/harness/tunnel/'+device_id,
                'remotePort':remote_port,'localPort':local_port,'serverFingerprint':channel['fingerprint'],
                'pocketUrl':'/natsum/devices/'+device_id+'/'}

    async def probe(self,row):
        try:
            origin='http://127.0.0.1:'+str(row['local_port'])
            # A loopback connect is cheap, but the workspace response crosses
            # the member's public tunnel. Stay below the portal's 9s deadline.
            async with httpx.AsyncClient(timeout=httpx.Timeout(4.0,connect=1.5),trust_env=False,
                                         transport=self.transport(row)) as client:
                response=await client.post('http://127.0.0.1:'+str(row['remote_port'])+'/natsum-files/v1/workspace/info',
                    json={},headers={'Host':origin[7:],'Origin':origin,'X-Natsum-Remote-Auth':self.auth(row)})
                data=response.json() if response.is_success else None
                return (isinstance(data,dict) and isinstance(data.get('value'),dict)
                        and isinstance(data['value'].get('root'),str))
        except (OSError,httpx.HTTPError,ValueError,CoreError):return False

    async def tunnel(self,ws,device_id):
        remote=None;channel=None
        try:
            row=self.row(device_id)
            if not row or self.uses_link(row) or ws.headers.get('origin') or ws.scope.get('query_string'):
                await ws.close(code=1008);return
            await self.active_account(row)
            now=time.monotonic();attempts=[t for t in self.attempts.get(device_id,[]) if t>now-60]
            if len(attempts)>=20:await ws.close(code=1013);return
            self.attempts[device_id]=[*attempts,now]
            async with self.lock:
                self.check_binding(row)
                channel=await self.ensure(row)
            if len(channel['websockets'])>=4:await ws.close(code=1013);return
            remote=await connect('ws://127.0.0.1:'+str(channel['port'])+'/',subprotocols=['chisel-v3'],
                                 proxy=None,compression=None,max_size=524288,open_timeout=5)
            if self.channels.get(device_id) is not channel:return
            self.check_binding(row)
            await ws.accept(subprotocol=remote.subprotocol)
            channel['websockets'].add(ws)
            async def uplink():
                while True:
                    frame=await ws.receive()
                    if frame['type']=='websocket.disconnect':return
                    if frame.get('bytes') is None:return
                    if len(frame['bytes'])>524288:return
                    await remote.send(frame['bytes'])
            async def downlink():
                async for frame in remote:
                    if not isinstance(frame,bytes):return
                    await ws.send_bytes(frame)
            async def recheck():
                while True:
                    await asyncio.sleep(10)
                    current=self.row(device_id)
                    if current!=row:return
                    await self.active_account(current)
            tasks=[asyncio.create_task(fn()) for fn in (uplink,downlink,recheck)]
            try:
                done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                for task in done:task.result()
            finally:
                for task in tasks:task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
        except (CoreError,OSError,WebSocketException,WebSocketDisconnect,RuntimeError):pass
        finally:
            if channel:channel['websockets'].discard(ws)
            if remote:await remote.close()
            try:await ws.close(code=1008)
            except (WebSocketDisconnect,RuntimeError,OSError):pass


def _build_stamp(frontend):
    entry=frontend/'natsum.html'
    stat=entry.stat()
    return stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns


# Only shipped modules with fixed paths. Neither desktop extension paths nor
# member-uploaded files participate in the website's static asset lookup.
_BUNDLED_DUMPS = re.compile(r'/assets/dumps/(?:runtime|environment|bootstrap|kernel|carriers|plugins)\.js\Z')
_BUNDLED_REACT = re.compile(r'/assets/dumps/plugins/@dumps/dumps-client-ui-react/client\.'
                             r'(?:react|react-jsx-runtime|react-dom|react-dom-client|react-virtual|rolldown-runtime)\.js\Z')
_BUNDLED_WORKER = re.compile(r'/assets/(?:diffs\.worker|wasm)-[A-Za-z0-9_-]{8,}\.js\Z')


def _matching_modules(frontend, payload):
    # 只复用站点自己构建的公开脚本和样式。设备的 HTML 不写入缓存，也不能指定站点文件路径。
    try:
        stamp=_build_stamp(frontend)
        if stamp[2]!=len(payload) or stamp[2]>1024*1024:return None
        entry=(frontend/'natsum.html').read_bytes()
        if entry!=payload or _build_stamp(frontend)!=stamp:return None
        urls=re.findall(rb"""(?:src|href)=["']\.?(/assets/[A-Za-z0-9_.-]+\.(?:js|css))["']""",entry)
        modules=dict.fromkeys(url.decode('ascii') for url in urls)
        for url,digest in re.findall(rb'<meta name="natsum-module" content="(/assets/[a-zA-Z0-9_@./-]+) ([0-9a-f]{64})">',entry):
            path=url.decode('ascii')
            if _BUNDLED_DUMPS.fullmatch(path) or _BUNDLED_REACT.fullmatch(path) or _BUNDLED_WORKER.fullmatch(path):
                modules[path]=digest.decode('ascii')
        return stamp,modules
    except OSError:return None


def _release_module(frontend, stamp, path, digest=None):
    dumps=_BUNDLED_DUMPS.fullmatch(path) or _BUNDLED_REACT.fullmatch(path)
    if dumps and not digest:return None
    if not dumps and not re.fullmatch(r'/assets/[A-Za-z0-9_.-]+\.(?:js|css)',path):return None
    try:
        if _build_stamp(frontend)!=stamp:return None
        with ExitStack() as stack:
            flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
            parent=os.open(frontend/'assets',flags)
            stack.callback(os.close,parent)
            parts=path.removeprefix('/assets/').split('/')
            for component in parts[:-1]:
                parent=os.open(component,flags,dir_fd=parent)
                stack.callback(os.close,parent)
            fd=os.open(parts[-1],os.O_RDONLY|os.O_NOFOLLOW,dir_fd=parent)
            with os.fdopen(fd,'rb') as stream:
                limit=32*1024*1024
                if os.fstat(fd).st_size>limit:return None
                data=stream.read(limit+1)
            if len(data)>limit or (digest and hashlib.sha256(data).hexdigest()!=digest):return None
        if _build_stamp(frontend)==stamp:return data
    except OSError:pass
    return None


class OwnedDevicePocket(PocketMount):
    def __init__(self,app,gateway,relay,device):
        self.relay,self.device=relay,device
        super().__init__(app,gateway,mount='/natsum/devices/'+device['id'],product='Natsum',
                         upstream='http://127.0.0.1:'+str(device['remote_port']),
                         native_origin='http://127.0.0.1:'+str(device['local_port']),member_access=True,
                         transport=relay.transport(device))

    async def authorize(self,request):
        await self.relay.owned(request,self.device['id'])
        self.relay.check_binding(self.device)

    async def recheck_native(self,request,elapsed):
        if elapsed>=self.recheck:await self.authorize(request)
        else:self.relay.check_binding(self.device,request)

    async def plugin_events(self,request,client,result,*,keepalive=True):
        # Authentication heartbeats alone can miss logout between two frames.
        # This read-only connection is local to the stream. Each SELECT sees
        # the latest committed grant without taking Store's lock across I/O.
        events=super().plugin_events(request,client,result,keepalive=keepalive)
        uri=self.gateway.store.path.resolve().as_uri()+'?mode=ro'
        async with aclosing(events):
            with closing(sqlite3.connect(uri,uri=True)) as db:
                async for chunk in events:
                    row=self.device
                    valid=db.execute('''SELECT 1 FROM natsum_devices d
                        JOIN sessions host ON host.sid=d.session_sid AND host.user_id=d.user_id
                        JOIN sessions phone ON phone.sid=? AND phone.user_id=d.user_id
                        WHERE d.id=? AND d.enabled=1 AND d.user_id=? AND d.updated_at=?
                          AND d.session_sid=? AND min(host.expires,phone.expires)>?''',
                        (request.state.pocket_phone_sid,row['id'],row['user_id'],row['updated_at'],
                         row['session_sid'],time.time())).fetchone()
                    if not valid:return
                    yield chunk

    def module_cache(self):
        peer=self.relay.links.get(self.device['id'])
        if peer is not None:
            if peer.row!=self.device or peer.finished:return None
            return peer.module_cache
        return self.relay.channels.get(self.device['id'])

    async def remember_document(self,payload):
        channel=self.module_cache()
        if channel is not None:
            channel['frontend']=await asyncio.to_thread(_matching_modules,self.relay.frontend,payload)

    async def matched_asset(self,request,path):
        # 先做当前网站登录、设备归属和桌面登录校验。只对本次隧道且入口字节完全一致的版本生效。
        channel=self.module_cache()
        matched=channel and channel.get('frontend')
        if not matched or path not in matched[1]:return None
        self.relay.auth(self.device)
        digest=matched[1][path]
        if _BUNDLED_REACT.fullmatch(path) and request.url.query:
            # React chunks share the revision declared by the original Dumps bootstrap.
            manifest='/assets/dumps/bootstrap.js'
            expected=matched[1].get(manifest)
            if not expected or not re.fullmatch(r'rev=[0-9a-f]{64}',request.url.query):return None
            boot=await asyncio.to_thread(_release_module,self.relay.frontend,matched[0],manifest,expected)
            marker=b'@dumps/dumps-client-ui-react/client.js&'+request.url.query.encode('ascii')+b'"'
            if not boot or marker not in boot:return None
        data=await asyncio.to_thread(_release_module,self.relay.frontend,matched[0],path,digest)
        if data is None or self.relay.channels.get(self.device['id']) is not channel:return None
        self.relay.check_binding(self.device,request)
        mime='text/css' if path.endswith('.css') else 'text/javascript'
        tag=f'W/"{digest}"' if digest else versioned_code_tag(path,'',{'content-type':mime})
        if not tag:return None
        headers,unchanged=code_cache(request,tag,'matched-frontend')
        if unchanged:return Response(status_code=304,headers=headers)
        return Response(data,media_type=mime,headers=headers)

    async def authorize_public_content(self,request):
        # Keep the URL's exact device binding for opaque sandbox subresources.
        # This route never falls back to the administrator's local instance.
        await self.relay.active_account(self.device)

    def native_headers(self,request):
        return {'cookie':'','X-Natsum-Remote-Auth':self.relay.auth(self.device),
                'X-Natsum-Client-Mode':'web-remote-replayable'}

    async def http(self,request,path):
        if path=='/pocket-status':
            await self.authorize(request)
            ready=await self.relay.probe(self.device)
            self.relay.check_binding(self.device,request)
            return JSONResponse({'desktop':'reachable' if ready else 'unreachable'})
        if path and any(path.endswith('/auth/'+name) for name in ('login','register','setup','logout')):
            await self.authorize(request)
            return JSONResponse({'error':{'code':'device_account_bound','message':'设备由当前账号绑定，请在 Natsum 本机更换账号'}},403)
        return await super().http(request,path)


class AdminLocalPocket(PocketMount):
    def __init__(self,*args,**kwargs):
        # The entry document accepts a website login for either account type.
        # Only the administrator may fetch anything from the local desktop.
        super().__init__(*args,**{**kwargs,'member_access':True})

    async def http(self,request,path):
        if (path in ('','/','/index.html') and request.method=='GET'
                and 'text/html' in request.headers.get('accept','')
                and request.headers.get('host')==HOST
                and request.headers.get('x-forwarded-proto')!='http'):
            _,user=await self.gateway.member(request)
            if int(user['id'])!=1:
                with self.gateway.store.db() as db:
                    rows=[dict(row) for row in db.execute(
                        '''SELECT d.* FROM natsum_devices d JOIN sessions s
                           ON s.sid=d.session_sid AND s.user_id=d.user_id
                           WHERE d.user_id=? AND d.enabled=1 AND s.expires>? LIMIT 2''',
                        (int(user['id']),time.time()))]
                location='/#natsum-devices'
                if len(rows)==1:
                    device=rows[0]
                    try:
                        await self.gateway.natsum_devices.active_account(device)
                        if await self.gateway.natsum_devices.probe(device):
                            self.gateway.natsum_devices.check_binding(device,request)
                            location='/natsum/devices/'+device['id']+'/'
                    except (CoreError,OSError,TimeoutError,httpx.HTTPError):
                        pass
                return RedirectResponse(location,303,headers={'Cache-Control':'no-store'})
        return await super().http(request,path)

    def native_headers(self,request):
        token=request.cookies.get(SITE_COOKIE,'')
        pairs=[SITE_COOKIE+'='+token] if re.fullmatch(r'[A-Za-z0-9_-]{43}',token) else []
        native=request.cookies.get('natsum_deeksuck_session','')
        if COOKIE_VALUE.fullmatch(native):pairs.append('natsum_deeksuck_session='+native)
        return {'cookie':'; '.join(pairs), 'X-Natsum-Client-Mode':'web-remote-replayable'}

    def mount_cookie(self,value):
        # Only the local Natsum identity travels back, isolated to the admin
        # portal. It cannot overwrite the site's login or any device identity.
        return mounted_cookie(value,self.mount,re.compile(r'natsum_deeksuck_session\Z'))


class DevicePocketRouter:
    def __init__(self,app,gateway,relay):self.app,self.gateway,self.relay=app,gateway,relay
    async def __call__(self,scope,receive,send):
        match=re.match(r'^/natsum/devices/([a-f0-9]{32})(?:/|$)',scope.get('path',''))
        if scope['type'] not in {'http','websocket'} or not match:return await self.app(scope,receive,send)
        row=self.relay.row(match[1])
        if not row:
            if scope['type']=='websocket':return await WebSocket(scope,receive,send).close(code=1008)
            return await JSONResponse({'error':{'code':'device_not_found','message':'设备不存在'}},404)(scope,receive,send)
        return await OwnedDevicePocket(self.app,self.gateway,self.relay,row)(scope,receive,send)


def register_device_routes(app,gateway):
    relay=DeviceRelay(gateway);gateway.natsum_devices=relay
    @app.get('/api/harness/desktop-status')
    async def desktop_status(request:Request):
        # The desktop signs in to the local gateway. Keep the browser mount's
        # public Host/Origin checks unchanged and never forward account cookies.
        _,user=await gateway.member(request)
        if int(user['id'])!=1 or int(user.get('role',0))<10:
            raise CoreError('仅站点管理员 ID 1 可以访问',403,'forbidden')
        upstream=os.environ.get('DEEKSUCK_NATSUM_UPSTREAM','http://127.0.0.1:5279')
        ready=False
        if upstream.rstrip('/')=='http://127.0.0.1:5279':
            try:
                async with httpx.AsyncClient(trust_env=False,timeout=2) as client:
                    result=await client.get('http://127.0.0.1:5279/healthz')
                    ready=result.is_success and result.json().get('ok') is True
            except (httpx.HTTPError,ValueError,AttributeError):
                pass
        return {'desktop':'reachable' if ready else 'unreachable'}
    @app.get('/api/harness/devices')
    async def devices(request:Request):
        _session,user=await gateway.member(request)
        with gateway.store.db() as db:rows=[dict(row) for row in db.execute('SELECT * FROM natsum_devices WHERE user_id=? ORDER BY updated_at DESC',(int(user['id']),))]
        async def describe(row):
            alive=False
            try:await relay.active_account(row);alive=await relay.probe(row)
            except CoreError:pass
            return {'deviceId':row['id'],'name':row['name'],'enabled':bool(row['enabled']),
                    'online':alive,'updatedAt':row['updated_at'],'pocketUrl':'/natsum/devices/'+row['id']+'/'}
        descriptions=await asyncio.gather(*(describe(row) for row in rows))
        if not gateway.store.session_by_hash(_session['sid']):
            raise CoreError('请重新登录',401,'unauthorized')
        # A concurrent disable/remove must win over an earlier slow probe.
        devices=[]
        for row,description in zip(rows,descriptions):
            current=relay.row(row['id'])
            if not current or current['user_id']!=row['user_id']:continue
            if current!=row:
                description.update(name=current['name'],enabled=bool(current['enabled']),
                                   updatedAt=current['updated_at'],online=False)
            elif description['online'] and not gateway.store.session_by_hash(row['session_sid']):
                description['online']=False
            devices.append(description)
        return {'devices':devices}
    @app.post('/api/harness/devices/register')
    async def register(request:Request):
        session,user=await gateway.member(request)
        from .server import body
        return await relay.register(session,user,await body(request))
    @app.post('/api/harness/devices/{device_id}/{action}')
    async def change(device_id:str,action:str,request:Request):
        session,user=await gateway.member(request)
        # A replaced desktop can finish shutting down after the new registration.
        # The phone can always revoke the current device using its own CSRF grant.
        raw=await request.body()
        if len(raw)>2048:raise CoreError('请求过大',413,'request_too_large')
        try:payload=json.loads(raw) if raw else {}
        except (TypeError,ValueError):raise CoreError('操作无效',400,'invalid_action')
        if not isinstance(payload,dict):raise CoreError('操作无效',400,'invalid_action')
        # Serialize with register() through shutdown and credential cleanup.
        async with relay.lock:
            if not gateway.store.session_by_hash(session['sid']):
                raise CoreError('请重新登录',401,'unauthorized')
            row=relay.row(device_id)
            if not row or row['user_id']!=int(user['id']):raise CoreError('设备不存在',404,'device_not_found')
            if action not in {'disable','revoke'}:raise CoreError('操作不存在',404,'not_found')
            if 'revision' in payload and payload['revision']!=str(row['updated_at']):
                raise CoreError('设备已重新连接',409,'device_reconnected')
            with gateway.store.db() as db:
                if action=='revoke':db.execute('DELETE FROM natsum_devices WHERE id=?',(device_id,))
                else:db.execute('UPDATE natsum_devices SET enabled=0 WHERE id=?',(device_id,))
            await relay.disconnect(device_id)
            if action=='revoke':relay.auth_path(device_id).unlink(missing_ok=True)
        return {'deviceId':device_id,'enabled':False,'revoked':action=='revoke'}
    @app.websocket('/api/harness/pocket/{device_id}')
    async def pocket_link(ws:WebSocket,device_id:str):await link.serve_device(relay,ws,device_id)
    @app.websocket('/api/harness/tunnel/{device_id}')
    async def tunnel(ws:WebSocket,device_id:str):await relay.tunnel(ws,device_id)
    return relay
