"""The original ZCode app-server's model-free management connection.

No session, model selection, inference relay or agent loop is created here. Only
the official management methods below can cross this private JSONL connection.
"""
import json
import os
import host_fs as fs
import re
from pathlib import Path
from host_platform import node_executable
import signal
import subprocess
import tempfile
import host_process
import threading
from uuid import uuid4
from types import SimpleNamespace

from omlx import ModelError
from native_plugin_live import PluginUiFeeds
from github_skills import GithubSkills
from zcode_home import prepare_zcode_home, official_sites, plugin_catalog

ROOT = Path(__file__).resolve().parents[2]

MCP_UI_METHODS = frozenset({
    'mcp/readResource','mcp/uiOpenInstance','mcp/uiValidateInstance','mcp/uiCloseInstance',
    'mcp/uiCallTool','mcp/uiCancelCall','mcp/uiReadResource','mcp/uiListResources','mcp/uiListResourceTemplates',
    'mcp/uiSubscribeResource','mcp/uiUnsubscribeResource','mcp/uiRegisterAppTools','mcp/uiUnregisterAppTools',
    'mcp/uiClaimAppToolCall','mcp/uiResolveAppToolCall',
})


def sandbox_account(server):
    account=server.feature_account() or {}
    return (account.get('origin'),account.get('userId'))


class SandboxTool:
    """One MCP App tool operation, outside any model turn or history."""
    def __init__(self, owner, sid, wire, actor, account):
        self.owner,self.sid,self.actor,self.account=owner,sid,actor,account
        self.cancelled=threading.Event()
        self.permission_lock=threading.Lock()
        self.permission_payload=None
        self.permission_replies={}
        self.permission_result=None
        self.id='sandbox-tool-'+uuid4().hex
        self.native_sid=wire['sessionId']
        self.token=wire['instance']['token']
        self.call_id=wire['callId']
        self.plugin=wire['pluginId']
        self.arguments=wire.get('arguments') or {}
        def part(name):return re.sub('[^a-zA-Z0-9-]+','_',name) or 'unknown'
        self.tool='mcp__'+part(wire['serverName'])+'__'+part(wire['toolName'])

    def current(self):
        return (not self.cancelled.is_set() and not self.owner.closed.is_set()
                and not self.actor.dead.is_set() and self.account==sandbox_account(self.owner.server))

    @staticmethod
    def respond(candidates, packet, finish):
        # The native SDK generates a new toolCallId for permission requests.
        # Its original application callId isn't echoed. Fail closed if two
        # simultaneous actions could match the same authorization.
        p=packet.get('params',{})
        found=[c for c in candidates if not p.get('turnId') and p.get('sessionId')==c.native_sid
               and p.get('toolName')==c.tool and p.get('input')==c.arguments]
        action=found[0] if len(found)==1 and p.get('requestId') and p.get('toolCallId') else None
        owner=False
        cached=None
        if action is not None:
            # CLI 每秒可用新 RPC id 重发同一份许可。匹配完整业务请求，
            # 只展示一次，保留原超时。不同请求不能复用已有授权。
            with action.permission_lock:
                if action.permission_payload is None:
                    action.permission_payload=p
                    owner=True
                if action.permission_payload==p:
                    cached=action.permission_result
                    if cached is None:
                        action.permission_replies[packet['id']]=finish
                        if not owner:return
        def answer():
            result={'decision':'deny'}
            replies={packet['id']:finish}
            try:
                if owner:result=action.decision(p)
                elif cached is not None and action.current():result=cached
            finally:
                if owner:
                    with action.permission_lock:
                        action.permission_result=result
                        replies,action.permission_replies=action.permission_replies,{}
                # The newest transport id is authoritative. Also settle older
                # identical deliveries so the resident runner frees its timers.
                for key,send in reversed(replies.items()):
                    try:send(key,result)
                    except (ModelError,ValueError,OSError):pass
        threading.Thread(target=answer,name='natsum-app-permission',daemon=True).start()

    def decision(self, p):
        from service import _runs_of
        deny={'decision':'deny'}
        choices=p.get('options') or []
        if not self.current() or not choices:return deny
        runs=_runs_of(self.owner.server)
        def emit(frame):
            with runs.lock:
                if frame['kind']=='question':
                    runs.sandbox_questions[self.id]={**frame,'sessionId':self.sid}
                else:runs.sandbox_questions.pop(self.id,None)
                runs.lock.notify_all()
        options=[{'id':o['optionId'],'label':o['name'],**({'description':o['description']} if o.get('description') else {})}
                 for o in choices]
        question={'id':'decision','header':self.plugin,'question':p.get('reason') or self.tool,
                  'detail':self.tool+'\n'+json.dumps(self.arguments,ensure_ascii=False,indent=2),
                  'options':options,'multiple':False,'allowFreeText':False}
        agent=SimpleNamespace(id=self.id,active=self,emit=emit)
        timer=threading.Timer(100,self.cancelled.set)
        timer.daemon=True
        timer.start()
        try:
            reply=self.owner.server.questions.wait(agent,{'questions':[question],
                'native':{'id':p.get('toolCallId'),'name':self.tool,'preview':self.arguments}})
            if not self.current() or reply.get('cancelled'):return deny
            choice=reply.get('answers',{}).get('decision')
            return next((o['response'] for o in choices if o['optionId']==choice),deny)
        finally:timer.cancel()


class ZCodeControl:
    executor = 'zcode'

    def __init__(self, data_root, workspace, notify, *, profile=None, read_only=False, allow_creation=False,allow_deletion=False,
                 hook_session=None,share_session=None):
        self.lock, self.write_lock = threading.RLock(), threading.Lock()
        self.pending, self.counter = {}, 0
        self.sandbox_lock, self.sandbox_sessions = threading.RLock(), {}
        self.plugin_ui=PluginUiFeeds(self._exchange)
        self.github_skills=GithubSkills(data_root)
        self.sandbox_aliases, self.sandbox_actions = {}, {}
        self.dead, self.closed = threading.Event(), threading.Event()
        self.notify = notify
        self.read_only=read_only
        self.allow_creation=allow_creation
        self.allow_deletion=allow_deletion
        self.hook_session=hook_session
        self.share_session=share_session
        self.workspace=workspace
        profile = Path(profile) if profile is not None else Path(data_root).absolute() / 'native-controls' / 'zcode'
        home = prepare_zcode_home(data_root, profile)
        config = profile / 'config'
        config.mkdir(mode=0o700, exist_ok=True)
        cli = Path(os.environ.get('NATSUM_ZCODE_CLI') or ROOT / 'runtime/deps/zcode/zcode.cjs')
        builtin = Path(os.environ.get('NATSUM_ZCODE_BUILTIN_CONFIG') or cli.parent / 'provider/zcode-builtin.json')
        release = json.loads(builtin.read_text())
        # The pinned official Release schema requires revision and every rule
        # group. Empty groups disable builtin/cloud providers without a model.
        empty = {'schemaVersion': 1, 'revision': release['revision'], 'config': {
            'providerConfigRules': {'templateRules': [], 'providerRules': []},
            'modelConfigRules': {'modelRules': [], 'modelApiRules': [], 'providerSiteRules': [],
                                 'templateModelRules': [], 'builtinProviderModelRules': []}}}
        personal = {'schemaVersion': 1, 'config': {
            'providerConfigRules': {'providerRules': []},
            'modelConfigRules': {'providerModelRules': [], 'manualProviderModelRules': []}}}
        for name, value in (('builtin.json', empty), ('personal.json', personal)):
            path = config / name
            if path.is_symlink():
                raise ModelError(409, 'storage_symlink', '管理配置不能是链接')
            with os.fdopen(fs.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | fs.O_NOFOLLOW, 0o600), 'w') as stream:
                json.dump(value, stream)
        env = {'HOME': home, 'PATH': os.environ.get('PATH', ''), 'LANG': 'en_US.UTF-8',
               'DO_NOT_TRACK': '1', 'NO_COLOR': '1',
               'ZCODE_DATA_BASE_DIR': str(profile), 'ZCODE_STORAGE_DIR': str(profile / 'storage'),
               'ZCODE_SESSION_DB_PATH': str(profile / 'sessions.db'),
               'ZCODE_BUILTIN_PROVIDER_CONFIG_FILE': str(config / 'builtin.json'),
               'ZCODE_PERSONAL_PROVIDER_CONFIG_FILE': str(config / 'personal.json'),
               'GIT_CONFIG_GLOBAL': os.environ.get('GIT_CONFIG_GLOBAL') or str(Path.home() / '.gitconfig')}
        if hook_session is not None:
            # A review has no tools and needs only the shared trust store in
            # HOME. Keep its transient plugin seed out of the live Settings
            # discovery directory, including during concurrent first launch.
            storage=profile/'review-storage'
            storage.mkdir(mode=0o700)
            env['ZCODE_STORAGE_DIR']=str(storage)
        for key in ('NATSUM_PLUGIN_ROOT', 'TMPDIR', 'SSH_AUTH_SOCK', 'GIT_EXEC_PATH', 'GIT_TEMPLATE_DIR', 'GIT_SSL_CAINFO',
                    'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS'):
            if os.environ.get(key):
                env[key] = os.environ[key]
        plugin_path = ROOT / 'backend/natsum-zcode/plugin-path.cjs'
        # ZCode listens on <tmp>/znr-<uuid>.sock. macOS permits 103 bytes
        # before the NUL. Measure bytes, including for non-ASCII TMPDIRs.
        self._short_tmp = None
        if not fs.WINDOWS and len(os.fsencode(env.get('TMPDIR', '/tmp'))) + len('/znr-.sock') + 36 > 103:
            self._short_tmp = tempfile.TemporaryDirectory(prefix='natsum-zc-', dir='/tmp')
            env['TMPDIR'] = self._short_tmp.name
        try:
            self.process = host_process.spawn([node_executable(), '--require', str(plugin_path),
                                              str(cli), 'app-server', '--cwd', workspace,
                                              '--surface', 'desktop'], cwd=workspace, env=env,
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                             start_new_session=True)
        except BaseException:
            if self._short_tmp:
                self._short_tmp.cleanup()
            raise
        self.reader = threading.Thread(target=self._read, name='natsum-zcode-management', daemon=True)
        self.reader.start()

    def _send(self, value):
        with self.write_lock:
            self.process.stdin.write(json.dumps(value, ensure_ascii=False).encode() + b'\n')
            self.process.stdin.flush()

    def _read(self):
        try:
            for line in self.process.stdout:
                value = json.loads(line)
                if 'method' in value:
                    if 'id' in value:
                        if value['method']=='interaction/requestPermission':
                            with self.lock:actions=list(self.sandbox_actions.values())
                            SandboxTool.respond(actions,value,lambda key,reply:self._send({'id':key,'result':reply}))
                            continue
                        # Model/runtime/permission reverse requests are not
                        # expected in this management-only process. Fail closed.
                        self._send({'id': value['id'], 'error': {'code': -32601,
                            'message': 'Natsum management connection does not execute model or session requests'}})
                    else:
                        params=value.get('params', {})
                        if value['method']=='v4/conversation/frame' and self.hook_session is None:
                            self.plugin_ui.accept(params)
                            continue
                        if isinstance(params,dict):
                            event=params.get('event') or params
                            native_sid=event.get('sessionId') if isinstance(event,dict) else None
                            with self.lock:
                                sid=self.sandbox_aliases.get(native_sid)
                            if sid:
                                # A temporary resource owner is never a UI conversation.
                                if not value['method'].startswith(('mcp/','mcp.')):continue
                                event['sessionId']=sid
                                if 'sessionId' in params:params['sessionId']=sid
                        self.notify({'kind': 'native', 'executor': 'zcode', 'method': value['method'],
                                     'params': params})
                    continue
                with self.lock:
                    row = self.pending.get(value.get('id'))
                    if row is not None:
                        row['value'] = value
                        row['ready'].set()
        except (OSError, ValueError):
            pass
        finally:
            self.dead.set()
            with self.lock:
                for row in self.pending.values():
                    row['ready'].set()

    def request(self, method, params=None):
        allowed_read=(method in ('session/read','session/messages','session/events','session/subagents','session/debug','v4/commands/query',
                      'v4/conversation/rowsRange','v4/conversation/fileChanges','v4/conversation/attachmentRead',
                      'v4/conversation/attachmentStat','v4/attachment/read') or
                      method in ('v4/conversation/workflowRuns','v4/conversation/workflowRunEvents',
                          'v4/conversation/workflowRunArtifacts','v4/conversation/workflowRunArtifactData',
                          'v4/conversation/workflowRunArtifactRead','v4/conversation/workflowRunWorkspace',
                          'v4/conversation/workflowRunNodeResult','v4/conversation/plans','v4/conversation/fileRewindPreview'))
        # Explicit workspace requests from the original UI. Keep session creation,
        # prompt and sampling on their own owners.
        clock_probe=(method=='v4/commands/query' and isinstance(params,dict) and params.get('clock') is True
                     and isinstance(params.get('commands'),list)
                     and all(isinstance(key,dict) and key.get('sessionId') is None for key in params['commands']))
        workspace_method=clock_probe or method in MCP_UI_METHODS or method in {
            'workflows/list','workflows/get','workflows/delete','workflows/forRun','workflows/move',
            'workflows/runs','workflows/save','workflows/updateMeta','workspace/hooks/trustGrant'}
        if self.hook_session is not None:
            from workspace_hooks import REVIEW_COMMANDS
            params=params if isinstance(params,dict) else {}
            target=params.get('payload') if isinstance(params.get('payload'),dict) else {}
            permitted=(method=='v4/command' and params.get('type') in REVIEW_COMMANDS and
                params.get('sessionId')==self.hook_session and target.get('sessionId')==self.hook_session and
                target.get('workspaceIdentity')==self.workspace and not target.get('remoteSessionId'))
            if method=='session/create' and params.get('sessionId')==self.hook_session:
                permitted=True
                params={'sessionId':self.hook_session,'workspace':{'workspacePath':self.workspace,'workspaceKey':self.workspace},
                        'persistence':'deferred','titleGenerationEnabled':False,'toolAllowlist':[]}
            if method=='v4/conversation/subscribe':
                permitted=True
                params={'topic':'conversation/'+self.hook_session,'connectionId':'natsum-hook-review',
                        'clientMode':'desktop-continuous','workspace':{'workspacePath':self.workspace,'workspaceKey':self.workspace}}
            if not permitted:
                raise ModelError(403,'management_method_forbidden','工作区钩子审核连接不接受此命令')
        elif self.share_session is not None:
            if method=='session/resume' and isinstance(params,dict) and params.get('sessionId')==self.share_session:
                params={'sessionId':self.share_session,'workspace':{'workspacePath':self.workspace,'workspaceKey':self.workspace},
                        'mcpServers':[],'toolAllowlist':[]}
            if (not isinstance(params,dict) or params.get('sessionId')!=self.share_session or
                    not (method in ('session/read','session/resume','v4/conversation/rowsRange') or method=='v4/command'
                         and params.get('type')=='discardSharedContext'
                         and (params.get('workspace') or {}).get('workspacePath')==self.workspace)):
                raise ModelError(403,'management_method_forbidden','共享引用仅能由原会话操作')
        elif not (workspace_method or method.startswith(('plugins/','workspace/update')) or method in ('provider/refreshRegistry','skills/referenceCatalog', 'workspace/readPresentation',
                                                           'runtime/capabilities', 'session/list') or self.read_only and allowed_read or self.allow_creation and method=='session/create' or
                self.allow_deletion and method in ('v4/storage/sessionData/deletionPreview','v4/storage/sessionData/deletionPreviewBatch','v4/storage/sessionData/deletionExecute')):
            raise ModelError(409, 'management_method_forbidden', '管理连接不执行会话或模型请求：'+method)
        # The typed Agent protocol and the older plugin facade both reach
        # this private manager. Apply product availability at their common owner.
        if method.startswith('plugins/') and official_sites(params):
            raise ModelError(409, 'retired_plugin', 'Natsum 不提供 ZCode Sites 发布服务')
        if method.startswith('plugins/marketplace/') or method in ('plugins/overview','plugins/list','plugins/cancelOperation'):
            result=self.github_skills.request(method,params or {},self._exchange)
        else:
            result=self._exchange(method,params)
        if method in ('plugins/list','plugins/overview','plugins/referenceCatalog','skills/referenceCatalog'):
            return plugin_catalog(result)
        return result

    def sandbox_request(self, workspace, sid, method, params, action=None):
        """Give the original MCP App a deferred, model-free resource owner.

        The control-plane database has no chat records. Only NativeServices
        may bind one of its verified non-ZCode sessions here. The random
        resource id must never be the chat id, even for the same workspace.
        """
        if (method not in MCP_UI_METHODS or self.read_only or self.hook_session or self.share_session
                or params.get('workspace',{}).get('workspacePath') != workspace):
            raise ModelError(403,'management_method_forbidden','交互页面未绑定到当前工作区')
        key=(workspace,sid)
        opening=method=='mcp/uiOpenInstance'
        closing=method=='mcp/uiCloseInstance'
        token=(params.get('instance') or {}).get('token')
        with self.sandbox_lock:
            row=self.sandbox_sessions.get(key)
            if not opening and (not row or token not in row['tokens']):
                raise ModelError(409,'inactive_sandbox','交互页面与当前会话不匹配')
            if not row:
                native_sid=str(uuid4())
                with self.lock:self.sandbox_aliases[native_sid]=sid
                try:
                    self._exchange('session/create',{'sessionId':native_sid,
                        'workspace':{'workspacePath':workspace,'workspaceKey':workspace},
                        'persistence':'deferred','titleGenerationEnabled':False,'toolAllowlist':[]})
                except Exception:
                    with self.lock:self.sandbox_aliases.pop(native_sid,None)
                    raise
                self.sandbox_sessions[key]=row={'sid':native_sid,'tokens':set()}
            target={**params,'sessionId':row['sid']}
            if opening or closing:
                try:
                    result=self.request(method,target)
                    if opening:row['tokens'].add(result['token'])
                    elif result.get('closed') or not params.get('onlyIfIdle'):
                        self.plugin_ui.release(token)
                        row['tokens'].discard(token)
                    return result
                finally:
                    if not row['tokens']:
                        self.sandbox_sessions.pop(key,None)
                        try:
                            self._exchange('session/close',{'sessionId':row['sid'],'expectedPersistence':'deferred'})
                        finally:
                            with self.lock:self.sandbox_aliases.pop(row['sid'],None)
        # Never hold the lifecycle lock across a tool call. Cancellation
        # must still reach this same MCP client while a tool is running.
        if action is None:return self.request(method,target)
        action.native_sid=target['sessionId']
        with self.lock:self.sandbox_actions[action.id]=action
        try:return self.request(method,target)
        finally:
            with self.lock:self.sandbox_actions.pop(action.id,None)

    def _exchange(self, method, params):
        with self.lock:
            if self.dead.is_set() or self.closed.is_set():
                raise ModelError(503, 'native_exited', 'ZCode 管理连接已结束，未重发操作')
            self.counter += 1
            identifier = self.counter
            row = {'ready': threading.Event()}
            self.pending[identifier] = row
        try:
            self._send({'id': identifier, 'method': method, 'params': params or {}})
            while not row['ready'].wait(.1):
                if self.closed.is_set():
                    break
            response = row.get('value')
            if response is None:
                raise ModelError(503, 'native_exited', 'ZCode 管理连接已结束，未重发操作')
            if 'error' in response:
                error = ModelError(409, 'native_control_error', response['error'].get('message', '原生管理操作失败'))
                error.data = response['error']
                raise error
            return response.get('result')
        except (BrokenPipeError, OSError) as error:
            raise ModelError(503, 'native_exited', 'ZCode 管理连接已结束，未重发操作') from error
        finally:
            with self.lock:
                self.pending.pop(identifier, None)

    def close(self):
        if self.closed.is_set():
            return
        self.closed.set()
        with self.lock:
            for action in self.sandbox_actions.values():action.cancelled.set()
        if self.process.poll() is None:
            try:
                host_process.stop_group(self.process)
            except ProcessLookupError:
                pass
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                host_process.stop_group(self.process, force=True)
                self.process.wait()
        self.reader.join(timeout=2)
        self.process.stdin.close()
        self.process.stdout.close()
        if self._short_tmp:
            self._short_tmp.cleanup()
