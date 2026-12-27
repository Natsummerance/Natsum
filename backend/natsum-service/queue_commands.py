"""Atomic Gloom queue mutations. The running engine never owns an editor lock."""
import copy
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import time
from omlx import ModelError
from model_services import models_for


QUEUE_COMMANDS = frozenset({
    'lockQueueItemEdit', 'releaseQueueItemEdit', 'editQueueItem', 'applyQueueItemsConfig',
    'deleteQueueItem', 'sendQueuedNow', 'reorderQueueItem', 'setAutoDrain', 'setFollowupMode',
})

_DELIVERY = ('requestedDelivery','heldQueueDisposition','expectedHeldQueueItemIds','expectedForegroundExecutionId')
_COMPACT = re.compile(r'^\s*/(?:compact|compress)(?=\s|$)',re.I)


def compact_input(item, text):
    """Slash text accompanied by user material is a message, never maintenance."""
    if (not isinstance(text,str) or not _COMPACT.match(text) or item.get('task')=='workflow'
            or item.get('inputKind')=='sendGoalCommand'
            or any(item.get(key) for key in ('workflowStep','selectedFile','textAttachments',
                                            'conversationQuotes','sharedContextRefs','source'))):
        return None
    return _COMPACT.sub('/compact',text,count=1)


def protect_compact_text(params, turn):
    """Keep ordinary /compact examples out of the CLI control parser, without changing history."""
    if not turn or turn.get('workflowStep') or params.get('task')=='workflow':return
    messages=params.get('messages')
    if not messages or not isinstance(messages,list) or not isinstance(messages[-1],dict):return
    last=messages[-1]
    content=last.get('content')
    if last.get('role')!='user' or not isinstance(content,str) or not _COMPACT.match(content):return
    if not params.get('selectedFile') and compact_input(turn,content):return
    visible=turn.get('text')
    extra=content[len(visible):] if isinstance(visible,str) and content.startswith(visible) else ''
    # Gloom already provided a quoted selection or attachment block. Put that
    # before the literal text. A file/reference expanded later needs a label.
    if extra.startswith(('\n\n# userselect:\n','\n\n用户附加的文件')):
        content=extra[2:]+'\n\n'+visible
    else:content='用户原文\n'+content
    params['messages']=[*messages[:-1],{**last,'content':content}]


def quotes(server,sid,items):
    """Validate raw composer references against Gloom's exact shared quote schema."""
    root=server.workspace.root
    envelope={'type':'sendText','workspace':{'workspacePath':root,'workspaceKey':root},
              'sessionId':sid,'issuedAt':int(time.time()*1000),'commandId':'quote-check','clientId':'natsum',
              'payload':{'text':'','conversationQuotes':items}}
    result=server.native_services._local('nativeProtocol','validateCommand',[
        {'envelope':envelope,'workspace':envelope['workspace']}])
    return result['payload']['conversationQuotes']


def worktree_config(server, sid):
    if not isinstance(sid,str):
        raise ModelError(400,'invalid_session','会话标识无效')
    services = getattr(server, 'native_services', None)
    descriptor = services.sessions.get(sid,{}) if services is not None else {}
    if descriptor.get('nativeDeleted'):
        raise ModelError(404, 'native_session_deleted', '原生会话已经删除')
    cwd = descriptor.get('cwd')
    if not cwd or cwd == server.workspace.root:
        return {}
    try:
        return {'cwd':str(Path(cwd).resolve(strict=True))}
    except OSError:
        raise ModelError(409,'worktree_missing','会话的工作树已不可用')


def scheduled_config(server, params, config):
    """Host-authenticated scheduler request. Never change a target conversation's grant."""
    from modes import MODE_PERMISSIONS
    from omlx import ModelError
    schedule = params.pop('scheduledTask')
    if (not isinstance(schedule,dict) or set(schedule) != {'newSession','mode'}
            or type(schedule['newSession']) is not bool or params.get('executor') != 'auto'):
        raise ModelError(400,'invalid_schedule','定时任务参数无效')
    config['inputIntent'] = {'backgroundDispatch':True, 'toolDisallowlist':['CronCreate','CronUpdate','CronDelete']}
    mode = schedule['mode']
    if mode is None:return
    if not isinstance(mode,str) or mode not in MODE_PERMISSIONS:
        raise ModelError(400,'invalid_mode','定时任务权限无效')
    config['mode'] = mode
    config['planActivation'] = None
    if not schedule['newSession']:return
    # The host allocates a new UUID per run. Commit only the session's own
    # grant, never a global default or the permission of an existing target.
    sid=params['sessionId']
    prefs=server.preferences.call({}, server.history)['values']
    state=server.modes.change(dict(op='get',sessionId=sid),prefs)
    if state['revision']!=params.get('modeRevision') or state['revision']!=0:
        raise ModelError(409,'stale_mode','定时任务会话已变更')
    if prefs.get('plugin.ui-permission-presets') is not False:
        state=server.modes.change(dict(op='permission',sessionId=sid,value=MODE_PERMISSIONS[mode]),prefs)
    if mode=='plan':
        state=server.modes.change(dict(op='plan',sessionId=sid,active=True,executor='auto',
                                      expectedRevision=state['revision']),prefs)
        config['planActivation']=server.modes.queue_plan(sid,expected_revision=state['revision'])[1]
    params['modeRevision']=state['revision']


def submit_chat(server, params, scoped, account_token=None, *, remote_client=False):
    """The streaming endpoint always starts one turn. Queued/guide inputs use /runs."""
    from service import _runs_of, begin_chat
    sid = params.get('sessionId')
    delivery = {key:params.pop(key) for key in _DELIVERY if key in params}
    turn=params.get('clientTurn')
    if isinstance(turn,dict):
        protect_compact_text(params,turn)
        if params.get('task')!='workflow' and not params.get('selectedFile') and compact_input(turn,turn.get('text')):
            delivery['kind']='compact'
    if server.history is None or not sid:
        if 'scheduledTask' in params:
            raise ModelError(409,'runs_disabled','定时任务需要本地会话记录')
        if any(k in delivery for k in _DELIVERY):
            raise ModelError(409, 'runs_disabled', '发送控制需要开启本地历史记录')
        return begin_chat(server, params, scoped, account_token=account_token, remote_client=remote_client)
    owner = _runs_of(server)
    config = worktree_config(server,sid)
    with foreground(owner, sid, params.get('requestId'), delivery, account_token):
        if 'scheduledTask' in params:
            scheduled_config(server,params,config)
        return begin_chat(server, params, scoped, account_token=account_token, remote_client=remote_client,
                          **({'queue_config':config} if config else {}))


def _held(owner, sid, items, body, token, idle):
    """Compare the exact confirmed set, never discard a later or foreign input."""
    disposition = body.get('heldQueueDisposition')
    expected = body.get('expectedHeldQueueItemIds')
    if disposition not in (None, 'keepQueueAndSend', 'clearQueueAndSend'):
        raise ModelError(400, 'invalid_queue_action', '暂停队列操作无效')
    held = idle and sid in owner.paused and bool(items)
    keys = {row['queueItemId'] for row in items}
    if ((expected is None and disposition=='clearQueueAndSend') or
            (expected is not None and (not held or not isinstance(expected,list)
             or not all(isinstance(k,str) for k in expected) or len(expected)!=len(keys) or set(expected)!=keys))):
        raise ModelError(409, 'guard.heldQueueConfirmationStale', '暂停队列已变化，请重新确认')
    # GloomTaskServiceAdapter sends keepQueueAndSend unconditionally, even
    # when the session has no held inputs. With no confirmation IDs this is
    # a non-destructive preference. Explicit confirmations remain CAS above.
    if not held:
        return set()
    if not disposition:
        raise ModelError(409, 'heldQueueDispositionRequired', '请先选择保留或清空暂停队列')
    if disposition=='clearQueueAndSend' and any(row.get('editLock') for row in items):
        raise ModelError(409,'queue_edit_locked','请先结束编辑再清空队列')
    for item in items:
        owner._reconnect_item(item, token)
    return keys if disposition=='clearQueueAndSend' else set()


def compact_guard(owner, sid):
    """One compact at a time, including an item entering the kernel."""
    if (owner._dispatching.get(sid,{}).get('kind')=='compact'
            or any(item['sessionId']==sid and item.get('kind')=='compact' for item in owner.queue)
            or any(row['sessionId']==sid and not row['done'] and (
                (row['turn'].get('compaction') or {}).get('status')=='running'
                or compact_input(row['turn'],row['turn'].get('text')))
                for row in owner.rows.values())):
        raise ModelError(409,'compactOperationLock','已在压缩或等待压缩')


def _check_stop_owner(owner, active, token):
    if active and active['turn'].get('provider')=='DeekSuck':
        from native_browser import principal
        account=owner._principal(token)
        if not account or principal(getattr(active['active'],'catalog_bridge',None))!=(account['origin'],str(account['userId'])):
            raise ModelError(403,'queue_owner_mismatch','请使用正在运行的 DeekSuck 账号继续')


@contextmanager
def foreground(owner, sid, rid, body, token, *, allow_queue=False):
    """Reserve this foreground only. Do not hold the run lock across a CLI stop/start."""
    if (not isinstance(sid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',sid)
            or not isinstance(rid,str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}',rid)):
        raise ModelError(400, 'invalid_request', '消息缺少会话或请求标识')
    if body.get('requestedDelivery') not in (None,'startNow','queue','guide'):
        raise ModelError(400, 'invalid_queue_action', '消息发送方式无效')
    force = body.get('requestedDelivery')=='startNow'
    with owner.lock:
        owner._check_queue_request(rid)
        active = next((r for r in owner.rows.values() if r['sessionId']==sid and not r['done']), None)
        blocked = sid in owner._dispatching or any(w.sid==sid for w in owner.workflows.values())
        items = [row for row in owner.queue if row['sessionId']==sid]
        expected = body.get('expectedForegroundExecutionId')
        if expected is not None and (not force or not active or active['turn']['id']!=expected):
            raise ModelError(409,'guard.stopTargetChanged','当前执行已变化，未停止其他任务')
        if owner.closed or sid in owner._editing:
            raise ModelError(409,'session_busy','此会话正在处理另一条指令')
        compact = body.get('kind')=='compact'
        if compact:compact_guard(owner,sid)
        clear = set() if compact else _held(owner,sid,items,body,token,not active and not blocked)
        enqueue = not force and (active is not None or blocked or bool(items and (compact or sid not in owner.paused)))
        if (force and blocked) or (enqueue and not allow_queue):
            raise ModelError(409,'session_busy','此会话已有运行中的任务')
        if not enqueue:
            _check_stop_owner(owner, active, token)
            owner._editing[sid]=rid
    if enqueue:
        yield False
        return
    try:
        if active:
            with owner.lock:
                previous=owner.paused.get(sid)
                if not active['done']:
                    owner.cancel(active['turn']['id'])
                    if previous is None:owner.paused.pop(sid,None)
                    else:owner.paused[sid]=previous
                if not owner.lock.wait_for(lambda:active.get('active') is None,timeout=20):
                    raise ModelError(409,'session_busy','原生内核尚未停止，请稍后重试')
        yield True
        # Only discard the confirmed items after the new command was admitted.
        if clear:
            with owner.lock:
                old,previous=owner.queue,owner.paused.get(sid)
                owner.queue=[row for row in old if row['sessionId']!=sid or row['queueItemId'] not in clear]
                if not any(row['sessionId']==sid for row in owner.queue) and owner.paused.get(sid)!='manual':
                    owner.paused.pop(sid,None)
                try:owner._renumber(sid)
                except Exception:
                    owner.queue=old
                    owner.paused[sid]=previous or 'error'
                    raise
    finally:
        with owner.lock:
            owner._editing.pop(sid,None)
            owner.lock.notify_all()
        owner._drain(sid)


def submission_policy(body):
    """Carry Gloom's per-input tool catalog restrictions, never grant a tool."""
    names=body.get('toolDisallowlist',body.get('toolDenylist',[]))
    if not isinstance(names,list) or any(not isinstance(name,str) or not name for name in names):
        raise ModelError(400,'invalid_tool_filter','本轮工具限制无效')
    denied=set(names)
    if body.get('automationId'):denied.update(('CronCreate','CronUpdate','CronDelete'))
    if body.get('offPeakTaskId'):denied.add('OffPeakCreate')
    return {**({'toolDisallowlist':sorted(denied)} if denied else {}),
            **({'backgroundDispatch':True} if body.get('automationId') or body.get('offPeakTaskId') else {})}


def send_text(services, envelope, bridge, executor, account=None, *, remote=False, host_source=None):
    """V4 text admission uses the same durable queue and native dispatch as the composer."""
    from deeksuck_auth import LOCAL_COOKIE,get_cookie
    sid, rid, body = envelope['sessionId'], envelope['commandId'], envelope['payload']
    if body.get('source') and body['source']!=host_source:
        raise ModelError(403,'untrusted_input_source','输入来源只能由本机 Host 提供')
    if body.get('genUiContext') and (not isinstance(host_source,dict) or host_source.get('kind') not in ('genUi','pluginUi')):
        raise ModelError(403,'untrusted_input_source','交互上下文只能由本机 Host 提供')
    if bridge is None:
        raise ModelError(503,'backend_unavailable','模型服务未连接')
    selection = services._selection(body,sid)
    if body.get('modelSelectionBasis'):
        current = services._selection({},sid)
        if current!=body['modelSelectionBasis']:selection=current
    token = get_cookie((account or {}).get('cookie'),LOCAL_COOKIE)
    files = services.attachments.resolve(sid,body.get('attachments') or [])
    intent = {'clientId':envelope['clientId'],'modelSelection':selection,**submission_policy(body)}
    if host_source:intent['source']=host_source
    if host_source and 'genUiContext' in body:intent['genUiContext']=body['genUiContext']
    if body.get('conversationQuotes'):intent['conversationQuotes']=body['conversationQuotes']
    effort = selection.get('options',{}).get('reasoningLevel')
    text = body['text']
    if not text.strip() and 'conversationQuotes' in intent:text='请查看所引用的内容。'
    item = {'requestId':rid,'text':text,'textAttachments':files,'executor':executor,'task':'chat',
            'provider':selection['providerId'],'model':selection['modelId'],
            **({'effort':effort} if effort else {}),
            **({'sharedContextRefs':body['context_refs']} if body.get('context_refs') else {}),
            **{k:body[k] for k in (*_DELIVERY,'mode','planEnabled') if k in body}}
    return _admit(services,envelope,executor,token,item,intent,remote)


def _admit(services,envelope,executor,token,item,intent,remote):
    from service import _runs_of
    sid,rid=envelope['sessionId'],envelope['commandId']
    selection=intent['modelSelection']
    owner = _runs_of(services.server)
    def revision():
        # A first prompt may be held before any native process or history
        # row exists. Deciding it must not start or manufacture a session.
        current=services.sessions.get(sid,{}).get('revision')
        if not isinstance(current,int):current=services.projection._event_seq(sid)
        return current+owner.queue_revision(sid)
    try:
        state = owner.enqueue(sid,item,account_token=token,remote_client=remote,intent=intent)
    except ModelError as exc:
        if exc.code not in ('heldQueueDispositionRequired','guard.heldQueueConfirmationStale','queue_edit_locked','session_busy','compactOperationLock'):
            raise
        return {'commandId':rid,'status':'rejected','reasonCode':exc.code,'message':exc.message,
                'revisionAtDecision':revision()}
    delivery = state.get('guidedInput',{}).get('delivery') or state.get('delivery','queue')
    services._changed(sid,'state')
    ack = {'commandId':rid,'status':'accepted','revisionAtDecision':revision(),
           'result':{'type':'inputAccepted','delivery':delivery,'inputId':rid}}
    with services.lock:
        record=services.sessions.setdefault(sid,{})
        record.setdefault('createdAt',int(time.time()*1000))
        record.setdefault('executor',executor)
        record.setdefault('selection',selection)
        if delivery=='startNow':record['persistence']='immediate'
        record.setdefault('commandReceipts',{})[rid]=ack
        services._write_descriptor(sid)
    return ack


def send_compact(services,envelope,bridge,executor,account=None,*,remote=False):
    """Manual maintenance runs through the existing native /compact adapter."""
    from deeksuck_auth import LOCAL_COOKIE,get_cookie
    if bridge is None:raise ModelError(503,'backend_unavailable','模型服务未连接')
    selected=services._selection(envelope['payload'],envelope['sessionId'])
    effort=selected.get('options',{}).get('reasoningLevel')
    item={'requestId':envelope['commandId'],'text':'/compact','model':selected['modelId'],
          'provider':selected['providerId'],'executor':executor,'requestedDelivery':'queue',
          **({'effort':effort} if effort else {})}
    intent={'kind':'compact','clientId':envelope['clientId'],'modelSelection':selected}
    return _admit(services,envelope,executor,get_cookie((account or {}).get('cookie'),LOCAL_COOKIE),item,intent,remote)


def _goal_check(server, sid, body):
    preferences=server.preferences.call({},server.history)['values']
    state=server.modes.change({'op':'get','sessionId':sid},preferences)
    if body.get('mode')=='plan' or body.get('planEnabled') or state['plan']['active']:
        raise ModelError(409,'guard.planGoalMutuallyExclusive','请先退出计划模式')
    if preferences.get('plugin.ui-goal') is False:
        raise ModelError(403,'plugin_disabled','目标插件已停用')
    return preferences,state


def send_goal(services,envelope,bridge,executor,account=None,*,remote=False):
    """Freeze a typed goal at admission. The selected native owner executes it at drain."""
    from deeksuck_auth import LOCAL_COOKIE,get_cookie
    body=envelope['payload']
    sid,rid=envelope['sessionId'],envelope['commandId']
    objective=re.sub(r'^/goal(?:\s+|$)','',body['text'].strip()).strip()
    if not objective:raise ModelError(400,'invalid_goal','请填写会话目标')
    if bridge is None:raise ModelError(503,'backend_unavailable','模型服务未连接')
    _goal_check(services.server,sid,body)
    if executor in ('pi','loop','auto','model') and 'baseRevision' in envelope:
        current=services.projection.session_snapshot(sid)['runtime']['stateRevision']
        if envelope['baseRevision']!=current:
            return {'commandId':rid,'status':'stale','reasonCode':'proto.staleRevision','revisionAtDecision':current}
    selected=services._selection(body,sid)
    effort=selected.get('options',{}).get('reasoningLevel')
    item={'requestId':rid,'text':'/goal '+objective,'model':selected['modelId'],'provider':selected['providerId'],
          'executor':executor,'requestedDelivery':'queue',**({'effort':effort} if effort else {}),
          **{key:body[key] for key in ('mode','planEnabled','expectedHeldQueueItemIds','heldQueueDisposition') if key in body}}
    intent={'kind':'sendGoalCommand','clientId':envelope['clientId'],'modelSelection':selected}
    return _admit(services,envelope,executor,get_cookie((account or {}).get('cookie'),LOCAL_COOKIE),item,intent,remote)


def _goal_route(service,item,bridge,objective,preferences,state):
    """Resolve the saved goal rule or one model decision, never infer chat from the text."""
    from executors import route_task
    sid=item['sessionId']
    selected=item['modelSelection']
    key=(item['provider'],item['model'])
    if (selected.get('providerId'),selected.get('modelId'))!=key:
        raise ModelError(409,'goal_model_mismatch','排队目标的模型选择已变化，请重新确认')
    descriptor=service.sessions.get(sid,{})
    if descriptor.get('workspacePath',service.server.workspace.root)!=service.server.workspace.root:
        raise ModelError(403,'workspace_mismatch','目标不属于当前工作区')
    executor=item['executor']
    if descriptor.get('nativeImported') or descriptor.get('nativeWorktree'):
        bound=descriptor.get('executor')
        if not bound or bound in ('auto','model') or executor not in ('auto','model',bound):
            raise ModelError(409,'session_mismatch','目标必须使用原生会话绑定的内核')
        executor=bound
    matches=[m for m in models_for(bridge,*key) if (m.get('provider'),m.get('id'))==key]
    if len(matches)!=1:raise ModelError(404,'model_unavailable','所选供应商的模型不可用')
    model=matches[0]
    options=selected.get('options') or {}
    effort=item.get('effort') or options.get('reasoningLevel') or options.get('reasoningEffort')
    route={'executor':executor,'provider':key[0],'effort':effort}
    from modes import queued_permission
    task={'kind':'goal','requirements':['goals'],'routingPreset':state['preset'],
          'permission':queued_permission(state,item),'teamEnabled':state.get('teamEnabled',False)}
    return route_task(route,model,task,preferences,[{'role':'user','content':objective}],bridge)


def dispatch_goal(owner,item,bridge,token):
    """Never turn an admitted /goal into an ordinary prompt on replay."""
    from native_services import _client_scope
    from native_admission import admit
    from deeksuck_auth import LOCAL_COOKIE
    server=owner.server
    service=server.native_services
    if service is None or bridge is None:
        raise ModelError(409,'native_not_ready','请在原会话内恢复目标')
    sid,rid=item['sessionId'],item['requestId']
    objective=re.sub(r'^/goal(?:\s+|$)','',item['text'].strip()).strip()
    if not objective:raise ModelError(400,'invalid_goal','请填写会话目标')
    preferences,state=_goal_check(server,sid,item)
    if state.get('goal'):raise ModelError(409,'existing_goal','已有目标，请编辑或清除')
    selection=item['modelSelection']
    params=dict(sessionId=sid,action='set',inputId=rid,objective=objective,selection=selection)
    remote=item.get('remoteClient') is True
    with _client_scope(remote),admit(server,sid,**worktree_config(server,sid)):
        executor=_goal_route(service,item,bridge,objective,preferences,state)
        # The model chooser may take time. Do not cross a concurrent permission,
        # account or plan change after that decision.
        _,current=_goal_check(server,sid,item)
        if current['revision']!=state['revision']:raise ModelError(409,'stale_mode','会话模式已变化，请重新确认目标')
        if item.get('principal') and owner._principal(token)!=item['principal']:
            raise ModelError(403,'queue_owner_mismatch','请使用排队时的 DeekSuck 账号继续')
        from modes import queued_permission
        with owner.lock:
            owner._adopting_goals[sid]=dict(requestId=rid,executor=executor,requested=item['executor'],
                objective=objective,mode=queued_permission(current,item))
        try:
            if executor in ('codex','claude','opencode'):
                from thread_goals import call
                call(service,params,bridge,executor)
                service._remember_goal_owner(sid,executor,'set',requested=item['executor'])
            elif executor in ('dsh','zcode'):
                if executor=='dsh':
                    service._gateway_goal(sid,bridge,'create',objective,selection)
                else:
                    identity=owner._principal(token)
                    account={**identity,'cookie':LOCAL_COOKIE+'='+token} if identity else None
                    service._zcode_goal(params,bridge,account,{'trustedClientMode':
                        'web-remote-replayable' if remote else 'desktop-continuous'})
                service._remember_goal_owner(sid,executor,'set',requested=item['executor'])
                with owner.lock:owner.lock.wait_for(lambda:sid not in owner._adopting_goals,timeout=8)
            else:
                # Pi and Loop retain the host objective. Pin the result so a
                # model-routed input is never routed twice.
                fresh=server.modes.change(dict(op='create',sessionId=sid,objective=objective),preferences)['goal']
                try:
                    owner._dispatch({**item,'executor':executor,'kind':'sendText','inputKind':'sendGoalCommand',
                                     'text':objective},account_token=token)
                except Exception:
                    try:server.modes.change(dict(op='clear',sessionId=sid,ref={k:fresh[k] for k in ('id','revision')}),preferences)
                    except ModelError:pass
                    raise
                service._changed(sid,'state')
        finally:
            with owner.lock:owner._adopting_goals.pop(sid,None)


def validate(services, params):
    """Run the same upstream command/payload validator as the Gloom Agent route."""
    kind = params.get('type')
    if not isinstance(kind, str) or kind not in QUEUE_COMMANDS or not params.get('commandId') or not params.get('clientId'):
        raise ModelError(400, 'invalid_queue_command', '排队操作参数无效')
    command = {key:params.get(key) for key in ('sessionId','type','commandId','clientId','payload')}
    command.update(issuedAt=int(time.time()*1000), baseRevision=params.get('expectedRevision',0))
    root = services.server.workspace.root
    return services._local('nativeProtocol','validateCommand',[
        {'envelope':command,'workspace':{'workspacePath':root,'workspaceKey':root}}])


def _selection(owner, item, body, token):
    if 'mode' in body:
        item['mode'] = body['mode']
    if 'planEnabled' in body:
        item['planEnabled'] = body['planEnabled']
    if 'modelSelection' not in body:
        return
    selected = body['modelSelection']
    provider = selected['providerId']
    if provider == 'DeekSuck':
        principal = owner._principal(token)
        if not principal:
            raise ModelError(401, 'login_required', '请选择已登录的 DeekSuck 账号')
        item['principal'] = principal
        owner._queue_tokens[item['queueItemId']] = token
    elif item.get('provider') == 'DeekSuck':
        owner._queue_tokens.pop(item['queueItemId'], None)
        item.pop('principal', None)
    item.update(provider=provider, model=selected['modelId'], modelSelection=copy.deepcopy(selected))
    effort = selected.get('options', {}).get('reasoningLevel')
    if effort:
        item['effort'] = effort
    else:
        item.pop('effort', None)


def _attachments(owner, sid, item, requested):
    """Keep existing bytes by reference. New refs must resolve in the same session."""
    from runs import queue_attachment_refs
    current = {entry['ref']: entry for entry in item.get('textAttachments', []) if entry.get('ref')}
    refs = [entry['ref'] for entry in requested]
    if len(set(refs)) != len(refs) or len(refs) > 128:
        raise ModelError(400, 'invalid_attachments', '排队消息的附件重复或过多')
    missing = [entry for entry in requested if entry['ref'] not in current]
    if missing:
        extra = owner.server.native_services.attachments.resolve(sid, missing)
        current.update({entry['ref']: entry for entry in extra})
    files = [current[key] for key in refs]
    if sum(entry.get('bytes') or 0 for entry in files) > 40*1024*1024:
        raise ModelError(400, 'invalid_attachments', '本轮附件过大')
    item.update(textAttachments=files, attachments=queue_attachment_refs(files))


def _mutate(owner, sid, kind, body, token, client_id, remote_client, settings):
    """Mutate copy-on-write state under the run owner's lock. Return changed, drain, stopId."""
    queue = owner.queue
    local = [item for item in queue if item['sessionId'] == sid]
    if kind == 'setFollowupMode':
        if body.get('mode') not in ('queue', 'guide'):
            raise ModelError(400, 'invalid_followup_mode', '后续输入模式无效')
        changed = settings.get('followupMode', 'queue') != body['mode']
        settings['followupMode'] = body['mode']
        return changed, False, None
    if kind == 'setAutoDrain':
        if type(body.get('autoDrain')) is not bool:
            raise ModelError(400, 'invalid_auto_drain', '自动发送状态无效')
        for item in local:
            owner._reconnect_item(item, token)
        if body['autoDrain']:
            return owner.paused.pop(sid, None) is not None, True, None
        changed = owner.paused.get(sid) != 'manual'
        owner.paused[sid] = 'manual'
        return changed, False, None
    if kind == 'applyQueueItemsConfig':
        wanted = set(body['queueItemIds'])
        changed = False
        for index, item in enumerate(queue):
            if (item['sessionId'] != sid or item['queueItemId'] not in wanted or item.get('editLock')
                    or item['kind'] == 'compact' or item['dispatch']['state'] != 'queued'):
                continue
            owner._reconnect_item(item, token)
            replacement = item.copy()
            _selection(owner, replacement, body, token)
            if replacement != item:
                queue[index] = replacement
                changed = True
        return changed, False, None

    key = body.get('queueItemId')
    item = next((item for item in local if item['queueItemId'] == key), None)
    if item is None or item['dispatch']['state'] != 'queued':
        raise ModelError(404, 'queue_item_not_found', '本会话没有这条待发送的消息')
    owner._reconnect_item(item, token)
    lock = item.get('editLock')
    editor = body.get('editorId')
    if lock and kind != 'releaseQueueItemEdit' and (kind != 'editQueueItem' or editor != lock['editorId']):
        raise ModelError(409, 'queue_edit_locked', '这条消息正在编辑')
    if kind == 'lockQueueItemEdit':
        if item['kind'] == 'compact' or not isinstance(editor, str) or not editor.strip():
            raise ModelError(409, 'queue_cannot_edit', '这条消息不能编辑')
        queue[queue.index(item)] = {**item, 'editLock': {
            'editorId': editor, 'clientId': client_id, 'inputOrigin': 'mobile' if remote_client else 'desktop'}}
        return True, False, None
    if kind == 'releaseQueueItemEdit':
        if not lock:
            return False, False, None
        # The original V4 release action also lets the user unfreeze an
        # abandoned editor from another window on the same account.
        queue[queue.index(item)] = {k:v for k,v in item.items() if k != 'editLock'}
        return True, True, None
    if kind == 'editQueueItem':
        if editor and (not lock or lock['clientId'] != client_id or editor != lock['editorId']):
            raise ModelError(409, 'queue_edit_lock_lost', '这条消息的编辑锁已失效')
        if item['kind'] == 'compact':
            raise ModelError(409, 'queue_cannot_edit', '无法编辑压缩任务')
        if item['kind']=='sendGoalCommand' and (body.get('attachments') or body.get('conversationQuotes')
                or not re.sub(r'^/goal(?:\s+|$)','',body['newText'].strip()).strip()):
            raise ModelError(400,'invalid_goal','排队目标需要有效正文，不能附带文件或选区')
        replacement = {**item, 'text': body['newText']}
        replacement.pop('editLock', None)
        if 'attachments' in body:
            _attachments(owner, sid, replacement, body['attachments'])
        if 'conversationQuotes' in body:
            replacement['conversationQuotes'] = copy.deepcopy(body['conversationQuotes'])
        if not replacement['text'].strip() and not replacement.get('textAttachments') and not replacement.get('conversationQuotes'):
            raise ModelError(400, 'invalid_queue_item', '排队消息没有内容')
        if item['kind']=='sendText' and (compact:=compact_input(replacement,replacement['text'])):
            compact_guard(owner,sid)
            replacement.update(kind='compact',text=compact,delivery={'requested':'queue','admitted':'queue'},
                               steer={'state':'notRequested'})
        _selection(owner, replacement, body, token)
        queue[queue.index(item)] = replacement
        return replacement != item, True, None
    if kind == 'deleteQueueItem':
        queue.remove(item)
        return True, True, None
    if kind == 'reorderQueueItem':
        before = body.get('beforeQueueItemId')
        if before == key:
            return False, False, None
        previous = local.copy()
        local.remove(item)
        if before is not None:
            anchor = next((row for row in local if row['queueItemId'] == before), None)
            if not anchor:
                raise ModelError(404, 'queue_item_not_found', '排序锚点不存在或已派发')
            local.insert(local.index(anchor), item)
        else:
            local.append(item)
        # Moving across a locked row would silently reorder that row too.
        if any(row.get('editLock') and row != old for row, old in zip(local, previous)):
            raise ModelError(409, 'queue_edit_locked', '请先结束编辑再调整顺序')
        reordered = iter(local)
        owner.queue = [next(reordered) if row['sessionId'] == sid else row for row in queue]
        return previous != local, True, None
    if kind == 'sendQueuedNow':
        if body.get('modelExecution') or body.get('highspeedMeta'):
            raise ModelError(409, 'queue_model_execution', '请使用当前 DeekSuck 或本机模型配置')
        if body.get('modelSelection') and body['modelSelection'] != item.get('modelSelection'):
            raise ModelError(409, 'queue_selection_changed', '模型已变化，请重新确认排队消息')
        if sid in owner._dispatching or any(workflow.sid==sid for workflow in owner.workflows.values()):
            raise ModelError(409,'session_busy','请先结束当前工作流或等待正在派发的消息')
        active = next((row for row in owner.rows.values() if row['sessionId']==sid and not row['done']),None)
        _check_stop_owner(owner,active,token)
        queue.remove(item)
        queue.insert(0, item)
        owner.paused.pop(sid, None)
        return True, True, active['turn']['id'] if active else None
    raise ModelError(400, 'invalid_queue_action', '未知队列操作')


def execute(owner, sid, kind, body, token, *, client_id, command_id, expected_revision, remote_client):
    if (kind not in QUEUE_COMMANDS or not isinstance(sid, str) or not sid or len(sid)>100
            or not isinstance(body, dict) or not isinstance(client_id, str) or not 1 <= len(client_id) <= 256
            or command_id is not None and (not isinstance(command_id, str) or not 1 <= len(command_id) <= 256)
            or expected_revision is not None and (type(expected_revision) is not int or expected_revision < 0)):
        raise ModelError(400, 'invalid_queue_command', '排队操作参数无效')
    with owner.lock:
        if owner.closed:
            raise ModelError(409, 'queue_closed', '当前会话的队列已经关闭')
        if sid in owner._editing:
            raise ModelError(409,'session_busy','请等待当前发送操作完成')
        settings = owner._queue_sessions.get(sid, {}).copy()
        if command_id:
            digest = hashlib.sha256(json.dumps([kind, body, client_id, owner._principal(token)],
                sort_keys=True, separators=(',', ':')).encode()).hexdigest()
            prior = settings.get('receipts', {}).get(command_id)
            if prior:
                if prior != digest:
                    raise ModelError(409, 'queue_command_conflict', '排队命令标识已被另一操作使用')
                return {**owner.queue_state(sid), 'status':'duplicate', 'commandId':command_id}
        if expected_revision is not None and expected_revision != owner.queue_revision(sid):
            raise ModelError(409, 'stale_queue_revision', '排队消息已更新，请刷新后重试')
        previous = (owner.queue, owner.paused, owner._queue_sessions, owner._queue_tokens)
        owner.queue, owner.paused, owner._queue_tokens = owner.queue.copy(), owner.paused.copy(), owner._queue_tokens.copy()
        try:
            changed, drain, stop_id = _mutate(owner, sid, kind, body, token, client_id, remote_client, settings)
            if command_id:
                settings['receipts'] = {**settings.get('receipts', {}), command_id:digest}
            if changed or command_id:
                owner._queue_sessions = {**owner._queue_sessions, sid:settings}
                owner._renumber(sid if changed else None)
        except Exception:
            owner.queue, owner.paused, owner._queue_sessions, owner._queue_tokens = previous
            raise
    # Never hold the queue lock across a kernel stop or new turn submission.
    if stop_id:
        try:
            owner.cancel(stop_id)
        except ModelError as error:
            if error.code != 'request_not_active':
                raise
        with owner.lock:
            if owner.paused.get(sid) == 'stopped':
                owner.paused.pop(sid, None)
    if drain:
        owner._drain(sid)
    result = owner.queue_state(sid)
    if command_id:
        result.update(status='accepted' if changed else 'noop', commandId=command_id)
    return result
