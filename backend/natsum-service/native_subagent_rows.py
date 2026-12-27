"""Project existing child facts on the parent's journal; no session or actor creation."""
import json

from native_details import number
from native_projection import timestamp
from omlx import ModelError
from runs import position_tool


SPAWN={'claude':{'Task','Agent'},'codex':{'Agent','spawnAgent','spawn_agent'},
       'loop':{'subagent'},'opencode':{'subagent'}}
STATES={'succeeded':'completedSuccess','failed':'failed','denied':'completedInterrupted',
        'cancelled':'completedInterrupted','running':'running'}


def _text(value):
    if isinstance(value,str):return value
    if isinstance(value,list):return '\n'.join(filter(None,(_text(b) for b in value)))
    if not isinstance(value,dict):return ''
    if value.get('type')=='content':return _text(value.get('content'))
    if value.get('type') in ('text','input_text') and isinstance(value.get('text'),str):return value['text']
    return ''


def _frames(projection,parent,executor,turn_ids):
    # Use committed envelopes even at cold startup. history.append, imported
    # turns and a fork which merely copied a parent's card cannot grant access.
    with projection._reader() as db:
        if not projection._table(db,'events'):return
        rows=db.execute("""WITH owned AS MATERIALIZED (
                SELECT j.job_id,json_extract(j.request_json,'$.initialTurn.id') AS tid
                  FROM sessions s JOIN jobs j ON s.session_id=j.session_id
                 WHERE s.workspace=? AND json_extract(j.request_json,'$.guiSessionId')=?
                   AND json_extract(j.request_json,'$.initialTurn.id') IN (SELECT value FROM json_each(?))
            ) SELECT e.rowid AS seq,e.event_json AS event,owned.tid FROM owned
              JOIN events e ON owned.job_id=e.job_id
             WHERE json_extract(e.event_json,'$.data.frame.kind') IN ('tool','native')
             ORDER BY e.rowid""",(projection.workspace,parent,json.dumps(list(turn_ids))))
        for row in rows:
            event=json.loads(row['event'])
            frame=event['data']['frame']
            if frame.get('executor')==executor:
                yield row['tid'],row['seq'],timestamp(event['occurredAt']),frame


class _Child:
    def __init__(self,spawn,child,turn):
        self.child=child
        self.call=spawn['id']
        self.spawn=spawn
        self.tools={}
        self.deltas={}
        self.parent=None
        self.proven=False
        args=spawn.get('input') or {}
        prompt=next((args[k] for k in ('prompt','task','message') if isinstance(args.get(k),str)),'') if isinstance(args,dict) else ''
        self.turn={'id':self.call,'origin':'subagent','state':STATES.get(spawn.get('state'),'running'),
                   'started':spawn.get('started') or turn.get('started'),'text':prompt,
                   'answer':'','reasoning':'','tools':[]}
        if spawn.get('ended'):self.turn['ended']=spawn['ended']

    def tool(self,id,name,state,at,*,args=None,summary=None,output=None):
        if not isinstance(id,str) or not id:return
        item=self.tools.get(id)
        if item is None:
            if not name:return
            item=self.tools[id]=position_tool(self.turn,dict(id=id,name=name,started=at))
            self.turn['tools'].append(item)
        if args is not None:item['input']=args
        if summary:item['summary']=summary
        if output is not None:item['result']=output
        if state!='running':item['ended']=at
        item['state']=state

    def consume(self,executor,frame,at):
        if frame['kind']=='tool':
            if frame.get('childSessionId')!=self.child:return
            if frame.get('id')==self.call and frame.get('name') in SPAWN[executor]:
                self.proven=True
                return True
            elif executor=='codex' and frame.get('id')!=self.call:
                self.tool(frame.get('id'),frame.get('name'),frame.get('state'),frame.get('ended') or frame.get('started') or at,
                          args=frame.get('input'),summary=frame.get('summary'),output=frame.get('result'))
                return True
            return
        if executor=='claude':
            return self.claude(frame.get('event') or {},at)
        method=frame.get('method')
        p=frame.get('params') or {}
        if executor=='codex' and p.get('threadId')==self.child:
            item=p.get('item') or {}
            if method=='item/agentMessage/delta':
                self.deltas.setdefault(p.get('itemId'),[]).append(p.get('delta') or '')
            elif method=='item/completed' and item.get('type')=='agentMessage':
                self.deltas.pop(item.get('id'),None)
                self.turn['answer']+=item.get('text') or ''
            elif method=='item/reasoning/summaryTextDelta':
                self.turn['reasoning']+=p.get('delta') or ''
            else:return
            return True
        if p.get('childSessionId')!=self.child:return
        if (executor=='opencode' and method=='opencode/session/child_update' and p.get('rootSessionId')
                and p['rootSessionId']==p.get('parentSessionId') and p.get('depth')==1):
            self.acp(p.get('update') or {},at)
            return True
        elif (executor=='loop' and method=='session/subagentUpdate' and p.get('toolCallId')==self.call
              and p.get('parentSessionId') and p.get('parentSessionId')!=self.child):
            self.acp(p.get('update') or {},p.get('atMs') or at)
            return True

    def claude(self,event,at):
        if event.get('type')=='system' and event.get('subtype')=='task_started':
            if event.get('tool_use_id')==self.call and event.get('task_id')==self.child:
                self.parent=event.get('session_id')
                if isinstance(event.get('prompt'),str):self.turn['text']=event['prompt']
                return True
            return
        if (event.get('parent_tool_use_id')!=self.call or event.get('agent_id')!=self.child
                or self.parent and self.parent!=event.get('session_id')):return
        # Ignore stream_event replicas. The SDK's assistant / user messages
        # carry the complete content blocks, including the exact tool_use_id.
        role=event.get('type')
        for block in (event.get('message') or {}).get('content') or []:
            if not isinstance(block,dict):continue
            kind=block.get('type')
            if role=='assistant' and kind=='text':self.turn['answer']+=_text(block)
            elif role=='assistant' and kind=='tool_use':
                self.tool(block.get('id'),block.get('name'),'running',at,args=block.get('input'))
            elif role=='user' and kind=='tool_result':
                self.tool(block.get('tool_use_id'),None,'failed' if block.get('is_error') else 'succeeded',
                          at,output=_text(block.get('content')))
        return role in ('assistant','user')

    def acp(self,update,at):
        kind=update.get('sessionUpdate') or update.get('type')
        if kind=='agent_message_chunk' or kind=='message_chunk' and update.get('role')=='agent':
            self.turn['answer']+=_text(update.get('content'))
        elif kind in ('agent_thought_chunk','thought_chunk'):
            self.turn['reasoning']+=_text(update.get('content'))
        elif kind in ('tool_call','tool_call_update'):
            status={'completed':'succeeded','failed':'failed','cancelled':'cancelled'}.get(update.get('status'),'running')
            self.tool(update.get('toolCallId') or update.get('id'),update.get('name') or update.get('kind'),
                      status,at,args=update.get('rawInput',update.get('raw_input')),summary=update.get('title'),
                      output=_text(update.get('content')) or None)

    def finish(self):
        data=self.turn
        for chunks in self.deltas.values():data['answer']+=''.join(chunks)
        # Some SDK versions deliver only the child's final report in the
        # parent's completed tool event. Never turn a launch receipt into text.
        if not data['answer'] and data['state']!='running':
            data['answer']=_text(self.spawn.get('result'))
        if data['state'] in ('completedInterrupted','failed'):
            for item in data['tools']:
                if item['state']=='running':item['state']='cancelled'
        return data


def child_rows(projection,params,executor,epoch):
    child,parent=params.get('sessionId'),params.get('parentSessionId')
    if (not all(isinstance(value,str) and 0<len(value)<=256 for value in (parent,child))
            or parent==child or params.get('remoteSessionId')):
        raise ModelError(400,'invalid_subagent_target','无效的子会话目标')
    limit=number(params,'limit',200,1000,1)
    before=number(params,'beforeRowId',None,2**53-1,1) if 'beforeRowId' in params else None
    missing=ModelError(404,'subagent_not_found','未找到此任务的子会话')
    try:_,_,turns,_=projection._facts(parent,with_frames=False)
    except ModelError as error:
        if error.status!=404:raise
        raise missing from None
    candidates={}
    for turn in turns:
        if turn.get('executor')!=executor:continue
        for tool in turn.get('tools') or []:
            if (isinstance(tool,dict) and tool.get('childSessionId')==child and tool.get('name') in SPAWN[executor]
                    and tool.get('id') and tool['id']!=child):
                candidates.setdefault(turn['id'],[]).append(_Child(tool,child,turn))
    if not candidates:raise missing
    seq=0
    for tid,cursor,at,frame in _frames(projection,parent,executor,candidates):
        for part in candidates[tid]:
            if part.consume(executor,frame,at):seq=cursor
    parts=[part.finish() for group in candidates.values() for part in group if part.proven]
    if not parts:raise missing
    if not any(part['text'] or part['answer'] or part['reasoning'] or part['tools'] for part in parts):
        raise ModelError(409,'subagent_not_ready','子会话启动中')
    rows=projection._conversation_rows(child,parts)
    eligible=[row for row in rows if before is None or row['rowId']<before]
    return {'rows':eligible[-limit:],'hasMore':len(eligible)>limit,'atSeq':seq,'atRevision':seq,
            'atLogEpoch':epoch or '0'}
