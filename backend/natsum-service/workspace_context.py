"""Keep each registered project's tools, history and native runs under its own root."""
from pathlib import Path
import re
import threading
from urllib.parse import unquote
from uuid import uuid4

from omlx import ModelError


GLOBAL_ENDPOINTS = frozenset((
    '/v1/natsum/models', '/v1/natsum/services', '/v1/natsum/site',
    '/v1/natsum/kernels', '/v1/natsum/cc-switch', '/v1/natsum/remote',
    '/v1/natsum/nativeStorage', '/v1/natsum/worktreeCommand',
    '/v1/natsum/sourceService',
    '/v1/natsum/sourceApiControl',
    '/v1/natsum/electronHost',
    '/v1/natsum/clientContent',
    '/v1/natsum/feedback',
    '/v1/natsum/feedbackUpload',
    '/v1/natsum/conversationShare',
    '/v1/natsum/shareUpload',
))
GLOBAL_SERVICES = frozenset(('project', 'providerSettings', 'providerRuntime', 'windowController',
                             'terminal', 'managedWorktree', 'managedWorktreeInventory'))
GLOBAL_SERVICES |= frozenset(('remoteProject','sourceServerManagement','windowProjectChanges','bots','voiceInput','providerProvisioningStatus'))
GLOBAL_SERVICES |= frozenset(('clientConfig','clientScenes','marketingTouch','cloudContent','feedback'))
GLOBAL_SERVICES |= frozenset(('conversationShare',))


def is_workspace_request(path, params):
    if path.startswith('/v1/natsum/auth/') or path in GLOBAL_ENDPOINTS:
        return False
    if path == '/v1/natsum/gloom':
        service = params.get('service')
        if service == 'events':
            args = params.get('args')
            service = args[0].get('service') if isinstance(args, list) and args and isinstance(args[0], dict) else None
        if service in GLOBAL_SERVICES:
            return False
    return True


class WorkspaceContext:
    """A service context, without another listener or a mutable global cwd."""
    def __init__(self, owner, root):
        from service import Workspace
        from agents import Approvals
        from native_questions import Questions
        from modes import Modes
        from preferences import Preferences
        from terminal import Terminals, AVAILABLE
        from history import History
        from mcp_bridge import McpBridge

        self.owner = owner
        self.workspace = Workspace(root)
        self.history = self.runs = self.titles = self.native_actors = None
        self.native_services = None
        self.native_services_lock = threading.Lock()
        self.local_features = self.workflow = self.terminals = self.mcp = None
        self.runs_lock = threading.Lock()
        self.workflow_lock = threading.Lock()
        self.local_features_lock = threading.Lock()
        self.approvals = Approvals()
        self.questions = Questions()
        self.preferences = Preferences()
        self.modes = Modes(lambda: self.history)
        try:
            if owner.history is not None:
                self.history = History(owner.history.filename, self.workspace.root,
                                       owner.frontend.root if owner.frontend else None)
            if owner.frontend and AVAILABLE:
                self.terminals = Terminals(self.workspace.root)
            if owner.mcp is not None:
                config = owner.mcp.path if owner.mcp.explicit else None
                self.mcp = McpBridge(self.workspace.root, config_path=config)
        except Exception:
            self.close()
            raise

    def __getattr__(self, name):
        # Account/model services, HTTP identity and profile belong to the listener.
        return getattr(self.owner, name)

    @property
    def remote(self):
        return self.owner.remote

    @remote.setter
    def remote(self, value):
        self.owner.remote = value

    def feature_account(self):
        return self.owner.feature_account()

    def close(self):
        for name in ('native_services', 'titles', 'native_actors', 'runs', 'mcp', 'terminals',
                     'workflow', 'local_features', 'history'):
            item = getattr(self, name, None)
            if item is not None:
                if name=='runs' and hasattr(item,'finish_shutdown'):item.finish_shutdown()
                else:item.close()
        self.workspace.close()


class WorkspaceContexts:
    def __init__(self, owner):
        self.owner = owner
        self.lock = threading.RLock()
        self.contexts = {}
        self.registry_worker = None

    def _registered(self, root):
        from history import LocalWorker
        if self.registry_worker is None:
            profile = Path(self.owner.data_root) / 'features'
            profile.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.registry_worker = LocalWorker(
                '本地功能', Path(__file__).resolve().parents[1] / 'natsum-core/src/projects-jsonl.mjs',
                str(profile))
        projects = self.registry_worker.exchange({'id': str(uuid4()), 'op': 'projects'})
        for project in projects:
            if project.get('deleted') or project.get('hostId') not in (None, 'local'):
                continue
            for entry in project.get('roots', []):
                path = entry.get('rootPath')
                if not isinstance(path, str):
                    continue
                try:
                    if Path(path).resolve(strict=True) == root:
                        return True
                except OSError:
                    continue
        return False

    def select(self, encoded):
        if (not isinstance(encoded, str) or not encoded or len(encoded) > 16384
                or re.search(r'%(?![0-9a-fA-F]{2})', encoded)):
            raise ModelError(400, 'invalid_workspace', '项目目录格式无效')
        try:
            value = unquote(encoded, encoding='utf-8', errors='strict')
            if '\x00' in value or not Path(value).is_absolute():
                raise ValueError('absolute path required')
            root = Path(value).resolve(strict=True)
            if not root.is_dir():
                raise ValueError('directory required')
        except (OSError, ValueError, UnicodeError) as error:
            raise ModelError(400, 'invalid_workspace', '项目目录不存在或不可用') from error
        if str(root) == self.owner.workspace.root:
            return self.owner
        with self.lock:
            # Recheck registration even for resident contexts. Removing a project
            # blocks new requests while its existing runs retain their owner.
            if not self._registered(root):
                raise ModelError(403, 'workspace_not_registered', '请先将此目录添加为项目')
            key = str(root)
            if key not in self.contexts:
                try:
                    self.contexts[key] = WorkspaceContext(self.owner, key)
                except ValueError as error:
                    raise ModelError(400, 'invalid_workspace',
                                     '项目目录不能包含 Natsum 私有状态或应用资源') from error
            return self.contexts[key]

    def close(self):
        with self.lock:
            contexts, self.contexts = list(self.contexts.values()), {}
        for context in contexts:
            context.close()
        if self.registry_worker is not None:
            self.registry_worker.close()
            self.registry_worker = None
