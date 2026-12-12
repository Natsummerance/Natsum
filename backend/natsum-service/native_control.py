"""The original ZCode app-server's model-free management connection.

No session, model selection, inference relay or agent loop is created here. Only
the official management methods below can cross this private JSONL connection.
"""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import threading
from uuid import uuid4

from omlx import ModelError
from zcode_home import prepare_zcode_home

ROOT = Path(__file__).resolve().parents[2]


class ZCodeControl:
    executor = 'zcode'

    def __init__(self, data_root, workspace, notify, *, profile=None, read_only=False, allow_creation=False,allow_deletion=False):
        self.lock, self.write_lock = threading.RLock(), threading.Lock()
        self.pending, self.counter = {}, 0
        self.dead, self.closed = threading.Event(), threading.Event()
        self.notify = notify
        self.read_only=read_only
        self.allow_creation=allow_creation
        self.allow_deletion=allow_deletion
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
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), 'w') as stream:
                json.dump(value, stream)
        env = {'HOME': home, 'PATH': os.environ.get('PATH', ''), 'LANG': 'en_US.UTF-8',
               'DO_NOT_TRACK': '1', 'NO_COLOR': '1',
               'ZCODE_DATA_BASE_DIR': str(profile), 'ZCODE_STORAGE_DIR': str(profile / 'storage'),
               'ZCODE_SESSION_DB_PATH': str(profile / 'sessions.db'),
               'ZCODE_BUILTIN_PROVIDER_CONFIG_FILE': str(config / 'builtin.json'),
               'ZCODE_PERSONAL_PROVIDER_CONFIG_FILE': str(config / 'personal.json'),
               'GIT_CONFIG_GLOBAL': os.environ.get('GIT_CONFIG_GLOBAL') or str(Path.home() / '.gitconfig')}
        for key in ('TMPDIR', 'SSH_AUTH_SOCK'):
            if os.environ.get(key):
                env[key] = os.environ[key]
        self.process = subprocess.Popen([shutil.which('node') or 'node', str(cli), 'app-server', '--cwd', workspace,
                                         '--surface', 'desktop'], cwd=workspace, env=env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        start_new_session=True)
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
                        # Model/runtime/permission reverse requests are not
                        # expected in this management-only process. Fail closed.
                        self._send({'id': value['id'], 'error': {'code': -32601,
                            'message': 'Natsum management connection does not execute model or session requests'}})
                    else:
                        self.notify({'kind': 'native', 'executor': 'zcode', 'method': value['method'],
                                     'params': value.get('params', {})})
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
        allowed_read=(method in ('session/read','session/messages','session/events','session/subagents','session/debug',
                      'v4/conversation/rowsRange','v4/conversation/fileChanges','v4/conversation/attachmentRead',
                      'v4/conversation/attachmentStat','v4/attachment/read') or
                      method in ('v4/conversation/workflowRuns','v4/conversation/workflowRunEvents',
                          'v4/conversation/workflowRunArtifacts','v4/conversation/workflowRunArtifactData',
                          'v4/conversation/workflowRunArtifactRead','v4/conversation/workflowRunWorkspace',
                          'v4/conversation/workflowRunNodeResult','v4/conversation/plans','v4/conversation/fileRewindPreview'))
        # Explicit workspace requests from the original UI. Keep session creation,
        # prompt and sampling on their own owners.
        workspace_method=method in {
            'workflows/list','workflows/get','workflows/delete','workflows/forRun','workflows/move',
            'workflows/runs','workflows/save','workflows/updateMeta','workspace/hooks/trustGrant',
            'mcp/readResource','mcp/uiOpenInstance','mcp/uiValidateInstance','mcp/uiCloseInstance',
            'mcp/uiCallTool','mcp/uiCancelCall','mcp/uiReadResource','mcp/uiListResources','mcp/uiListResourceTemplates',
            'mcp/uiSubscribeResource','mcp/uiUnsubscribeResource','mcp/uiRegisterAppTools','mcp/uiUnregisterAppTools',
            'mcp/uiClaimAppToolCall','mcp/uiResolveAppToolCall'}
        if not (workspace_method or method.startswith(('plugins/','workspace/update')) or method in ('provider/refreshRegistry','skills/referenceCatalog', 'workspace/readPresentation',
                                                           'runtime/capabilities', 'session/list') or self.read_only and allowed_read or self.allow_creation and method=='session/create' or
                self.allow_deletion and method in ('v4/storage/sessionData/deletionPreview','v4/storage/sessionData/deletionPreviewBatch','v4/storage/sessionData/deletionExecute')):
            raise ModelError(409, 'management_method_forbidden', '管理连接不执行会话或模型请求：'+method)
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
        if self.process.poll() is None:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait()
        self.reader.join(timeout=2)
        self.process.stdin.close()
        self.process.stdout.close()
