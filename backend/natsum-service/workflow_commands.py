"""Gloom V4 workflow commands over Natsum's existing saved-definition runner."""
import copy
import json
import os
import host_fs as fs
import re
import threading
from pathlib import Path

from deeksuck_auth import LOCAL_COOKIE, get_cookie
from history import LocalWorker
from omlx import ModelError
from model_services import models_for, registered_model
from saved_workflows import (SavedRun, cancel_workflow, clock, directory, inspect, journal,
                             recoverable, require, exchange)


FAULT = {'startSavedWorkflow':'savedWorkflowStartRejected', 'resumeWorkflowRun':'workflowRunResumeRejected',
         'amendWorkflowRunSettings':'workflowRunSettingsRejected'}


class Rejected(Exception):
    def __init__(self, code, detail):
        self.code=code
        super().__init__(detail)


def actor_selection(base, value, bridge=None, *, remote=False):
    """A persona's explicit binding wins over a run default, then the session."""
    if not value:return base
    provider,sep,tail=value.partition('/')
    if not sep or not (provider == base['provider'] or
                       registered_model(bridge, provider, tail.split('$', 1)[0], remote=remote)):
        provider,tail=base['provider'],value
    model,sep,level=tail.rpartition('$')
    if not sep:model=tail
    return dict(provider=provider,id=model,**({'effort':level} if sep else {}))


def ready(server):
    with server.workflow_lock:
        if server.workflow is None or server.workflow.process.poll() is not None:
            server.workflow=LocalWorker('工作流',Path(__file__).resolve().parents[1]/'natsum-workflow/runner.mjs')


def launch_params(server,sid,definition,info,args,consent,prior=None):
    reads=any(k!='run' for k in info.get('operations',[])) or any(a.get('kind')=='file' for a in info.get('artifacts',[]))
    commands=bool(info.get('commands'))
    prefs=server.preferences.call({},server.history)['values']
    state=server.modes.change({'op':'get','sessionId':sid},prefs)
    permission='read-only' if state['plan']['active'] else state['permissions']['currentValue']
    if prior is not None:
        rank={'text':0,'read-only':1,'workspace-write':2,'danger-full-access':3}
        if rank.get(permission,0)>rank.get(prior,0):
            raise Rejected('start_failed','请恢复工作流启动时的权限后继续')
    params=dict(definition=definition,digest=info['digest'],arguments=args,permission=permission,
                allowWorkspace=False,allowCommands=False)
    if reads or commands:
        if (not isinstance(consent,dict) or consent.get('digest')!=info['digest'] or consent.get('allowWorkspace') is not True
                or (commands and consent.get('allowCommands') is not True)):
            raise Rejected('start_failed','请在工作流启动面板确认本次工作区授权')
        if prefs.get('plugin.ui-sidebar-files') is False or (commands and prefs.get('plugin.ui-sidebar-terminal') is False):
            raise Rejected('start_failed','请先启用工作流依赖的本地插件')
        params.update(workspaceRoot=str(server.workspace.root),allowWorkspace=True,allowCommands=commands)
    return params


def start(owner,runs,executor,bridge,sid,body,token,remote,consent):
    from executors import capabilities
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',body['name']):
        raise Rejected('invalid_name','工作流名称无效')
    session=owner.sessions.get(sid,{})
    if session.get('nativeDeleted') or not session and not any(row['sessionId']==sid for row in runs.rows.values()):
        raise Rejected('start_failed','请在已有会话中启动工作流')
    kernel=session.get('executor') or executor
    if kernel not in ('auto','model') and not capabilities(kernel).get('workflow'):
        raise Rejected('start_failed','当前内核不支持工作流')
    selected=owner._selection({},sid)
    selection=dict(provider=selected['providerId'],id=selected['modelId'],effort=selected.get('options',{}).get('reasoningLevel'))
    require(registered_model(bridge, selection['provider'], selection['id'], remote=remote), '请选择可用的模型')
    scope=body.get('scope','project')
    saved=owner._original_protocol('getSavedWorkflow',dict(name=body['name'],scope=scope),bridge,'zcode')
    if not saved.get('ok'):raise Rejected('not_found',saved.get('detail') or '找不到此工作流')
    checked=exchange(owner.server,'inspect',saved=dict(meta=saved['meta'],script=saved['script']))
    info=checked['inspection']
    if not info['ok']:
        raise Rejected('compile_failed','\n'.join(d.get('message','') for d in info.get('diagnostics',[])) or '工作流定义无效')
    params=launch_params(owner.server,sid,checked['definition'],info,body.get('args',{}),consent)
    run=SavedRun(runs,token,remote,{**body,'scope':scope,'selection':selection,'executor':kernel},info,session_id=sid)
    result=run.start(run.launch_packet(params))
    return dict(type='startSavedWorkflow',runId=result['runId'],toolCallId=result['toolCallId'])


def state_of(runs,row,token,*,for_cancel=False):
    try:state=json.loads((directory(runs)/(row['runId']+'.state')).read_text())
    except (ValueError,FileNotFoundError):
        if for_cancel:return None
        raise Rejected('script_missing','旧版记录未保存原脚本和引擎断点，不能安全重放')
    if (not isinstance(state,dict) or state.get('version')!=1 or state.get('workspace')!=runs.workspace
            or state.get('runId')!=row['runId'] or state.get('sessionId')!=row['parentSessionId']):
        raise Rejected('not_found','找不到此会话的工作流')
    if state.get('principal') and state['principal']!=runs._principal(token):
        raise ModelError(403,'workflow_owner_mismatch','请使用启动此工作流的账号')
    return state


def validated_model(value,bridge,selection,*,remote=False):
    if value is None:return None
    prefix, separator, tail = value.partition('/')
    if not separator or not registered_model(bridge, prefix, tail.split('$', 1)[0], remote=remote):
        raise Rejected('model_unavailable','请选择已接入的模型')
    requested=actor_selection(selection,value,bridge,remote=remote)
    found=next((m for m in models_for(bridge,requested['provider'],requested['id']) if (m.get('provider') or 'oMLX')==requested['provider']
                and m['id']==requested['id'] and m.get('loaded',True)),None)
    if not found or ('effort' in requested and requested['effort'] not in (found.get('efforts') or [])):
        raise Rejected('model_unavailable','模型或思考档位不可用')
    return value


def restore(run,row,state,amending,limit,model):
    key=row['runId']
    run.restore_key=key
    if not amending:
        run.key=key
        run.launch=None
    else:
        run.launch.update(toolCallId='settings-'+run.key,runId=run.key)
    run.row=copy.deepcopy(row)
    run.row.update(runId=run.key,status='running')
    for prop in ('stopReason','error','supersededBy','maxConcurrency','subagentModel'):run.row.pop(prop,None)
    if amending:run.row.update(toolCallId=run.launch['toolCallId'],resumedFrom=key,createdAt=clock())
    if limit!=1:run.row['maxConcurrency']=limit
    if model:run.row['subagentModel']=model
    try:engine=json.loads((directory(run.runs)/(key+'.engine')).read_text())
    except (OSError,ValueError):raise Rejected('script_missing','原工作流缺少执行断点')
    if engine['run'].get('scriptHash')!=state['digest'] or engine['run'].get('parentSessionId')!=run.sid:
        raise Rejected('script_mismatch','工作流脚本或会话不匹配')
    if engine['run']['status']=='completed':raise Rejected('not_resumable','工作流已完成')
    completed={n['siteId']+'@'+str(n['ordinal']) for n in engine['nodes'] if n['kind']=='ask' and n['status']=='completed'}
    for actor in engine['actors']:
        persona=actor.get('persona') or {}
        run.actors[actor['siteId']+'@'+str(actor['ordinal'])]=[dict(role='system',content=persona['system'])] if persona.get('system') else []
    seen=[]
    for rid in [*state.get('settled',[]),*state.get('pending',{})]:
        entry=run.runs.rows.get(rid)
        if not entry or entry['sessionId']!=run.sid:
            raise Rejected('missing_boundaries','工作流步骤记录不完整')
        turn=entry['turn']
        step=turn['workflowStep']
        if turn['state']!='completedSuccess':
            if turn.get('tools'):raise Rejected('missing_boundaries','中断步骤包含未确认的工具操作，无法安全重放')
            continue
        if rid in state.get('pending',{}) and step['stepId'] not in completed:
            run.resume_results[step['actorId'],step['stepId']]=(rid,turn)
            continue
        run.actors.setdefault(step['actorId'],[]).extend([dict(role='user',content=turn['text']),dict(role='assistant',content=turn['answer'])])
        seen.append(rid)
    run.recovered_turns=seen
    if amending:
        for i,_ in enumerate(row['artifacts']):
            for ext in ('.artifact','.ndjson'):
                path=directory(run.runs)/f'{key}-{i}{ext}'
                if not path.exists():continue
                # Reports can be extended by the successor. They must not share
                # an inode with a predecessor the user may still have open.
                with path.open('rb') as source,os.fdopen(fs.open(path.with_name(f'{run.key}-{i}{ext}'),
                        os.O_CREAT|os.O_WRONLY|os.O_EXCL|fs.O_NOFOLLOW,0o600),'wb') as dest:
                    import shutil
                    shutil.copyfileobj(source,dest)

def control(owner,runs,sid,kind,body,bridge,token,remote):
    key=body['workId']
    row=journal(runs,key,sid)
    if not row:raise Rejected('not_found','未找到该会话的工作流')
    cancelling=kind=='cancelBackgroundWork'
    state=state_of(runs,row,token,for_cancel=cancelling)
    if cancelling:
        return None if cancel_workflow(runs,sid,key) else 'noop'
    amending=kind=='amendWorkflowRunSettings'
    with runs.lock:live=runs.workflows.get(key)
    if row.get('supersededBy'):raise Rejected('not_configurable' if amending else 'superseded','已有后继工作流')
    if row['status']=='completed':raise Rejected('not_configurable' if amending else 'not_resumable','此工作流已完成')
    if row.get('unsafeToResume'):raise Rejected('missing_boundaries' if amending else 'not_resumable','先前操作无法安全重放')
    limit=row.get('maxConcurrency',1)
    model=row.get('subagentModel')
    if amending:
        if 'maxConcurrency' in body:
            limit=body.get('maxConcurrency') or 1
            if limit>min(1024,os.cpu_count() or 1):raise Rejected('start_failed','并发上限超出本机容量')
        if 'subagentModel' in body:model=validated_model(body['subagentModel'],bridge,state['selection'],remote=remote)
        if model==row.get('subagentModel'):
            if limit==row.get('maxConcurrency',1):raise Rejected('unchanged','运行设置未变化')
            if live:
                with live.state_lock:
                    if not live.request('retune',limit=limit)['changed']:raise Rejected('not_configurable','此工作流已结算')
                    if limit==1:live.row.pop('maxConcurrency',None)
                    else:live.row['maxConcurrency']=limit
                    live.save()
                with runs.lock:
                    runs.history_revision+=1
                    runs.lock.notify_all()
                return dict(type=kind,runId=key,toolCallId=row['toolCallId'])
    else:
        if live:raise Rejected('already_running','工作流正在运行')
        if not recoverable(runs,row):raise Rejected('not_resumable','工作流缺少可恢复的执行断点')
    try:info=inspect(owner.server,definition=state['definition'])
    except ModelError as exc:raise Rejected('compile_failed',exc.message) from exc
    if info['digest']!=state['digest']:raise Rejected('script_mismatch','工作流脚本已变更')
    params=launch_params(owner.server,sid,state['definition'],info,state['arguments'],state,state.get('permission'))
    run=SavedRun(runs,token,remote,dict(name=row['name'],scope=row['scope'],args=state['arguments'],
        executor=state['executor'],selection=state['selection']),info,session_id=sid)
    if live:
        if not (directory(runs)/(key+'.engine')).is_file():raise Rejected('missing_boundaries','缺少工作流断点')
        with runs.lock:
            if any(runs.rows[rid]['turn'].get('tools') for rid in live.inflight):
                raise Rejected('missing_boundaries','请等待当前工具操作完成后再切换模型')
        if not cancel_workflow(runs,sid,key):raise Rejected('not_configurable','此工作流已结算')
        if not live.finished.wait(18):raise Rejected('start_failed','等待旧工作流释放超时')
        row=journal(runs,key,sid)
        state=state_of(runs,row,token)
    restore(run,row,state,amending,limit,model)
    run.start(run.launch_packet(params))
    if amending:
        row.update(status='stopped',stopReason='superseded',supersededBy=run.key,updatedAt=clock())
        run.write(key+'.json',row)
        return dict(type=kind,runId=run.key,toolCallId=run.row['toolCallId'],**({'supersededRunId':key} if live else {}))
    return None


def execute(owner,envelope,params,bridge,executor,account,remote):
    from service import _runs_of
    sid=envelope['sessionId']
    kind=envelope['type']
    body=envelope['payload']
    identifier=envelope['commandId']
    if not isinstance(sid,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',sid) or params.get('sessionId',sid)!=sid:
        raise ModelError(409,'session_mismatch','工作流所属会话不匹配')
    runs=_runs_of(owner.server)
    token=get_cookie((account or {}).get('cookie'),LOCAL_COOKIE)
    with owner.lock:lock=owner.configuration_locks.setdefault(sid,threading.RLock())
    with lock:
        existing=owner._command_result(dict(sessionId=sid,commandId=identifier))
        if isinstance(existing,dict):return {**existing,'status':'duplicate'}
        ack=dict(commandId=identifier,status='accepted',revisionAtDecision=owner.sequence)
        try:
            ready(owner.server)
            if kind=='startSavedWorkflow':
                result=start(owner,runs,executor,bridge,sid,body,token,remote,params.get('workflowConsent'))
            else:result=control(owner,runs,sid,kind,body,bridge,token,remote)
            if result=='noop':ack['status']='noop'
            elif result:ack['result']=result
        except (Rejected,ModelError) as exc:
            if kind not in FAULT or isinstance(exc,ModelError) and exc.status in (401,403):
                if isinstance(exc,Rejected):raise ModelError(404,'workflow_not_found',str(exc)) from exc
                raise
            reason=exc.code if isinstance(exc,Rejected) else {'INVALID_ARGS':'invalid_args','session_busy':'session_busy'}.get(exc.code,'start_failed')
            ack.update(status='rejected',reasonCode='fault.command.'+FAULT[kind]+'.'+reason,message=str(exc)[:1000])
        with owner.lock:
            session=owner.sessions.setdefault(sid,dict(executor=executor,workspacePath=owner.server.workspace.root))
            session.setdefault('commandReceipts',{})[identifier]=ack
            owner._write_descriptor(sid)
        if ack['status']=='accepted':owner._changed(sid,'state')
        return ack
