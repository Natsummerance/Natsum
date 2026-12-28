"""Bind a signed-in Natsum to its DeekSuck owner's native Pocket portal.

Use the bundled WebSocket client and existing Pocket endpoints. A legacy
site can still negotiate the older relay during its rolling upgrade.
"""
import json
import hmac
import os
import host_fs as fs
from pathlib import Path
import secrets
import socket
import subprocess
import host_process
from host_platform import node_executable
import threading
from urllib.parse import urlsplit
from deeksuck_auth import AuthError
from omlx import ModelError

ROOT=Path(__file__).resolve().parents[2]


class RemoteBinding:
    def __init__(self,server):
        self.server=server
        self.lock=threading.RLock()
        # Serialize owner/provider changes, but keep status and authorization
        # responsive while an old Chisel process or device is being stopped.
        self.lifecycle=threading.RLock()
        self.register_lock=threading.Lock()
        self.process=None
        self.generation=0
        self.owner=None
        self.token=None
        self.account=None
        self.registration=None
        self.manually_disabled=False
        self.info={'enabled':False,'online':False,'deviceName':socket.gethostname(),'reason':'登录并选用 DeekSuck 模型后自动连接同账号 Pocket'}

    def local_admin(self,account,row):
        # DeekSuck 的 AdminLocalPocket 已直接挂载同机 5279。只有该站点的本机实例走此入口。
        user=(row or {}).get('user',{})
        return (user.get('role')=='admin' and user.get('id')==1
                and self.server.server_port==5279 and urlsplit(account.origin()).hostname in ('localhost','127.0.0.1','::1'))

    def state(self,account,token):
        row=account._get(token) if account else None
        with self.lock:
            if self.owner and (not row or row['user']['id']!=self.owner['id']):
                return {'enabled':False,'online':False,'deviceName':self.info['deviceName'],'reason':'当前账号未绑定此实例'}
            return {**self.info,**({'owner':dict(self.owner)} if self.owner else {})}

    def call(self,params,account,token):
        if not isinstance(params,dict) or set(params)-{'op','provider','model'}:
            raise ModelError(400,'invalid_remote','远控设置参数无效')
        op=params.get('op','status')
        row=account._get(token) if account else None
        if self.local_admin(account,row):
            if op not in ('status','selection'):
                raise ModelError(409,'direct_admin_mount','管理员入口由本站直接挂载')
            online=False
            try:
                result,_=account._request('GET','/api/harness/desktop-status',site_cookie=row['site_cookie'])
                online=result.get('desktop')=='reachable'
            except AuthError:pass
            return {'enabled':True,'online':online,'direct':True,'pocketUrl':'/natsum/',
                    'deviceName':self.info['deviceName'],'reason':None if online else '本站暂时无法连接本机工作区'}
        if op=='status':return self.state(account,token)
        with self.lifecycle:
            return self._change(op,params,account,token)

    def _change(self,op,params,account,token):
        row=account._get(token) if account else None
        # 未登录账号时 selection 只记录偏好并返回禁用态，不再 401 刷屏；
        # 只有显式 enable 才要求账号。
        if not row and op=='selection':
            # 另一个未登录窗口不能撤销已绑定窗口的设备。
            return self.state(account,token)
        if not row:raise ModelError(401,'account_required','请先登录 DeekSuck 账号')
        if self.owner and self.owner['id']!=row['user']['id']:
            raise ModelError(403,'remote_owner_mismatch','请先在本机退出原绑定账号')
        if op=='disable':
            self.manually_disabled=True
            self.stop(revoke=True)
            return self.state(account,token)
        if op not in ('selection','enable') or params.get('provider') not in ('DeekSuck','oMLX',None):
            raise ModelError(400,'invalid_remote','远控设置操作无效')
        if params.get('provider')!='DeekSuck':
            if op=='enable':raise ModelError(409,'provider_required','请先选用 DeekSuck 模型')
            if self.token==token and self.info.get('enabled'):self.stop(revoke=True)
            return self.state(account,token)
        if op=='enable':self.manually_disabled=False
        self.ensure(account,token)
        return self.state(account,token)

    def ensure(self,account,token):
        with self.lifecycle:
            row=account._get(token) if account else None
            if not row or self.local_admin(account,row):return
            with self.lock:
                if self.manually_disabled:return
                # Delayed model requests cannot take the device from another owner.
                if self.owner and self.owner['id']!=row['user']['id']:return
                if self.token==token and self.owner and self.owner['id']==row['user']['id'] and self.info.get('enabled'):
                    return
            self.stop(revoke=True)
            with self.lock:
                self.generation+=1;generation=self.generation
                self.owner={k:row['user'][k] for k in ('id','username')}
                self.token=token
                self.account=account
                self.info.update(enabled=True,online=False,reason='正在建立同账号远控连接')
            threading.Thread(target=self._connect,args=(account,token,row,generation),daemon=True).start()

    def _install_id(self):
        root=Path(self.server.data_root or ROOT/'runtime')/'remote'
        root.mkdir(parents=True,exist_ok=True,mode=0o700)
        path=root/'install-id'
        try:
            descriptor=fs.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|fs.O_NOFOLLOW,0o600)
        except FileExistsError:
            if not fs.private_file(path):raise ValueError('Invalid installation identity permissions')
            return path.read_text().strip()
        identity=secrets.token_urlsafe(24)
        with os.fdopen(descriptor,'w') as stream:stream.write(identity+'\n')
        return identity

    @staticmethod
    def _revoke(account,row,data):
        target={'revision':data['revision']} if 'revision' in data else {}
        try:account._request('POST','/api/harness/devices/'+data['deviceId']+'/disable',target,site_cookie=row['site_cookie'],csrf=row['csrf'])
        except AuthError:pass

    def _open_tunnel(self,account,token,row,generation):
        with self.lock:
            if generation!=self.generation:return None
        registration=None
        published=False
        try:
            registration,_=account._request('POST','/api/harness/devices/register',
                {'installId':self._install_id(),'name':self.info['deviceName'],'localPort':self.server.server_port,
                 'transport':'natsum-pocket-v1'},
                site_cookie=row['site_cookie'],csrf=row['csrf'])
            embedded=registration.get('transport')=='natsum-pocket-v1'
            site=urlsplit(account.origin())
            server_url=account.origin() if embedded else registration['serverUrl']
            parsed=urlsplit(server_url)
            if parsed.scheme not in ('https','http') or not parsed.netloc:
                raise ValueError('Remote tunnel must belong to the signed-in DeekSuck origin')
            if (parsed.scheme,parsed.netloc)!=(site.scheme,site.netloc):
                # 站点可能声明公网身份（如 https://ai.iphone5.cn），而本机经回环代理登录；
                # 隧道端点按登录站点的主机重建，仍属于发起注册、已登录的那个站点。
                server_url=site.scheme+'://'+site.netloc+parsed.path
            if not embedded:
                port=registration['remotePort']
                if type(port) is not int or not 1<=port<=65535:raise ValueError('Invalid reverse port')
                binary=Path(os.environ.get('NATSUM_CHISEL_BINARY',ROOT/'runtime/deps/chisel'/('chisel.exe' if fs.WINDOWS else 'chisel')))
                if not binary.is_file():raise ModelError(503,'remote_upgrade_required','请更新 DeekSuck 远控服务')
            with self.lock:
                # A stop or login change must not race between the generation
                # check and publishing an old tunnel to a new account.
                if generation!=self.generation:return None
                current=account._get(token)
                if not current or current['user']['id']!=row['user']['id']:
                    raise ModelError(401,'account_required','登录已失效，请重新登录 DeekSuck')
                device=registration['deviceId']
                url='/natsum/devices/'+device+'/'
                env={k:v for k,v in os.environ.items() if k in ('PATH','LANG','HOME','TMPDIR','SSL_CERT_FILE','SSL_CERT_DIR')}
                if embedded:
                    command=[node_executable(),str(Path(__file__).with_name('pocket-link.mjs'))]
                else:
                    env['AUTH']=registration['auth']
                    command=[str(binary),'client','--keepalive','20s']
                    if isinstance(registration.get('serverFingerprint'),str):command.extend(['--fingerprint',registration['serverFingerprint']])
                    command.extend([server_url,f'R:127.0.0.1:{port}:127.0.0.1:{self.server.server_port}'])
                self.process=host_process.spawn(command,env=env,stdin=subprocess.PIPE if embedded else subprocess.DEVNULL,
                                              stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True,start_new_session=True)
                if embedded:
                    with self.process.stdin as pipe:
                        json.dump(dict(origin=site.scheme+'://'+site.netloc,id=device,
                                       port=self.server.server_port,pid=os.getpid(),auth=registration['auth']),pipe)
                self.registration=(account,row,registration)
                self.info.update(deviceId=device,pocketUrl=url,reason='正在连接 DeekSuck Pocket')
                published=True
                return self.process
        finally:
            if not published and isinstance(registration,dict) and isinstance(registration.get('deviceId'),str):
                self._revoke(account,row,registration)

    def _connect(self,account,token,row,generation):
        try:
            # Registrations for the same installation reuse a device ID.
            # Finish an obsolete registration and its disable before starting
            # another one, otherwise its late disable kills the new tunnel.
            with self.register_lock:
                process=self._open_tunnel(account,token,row,generation)
            if process is None:return
            with process.stderr:
                for line in process.stderr:
                    with self.lock:
                        if generation!=self.generation:break
                        if 'Connected' in line:self.info.update(online=True,reason=None)
                        elif 'Disconnected' in line or 'Connection error' in line:self.info.update(online=False,reason='连接中断，正在重连')
            process.wait()
            reason='远控连接已结束，可重新启用'
        except Exception as error:
            reason=error.message if isinstance(error,(ModelError,AuthError)) else '远控连接未建立，请检查 DeekSuck 服务状态'
        # Only the still-current worker can retire a failed tunnel. An explicit
        # stop or a new owner has already taken care of its registration.
        with self.lifecycle:
            if generation!=self.generation:return
            self.stop(revoke=True)
            with self.lock:self.info.update(reason=reason,failed=True)

    def stop(self,*,revoke=False,if_expired=False):
        with self.lifecycle:
            self._stop(revoke,if_expired)

    def _stop(self,revoke,if_expired):
        with self.lock:
            if if_expired:
                # A window or a newly opened workspace can have no desktop
                # cookie while the device owner is still authenticated.
                if not self.owner or not self.info.get('enabled'):return
                bound=self.account._get(self.token) if self.account else None
                if bound and bound['user']['id']==self.owner['id']:return
            self.generation+=1
            process=self.process;self.process=None
            registration=self.registration;self.registration=None
            self.info.pop('pocketUrl',None)
            self.info.pop('failed',None)
            self.info.pop('deviceId',None)
            self.info.update(enabled=False,online=False,reason='远控已停用' if self.manually_disabled else '远控已断开，登录 DeekSuck 后自动重连')
        if process and process.poll() is None:
            process.terminate()
            try:process.wait(timeout=4)
            except subprocess.TimeoutExpired:process.kill();process.wait()
        if revoke and registration:self._revoke(*registration)

    def logout(self,token):
        with self.lifecycle:
            row=self.account._get(token) if self.account else None
            if token==self.token or row and self.owner and row['user']['id']==self.owner['id']:
                self.stop(revoke=True)
                with self.lock:
                    self.owner=None;self.token=None;self.account=None;self.manually_disabled=False
                    self.info.pop('deviceId',None)

    def authorize(self,value):
        if not isinstance(value,str):return None
        with self.lock:
            if not self.registration or not self.info.get('enabled'):return None
            account,registered,registration=self.registration
            if not hmac.compare_digest(value.encode(),registration['auth'].encode()):return None
            current=account._get(self.token)
            if not self.owner or not current or account is not self.account:return None
            if not (registered['user']['id']==self.owner['id']==current['user']['id']):return None
            return self.token
