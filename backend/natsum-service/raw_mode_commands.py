"""Plain slash input at the HTTP, Pocket and legacy Gloom boundaries.

The composer already submits typed operations. Leave those, workflow prompts,
quoted examples and attachments alone. Never infer a command from history.
"""
from __future__ import annotations

import re
from uuid import uuid4

from omlx import ModelError


_PREFIX = re.compile(r'^\s*/(?:plan|goal|target)(?=\s|$)',re.I)


def parse(text, *contexts):
    if (not isinstance(text, str) or not _PREFIX.match(text) or '\n' in text or '\r' in text or
            any(c.get('task') == 'workflow' or c.get('kind') in ('compact','sendGoalCommand')
                or any(c.get(k) for k in ('source','workflowStep','selectedFile','textAttachments',
                    'attachments','context_refs','sharedContextRefs','conversationQuotes','genUiContext',
                    'automationId','offPeakTaskId','backgroundDispatch','toolDisallowlist','toolDenylist'))
                for c in contexts)):
        return None
    match = re.fullmatch(r'/(plan|goal|target)(?:[ \t]+(.+))?', text.strip(), re.I)
    if not match:
        return None
    arg = (match[2] or '').strip()
    if match[1].lower() == 'plan':
        if arg.lower() in ('', 'on', 'off'):
            return 'plan', arg.lower(), None
        return ('plan','on',arg) if text.startswith('/') else None
    action, *rest = arg.split(None, 1) if arg else ['show']
    action = action.lower()
    if action in ('pause','resume','show','clear'):
        return 'goal', action, None
    if action in ('replace','edit') and rest:
        return 'goal', 'replace', rest[0]
    return ('goal','show',None) if action == 'replace' else ('goal','set',arg)


def _enabled(prefs, kind):
    if prefs.get('plugin.ui-' + kind) is False:
        raise ModelError(403,'plugin_disabled','此插件已停用')


def protect_literal(params, turn):
    """Keep CLI command parsers away from remaining literal or imported text."""
    messages = params.get('messages')
    if not isinstance(messages,list) or not messages or not isinstance(messages[-1],dict):
        return turn
    last = messages[-1]
    text = last.get('content')
    if last.get('role')=='user' and isinstance(text,str) and _PREFIX.match(text):
        params['messages'] = [*messages[:-1],{**last,'content':'用户原文\n'+text}]
        return {'text':text, **(turn or {})}
    return turn


def typed_envelope(server, request):
    """Keep automatic V4 submissions out of the previous kernel's slash menu."""
    args = request.get('args')
    if not isinstance(args,list) or len(args)!=1 or not isinstance(args[0],dict):
        return request
    source = args[0]
    envelope = source.get('envelope')
    if (not isinstance(envelope,dict) or envelope.get('type')!='sendText'
            or not isinstance(envelope.get('payload'),dict)):
        return request
    body = envelope['payload']
    cmd = parse(body.get('text'),body)
    if not cmd:
        return request
    kind, action, prompt = cmd
    _enabled(server.preferences.call({},server.history)['values'],kind)
    if not prompt or action=='replace':
        raise ModelError(409,'mode_control_requires_foreground','请直接使用会话模式或目标操作')
    # Keep the original envelope, command id, workspace and model selection.
    # The original Gloom schema and the host still validate the typed payload.
    if kind=='goal':
        if any(body.get(k) for k in ('modelExecution','highspeedMeta','botGroupSource','botDeliveryTarget')):
            raise ModelError(409,'external_delivery_unavailable','目标仅支持本机或 DeekSuck 模型')
        envelope = {**envelope,'type':'sendGoalCommand','payload':{**body,'text':prompt}}
    else:
        envelope = {**envelope,'payload':{**body,'text':prompt,'planEnabled':True}}
    return {**request,'args':[{**source,'localRow':True,'envelope':envelope}]}


def queued_command(owner, sid, item, intent):
    """Recognize commands before Runs binds the grant, model and plan activation."""
    command = parse(item['text'], item, intent or {})
    if not command:
        return item, intent
    kind, action, prompt = command
    server = owner.server
    prefs = server.preferences.call({}, server.history)['values']
    _enabled(prefs,kind)
    if not prompt or action == 'replace':
        raise ModelError(409,'mode_control_requires_foreground','请直接使用会话模式或目标操作，不可延迟执行此命令')
    if kind == 'plan':
        return {**item, 'text':prompt, 'planEnabled':True}, intent
    from queue_commands import _goal_check
    _goal_check(server, sid, item)
    from service import _native_services_of
    _native_services_of(server)
    selected = (intent or {}).get('modelSelection') or _selection(item, server.omlx)
    return {**item, 'text':'/goal '+prompt, 'kind':'sendGoalCommand', 'requestedDelivery':'queue',
            'provider':selected['providerId'], 'modelSelection':selected,
            'executor':item.get('executor') or 'auto'}, intent


def _selection(params, bridge):
    model = params.get('model')
    provider = params.get('provider')
    if not provider:
        matches = [row['provider'] for row in bridge.models() if row.get('id') == model]
        if len(matches) != 1:
            raise ModelError(409,'model_selection_required','请明确选择目标使用的模型及供应商')
        provider = matches[0]
    options = {'reasoningLevel':params['effort']} if params.get('effort') else {}
    if 'maxOutputTokens' in params:
        options['maxOutputTokens'] = params['maxOutputTokens']
    return dict(modelId=model, providerId=provider, options=options)


def _goal_action(services, sid, executor, action, objective, state, selected, rid, bridge, account, remote):
    """Use the goal's owner, including when a different engine handled the last chat."""
    record = services.sessions.get(sid,{})
    if executor in ('auto','model'):
        executor = record.get('nativeGoalExecutor')
    if state['plan']['active'] and action in ('replace','resume'):
        raise ModelError(409,'plan_goal_conflict','请先退出计划模式')
    if executor not in ('dsh','zcode','claude','codex','opencode'):
        goal = state.get('goal')
        if action != 'show':
            if not goal:
                raise ModelError(409,'goal_missing','当前会话没有目标')
            prefs = services.server.preferences.call({},services.server.history)['values']
            change = dict(sessionId=sid,op='edit' if action=='replace' else action,
                          ref={k:goal[k] for k in ('id','revision')})
            if objective:
                change['objective'] = objective
            goal = services.server.modes.change(change,prefs)['goal']
        return goal and goal['objective']
    def call(service,operation,**fields):
        return services.call(dict(service=service,method=operation,executor=executor,
            args=[dict(sessionId=sid,selection=selected,**fields)],
            trustedClientMode='web-remote-replayable' if remote else 'desktop-continuous'),
            bridge=bridge,account=account)
    if executor != 'dsh':
        return call('agent','goalSession',action=action,inputId=rid,
                    **({'objective':objective} if objective else {})).get('response')
    agent = call('nativeRemote','describe')['nativeSessionId']
    def invoke(method, **args):
        result = call('nativeRemote','invoke',namespace='goals',method=method,args=dict(agentId=agent,**args))
        if not result.get('ok'):
            raise ModelError(409,'goal_command_failed',(result.get('error') or {}).get('message') or '目标操作未完成')
        return result.get('value')
    goal = invoke('get')
    if action == 'show':
        return goal and goal['objective']
    if not goal:
        raise ModelError(409,'goal_missing','当前会话没有目标')
    invoke('edit' if action=='replace' else action,ref={k:goal[k] for k in ('id','revision')},
           **({'request':{'objective':objective}} if objective else {}))


def _receipt(owner, sid, rid):
    # DSH/ZCode can issue their own execution id. Follow the actual admitted
    # run, never replay the prompt or subscribe to an unrelated earlier turn.
    with owner.lock:
        for key, row in owner.rows.items():
            turn = row['turn']
            if row['sessionId']==sid and (key==rid or turn.get('sourceCommandId')==rid):
                facts = {k:turn[k] for k in ('permission','planActive','modeRevision','nativeMode') if k in turn}
                return dict(owned=True,requestId=key,task='goal',executor=turn['executor'],mode=facts)


def chat_command(handler, params, bridge, token, remote, *, native=None, account=None):
    """Normalize direct /chat and legacy sendPrompt. Never run a switch through a model."""
    server = handler.server
    turn = params.get('clientTurn') or {}
    messages = params.get('messages')
    if not (isinstance(turn,dict) and isinstance(messages,list) and messages and isinstance(messages[-1],dict)
            and messages[-1].get('role')=='user'):
        return
    text = messages[-1].get('content')
    command = parse(text, params, turn)
    if not command:
        return
    if turn.get('text',text) != text or 'scheduledTask' in params:
        raise ModelError(409,'mode_command_context','请使用会话中的模式或目标操作')
    if (set(params)-{'sessionId','requestId','modeRevision','messages','clientTurn','executor','model',
            'provider','effort','maxOutputTokens','task','heldQueueDisposition','expectedHeldQueueItemIds',
            'expectedForegroundExecutionId','requestedDelivery'} or params.get('task','chat')!='chat'
            or set(turn)-{'text','started','textAttachments','workflowStep','selectedFile','sharedContextRefs','conversationQuotes'}
            or any(not isinstance(m,dict) or set(m)!={'role','content'} or
                   m['role'] not in ('user','assistant','system') or not isinstance(m['content'],str) for m in messages)):
        raise ModelError(400,'invalid_request','会话命令参数无效')
    kind, action, prompt = command
    sid = server.modes.check_id(params.get('sessionId'))
    rid = params.get('requestId')
    if not isinstance(rid,str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}',rid):
        raise ModelError(400,'invalid_request','消息缺少请求标识')
    executor = params.get('executor','auto')
    from routing import KERNELS
    if executor not in (*KERNELS,'natsum','auto','model'):
        raise ModelError(400,'invalid_executor','执行内核无效')
    if native is not None:
        from modes import MODE_PERMISSIONS
        if (('planEnabled' in native and type(native['planEnabled']) is not bool)
                or ('mode' in native and (not isinstance(native['mode'],str) or native['mode'] not in MODE_PERMISSIONS))):
            raise ModelError(400,'invalid_mode','会话模式无效')
    prefs = server.preferences.call({},server.history)['values']
    _enabled(prefs,kind)
    state = server.modes.change(dict(op='get',sessionId=sid),prefs)
    revision = params.get('modeRevision',state['revision'] if native is not None else None)
    if type(revision) is not int or revision != state['revision']:
        raise ModelError(409,'stale_mode','会话模式已更新，请重新确认')
    owner = getattr(server,'runs',None)
    if owner and owner.has_active(sid) and action not in ('show','pause','set'):
        raise ModelError(409,'session_busy','请先等待当前任务完成')
    reply = None
    if kind == 'plan':
        from modes import require_native_plan
        require_native_plan(executor,state['preset'])
        enabled = action=='on' if action else not state['plan']['active']
        ceiling = None
        if native and not enabled and state['plan']['active']:
            if native.get('planEnabled') or native.get('mode')=='plan':
                raise ModelError(409,'stale_mode','计划状态与本次命令冲突')
            ceiling = MODE_PERMISSIONS.get(native.get('mode'))
        if owner and prompt:
            with owner.lock:
                owner._check_queue_request(rid)
        state = server.modes.change(dict(op='plan',sessionId=sid,active=enabled,
            expectedRevision=revision,executor=executor),prefs,exit_permission=ceiling)
        if prompt:
            params['modeRevision'] = state['revision']
            params['messages'] = [*messages[:-1],dict(role='user',content=prompt)]
            params['clientTurn'] = {**turn,'text':prompt}
            return
    else:
        services = handler._native_services()
        selected = services._selection(native,sid) if native is not None else _selection(params,bridge)
        if action == 'set':
            owner = handler._runs()
            item = dict(requestId=rid,text=text,executor=executor,expectedModeRevision=revision,
                        provider=selected['providerId'],model=selected['modelId'])
            if (effort:=selected.get('options',{}).get('reasoningLevel')):
                item['effort'] = effort
            for key in ('heldQueueDisposition','expectedHeldQueueItemIds','expectedForegroundExecutionId','requestedDelivery'):
                if key in params:
                    item[key] = params[key]
            if native is not None:
                item.update({k:native[k] for k in ('mode','planEnabled') if k in native})
            result = owner.enqueue(sid,item,account_token=token,remote_client=remote,
                                   intent=dict(clientId='natsum-ui',modelSelection=selected))
            if result.get('delivery') == 'startNow':
                receipt = _receipt(owner,sid,rid)
                if receipt:
                    return receipt
            reply = '目标已接收'
        else:
            if native and action in ('replace','resume'):
                from modes import limit_permission
                effective = state['permissions']['effectiveValue']
                if native.get('planEnabled') or native.get('mode')=='plan' or limit_permission(effective,native.get('mode'))!=effective:
                    raise ModelError(409,'stale_mode','请先在权限菜单中确认目标权限')
            if account is None and token and server.deeksuck is not None:
                from deeksuck_auth import LOCAL_COOKIE
                row = server.deeksuck._get(token)
                if row:
                    account = dict(cookie=LOCAL_COOKIE+'='+token,userId=row['user']['id'],origin=row['origin'])
            reply = _goal_action(services,sid,executor,action,prompt,state,selected,rid,bridge,account,remote)
            if owner and action in ('resume','replace'):
                receipt = _receipt(owner,sid,rid)
                if receipt:
                    return receipt
            if action=='show' and not reply:
                reply = '当前会话未设置目标'
        state = server.modes.change(dict(op='get',sessionId=sid),prefs)
    facts = dict(permission=state['permissions']['effectiveValue'],planActive=state['plan']['active'],
                 modeRevision=state['revision'])
    return dict(control=True,task=kind,mode=facts,reply=reply)


def native_prompt(handler, request, bridge, account, remote):
    args = request.get('args')
    if not isinstance(args,list) or len(args)!=1 or not isinstance(args[0],dict):
        return
    source = args[0]
    if not parse(source.get('content'),source):
        return
    services = handler._native_services()
    services._validate_target(source)
    sid = services._sid(source)
    rid = source.get('queryId') or source.get('inputId') or uuid4().hex
    executor = request.get('executor') or source.get('executor') or 'auto'
    from deeksuck_auth import get_cookie, LOCAL_COOKIE
    token = get_cookie((account or {}).get('cookie'),LOCAL_COOKIE)
    params = dict(sessionId=sid,requestId=rid,executor=executor,messages=[dict(role='user',content=source['content'])],
                  **{k:source[k] for k in ('modeRevision','heldQueueDisposition','expectedHeldQueueItemIds') if k in source})
    result = chat_command(handler,params,bridge,token,remote,native=source,account=account)
    if result is None:
        # Plan entry was committed by the host. Carry the plan constraint
        # through admission even when another client changes the next turn.
        selected = services._selection(source,sid)
        item = dict(requestId=rid,text=params['messages'][-1]['content'],planEnabled=True,
                    expectedModeRevision=params['modeRevision'],provider=selected['providerId'],
                    model=selected['modelId'],executor=executor)
        handler._runs().enqueue(sid,item,account_token=token,remote_client=remote,
            intent=dict(clientId='natsum-ui',modelSelection=selected))
    if request['service'] == 'agent':
        return dict(sessionId=sid,accepted=True,stateRevision=services.sessions.get(sid,{}).get('revision',0))
    return dict(commandId=rid,status='accepted',revisionAtDecision=services.sequence)
