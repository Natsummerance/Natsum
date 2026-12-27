"""Session-scoped operations on turns admitted by the Natsum run owner."""
from __future__ import annotations

from contextlib import contextmanager,nullcontext
import copy
import time
from uuid import uuid4

from native_admission import admit
from native_actors import authority
from native_rewind import plan,apply
from omlx import ModelError
from runs import queue_input_text,role_messages


def stop_subagent(service,sid,body,bridge):
    control={k:body[k] for k in ('taskId','executionId')}
    _,_,turns,_=service.projection._facts(sid)
    for turn in reversed(turns):
        state=service.projection._subagents_projection_state([turn])
        if not any(s.get('stopControl')==control for s in state.get('running',[])):continue
        executor=turn.get('executor')
        if executor not in ('claude','dsh','codex','loop','opencode','zcode'):break
        fields={'sessionId':sid,'selection':selection(turn)}
        request_id,active,_,_=service._prepare(fields,sid,bridge,executor)
        try:
            # Do not initialize a new actor or interrupt the parent if the
            # observed child already finished or belongs to another account.
            actors=[actor for actor in service._actors(sid,executor) if actor.authority==authority(bridge,active)]
            if len(actors)!=1:break
            result=actors[0].request('natsum/subagent/stop',control)
            if isinstance(result,dict) and result.get('accepted') is True:return
        finally:bridge.finish(request_id,active)
        break
    raise ModelError(409,'stale_subagent','子任务已经结束或状态已更新')


def selection(turn):
    item={'providerId':turn.get('provider') or 'oMLX','modelId':turn['model']}
    if turn.get('effort'):item['options']={'reasoningLevel':turn['effort']}
    return item


@contextmanager
def reservation(runs,sid,identifier):
    with runs.lock:
        if (runs.has_active(sid) or sid in runs._dispatching or sid in runs._editing
                or any(job.sid==sid for job in runs.workflows.values())
                or any(item['sessionId']==sid for item in runs.queue)):
            raise ModelError(409,'session_busy','请先结束当前任务并处理排队的消息')
        if identifier in runs.rows:raise ModelError(409,'duplicate_request','操作已提交，请查看原任务')
        runs._editing[sid]=identifier
    try:yield
    finally:
        with runs.lock:
            runs._editing.pop(sid,None)
            runs.lock.notify_all()


def files(service,runs,sid,turns):
    # An imported transcript or a client-supplied history row can display a
    # diff. Only the journal of native tool observations can authorize writes.
    observed=[]
    with runs.lock:
        for turn in turns:
            row=runs.rows.get(turn['id'])
            if not row or row['sessionId']!=sid or row['turn'].get('filesReverted'):continue
            if not row['done'] or row.get('background_active'):
                raise ModelError(409,'session_busy','文件仍在修改中')
            if any(t.get('observedEdits') for t in row['turn'].get('tools',[])):
                observed.append(copy.deepcopy(row['turn']))
    preview,changes=plan(service.server.workspace.root,observed)
    return preview,changes,observed


def mark_reverted(runs,sid,observed):
    with runs.lock:
        rows=[runs.rows[t['id']] for t in observed]
        updates=[{'jobId':row['jobId'],'turn':{**row['turn'],'filesReverted':True}} for row in rows]
        frame={'kind':'files_reverted'}
        sequences=runs._call('rewind',workspace=runs.workspace,sessionId=sid,updates=updates,frame=frame)
        for row,seq in zip(rows,sequences):
            row['turn']['filesReverted']=True
            row['sequence']=seq
            row['frames'].append({**frame,'sequence':seq,'seq':seq})
        runs.history_revision+=1
        runs.lock.notify_all()


def replacement(service,turn,body,sid,kind):
    text=turn['text'] if kind=='retryTurn' else body['newText']
    files=turn.get('textAttachments') or []
    if 'attachments' in body:
        prior={item['ref']:item for item in files}
        refs=body['attachments']
        missing=[ref for ref in refs if ref['ref'] not in prior]
        if missing:
            prior.update({item['ref']:item for item in service.attachments.resolve(sid,missing)})
        files=[prior[ref['ref']] for ref in refs]
    quotes=body.get('conversationQuotes',turn.get('conversationQuotes',[]))
    if not text.strip() and not files and not quotes:
        raise ModelError(400,'empty_prompt','请填写新的内容')
    client={'text':text or ('请阅读附件。' if files else '请查看所引用的内容。'),'started':int(time.time()*1000)}
    if quotes:client['conversationQuotes']=copy.deepcopy(quotes)
    # Carry the reference only. begin_chat resolves it against this session's
    # live import ledger again and refuses a discarded or foreign context.
    if turn.get('sharedContextRefs'):client['sharedContextRefs']=copy.deepcopy(turn['sharedContextRefs'])
    if files:client['textAttachments']=files
    if turn.get('selectedFile'):client['selectedFile']=turn['selectedFile']
    return client


def execute(service,envelope,bridge,executor,account=None,*,remote=False):
    from service import _runs_of,begin_chat,LOCAL_COOKIE
    from queue_commands import protect_compact_text,worktree_config
    sid=envelope['sessionId'];body=envelope['payload'];kind=envelope['type'];identifier=envelope['commandId']
    server=service.server
    runs=_runs_of(server)
    if kind=='stopSubagent':
        stop_subagent(service,sid,body,bridge)
        return None
    config=worktree_config(server,sid)
    with reservation(runs,sid,identifier),admit(server,sid,**config):
        loaded=server.history.call({'op':'load','sessionId':sid})
        turns=loaded.get('turns',[])
        target=body['target']
        position=next((i for i,t in enumerate(turns) if t['id']==target['entityId']),None)
        if position is None:raise ModelError(409,'stale_turn','原消息已经更新，请重新打开会话')
        turn=turns[position]
        if kind!='applyFileRewind' and (position!=len(turns)-1 or turn.get('workflowStep')
                                       or turn.get('compaction') or turn.get('origin')=='backgroundResult'):
            raise ModelError(409,'stale_turn','仅能编辑或重试最近的普通对话')
        if envelope.get('baseLogEpoch')=='natsum-host' and envelope.get('baseRevision',runs.history_revision)>runs.history_revision:
            raise ModelError(409,'stale_revision','服务已重新启动，请重新读取会话')
        preferences=server.preferences.call({},server.history)['values']
        state=server.modes.change({'sessionId':sid,'op':'get'},preferences)
        rewind=kind=='applyFileRewind' or body.get('workspaceMode')=='rewind'
        preview=changes=observed=None
        if rewind:
            preview,changes,observed=files(service,runs,sid,turns[position:])
            if preview['unsafeFiles'] or not preview['canApply'] and kind=='applyFileRewind':
                if kind=='applyFileRewind':
                    return dict(type=kind,applied=False,preview=preview,response='文件已变化或无可用检查点，未执行恢复')
                return dict(type=kind,disposition='blocked',sessionId=sid,preview=preview,reasonCode='file_rewind_conflict')
            if changes and (state['permissions']['currentValue'] not in ('workspace-write','danger-full-access') or state['plan']['active']):
                raise ModelError(403,'write_denied','恢复文件需要工作区写入权限并退出计划模式')
        if kind=='applyFileRewind':
            with apply(server.workspace.root,changes):mark_reverted(runs,sid,observed)
            return dict(type=kind,applied=True,preview=preview,response=f'已恢复 {len(changes)} 个文件')
        chosen=body.get('modelSelection') or selection(turn)
        client=replacement(service,turn,body,sid,kind)
        messages=role_messages(turns[:position])
        # Keep the original content for the chosen kernel without sending
        # quoted history or attachments to a separate model routing request.
        if client.get('textAttachments') or client.get('conversationQuotes'):
            config['routingText']=client['text']
        messages.append(dict(role='user',content=queue_input_text(client)))
        # Native imports and managed forks belong to their original producer.
        # Otherwise reroute the new text, never transfer the prior session handle.
        descriptor=service.sessions.get(sid,{})
        if not executor or descriptor.get('nativeImported') or descriptor.get('nativeWorktree'):
            executor=turn.get('executor') or descriptor.get('executor') or 'auto'
        params=dict(requestId=identifier,sessionId=sid,modeRevision=state['revision'],task='chat',
                    provider=chosen['providerId'],model=chosen['modelId'],executor=executor,
                    messages=messages,clientTurn=client)
        effort=(chosen.get('options') or {}).get('reasoningLevel')
        if effort:params['effort']=effort
        if client.get('selectedFile'):params['selectedFile']=client['selectedFile']
        protect_compact_text(params,{**client,'source':turn.get('source')})
        with apply(server.workspace.root,changes) if changes else nullcontext():
            cookie=(account or {}).get('cookie','')
            token=cookie[len(LOCAL_COOKIE)+1:] if cookie.startswith(LOCAL_COOKIE+'=') else None
            begin_chat(server,params,bridge,account_token=token,
                       remote_client=remote,replaces_turn=turn['id'],queue_config=config)
        if kind=='editUserQuery':return dict(type=kind,disposition='rewind',sessionId=sid,**({'preview':preview} if preview else {}))
        return {'type':'inputAccepted','delivery':'startNow','inputId':identifier}

