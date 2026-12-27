"""Adapt native Codex, Claude Code and OpenCode goals to the existing Gloom session API."""
from __future__ import annotations

import hashlib
import threading
from uuid import uuid4

from native_admission import admit
from omlx import ModelError


def target(goal,executor):
    if not goal:return None
    # Codex owns one goal per thread. Labels and invocation ids never become
    # thread ids and a stale goal cannot be applied to a new objective.
    key='\0'.join((str(goal.get('threadId','')),str(goal.get('id',goal.get('createdAt',''))),goal['objective']))
    return {'targetId':executor+'-'+hashlib.sha256(key.encode()).hexdigest()[:28],
            'objective':goal['objective'],'status':goal['status'],
            **{k:goal[k] for k in ('timeUsedSeconds','tokensUsed','tokenBudget','createdAt','updatedAt','iterations','rounds','maxRounds','reason') if k in goal}}


def call(service,params,bridge,executor):
    sid=service._sid(params)
    action=params.get('action')
    if executor not in ('claude','codex','opencode'):raise ModelError(400,'invalid_executor','内核无效')
    if executor=='claude' and action in ('pause','resume'):
        raise ModelError(409,'invalid_goal_action','Claude Code 不支持暂停或继续目标')
    if action not in ('set','replace','pause','resume','show','clear'):
        raise ModelError(400,'invalid_goal_action','目标操作无效')
    objective=params.get('objective')
    if action in ('set','replace') and (not isinstance(objective,str) or not objective.strip()):
        raise ModelError(400,'invalid_objective','请填写目标')
    identifier=params.get('inputId') or uuid4().hex
    if not isinstance(identifier,str) or not identifier.strip() or len(identifier)>256:
        raise ModelError(400,'invalid_input_id','目标输入标识无效')
    budget=params.get('tokenBudget')
    if budget is not None and (type(budget) is not int or not 1<=budget<=2**53-1):
        raise ModelError(400,'invalid_goal_budget','目标预算无效')
    with service.lock:
        lock=service.configuration_locks.setdefault(sid,threading.RLock())
    with lock:
        descriptor=service.sessions.get(sid,{})
        if action!='set' and descriptor.get('executor')!=executor:
            raise ModelError(404,'goal_missing','当前会话没有此内核的目标')
        fields={'sessionId':sid,'selection':service._selection(params,sid)}
        start=action in ('set','resume','replace')
        if start:
            preferences=service.server.preferences.call({},service.server.history)['values']
            mode=service.server.modes.change({'op':'get','sessionId':sid},preferences)
            if mode['plan']['active']:raise ModelError(409,'plan_goal_conflict','请先退出计划模式')
            if preferences.get('plugin.ui-goal') is False:raise ModelError(403,'plugin_disabled','目标插件已停用')
            actor=service._initialize(fields,sid,bridge,executor)
        else:
            actor=service._authorized_actor(fields,bridge,executor)

        last_goal=None
        def read():
            nonlocal last_goal
            state=actor.request('natsum/goal/show',{})
            last_goal=target(state.get('lastGoal'),executor)
            return target(state.get('goal'),executor)

        def result(current,started=False):
            snapshot=service.projection.session_snapshot(sid)
            snapshot['projection'].pop('target',None)
            if current:snapshot['projection']['target']=current
            elif last_goal:snapshot['projection']['lastTarget']=last_goal
            return {'response':current['objective'] if current else '', 'snapshot':snapshot,'startedTurn':started}

        current=read()
        if action=='show':return result(current)
        if params.get('expectedTargetId') not in (None,(current or {}).get('targetId')):
            raise ModelError(409,'stale_goal','目标已变更，请重新确认')
        if not current and action!='set':raise ModelError(409,'goal_missing','当前会话没有可修改的目标')
        if current and action=='set':raise ModelError(409,'goal_exists','已有目标，请用 /goal edit 修改或 /goal clear 清除')
        if action in ('clear','pause') and executor!='claude':
            actor.request('natsum/goal/'+action,{})
            service._changed(sid,'state')
            return result(read())
        command={'action':action}
        if action in ('set','replace'):command['objective']=objective.strip()
        if executor!='codex' and command.get('objective','').lower() in ('clear','pause','resume'):
            raise ModelError(400,'invalid_objective','请使用完整的目标描述')
        if budget is not None:command['tokenBudget']=budget
        with admit(service.server,sid,cwd=service.sessions[sid].get('cwd') or service.server.workspace.root):
            content=(command.get('objective') or current['objective']) if executor=='codex' else '/goal '+command.get('objective',action)
            receipt=service._send_owned('sendPrompt',{**fields,'queryId':identifier,
                'content':content},sid,bridge,executor,codex_goal=command if executor=='codex' else None,
                goal_followup=action!='set')
        runs=service.server.runs
        with runs.lock:
            row=runs.rows[identifier]
            # The kernel owns the first turn. Wait for its ack, not its model
            # response. A late response must never cause a duplicate prompt.
            def goal_update(frame):
                params=frame.get('params') or {}
                update=frame.get('update') or (params.get('update') if isinstance(params,dict) else None)
                return isinstance(update,dict) and (update.get('_meta') or {}).get('opencode/goal')
            def acknowledged():
                return row['done'] or action!='clear' and any(f.get('method')=='thread/goal/updated' or
                    isinstance(f.get('event'),dict) and f['event'].get('type')=='command_lifecycle' and f['event'].get('state')=='started' or
                    goal_update(f) or
                    executor!='codex' and f.get('kind') in ('usage','text','tool') for f in row['frames'])
            runs.lock.wait_for(acknowledged,timeout=5)
            if row['done'] and row['turn']['state']=='failed':
                raise ModelError(409,'native_goal_rejected',row['turn'].get('error') or '内核未接受目标')
        return result(read(),receipt['status']=='accepted')

