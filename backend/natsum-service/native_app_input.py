"""Capability-bound Window Host writes through the ordinary native V4 ledger."""
import hashlib
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from omlx import ModelError


def _check(condition):
    if not condition:
        raise ModelError(403, 'untrusted_extension_source', '扩展写入未绑定到当前桌面宿主')


def _services(owner, workspace):
    from native_services import NativeServices
    from workspace_context import WorkspaceContexts
    if workspace != owner.workspace.root:
        with owner.workspace_contexts_lock:
            if owner.workspace_contexts is None:
                owner.workspace_contexts = WorkspaceContexts(owner)
        owner = owner.workspace_contexts.select(quote(workspace, safe=''))
    with owner.native_services_lock:
        if owner.native_services is None:
            owner.native_services = NativeServices(owner)
            owner.modes.invalidate = owner.native_services.dirty.set
        return owner.native_services


def _sandbox_scope(target,account):
    owner, binding = target.get('account'), target.get('binding')
    _check(isinstance(owner,dict) and set(owner)=={'userId','provider','origin'} and isinstance(binding,dict))
    if account:
        _check(owner=={'userId':account['userId'],'provider':'DeekSuck','origin':account['origin']})
    else:
        _check(owner['userId'] is None and owner['provider'] is None)
    kind, workspace, sid = binding.get('kind'), target.get('workspacePath'), target.get('sessionId')
    _check(isinstance(workspace,str) and Path(workspace).is_absolute() and isinstance(sid,str) and 0<len(sid)<=256)
    return kind,workspace,sid,binding


def _sandbox(server, target, account):
    """Turn an authenticated Main registration into a narrow sendText command."""
    _check(not set(target) - {'workspacePath','sessionId','requestId','account','binding',
                              'text','genUiContext','attachments'})
    kind,workspace,sid,binding=_sandbox_scope(target,account)
    request_id, text = target.get('requestId'), target.get('text')
    _check(isinstance(request_id,str) and re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',request_id))
    _check(isinstance(text,str) and text.strip())
    body = {'text':text,'requestedDelivery':'queue'}
    if kind=='pluginUi':
        _check(set(binding)=={'kind','scopeId','pluginId'} and 'genUiContext' not in target)
        plugin, scope = binding['pluginId'], binding['scopeId']
        _check(isinstance(plugin,str) and re.fullmatch(r'[^\s\x00-\x1f]{1,512}',plugin))
        _check(isinstance(scope,str) and re.fullmatch(r'(?:tool|surface):[^\x00-\x1f]{1,1024}',scope))
        source = {'kind':kind,'pluginId':plugin,'toolCallId':scope.removeprefix('tool:')}
        if 'attachments' in target:
            _check(isinstance(target['attachments'],list))
            body['attachments']=target['attachments']
    elif kind=='genUi':
        _check(not set(binding)-{'kind','path','title'} and 'attachments' not in target)
        path = binding.get('path')
        _check(isinstance(path,str) and Path(path).is_absolute() and '..' not in Path(path).parts)
        root = Path(server.data_root)/'features'/'.gloom'/'v2'/'visualizations'
        _check(Path(path).is_relative_to(root) and re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*\.html',Path(path).name))
        source = binding.copy()
        if 'genUiContext' in target:
            context = target['genUiContext']
            _check(isinstance(context,list) and len(context)<=1 and all(
                isinstance(row,dict) and set(row)=={'path','state'} and row['path']==path for row in context))
            body['genUiContext']=context
    else:
        _check(False)
    key=json.dumps([workspace,sid,binding,request_id],sort_keys=True,separators=(',',':'))
    envelope={'clientId':'local:client:sandbox:'+kind,'commandId':'sandbox-'+hashlib.sha256(key.encode()).hexdigest(),
              'sessionId':sid,'type':'sendText','issuedAt':int(time.time()*1000)}
    return workspace, source, envelope, {**body,'source':source}


def dispatch(server, args, bridge, account, *, method='appControl.command'):
    """Called only on /electronHost after the local capability check.

    WindowHost has rechecked the original sessions.write grant. The submitted
    input must have *no* source. Rebuild it from the private host binding and
    require the exact caller id issued by the original AppControl service.
    """
    _check(len(args) == 1 and isinstance(args[0], dict))
    target = args[0]
    if method=='sandbox.command':
        if target.get('operation') in ('sample','cancelSampling'):
            kind,workspace,sid,binding=_sandbox_scope(target,account)
            cancel=target['operation']=='cancelSampling'
            _check(kind=='pluginUi' and set(binding)=={'kind','instance','serverName','pluginId'})
            _check(set(target)=={'workspacePath','sessionId','account','binding','operation','operationId'}|
                   (set() if cancel else {'request'}))
            op=target['operationId']
            _check(isinstance(op,str) and 0<len(op)<=128 and isinstance(binding['instance'],dict)
                   and isinstance(binding['instance'].get('token'),str))
            _check(cancel or isinstance(target['request'],dict))
            from native_sampling import dispatch as sample
            principal=(account['origin'],account['userId']) if account else (None,None)
            return sample(_services(server,workspace),bridge,sid,binding,op,target.get('request'),principal=principal)
        workspace,source,envelope,payload=_sandbox(server,target,account)
        return _admit(server,bridge,account,workspace,source,envelope,payload,None)
    _check(method == 'appControl.command')
    _check(not set(target) - {'workspacePath', 'connectionId', 'envelope', 'projectId'})
    workspace, connection = target.get('workspacePath'), target.get('connectionId')
    _check(isinstance(workspace, str) and isinstance(connection, str))
    binding = re.fullmatch(r'extension-host:[0-9]+:([^\s\x00-\x1f]{1,512})', connection)
    _check(binding)
    plugin = binding[1]
    source = {'kind': 'extension', 'pluginId': plugin}
    envelope = target.get('envelope')
    _check(isinstance(envelope, dict) and envelope.get('clientId') == 'local:client:extension:' + plugin)
    _check(isinstance(envelope.get('commandId'), str) and re.fullmatch(r'app-control-[a-f0-9]{64}', envelope['commandId']))
    kind, body = envelope.get('type'), envelope.get('payload')
    _check(isinstance(body, dict) and kind in ('createSession', 'sendText'))
    project = target.get('projectId')
    if kind == 'createSession':
        _check(isinstance(project, str) and project and envelope.get('sessionId') is None)
        _check(set(body) == {'workspaceId', 'config', 'firstInput'} and body['workspaceId'] == workspace)
        first = body['firstInput']
        _check(isinstance(first, dict) and not set(first) - {'text', 'modelSelection', 'mode', 'planEnabled'})
        _check(body['config'] == {k: v for k, v in first.items() if k != 'text'})
        payload = {**body, 'firstInput': {**first, 'source': source}}
    else:
        _check(project is None and isinstance(envelope.get('sessionId'), str) and envelope['sessionId'])
        _check(not set(body) - {'text', 'requestedDelivery', 'modelSelection'} and body.get('requestedDelivery') == 'queue')
        payload = {**body, 'source': source}
    return _admit(server,bridge,account,workspace,source,envelope,payload,project)


def _admit(server,bridge,account,workspace,source,envelope,payload,project):
    kind = envelope['type']
    services = _services(server, workspace)
    services._validate_target({'workspacePath':workspace})
    # Validate before reserving a task. The same project repository used by
    # AppControl owns creation receipts, including retries after a lost ACK.
    command = services._local('nativeProtocol', 'validateCommand', [{
        'envelope': {**envelope, 'payload': payload},
        'workspace': {'workspacePath': workspace, 'workspaceKey': workspace}}])
    if kind == 'createSession':
        prepared = services._facade('__prepareSession', [{
            'projectId': project, 'workspacePath': workspace,
            'creationCommand': {key: command[key] for key in ('clientId', 'commandId')},
        }], account, 'desktop-continuous')
        if prepared.get('additionalDirectories'):
            raise ModelError(409, 'native_workspace_configuration', '此项目包含附加目录，扩展无法在当前内核创建会话')
        sid = command['payload']['sessionId'] = prepared['sessionId']
        executor = 'auto'
    else:
        sid = command['sessionId']
        # A session opened in the composer can have a turn ledger but no V4
        # create descriptor. Prefer its last engine after a GUI engine switch.
        descriptor, _, turns, _ = services.projection._thin_facts(sid)
        last = turns[-1] if turns else {}
        executor = last.get('executor') or descriptor.get('executor') or 'auto'
    # Concurrent redeliveries can arrive on different host generations. The
    # project owner assigned both the same stable sid. Serialize admission so
    # the second receives the first ACK and never schedules another turn.
    with services.lock:
        lock = services.configuration_locks.setdefault(sid, threading.RLock())
    with lock:
        result = services._conversation_command(
            {'workspacePath': workspace, 'projectId': project, 'envelope': command},
            bridge, executor, account, host_source=source)
    if kind == 'createSession' and result.get('result', {}).get('input'):
        from local_features import workspace_features
        _check(result['result']['sessionId'] == sid)
        snapshot = services.projection.session_snapshot(sid)
        workspace_features(services.server).exchange({
            'id': str(uuid4()), 'op': 'nativeAppTask', 'snapshot': snapshot, 'account': account,
        })
    return result
