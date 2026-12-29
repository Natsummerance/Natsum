"""Session/task adapters over Natsum's existing native actors, Runs and History.

This module has no inference loop or conversation writer. Prompt operations use
the owned chat API; native control calls use the retained original SDK/RPC.
"""
import copy
import hashlib
import http.client
import json
import os
import host_fs as fs
import re
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from native_admission import admit, registering
from native_details import DETAIL_METHODS, detail
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from urllib.parse import quote
from uuid import uuid4

from omlx import ModelError
from native import native_stream, runtime_context
from native_actors import identity, authority
from native_projection import NativeProjection, PERMISSION_MODE
from native_attachments import Attachments, METHODS as ATTACHMENTS
from executors import catalog, route_task, capabilities


# The HTTP host derives this from the authenticated carrier, never from the
# renderer's command payload. Concurrent desktop/Pocket calls may share an actor,
# so keep the flag request-local and copy it onto the turn before dispatch.
_remote_client = ContextVar('natsum_remote_client', default=False)


@contextmanager
def _client_scope(remote):
    token = _remote_client.set(_remote_client.get() or remote)
    try:
        yield
    finally:
        _remote_client.reset(token)


ORGANIZATION = {'listTaskMetas','getTaskMeta','renameTask','setTaskPinned','setTaskUnread','archiveTask','unarchiveTask','deleteTask',
                }
SESSION_METHODS = ['initializeWorkspace','getWorkspaceRuntimeIdentity','readWorkspacePresentation','createSession','resumeSession',
                   'listSessions','readSession','readSessionMessages','readSessionEvents','promoteDeferredDraftSession','closeSession',
                   'closeDeferredDraftSession','setModel','setThoughtLevel','setMode','respondProviderRuntimeHeaders']


PLUGIN_PROTOCOL = {
 'listPlugins':('plugins/list',('configScope',)),
 'getPluginReferenceCatalog':('plugins/referenceCatalog',('sessionId',)),
 'getPluginsOverview':('plugins/overview',('configScope',)),
 'resolveSuggestedPluginReference':('plugins/resolveSuggestedReference',('stableId','operationId','clientMode','deliveryKind')),
 'addPluginMarketplace':('plugins/marketplace/add',('source','dryRun','operationId')),
 'removePluginMarketplace':('plugins/marketplace/remove',('marketplace',)),
 'updatePluginMarketplace':('plugins/marketplace/update',('marketplace','operationId')),
 'installPlugin':('plugins/install',('pluginName','marketplace','scope','dryRun','operationId')),
 'cancelPluginOperation':('plugins/cancelOperation',('operationId',)),
 'uninstallPlugin':('plugins/uninstall',('pluginId','pluginName','marketplace','removeCache')),
 'updatePlugin':('plugins/update',('pluginId','marketplace')),
 'restoreBuiltinPlugin':('plugins/restoreBuiltin',('pluginId',)),
 'configurePlugin':('plugins/configure',('pluginId','options','clearOptionKeys','scope','dryRun')),
 'resetPluginConfig':('plugins/resetConfig',('pluginId','scope')),
 'validatePlugin':('plugins/validate',('pluginName','marketplace','source')),
 'describePlugin':('plugins/describe',('marketplace','pluginName')),
 'setPluginEnabled':('plugins/setEnabled',('pluginId','enabled','operationId','scope')),
 'setWorkspacePluginTrust':('plugins/workspaceTrust',('pluginRoot','declarationDigest','trusted')),
 'getSkillReferenceCatalog':('skills/referenceCatalog',('sessionId',)),
}


ORIGINAL_PROTOCOL_METHODS=frozenset(row['name'] for row in json.loads((Path(__file__).resolve().parents[1]/'natsum-core/src/native-protocol-methods.json').read_text())['methods'])
ORIGINAL_AGENT_METHODS=frozenset(json.loads((Path(__file__).resolve().parents[1]/'natsum-core/src/native-agent-methods.json').read_text())['methods'])
# A single local Gloom host owns the plugin registry, extension UI, hooks and
# saved workflows. Only route workspace operations here. Session transport and
# inference remain bound to the original executor.
SHARED_PROTOCOL=frozenset(name for name in ORIGINAL_PROTOCOL_METHODS if
    name in PLUGIN_PROTOCOL or 'SavedWorkflow' in name or name.endswith('ForUi') or
    name.endswith('McpUiInstance') or name in {'grantWorkspaceHookTrust','listPluginUiSurfaces','getSkillReferenceCatalog','readMcpResource'})
SHARED_FACADE=frozenset({
    'onDynamicPluginUiToolResult','onDynamicWorkspaceProviderRuntimeHeadersRequest',
    'onDynamicWorkspaceProviderRuntimeHeadersCancelled',
    'sampleMcpApp','cancelMcpAppSampling','prepareStorage','getStorageStartupState','supportsExtensionInputSource',
    'onDynamicStorageStartupState','onDynamicMcpTelemetry','onDynamicMcpResourceSamples',
    'onDynamicProcessResourceSample','onDynamicToolExecResource','collectLocalRuntimeChildProcesses',
    # Original workspace plugin configuration, runtime preferences, CUA and
    # idle-ticket ownership stay in the same Gloom connection as their callers.
    'syncAppRuntimePreferences','syncDynamicWorkflowUserMode','respondSessionRuntimePreferences','onDynamicProviderRuntimeHeadersRequest',
    'onDynamicSessionRuntimePreferencesRequest','getPluginMentionItems','onDynamicOffPeakLifecycle',
    'controlOffPeakExecutionV4','hasActiveCuaOperationTurn',
}) & ORIGINAL_AGENT_METHODS
LOCAL_CONTROL={'setConnectionFlowStateV4','onDynamicRemoteConversationTelemetry','disposeAll'}
LOCAL_AGENT=DETAIL_METHODS|LOCAL_CONTROL|{'getContextComposition','onDynamicContextCompositionChanged','onDynamicModelRequestMetrics'}
SHARED_HOST=SHARED_PROTOCOL|SHARED_FACADE|set(PLUGIN_PROTOCOL)|{'onDynamicPluginOperationProgress'}
AUTOMATION_METHODS=frozenset({'listAutomations','listAllAutomations','createAutomation','updateAutomation','deleteAutomation',
                             'setAutomationEnabled','restartAutomation','runAutomationNow','listAutomationRuns','deleteAutomationRun'})
NATIVE_READ_METHODS=frozenset({'conversationRowsRangeV4','conversationFileChangesV4','conversationFileRewindPreviewV4',
    'conversationAttachmentReadV4','conversationAttachmentStatV4','attachmentReadV4','conversationPlansV4',
    'conversationWorkflowRunEventsV4','conversationWorkflowRunsV4','conversationWorkflowRunArtifactsV4',
    'conversationWorkflowRunArtifactDataV4','conversationWorkflowRunArtifactReadV4','conversationWorkflowRunWorkspaceV4',
    'conversationWorkflowRunNodeResultV4'})


class NativeServices:
    def __init__(self, server):
        self.server = server
        self.lock = threading.RLock()
        self.sessions = {}
        self._zcode_ui_instances = {}
        self._mcp_ui_actions = {}
        self.descriptor_root=Path(server.data_root or Path(__file__).resolve().parents[2]/'runtime')/'native-sessions'/hashlib.sha256(str(server.workspace.root).encode()).hexdigest()[:24]
        if self.descriptor_root.is_dir():
            for item in self.descriptor_root.glob('*/owner.json'):
                # 长会话的命令回执会超过 64 KiB。跳过整份描述符会丢失去重与原生账本归属。
                try:
                    if item.is_symlink() or item.parent.is_symlink() or not item.is_file():continue
                    value=json.loads(item.read_text())
                    if isinstance(value,dict) and value.get('workspacePath')==server.workspace.root:self.sessions[item.parent.name]=value
                except (OSError,ValueError):continue
        # 标题可能晚于原生轮次写入或一直缺失，目录时间也不能代表账本为空。
        # 启动只恢复归属，删除必须走显式的会话删除或关闭草稿协议。
        self.projection = NativeProjection(server)
        self.attachments=Attachments(self.projection)
        self.closed = threading.Event()
        self.listeners = {}
        self.flow_state={}
        self.actor_listeners = {}
        self.observed_runs = set()
        self.epoch = uuid4().hex
        self.sequence = 0
        self.runtime_generation = 0
        self.index_subscriptions = {}
        self.conversation_subscriptions = {}
        self.conversation_sequence = 0
        self.config_subscriptions = {}
        self.config_sequence=0
        self.config_fingerprint=None
        self.native_turns = {}
        self.snapshot_errors = {}
        self.configuration_locks={}
        self.remote_streams = {}
        self.remote_requests = {}
        self.facade_subscriptions = {}
        self.dirty = threading.Event()
        self.event_cursors = {}
        self.index_fingerprint = None
        threading.Thread(target=self._produce,name='natsum-native-projections',daemon=True).start()

    @classmethod
    def describe(cls, executor='auto'):
        common = ['getWorkspaceRuntimeIdentity','readWorkspacePresentation','createSession','resumeSession',
                  'listSessions','readSession','readSessionMessages','readSessionEvents','closeSession',
                  'setModel','setThoughtLevel','setMode']
        return {'nativeRemote':['describe','invoke','fetch','stream/open','stream/push','stream/end','stream/cancel','cancel','onDynamicFrame'],
                'session':['initializeWorkspace',*common,'closeDeferredDraftSession'],
                'agent':[*sorted(AUTOMATION_METHODS),*([*sorted((SHARED_HOST|ATTACHMENTS|LOCAL_AGENT)-{'getPluginReferenceCatalog'}),
                         'goalSession','onDynamicCuaPermissionObservation','onDynamicLocalTtftFacts',
                         'onDynamicPluginStartupDegraded','onAgentRuntimeExited'] if executor!='zcode' else []),*([*sorted((set(PLUGIN_PROTOCOL)|ORIGINAL_PROTOCOL_METHODS|ORIGINAL_AGENT_METHODS)-{'getPluginReferenceCatalog'}),'onDynamicPluginOperationProgress'] if executor=='zcode' else []),'getPluginReferenceCatalog','supportsConversationQuoteComment','initialize','syncAppRuntimePreferences',*common,'listSessionSubagents','ensureSessionReady','getSessionLifecycle','stopSessionRuntime',
                         'restartSessionRuntime','sendPrompt','compactSession','generateWorkspaceText','testModelConnectivity','previewSessionDeletion','previewSessionDeletions','executeSessionDeletion','measureSessionData','purgeSessionData','releaseSessionsUnderDirectory','respondProviderRuntimeHeaders','getAppUsageStats','getTaskTokenUsage','getTaskUsageDiagnostics','supportsWorktreeCwd','queryCommandResult','listMcpServerStatuses','setWorkspaceMcpTrust',
                         'helloConversationV4','initializeConversationV4','sendConversationCommandV4','queryConversationCommandsV4','conversationRowsRangeV4','conversationPlansV4','conversationWorkflowRunsV4','disposeWorkspace','onDynamicSessionEvent',
                         'subscribeWorkspaceConfigV4','resyncWorkspaceConfigV4','unsubscribeWorkspaceConfigV4','onDynamicWorkspaceConfigFrame',
                         'onDynamicSessionLifecycle','onDynamicConversationTelemetryFact','subscribeSessionsIndexV4','resyncSessionsIndexV4',
                         'unsubscribeSessionsIndexV4','reconcileSessionsIndexV4','onDynamicSessionsIndexFrame',
                         'subscribeConversationV4','resyncConversationV4','unsubscribeConversationV4','onDynamicConversationFrame',
                         'onAgentRuntimeRestarted','onAgentRuntimeLifecycle'],
                'tasks':sorted(ORGANIZATION | {'initialize','releaseWorkspacePreparation','listTasks','listPinnedTaskIds',
                         'listPinnedTasks','listDeletedTaskIds','listPermanentlyDeletedTaskIds','listActiveTaskIds','listArchivedTasks',
                         'listTaskList','getTaskSnapshot','getTaskSnapshotWithEtag','getTaskSnapshotBody','getTaskSnapshotRef','getTaskSnapshotToolCallsSlice','getTaskModelSelection','getTaskTokenUsage','getTaskUsageDiagnostics','createTask','resumeTask','sendPrompt',
                         'stopGeneration','compactSession','setModel','setMode','getTaskConfigOptions',
                         'onDynamicWorkspaceEvent'})}

    def _local(self, service, method, args=()):
        from local_features import workspace_features
        worker=workspace_features(self.server)
        return worker.call({'service':service,'method':method,'args':list(args)})

    def _validate_target(self, params):
        path = params.get('workspacePath')
        if path is not None and (not isinstance(path,str) or str(Path(path).resolve()) != self.server.workspace.root):
            raise ModelError(403,'workspace_mismatch','此操作必须使用项目所属的工作区请求')
        if params.get('workspaceIdentity'):
            raise ModelError(409,'workspace_identity_unavailable','本机项目不接受其他设备的工作区身份')

    @staticmethod
    def _sid(params):
        value = params.get('sessionId') or params.get('taskId')
        if not isinstance(value,str) or not value or len(value)>256:
            raise ModelError(400,'invalid_session','会话标识无效')
        return value

    def _selection(self, params, sid=None):
        selected = params.get('selection') or params.get('modelSelection') or params.get('model')
        if isinstance(selected,str):
            selected = {'providerId':params.get('providerId') or params.get('provider'),'modelId':selected}
        if not selected and sid:
            selected = self.sessions.get(sid,{}).get('selection')
            if not selected:
                try:selected = self.projection.session_snapshot(sid)['settings']['model'].get('current')
                except ModelError:pass
        if not selected:
            selected = self.server.preferences.call({},self.server.history)['values'].get('gloom.nativeModelSelection')
        if (not isinstance(selected,dict) or not isinstance(selected.get('providerId'),str)
                or not isinstance(selected.get('modelId'),str) or not isinstance(selected.get('options',{}),dict)):
            raise ModelError(409,'model_selection_required','请先选择模型与供应商')
        return copy.deepcopy(selected)

    def _apply_mode(self,sid,params,preferences,executor,*,creating=False,expected_revision=None):
        from modes import MODE_PERMISSIONS
        mode=params.get('mode')
        if mode is None and 'planEnabled' not in params:
            return
        if ((mode is not None and (not isinstance(mode,str) or mode not in MODE_PERMISSIONS))
                or ('planEnabled' in params and type(params['planEnabled']) is not bool)):
            raise ModelError(400,'invalid_mode','会话模式无效')
        current=self.server.modes.change({'op':'get','sessionId':sid},preferences)
        revision=current['revision']
        if expected_revision is not None and (type(expected_revision) is not int or revision != expected_revision):
            raise ModelError(409,'stale_mode','会话权限已更新，请重新选择')
        permission=current['permissions']['currentValue']
        active=mode=='plan' or params.get('planEnabled') is True
        request=dict(sessionId=sid,executor=executor,expectedRevision=revision)
        if active:
            self.server.modes.change(dict(request,op='plan',active=True),preferences)
            return
        target=MODE_PERMISSIONS.get(mode)
        if (creating and (current['plan']['active'] or target and target!=permission)
                and (self.sessions.get(sid) or self.server.modes.permission_bound(sid))):
            raise ModelError(409,'stale_mode','已有会话不能通过创建请求重置权限，请恢复会话')
        if target=='danger-full-access' and permission!=target:
            # 原生显式创建新会话保留 Gloom 语义。恢复、常驻命令和远程请求
            # 不能凭旧描述符或 yolo 别名提升权限，须先经权限菜单授权。
            if not creating or revision or _remote_client.get() or self.sessions.get(sid):
                raise ModelError(403,'native_mode_requires_permission','请先为当前会话授予完全访问权限')
        if current['plan']['active']:
            # 各原生客户端用 Build / guarded 表示关闭计划。只恢复入场授权，
            # 不根据退出动作改写已授予的文件权限。
            narrow=None if mode in (None,'build','guarded') else target
            self.server.modes.change(dict(request,op='plan',active=False),preferences,exit_permission=narrow)
        elif target is not None and permission!=target:
            self.server.modes.change(dict(request,op='permission',value=target),preferences)

    def _prepare(self, params, sid, bridge, executor, *, request_id=None, operation="initialize", cwd=None, creating=False):
        if self.sessions.get(sid,{}).get('nativeDeleted'):raise ModelError(404,'native_session_deleted','原生会话已由官方永久删除，未重建会话')
        if bridge is None:raise ModelError(503,'backend_unavailable','模型服务未连接')
        imported=self._local('nativeProtocol','validateImport',[params['importedHistory']]) if 'importedHistory' in params else None
        if imported is not None:
            for artifact in imported.get('provenance',{}).get('installedArtifacts',[]):
                value=Path(artifact['workspaceRelativePath'])
                if value.is_absolute() or not (Path(self.server.workspace.root)/value).resolve().is_relative_to(Path(self.server.workspace.root)):
                    raise ModelError(403,'artifact_outside_workspace','导入附件必须保留在当前工作区内')
            digest=hashlib.sha256(json.dumps(imported,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
            previous=self.sessions.get(sid,{})
            if previous.get('nativeSessionId') and previous.get('nativeImportDigest')!=digest:
                raise ModelError(409,'native_import_conflict','该会话已存在，未覆盖其原生记录；请新建会话导入')
        if params.get('mcpServers'):raise ModelError(409,'native_mcp_override_unavailable','MCP定义须先通过现有登记与信任流程')
        selected = self._selection(params,sid)
        preferences = self.server.preferences.call({},self.server.history)['values']
        expected=params.get('modeRevision')
        if 'modeRevision' in params and (type(expected) is not int or expected < 0):
            raise ModelError(400,'invalid_mode','模式版本无效')
        if creating:
            self._apply_mode(sid,params,preferences,executor,creating=True,expected_revision=expected)
        state = self.server.modes.change({'op':'get','sessionId':sid},preferences)
        if not creating and expected is not None and expected!=state['revision']:
            raise ModelError(409,'stale_mode','会话权限已更新，请重新确认后发送')
        options = selected.get('options',{})
        effort = params.get('thoughtLevel') or options.get('reasoningLevel') or options.get('reasoningEffort')
        request_id = request_id or 'native-init:'+uuid4().hex
        prompt=params.get('content') if operation=='turn' else None
        body = {'requestId':request_id,'sessionId':sid,'modeRevision':state['revision'],
                'provider':selected['providerId'],'executor':executor,'model':selected['modelId'],
                'messages':[{'role':'user','content':prompt or 'Initialize this native session without sending a prompt.'}],
                **({'effort':effort} if effort else {})}
        if type(options.get('maxOutputTokens')) is int:body['maxOutputTokens']=options['maxOutputTokens']
        task={'kind':'chat','controlOnly':operation in ('initialize','control')}
        runs=getattr(self.server,'runs',None)
        goal=getattr(runs,'_adopting_goals',{}).get(sid)
        # Only explicit creation or setMode may grant permission or exit a plan.
        # A replayed descriptor, reconnect or individual message can only narrow it.
        policy={} if creating else {k:params[k] for k in ('mode','planEnabled') if k in params}
        if 'planEnabled' in policy and type(policy['planEnabled']) is not bool:
            raise ModelError(400,'invalid_mode','计划状态无效')
        if goal and executor==goal['executor']:
            policy['permissionCeiling']=goal['mode']
        body=self.server.modes.apply(body,self.server.workspace,preferences,task=task,
                                     **({'queue_config':policy} if policy else {}))
        route={key:body.pop(key) for key in ('provider','executor')}
        route['effort']=body.get('effort')
        active,payload=bridge.begin(body,route=lambda model:route_task(route,model,task,preferences,body['messages'],bridge,
                                                                     modes=self.server.modes),
                                    **({'provider':route['provider']} if hasattr(bridge,'for_account') else {}))
        active.catalog_bridge=bridge
        active.native_owner=self.server
        active.remote_client=_remote_client.get()
        active.session_id=sid
        if operation=='turn':active.requested_executor=executor
        if active.executor=='zcode':active.zcode_selection=copy.deepcopy(selected)
        active.agent=SimpleNamespace(id=request_id,active=active,server=self.server,emit=lambda _frame:None)
        try:
            from local_features import kernel_hooks
            active.native_hooks=kernel_hooks(self.server,active.executor,preferences,
                continued=bool(self.sessions.get(sid,{}).get('nativeSessionId')))
            if imported is not None and active.executor!='zcode':raise ModelError(409,'native_import_adapter_incomplete','所选内核尚未提供此导入合同；原数据未丢弃，请使用 ZCode 原生导入')
            active.runtime_context=runtime_context(self.server,sid,task.get('permission','read-only'),preset=task.get('preset','standard'),plan=task.get('planActive',task['kind']=='plan'),executor=active.executor,prompts=task.get("manualApproval", False))
            active.plan_revision=task.get('planRevision')
            active.mode_revision=task.get('modeRevision')
            active.runtime_context['operation']=operation
            active.runtime_context['teamEnabled']=task.get('teamEnabled',False)
            from knowledge.tools import prepare as prepare_knowledge
            prepare_knowledge(active,'')
            if 'projectId' in params:active.runtime_context['projectId']=params['projectId']
            if imported is not None:active.runtime_context['importedHistory']=imported
            effective_cwd=cwd or self.sessions.get(sid,{}).get('cwd')
            if effective_cwd:
                active.runtime_context['ownerWorkspace']=self.server.workspace.root
                active.runtime_context['workspace']=str(Path(effective_cwd).resolve(strict=True))
            if params.get('persistence') in ('immediate','deferred'):active.runtime_context['persistence']=params['persistence']
        except Exception:
            bridge.finish(request_id,active)
            raise
        return request_id,active,payload,selected

    def _initialize(self, params, sid, bridge, executor, *, cwd=None, admitted=False, creating=False):
        effective_cwd=cwd or self.sessions.get(sid,{}).get('cwd') or self.server.workspace.root
        with (nullcontext() if admitted else admit(self.server,sid,cwd=effective_cwd)), registering(self.server,sid):
            return self._initialize_owned(params,sid,bridge,executor,cwd=cwd,creating=creating)

    def _initialize_owned(self, params, sid, bridge, executor, *, cwd=None, creating=False):
        request_id,active,payload,selection=self._prepare(params,sid,bridge,executor,cwd=cwd,creating=creating)
        created=int(time.time()*1000)
        models=self._model_catalog(bridge)
        selected_model=next((row for row in models if row['ref']['providerId']==selection['providerId'] and row['ref']['modelId']==selection['modelId']),{})
        with self.lock:
            previous=self.sessions.get(sid,{})
            self.sessions[sid]={**previous,'executor':active.executor,'selection':selection,
                               'createdAt':previous.get('createdAt',created),'closed':False,'persistence':params.get('persistence',previous.get('persistence','immediate')),'limits':copy.deepcopy(active.model_limits),
                               'models':models,'thoughtLevels':selected_model.get('reasoning',{}).get('levels',[]),
                               'mode':'plan' if active.runtime_context.get('planMode') else PERMISSION_MODE[active.runtime_context['permission']],
                               'workspacePath':self.server.workspace.root,'cwd':active.runtime_context['workspace'],
                               **({'projectId':params['projectId']} if 'projectId' in params else {}),
                               **({'parentSessionId':params['parentSessionId']} if params.get('parentSessionId') else {})}
        try:
            frames=list(native_stream(bridge,request_id,active,payload))
            failure=next((row for row in frames if row.get('kind')=='error'),None)
            if failure:raise ModelError(409,'native_initialize_failed',failure.get('message','原生会话初始化失败'))
            if not any(row.get('kind')=='done' for row in frames):raise ModelError(503,'native_initialize_failed','原生会话没有确认初始化完成')
            actor=getattr(active,'natsum_actor',None)
            if actor is None:
                pool=self.server.native_actors
                with pool.lock:actor=pool.actors.get(identity(bridge,active,payload))
            if actor is None or actor.dead.is_set():
                raise ModelError(409,'native_producer_closed','原生会话已重新配置，请重新打开')
            # The actor_ready control follows done and releases native ownership.
            if not actor.ready.wait(10):raise ModelError(409,'native_busy','原生会话尚未就绪')
            with actor.lock:
                snapshot=copy.deepcopy(actor.native_snapshots.get(actor.native_session_id))
                conversation_rows=copy.deepcopy(actor.native_rows.get(actor.native_session_id))
            with self.lock:
                self.sessions[sid]['nativeSessionId']=actor.native_session_id
                if active.runtime_context.get('branch'):self.sessions[sid]['branch']=active.runtime_context['branch']
                if params.get('importedHistory'):
                    self.sessions[sid]['nativeImported']=True
                    self.sessions[sid]['importedHistorySource']=params['importedHistory']['source']
                    self.sessions[sid]['nativeImportDigest']=hashlib.sha256(json.dumps(params['importedHistory'],sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
                    if snapshot and snapshot.get('session',{}).get('title'):
                        self.sessions[sid]['title']=snapshot['session']['title']
                        self.sessions[sid]['createdAt']=snapshot['session']['createdAt']
                        if snapshot['session'].get('titleSource'):self.sessions[sid]['titleSource']=snapshot['session']['titleSource']
                    self.cache_native_snapshot(sid,snapshot,provenance=params['importedHistory'].get('provenance'),conversation_rows=conversation_rows)
                self._write_descriptor(sid)
            self._changed(sid,'resume')
            return actor
        except Exception:
            with self.lock:
                if previous:self.sessions[sid]=previous
                else:self.sessions.pop(sid,None)
            raise
        finally:bridge.finish(request_id,active)

    def native_snapshot(self,sid,*,with_metadata=False):
        """Original typed read view, never a synthesized turn or a second writer."""
        descriptor=self.sessions.get(sid,{})
        if descriptor.get('nativeDeleted'):return None
        native_id=descriptor.get('nativeSessionId')
        if not with_metadata:
            for actor in reversed(self._actors(sid,'zcode')):
                with actor.lock:
                    snapshot=actor.native_snapshots.get(native_id or actor.native_session_id)
                    if isinstance(snapshot,dict):return copy.deepcopy(snapshot)
        if descriptor.get('nativeImported') or descriptor.get('nativeWorktree'):
            path=self.snapshot_path(sid)
            try:
                if path.is_symlink() or path.parent.is_symlink():raise ModelError(409,'storage_symlink','会话快照不能是符号链接')
                value=json.loads(path.read_text())
                if (value.get('version')==1 and value.get('source') in ('claudeCode','sharedContext','worktreeFork')
                    and value.get('nativeSessionId')==native_id and isinstance(value.get('snapshot'),dict)):
                    return copy.deepcopy(value if with_metadata else value['snapshot'])
            except (OSError,ValueError):pass
        return None

    def snapshot_path(self,sid):
        if re.fullmatch(r'[A-Za-z0-9_-]{1,256}',sid) is None:raise ModelError(400,'invalid_session','会话标识不适合持久化目录')
        return self.descriptor_root/sid/'snapshot.json'

    def native_conversation_rows(self,sid):
        if self.snapshot_errors.get(sid):raise ModelError(503,'native_rows_cache_failed',self.snapshot_errors[sid])
        view=self.native_snapshot(sid,with_metadata=True)
        if not view:return None
        if view.get('conversationRowsError'):raise ModelError(503,'native_rows_unavailable',view['conversationRowsError'].get('message','原生会话行快照不可用'))
        rows=view.get('conversationRows')
        return copy.deepcopy(rows) if isinstance(rows,dict) else None

    def cache_native_snapshot(self,sid,snapshot,*,provenance=None,conversation_rows=None,rows_error=None,covered_request_id=None):
        """Cache a confirmed original imported ledger view; no inferred turns."""
        if not isinstance(snapshot,dict):return
        with self.lock:
            descriptor=self.sessions.get(sid,{})
            if descriptor.get('nativeDeleted'):return
            if not (descriptor.get('nativeImported') or descriptor.get('nativeWorktree')):return
            native_id=descriptor.get('nativeSessionId')
            if snapshot.get('session',{}).get('sessionId')!=native_id:return
            previous=self.native_snapshot(sid,with_metadata=True)
            source=descriptor['importedHistorySource'] if descriptor.get('nativeImported') else 'worktreeFork'
            provenance=copy.deepcopy(provenance if provenance is not None else (previous or {}).get('provenance'))
            covered=list((previous or {}).get('coveredRequestIds',[]))
            if covered_request_id and conversation_rows is not None and covered_request_id not in covered:covered.append(covered_request_id)
            if previous and previous['snapshot']==snapshot and previous.get('provenance')==provenance and previous.get('conversationRows')==conversation_rows and previous.get('conversationRowsError')==rows_error and previous.get('coveredRequestIds',[])==covered:return
            value={'version':1,'source':source,'nativeSessionId':native_id,'observedAt':int(time.time()*1000),
                   'snapshot':copy.deepcopy(snapshot),**({'provenance':provenance} if provenance is not None else {}),
                   'coveredRequestIds':covered,'observedHistoryRevision':getattr(getattr(self.server,'runs',None),'history_revision',0),
                   **({'conversationRows':copy.deepcopy(conversation_rows)} if conversation_rows is not None else {}),
                   **({'conversationRowsError':copy.deepcopy(rows_error)} if rows_error is not None else {})}
            path=self.snapshot_path(sid)
            if path.parent.is_symlink() or path.is_symlink():raise ModelError(409,'storage_symlink','会话快照不能是符号链接')
            path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            temporary=path.parent/('snapshot-'+uuid4().hex+'.tmp')
            try:
                with os.fdopen(fs.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|fs.O_NOFOLLOW,0o600),'w') as stream:
                    json.dump(value,stream,ensure_ascii=False,separators=(',',':'));stream.flush();os.fsync(stream.fileno())
                os.replace(temporary,path)
            finally:temporary.unlink(missing_ok=True)
            header=snapshot.get('session',{})
            if type(header.get('createdAt')) in (int,float):descriptor['createdAt']=header['createdAt']
            if type(header.get('updatedAt')) in (int,float):descriptor['nativeUpdatedAt']=header['updatedAt']
            if isinstance(snapshot.get('messages'),list):descriptor['nativeMessageCount']=len(snapshot['messages'])
            if isinstance(header.get('title'),str):descriptor['title']=header['title']
            if header.get('titleSource'):descriptor['titleSource']=header['titleSource']
            self._write_descriptor(sid)
            self.snapshot_errors.pop(sid,None)

    def _actors(self,sid,executor=None):
        pool=getattr(self.server,'native_actors',None)
        if pool is None:return []
        with pool.lock:
            return [actor for key,actor in pool.actors.items() if key[0]==self.server.workspace.root and key[1]==sid
                    and (executor in (None,'auto','model') or key[2]==executor) and not actor.dead.is_set()]

    def attach_actor(self,actor,key):
        with self.lock:
            if id(actor) not in self.actor_listeners:
                sid=key[1]
                self.actor_listeners[id(actor)]=actor.subscribe(lambda frame:self._actor_event(sid,key[2],frame,actor))
        self._observe_runs()

    def _observe_runs(self):
        self.dirty.set()

    def _actor_event(self,sid,executor,frame,actor=None):
        # Do not pass raw SDK messages as GloomSessionEvents. Canonical committed
        # SQLite envelopes supply stable cursors, timestamps and original schema.
        self.dirty.set()
        protocol=vars(self).get('protocol_owner')
        if protocol is not None:protocol.observe(frame,actor)
        if executor=='zcode' and frame.get('kind')=='native':
            params=frame.get('params',{})
            event=params.get('event',params)
            payload=event.get('payload',{})
            native_sid=event.get('sessionId') or params.get('sessionId')
            if event.get('type')=='session.updated' and payload.get('childSessionId') and actor is not None:
                owner=vars(self).get('zcode_attribution')
                if owner is not None:owner.child_terminal(actor,native_sid,payload)
            if event.get('type')=='session.titleUpdated' and payload.get('source')=='generated' and isinstance(payload.get('title'),str):
                with self.lock:
                    targets=[key for key,value in self.sessions.items() if value.get('nativeSessionId')==native_sid and value.get('nativeAgentFacade')]
                    for target in targets:
                        self.sessions[target].update(title=payload['title'],titleSource='generated')
                        self._write_descriptor(target)
                # The native reader must remain available for reverse RPC and
                # terminal frames while the canonical History transaction runs.
                for target in targets:
                    threading.Thread(target=self.mirror_native_title,args=(target,),daemon=True).start()
        if frame.get('kind')=='actor_lifecycle':
            if frame['state']=='available':
                with self.lock:self.runtime_generation+=1
            pool=getattr(self.server,'native_actors',None)
            alive=any(not actor.dead.is_set() and actor.announced for actor in tuple(pool.actors.values()))
            event={'workspacePath':self.server.workspace.root,'workspaceKey':self.server.workspace.root,
                'state':'available' if alive else 'unavailable','runtimeIdentity':{'generation':self.runtime_generation,
                'identity':self.epoch,'workspaceKey':self.server.workspace.root,**({'processId':frame['processId']} if alive else {})}}
            self._emit('agent','onAgentRuntimeLifecycle',None,event)
            root=getattr(self.server,'owner',self.server)
            global_owner=vars(root).get('native_services')
            if global_owner is not None and global_owner is not self:
                global_owner._emit('agent','onAgentRuntimeLifecycle',None,event)
            if frame['state']=='available' and self.runtime_generation>1:
                self._emit('agent','onAgentRuntimeRestarted',None,{'workspaceKey':self.server.workspace.root})
        if executor=='zcode' and frame.get('kind')=='native' and frame.get('method')=='plugins/operationProgress':
            event=frame.get('params',{})
            self._emit('agent','onDynamicPluginOperationProgress',event.get('operationId'),event)
        if executor=='dsh' and frame.get('kind')=='native' and frame.get('method')=='natsum/remote/stream':
            value=frame.get('params',{})
            with self.lock:
                producer=self.remote_streams.get((sid,str(value.get('id'))))
                if producer is None:
                    producer=next((row for (target,identifier),row in self.remote_streams.items() if identifier==str(value.get('id')) and row['actor'] is actor),None)
                target=producer['sessionId'] if producer else sid
                if producer and value.get('kind') in ('end','error'):producer['ended']=time.monotonic()
            self._emit('nativeRemote','onDynamicFrame',target,value)

    def mirror_native_title(self,sid):
        """Mirror a confirmed native title; never generate or query a model."""
        with self.lock:
            descriptor=self.sessions.get(sid,{})
            if descriptor.get('executor')!='zcode' or descriptor.get('nativeAgentFacade') is not True:return False
            native_id=descriptor.get('nativeSessionId')
            title=descriptor.get('title') if descriptor.get('titleSource')=='generated' else None
        if not title:
            for actor in self._actors(sid,'zcode'):
                with actor.lock:header=copy.deepcopy(actor.native_snapshots.get(native_id,{}).get('session',{}))
                if header.get('sessionId')==native_id and header.get('titleSource')=='generated' and isinstance(header.get('title'),str):
                    title=header['title']
                    with self.lock:
                        self.sessions[sid].update(title=title,titleSource='generated')
                        self._write_descriptor(sid)
                    break
        if not title:return False
        try:
            turns=self.server.history.call({'op':'load','sessionId':sid})['turns']
            if not turns:return False
            result=self.server.history.call({'op':'title','sessionId':sid,'title':title,'source':'generated','firstTurnId':turns[0]['id']})
            if result.get('updated'):
                runs=getattr(self.server,'runs',None)
                if runs is not None:
                    with runs.lock:runs.history_revision+=1;runs.lock.notify_all()
                self._changed(sid,'title')
            return bool(result.get('updated'))
        except (ModelError,OSError,ValueError,KeyError):
            # A title projection never interrupts the original native owner.
            return False

    def has_native_title_owner(self,sid):
        with self.lock:
            descriptor=self.sessions.get(sid,{})
            return descriptor.get('executor')=='zcode' and descriptor.get('nativeTitleOwner',descriptor.get('nativeAgentFacade')) is True

    def prepare_original_host(self,actor,bridge,active,*,force=False):
        """Original Host DI before native materialization; no prompt or loop.

        force=True re-resolves the original Host owner on demand: dead client
        rows are retired and the actor rebinds to the live (or freshly created)
        chat client. Used when a reverse Host request finds no unique owner.
        """
        from native_protocol_owner import NativeProtocolOwner
        with self.lock:
            if not hasattr(self,'protocol_owner'):self.protocol_owner=NativeProtocolOwner(self)
            protocol=self.protocol_owner
            sid=active.runtime_context['sessionId']
            descriptor=self.sessions.get(sid,{})
        prepared=getattr(actor,'host_prepared_sessions',set())
        target=None
        if sid not in prepared and active.runtime_context.get('operation')!='control' and not descriptor.get('nativeWorktree'):
            target={'workspacePath':self.server.workspace.root,'sessionId':sid,
                    'projectId':active.runtime_context.get('projectId',descriptor.get('projectId'))}
        protocol.ensure_host(actor,bridge,enable=False,prepare=target,force=force)
        prepared.add(sid);actor.host_prepared_sessions=prepared
        active.runtime_context['nativeHostRequests']=True

    def _changed(self,sid,reason):
        self.dirty.set()
        event={'type':'workspace_task_list_changed','workspacePath':self.server.workspace.root,'reason':reason,**({'taskId':sid} if sid else {})}
        self._emit('tasks','onDynamicWorkspaceEvent',None,event)

    def _produce(self):
        observed_revision=None
        sweep_at=0
        while not self.closed.is_set():
            notified=self.dirty.wait(.2)
            self.dirty.clear()
            if self.closed.is_set():return
            try:
                with self.lock:
                    now=time.monotonic()
                    if now>=sweep_at:
                        # A suspended Safari tab can vanish without disposeAll.
                        # Use the existing event lease, including idle polls.
                        sweep_at=now+5
                        self._expire_facade_subscriptions(now)
                        live={row.get('attachment') for row in self.listeners.values()
                              if row.get('mobile') and now-row['touched']<=120}
                        for registry in (self.index_subscriptions,self.conversation_subscriptions,self.config_subscriptions):
                            for key,row in list(registry.items()):
                                if row.get('mobile') and row.get('attachment') not in live and now-row['touched']>120:
                                    registry.pop(key,None)
                    subscriptions=list(self.index_subscriptions.items())
                    configs=list(self.config_subscriptions.items())
                    conversations=list(self.conversation_subscriptions.items())
                    listeners=list(self.listeners.values())
                if not subscriptions and not configs and not conversations and not listeners:continue
                runs=getattr(self.server,'runs',None)
                revision=getattr(runs,'history_revision',0)
                if not notified and revision==observed_revision and not any(row.get('initial') for _,row in subscriptions+configs+conversations):continue
                observed_revision=revision
                snapshot=self.projection.sessions_index_snapshot(self.epoch)
                fingerprint=json.dumps(snapshot,sort_keys=True,ensure_ascii=False)
                changed=fingerprint!=self.index_fingerprint
                if changed:
                    with self.lock:self.sequence+=1
                    self.index_fingerprint=fingerprint
                    self._emit('tasks','onDynamicWorkspaceEvent',None,{'type':'workspace_task_list_changed','workspacePath':self.server.workspace.root,'reason':'state'})
                for sub_id,row in subscriptions:
                    if changed or row.get('initial',False):
                        self._index_frames(sub_id,row,snapshot)
                if configs:self._config_frames(configs)
                if conversations:self._conversation_frames(conversations)
                for listener in listeners:
                    try:
                        if listener['event']=='onDynamicSessionEvent':self._legacy_events(listener)
                        if listener['event']=='onDynamicConversationTelemetryFact':self._telemetry(listener)
                        if listener['event']=='onDynamicSessionLifecycle':
                            for sid in self.projection.session_ids():
                                value=self._lifecycle(sid)
                                signature=json.dumps(value,sort_keys=True)
                                key=('lifecycle',sid)
                                if listener.setdefault('seen',{}).get(key)!=signature:
                                    listener['seen'][key]=signature
                                    self._enqueue(listener,value)
                    except ModelError as error:
                        listener['error']={'code':error.code,'message':error.message}
            except Exception as error:
                # Preserve error visibility to observers; never manufacture an
                # empty successful projection or restart inference on failure.
                with self.lock:
                    for row in self.listeners.values():
                        if row['event'] in ('onDynamicSessionsIndexFrame','onDynamicConversationFrame','onDynamicConversationTelemetryFact','onDynamicSessionLifecycle','onDynamicSessionEvent','onDynamicWorkspaceConfigFrame'):row['error']={'code':'native_projection_error','message':str(error)}

    def _lifecycle(self,sid):
        actors=self._actors(sid)
        return {'sessionId':sid,'state':'ready' if actors else 'unloaded','generation':len(actors),
                'revision':len(actors),'lastError':None}

    def _index_frames(self,sub_id,row,snapshot=None):
        value=snapshot or self.projection.sessions_index_snapshot(self.epoch)
        frames=self._local('nativeProjection','buildSessionsIndexFrames',[{'snapshot':value,'subscriptionId':sub_id,
            'seq':self.sequence,'fromSeq':row.get('seq',0),'sentAt':int(time.time()*1000),
            'deliveryKind':'initial' if row.get('initial',False) else 'online',
            'logicalFrameOrdinal':row.get('ordinal',0)+1}])
        for frame in frames:self._emit('agent','onDynamicSessionsIndexFrame',None,frame,subscription=row)
        with self.lock:
            if self.index_subscriptions.get(sub_id) is row:row.update(initial=False,seq=self.sequence,ordinal=row.get('ordinal',0)+1)

    def owns_subscription(self,identifier):
        with self.lock:return identifier in self.listeners or identifier in self.facade_subscriptions

    def _expire_facade_subscriptions(self,now):
        # Called under self.lock. Never send a late unsubscribe into a new
        # connection. The matching Node listener has its own 120s lease.
        for key,row in list(self.facade_subscriptions.items()):
            if row['mobile'] and not row['pending'] and now-row['touched']>120:
                self.facade_subscriptions.pop(key)

    def _facade(self,method,args,account,client_mode,attachment_id=None,*,events=False):
        if attachment_id is not None and (not isinstance(attachment_id,str) or re.fullmatch(r'[A-Za-z0-9_-]{1,128}',attachment_id) is None):
            raise ModelError(400,'invalid_attachment','服务连接标识无效')
        from local_features import workspace_features
        worker=workspace_features(self.server)
        return worker.exchange({'id':uuid4().hex,'op':'nativeAgentEvents' if events else 'nativeAgent',
            'method':method,'args':args,'executor':'zcode','account':account,'clientMode':client_mode,
            **({'attachmentId':attachment_id} if attachment_id else {})})

    def events_call(self,method,args,*,account=None,executor='auto',client_mode='desktop-continuous',attachment_id=None):
        if not isinstance(args,list) or len(args)!=1 or not isinstance(args[0],dict):raise ModelError(400,'invalid_event','事件参数无效')
        value=args[0];key=value.get('id')
        mobile=client_mode=='web-remote-replayable'
        if attachment_id is not None and (not isinstance(attachment_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',attachment_id)):
            raise ModelError(400,'invalid_attachment','服务连接标识无效')
        if not isinstance(key,str) or not key or len(key)>128:raise ModelError(400,'invalid_event','事件标识无效')
        owned_events={'onDynamicSessionEvent','onDynamicSessionsIndexFrame','onDynamicWorkspaceConfigFrame','onDynamicConversationTelemetryFact',
                      'onDynamicConversationFrame','onAgentRuntimeLifecycle','onAgentRuntimeRestarted','onDynamicSessionLifecycle','onDynamicPluginOperationProgress'}
        native_sid=(value.get('arg') or {}).get('sessionId') if isinstance(value.get('arg'),dict) else None
        # 插件启动、权限观察和 Gloom 进程生命周期属于窗口宿主；与当前会话的执行器无关。
        host_event=value.get('event') in SHARED_FACADE or value.get('event') in {'onDynamicCuaPermissionObservation','onDynamicLocalTtftFacts',
            'onDynamicPluginStartupDegraded','onAgentRuntimeExited'}
        original=(value.get('service')=='agent' and (executor=='zcode' or host_event) and value.get('event') in ORIGINAL_AGENT_METHODS
            and (value['event'] not in owned_events or value['event']=='onDynamicSessionEvent' and self.sessions.get(native_sid,{}).get('nativeAgentFacade')))
        owner=(mobile,attachment_id,(account or {}).get('origin'),(account or {}).get('userId'))
        with self.lock:
            binding=self.facade_subscriptions.get(key)
            if (binding and binding['owner']!=owner) or (original and key in self.listeners):
                raise ModelError(409,'event_conflict','事件订阅属于其他连接')
            if binding is None and original and method=='subscribe':
                binding={'owner':owner,'mobile':mobile,'pending':0,'touched':None}
                self.facade_subscriptions[key]=binding
            if binding:binding['pending']+=1
        if binding or original:
            closed=False
            completed=False
            try:
                if method=='subscribe' and isinstance(value.get('arg'),dict):self._validate_target(value['arg'])
                result=self._facade(method,args,account,client_mode,attachment_id,events=True)
                completed=True
                closed=method=='unsubscribe' or (isinstance(result,dict) and result.get('closed'))
                return result
            finally:
                if binding:
                    with self.lock:
                        binding['pending']-=1
                        if completed:binding['touched']=time.monotonic()
                        failed=binding['touched'] is None and not binding['pending']
                        if (closed or failed) and self.facade_subscriptions.get(key) is binding:
                            self.facade_subscriptions.pop(key)
        with self.lock:
            for expired,row in list(self.listeners.items()):
                if time.monotonic()-row['touched']>120:self.listeners.pop(expired,None)
            prior=self.listeners.get(key)
            if prior and (mobile,attachment_id)!=(prior.get('mobile',False),prior.get('attachment')):
                raise ModelError(409,'event_conflict','事件订阅属于其他连接')
            if method=='unsubscribe':self.listeners.pop(key,None);return {'closed':True}
            if method=='subscribe':
                service,event=value.get('service'),value.get('event')
                if (not isinstance(event,str) or not event.startswith('on') or not event[2:3].isupper()
                        or event not in self.describe(executor).get(service,[])):
                    raise ModelError(409,'native_capability_unavailable',f'当前内核不提供事件 {service}.{event}')
                if isinstance(value.get('arg'),dict):self._validate_target(value['arg'])
                target=json.dumps([service,event,value.get('arg')],sort_keys=True)
                row=self.listeners.get(key)
                if row and row['target']!=target:raise ModelError(409,'event_conflict','事件标识属于其他订阅')
                if row is None:
                    if len(self.listeners)>=512:raise ModelError(409,'event_capacity','事件订阅已达容量')
                    row={'attachment':attachment_id,'mobile':client_mode=='web-remote-replayable','service':service,'event':event,'arg':value.get('arg') or {},'target':target,'sequence':0,'acknowledged':0,'queue':[],'bytes':0,'touched':time.monotonic()}
                    self.listeners[key]=row
                row['touched']=time.monotonic();self.dirty.set()
                if event=='onAgentRuntimeLifecycle' and row['sequence']==0:self._replay_runtime_lifecycle(row)
                return {'id':key,'cursor':row['acknowledged']}
            if method!='poll':raise ModelError(400,'invalid_event','事件操作无效')
            row=self.listeners.get(key)
            if row is None:return {'events':[],'cursor':value.get('after',0),'closed':True}
            if row.get('attachment') and self.flow_state.get((mobile,row['attachment']))=='saturated':
                row['touched']=time.monotonic()
                return {'events':[],'cursor':row['acknowledged'],'closed':False}
            if row.get('error'):return {'events':[],'cursor':value.get('after',0),'closed':True,'error':row['error']}
            after=value.get('after',0);limit=value.get('limit',1000)
            if type(after) is not int or not row['acknowledged']<=after<=row['sequence'] or type(limit) is not int or not 1<=limit<=1000:raise ModelError(400,'invalid_event_cursor','事件游标无效')
            row.update(touched=time.monotonic(),acknowledged=after)
            row['queue']=[frame for frame in row['queue'] if frame['sequence']>after]
            row['bytes']=sum(frame['size'] for frame in row['queue'])
            frames=[{key:copy.deepcopy(frame[key]) for key in ('sequence','value')} for frame in row['queue'][:limit]]
            return {'events':frames,'cursor':frames[-1]['sequence'] if frames else after,'closed':False}

    def _enqueue(self,row,value):
        with self.lock:
            if row.get('error'):return
            size=len(json.dumps(value,ensure_ascii=False).encode())
            if row.get('bytes',0)+size>64*1024*1024:
                row['error']={'code':'native_event_overflow','message':'事件积压超出64MiB容量，请重连；原生任务仍保留'}
                row['queue']=[];row['bytes']=0;return
            row['bytes']=row.get('bytes',0)+size;row['sequence']+=1
            row['queue'].append({'sequence':row['sequence'],'value':copy.deepcopy(value),'size':size})

    def _emit(self,service,event,sid,value,*,subscription=None):
        with self.lock:
            now=time.monotonic()
            for key,row in list(self.listeners.items()):
                if now-row['touched']>120:self.listeners.pop(key,None);continue
                # 同一工作区有多个桌面窗口和内置任务桥。配置、目录和对话帧只能
                # 送到原连接，未携带 attachment 的旧桌面仍按同一组接收。
                if subscription is not None and (row.get('mobile',False),row.get('attachment'))!=(
                        subscription.get('mobile',False),subscription.get('attachment')):continue
                arg=row['arg'];target=arg.get('sessionId') or arg.get('taskId') if isinstance(arg,dict) else arg
                if row['service']==service and row['event']==event and (sid is None or target==sid):self._enqueue(row,value)

    def publish_model_observation(self,fact,composition):
        sid=fact['sessionId']
        with self.lock:
            for row in self.listeners.values():
                if row['service']!='agent':continue
                arg=row.get('arg')
                if isinstance(arg,dict) and arg.get('sessionId') not in (None,sid):continue
                if row['event']=='onDynamicModelRequestMetrics':self._enqueue(row,fact)
                if composition and row['event']=='onDynamicContextCompositionChanged':
                    self._enqueue(row,{'sessionId':sid,'revision':composition['revision']})

    def _context_composition(self,params):
        sid=self._sid(params)
        runs=getattr(self.server,'runs',None)
        if runs is None:return None
        with runs.lock:
            latest=max((row['composition'] for row in runs.rows.values()
                        if row['sessionId']==sid and row.get('composition')),
                       key=lambda c:c['revision'],default=None)
            if not latest:return None
            value=copy.deepcopy(latest)
        selected=params.get('modelSelection') or {}
        if not isinstance(selected,dict):raise ModelError(400,'invalid_selection','模型选择无效')
        if any(selected.get(k) and selected[k]!=value['model'][k] for k in ('modelId','providerId')):return None
        if value['model']['contextWindow']:return value
        descriptor=self.sessions.get(sid,{})
        configured=descriptor.get('selection') or {}
        if any(configured.get(k) and configured[k]!=value['model'][k] for k in ('modelId','providerId')):return value
        window=(descriptor.get('limits') or {}).get('contextWindow')
        if type(window) is int and window>0:
            value['model']['contextWindow']=window
            value['freeTokens']=max(0,window-value.get('providerContextTokens',value['estimatedTokens']))
        return value

    def _set_flow(self,request,params):
        attachment=request.get('attachmentId')
        if attachment is not None and (not isinstance(attachment,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',attachment)):
            raise ModelError(400,'invalid_attachment','服务连接标识无效')
        connection=attachment or params.get('connectionId')
        state=params.get('state')
        if (not isinstance(connection,str) or not connection or len(connection)>128 or
                state not in ('saturated','drained','closed')):
            raise ModelError(400,'invalid_flow','连接流量状态无效')
        with self.lock:
            mobile=request.get('trustedClientMode')=='web-remote-replayable'
            key=(mobile,connection)
            if state=='saturated':
                if len(self.flow_state)>=512 and key not in self.flow_state:
                    raise ModelError(409,'flow_capacity','暂挂连接已满')
                self.flow_state[key]=state
            else:self.flow_state.pop(key,None)
            if state=='closed':
                for registry in (self.listeners,self.conversation_subscriptions,self.config_subscriptions,self.index_subscriptions):
                    for item_id,row in list(registry.items()):
                        if (row.get('mobile',False),row.get('attachment'))==key:registry.pop(item_id,None)
            self.dirty.set()

    def _dispose_idle(self,request):
        attachment=request.get('attachmentId')
        if attachment:self._set_flow(request,{'state':'closed'})
        # An attachment ending never interrupts a detached turn or a queued job.
        if request.get('trustedClientMode')=='web-remote-replayable':return
        pool=getattr(self.server,'native_actors',None)
        if pool is None:return
        if getattr(getattr(self.server,'runs',None),'queue',None):return
        with pool.lock:
            actors=[a for key,a in pool.actors.items() if key[0]==self.server.workspace.root]
        for actor in actors:
            with actor.lock:
                if (not actor.ready.is_set() or (actor.actor_background or {}).get('active')
                        or getattr(actor.resources.server,'model_active',0)
                        or any(not row['settled'] or row.get('pending') for row in actor.requests.values())):continue
            actor.close()

    def _telemetry(self,listener):
        runs=getattr(self.server,'runs',None)
        if runs is None:return
        with runs.lock:
            rows=[{'jobId':row['jobId'],'sessionId':row['sessionId'],'done':row['done'],'turn':{key:row['turn'].get(key) for key in ('id','model','provider')}} for row in runs.rows.values()]
        from native_projection import timestamp
        seen=listener.setdefault('seenTelemetry',set());watched=listener.setdefault('watchedTurns',set())
        with self.projection._reader() as db:
            if not self.projection._table(db,'events'):return
            for row in rows:
                rid=row['turn']['id']
                if row['done'] and rid not in watched:continue
                watched.add(rid)
                events=db.execute("SELECT rowid AS cursor,event_json FROM events WHERE job_id=? AND json_extract(event_json,'$.kind')='state' ORDER BY rowid",(row['jobId'],)).fetchall()
                for stored in events:
                    event=json.loads(stored['event_json']);state=event.get('data',{}).get('state')
                    if state not in ('running','completed','failed','cancelled') or event['eventId'] in seen:continue
                    seen.add(event['eventId'])
                    fact={'version':1,'eventId':event['eventId'],'eventSeq':stored['cursor'],'occurredAt':timestamp(event['occurredAt']),
                          'sessionId':row['sessionId'],'turnId':rid,'sourceCommandId':rid}
                    if state=='running':fact.update(kind='turn.started',modelName=row['turn']['model'],modelProvider=row['turn']['provider'],executionKind='agent')
                    else:fact.update(kind='turn.terminal',status={'completed':'success','failed':'failed','cancelled':'interrupted'}[state])
                    self._enqueue(listener,fact)

    def publish_remote_turn(self,row,state):
        # Only publish in-process to a local Host listener. No user text,
        # access headers or output leave the current workspace.
        rid=row['turn']['id'];sid=row['sessionId']
        detail={'client_kind':'mobile','state':state,'executor':row['turn'].get('executor') or ''}
        if state=='running':detail['step_id']=rid
        with self.lock:
            for listener in self.listeners.values():
                arg=listener.get('arg')
                if isinstance(arg,dict) and arg.get('sessionId') not in (None,sid):continue
                if listener['event']=='onDynamicRemoteConversationTelemetry' and not listener.get('mobile'):
                    self._enqueue(listener,{'elementName':'agent_step' if state=='running' else 'message_completion',
                        'eventRegion':'app','eventType':'agent_trace','talkId':sid,'messageId':rid,'eventExtraDetail':detail})

    def close(self):
        self.closed.set()
        with self.lock:
            for action in self._mcp_ui_actions.values():action.cancelled.set()
            for row in self._zcode_ui_instances.values():row['sampling'].release(row['sampleKey'])
        from workspace_hooks import close as close_workspace_reviews
        close_workspace_reviews(self)
        with self.lock:
            disposers=list(self.actor_listeners.values());self.actor_listeners.clear();self.listeners.clear()
        for dispose in disposers:dispose()
        if getattr(self.server,'owner',self.server) is self.server:
            control=vars(self.server).get('zcode_control')
            if control is not None:control.close()

    def call(self,request,*,bridge=None,account=None):
        if not isinstance(request,dict) or request.get('service') not in ('session','agent','tasks','nativeRemote'):
            raise ModelError(400,'invalid_service','原生会话服务无效')
        with _client_scope(request.get('trustedClientMode')=='web-remote-replayable'):
            return self._dispatch(request,bridge=bridge,account=account)

    def _dispatch(self,request,*,bridge,account):
        service,method=request['service'],request.get('method')
        if _remote_client.get():
            if service=='agent' and method=='grantWorkspaceHookTrust':
                return {'accepted':False,'reasonCode':'workspace_hooks_blocked_by_policy'}
            if method=='disposeWorkspace':
                return self._dispose_idle(request)
        args=request.get('args') or []
        if not isinstance(args,list):raise ModelError(400,'invalid_request','服务参数必须是数组')
        params=args[0] if args and isinstance(args[0],dict) else {}
        requested=request.get('executor') or params.get('executor')
        executor=requested or 'auto'
        if executor in ('auto','model') and (params.get('sessionId') or params.get('taskId')):
            descriptor=self.sessions.get(params.get('sessionId') or params.get('taskId'),{})
            # Controls belong to the current actor. Explicitly automatic
            # submissions keep their requested route until their turn starts.
            command=params.get('envelope')
            text=params.get('content') if method=='sendPrompt' else None
            if (method=='sendConversationCommandV4' and isinstance(command,dict)
                    and command.get('type')=='sendText' and isinstance(command.get('payload'),dict)):
                text=command['payload'].get('text')
            goal_input=(method=='sendConversationCommandV4' and isinstance(command,dict)
                        and command.get('type')=='sendGoalCommand')
            automatic_input=requested and (goal_input or isinstance(text,str) and not text.lstrip().startswith('/'))
            if not automatic_input or descriptor.get('nativeImported') or descriptor.get('nativeWorktree'):
                executor=descriptor.get('executor') or executor
        if service=='agent' and method in SHARED_HOST and method!='getPluginReferenceCatalog':executor='zcode'
        importing=params.get('importedHistory')
        if method=='createSession' and isinstance(importing,dict) and importing.get('source') in ('sharedContext','claudeCode'):
            # Only Gloom owns import semantics and original provenance. A
            # model-free import does not start the user's selected engine.
            executor='zcode'
        if service=='agent' and method=='sendConversationCommandV4':
            command=params.get('envelope')
            if (isinstance(command,dict) and command.get('type')=='sendGoalCommand'
                    and isinstance(command.get('workspace'),dict)):
                self._validate_target(command['workspace'])
            # Extension identity is assigned by the private Electron host. A
            # public command cannot opt into that identity, even on ZCode.
            body=command.get('payload') if isinstance(command,dict) else None
            if isinstance(body,dict):
                for item in (body,body.get('firstInput')):
                    source=item.get('source') if isinstance(item,dict) else None
                    if isinstance(source,dict) and source.get('kind') in ('extension','genUi','pluginUi'):
                        raise ModelError(403,'untrusted_extension_source','扩展输入必须由桌面插件宿主提交')
            if isinstance(command,dict) and command.get('type')=='discardSharedContext':
                if params.get('sessionId') and params['sessionId']!=command.get('sessionId'):
                    raise ModelError(409,'session_mismatch','会话来源不一致')
                return self._conversation_command(params,bridge,executor,account)
        advertised=self.describe(executor).get(service,[])
        if method not in advertised:
            error=ModelError(409,'native_adapter_missing','原生服务适配尚未接入：'+str(service)+'.'+str(method)+' ['+str(request.get('executor','auto'))+']')
            error.data={'availability':'adapter_missing','service':service,'method':method,'executor':request.get('executor','auto')}
            raise error
        self._validate_target(params)
        if service=='agent' and method=='conversationRowsRangeV4' and 'parentSessionId' in params:
            if executor in ('dsh','zcode'):
                return self.projection.adopted_child_rows(params,executor,self.epoch)
            if executor not in ('codex','claude','loop','opencode'):
                raise ModelError(404,'subagent_not_found','此内核没有可查询的子会话')
            from native_subagent_rows import child_rows
            return child_rows(self.projection,params,executor,self.epoch)
        if service=='agent' and method in ('sampleMcpApp','cancelMcpAppSampling'):
            raise ModelError(403,'inactive_sandbox','采样只能由当前桌面交互页面提交')
        if service=='agent' and method=='getPluginReferenceCatalog':
            return self._reference_catalog(PLUGIN_PROTOCOL[method][0],params)
        if (service=='agent' and method in ATTACHMENTS and
            (params.get('localRow') is True or str(params.get('uploadId','')).startswith('natsum-wire:') or
             str(params.get('ref','')).startswith('natsum-attachment:'))):
            return self.attachments.call(method,self._sid(params),params)
        if (service=='agent' and method=='sendConversationCommandV4' and params.get('localRow') is True
                and isinstance(params.get('envelope'),dict) and params['envelope'].get('type') in
                    ('forkAssistant','createSelectionSideSession','stopSubagent','retryTurn','editUserQuery','applyFileRewind',
                     'sendText','sendGoalCommand','compact','stop','deleteQueueItem','sendQueuedNow','reorderQueueItem','setAutoDrain','lockQueueItemEdit',
                     'releaseQueueItemEdit','editQueueItem','applyQueueItemsConfig','setFollowupMode',
                     'renameSession','resolveInteraction','snoozeInteractionAutoResolution',
                     'respondWorkspaceHookReview','toggleWorkspaceHookReviewItem','revokeWorkspaceHookTrust','requestWorkspaceHookReview',
                     'startSavedWorkflow','resumeWorkflowRun','amendWorkflowRunSettings','cancelBackgroundWork')):
            if params.get('sessionId')!=params['envelope'].get('sessionId'):
                raise ModelError(409,'session_mismatch','会话来源不一致')
            # An edit/rerun is a new branch. Pass the actual picker selection,
            # including an explicit auto, and keep omitted legacy choices unset.
            selected=requested if params['envelope']['type'] in ('retryTurn','editUserQuery') else executor
            if params['envelope']['type']=='sendGoalCommand' and requested in ('auto','model'):
                selected=requested
            return self._conversation_command(params,bridge,selected,account,
                remote=request.get('trustedClientMode')=='web-remote-replayable')
        if service=='agent' and executor in ('codex','claude','opencode','zcode') and method=='goalSession':
            from thread_goals import call
            result=(call(self,params,bridge,executor) if executor!='zcode' else self._zcode_goal(params,bridge,account,request))
            if params.get('action')!='show':
                self._remember_goal_owner(self._sid(params),executor,params.get('action'))
            return result
        if service=='agent' and executor=='zcode':
            if method in ('queryCommandResult','queryConversationCommandsV4'):
                return self._facade(method,[{**params,'workspacePath':self.server.workspace.root}],account,
                                    request.get('trustedClientMode','desktop-continuous'),request.get('attachmentId'))
            command=params.get('envelope')
            controlling=method=='sendConversationCommandV4' and isinstance(command,dict) and command.get('type') in (
                'cancelBackgroundWork','resumeWorkflowRun','amendWorkflowRunSettings')
            if controlling or method.startswith('conversationWorkflowRun'):
                from service import _runs_of
                from saved_workflows import owns_session
                runs=_runs_of(self.server) if self.server.history is not None else None
                payload=command.get('payload') if controlling else None
                key=payload.get('workId') if isinstance(payload,dict) else params.get('runId')
                sid=params.get('sessionId') or (command.get('sessionId') if controlling else None)
                if owns_session(runs,sid,key):executor='auto'
        if (service=='agent' and executor=='zcode' and params.get('localRow') is True
                and method in {'conversationFileChangesV4','conversationFileRewindPreviewV4'}):
            return detail(self,method,params)
        if service=='agent' and method=='conversationPlansV4':
            sid=self._sid(params)
            if executor!='zcode' or self.projection.has_local_turns(sid):
                return self.projection.conversation_plans(sid,self.epoch)
        if service=='agent' and executor=='zcode' and method in ORIGINAL_AGENT_METHODS:
            previous=(set(self.describe('pi')['agent'])-SHARED_FACADE-ATTACHMENTS-LOCAL_AGENT-{'goalSession'})|ORIGINAL_PROTOCOL_METHODS|set(PLUGIN_PROTOCOL)
            sid=params.get('sessionId') or params.get('taskId')
            original=(method not in previous or method in ('helloConversationV4','initializeConversationV4','sendConversationCommandV4','previewSessionDeletion','previewSessionDeletions','executeSessionDeletion') or method=='createSession' and not params.get('importedHistory') or
                self.sessions.get(sid,{}).get('nativeAgentFacade') and method in {'sendPrompt','resumeSession','compactSession','setModel','setThoughtLevel','setMode','readSession','readSessionMessages','readSessionEvents','sendConversationCommandV4','stopSessionRuntime','restartSessionRuntime'})
            if original:
                # The original Agent service registers every session target it sees under
                # workspaceIdentity||workspacePath (its required workspace field). A caller
                # that sends only {sessionId, content} would re-register the same session
                # under an empty key and trip "Session workspace does not match its runtime
                # owner". For session-target requests, present the trusted owner of this
                # workspace (the session's own descriptor, else the workspace root) so the
                # registration stays complete. Requests without a sessionId (hello/
                # clientHello v4 frames) keep their strict schemas untouched.
                owner=self.sessions.get(sid,{}).get('workspacePath') or self.server.workspace.root
                if (args and isinstance(args[0],dict) and isinstance(args[0].get('sessionId'),str)
                        and 'workspace' not in args[0] and args[0].get('workspacePath')!=owner):
                    args=[{**args[0],'workspacePath':owner},*args[1:]]
                return self._facade(method,args,account,request.get('trustedClientMode','desktop-continuous'),request.get('attachmentId'))
        if service=='agent' and executor!='zcode':
            if method in DETAIL_METHODS:return detail(self,method,params)
            if method=='setConnectionFlowStateV4':return self._set_flow(request,params)
            if method=='disposeAll':return self._dispose_idle(request)
        if service=='agent' and method in AUTOMATION_METHODS:
            result=self._local('automation',method,args)
            return None if method=='deleteAutomation' else result
        if service=='agent' and method=='getAppUsageStats':return self.server.history.call({'op':'appUsage','scope':'host',**{key:params[key] for key in ('range','timeZone') if key in params}})
        if service=='agent' and method in ('measureSessionData','purgeSessionData','releaseSessionsUnderDirectory'):
            return self._storage_call(method,params)
        if service=='agent' and method in ('generateWorkspaceText','testModelConnectivity'):
            from workspace_model import generate_workspace_text
            fields={key:params[key] for key in ('selection','prompt','messages','tools','querySource','maxOutputTokens','operationId') if key in params}
            if method=='testModelConnectivity':fields.update(prompt='Respond with a brief confirmation.',querySource='modelConnectivity')
            validated=self._local('nativeProtocol','validateWorkspaceTextRequest',[{'workspace':{'workspacePath':self.server.workspace.root,'workspaceKey':self.server.workspace.root},**fields}])
            result=generate_workspace_text(self.server,bridge,validated)
            if method=='testModelConnectivity':return {'success':True}
            if 'usage' in result:
                aliases={'prompt_tokens':'inputTokens','completion_tokens':'outputTokens','total_tokens':'totalTokens','cached_tokens':'cacheReadTokens','cache_creation_input_tokens':'cacheWriteTokens','reasoning_tokens':'reasoningTokens'}
                result['usage']={aliases[key]:value for key,value in result['usage'].items() if key in aliases}
            return self._local('nativeProtocol','validateWorkspaceTextResult',[result])
        if service=='agent' and executor!='zcode' and method=='conversationRowsRangeV4':
            return self.projection.conversation_rows_range(self._sid(params),params.get('limit',200),
                params.get('beforeRowId'),self.epoch)
        if service=='agent' and executor!='zcode' and method=='listSessionSubagents':
            return self.projection.list_session_subagents(self._sid(params),params.get('endedLimit',20),params.get('endedCursor'))
        if service=='agent' and executor!='zcode' and method in ATTACHMENTS:
            return self.attachments.call(method,self._sid(params),params)
        if service=='agent' and executor!='zcode' and method=='getContextComposition':
            return self._context_composition(params)
        if service=='agent' and executor!='zcode' and method=='conversationWorkflowRunsV4':
            runs=self.projection._workflow_runs_state(self._sid(params))
            if 'workspacePath' in params or 'workspace' in params or 'limit' in params:
                from native_details import number
                limit=number(params,'limit',64,64,1)
                summary=[]
                for run in reversed((runs or {}).get('runs',[])):
                    item={k:run[k] for k in ('runId','status','toolCallId','stopReason') if run.get(k)}
                    item.update(label=run.get('name') or run['runId'],resumable=run.get('resumable') is True)
                    summary.append(item)
                return {'runs':summary[:limit]}
            return runs or {'runs':[],'revision':0}
        if service=='agent' and method=='listSavedWorkflowRuns':
            from saved_workflows import merge_history
            from service import _runs_of
            p={'limit':50,**params}
            return merge_history(_runs_of(self.server),self._original_protocol(method,p,bridge,executor),p)
        if service=='agent' and method in ORIGINAL_PROTOCOL_METHODS:
            return self._original_protocol(method,{**params,'trustedClientMode':request.get('trustedClientMode')},
                bridge,executor,attachment=request.get('attachmentId'))
        if service=='agent' and method in PLUGIN_PROTOCOL:return self._plugin(method,params,bridge,executor)
        if service=='nativeRemote':
            # Only discovery must finish before a new actor takes ownership.
            # Streams, controls and interactive calls must remain independent.
            with (registering(self.server,self._sid(params)) if method=='describe' else nullcontext()):
                return self._native_remote(method,params,bridge,executor)
        if service=='tasks' and method in ORGANIZATION:
            result=self._local('tasks',method,args)
            if method=='listTaskMetas' and isinstance(result,list):
                # 启动预热的空草稿不进侧栏：仅保留有标题、置顶/归档、运行中或删除标记的行。
                result=[row for row in result if isinstance(row,dict) and ((row.get('title') or '').strip() or row.get('pinned') or row.get('archived') or row.get('taskStatus')=='running' or row.get('deleted'))]
            if method not in ('listTaskMetas','getTaskMeta','previewArchivedTaskDeletion','previewArchivedTaskDeletions'):
                self._changed(params.get('taskId'),'state')
            return result
        if method in ('initializeWorkspace','initialize'):
            available=any(row['ready'] and (executor in ('auto','model') or row['id']==executor) for row in catalog())
            return {'available':available,'workspaceKey':self.server.workspace.root,'protocolName':'Natsum native adapters','protocolVersion':1,'transportKind':'stdio'}
        if method=='helloConversationV4':
            mobile=_remote_client.get()
            connection=request.get('attachmentId')
            if connection is not None and (not isinstance(connection,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',connection)):
                raise ModelError(400,'invalid_attachment','服务连接标识无效')
            return {'kind':'hello','protocolVersion':3,'connectionId':connection or self.epoch,
                    'clientMode':'web-remote-replayable' if mobile else 'desktop-continuous',
                    'deliveryProfile':'replayable' if mobile else 'continuous','serverTime':int(time.time()*1000),
                    'capabilities':{'nativeDialogs':not mobile,'localTerminal':not mobile,
                                    'binaryFrames':False,'compression':'none'},'auth':{}}
        if method=='initializeConversationV4':self._local('nativeProtocol','validateClientHello',[params]);return None
        if method=='sendConversationCommandV4':return self._conversation_command(params,bridge,executor,account,
            remote=request.get('trustedClientMode')=='web-remote-replayable')
        if method=='queryConversationCommandsV4':return {'results':[{'key':key,'result':self._command_result(key) or 'unknown'} for key in params.get('commands',[])]}
        if method in ('subscribeWorkspaceConfigV4','resyncWorkspaceConfigV4','unsubscribeWorkspaceConfigV4'):
            return self._config_call(method,params,request)
        if method=='disposeWorkspace':
            if not params.get('releasePreparation'):
                for actor in set(getattr(getattr(self.server,'native_actors',None),'actors',{}).values()):actor.close()
            return None
        if method=='getWorkspaceRuntimeIdentity':
            pool=getattr(self.server,'native_actors',None)
            actors=list(pool.actors.values()) if pool is not None else []
            return {'generation':self.runtime_generation,'identity':self.epoch,'workspaceKey':self.server.workspace.root,
                    **({'processId':actors[-1].resources.process.pid} if actors else {})}
        if method in ('listSessions',):return self.projection.session_summaries(params.get('limit',1000))
        if method=='listTaskList':return self.projection.list_task_list(params)
        if method in ('listTasks','listPinnedTasks','listArchivedTasks','listPinnedTaskIds','listDeletedTaskIds','listPermanentlyDeletedTaskIds','listActiveTaskIds'):
            rows=self.projection.task_metas()
            if method in ('listPinnedTasks','listPinnedTaskIds'):rows=[row for row in rows if row.get('pinned') and not row.get('deleted')]
            elif method=='listArchivedTasks':rows=[row for row in rows if row.get('archived') and not row.get('deleted')]
            elif method in ('listDeletedTaskIds','listPermanentlyDeletedTaskIds'):rows=[row for row in rows if row.get('deleted')]
            elif method=='listActiveTaskIds':rows=[row for row in rows if row.get('taskStatus')=='running']
            else:rows=[row for row in rows if not row.get('archived') and not row.get('deleted')]
            return [row['taskId'] for row in rows] if method.endswith('Ids') else rows
        if method in ('previewSessionDeletion','previewSessionDeletions','executeSessionDeletion'):
            from native_task_storage import NativeTaskStorage
            owner=NativeTaskStorage(self,account=account,client_mode=request.get('trustedClientMode','desktop-continuous'),attachment_id=request.get('attachmentId'))
            return owner.preview(params) if method=='previewSessionDeletion' else owner.preview_many(params) if method=='previewSessionDeletions' else owner.execute(params)
        if method=='supportsConversationQuoteComment':
            if executor=='zcode':return self._facade(method,args,account,request.get('trustedClientMode','desktop-continuous'),request.get('attachmentId'))
            return bool(capabilities(executor).get('conversationQuoteComment')) if executor not in ('auto','model') else False
        if method=='supportsWorktreeCwd':return True
        if method=='queryCommandResult':return self._command_result(params.get('key',{}))
        if method in ('subscribeSessionsIndexV4','resyncSessionsIndexV4','unsubscribeSessionsIndexV4'):
            return self._index_call(method,params,request)
        if method in ('subscribeConversationV4','resyncConversationV4','unsubscribeConversationV4'):
            return self._conversation_call(method,params,request)
        if method=='reconcileSessionsIndexV4':return self._reconcile_sessions(params)
        if method in ('listMcpServerStatuses','setWorkspaceMcpTrust'):
            return self._mcp(method,params)
        if method=='respondProviderRuntimeHeaders':raise ModelError(409,'runtime_headers_request_not_found','没有此供应商身份头待处理请求；Natsum身份已在模型请求前冻结')
        if method=='readWorkspacePresentation':
            return self._presentation(params,bridge,executor)
        if method=='releaseWorkspacePreparation':return None
        if method in ('createSession','createTask'):
            sid=params.get('sessionId') or params.get('taskId') or uuid4().hex
            if executor=='zcode':
                try:self._selection(params,sid)
                except ModelError as error:
                    if error.code!='model_selection_required':raise
                    from native_drafts import create_unbound
                    create_unbound(self,params,sid)
                    return self.projection.task_meta(sid) if method=='createTask' else self.projection.session_snapshot(sid)
            self._initialize(params,sid,bridge,executor,creating=True)
            return self.projection.task_meta(sid) if method=='createTask' else self.projection.session_snapshot(sid)
        sid=self._sid(params)
        if method in ('resumeSession','resumeTask','ensureSessionReady','restartSessionRuntime'):
            actors=self._actors(sid,executor)
            if method!='restartSessionRuntime' and actors and not any(key in params for key in ('model','selection','modelSelection','thoughtLevel','mode','planEnabled','modeRevision')):
                return self.projection.session_snapshot(sid) if method=='resumeSession' else None if method=='ensureSessionReady' else next(row for row in self.projection.task_metas() if row['taskId']==sid)
            if method=='restartSessionRuntime':
                for actor in self._actors(sid,executor):actor.close()
            self._initialize(params,sid,bridge,executor)
            return next(row for row in self.projection.task_metas() if row['taskId']==sid) if method=='resumeTask' else None if method in ('ensureSessionReady','restartSessionRuntime') else self.projection.session_snapshot(sid)
        if method in ('getTaskSnapshotBody','getTaskSnapshotRef'):return None
        if method in ('getTaskSnapshot','getTaskSnapshotWithEtag','getTaskSnapshotToolCallsSlice'):
            snapshot=self.projection.task_snapshot(sid)
            if method=='getTaskSnapshotWithEtag':
                etag=hashlib.sha256(json.dumps(snapshot,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
                return {'snapshot':None,'etag':etag,'notModified':True} if params.get('ifNoneMatch')==etag else {'snapshot':snapshot,'etag':etag,'notModified':False}
            if method=='getTaskSnapshotToolCallsSlice':
                index=params.get('messageIndex',0);start=params.get('startToolIndex',0);limit=params.get('limit',100)
                messages=snapshot.get('messages',[])
                if type(index) is not int or not 0<=index<len(messages):return None
                tools=messages[index].get('toolCalls',[]);end=min(len(tools),start+limit)
                return {'taskId':sid,'messageIndex':index,'totalTools':len(tools),'startToolIndex':start,'endToolIndexExclusive':end,'tools':tools[start:end]}
            return snapshot
        if method=='goalSession':return self._session_goal(sid,params)
        if method=='readSession':return self.projection.session_snapshot(sid)
        if method=='readSessionMessages':return self.projection.session_messages(sid)[-params.get('limit',100000):]
        if method=='readSessionEvents':return self.projection.session_events(sid,params.get('afterSeq',0),params.get('limit'))
        if method=='getTaskModelSelection':return self.projection.session_snapshot(sid)['settings']['model'].get('current')
        if method=='getTaskTokenUsage':return self.projection.task_token_usage(sid)
        if method=='getTaskUsageDiagnostics':return self.projection.task_usage_diagnostics(sid)
        if method in ('closeSession','closeDeferredDraftSession','stopSessionRuntime'):
            conditional=method=='closeDeferredDraftSession' or params.get('expectedPersistence')=='deferred'
            if conditional:
                if self.sessions.get(sid,{}).get('persistence')!='deferred' or self.projection.session_messages(sid):return False
                if any(not row['settled'] for actor in self._actors(sid,executor) for row in tuple(actor.requests.values())):return False
            for actor in self._actors(sid,executor):actor.close()
            with self.lock:
                if sid in self.sessions:self.sessions[sid]['closed']=True;self._write_descriptor(sid)
            self._changed(sid,'state')
            return True if conditional or service=='agent' else None
        if method=='getSessionLifecycle':return self._lifecycle(sid)
        if method in ('setModel','setThoughtLevel','setMode'):return self._configure(service,method,params,sid,bridge,executor)
        if method=='getTaskConfigOptions':return self._config_options(sid)
        if method in ('sendPrompt','compactSession'):
            result=self._send(method,params,sid,bridge,executor)
            if service=='agent' and method=='sendPrompt':return {'sessionId':sid,'accepted':True,'stateRevision':self.projection.session_snapshot(sid)['runtime']['stateRevision']}
            return result
        if method=='stopGeneration':
            runs=getattr(self.server,'runs',None)
            if runs is not None:
                with runs.lock:ids=[key for key,row in runs.rows.items() if row['sessionId']==sid and not row['done'] and (not params.get('runId') or params['runId']==key)]
                for key in ids:runs.cancel(key)
            return None
        raise ModelError(409,'native_capability_unavailable','此原生操作仍需对应内核的官方控制接口')

    def _storage_call(self,method,params):
        from native_storage import NativeStorage
        storage=NativeStorage(self.server)
        if method=='releaseSessionsUnderDirectory':return storage.release_sessions_under_directory(params)
        ids,paths=storage._params(params)
        if method=='measureSessionData':
            tree=self._local('project','readTree',[{'includeDeleted':True,'includeTasks':False}])
            known={workspace for workspace,_sid in storage._known()}
            known.update(str(Path(root['rootPath']).resolve()) for project in tree['projects'] for root in project['roots'] if not project.get('hostId') or project['hostId']=='local')
            if any(path not in known for path in paths):raise ModelError(403,'storage_workspace_unregistered','测量目录必须属于已登记的本机项目或已有会话')
            return storage.measure_session_data(params)
        target=params.get('workspace')
        if not isinstance(target,dict) or target.get('workspaceIdentity') or not isinstance(target.get('workspacePath'),str) or not Path(target['workspacePath']).is_absolute():raise ModelError(400,'invalid_workspace','删除数据需要实际本机工作区')
        normalized={**params,'workspace':{'workspacePath':str(Path(target['workspacePath']).resolve())}}
        allowed=self._local('nativeStoragePolicy','authorizePurge',[normalized])
        if set(ids)-set(allowed['sessionIds']) or set(paths)-{row['workspacePath'] for row in allowed['directories']}:
            raise ModelError(403,'project_data_requires_removed','此接口仅清理原项目数据合同授权的已移除项目；单会话永久删除请使用归档预览/CAS流程')
        return storage.purge_session_data(normalized)

    def _reconcile_sessions(self,params):
        identifiers=params.get('sessionIds')
        if not isinstance(identifiers,list) or len(identifiers)>256 or any(not isinstance(value,str) or not value for value in identifiers):
            raise ModelError(400,'invalid_session_ids','会话对账需要至多256个真实标识')
        summaries={row['sessionId']:row for row in self.projection.session_summaries(requested_ids=identifiers)}
        result=[]
        for sid in identifiers:
            summary=summaries.get(sid)
            if summary is None:
                result.append({'sessionId':sid,'exists':False,'deleted':False});continue
            stored=self._local('tasks','getTaskMeta',[{'taskId':sid,'workspacePath':self.server.workspace.root}])
            result.append({'sessionId':sid,'exists':True,'deleted':bool(stored and stored.get('deleted')),
                # Natsum's unnamed draft/first-input excerpt is the original
                # protocol's default title. Named titles carry an explicit
                # custom/generated fact in session_titles or native metadata.
                'title':summary['title'],'titleSource':summary.get('titleSource','default'),'createdAt':summary['createdAt'],
                'updatedAt':summary['lastActivityAt'],
                **({'parentSessionId':summary['parentSessionId']} if summary.get('parentSessionId') else {}),
                **({'lastOutcome':summary['lastOutcome']} if summary.get('lastOutcome') else {})})
        return self._local('nativeProtocol','validateReconcile',[{'sessions':result}])

    def _conversation_call(self,method,params,request=None):
        return self._snapshot_call(method,params,request or {},self.conversation_subscriptions)

    def _index_call(self,method,params,request=None):
        return self._snapshot_call(method,params,request or {},self.index_subscriptions)

    def _config_call(self,method,params,request=None):
        return self._snapshot_call(method,params,request or {},self.config_subscriptions)

    def _snapshot_call(self,method,params,request,registry):
        mobile=_remote_client.get()
        attachment=request.get('attachmentId')
        if attachment is not None and (not isinstance(attachment,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',attachment)):
            raise ModelError(400,'invalid_attachment','服务连接标识无效')
        with self.lock:
            if method.startswith('subscribe'):
                row=dict(initial=True,seq=0,ordinal=0,mobile=mobile,attachment=attachment,touched=time.monotonic())
                if registry is self.conversation_subscriptions:
                    sid=params.get('sessionId') or params.get('taskId')
                    if not isinstance(sid,str) or not sid or len(sid)>256:
                        raise ModelError(400,'invalid_session','会话标识无效')
                    if len(registry)>=64:raise ModelError(409,'subscription_capacity','会话订阅已达容量')
                    row.update(sessionId=sid,fingerprint=None)
                elif registry is self.index_subscriptions:row['scope']=params.get('subscriberScope')
                identifier=uuid4().hex
                registry[identifier]=row
            else:
                identifier=params.get('subscriptionId')
                row=registry.get(identifier) if isinstance(identifier,str) else None
                if row and (row.get('mobile',False),row.get('attachment'))!=(mobile,attachment):
                    raise ModelError(409,'subscription_expired','订阅属于其他连接，请重新订阅')
                if method.startswith('unsubscribe'):
                    if row:registry.pop(identifier,None)
                    return None
                if not row:raise ModelError(409,'subscription_expired','订阅已结束，请重新订阅')
                row.update(initial=True,touched=time.monotonic())
        self.dirty.set()
        return {'ack':{'subscriptionId':identifier,'mode':'snapshot','logEpoch':self.epoch}}

    def _conversation_frames(self,subscriptions):
        for identifier,row in subscriptions:
            sid=row['sessionId']
            try:snapshot=self.projection.conversation_snapshot(sid,self.epoch)
            except ModelError as error:
                if error.status!=404:raise
                with self.lock:
                    if self.conversation_subscriptions.get(identifier) is row:self.conversation_subscriptions.pop(identifier,None)
                continue
            fingerprint=json.dumps(snapshot,sort_keys=True,ensure_ascii=False)
            deliveries=[{}] if fingerprint!=row.get('fingerprint') or row.get('initial') else []
            with self.lock:live=row.pop('pluginEvents',[])
            if live:
                from native_control import sandbox_account
                current=sandbox_account(self.server)
                deliveries.extend({'deltas':[delta]} for account,delta in live if account==current)
            for extra in deliveries:
                with self.lock:
                    if self.conversation_subscriptions.get(identifier) is not row:break
                    self.conversation_sequence+=1
                    sequence=self.conversation_sequence
                frames=self._local('nativeProjection','buildConversationFrames',[{'snapshot':snapshot,'subscriptionId':identifier,
                    'seq':sequence,'fromSeq':row.get('seq',0),'sentAt':int(time.time()*1000),
                    'deliveryKind':'initial' if row.get('initial',False) else 'online',
                    'logicalFrameOrdinal':row.get('ordinal',0)+1,**extra}])
                with self.lock:
                    if self.conversation_subscriptions.get(identifier) is not row:break
                    for frame in frames:self._emit('agent','onDynamicConversationFrame',None,frame,subscription=row)
                    row.update(initial=False,seq=sequence,ordinal=row.get('ordinal',0)+1,fingerprint=fingerprint)

    def _mcp(self,method,params):
        bridge=getattr(self.server,'mcp',None)
        if bridge is None:
            if method=='setWorkspaceMcpTrust':return {'accepted':False,'reasonCode':'workspace_mcp_trust_unavailable'}
            return {'statuses':{}}
        if method=='setWorkspaceMcpTrust':
            name=params.get('serverName');digest=params.get('declarationDigest')
            try:
                bridge.manage({'op':'enable' if params.get('trusted') is True else 'disable','server':name,'digest':digest})
                return {'accepted':True}
            except ModelError as error:
                if error.code in ('mcp_stale','stale_definition','mcp_config_changed'):return {'accepted':False,'reasonCode':'workspace_mcp_declaration_changed'}
                raise
        from datetime import datetime,timezone
        now=datetime.now(timezone.utc).isoformat().replace('+00:00','Z')
        statuses={}
        for row in bridge.manage({'op':'status'})['servers']:
            transport='http' if row.get('transport') in ('http','streamable-http') else row.get('transport','stdio')
            if transport not in ('http','sse','stdio'):transport='stdio'
            statuses[row['id'] if 'id' in row else row['name']]={
                'status':'connected' if row['enabled'] else 'untrusted','transport':transport,
                'toolCount':len(row.get('tools',[])),'updatedAt':now,
                'workspaceTrust':{'declarationDigest':row['digest'],'sourcePaths':[str(bridge.path)],
                    'display':row.get('display') or row.get('name') or row.get('id'),
                    'trusted':row['enabled'],'configuredEnabled':True,'transport':transport}}
        return {'statuses':statuses}

    @staticmethod
    def _model_catalog(bridge):
        result=[]
        for model in bridge.models():
            formats=model.get('inputFormats') or ['text']
            item={'ref':{'providerId':model.get('provider') or 'oMLX','modelId':model['id']},'label':model.get('label') or model.get('name') or model['id'],
                  'providerLabel':model.get('provider') or 'oMLX','properties':{'inputFormat':{key:kind in formats for key,kind in [('supportsText','text'),('supportsImage','image'),('supportsVideo','video'),('supportsAudio','audio'),('supportsPdf','pdf')]},
                  'outputFormat':{'supportsText':True}}}
            for key in ('contextWindow','maxOutputTokens'):
                if type(model.get(key)) is int and model[key]>0:item[key]=model[key]
            if model.get('efforts'):
                item['reasoning']={'levels':[{'value':value,'label':value} for value in model['efforts']]}
                if model.get('defaultEffort'):item['reasoning']['defaultLevel']=model['defaultEffort']
            if not model.get('loaded',False):item['disabledReason']='模型尚未就绪'
            result.append(item)
        return result

    def _config_options(self,sid):
        return self.projection.task_snapshot(sid).get('configOptions',[])

    def _zcode_goal(self,params,bridge,account,request):
        """Use the same goal owner for a fresh composer, V4 and resumed sessions."""
        sid=self._sid(params)
        action=params.get('action')
        if action not in ('set','replace','pause','resume','show','clear'):
            raise ModelError(400,'invalid_goal_action','目标操作无效')
        input_id=params.get('inputId') or uuid4().hex
        if not isinstance(input_id,str) or not input_id.strip() or len(input_id)>256:
            raise ModelError(400,'invalid_input_id','目标输入标识无效')
        objective=params.get('objective')
        if action in ('set','replace') and (not isinstance(objective,str) or not objective.strip()):
            raise ModelError(400,'invalid_objective','请填写目标')
        with self.lock:
            configuration_lock=self.configuration_locks.setdefault(sid,threading.RLock())
        with configuration_lock:
            descriptor=self.sessions.get(sid,{})
            if action!='set' and descriptor.get('executor')!='zcode':
                raise ModelError(404,'goal_missing','当前会话没有 ZCode 目标')
            selected=self._selection(params,sid)
            target={'sessionId':sid,'selection':selected}
            if action in ('set','replace','resume'):
                values=self.server.preferences.call({},self.server.history)['values']
                current=self.server.modes.change({'op':'get','sessionId':sid},values)
                if current['plan']['active']:
                    raise ModelError(409,'plan_goal_conflict','请先退出计划模式')
                if values.get('plugin.ui-goal') is False:
                    raise ModelError(403,'plugin_disabled','目标插件已停用')
                # Initialize the selected kernel and retain its real MCP,
                # permission and account bindings before the first V4 input.
                actor=self._initialize(target,sid,bridge,'zcode')
            else:
                actor=self._authorized_actor(target,bridge,'zcode',manage_existing=True)
            native=self.sessions[sid].get('nativeSessionId') or sid
            def read():
                raw=actor.request('session/read',{'sessionId':native})
                return self.protocol_owner._view(raw,sid)
            snapshot=read()
            goal=snapshot.get('projection',{}).get('target') or {}
            if (params.get('expectedTargetId') not in (None,goal.get('targetId')) or
                params.get('expectedRevision') not in (None,snapshot['runtime']['stateRevision'])):
                raise ModelError(409,'stale_goal','目标已变更，请重新打开')
            if action=='show':
                # The original session/goal show rejects an active turn.
                # session/read has the authoritative target while it runs.
                return {'snapshot':snapshot,'response':goal.get('objective',''),'startedTurn':False}
            if action!='set' and not goal:
                raise ModelError(409,'goal_missing','当前会话没有可修改的目标')
            path=self.server.workspace.root
            client_mode=request.get('trustedClientMode','desktop-continuous')
            def call(method,args):
                return self._facade(method,[{'workspacePath':path,**args}],account,client_mode,request.get('attachmentId'))
            if action in ('set','replace'):
                envelope={'workspace':{'workspacePath':path,'workspaceKey':path},'sessionId':sid,
                    'clientId':'natsum-goal','commandId':input_id,'issuedAt':int(time.time()*1000),
                    'type':'sendGoalCommand','payload':{'text':objective,'modelSelection':selected}}
                result=call('sendConversationCommandV4',{'envelope':envelope})
                if result.get('status') not in ('accepted','duplicate'):
                    raise ModelError(409,result.get('reasonCode') or 'goal_command_failed',result.get('message') or '目标操作未完成')
                snapshot=read()
                return {'snapshot':snapshot,'response':'','startedTurn':result['status']=='accepted'}
            return call('goalSession',{'sessionId':sid,'action':action,'inputId':input_id,
                **({'expectedRevision':params['expectedRevision']} if params.get('expectedRevision') is not None else {})})

    def _gateway_goal(self,sid,bridge,action,objective=None,selection=None):
        # Follow the Gateway's own goal driver. It creates its own native turns.
        target={'sessionId':sid,**({'selection':selection} if selection else {})}
        agent=self._native_remote('describe',target,bridge,'dsh')['nativeSessionId']
        def invoke(method,**args):
            response=self._native_remote('invoke',{**target,'namespace':'goals','method':method,
                'args':{'agentId':agent,**args}},bridge,'dsh')
            if not response.get('ok'):
                raise ModelError(409,'goal_command_failed',(response.get('error') or {}).get('message') or '目标操作未完成')
            return response.get('value')
        if action=='create':return invoke('create',request={'objective':objective})
        goal=invoke('get')
        if not goal:raise ModelError(409,'goal_missing','当前会话没有可修改的目标')
        return invoke(action,ref={k:goal[k] for k in ('id','revision')})

    def _session_goal(self,sid,params):
        action=params.get('action')
        if action not in ('set','replace','show','pause','resume','clear'):
            raise ModelError(400,'invalid_goal_action','目标操作无效')
        prefs=self.server.preferences.call({},self.server.history)['values']
        with self.lock:
            snapshot=self.projection.session_snapshot(sid)
            revision=snapshot['runtime']['stateRevision']
            if params.get('expectedRevision') not in (None,revision):
                raise ModelError(409,'stale_revision','目标状态已变化，请重新读取')
            state=self.server.modes.change({'op':'get','sessionId':sid},prefs)
            goal=state.get('goal')
            if action!='show':
                op={'set':'create','replace':'edit'}.get(action,action)
                change={'op':op,'sessionId':sid}
                if op!='create':
                    if not goal:raise ModelError(409,'goal_missing','当前会话没有可修改的目标')
                    change['ref']={k:goal[k] for k in ('id','revision')}
                if op in ('create','edit'):change['objective']=params.get('objective')
                state=self.server.modes.change(change,prefs)
                self.sessions.setdefault(sid,{})['revision']=revision+1
                self._write_descriptor(sid)
                self._changed(sid,'state')
            snapshot=self.projection.session_snapshot(sid)
            target=snapshot['projection'].get('target')
            return {'response':target['objective'] if target else '当前会话未设置目标','snapshot':snapshot,'startedTurn':False}

    def _configure(self,service,method,params,sid,bridge,executor):
        with self.lock:configuration_lock=self.configuration_locks.setdefault(sid,threading.RLock())
        with configuration_lock, admit(self.server,sid,cwd=self.sessions.get(sid,{}).get('cwd') or self.server.workspace.root):
            return self._configure_owned(service,method,params,sid,bridge,executor)

    def _configure_owned(self,service,method,params,sid,bridge,executor):
        snapshot=self.projection.session_snapshot(sid)
        expected=params.get('expectedRevision')
        if expected is not None and expected!=snapshot['runtime']['stateRevision']:raise ModelError(409,'stale_revision','会话设置已变化，请重新读取')
        selected=self._selection(params if method=='setModel' else {},sid)
        if method=='setThoughtLevel':selected.setdefault('options',{})['reasoningLevel']=params.get('thoughtLevel')
        current=snapshot['settings']['model'].get('current')
        actors=self._actors(sid,executor)
        for actor in actors:
            with actor.lock:
                if not actor.ready.is_set() or (actor.actor_background or {}).get('active') or getattr(actor.resources.server,'model_active',0) or any(not row['settled'] or row.get('pending') for row in actor.requests.values()):
                    raise ModelError(409,'native_configuration_busy','原生会话仍有运行任务，完成或明确停止后才能切换配置')
        if method=='setMode':
            mode=params.get('mode')
            if mode is None:raise ModelError(400,'invalid_mode','会话模式无效')
            preferences=self.server.preferences.call({},self.server.history)['values']
            self._apply_mode(sid,params,preferences,executor,expected_revision=params.get('modeRevision'))
            with self.lock:self.sessions.setdefault(sid,{})['mode']=mode
        else:
            with self.lock:self.sessions.setdefault(sid,{})['selection']=selected
        if actors:
            # 模式在上面已经提交。重连原内核时不再把同一切换当成第二次写权限请求。
            initialize={k:v for k,v in params.items() if k not in ('mode','planEnabled','modeRevision')}
            self._initialize({**initialize,'selection':selected},sid,bridge,executor)
        with self.lock:
            self.sessions[sid]['revision']=snapshot['runtime']['stateRevision']+1
            self._write_descriptor(sid)
        self._changed(sid,'state')
        return self._config_options(sid) if service=='tasks' and method=='setModel' else None if service=='tasks' else self.projection.session_snapshot(sid)

    def _send(self,method,params,sid,bridge,executor,*,admitted=False,host_source=None):
        with (nullcontext() if admitted else admit(self.server,sid,cwd=self.sessions.get(sid,{}).get('cwd') or self.server.workspace.root)):
            return self._send_owned(method,params,sid,bridge,executor,host_source=host_source)

    def _send_owned(self,method,params,sid,bridge,executor,*,codex_goal=None,host_source=None,goal_followup=False):
        # Route through the same Natsum native dispatch/Runs owner as chat. No
        # second scheduler, generation loop, history writer or model fallback.
        request_id=params.get('queryId') or params.get('inputId') or uuid4().hex
        content=params.get('content')
        if method=='compactSession':content='/compact'+(' '+params['instructions'] if params.get('instructions') else '')
        if not isinstance(content,str) or not content.strip():raise ModelError(400,'invalid_prompt','消息正文无效')
        existing=getattr(self.server,'runs',None)
        if existing is not None:
            with existing.lock:
                if request_id in existing.rows:
                    if existing.rows[request_id]['sessionId']!=sid:raise ModelError(409,'duplicate_request','请求标识属于其他会话')
                    return {'commandId':request_id,'status':'duplicate','revisionAtDecision':self.sequence}
        files=self.attachments.resolve(sid,params.get('attachments') or [])
        refs=params.get('context_refs')
        if refs:
            from native_shared_context import materialize,attach
            markdown=materialize(self,sid,refs)
        turn={'text':content,**({'sharedContextRefs':refs} if refs else {})}
        if files:
            from runs import queue_input_text
            turn['textAttachments']=files
            content=queue_input_text(turn)
        from queue_commands import submission_policy
        policy=submission_policy(params)
        _request_id,active,payload,selection=self._prepare(params,sid,bridge,executor,request_id=request_id,operation='turn')
        if goal_followup:self._goal_followup(sid,active)
        if policy:active.input_intent=policy
        if getattr(active,'knowledge_lock',None) is not None:
            from knowledge.tools import set_query
            set_query(active,turn['text'] if method=='sendPrompt' and not host_source and not policy.get('backgroundDispatch') else '')
        if (method=='sendPrompt' and not host_source and not _remote_client.get() and not policy.get('backgroundDispatch')
                and not content.lstrip().startswith('/')):
            from native_browser import browser_owner
            active.host_context=browser_owner(self.server).ambient(sid,self.server.workspace.root,bridge,active.cancelled)
        active.input_files=files
        if host_source:active.host_input_source=copy.deepcopy(host_source)
        if codex_goal:active.runtime_context['codexGoal']=codex_goal
        payload['messages']=[*payload.get('messages',[])[:-1],{'role':'user','content':content}]
        if method=='sendPrompt' and (host_source or files or refs):
            from queue_commands import protect_compact_text
            protect_compact_text(payload,{**turn,'source':host_source})
        if refs and active.executor!='zcode':payload['messages']=attach(payload['messages'],markdown)
        from agents import agent_stream
        from runs import Runs
        with self.server.runs_lock:
            if self.server.runs is None:self.server.runs=Runs(self.server,self.server.history.filename)
            runs=self.server.runs
        with runs.lock:
            if request_id in runs.rows:return {'commandId':request_id,'status':'duplicate','revisionAtDecision':self.sequence}
        mode=active.runtime_context['permission']
        preferences=self.server.preferences.call({},self.server.history)['values']
        stream=agent_stream(self.server,request_id,active,payload,mode,
            {**preferences,'sessionPreset':active.runtime_context['preset'],'planMode':active.runtime_context['planMode']},
            team_enabled=active.runtime_context['teamEnabled'],team_guard=lambda:self.server.modes.team_enabled(sid))
        try:runs.start(request_id,sid,active,payload,stream,selection['providerId'],'plan' if active.runtime_context.get('planMode') else 'chat',turn)
        except Exception:stream.close();active.cancel();raise
        with self.lock:
            if sid in self.sessions:self.sessions[sid]['persistence']='immediate';self._write_descriptor(sid)
        self._changed(sid,'state')
        if method=='compactSession':
            for _frame in runs.events(request_id):pass
            with runs.lock:turn=copy.deepcopy(runs.rows[request_id]['turn'])
            if turn['state']!='completedSuccess':raise ModelError(503,'native_compaction_failed',turn.get('error','原生压缩没有完成；原会话保留'))
            return {'response':turn.get('answer',''),'snapshot':self.projection.session_snapshot(sid),
                    'compact':{'state':'accepted','inputId':request_id}}
        return {'commandId':request_id,'status':'accepted','revisionAtDecision':self.sequence}

    def _authorized_actor(self,params,bridge,executor,*,register_model=False,bind_input=False,manage_existing=False):
        sid=self._sid(params)
        with admit(self.server,sid,cwd=self.sessions.get(sid,{}).get('cwd') or self.server.workspace.root), registering(self.server,sid):
            request_id,active,payload,_selection=self._prepare(params,sid,bridge,executor)
            try:
                digest=authority(bridge,active)
                for actor in self._actors(sid,executor):
                    if getattr(actor,'authority',None)!=digest:continue
                    # Inspection and stopping a goal must reach its owning
                    # process, even after the user has narrowed the next turn.
                    if manage_existing:
                        return actor
                    # DSH Gateway and ZCode both bind permissions at process
                    # creation. A matching account alone cannot authorize reuse.
                    context=actor.resources.context
                    if any(context.get(key)!=active.runtime_context.get(key)
                           for key in ('permission','planMode','preset','teamEnabled','approvalPrompts')):
                        continue
                    if executor=='dsh':
                        source,_=actor.lookup()
                        if bool(getattr(source,'remote_client',False))!=bool(active.remote_client):
                            continue
                    if executor=='zcode':
                        if register_model or bind_input:
                            prior,policy=actor.lookup()
                            if register_model and policy.get('model')!=payload.get('model'):
                                actor.request('natsum/host/register-model',{
                                    'modelId':payload['model'],'limits':active.model_limits,
                                    'effort':payload.get('reasoning_effort'),
                                    'modelConfig':getattr(active,'native_model_config',None)})
                            if bind_input and (any(policy.get(k)!=payload.get(k) for k in ('model','reasoning_effort'))
                                    or getattr(prior,'model_api_type',None)!=getattr(active,'model_api_type',None)):
                                continue
                    return actor
            finally:bridge.finish(request_id,active)
            return self._initialize(params,sid,bridge,executor,admitted=True)

    def _verify_remote_authority(self,actor,params,bridge):
        sid=self._sid(params)
        if actor.dead.is_set():raise ModelError(410,'native_producer_closed','原生流所属进程已结束')
        with admit(self.server,sid,cwd=self.sessions.get(sid,{}).get('cwd') or self.server.workspace.root):
            request_id,active,_payload,_selection=self._prepare(params,sid,bridge,'dsh')
            try:
                if authority(bridge,active)!=actor.authority:
                    raise ModelError(403,'native_authority_mismatch','此原生流属于其他账号，不能借用原账号路由')
            finally:bridge.finish(request_id,active)

    def _native_remote(self,method,params,bridge,executor):
        if executor!='dsh':raise ModelError(409,'native_remote_adapter_incomplete','此远程合同目前只接入原生 DSH Gateway')
        sid=self._sid(params);identifier=params.get('id')
        if method.startswith('stream/') and (not isinstance(identifier,str) or not identifier or len(identifier)>256):
            raise ModelError(400,'invalid_native_stream','原生流标识无效')
        stream_key=(sid,identifier)
        with self.lock:
            now=time.monotonic()
            for key,row in list(self.remote_streams.items()):
                if row['actor'].dead.is_set() or row.get('ended',now)>0 and now-row.get('ended',now)>120:self.remote_streams.pop(key,None)
            bound=self.remote_streams.get(stream_key) if method.startswith('stream/') else self.remote_requests.get((sid,str(params.get('id')))) if method=='cancel' else None
        if bound:
            actor=bound['actor'];self._verify_remote_authority(actor,params,bridge)
        elif method in ('stream/push','stream/end','stream/cancel','cancel'):
            raise ModelError(410,'native_producer_unknown','原生操作的所属进程记录已结束，请重新打开原生流')
        elif method=='invoke' and params.get('namespace')=='goals' and params.get('method') in ('create','resume'):
            # The previous turn can have the same model and account but a
            # different desktop/Pocket authority. Bind this caller anew.
            target={'sessionId':sid,**{key:params[key] for key in ('selection','modelSelection') if key in params}}
            actor=self._initialize(target,sid,bridge,'dsh')
        else:
            manage=method=='describe' or (method=='invoke' and params.get('namespace')=='goals'
                                          and params.get('method') in ('get','pause','clear'))
            actor=self._authorized_actor(params,bridge,'dsh',manage_existing=manage)
        if method=='stream/open':
            with self.lock:
                if not bound and len(self.remote_streams)>=512:raise ModelError(409,'native_stream_capacity','原生流已达容量')
                self.remote_streams.setdefault(stream_key,{'actor':actor,'sessionId':sid})
        request_key=(sid,str(params.get('requestId')))
        if method in ('invoke','fetch') and params.get('requestId'):
            with self.lock:
                if request_key in self.remote_requests:raise ModelError(409,'duplicate_native_request','此原生请求正在执行')
                self.remote_requests[request_key]={'actor':actor,'sessionId':sid}
        try:
            result=actor.request('natsum/remote/'+method,{key:copy.deepcopy(value) for key,value in params.items() if key not in ('sessionId','workspacePath','workspaceIdentity','executor','selection','modelSelection')})
        except Exception:
            if method=='stream/open' and not bound:
                with self.lock:self.remote_streams.pop(stream_key,None)
            raise
        finally:
            if method in ('invoke','fetch') and params.get('requestId'):
                with self.lock:self.remote_requests.pop(request_key,None)
        if (method=='invoke' and params.get('namespace')=='goals' and params.get('method') in ('create','clear')
                and isinstance(result,dict) and result.get('ok')):
            self._remember_goal_owner(sid,'dsh','set' if params['method']=='create' else 'clear')
        if method=='describe' and isinstance(result,dict):
            descriptor=self.sessions.get(sid,{})
            native_sid=descriptor.get('nativeSessionId') if descriptor.get('executor')=='dsh' else None
            return {**result,'natsumSessionId':sid,'nativeSessionId':native_sid or actor.native_session_id}
        return result

    def host_plugin_query(self,params,*,bridge=None):
        """Trusted Host only: options may contain secrets, never public RPC."""
        if not isinstance(params,dict) or params.get('method')!='plugins/readUserOptions':
            raise ModelError(400,'invalid_plugin_host_query','插件 Host 查询无效')
        body=params.get('params')
        if not isinstance(body,dict) or set(body)!={'pluginId'} or not isinstance(body['pluginId'],str):
            raise ModelError(400,'invalid_plugin_host_query','插件标识无效')
        actor=self._management_actor()
        return actor.request('plugins/readUserOptions',copy.deepcopy(body))

    def native_fetch_endpoint(self,params,*,bridge=None,remote=False):
        """Private Host-only endpoint; never included in public describe/call."""
        with _client_scope(remote):
            actor=self._authorized_actor(params,bridge,'dsh')
            return actor.request('natsum/remote/endpoint',{})

    def protocol_call(self,params,*,bridge=None):
        """Private original Agent transport; never a public renderer RPC."""
        from native_protocol_owner import NativeProtocolOwner
        with self.lock:
            if not hasattr(self,'protocol_owner'):self.protocol_owner=NativeProtocolOwner(self)
            owner=self.protocol_owner
        with _client_scope(params.get('trustedClientMode')=='web-remote-replayable'):
            return owner.call(params,bridge)

    def host_browser_call(self,method,args,*,bridge=None):
        """Capability-only registration and response from the physical Host."""
        if not isinstance(args,list) or len(args)!=1 or not isinstance(args[0],dict):raise ModelError(400,'invalid_browser_host','Browser Host 参数无效')
        from native_browser import browser_owner
        return browser_owner(self.server).call(method.removeprefix('browser.'),args[0],self.server.workspace.root,bridge)

    def _control_actor(self,params,bridge,executor):
        sid=params.get('sessionId') or params.get('taskId')
        if not sid:
            with self.lock:
                sid=next((key for key,row in reversed(self.sessions.items()) if executor in ('auto','model',row.get('executor'))),None)
        sid=sid or 'native-settings'
        return self._authorized_actor({**params,'sessionId':sid},bridge,executor)

    def _management_actor(self):
        """A genuine official control plane with empty provider configuration."""
        from native_control import ZCodeControl
        root=getattr(self.server,'owner',self.server)
        with root.native_services_lock:
            control=vars(root).get('zcode_control')
            if control is None or control.dead.is_set():
                if control is not None:control.close()
                def notify(frame):
                    contexts=[root]
                    registry=vars(root).get('workspace_contexts')
                    if registry is not None:
                        with registry.lock:contexts.extend(registry.contexts.values())
                    for context in contexts:
                        service=vars(context).get('native_services')
                        if service is not None and not service.closed.is_set():service._actor_event('', 'zcode',frame)
                control=ZCodeControl(root.data_root or Path(__file__).resolve().parents[2]/'runtime',root.workspace.root,notify)
                root.zcode_control=control
            return control

    def _mcp_ui_permission(self,actor,packet):
        from native_control import SandboxTool
        with self.lock:
            actions=[action for action in self._mcp_ui_actions.values() if action.actor is actor]
        SandboxTool.respond(actions,packet,lambda key,result:actor.request('natsum/host/respond',{'id':key,'result':result}))

    def _mcp_ui_request(self,params,bridge,method,wire,*,attachment=None):
        """Keep an MCP instance on the exact process which opened it."""
        import weakref
        from native_protocol_owner import native_workspace
        from native_control import SandboxTool,sandbox_account
        sid=self._sid(params)
        workspace=self.server.workspace.root
        account=sandbox_account(self.server)
        if method=='mcp/uiOpenInstance':
            descriptor,_,turns,_=self.projection._thin_facts(sid)
            executor=(turns[-1].get('executor') if turns else None) or descriptor.get('executor')
            if executor=='zcode':
                actor=self._control_actor(params,bridge,'zcode')
                descriptor=self.sessions.get(sid,{})
                target=native_workspace({**wire,'sessionId':descriptor.get('nativeSessionId') or sid},descriptor)
                result=actor.request(method,target)
            else:
                actor=self._management_actor()
                target=wire
                result=actor.sandbox_request(workspace,sid,method,target)
            from native_sampling import AppSampling
            with actor.lock:
                if not hasattr(actor,'app_sampling'):actor.app_sampling=AppSampling()
                sampling=actor.app_sampling
            sample_key=(workspace,sid,result['token'])
            sampling.register(sample_key)
            with self.lock:
                self._zcode_ui_instances[sid,result['token']]={
                    'sampling':sampling,'sampleKey':sample_key,'attachment':attachment,
                    'actor':weakref.ref(actor),'managed':executor!='zcode','account':account,
                    'sessionId':target['sessionId'],'workspace':target['workspace'],
                    'instance':result,'serverName':wire['serverName'],'pluginId':wire['pluginId']}
            return result
        key=(sid,(wire.get('instance') or {}).get('token'))
        with self.lock:bound=self._zcode_ui_instances.get(key)
        actor=bound and bound['actor']()
        if not actor or actor.dead.is_set():
            if bound:bound['sampling'].release(bound['sampleKey'])
            with self.lock:self._zcode_ui_instances.pop(key,None)
            raise ModelError(409,'inactive_sandbox','交互页面所属的原生会话已关闭')
        closing=method=='mcp/uiCloseInstance'
        if (not closing and account!=bound['account'] or
                any(bound[k]!=wire.get(k) for k in ('instance','serverName','pluginId'))):
            raise ModelError(403,'sandbox_mismatch','交互页面不属于此账号或应用')
        target={**wire,'sessionId':bound['sessionId'],'workspace':bound['workspace']}
        def watch_instance():
            if not bound['managed']:
                return actor.plugin_ui.attach(self,sid,bound['sessionId'],bound['workspace'],bound['instance'])
            # Use the same lifecycle lock as close. No RPC may attach a feed
            # to a deferred session after its last page has been released.
            with actor.sandbox_lock:
                session=actor.sandbox_sessions.get((workspace,sid))
                if not session or key[1] not in session['tokens']:
                    raise ModelError(409,'inactive_sandbox','交互页面已关闭')
                actor.plugin_ui.attach(self,sid,session['sid'],bound['workspace'],bound['instance'])
        if method in ('mcp/uiSubscribeResource','mcp/uiRegisterAppTools'):
            watch_instance()
        if closing and not bound['sampling'].release(bound['sampleKey'],only_if_idle=wire.get('onlyIfIdle',False)):
            return {'closed':False}
        action=None
        with self.lock:
            if method=='mcp/uiCallTool':
                action=SandboxTool(self,sid,target,actor,account)
                self._mcp_ui_actions[action.id]=action
            if closing and not wire.get('onlyIfIdle') or method=='mcp/uiCancelCall':
                for active in self._mcp_ui_actions.values():
                    if (active.sid,active.token)==key and (closing or active.call_id==wire.get('callId')):
                        active.cancelled.set()
        try:
            result=(actor.sandbox_request(workspace,sid,method,target,action) if bound['managed']
                    else actor.request(method,target))
            if method=='mcp/uiValidateInstance' and params.get('bindNatsumRenderer') is True:
                if params.get('trustedClientMode')=='web-remote-replayable' or not isinstance(attachment,str) or not attachment:
                    raise ModelError(403,'sandbox_mismatch','交互页面只能绑定桌面连接')
                with self.lock:
                    if bound.get('rendererBound') and bound['attachment']!=attachment:
                        raise ModelError(403,'sandbox_mismatch','交互页面属于另一个桌面连接')
                    bound.update(attachment=attachment,rendererBound=True)
                # Activity and server invalidation are live even for pages
                # that have no app tools or subscribed resources.
                watch_instance()
            if closing and (result.get('closed') or not wire.get('onlyIfIdle')):
                with self.lock:self._zcode_ui_instances.pop(key,None)
                if not bound['managed']:actor.plugin_ui.release(key[1])
                bound['sampling'].release(bound['sampleKey'])
            return result
        finally:
            if action:
                action.cancelled.set()
                with self.lock:self._mcp_ui_actions.pop(action.id,None)

    def _original_protocol(self,method,params,bridge,executor,*,attachment=None):
        if executor!='zcode':raise ModelError(409,'native_protocol_adapter_incomplete','此官方协议映射接入 ZCode 运行时；其他内核使用各自的官方 API')
        wire_params={**params,'workspacePath':self.server.workspace.root}
        if params.get('sessionId'):wire_params['sessionId']=self.sessions.get(params['sessionId'],{}).get('nativeSessionId') or params['sessionId']
        encoded=self._local('nativeProtocol','encode',[{'method':method,'params':wire_params}])
        if method=='getSkillReferenceCatalog':
            result=self._reference_catalog(encoded['method'],params)
            return self._local('nativeProtocol','decode',[{'method':method,'value':result}])
        from native_control import MCP_UI_METHODS
        if encoded['method'] in MCP_UI_METHODS and params.get('sessionId'):
            result=self._mcp_ui_request(params,bridge,encoded['method'],encoded['params'],attachment=attachment)
            return self._local('nativeProtocol','decode',[{'method':method,'value':result}])
        readonly=method in NATIVE_READ_METHODS
        if readonly and params.get('sessionId'):
            # Cold V4 reads check the same managed checkout lineage as resume.
            # The original Host owns the public workspace, not the checkout.
            from native_protocol_owner import native_workspace
            native_workspace(encoded['params'],self.sessions.get(params['sessionId'],{}))
        from native_storage import NativeStorage
        with NativeStorage(self.server).lock if readonly else nullcontext():
            actor=(self._management_actor() if method in SHARED_PROTOCOL or encoded['method'].startswith('plugins/')
                   else self._read_zcode_actor(params) if readonly else self._control_actor(params,bridge,executor))
            try:result=actor.request(encoded['method'],encoded['params'])
            finally:
                if getattr(actor,'read_only',False):actor.close()
        return self._local('nativeProtocol','decode',[{'method':method,'value':result}])

    def _read_zcode_actor(self,params,*,storage=False,share_session=None):
        sid=self._sid(params)
        actors=self._actors(sid,'zcode')
        if not actors:
            descriptor=self.sessions.get(sid,{})
            owner=descriptor.get('nativeProfileOwner')
            if owner:actors=self._actors(owner,'zcode')
        if len(actors)>1:raise ModelError(409,'native_identity_ambiguous','该会话存在多个原生身份，未猜测读取目标')
        if actors:return actors[0]
        if params.get('residency')=='resident-only':raise ModelError(409,'proto.sessionNotResident','原生会话不在内存中；此请求未启动只读进程')
        descriptor=self.sessions.get(sid,{})
        owner=descriptor.get('nativeProfileOwner') or sid
        if re.fullmatch(r'[A-Za-z0-9_-]{1,256}',owner) is None:raise ModelError(400,'invalid_session','原生会话目录标识无效')
        profiles=[path for path in (self.descriptor_root/owner/'zcode/native-state').glob('*') if path.is_dir() and not path.is_symlink() and (path/'sessions.db').is_file()]
        if len(profiles)!=1:raise ModelError(409,'native_identity_unavailable','原生会话尚无唯一的只读存储身份')
        from native_control import ZCodeControl
        return ZCodeControl(self.server.data_root,self.server.workspace.root,lambda _frame:None,
                            profile=profiles[0],read_only=True,allow_deletion=storage,share_session=share_session)

    def _plugin(self,method,params,bridge,executor):
        if executor!='zcode':raise ModelError(409,'native_plugin_adapter_incomplete','该插件管理合同当前接入 ZCode 官方运行时；其他内核由其原生扩展接口提供')
        actor=self._management_actor()
        protocol,fields=PLUGIN_PROTOCOL[method]
        body={field:copy.deepcopy(params[field]) for field in fields if field in params}
        if body.get('sessionId'):body['sessionId']=self.sessions.get(body['sessionId'],{}).get('nativeSessionId') or body['sessionId']
        if method!='cancelPluginOperation':body['workspace']={'workspacePath':self.server.workspace.root,'workspaceKey':self.server.workspace.root}
        return actor.request(protocol,body)

    def _reference_owner(self,sid):
        # pluginManagement always names ZCode, including on Pi and auto. Never
        # treat that selection (or a caller-supplied ID) as a live session.
        root=self.server.workspace.root
        with self.lock:descriptor=dict(self.sessions.get(sid,{}))
        if descriptor.get('closed') or descriptor.get('workspacePath',root)!=root:return None
        actors=self._actors(sid,'zcode')
        owner=descriptor.get('nativeProfileOwner') if descriptor.get('executor')=='zcode' else None
        if not actors and owner:actors=self._actors(owner,'zcode')
        if not actors:return None
        # A previous automatic turn can leave its kernel resident.
        _,_,turns,_=self.projection._thin_facts(sid,allow_unknown=True)
        current=(turns[-1].get('executor') if turns else None) or descriptor.get('executor')
        if current!='zcode':return None
        if len(actors)>1:raise ModelError(409,'native_identity_ambiguous','该会话存在多个原生身份，未猜测读取目标')
        actor=actors[0]
        native=(descriptor.get('nativeSessionId') if descriptor.get('executor')=='zcode' else None) or sid
        with actor.lock:
            if actor.native_session_id!=native and native not in actor.native_snapshots:return None
        return actor,native,descriptor

    def _reference_catalog(self,protocol,params):
        """Only the original resident app-server has the session's frozen catalog."""
        from native_protocol_owner import native_workspace
        from zcode_home import plugin_catalog
        root=self.server.workspace.root
        body={'workspace':{'workspacePath':root,'workspaceKey':root}}
        if not _remote_client.get() and (params.get('sessionId') or params.get('taskId')):
            sid=self._sid(params)
            with registering(self.server,sid):
                bound=self._reference_owner(sid)
                if bound:
                    actor,native,descriptor=bound
                    target=native_workspace({**body,'sessionId':native},descriptor)
                    return plugin_catalog(actor.request(protocol,target))
        # Cold drafts, Pocket and other engines already have workspace-level
        # discovery. Do not initialize, resume, or reconfigure a chat to list it.
        return self._management_actor().request(protocol,body)

    def _presentation(self,params,bridge,executor):
        sid=(self._sid(params) if params.get('sessionId') or params.get('taskId')
             else 'native-settings-'+executor)
        # A first turn can replace the menu-only actor, e.g. when session
        # instructions are bound. Do not retire it mid-read.
        with registering(self.server,sid):
            return self._read_presentation(params,bridge,executor)

    def _read_presentation(self,params,bridge,executor):
        # 空草稿没有模型或确定的执行器。读取真实工作区命令，不为打开首页而拉起推理进程。
        if not params.get('sessionId') and not params.get('taskId') and executor!='zcode' and not (
                executor in ('pi','dsh','claude','opencode','codex','loop') and
                (params.get('model') or isinstance(params.get('selection'),dict) and params['selection'].get('modelId'))):
            root=self.server.workspace.root
            listing=self._local('commands','list',[{'workspacePath':root}])
            commands=[{'name':row['name'].lstrip('/'),'description':row.get('description') or ''}
                      for row in listing.get('commands',[]) if row.get('enabled') and row.get('name')]
            if not any(row['name']=='compact' for row in commands):
                commands.append({'name':'compact','description':'压缩当前会话上下文'})
            return {'workspace':{'workspacePath':root,'workspaceKey':root},'mode':'guarded','slashCommands':commands}
        draft=not params.get('sessionId') and not params.get('taskId')
        target={**params,'sessionId':'native-settings-'+executor} if draft else params
        actor=self._management_actor() if executor=='zcode' and draft else self._control_actor(target,bridge,executor)
        actual=getattr(actor,'executor',None) or next((key[2] for key,value in self.server.native_actors.actors.items() if value is actor),executor)
        workspace={'workspacePath':self.server.workspace.root,'workspaceKey':self.server.workspace.root}
        if actual=='zcode':return actor.request('workspace/readPresentation',{'workspace':workspace})
        if actual=='dsh':
            descriptor=self.sessions.get(self._sid(params),{}) if params.get('sessionId') or params.get('taskId') else {}
            native_sid=(descriptor.get('nativeSessionId') if descriptor.get('executor')=='dsh' else None) or actor.native_session_id
            result=actor.request('natsum/remote/invoke',{'namespace':'commands','method':'list','args':{'agentId':native_sid}})
            if not result.get('ok'):raise ModelError(409,'native_command_catalog_error',result.get('error',{}).get('message','原生命令目录读取失败'))
            rows=result['value']
        elif actual=='pi':
            rows=(actor.request('get_commands',{'desktopMenu':not _remote_client.get()}) or {}).get('commands',[])
            # 目录查询可借用仍在生成的桌面进程，不能把它已加载的项目扩展暴露给手机。
            if _remote_client.get():
                rows=[row for row in rows if not (row.get('source')=='extension' and
                      (row.get('sourceInfo') or {}).get('scope')=='project')]
        elif actual=='claude':rows=actor.request('supportedCommands') or []
        elif actual in ('opencode','codex','loop'):
            # ACP 命令、Codex skills/list、Loop 的模板和技能都由当前 CLI 返回。
            menu={'desktopMenu':not _remote_client.get()} if actual=='loop' else {}
            rows=actor.request('natsum/availableCommands',menu) or []
        else:raise ModelError(409,'command_catalog_unavailable','当前内核未提供命令目录')
        commands=[{'name':row['name'].lstrip('/'),'description':row.get('description') or ''} for row in rows if row.get('name')
                  and not (actual=='claude' and row['name'].lstrip('/').startswith(('__','workflow-launch-exec')))
                  and not (actual=='opencode' and row['name'].lstrip('/')=='report')
                  and not (actual in ('loop','pi') and _remote_client.get() and row['name'].lstrip('/')=='trust')]
        caps=capabilities(actual)
        mode=self.server.modes.change({'op':'get','sessionId':params.get('sessionId') or params.get('taskId') or 'native-settings'})
        caps={**caps,**caps.get('presetCapabilities',{}).get(mode['preset'],{})}
        for name,key,label in [('plan','planMode','切换计划模式'),('goal','goals','设置当前会话目标')]:
            if caps.get(key) and not any(r['name']==name for r in commands):commands.append({'name':name,'description':label})
        if actual=='codex' and not any(row['name'].lstrip('/')=='review' for row in commands):
            commands.append({'name':'review','description':'审查工作区改动、分支或提交'})
        if not any(row['name'].lstrip('/')=='compact' for row in commands):commands.append({'name':'compact','description':'原生上下文压缩'})
        return {'workspace':workspace,'mode':'guarded','slashCommands':commands}

    def _legacy_events(self,listener):
        sid=self._sid(listener['arg'])
        after=listener.get('legacyCursor',listener['arg'].get('afterSeq',0))
        for event in self.projection.session_events(sid,after_seq=after):
            self._enqueue(listener,{'type':'session.event','event':event})
            listener['legacyCursor']=event['seq']
        snapshot=self.projection.session_snapshot(sid)
        signature=json.dumps(snapshot,sort_keys=True,ensure_ascii=False)
        if listener.get('legacySnapshot')!=signature:
            listener['legacySnapshot']=signature
            self._enqueue(listener,{'type':'snapshot','snapshot':snapshot})

    def _config_frames(self,subscriptions):
        # The config stream can be the first request in a new workspace. Start
        # its normal local projection worker before reading the first snapshot.
        from local_features import workspace_features
        workspace_features(self.server)
        snapshot=self.projection.workspace_config_snapshot(self.epoch)
        signature=json.dumps(snapshot,sort_keys=True,ensure_ascii=False)
        changed=signature!=self.config_fingerprint
        if changed:self.config_sequence+=1;self.config_fingerprint=signature
        for identifier,row in subscriptions:
            if not changed and not row.get('initial'):continue
            frames=self._local('nativeProjection','buildWorkspaceConfigFrames',[{'snapshot':snapshot,'subscriptionId':identifier,
                'seq':self.config_sequence,'fromSeq':row.get('seq',0),'sentAt':int(time.time()*1000),
                'deliveryKind':'initial' if row.get('initial') else 'online','logicalFrameOrdinal':row.get('ordinal',0)+1}])
            for frame in frames:self._emit('agent','onDynamicWorkspaceConfigFrame',None,frame,subscription=row)
            row.update(initial=False,seq=self.config_sequence,ordinal=row.get('ordinal',0)+1)

    def _fork_in_place(self,parent,body,bridge,executor):
        """Middle-layer in-place fork: register a child session and copy the
        parent ledger up to (and including) the target turn, so the child opens
        with the conversation and can continue independently."""
        target=body.get('target') or {}
        entity=target.get('entityId')
        child=body.get('sessionId') or uuid4().hex
        # 不在复制前创建空内核。新会话首次发送时走正常的历史导入和用户选择的路由。
        # 目标轮必须仍属于源会话，跨窗口失效时禁止误复制到末尾。
        if not entity or child==parent or child in self.sessions:
            raise ModelError(409,'fork_target_invalid','分支目标已变更，请重新打开会话')
        self.server.history.fork(parent,entity,child)
        self._changed(child,'state')
        return {'type':'forkAssistant','sessionId':child}

    def _goal_followup(self,sid,active):
        # Follow-up rounds belong to the same native goal, even when the
        # gateway generated a new turn id after a restart or a pause.
        record=self.sessions.get(sid,{})
        if record.get('nativeGoalExecutor')==active.executor and record.get('nativeGoalPicker') in ('auto','model'):
            active.requested_executor=record['nativeGoalPicker']
        active.goal_followup=True

    def _remember_goal_owner(self,sid,executor,action,*,requested=None):
        with self.lock:
            record=self.sessions.get(sid)
            if record is not None:
                if action in ('clear','set') or record.get('nativeGoalExecutor')!=executor:
                    record.pop('nativeGoalPicker',None)
                if action=='clear':record.pop('nativeGoalExecutor',None)
                else:
                    record['nativeGoalExecutor']=executor
                    if requested in ('auto','model'):record['nativeGoalPicker']=requested
                self._write_descriptor(sid)

    def _conversation_command(self,params,bridge,executor,account=None,*,remote=False,host_source=None):
        envelope=self._local('nativeProtocol','validateCommand',[{'envelope':params.get('envelope'),
            'workspace':{'workspacePath':self.server.workspace.root,'workspaceKey':self.server.workspace.root}}])
        sid=envelope.get('sessionId');kind=envelope['type'];body=envelope['payload'];identifier=envelope['commandId']
        if kind=='sendGoalCommand' and params.get('sessionId',sid)!=sid:
            raise ModelError(409,'session_mismatch','目标会话来源不一致')
        if kind in ('startSavedWorkflow','resumeWorkflowRun','amendWorkflowRunSettings','cancelBackgroundWork'):
            from workflow_commands import execute
            return execute(self,envelope,params,bridge,executor,account,remote)
        if kind in ('respondWorkspaceHookReview','toggleWorkspaceHookReviewItem','revokeWorkspaceHookTrust','requestWorkspaceHookReview'):
            from workspace_hooks import execute
            if params.get('sessionId',sid)!=sid:raise ModelError(409,'session_mismatch','工作区钩子所属会话不匹配')
            return execute(self,envelope,account,remote)
        if kind in ('createSession','forkAssistant') and any(body.get(key) for key in ('cwd','targetCwd','worktreeCreation')):
            raise ModelError(403,'worktree_host_only','工作树创建只能由受信任的原 Host 服务发起')
        existing=self._command_result({'sessionId':sid,'commandId':identifier})
        if isinstance(existing,dict):return {**existing,'status':'duplicate'}
        if not sid and kind!='createSession':raise ModelError(400,'invalid_session','命令缺少会话标识')
        if kind=='createSelectionSideSession':
            from native_drafts import create_side
            if params.get('sessionId',sid)!=sid:raise ModelError(409,'session_mismatch','会话来源不一致')
            with self.lock:configuration_lock=self.configuration_locks.setdefault(sid,threading.RLock())
            with configuration_lock:
                return create_side(self,envelope,bridge,executor)
        result=None
        if kind=='createSession':
            config=body.get('config',{});sid=body.get('sessionId') or uuid4().hex
            selection=({'providerId':config['provider'],'modelId':config['model'],'options':{'reasoningLevel':config['thought']} if config.get('thought') else {}} if config.get('provider') and config.get('model') else None)
            first=body.get('firstInput')
            if first and first.get('source') and first['source']!=host_source:
                raise ModelError(409,'extension_input_source_unavailable','请使用支持扩展输入来源的内核')
            if first and not first['text'].strip():raise ModelError(400,'invalid_prompt','消息正文无效')
            if body.get('additionalDirectories') or body.get('mcpServers'):
                raise ModelError(409,'native_workspace_configuration','请先在项目中配置附加目录或 MCP 服务')
            initial={**({'selection':selection} if selection else {}),**({'mode':config['mode']} if config.get('mode') else {})}
            if host_source and params.get('projectId'):initial['projectId']=params['projectId']
            if first:
                if first.get('modelSelection'):initial['selection']=first['modelSelection']
                initial.update({key:first[key] for key in ('mode','planEnabled') if key in first})
            with admit(self.server,sid,cwd=self.server.workspace.root):
                self._initialize(initial,sid,bridge,executor,admitted=True,creating=True)
                if first:
                    sent=self._send('sendPrompt',{'taskId':sid,'queryId':identifier,'content':first['text'],
                        'attachments':first.get('attachments')},sid,bridge,executor,admitted=True,host_source=host_source)
            result={'type':'createSession','sessionId':sid}
            if first:result['input']={'delivery':'startNow','inputId':sent['commandId']}
        elif kind=='sendGoalCommand':
            from queue_commands import send_goal
            return send_goal(self,envelope,bridge,executor,account,remote=remote)
        elif kind in ('sendText','compact'):
            sandbox=(kind=='sendText' and isinstance(host_source,dict)
                     and host_source.get('kind') in ('genUi','pluginUi') and body.get('source')==host_source)
            # Browser context is always recomputed by the bound Electron
            # window. Never accept a renderer-supplied URL or plugin identity.
            if ((body.get('source') and body['source']!=host_source) or (body.get('genUiContext') and not sandbox)):
                raise ModelError(403,'untrusted_input_source','交互来源只能由绑定的本机窗口提供')
            if any(body.get(key) for key in ('modelExecution','highspeedMeta','botGroupSource','botDeliveryTarget')):
                raise ModelError(409,'external_delivery_unavailable','外站凭据、加速卡与群机器人不能用于本机会话')
            if kind=='sendText':
                from queue_commands import send_text
                return send_text(self,envelope,bridge,executor,account,remote=remote,host_source=host_source)
            from queue_commands import send_compact
            return send_compact(self,envelope,bridge,executor,account,remote=remote)
        elif kind=='stop':
            runs=getattr(self.server,'runs',None)
            if runs:
                with runs.lock:
                    current=next((key for key,row in runs.rows.items() if row['sessionId']==sid and not row['done']),None)
                expected=body.get('expectedForegroundExecutionId')
                if expected and current!=expected:raise ModelError(409,'stale_execution','原生执行已经变化，没有取消后续任务')
                if current:runs.cancel(current)
        elif kind in ('pauseGoal','resumeGoal'):
            current=self.projection.session_snapshot(sid)['runtime']['stateRevision']
            if envelope.get('baseRevision',current)!=current:
                return {'commandId':identifier,'status':'stale','reasonCode':'proto.staleRevision','revisionAtDecision':current}
            action='pause' if kind=='pauseGoal' else 'resume'
            if executor in ('codex','claude','opencode'):
                from thread_goals import call
                call(self,dict(sessionId=sid,action=action,inputId=identifier),bridge,executor)
                self._remember_goal_owner(sid,executor,action)
            elif executor=='dsh' and not self.server.modes.change({'op':'get','sessionId':sid}).get('goal'):
                self._gateway_goal(sid,bridge,action)
            else:self._session_goal(sid,{'action':action,'expectedRevision':current})
        elif kind in ('deleteQueueItem','sendQueuedNow','reorderQueueItem','setAutoDrain','lockQueueItemEdit',
                      'releaseQueueItemEdit','editQueueItem','applyQueueItemsConfig','setFollowupMode'):
            from service import _runs_of
            from deeksuck_auth import LOCAL_COOKIE,get_cookie
            token=get_cookie((account or {}).get('cookie'),LOCAL_COOKIE)
            runs=_runs_of(self.server)
            revision=runs.queue_revision(sid)
            current=self.projection.session_snapshot(sid)['runtime']['stateRevision']
            if (envelope.get('baseRevision',current)!=current or envelope.get('baseLogEpoch',self.epoch)!=self.epoch):
                return {'commandId':identifier,'status':'stale','reasonCode':'proto.staleRevision','revisionAtDecision':current}
            try:
                state=runs.queue_command(sid,kind,body,token,client_id=envelope['clientId'],command_id=identifier,
                    expected_revision=revision if 'baseRevision' in envelope else None)
            except ModelError as error:
                if error.code!='stale_queue_revision':raise
                return {'commandId':identifier,'status':'stale','reasonCode':'proto.staleRevision',
                        'revisionAtDecision':self.projection.session_snapshot(sid)['runtime']['stateRevision']}
            self._changed(sid,'state')
            ack={'commandId':identifier,'status':state['status'],'revisionAtDecision':current+state['revision']-revision}
            with self.lock:
                self.sessions[sid].setdefault('commandReceipts',{})[identifier]=ack
                self._write_descriptor(sid)
            return ack
        elif kind in ('switchModelConfig','switchCollaborationMode'):
            with self.lock:configuration_lock=self.configuration_locks.setdefault(sid,threading.RLock())
            with configuration_lock:
                current=self.projection.session_snapshot(sid)['runtime']['stateRevision']
                if envelope.get('baseRevision')!=current:return {'commandId':identifier,'status':'stale','reasonCode':'proto.staleRevision','revisionAtDecision':current}
                return self._configure_command(envelope,sid,body,bridge,executor)
        elif kind in ('resolveInteraction','snoozeInteractionAutoResolution'):
            from native_interactions import execute
            result=execute(self,envelope)
        elif kind=='discardSharedContext':
            from native_shared_context import discard
            result=discard(self,envelope)
        elif kind=='renameSession':
            title=body['title'].strip()
            if not title or len(title)>512:raise ModelError(400,'invalid_title','请填写有效的会话标题')
            self._local('tasks','renameTask',[{'workspacePath':self.server.workspace.root,'taskId':sid,'title':title}])
            with self.lock:self.sessions.setdefault(sid,{}).update(title=title,titleSource='custom')
            self._changed(sid,'state')
        elif kind in ('stopSubagent','retryTurn','editUserQuery','applyFileRewind'):
            from native_turn_commands import execute
            result=execute(self,envelope,bridge,executor if params.get('localRow') is True else None,account,remote=remote)
        elif kind=='forkAssistant':
            # 原地分叉：登记子会话并把父账本复制到分叉点（含目标轮）。
            # worktree 变体由 Host 私有端口另行处理（见 fork_worktree）。
            result=self._fork_in_place(sid,body,bridge,executor)
        elif kind=='deleteSession':
            # 软删除：标记原生删除位，侧栏/历史/索引统一不再显示。
            with self.lock:
                descriptor=self.sessions.setdefault(sid,{})
                descriptor['nativeDeleted']=True
                self._write_descriptor(sid)
            result={'type':'deleteSession','sessionId':sid}
        else:raise ModelError(409,'native_command_adapter_incomplete','此原生命令的官方控制适配尚未完成：'+kind)
        ack={'commandId':identifier,'status':'accepted','revisionAtDecision':self.sequence,**({'result':result} if result else {})}
        with self.lock:
            self.sessions.setdefault(sid,{}).setdefault('commandReceipts',{})[identifier]=ack
            self._write_descriptor(sid)
        return ack

    def _configure_command(self,envelope,sid,body,bridge,executor):
        kind=envelope['type']
        method='setModel' if kind=='switchModelConfig' else 'setMode'
        options={'sessionId':sid,'model':{'providerId':body['provider'],'modelId':body['model'],'options':{'reasoningLevel':body['thought']}}} if kind=='switchModelConfig' else {'sessionId':sid,'mode':body['mode']}
        self._configure('agent',method,options,sid,bridge,executor)
        revision=self.projection.session_snapshot(sid)['runtime']['stateRevision']
        ack={'commandId':envelope['commandId'],'status':'accepted','revisionAtDecision':revision}
        with self.lock:self.sessions[sid].setdefault('commandReceipts',{})[envelope['commandId']]=ack;self._write_descriptor(sid)
        return ack

    def _write_descriptor(self,sid):
        # This is runtime configuration/ownership metadata only. The original
        # native SDK and existing History remain the conversation writers.
        if re.fullmatch(r'[A-Za-z0-9_-]{1,256}',sid) is None:raise ModelError(400,'invalid_session','会话标识不适合持久化目录')
        folder=self.descriptor_root/sid
        if folder.is_symlink():raise ModelError(409,'storage_symlink','会话目录不能是符号链接')
        folder.mkdir(parents=True,exist_ok=True,mode=0o700)
        value={key:copy.deepcopy(item) for key,item in self.sessions[sid].items() if key in {'executor','selection','createdAt','closed','parentSessionId','sessionKind','mode','cwd','workspacePath','nativeWorkspacePath','nativeWorktree','nativeSessionId','revision','commandReceipts','nativeProfileOwner','persistence','nativeImported','nativeImportDigest','importedHistorySource','title','titleSource','nativeUpdatedAt','nativeMessageCount','nativeAgentFacade','nativeCreateCommandId','nativeCreateReceipt','nativeCommandOwner','nativeUnboundProfile','nativeTitleOwner','nativeDeleted','nativeDeletionResult','projectId','nativeGoalExecutor','nativeGoalPicker','branch'}}
        value.setdefault('workspacePath',self.server.workspace.root)
        temporary=folder/('owner-'+uuid4().hex+'.tmp')
        descriptor=fs.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|fs.O_NOFOLLOW,0o600)
        with os.fdopen(descriptor,'w') as stream:json.dump(value,stream,ensure_ascii=False)
        os.replace(temporary,folder/'owner.json')

    def _command_result(self,key):
        command_id=key.get('commandId')
        with self.lock:
            for sid,row in self.sessions.items():
                if key.get('sessionId') is not None and key['sessionId']!=sid:continue
                result=row.get('commandReceipts',{}).get(command_id)
                if result is not None:return copy.deepcopy(result)
        return 'unknown'

    def worktree_command(self,params,*,bridge=None):
        payload=(params.get('envelope') or {}).get('payload') or {}
        sid=payload.get('sessionId') or (payload.get('targetCwd') or {}).get('childSessionId') or (params.get('envelope') or {}).get('sessionId')
        cwd=payload.get('cwd') or (payload.get('targetCwd') or {}).get('cwd') or self.server.workspace.root
        with admit(self.server,sid,cwd=cwd):
            return self._worktree_command_owned(params,bridge=bridge)

    def _worktree_command_owned(self,params,*,bridge=None):
        """Trusted original ManagedWorktree port, never a public cwd override."""
        if not isinstance(params,dict) or not isinstance(params.get('envelope'),dict):raise ModelError(400,'invalid_worktree_command','受管工作区命令无效')
        self._validate_target(params)
        envelope=params['envelope'];command_id=envelope.get('commandId')
        if not isinstance(command_id,str) or not command_id or len(command_id)>256:raise ModelError(400,'invalid_worktree_command','受管工作区命令标识无效')
        previous=self._command_result({'commandId':command_id})
        if previous!='unknown':return {**previous,'status':'duplicate'}
        kind=envelope.get('type');payload=envelope.get('payload') or {}
        if kind=='forkAssistant':
            from native_fork import fork_worktree
            return fork_worktree(self,params,bridge=bridge)
        if kind!='createSession':
            raise ModelError(409,'native_worktree_fork_adapter_incomplete','原生目标行分支适配尚未完成；没有改用新建空会话代替分支')
        sid=payload.get('sessionId') or uuid4().hex
        cwd=payload.get('cwd') or self.server.workspace.root
        if not isinstance(cwd,str) or not Path(cwd).is_absolute() or not Path(cwd).is_dir():raise ModelError(400,'invalid_worktree_cwd','受管工作区目录不可用')
        first=payload.get('firstInput') or {};config=payload.get('config') or {}
        if first.get('attachments'):self.attachments.resolve(sid,first['attachments'])
        selected=first.get('modelSelection') or config.get('modelSelection')
        request={'sessionId':sid,**({'selection':selected} if selected else {}),**({'mode':config['mode']} if config.get('mode') else {})}
        executor=params.get('executor','auto')
        self._initialize(request,sid,bridge,executor,cwd=cwd,admitted=True,creating=True)
        # Native creation was acknowledged and its exact native id is persisted.
        # Receipt metadata contains no messages and never claims a foreign CLI
        # implements Gloom's command namespace.
        ack={'commandId':command_id,'status':'accepted','revisionAtDecision':self.sequence,'result':{'type':'createSession','sessionId':sid}}
        if isinstance(first.get('text'),str) and first['text'].strip():
            result=self._send('sendPrompt',{'taskId':sid,'content':first['text'],'attachments':first.get('attachments'),'queryId':command_id+':input',**({'modelSelection':selected} if selected else {})},sid,bridge,executor,admitted=True)
            ack['result']['input']={'delivery':'startNow','inputId':result['commandId']}
        # Do not claim successful first-input admission if _send failed. A
        # retried input uses its same durable Runs id and cannot generate twice.
        with self.lock:
            self.sessions[sid].setdefault('commandReceipts',{})[command_id]=copy.deepcopy(ack)
            self._write_descriptor(sid)
        return ack

    def remote_admit(self,actor,params):
        """Admit one already-selected original DSH step, without submitting it.

        Called only by the authenticated actor relay from the original awaited
        agent/pre-step hook. Native turn/source identities supply idempotency.
        """
        native_sid=params.get('sessionId');turn=params.get('turn')
        if not isinstance(native_sid,str) or not native_sid or type(turn) is not int or turn<0:
            raise ModelError(400,'invalid_native_admission','原生任务标识无效')
        key=(id(actor),native_sid,turn)
        with self.lock:known=self.native_turns.get(key)
        if known:
            _known_active,known_payload=actor.lookup(known)
            if params.get('providerId')!='natsum' or params.get('modelId')!=known_payload.get('model'):
                raise ModelError(409,'native_model_route_unavailable','原生任务改变了冻结模型，未改投主模型')
            actor.request('natsum/host/adopt',{'nativeSessionId':native_sid,'requestId':known,'turn':turn,'adopted':actor.requests[known].get('adopted',False)})
            return {'requestId':known,'nativeSessionId':native_sid}
        base,base_payload=actor.lookup()
        if params.get('providerId')!='natsum' or params.get('modelId')!=base_payload.get('model'):
            raise ModelError(409,'native_model_route_unavailable','该原生子任务选择的模型尚无对应冻结路由；没有改用主模型')
        with self.lock:
            gui_sid=next((sid for sid,row in self.sessions.items() if row.get('nativeSessionId')==native_sid),None)
        gui_sid=gui_sid or native_sid
        with actor.lock:
            owned=next(((rid,row) for rid,row in actor.requests.items() if not row['settled'] and getattr(row['active'],'session_id',None)==gui_sid),None)
        if owned is not None:
            request_id,row=owned
            with self.lock:self.native_turns[key]=request_id
            actor.request('natsum/host/adopt',{'nativeSessionId':native_sid,'requestId':request_id,'turn':turn,'adopted':row.get('adopted',False)})
            if params.get('nativeRequestIds'):
                actor.publish(request_id,{'kind':'native','executor':'dsh','method':'natsum/native-input','params':copy.deepcopy(params)})
            return {'requestId':request_id,'nativeSessionId':native_sid,'natsumSessionId':gui_sid}
        previous_runs=getattr(self.server,'runs',None)
        if previous_runs is not None:
            # The original core can begin its next automatic goal turn just
            # after native turn/end, while the previous SQLite commit is still
            # completing. Join that exact terminal; never replay the prompt.
            deadline=time.monotonic()+10
            with previous_runs.lock:
                while True:
                    pending=[(rid,row) for rid,row in previous_runs.rows.items() if row['sessionId']==gui_sid and not row['done']]
                    if not pending:break
                    if any(not actor.requests.get(rid,{}).get('settled') for rid,_row in pending):
                        raise ModelError(409,'native_session_busy','前一原生任务尚未发出终态，未抢占它的运行归属')
                    if time.monotonic()>=deadline:raise ModelError(503,'native_settlement_pending','前一原生任务的持久化尚未完成，未重发任何输入')
                    previous_runs.lock.wait(.05)
        bridge=getattr(base,'catalog_bridge',None) or self.server.omlx
        parent_sid=actor.resources.context.get('nativeProfileOwner') or actor.resources.context['sessionId']
        selected={'providerId':getattr(base,'provider',None) or self.sessions.get(parent_sid,{}).get('selection',{}).get('providerId') or 'oMLX',
                  'modelId':params['modelId'],'options':{}}
        if params.get('reasoningEffort'):selected['options']['reasoningLevel']=params['reasoningEffort']
        request_id='dsh-remote:'+uuid4().hex
        cwd=params.get('cwd') or self.server.workspace.root
        with admit(self.server,gui_sid,cwd=cwd):
            from native_adoption_mode import prepare_adoption
            active,payload=prepare_adoption(self,actor,gui_sid,bridge,'dsh',selected,request_id,cwd,
                child_task=params.get('sessionOrigin')=='subagent' and bool(params.get('parentSessionId')))
            # Native children inherit the exact admitted parent's authority,
            # even if a later settings edit changes a provider definition.
            for field in ('service_endpoint','service_headers','model_bridge','model_api_type','native_model_config','remote_client'):
                if hasattr(base,field):setattr(active,field,copy.deepcopy(getattr(base,field)) if isinstance(getattr(base,field),(dict,list)) else getattr(base,field))
            if authority(bridge,active)!=getattr(actor,'authority',authority(bridge,base)):
                bridge.finish(request_id,active)
                raise ModelError(403,'native_authority_mismatch','原生任务不能借用其他账号的模型路由')
            text='\n'.join(block.get('text','') for block in params.get('content',[]) if isinstance(block,dict) and block.get('type')=='text').strip() or '[原生继续或附件输入]'
            payload['messages']=[{'role':'user','content':text}]
            from runs import Runs
            with self.server.runs_lock:
                if self.server.runs is None:self.server.runs=Runs(self.server,self.server.history.filename)
                runs=self.server.runs
            with self.lock:
                previous=self.sessions.get(gui_sid,{})
                self.sessions[gui_sid]={**previous,'executor':'dsh','selection':selected,'nativeSessionId':native_sid,
                    'nativeProfileOwner':parent_sid,'workspacePath':self.server.workspace.root,'cwd':cwd,
                    'parentSessionId':params.get('parentSessionId') or (parent_sid if gui_sid!=parent_sid else None),
                    **({'sessionKind':'subagent_child'} if params.get('sessionOrigin')=='subagent'
                       and params.get('parentSessionId') and gui_sid!=parent_sid else {}),
                    'createdAt':previous.get('createdAt',int(time.time()*1000)),'closed':False}
                self._write_descriptor(gui_sid)
            events=actor.adopt(request_id,active,payload,cancel=lambda:actor.request('natsum/remote/invoke',{'namespace':'session','method':'cancel','args':{'request':{'sessionId':native_sid}}}))
            try:
                actor.request('natsum/host/adopt',{'nativeSessionId':native_sid,'requestId':request_id,'turn':turn,'adopted':True})
                # 原生目标驱动向模型发送内部指令；会话气泡和标题只展示该轮真实目标。
                display=text
                notice=params.get('originMeta')
                if isinstance(notice,dict) and not params.get('nativeRequestIds'):
                    active.background_result={}
                    if notice.get('backgroundSource')=='subagent' and notice.get('workId'):
                        # A notice contains the closing answer and may include
                        # diagnostics. Use only the original task description.
                        with runs.lock:
                            title=next((self.projection._subagent_summary(tool)
                                for row in reversed(runs.rows.values()) if row['sessionId']==gui_sid
                                for tool in reversed(row['turn'].get('tools') or [])
                                if tool.get('childSessionId')==notice['workId']),None)
                        active.background_result={**notice,'title':title or '子代理'}
                followup=re.fullmatch(r'<goal_round>\nObjective: ([^\n]+)\nRound: (\d+)/(\d+)\n\n[\s\S]*\n</goal_round>',text)
                if followup and not params.get('nativeRequestIds'):
                    try:objective=json.loads(followup[1])
                    except ValueError:objective=None
                    if isinstance(objective,str) and objective.strip():
                        self._goal_followup(gui_sid,active)
                        display=objective if followup[2]=='1' else f'目标第 {followup[2]} 轮 · {objective}'
                runs.start(request_id,gui_sid,active,payload,events,selected['providerId'],'chat',{'text':display})
                with self.lock:self.native_turns[key]=request_id
                actor.publish(request_id,{'kind':'native','executor':'dsh','method':'natsum/native-input','params':copy.deepcopy(params)})
            except Exception:
                events.close();bridge.finish(request_id,active)
                with actor.lock:actor.requests.pop(request_id,None)
                raise
        self._changed(gui_sid,'state')
        return {'requestId':request_id,'nativeSessionId':native_sid,'natsumSessionId':gui_sid}

    def zcode_request_context(self,actor,headers,explicit=None):
        from zcode_attribution import ZCodeAttribution,session_key,query_key
        if headers.get('x-zcode-query-source')=='main_turn':
            # A legacy /chat turn already owns its exact query and original
            # create/resume checkpoint. Register that observed identity before
            # applying autonomous-turn admission; do not fabricate another Run.
            with actor.lock:
                matches=[(rid,row) for rid,row in actor.requests.items() if query_key(rid)==headers.get('x-query-id')]
                snapshots=copy.deepcopy(actor.native_snapshots)
            if len(matches)==1:
                _rid,row=matches[0];active,payload=row['active'],row['payload']
                sid=getattr(active,'session_id',None) or active.runtime_context['sessionId']
                snapshots=[view for native_id,view in snapshots.items() if session_key(native_id)==headers.get('x-session-id')]
                if len(snapshots)==1:
                    header=snapshots[0]['session']
                    with self.lock:
                        if sid not in self.sessions:
                            self.sessions[sid]={'executor':'zcode','nativeSessionId':header['sessionId'],
                                'selection':{'providerId':getattr(active,'provider',None) or 'oMLX','modelId':payload['model'],
                                    'options':copy.deepcopy(getattr(active,'model_option_values',None) or {})},
                                'workspacePath':self.server.workspace.root,'cwd':active.runtime_context['workspace'],
                                'createdAt':header['createdAt'],'closed':False,'nativeTitleOwner':False}
                            self._write_descriptor(sid)
        with self.lock:
            if not hasattr(self,'zcode_attribution'):self.zcode_attribution=ZCodeAttribution(self)
            owner=self.zcode_attribution
            if not hasattr(self,'protocol_owner'):
                from native_protocol_owner import NativeProtocolOwner
                self.protocol_owner=NativeProtocolOwner(self)
            protocol=self.protocol_owner
        result=owner.context(actor,headers,explicit)
        if headers.get('x-zcode-query-source')=='main_turn':
            active,_payload=result
            protocol.ensure_host(actor,getattr(active,'catalog_bridge',None) or self.server.omlx)
        return result

    def _replay_runtime_lifecycle(self,listener):
        root=getattr(self.server,'owner',self.server)
        contexts=[root];registry=getattr(root,'workspace_contexts',None)
        if registry is not None:
            with registry.lock:contexts.extend(registry.contexts.values())
        for context in contexts:
            pool=vars(context).get('native_actors');service=vars(context).get('native_services')
            if pool is None or service is None:continue
            actors=[actor for actor in tuple(pool.actors.values()) if not actor.dead.is_set() and actor.announced]
            if not actors:continue
            workspace=context.workspace.root
            self._enqueue(listener,{'workspacePath':workspace,'workspaceKey':workspace,'state':'available',
                'runtimeIdentity':{'workspaceKey':workspace,'identity':service.epoch,'generation':service.runtime_generation,
                'processId':actors[-1].resources.process.pid}})
