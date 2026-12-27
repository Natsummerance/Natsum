"""Thin platform bridge: reuse original desktop file/probe functions.

AppKit dialogs live in Mac.swift; all file materialization stays in the existing
owned Node worker. Activity reads flags only, never prompt/transcript contents.
"""
from omlx import ModelError

METHODS = frozenset(('createTempTextAttachment', 'materializeWorkflowArtifactFile',
                     'isDockerAvailable', 'listDockerContainers', 'listWSLDistros',
                     'listSSHConfigAliases'))


class NativePlatform:
    def __init__(self, server):
        self.server = server

    def call(self, params):
        if not isinstance(params, dict) or set(params) - {'method', 'args'}:
            raise ModelError(400, 'invalid_platform_request', '本机平台参数无效')
        method, args = params.get('method'), params.get('args', [])
        if not isinstance(args, list):
            raise ModelError(400, 'invalid_platform_request', '本机平台参数必须是数组')
        if method == 'getDesktopSessionActivity':
            if args:
                raise ModelError(400, 'invalid_platform_request', '活动查询不接受参数')
            return self._activity()
        if not isinstance(method, str) or method not in METHODS:
            raise ModelError(400, 'platform_method_unavailable', '本机平台未提供此操作')
        from local_features import LocalFeatures
        with self.server.local_features_lock:
            if self.server.local_features is None:
                self.server.local_features = LocalFeatures(self.server.workspace.root, self.server.data_root,
                    self.server.origin, self.server.feature_account)
        return self.server.local_features.call({'service': 'platform', 'method': method, 'args': args})

    def _activity(self):
        # Inspect flags only, never read/copy prompt or transcript contents.
        owner = getattr(self.server, 'owner', self.server)
        contexts = [owner]
        registry = getattr(owner, 'workspace_contexts', None)
        if registry is not None:
            with registry.lock:
                contexts.extend(registry.contexts.values())
        running = set()
        active_ids = set()
        for context in contexts:
            runs = getattr(context, 'runs', None)
            if runs is None:
                continue
            with runs.lock:
                for request_id, row in runs.rows.items():
                    if not row.get('done', False) or row.get('background_active', False):
                        active_ids.add(request_id)
                        running.add((context.workspace.root, row.get('sessionId', request_id)))
                # A saved workflow can be running entirely on files or between
                # agents. Likewise a queued turn can be between dequeue and
                # Runs.start(). Do not release the owner during those gaps.
                root=context.workspace.root
                running.update((root,workflow.sid) for workflow in getattr(runs,'workflows',{}).values())
                for pending in ('_dispatching','_editing'):
                    running.update((root,sid) for sid in getattr(runs,pending,{}))
                checked=set()
                for item in getattr(runs,'queue',()):
                    sid=item['sessionId']
                    if sid in checked:continue
                    checked.add(sid)
                    if sid not in runs.paused and not item.get('editLock'):running.add((root,sid))
                idle=getattr(runs,'idle',None)
            # The scheduler acquires idle.lock before runs.lock.
            if idle is not None:
                with idle.lock:
                    for ident,task in idle.rows.items():
                        if task.get('status') in ('queued','running'):
                            running.add((root,task.get('sessionId') or 'offpeak:'+ident))
        bridge = getattr(owner, 'omlx', None)
        if bridge is not None:
            with bridge.lock:
                for request_id, active in bridge.active.items():
                    if request_id not in active_ids:
                        context = getattr(active, 'runtime_context', None) or {}
                        running.add((context.get('workspace', owner.workspace.root), context.get('sessionId', request_id)))
        return {'runningAgentSessionCount': len(running)}
