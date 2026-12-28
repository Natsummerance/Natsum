"""Official model-free session creation and first execution's storage binding."""
import copy
import json
import os
import host_fs as fs
from pathlib import Path
from uuid import uuid4
from native_admission import admit
from native_control import ZCodeControl
from native_storage import NativeStorage
from omlx import ModelError


def create_unbound(services, params, sid, *, wire=None):
    server=services.server
    if not isinstance(sid,str) or not sid or any(character not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for character in sid):
        raise ModelError(400,'invalid_session','原生会话标识无效')
    imported=params.get('importedHistory')
    if imported is not None:
        imported=services._local('nativeProtocol','validateImport',[imported])
        for artifact in imported.get('provenance',{}).get('installedArtifacts',[]):
            path=Path(artifact['workspaceRelativePath'])
            if path.is_absolute() or not (Path(server.workspace.root)/path).resolve().is_relative_to(Path(server.workspace.root)):
                raise ModelError(403,'artifact_outside_workspace','导入附件必须保留在当前工作区内')
    profile=services.descriptor_root/sid/'zcode/native-state/unbound'
    with admit(server,sid,cwd=server.workspace.root), NativeStorage(server).lock:
        if sid in services.sessions:
            raise ModelError(409,'session_already_exists','此会话已经存在，未覆盖原生账本')
        prefs=server.preferences.call({},server.history)['values']
        services._apply_mode(sid,params,prefs,'zcode',creating=True,expected_revision=params.get('modeRevision'))
        state=server.modes.change({'op':'get','sessionId':sid},prefs)
        server.modes.bind_permission(sid,state['revision'])
        control=ZCodeControl(server.data_root,server.workspace.root,lambda _frame:None,
                             profile=profile,read_only=True,allow_creation=True)
        try:
            body=copy.deepcopy(wire) if wire is not None else {
                'sessionId':sid,'workspace':{'workspacePath':server.workspace.root,'workspaceKey':server.workspace.root},
                'persistence':params.get('persistence','immediate'),'titleGenerationEnabled':False,
                **({'mode':params['mode']} if params.get('mode') else {}),
                **({'importedHistory':imported} if imported is not None else {})}
            body['sessionId']=sid
            if imported is None:
                body['persistence']='deferred'
            snapshot=control.request('session/create',body)
            header=snapshot['session'];native_sid=header['sessionId']
            metadata={'executor':'zcode','createdAt':header['createdAt'],'closed':False,'workspacePath':server.workspace.root,
                      'cwd':server.workspace.root,'nativeSessionId':native_sid,'nativeUnboundProfile':True,'persistence':params.get('persistence','immediate')}
            if imported is not None:
                metadata.update(nativeImported=True,importedHistorySource=imported['source'],
                    nativeImportDigest=__import__('hashlib').sha256(json.dumps(imported,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest())
            with services.lock:
                services.sessions[sid]=metadata
                services._write_descriptor(sid)
            state=profile/'session.json'
            with os.fdopen(fs.open(state,os.O_WRONLY|os.O_CREAT|os.O_EXCL|fs.O_NOFOLLOW,0o600),'w') as stream:
                identity={'sessionId':native_sid}
                if imported is not None:
                    identity['nativeImported']=True
                elif not body.get('mcpServers') and not body.get('parentSessionId'):
                    # Empty model-free drafts are in-memory only. Preserve the
                    # original tool restrictions when the first model binds.
                    fields=('titleGenerationEnabled','toolAllowlist','toolDenylist','additionalDirectories',
                            'dynamicWorkflowEnabled','dynamicWorkflowMode','offPeakToolEnabled')
                    identity['draft']={'workspacePath':server.workspace.root,
                                       **{key:body[key] for key in fields if key in body}}
                json.dump(identity,stream)
            if imported is not None:
                rows=control.request('v4/conversation/rowsRange',{'workspace':header['workspace'],'sessionId':native_sid,'limit':200,'clientMode':'desktop-continuous'})
                # A bounded cache may be incomplete; the canonical RPC remains
                # available for full paging and the native ledger is untouched.
                services.cache_native_snapshot(sid,snapshot,provenance=imported.get('provenance'),conversation_rows=rows if not rows.get('hasMore') else None)
            services._changed(sid,'state')
            return snapshot
        finally:
            control.close()


def bind_unbound(services,sid,destination):
    """Move the existing owned ledger exactly once; never manufacture a turn."""
    descriptor=services.sessions.get(sid,{})
    if not descriptor.get('nativeUnboundProfile'):
        return
    source=services.descriptor_root/sid/'zcode/native-state/unbound'
    with NativeStorage(services.server).lock,services.lock:
        if source.is_symlink() or destination.is_symlink() or destination.exists():
            raise ModelError(409,'native_storage_binding_conflict','未绑定账本与目标身份目录冲突，未覆盖或丢弃会话')
        destination.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        # The owned plugin link is absolute; migration preserves its target.
        os.replace(source,destination)
        descriptor['nativeUnboundProfile']=False
        services._write_descriptor(sid)


def create_side(services, envelope, bridge, executor):
    """Open a separate Gloom selection pane. Caller serializes creation per parent."""
    server = services.server
    parent, command = envelope['sessionId'], envelope['commandId']
    # The original request may have completed while a second window waited.
    existing = services._command_result({'sessionId':parent, 'commandId':command})
    if isinstance(existing, dict):
        return {**existing, 'status':'duplicate'}
    config, _, turns, _ = services.projection._thin_facts(parent)
    if config.get('sessionKind') == 'selection_side_chat':
        raise ModelError(409, 'nested_side_session', '请从主会话打开侧问')
    if config.get('workspacePath', server.workspace.root) != server.workspace.root:
        raise ModelError(403, 'workspace_mismatch', '会话不属于当前项目')
    # Older /chat sessions have a turn ledger without a V4 create descriptor.
    # Only inherit runtime settings. Do not copy prompts, approvals or the goal.
    last = turns[-1] if turns else {}
    engine = last.get('executor') or config.get('executor') or executor
    first = envelope['payload'].get('firstInput')
    selection = (first or {}).get('modelSelection') or services.projection._selection(config, turns)
    if not selection:
        selection = services._selection({}, parent)
    initial = {'parentSessionId':parent, 'selection':selection,
               'persistence':'immediate' if first else 'deferred'}
    if config.get('projectId'):
        initial['projectId'] = config['projectId']
    prefs = server.preferences.call({}, server.history)['values']
    modes = server.modes
    inherited = modes.change({'op':'get','sessionId':parent}, prefs)
    cwd = config.get('cwd') or server.workspace.root
    child = uuid4().hex
    result = {'type':'createSelectionSideSession','sessionId':child}
    with admit(server, child, cwd=cwd):
        # Apply exactly the effective permission in the parent's project, without
        # promoting it to a default for unrelated projects or future chats.
        blank = modes.change({'op':'get','sessionId':child}, prefs)
        for field, before, after in (
            ('permission', blank['permissions']['currentValue'], inherited['permissions']['currentValue']),
            ('preset', blank['preset'], inherited['preset']),
            ('team', blank['teamEnabled'], inherited['teamEnabled']),
            ('plan', blank['plan']['active'], inherited['plan']['active']),
        ):
            if before != after:
                key = {'team':'enabled','plan':'active'}.get(field, 'value')
                modes.change({'op':field, 'sessionId':child, key:after}, prefs)
        services._initialize(initial, child, bridge, engine, cwd=cwd, admitted=True)
        with services.lock:
            services.sessions[child]['sessionKind'] = 'selection_side_chat'
            services._write_descriptor(child)
        if first:
            try:
                sent = services._send('sendPrompt', {'taskId':child, 'queryId':command,
                    'content':first['text']}, child, bridge, engine, admitted=True)
            except Exception:
                # A rejected first input must never leave a visible empty child.
                runs = getattr(server, 'runs', None)
                accepted = False
                if runs is not None:
                    with runs.lock:
                        accepted = runs.rows.get(command, {}).get('sessionId') == child
                if not accepted:
                    for actor in services._actors(child):
                        actor.close()
                    with services.lock:
                        services.sessions[child].update(nativeDeleted=True, closed=True)
                        services._write_descriptor(child)
                    raise
                sent = {'commandId':command}
            result['input'] = {'delivery':'startNow','inputId':sent['commandId']}
        ack = {'commandId':command, 'status':'accepted', 'revisionAtDecision':services.sequence, 'result':result}
        with services.lock:
            services.sessions.setdefault(parent, {}).setdefault('commandReceipts', {})[command] = ack
            services._write_descriptor(parent)
    services._changed(parent, 'state')
    return ack
