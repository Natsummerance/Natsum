"""Expose the retained Gloom local services through Natsum's owned worker."""
import os
import json
import re
import sys
from pathlib import Path
from uuid import uuid4
from service_worker import ServiceWorker
from omlx import ModelError
from host_operations import ELECTRON_WORKER_METHODS
_CURRENT_ACCOUNT = object()

def workspace_features(server):
    """Replace a stopped worker for the next request. Never replay a submitted command."""
    with server.local_features_lock:
        worker = server.local_features
        if isinstance(worker, LocalFeatures) and not worker.closing and (
                worker.broken or worker.process.poll() is not None):
            worker.close()
            worker = server.local_features = None
        if worker is None:
            worker = server.local_features = LocalFeatures(
                server.workspace.root, server.data_root, server.origin, server.feature_account)
        return worker


def kernel_hooks(server, executor, preferences, *, continued=False):
    """Resolve only user-enabled hooks after the actual engine is known."""
    if executor != 'claude' or preferences.get('gloom.hooksEnabled') is False:
        return {}
    settings=workspace_features(server).call({'service':'hooks','method':'nativeSettings'})
    if continued:
        # Resuming an existing conversation must not replay a startup action.
        settings.pop('SessionStart', None)
    return settings


class LocalFeatures(ServiceWorker):
    def __init__(self,workspace,profile,origin=None,account_context=None):
        root=Path(__file__).resolve().parents[2]
        profile=Path(profile)/"features"
        profile.mkdir(parents=True,exist_ok=True,mode=0o700)
        env={k:v for k,v in os.environ.items() if k in ("PATH","LANG","TMPDIR","DISPLAY","WAYLAND_DISPLAY","XDG_RUNTIME_DIR","DBUS_SESSION_BUS_ADDRESS","WSL_DISTRO_NAME","NATSUM_VOICE_STUDIO_ORIGIN","SSH_AUTH_SOCK","GIT_SSH","GIT_SSH_COMMAND","GNUPGHOME",
                                                        "NATSUM_GIT","NATSUM_NODE","SHELL","GIT_EXEC_PATH","GIT_TEMPLATE_DIR",
                                                        "SSL_CERT_FILE","SSL_CERT_DIR","GIT_SSL_CAINFO","NODE_EXTRA_CA_CERTS")}
        # 系统文件入口可直接复用当前应用的解释器，无需用户安装 Python 或配置 PATH。
        env['NATSUM_PYTHON']=sys.executable
        if env.get('NATSUM_GIT'):
            env['GLOOM_GIT_BINARY']=env['NATSUM_GIT']
        # ESM imports run before services-jsonl can set HOME. Give them the
        # owned profile up front, even for Linux users without a passwd entry.
        env.update(HOME=str(profile),NATSUM_AUX_ROOT=str(profile),GLOOM_DATA_BASE_DIR=str(profile),
                   NATSUM_WORKSPACE_ROOT=workspace,NATSUM_SYSTEM_HOME=str(Path.home()))
        # 任务列表/分组 RPC 会带历史工作区路径；ownedPath 默认只认活动工作区＋profile＋
        # 已注册项目，历史工作区会整批 400。把 history 库里有会话的工作区一并交给 worker。
        import sqlite3 as _sqlite3
        _extra=[]
        _db=Path(profile).parent/'natsum.sqlite'
        if _db.is_file():
            try:
                _conn=_sqlite3.connect('file:'+str(_db)+'?mode=ro',uri=True,timeout=5)
                _extra=[row[0] for row in _conn.execute('SELECT DISTINCT workspace FROM sessions WHERE workspace IS NOT NULL') if row[0]]
                _conn.close()
            except Exception:
                _extra=[]
        if _extra:
            env['NATSUM_EXTRA_OWNED_ROOTS']='\n'.join(_extra)
        env['NATSUM_APP_VERSION']=json.loads((root/'backend/natsum-version.json').read_text())['version']
        env['GIT_CONFIG_GLOBAL']=os.environ.get('GIT_CONFIG_GLOBAL',str(Path.home()/'.gitconfig'))
        if origin:env["NATSUM_LOCAL_ORIGIN"]=origin
        context_owner = getattr(account_context, '__self__', None)
        host_owner = getattr(context_owner, 'owner', context_owner)
        capability = getattr(context_owner, 'internal_capability', None)
        if capability:env['NATSUM_LOCAL_CAPABILITY'] = capability
        if host_owner is not None:
            env['NATSUM_OWNER_PID']=str(os.getpid())
            env['NATSUM_HOST_OWNER']='1' if workspace==host_owner.workspace.root else '0'
        self.account_context=account_context or (lambda:None)
        super().__init__("本地功能",root/"backend/natsum-core/src/services-jsonl.mjs",workspace,env=env)
        self.refresh_account()

    def refresh_account(self):
        return self.exchange({'id':str(uuid4()),'op':'account','account':self.account_context()})
    def call(self,params,*,account=_CURRENT_ACCOUNT,client_mode='desktop-continuous'):
        if (not isinstance(params,dict) or set(params)-{"service","method","args","executor"}
            or not isinstance(params.get("service"),str)
            or re.fullmatch(r'[a-z][A-Za-z0-9]{0,63}',params['service']) is None
            or not isinstance(params.get("method"),str)
            or not isinstance(params.get("args",[]),list)):
            raise ModelError(400,"invalid_local_service","本地功能参数无效")
        if client_mode not in ('desktop-continuous','web-remote-replayable'):
            raise ModelError(400, 'invalid_client_mode', '客户端模式无效')
        return self.exchange({"id":str(uuid4()),"op":"dispatch","account":self.account_context() if account is _CURRENT_ACCOUNT else account,'clientMode':client_mode,**params})

    def provider_call(self, method, *args):
        if method not in ('listRoutes', 'resolveRoute', 'mapRequest'):
            raise ModelError(400, 'invalid_provider_operation', '模型配置操作无效')
        return self.exchange({'id': str(uuid4()), 'op': 'provider', 'method': method,
                              'args': list(args), 'account': self.account_context()})

    def electron_host_call(self, method, args, *, account=_CURRENT_ACCOUNT):
        if method not in ELECTRON_WORKER_METHODS or not isinstance(args,list):
            raise ModelError(400,'invalid_host_operation','桌面内部操作无效')
        return self.exchange({'id':str(uuid4()),'op':'electronHost','method':method,
                              'args':args,'account':self.account_context() if account is _CURRENT_ACCOUNT else account})

    def content_lease(self,params):
        if not isinstance(params,dict) or set(params)!={'leaseId','path'}:
            raise ModelError(400,'invalid_content_resource','发布内容资源参数无效')
        return self.exchange({'id':str(uuid4()),'op':'contentLease','params':params})

    def provisioning_changed(self):
        return self.exchange({'id':str(uuid4()),'op':'providerProvisioningChanged',
                              'account':self.account_context()})

    def media_resource(self,params,account):
        if not isinstance(params,dict) or set(params)!={'token'}:
            raise ModelError(400,'invalid_media_resource','媒体预览参数无效')
        return self.exchange({'id':str(uuid4()),'op':'mediaResource','params':params,'account':account})

    def worktree_call(self, method, params):
        """Trusted host bridge; absent from the public generic service channel."""
        if method not in ('begin', 'end') or not isinstance(params, dict):
            raise ModelError(400, 'invalid_worktree_operation', '工作区运行闸门参数无效')
        return self.exchange({'id':str(uuid4()), 'op':'worktree', 'method':method,
                              'params':params, 'account':self.account_context()})

    def source_server_call(self, method, params=None):
        if method not in ('serve','close','status') or (params is not None and not isinstance(params,dict)):
            raise ModelError(400,'invalid_source_server_operation','Source Server操作无效')
        return self.exchange({'id':str(uuid4()),'op':'sourceServer','method':method,
                              'params':params or {},'account':self.account_context()})

