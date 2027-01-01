"""Own native runs independently of browser subscriptions, using NatsumStore."""
import copy
from host_platform import lock_exclusive
import hashlib
import json
import logging
import os
import host_fs as fs
import re
from pathlib import Path
import threading
import time
from uuid import uuid4
from history import LocalWorker
from omlx import ModelError
from native_usage import project_usage, model_observation
from native_interactions import still_pending
from native_details import observe_edit
from modes import MODE_PERMISSIONS
from kernel_modes import turn_mode

TERMINAL={'completedSuccess','completedInterrupted','failed'}
# 队列项的对外可见字段（对齐 @gloom/shared 的 queueItemSchema，原生 ConversationQueuePanel 直接消费）。
QUEUE_WIRE_KEYS=('queueItemId','sourceCommandId','clientId','kind','text','attachments','delivery',
                 'order','steer','dispatch','admittedAt','editLock','modelSelection','mode','planEnabled',
                 'conversationQuotes','inputOrigin','sharedContextRefs','source')

# 原生 queueItem.attachments 是 AttachmentRef（@gloom/shared attachmentRefSchema）：
# 只承载引用与展示元信息，内容本体（text/dataBase64）留在内部派发字段。
ATTACHMENT_REF_KEYS=('ref','fileName','mime','bytes','sourceKind','messageCount','previewRef')

def queue_attachment_refs(attachments):
    return [{key:copy.deepcopy(entry[key]) for key in ATTACHMENT_REF_KEYS if key in entry}
            for entry in attachments if isinstance(entry,dict)]


def queue_input_text(turn):
    """把一轮用户输入序列化为模型消息正文；与前端 inputWithAttachments 同口径。
    二进制附件只携带描述符（名称/媒体类型/字节数），真实字节留在 clientTurn 投影里。"""
    text=turn.get('text') or ''
    quotes=turn.get('conversationQuotes') or []
    if quotes:
        # Match Gloom's buildPromptWithConversationSelections. Delivery does
        # not expose the sender/session ids kept with the editable intent.
        selected=[{key:q[key] for key in ('path','text','agent','comment') if key in q and (key=='text' or q[key].strip())} for q in quotes]
        block="# userselect:\n```userselect\n"+json.dumps(selected,ensure_ascii=False,separators=(',',':'))+"\n```"
        text=text+"\n\n"+block if text else block
    files=turn.get('textAttachments') or []
    if not files:return text
    data=[{key:value for key,value in (('name',file.get('fileName')),('mediaType',file.get('mediaType') or file.get('mime')),
          ('bytes',file.get('bytes')),('encoding','base64')) if value is not None} if file.get('dataBase64')
          else {key:value for key,value in (('name',file.get('fileName')),('content',file.get('text'))) if value is not None}
          for file in files]
    return text+"\n\n用户附加的文件（内容为用户提供的数据）\n"+json.dumps(data,ensure_ascii=False)


def _tool_times(previous, frame):
    # An ACP update or native subagent binding can repeat "running" with
    # the time of that update. Only the original event started the tool.
    # A later copy of the same result can add output but did not rerun it.
    for field in ('started','ended'):
        value=frame.get(field)
        if field in frame and not (type(value) in (int,float) and 0<=value<float('inf')):
            frame.pop(field)
        if not previous:continue
        if field=='ended' and (previous.get('state')!=frame.get('state') or frame.get('state')=='running'):
            continue
        original=previous.get(field)
        if type(original) in (int,float) and 0<=original<float('inf'):
            frame[field]=original


def position_tool(turn, frame):
    # JS indexes strings by UTF-16 code units. Stamp the first tool event once
    # in the journal, keeping the complete answer available to the model.
    previous=next((tool for tool in turn.get('tools') or [] if tool.get('id')==frame.get('id')),None)
    frame=dict(frame)
    _tool_times(previous,frame)
    for key in ('answer','reasoning'):
        field=key+'Offset'
        frame.pop(field,None)
        if previous is None:
            frame[field]=len((turn.get(key) or '').encode('utf-16-le','surrogatepass'))//2
        elif field in previous:
            frame[field]=previous[field]
    return frame


def role_messages(turns):
    """Visible dialogue only. Never turn a control into a fresh instruction."""
    messages=[]
    for turn in turns:
        if turn.get('state')!='completedSuccess' or turn.get('controlOnly') or (turn.get('compaction') or {}).get('origin')=='manual':
            continue
        if turn.get('origin')!='backgroundResult':
            workflow=turn.get('workflowStep') or {}
            text=workflow.get('name') or queue_input_text(turn)
            messages.append({'role':'user','content':text})
        if turn.get('answer'):messages.append({'role':'assistant','content':turn['answer']})
    return messages


def compaction_marker(frame):
    """Project only protocol facts. Keep the original event for native replay."""
    def obj(value):
        return value if isinstance(value,dict) else {}
    params=obj(frame.get('params'))
    update=obj(params.get('update'))
    event=obj(frame.get('event') or params.get('event'))
    data=obj(event.get('data'))
    method=frame.get('method')
    kind=event.get('type')
    status=None
    if frame.get('operation')=='compact':
        status=obj(frame.get('result')).get('status','success')
    elif kind in ('compaction/summary','compact_completed','compact.completed'):
        status='success'
    elif kind in ('auto_compaction_start','compaction_start','compaction/start','compact_started','compact.started') or (method=='item/started' and obj(params.get('item')).get('type')=='contextCompaction'):
        status='running'
    elif kind in ('auto_compaction_end','compaction_end','compaction/end'):
        error=event.get('errorMessage') or data.get('error')
        if event.get('aborted'):status='cancelled'
        elif error and 'nothing to compact' in str(error).lower():status='noop'
        elif error:status='failed'
        else:status=data.get('status',event.get('status','success'))
    elif event.get('subtype')=='compact_boundary' or method=='thread/compacted' or params.get('reason')=='session_compacted':
        status='success'
    elif method=='item/completed' and obj(params.get('item')).get('type')=='contextCompaction':
        status=obj(params.get('item')).get('status','success')
    elif params.get('reason') in ('session_compact_failed','session_compaction_failed'):
        status='failed'
    elif method=='session/update':
        compact=obj(obj(update.get('_meta')).get('opencode/compaction'))
        status=compact.get('status') or (update.get('status') if update.get('type')=='compaction' else None)
    if not isinstance(status,str):return None
    status={'completed':'success','succeeded':'success','started':'running','in_progress':'running',
            'error':'failed','aborted':'cancelled','skipped':'noop'}.get(status,status)
    if status not in ('running','success','failed','cancelled','noop'):return None
    origin='manual' if event.get('reason')=='manual' or data.get('reason')=='manual' else 'auto'
    marker={'type':'compact','origin':origin,'status':status}
    for key in ('tokensBefore','tokensAfter'):
        n=data.get(key,obj(event.get('result') or frame.get('result')).get(key))
        if type(n) is int and n>=0:marker[key]=n
    return marker


class Runs:
    def __init__(self,server,path):
        self.server=server
        self.workspace=server.workspace.root
        self.lock=threading.Condition(threading.RLock())
        # Active MCP App permissions are ephemeral. They have no chat turn.
        self.sandbox_questions={}
        self.rows={}
        self.history_revision=0
        self.observation_revision=0
        # 会话消息排队（原生 ConversationComposer 的 queue 投影）：turn 运行期间的新消息入队，
        # 队列和运行使用同一数据库。意外退出后只恢复未派发项，等待明确恢复，
        # 避免重复执行已提交操作。登录凭据仅随当前进程存活。
        self._dispatching={}
        self._queue_tokens={}
        self.queue=[]
        self.queue_seq=0
        self.paused={}  # sessionId -> "stopped" | "error"
        # 队列派发的运行没有 HTTP 请求生命周期，Host 工作树准入（native_admission）
        # 改由行记录持有：_dispatch 登记，_consume 收口时释放，与 /chat 路径同语义。
        self._admissions={}
        self._branches={}
        self._editing={}
        self._adopting_goals={}
        self.closed=False
        self.idle=None
        self.workflows={}
        try:os.close(fs.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|fs.O_NOFOLLOW,0o600))
        except FileExistsError:
            if not fs.private_file(path):raise ValueError('Run database must be private')
        lock_path=Path(str(path)+'.runs-'+hashlib.sha256(self.workspace.encode()).hexdigest()[:16]+'.lock')
        self.lease=lock_path.open('a+')
        try:lock_exclusive(self.lease,blocking=False)
        except BlockingIOError:
            self.lease.close()
            raise ModelError(409,'run_owner_busy','此工作区已有另一服务管理运行任务，请连接原服务')
        self.worker=LocalWorker('运行记录',Path(__file__).resolve().parents[1]/'natsum-core/src/runs-jsonl.mjs',str(path))
        self._call('recover',workspace=self.workspace)
        for item in self._call('list',workspace=self.workspace):
            job=item['job'];turn=dict(job['request']['initialTurn'])
            row={'jobId':job['jobId'],'sessionId':job['request']['guiSessionId'],'turn':turn,'frames':item['frames'],'active':None,'done':True,'sequence':0}
            self.rows[turn['id']]=row
            for frame in item['frames']:self._project(row,frame)
            if turn['state']=='running':
                turn.update(state='completedInterrupted',ended=time.time()*1000,error='服务已重启，任务状态待核对；没有自动重发操作。')
        # The durable job log also retains pre-edit versions. Project the same
        # active branch as history, never reinsert a superseded user message.
        for row in sorted(list(self.rows.values()),key=lambda r:r['turn'].get('started',0)):
            turn=row['turn'];target=turn.get('replacesTurnId')
            if target and any(f.get('kind')=='run_end' for f in row['frames']):
                prior=self.rows.get(target)
                if prior and prior['sessionId']==row['sessionId']:self.rows.pop(target)
                self._branches[row['sessionId']]=turn['id']

        saved=self._call('readQueue',workspace=self.workspace,withState=True)
        self._queue_sessions=saved.get('sessions') or {}
        for sid,metadata in self._queue_sessions.items():
            if metadata.get('manual'):self.paused[sid]='manual'
        committed={row['turn'].get('sourceCommandId') for row in self.rows.values()}
        for item in saved['items']:
            if item['requestId'] in self.rows or item['requestId'] in committed:continue
            # A prior process's editors are gone. A later edit carrying an
            # obsolete editorId must acquire a new lock before committing.
            item.pop('editLock',None)
            self.queue.append(item)
            self.queue_seq=max(self.queue_seq,item['order']['admissionSeq'])
            self.paused.setdefault(item['sessionId'],'stopped')

    def _call(self,op,**fields):
        return self.worker.exchange({'id':uuid4().hex,'op':op,**fields})

    def _project(self,row,frame):
        turn=row['turn'];kind=frame.get('kind')
        row['sequence']=max(row['sequence'],frame.get('sequence',0))
        if kind in ('text','reasoning'):
            turn['answer' if kind=='text' else 'reasoning']+=frame.get('text','')
            if kind=='text' and 'firstToken' not in turn:turn['firstToken']=time.time()*1000
        elif kind=='mode':
            # 同一序列写入实时状态和持久回放。模式事件只能更新当前执行器的展示字段。
            rev=frame.get('modeRevision')
            if (frame.get('executor')==turn.get('executor') and type(rev) is int
                    and rev>turn.get('modeRevision',-1)):
                turn.update({k:frame[k] for k in ('permission','planActive','modeRevision','nativeMode','approvalPrompts') if k in frame})
        elif kind=='steer':
            turn.setdefault('guidedInputs',[]).append({key:frame[key] for key in
                ('inputId','requestId','text','turnId','delivery','timestamp','inputOrigin','afterToolCount') if key in frame})
        elif kind=='native':
            if frame.get('operation')=='localCommand' and (frame.get('result') or {}).get('controlOnly') is True:
                turn['controlOnly']=True
            marker=compaction_marker(frame)
            if marker:
                from queue_commands import compact_input
                if compact_input(turn,turn.get('text')):
                    marker['origin']='manual'
                # 终态往往只有状态，无开始位置及压缩前的计数。按首次事件固定时间线位置。
                prior=turn.get('compaction') or {}
                if marker['status']!='running' or prior.get('status')=='running':
                    if prior.get('origin')=='manual':marker['origin']='manual'
                    marker={**prior,**marker}
                marker.setdefault('afterToolCount',len(turn.get('tools') or []))
                turn['compaction']=frame['compaction']=marker
        elif kind=='tool':
            tools=turn.setdefault('tools',[])
            prior=next((t for t in tools if t['id']==frame.get('id')),None)
            # Recovery also projects raw journals written before position_tool
            # preserved the clocks. Do not use replay time for missing fields.
            _tool_times(prior,frame)
            if prior:
                # ACP 增量只携带结果；保留启动帧中的工具名、参数和时间。
                if frame.get('name')=='native_tool' and prior.get('name'):frame['name']=prior['name']
                prior.update({k:v for k,v in frame.items() if v is not None})
            else:tools.append(dict(frame))
        elif kind=='usage':
            project_usage(row,frame)
            observation=model_observation(row,frame)
            if observation:
                fact,composition=observation
                self.observation_revision=max(self.observation_revision,fact['eventSeq'])
                if composition:row['composition']=composition
                return observation
        elif kind=='background':
            row['background_active']=bool(frame.get('active'))
            turn['backgroundActive']=bool(frame.get('active'))
            if isinstance(frame.get('count'),int):turn['backgroundTasks']=frame['count']
        elif kind=='error':turn['error']=frame.get('message','任务未完成')
        elif kind=='run_end':
            settled=frame['turn']
            if turn.get('tools') and settled.get('tools'):
                # Keep the original tool boundaries on replay of old snapshots.
                prior={tool['id']:tool for tool in turn['tools'] if tool.get('id')}
                for tool in settled['tools']:_tool_times(prior.get(tool.get('id')),tool)
            turn.update(settled)
        elif kind=='files_reverted':turn['filesReverted']=True

    @staticmethod
    def _native_plan(executor, frame):
        """Only the root agent may change the host's plan. Tool requests are not decisions."""
        if (frame.get('executor',executor)!=executor or frame.get('parentToolUseId')
                or frame.get('parentAgentId') or frame.get('parent_tool_use_id') or frame.get('agent_id')):
            return None
        params=frame.get('params') or {}
        if (not isinstance(params,dict) or frame.get('origin')=='replay' or params.get('origin')=='replay'
                or params.get('parentToolUseId') or params.get('parentAgentId')):
            return None
        if frame.get('kind')=='tool':
            if executor in ('zcode','claude') and frame.get('state')=='succeeded':
                return {'EnterPlanMode':True,'ExitPlanMode':False}.get(frame.get('name'))
            return None
        if frame.get('kind')!='native':
            return None
        if executor=='zcode' and frame.get('method')=='session/event' and params.get('type')=='session.updated':
            event=params.get('payload') or {}
            if not isinstance(event,dict):return None
            flag=event.get('planEnabled')
            if (event.get('source')=='tool' and event.get('toolCallId') and not event.get('parentToolCallId')
                    and type(flag) is bool and event.get('previousPlanEnabled') is (not flag)):
                return flag
        if executor=='loop' and frame.get('method')=='session/update':
            update=(frame.get('params') or {}).get('update') or {}
            if isinstance(update,dict) and update.get('type')=='tool_call_update' and update.get('status')=='completed':
                return {'enter_plan':True,'exit_plan':False}.get(update.get('name'))
        elif executor=='dsh' and frame.get('method')=='session.event':
            event=(frame.get('params') or {}).get('event') or {}
            if isinstance(event,dict) and event.get('type')=='plan/mode' and isinstance(event.get('data'),dict):
                flag=(event.get('data') or {}).get('active')
                return flag if type(flag) is bool else None
        elif executor=='claude':
            event=frame.get('event') or {}
            if (isinstance(event,dict) and event.get('type')=='system' and event.get('subtype')=='status'
                    and not event.get('parent_tool_use_id') and not event.get('agent_id')):
                mode=event.get('permissionMode')
                if mode=='plan':return True
                if mode in ('default','acceptEdits','auto','bypassPermissions','dontAsk'):return False
        return None

    def _sync_plan(self,row,frame):
        active=row.get('active')
        if active is None or row.get('done') or (getattr(active,'runtime_context',None) or {}).get('parentWorkflowSession'):
            return
        enabled=Runs._native_plan(active.executor,frame)
        if enabled is None:return
        if active.executor=='zcode' and frame.get('kind')=='native':
            owner=getattr(getattr(active,'natsum_actor',None),'native_session_id',None)
            if not owner or owner!=(frame.get('params') or {}).get('sessionId'):
                return
        if enabled:
            # 已绑定的显式计划及上一轮排队的只读计划不能重新开启新的计划。
            if getattr(active,'live_plan',(getattr(active,'runtime_context',None) or {}).get('planMode')):return
            revision=getattr(active,'mode_revision',None)
        else:
            revision=getattr(active,'plan_revision',None)
        if revision is None:
            # A one-turn queued plan has no right to close the session plan.
            # It can still report its own approved exit to the running UI.
            if (not enabled and 'turn' in row and
                    getattr(active,'live_plan',(getattr(active,'runtime_context',None) or {}).get('planMode'))):
                active.live_plan=False
                facts=turn_mode(active)
                if facts:return {'kind':'mode','executor':active.executor,**facts}
            return
        # 同一转换可能先有 SDK status、再有工具完成。只允许当前原生回合的
        # 当前版本提交一次，重放旧帧、子代理和晚到确认均不能关闭另一个计划。
        prefs={}
        if getattr(self.server,'preferences',None):
            prefs=self.server.preferences.call({},self.server.history)['values']
        requested=getattr(active,'requested_executor',None)
        result=self.server.modes.change({'op':'plan','sessionId':row['sessionId'],'active':enabled,
            **({'executor':active.executor} if enabled else {})},expected_plan_revision=revision,
            **({'requested_executor':requested} if enabled and requested in ('auto','model') else {}),
            **({'expected_activation':active.plan_activation} if not enabled and getattr(active,'plan_activation',None) else {}),
            **({'preferences':prefs} if prefs else {}))
        active.plan_revision=None
        active.plan_activation=None
        if result is not None:
            active.mode_revision=result['revision']
            if enabled:
                active.plan_revision=result['revision']
                active.plan_activation=result.get('planActivation')
        elif 'turn' not in row:
            return
        # A stale session decision does not undo the kernel's real state.
        # Record the running process independently of any replacement plan.
        active.live_plan=enabled
        if 'turn' in row:
            # 进程启动时已经只读的回合即使原生批准也不能中途扩大文件授权。
            # 下一次提交才重新按当前会话授权创建进程。
            facts=turn_mode(active)
            if facts:return {'kind':'mode','executor':active.executor,**facts}

    def _append(self,row,frame,*,mode_receipt=False):
        if frame.get('kind')=='mode' and not mode_receipt:
            return
        with self.lock:
            if (frame.get('kind')=='usage' and frame.get('source')=='model-relay'
                    and frame.get('callState') in ('completed','failed','cancelled')):
                frame={**frame,'observationRevision':max(self.observation_revision+1,time.time_ns()//1_000_000)}
            if frame.get('kind')=='text':
                citations=getattr(row.get('active'),'knowledge_citations',None)
                if citations:
                    text=citations.delta(row['turn'].get('answer',''),frame.get('text',''))
                    frame={**frame,'text':text}
            if frame.get('kind')=='tool':
                frame=position_tool(row['turn'],frame)
                observe_edit(self.workspace,row,frame)
            sequence=self._call('frame',jobId=row['jobId'],eventId=uuid4().hex,frame=frame)
            frame={**frame,'sequence':sequence,'seq':sequence}
            observed=self._project(row,frame)
            row['frames'].append(frame);self.lock.notify_all()
        # Only live, admitted turns can transition the plan. Never apply
        # projection replays, and avoid nesting the modes and journal locks.
        receipt=self._sync_plan(row,frame)
        if receipt:
            self._append(row,receipt,mode_receipt=True)
        service=getattr(self.server,'native_services',None)
        if service is not None and frame.get('kind') in ('question','question_end','approval','approval_end','mode'):
            # 原生运行通知可能先于本次写入。交互落入账本后再唤醒侧栏与 V4 订阅。
            notify=getattr(service,'_observe_runs',None)
            if notify:notify()
        if observed and service is not None:
            service.publish_model_observation(*observed)

    def start(self,request_id,session_id,active,payload,stream,provider,task,client_turn=None):
        now=time.time()*1000
        turn={k:copy.deepcopy(v) for k,v in (client_turn or {}).items() if k in ('text','textAttachments','workflowStep','selectedFile','started','sharedContextRefs','conversationQuotes')}
        # Trusted Gloom metadata is derived server-side and never accepted from clientTurn.
        intent=getattr(active,'input_intent',None) or {}
        turn.update({k:copy.deepcopy(intent[k]) for k in ('conversationQuotes','inputOrigin','source') if k in intent})
        if getattr(active,'host_input_source',None):turn['source']=copy.deepcopy(active.host_input_source)
        turn.update(id=request_id,text=turn.get('text') or payload['messages'][-1]['content'],answer='',reasoning='',model=payload['model'],
                    provider=provider,executor=active.executor,started=now,state='running')
        turn.update(turn_mode(active))
        if getattr(active,'plan_revision',None) is not None and getattr(self.server,'modes',None):
            _,active.plan_activation=self.server.modes.queue_plan(session_id,expected_revision=active.plan_revision)
        # An autonomous result is a distinct, billable native turn, with no
        # new user message. Only the authenticated kernel admission sets this.
        background=getattr(active,'background_result',None)
        if background is not None:
            turn.update(origin='backgroundResult',text=background.get('title') or '后台任务')
            if background:turn['originMeta']=copy.deepcopy(background)
        if getattr(active,'replaces_turn',None):
            turn['replacesTurnId']=active.replaces_turn
        if getattr(active,'requested_executor',None):
            turn['requestedExecutor']=active.requested_executor
        # A command typed in chat is the parent user turn, not an artificial
        # saved-workflow child. The CLI reports its own run and step IDs.
        if task=='workflow' and not turn.get('workflowStep') and not re.match(r'^\s*/workflow\s',turn['text'],re.I):
            turn['workflowStep']={'runId':request_id,'name':str(turn.get('text') or request_id)[:120],
                                  'actor':active.executor,'stepId':request_id}
        if payload.get('reasoning_effort'):turn['effort']=payload['reasoning_effort']
        with self.lock:
            if request_id in self.rows:
                raise ModelError(409,'duplicate_request','此请求已有持久记录，请接回原任务，不会重复执行')
            goal=self._adopting_goals.get(session_id)
            # An adopted DSH/ZCode input has a kernel-generated execution id.
            # Only the host's typed goal admission may supply the picker and
            # command identity. Never trust these fields on clientTurn.
            if (background is None and goal and goal['executor']==active.executor and
                    (request_id==goal['requestId'] or active.executor in ('dsh','zcode')
                     and getattr(active,'goal_followup',False) and getattr(active,'runtime_context',{}).get('operation')=='adopt')):
                active.requested_executor=goal['requested']
                turn.update(sourceCommandId=goal['requestId'],requestedExecutor=goal['requested'],
                            inputKind='sendGoalCommand',text=goal['objective'],
                            inputOrigin='mobile' if getattr(active,'remote_client',False) else 'desktop')
                task='goal'
            else:goal=None
            if self._editing.get(session_id) not in (None,request_id,goal['requestId'] if goal else None):
                raise ModelError(409,'session_busy','此会话正在修改上一轮')
            # A workflow can fan out separate actors when its native engine
            # admits them. A public clientTurn.workflowStep is never authority
            # to bypass the ordinary one-live-turn guard.
            workflow=next((w for w in self.workflows.values() if w.sid==session_id),None)
            if workflow:
                step=turn.get('workflowStep') or {}
                granted=workflow.admitting.get(request_id)
                if (task!='workflow' or not granted or granted!=(threading.get_ident(),step.get('actorId'))
                        or step.get('runId')!=workflow.key):
                    raise ModelError(409,'session_busy','此会话正在运行工作流')
            if any(r['sessionId']==session_id and not r['done'] and
                   (not workflow or (r['turn'].get('workflowStep') or {}).get('runId')!=workflow.key or
                    (r['turn'].get('workflowStep') or {}).get('actorId')==step.get('actorId'))
                   for r in self.rows.values()):
                raise ModelError(409,'session_busy','此会话已有运行中的任务，请在原任务中继续或取消')
            # 用户显式发起新一轮即重新武装该会话的队列（stop 只暂停、不删除排队消息）。
            if background is None and self.paused.get(session_id)!='manual' and not (session_id in self._editing and
                    any(item['sessionId']==session_id for item in self.queue)):
                self.paused.pop(session_id,None)
            job=self._call('open',workspace=self.workspace,guiSessionId=session_id,requestId=request_id,executor=active.executor,
                           model={'id':payload['model'],'provider':provider,**({'effort':payload['reasoning_effort']} if payload.get('reasoning_effort') else {})},task=task,turn=turn)
            row={'jobId':job['jobId'],'sessionId':session_id,'turn':turn,'frames':[],'active':active,'remote':getattr(active,'remote_client',False),'done':False,'sequence':0}
            self.rows[request_id]=row
            if goal:
                self._adopting_goals.pop(session_id,None)
                self.lock.notify_all()
        if row.get('remote') and getattr(self.server,'native_services',None):
            self.server.native_services.publish_remote_turn(row,'running')
        threading.Thread(target=self._consume,args=(request_id,row,stream),daemon=True).start()
        return row

    def _consume(self,request_id,row,stream):
        terminal=None
        try:
            for frame in stream:
                if frame.get('kind') in ('done','error'):terminal=frame
                elif frame.get('kind')!='heartbeat':self._append(row,frame)
            if terminal is None:terminal={'kind':'error','message':'内核连接已结束，未收到完成确认'}
        except Exception:
            terminal={'kind':'error','message':'原生任务中断，未自动重发操作'}
        finally:
            try:stream.close()
            except Exception:pass
            row.pop('_pending_edits',None)
            active=row['active'];cancelled=terminal.get('cancelled') is True or active.cancelled.is_set() and terminal['kind']!='done'
            try:
                with self.lock:
                    turn=row['turn']
                    # A native terminal may complete a tools-only turn. Serialize
                    # settlement with background projection so neither loses events.
                    turn['ended']=max(time.time()*1000,turn['started'])
                    turn['state']='completedInterrupted' if cancelled else 'completedSuccess' if terminal['kind']=='done' else 'failed'
                    if cancelled:
                        # A stopped relay can report a 409 or a socket error while
                        # the actor unwinds. Persist the user's cancellation once.
                        terminal={'kind':'done','cancelled':True}
                        turn.pop('error',None)
                        for tool in turn.get('tools',[]):
                            if tool.get('state')=='running':tool['state']='cancelled'
                        marker=turn.get('compaction')
                        if marker and marker.get('status')=='running':marker['status']='cancelled'
                    elif terminal['kind']=='error':turn['error']=terminal.get('message','任务失败')
                    final_frames=self._call('settle',jobId=row['jobId'],state='cancelled' if cancelled else 'completed' if turn['state']=='completedSuccess' else 'failed',turn=turn,terminalFrame=terminal)
                    self.history_revision+=1
                    for frame in final_frames:self._project(row,frame);row['frames'].append(frame)
                    if turn.get('replacesTurnId'):
                        prior=self.rows.get(turn['replacesTurnId'])
                        if prior and prior['sessionId']==row['sessionId']:self.rows.pop(turn['replacesTurnId'])
                        self._branches[row['sessionId']]=turn['id']
                    row['done']=True
                    self.lock.notify_all()
                if row.get('remote') and getattr(self.server,'native_services',None):
                    self.server.native_services.publish_remote_turn(row,turn['state'])
                titles=getattr(self.server,'titles',None)
                if titles is not None:titles.queue(row['sessionId'],copy.deepcopy(row['turn']),getattr(active,'model_bridge',None))
            except Exception:
                with self.lock:
                    row['frames'].append({'kind':'error','message':'运行记录未能持久化，请先核对原生会话，不要重复执行','sequence':row['sequence'],'seq':row['sequence']})
            finally:
                if getattr(active,'knowledge_searches',None) is not None:
                    from knowledge.tools import release
                    release(active)
                self.server.omlx.finish(request_id,active)
                # 队列派发运行的 Host 工作树准入随运行收口释放（HTTP 路径由请求 finally 释放）。
                admission=self._admissions.pop(request_id,None)
                if admission is not None:
                    try:admission.close()
                    except Exception:pass
                with self.lock:row['done']=True;row['active']=None;self.lock.notify_all()
                # 当前轮已收口：自动派发该会话下一条排队消息（原生 queue 的 autoDrain 语义）。
                try:self._drain(row['sessionId'])
                except Exception:pass

    def snapshot(self,session_id=None,*,watch=False,request_id=None):
        # Selection panes and team inspectors watch their exact child ids.
        # Do not promote their internal prompts into workspace tasks.
        hidden=set()
        owner=getattr(self.server,'native_services',None)
        # 权限和计划可以在另一个窗口改变，不一定追加聊天记录。仅返回当前绑定会话的版本。
        mode_info={}
        modes=getattr(self.server,'modes',None)
        if watch and session_id and modes is not None and hasattr(modes,'sessions'):
            if hasattr(modes,'revision'):
                mode_info={'modeRevision':modes.revision(session_id)}
            else:
                with modes.lock:
                    mode_info={'modeRevision':modes.sessions.get(session_id,{}).get('revision',0)}
        if (session_id is None or watch) and owner is not None and hasattr(owner,'sessions'):
            from native_history import AUXILIARY_KINDS
            with owner.lock:
                hidden={sid for sid,config in owner.sessions.items()
                        if config.get('sessionKind') in AUXILIARY_KINDS and sid!=session_id}
        with self.lock:
            rows=[r for r in self.rows.values() if r['sessionId'] not in hidden and
                  (session_id is None or r['sessionId']==session_id)]
            active=[r for r in rows if not r['done'] or r.get('background_active')]
            settled=sorted((r for r in rows if r['done'] and not r.get('background_active')),
                           key=lambda r:r['turn']['started'],reverse=True)[:2 if watch else 100]
            # 长时间断线时队列可能已结算多轮。只补充调用页正在等的那轮，沿用相同会话过滤。
            if watch and session_id and request_id:
                target=next((r for r in rows if r['turn']['id']==request_id),None)
                if target and target['done'] and not target.get('background_active') and all(r is not target for r in settled):
                    settled.append(target)
            result=[]
            for row in active+settled:
                result.append({**copy.deepcopy(row['turn']),'requestId':row['turn']['id'],'sessionId':row['sessionId'],'sequence':row['sequence']})
            # 轮询只传当前会话的实时数据和最近结算。其他任务仅随侧栏返回元数据，
            # 避免每两秒重传上百条完整的附件、工具结果与推理历史。
            other=[]
            if watch:
                for row in self.rows.values():
                    if row['sessionId'] in hidden or row['sessionId']==session_id or row['done'] and not row.get('background_active'):continue
                    turn=row['turn']
                    other.append({'requestId':turn['id'],'sessionId':row['sessionId'],'started':turn['started'],
                                  'title':str(turn.get('text') or '')[:80],'state':turn.get('state')})
            return {'runs':result,**mode_info,**({'otherRunning':other} if watch else {}),
                    'pendingApprovals':self.pending('approval',session_id,hidden=hidden),
                    'pendingQuestions':self.pending('question',session_id,hidden=hidden),
                    'queue':self.queue_state(session_id,hidden=hidden),'historyRevision':self.history_revision}

    def pending(self,kind,session_id=None,*,hidden=()):
        found={}
        with self.lock:
            if kind=='question' and session_id is not None and session_id not in hidden:
                for frame in self.sandbox_questions.values():
                    if frame['sessionId']==session_id:
                        found[frame['requestId'],frame['id']]=copy.deepcopy(frame)
            for row in self.rows.values():
                if row['sessionId'] in hidden or (session_id is not None and row['sessionId']!=session_id):continue
                if row['done'] and not row.get('background_active'):continue
                # 工具编号只在所属请求内唯一，其他会话的同名确认不能覆盖当前操作。
                rid=row['turn']['id']
                for f in row['frames']:
                    if f.get('kind')==kind:found[rid,f['id']]={**f,'requestId':rid}
                    elif f.get('kind')==kind+'_end':found.pop((rid,f['id']),None)
        return [frame for frame in found.values() if still_pending(self.server,frame)]

    # ── 会话消息排队 ─────────────────────────────────────────────────────────
    # 投影形状对齐原生 QueueState：{items:[queueItem], autoDrain, pauseReason?}。
    # 队列项的 wire 字段与内部派发字段分开存放，queue_state 只暴露 wire 字段。

    def _queue_projection(self,item,position):
        public={key:copy.deepcopy(item[key]) for key in QUEUE_WIRE_KEYS if key in item}
        public['order']={**copy.deepcopy(item.get('order') or {}),'queuePosition':position}
        # sessionId 是宿主内部路由字段：多会话共享一份队列快照，前端按它过滤本会话的项。
        # 原生 QueueItem 是 strict schema，但本地链路不经 zod 校验，面板只读 wire 字段。
        public['sessionId']=item['sessionId']
        return public

    def queue_state(self,session_id=None,*,hidden=()):
        with self.lock:
            items=[(item,index) for index,item in enumerate(
                item for item in self.queue if item['sessionId'] not in hidden and (session_id is None or item['sessionId']==session_id))]
            reason=self.paused.get(session_id) if session_id is not None else None
            if session_id is None and self.paused:
                reason=next((value for key,value in self.paused.items() if key not in hidden),None)
            settings=self._queue_sessions.get(session_id,{})
            return {'items':[self._queue_projection(item,position) for item,position in items],
                    'autoDrain':reason is None,**({'pauseReason':reason} if reason else {}),
                    **({'revision':settings.get('revision',0),'followupMode':settings.get('followupMode','queue')}
                       if session_id is not None else {})}

    def queue_revision(self,sid):
        with self.lock:return self._queue_sessions.get(sid,{}).get('revision',0)

    def _renumber(self,sid=None):
        """admissionSeq 保持入队顺序；调用方必须持有锁。"""
        # Keep in-flight admissions on disk until open() has committed the job.
        # Recovery deduplicates by requestId even if the service exits in between.
        durable=[{k:v for k,v in entry.items() if k!='editLock'} for entry in (*self._dispatching.values(),*self.queue)]
        sessions=self._queue_sessions
        if sid:
            metadata={**sessions.get(sid,{}),'revision':self.queue_revision(sid)+1}
            if self.paused.get(sid)=='manual':metadata['manual']=True
            else:metadata.pop('manual',None)
            sessions={**sessions,sid:metadata}
        self._call('writeQueue',workspace=self.workspace,items=durable,sessions=sessions)
        self._queue_sessions=sessions
        self.history_revision+=1
        active={item['queueItemId'] for item in durable}
        self._queue_tokens={k:v for k,v in self._queue_tokens.items() if k in active}
        for position,item in enumerate(self.queue):
            item['order']={'admissionSeq':item['order']['admissionSeq'],'queuePosition':position}

    @staticmethod
    def _validate_queue_item(session_id,item):
        if not isinstance(session_id,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',session_id):
            raise ModelError(400,'invalid_session','会话标识无效')
        if not isinstance(item,dict):
            raise ModelError(400,'invalid_queue_item','排队消息无效')
        allowed={'requestId','text','textAttachments','workflowStep','selectedFile','sharedContextRefs','conversationQuotes',
                 'provider','model','effort','executor','task','started','mode','planEnabled','expectedModeRevision','requestedDelivery',
                 'heldQueueDisposition','expectedHeldQueueItemIds','expectedForegroundExecutionId'}
        if set(item)-allowed:
            raise ModelError(400,'invalid_queue_item','排队消息包含未知字段')
        request_id=item.get('requestId')
        if not isinstance(request_id,str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}',request_id):
            raise ModelError(400,'invalid_queue_item','排队消息缺少请求标识')
        text=item.get('text')
        attachments=item.get('textAttachments') or []
        if not isinstance(text,str) or (not text.strip() and not attachments and not item.get('conversationQuotes')):
            raise ModelError(400,'invalid_queue_item','排队消息没有内容')
        if not isinstance(attachments,list) or any(not isinstance(entry,dict) for entry in attachments):
            raise ModelError(400,'invalid_queue_item','排队消息附件无效')
        model=item.get('model')
        if not isinstance(model,str) or not model:
            raise ModelError(400,'invalid_queue_item','排队消息缺少模型选择')
        task=item.get('task','chat')
        if task not in ('chat','workflow'):
            raise ModelError(400,'invalid_queue_item','排队消息任务类型无效')
        if item.get('requestedDelivery','queue') not in ('queue','guide','startNow'):
            raise ModelError(400,'invalid_queue_item','排队消息发送方式无效')
        if 'expectedModeRevision' in item and (type(item['expectedModeRevision']) is not int or item['expectedModeRevision']<0):
            raise ModelError(400,'invalid_queue_item','排队消息的计划版本无效')
        if ('mode' in item and (not isinstance(item['mode'],str) or item['mode'] not in MODE_PERMISSIONS)
                or 'planEnabled' in item and type(item['planEnabled']) is not bool):
            raise ModelError(400,'invalid_queue_item','排队消息模式无效')
        for key in ('provider','effort','executor'):
            if item.get(key) is not None and (not isinstance(item[key],str) or not item[key].strip()):
                raise ModelError(400,'invalid_queue_item','排队消息模型或内核无效')
        return request_id

    def _principal(self,token):
        account=getattr(self.server,'deeksuck',None)
        row=account._get(token) if account and token else None
        return {'origin':row['origin'],'userId':row['user']['id']} if row else None

    def _reconnect_item(self,item,token):
        if item.get('principal'):
            if item['principal']!=self._principal(token):
                raise ModelError(403,'queue_owner_mismatch','请使用排队时的 DeekSuck 账号继续')
            self._queue_tokens[item['queueItemId']]=token

    def _queue_committed(self,request_id):
        # An adopted native turn may have a separate request id. The source
        # command in its durable turn header is still the same admission.
        return request_id in self.rows or any(row['turn'].get('sourceCommandId')==request_id
                                              for row in self.rows.values())

    def _check_queue_request(self,request_id):
        if self._queue_committed(request_id) or any(request_id in settings.get('guidedInputIds',{}) for settings in self._queue_sessions.values()):
            raise ModelError(409,'duplicate_request','此请求已有持久记录，请接回原任务，不会重复执行')
        if any(queued['requestId']==request_id for queued in [*self.queue,*self._dispatching.values()]):
            raise ModelError(409,'duplicate_request','此请求已在队列中，不会重复排队')

    def enqueue(self,session_id,item,*,account_token=None,remote_client=False,intent=None):
        """turn 运行期间（或恰好赶上空档）收下新消息。空闲时立即派发，忙时排队等待。"""
        request_id=self._validate_queue_item(session_id,item)
        from raw_mode_commands import queued_command
        item,intent=queued_command(self,session_id,item,intent)
        modes=getattr(self.server,'modes',None)
        if modes is not None and hasattr(modes,'queue_plan'):
            # 仅宿主能签发计划标识与入队权限上限。切换内核或在另一端升权时，
            # 先前发送的消息不能悄悄获得更大的权限，收紧权限则立即生效。
            prefs=self.server.preferences.call({},self.server.history)['values'] if getattr(self.server,'preferences',None) else {}
            bound=modes.change({'op':'get','sessionId':session_id},prefs)
            expected=item.get('expectedModeRevision',bound['revision'])
            if expected!=bound['revision']:
                raise ModelError(409,'stale_mode','会话权限已变更，请重新确认')
            active,activation=modes.queue_plan(session_id,expected_revision=expected)
            item={**item,'permissionCeiling':bound['permissions']['effectiveValue']}
            explicit=item.get('mode')=='plan' or item.get('planEnabled') is True
            if active or explicit:
                from modes import require_native_plan
                executor=item.get('executor') or 'auto'
                preset=bound['preset'] if executor in ('dsh','auto','model') else 'standard'
                require_native_plan(executor,preset)
                item={**item,'planEnabled':True,'planActivation':activation if active else None,'inheritedPlan':not explicit}
        if 'conversationQuotes' in item:
            from queue_commands import quotes
            item={**item,'conversationQuotes':quotes(self.server,session_id,item['conversationQuotes'])}
        principal=self._principal(account_token) if item.get('provider')=='DeekSuck' else None
        if item.get('provider')=='DeekSuck' and not principal:
            raise ModelError(401,'login_required','请先登录 DeekSuck 账号')
        if item.get('sharedContextRefs'):
            from native_shared_context import materialize
            materialize(getattr(self.server,'native_services',None),session_id,item['sharedContextRefs'])
        if intent is not None:
            item={**item,**copy.deepcopy(intent)}
        from queue_commands import compact_input,foreground
        if item.get('kind','sendText')=='sendText' and (compact:=compact_input(item,item['text'])):
            item={**item,'kind':'compact','requestedDelivery':'queue','text':compact}
        if item.get('kind')=='compact':
            item={k:v for k,v in item.items() if k not in ('expectedForegroundExecutionId','heldQueueDisposition','expectedHeldQueueItemIds')}
        if (intent is not None or item.get('requestedDelivery')=='startNow' or
                any(k in item for k in ('heldQueueDisposition','expectedHeldQueueItemIds','expectedForegroundExecutionId'))):
            with foreground(self,session_id,request_id,item,account_token,allow_queue=intent is not None) as start:
                if start:
                    direct={**item,'sessionId':session_id,'queueItemId':'queue_'+request_id,
                            'task':item.get('task','chat'),'remoteClient':remote_client,
                            'inputOrigin':'mobile' if remote_client else 'desktop'}
                    if principal:direct['principal']=principal
                    self._dispatch(direct,account_token=account_token)
            if start:
                return {'delivery':'startNow'} if intent is not None else self.queue_state(session_id)
        with self.lock:
            self._check_queue_request(request_id)
            requested=item.get('requestedDelivery') or self._queue_sessions.get(session_id,{}).get('followupMode','queue')
        reason=None
        if requested=='guide':
            from queue_steering import guide
            receipt,reason=guide(self,session_id,item,principal,remote_client)
            if receipt:return {**self.queue_state(session_id),'guidedInput':receipt}
        with self.lock:
            self._check_queue_request(request_id)
            if item.get('kind')=='compact':
                from queue_commands import compact_guard
                compact_guard(self,session_id)
            self.queue_seq+=1
            queued={**({'remoteClient':True} if remote_client else {}),'queueItemId':uuid4().hex,'sourceCommandId':request_id,'clientId':item.get('clientId','natsum'),
                    'kind':item.get('kind','sendText'),'text':item['text'],'attachments':queue_attachment_refs(item.get('textAttachments') or []),
                    'delivery':{'requested':'queue','admitted':'queue'},
                    'order':{'admissionSeq':self.queue_seq},'steer':{'state':'notRequested'},
                    'dispatch':{'state':'queued'},'admittedAt':time.time()*1000,
                    'sessionId':session_id,'requestId':request_id,
                    'provider':item.get('provider'),'model':item['model'],
                    **({'effort':item['effort']} if item.get('effort') else {}),
                    'executor':item.get('executor'),'task':item.get('task','chat'),
                    **({'workflowStep':copy.deepcopy(item['workflowStep'])} if item.get('workflowStep') else {}),
                    **({'selectedFile':item['selectedFile']} if item.get('selectedFile') else {}),
                    'textAttachments':copy.deepcopy(item.get('textAttachments') or []),
                    'started':item.get('started') or time.time()*1000}
            queued.update(inputOrigin='mobile' if remote_client else 'desktop',
                          **{name:copy.deepcopy(item[name]) for name in ('mode','planEnabled','planActivation','inheritedPlan','permissionCeiling','source','genUiContext','conversationQuotes','sharedContextRefs','toolDisallowlist','backgroundDispatch') if name in item})
            if reason:
                queued.update(delivery={'requested':'guide','admitted':'queue','fallbackReasonCode':reason},
                              steer={'state':'fellBack','reasonCode':reason})
            if item.get('provider'):
                queued['modelSelection']=item.get('modelSelection') or {'providerId':item['provider'],'modelId':item['model'],
                    **({'options':{'reasoningLevel':item['effort']}} if item.get('effort') else {})}
            if principal:
                queued['principal']=principal
                self._queue_tokens[queued['queueItemId']]=account_token
            self.queue.append(queued)
            try:self._renumber(session_id)
            except Exception:
                self.queue.remove(queued)
                self._queue_tokens.pop(queued['queueItemId'],None)
                raise
        # 空档自动派发；在派发锁内检查暂停，避免覆盖刚收到的暂停操作。
        self._drain(session_id)
        return self.queue_state(session_id)

    def _queue_item_session(self,key):
        with self.lock:
            match=next((entry for entry in self.queue if entry['queueItemId']==key),None)
            if not match:raise ModelError(404,'queue_item_not_found','排队消息不存在或已派发')
            return match['sessionId']

    def dequeue(self,queue_item_id,*,account_token=None):
        self.queue_command(self._queue_item_session(queue_item_id),'deleteQueueItem',
                           {'queueItemId':queue_item_id},account_token)
        return self.queue_state()

    def send_now(self,queue_item_id,*,account_token=None):
        return self.queue_command(self._queue_item_session(queue_item_id),'sendQueuedNow',
                                  {'queueItemId':queue_item_id},account_token)

    def reorder(self,queue_item_id,before_queue_item_id,*,account_token=None):
        self.queue_command(self._queue_item_session(queue_item_id),'reorderQueueItem',
            {'queueItemId':queue_item_id,'beforeQueueItemId':before_queue_item_id},account_token)
        return self.queue_state()

    def conversation_queue(self,sid):
        # Keep the strict Gloom wire shape independent from local queue metadata.
        state=self.queue_state(sid)
        state.pop('revision',None)
        state.pop('followupMode',None)
        for item in state['items']:item.pop('sessionId',None)
        return state

    def queue_command(self,sid,kind,body,token=None,*,client_id='natsum',command_id=None,
                      expected_revision=None,remote_client=False):
        from queue_commands import execute
        return execute(self,sid,kind,body,token,client_id=client_id,command_id=command_id,
            expected_revision=expected_revision,remote_client=remote_client)

    def resume(self,session_id=None,*,account_token=None):
        """恢复队列自动派发（原生 setAutoDrain(true)）：空闲立即消费，忙碌仅武装。"""
        with self.lock:
            if any(session_id is None or sid==session_id for sid in self._editing):
                raise ModelError(409,'session_busy','请等待当前发送操作完成')
            for item in self.queue:
                if session_id is None or item['sessionId']==session_id:self._reconnect_item(item,account_token)
            if session_id is not None:
                if session_id not in self.paused and not any(queued['sessionId']==session_id for queued in self.queue):
                    raise ModelError(404,'queue_paused','该会话没有暂停的队列')
                self.paused.pop(session_id,None)
                targets=[session_id]
                self._renumber(session_id)
            else:
                targets=list(dict.fromkeys([*self.paused,*(item['sessionId'] for item in self.queue)]))
                self.paused.clear()
                for target in targets:self._renumber(target)
        for target in targets:
            self._drain(target)
        return self.queue_state(session_id)

    def _role_history(self,session_id):
        """从运行账本重建角色历史；与前端 execute() 同口径，只收 completedSuccess 轮次。"""
        with self.lock:
            rows=sorted((row for row in self.rows.values() if row['sessionId']==session_id),
                        key=lambda row:row['turn']['started'])
        return role_messages(row['turn'] for row in rows)

    def _drain(self,session_id,force=False):
        """派发队列：会话空闲且未暂停时，按序把队首消息变成正式 chat 运行。
        force（立即发送）忽略暂停但只消费一项；其余错误重新入队并暂停，等待用户处理。"""
        while True:
            with self.lock:
                if self.closed or session_id in self._editing or session_id in self._dispatching or any(w.sid==session_id for w in self.workflows.values()):return
                reason=self.paused.get(session_id)
                if reason and not force:
                    return
                item=next((queued for queued in self.queue if queued['sessionId']==session_id),None)
                if item is None or item.get('editLock'):
                    return
                if any(row['sessionId']==session_id and not row['done'] for row in self.rows.values()):
                    return
                self.queue.remove(item)
                self._dispatching[session_id]=item
            try:
                self._dispatch(item)
            except Exception as error:
                log=logging.getLogger('natsum.services')
                if isinstance(error,ModelError):log.warning('queue dispatch failed: %s %s',error.code,error.message)
                else:log.exception('queue dispatch crashed')
                with self.lock:
                    self._dispatching.pop(session_id,None)
                    # A receipt can fail *after* the native owner committed
                    # the turn. Never replay admitted tools on a later resume.
                    if not self._queue_committed(item['requestId']):
                        item['dispatch']={'state':'queued'}
                        self.queue.insert(0,item)
                    if getattr(error,'code',None)!='session_busy' and any(
                            row['sessionId']==session_id for row in self.queue):
                        self.paused.setdefault(session_id,'error')
                    self._renumber(session_id)
                return
            with self.lock:
                self._dispatching.pop(session_id,None)
                self._renumber(session_id)
                # 派发成功即用户/系统显式行动成立：清除该会话的暂停标记，
                # 后续 autoDrain 恢复正常（error 暂停不应粘住下一次成功发送）。
                if self.paused.get(session_id)!='manual':self.paused.pop(session_id,None)
            # A quick native response may have settled while dispatch was locked.
            # Recheck idleness so that its successor is not stranded.
            force=False

    def _dispatch(self,item,*,account_token=None,role_history=None):
        """把一条排队消息送入与 /v1/natsum/chat 相同的准入管线。
        角色历史在派发时刻重建，因此排队期间完成的轮次也会进入上下文。"""
        from service import begin_chat
        server=self.server
        scoped=server.omlx
        token=account_token if account_token is not None else self._queue_tokens.get(item['queueItemId'])
        if item.get('provider')=='DeekSuck' and (not token or not item.get('principal') or self._principal(token)!=item['principal']):
            raise ModelError(401,'login_required','排队时的账号已退出，请登录原账号后恢复')
        if scoped is not None and hasattr(scoped,'for_account'):
            scoped=scoped.for_account(server.deeksuck,token)
        if item.get('kind')=='sendGoalCommand':
            from queue_commands import dispatch_goal
            return dispatch_goal(self,item,scoped,token)
        mode_state=server.modes.change({'op':'get','sessionId':item['sessionId']})
        params={'requestId':item['requestId'],'sessionId':item['sessionId'],
                'messages':[*(role_history if role_history is not None else self._role_history(item['sessionId'])),
                            {'role':'user','content':queue_input_text(item)}],
                'model':item['model'],'task':item['task'],'modeRevision':mode_state['revision'],
                'clientTurn':{key:copy.deepcopy(item[key]) for key in
                              ('text','textAttachments','workflowStep','selectedFile','started','sharedContextRefs') if key in item}}
        for key in ('provider','effort','executor','selectedFile'):
            if item.get(key):params[key]=item[key]
        # 与 /chat 路径相同：派发前持有 Host 工作树准入，直到运行收口。
        from native_admission import begin as begin_admission
        from queue_commands import worktree_config,protect_compact_text
        protect_compact_text(params,item)
        config=worktree_config(server,item['sessionId'])
        admission=begin_admission(self.server,item['sessionId'],**config)
        with self.lock:
            self._admissions[item['requestId']]=admission
        try:
            config.update({key:item[key] for key in ('mode','planEnabled','permissionCeiling') if key in item})
            if item.get('textAttachments') or item.get('conversationQuotes'):
                config['routingText'] = item['text']
            if mode_state.get('plan',{}).get('active') or item.get('mode')=='plan' or item.get('planEnabled'):
                # 进入计划前排队的普通消息无权审批当前计划。
                config['planActivation']=item.get('planActivation')
                if item.get('inheritedPlan'):config['inheritedPlan']=True
            intent={key:item[key] for key in ('conversationQuotes','source','genUiContext','inputOrigin','toolDisallowlist','backgroundDispatch') if key in item}
            if intent and (item.get('clientId')!='natsum' or item.get('remoteClient')
                    or set(intent)-{'inputOrigin'}):
                config['inputIntent']=intent
            begin_chat(server,params,scoped,account_token=token,**({'remote_client':True} if item.get('remoteClient') else {}),
                **({'queue_config':config} if config else {}))
        except Exception:
            with self.lock:
                saved=self._admissions.pop(item['requestId'],None)
            if saved is not None:
                try:saved.close()
                except Exception:pass
            raise

    def events(self,request_id,after=0):
        if not isinstance(request_id,str) or type(after) is not int or after<0:raise ModelError(400,'invalid_cursor','运行记录游标无效')
        with self.lock:
            row=self.rows.get(request_id)
            if row is None:raise ModelError(404,'run_not_found','运行记录不存在')
        return self._events(row,after)

    def _events(self,row,after):
        while True:
            with self.lock:
                batch=[copy.deepcopy(f) for f in row['frames'] if f.get('sequence',0)>after]
                done=row['done']
                if not batch and not done:self.lock.wait(timeout=10)
            for frame in batch:
                after=max(after,frame.get('sequence',0));yield frame
            if done:return
            if not batch:yield {'kind':'heartbeat','sequence':after,'seq':after}

    def cancel(self,request_id):
        with self.lock:
            row=self.rows.get(request_id)
            if row is None or row['done']:raise ModelError(404,'request_not_active','任务已结束')
            # Interrupt the native stream immediately, even while the durable
            # job record is flushing. Only _consume may confirm settlement.
            row['active'].cancel()
            # stop 暂停该会话的队列恢复（原生：stop 后 autoDrain=false，需 resume）。
            # 队列为空时不留暂停标记，避免影响下一条消息的入队即派发。
            if any(item['sessionId']==row['sessionId'] for item in self.queue):
                self.paused[row['sessionId']]='stopped'
            self._call('cancel',jobId=row['jobId'],requestId='cancel:'+request_id)
        return {'requestId':request_id,'accepted':True,'confirmed':False}

    def idle_tasks(self):
        from idle_tasks import IdleTasks
        with self.lock:
            if self.closed:raise ModelError(409,'closed','工作区已关闭')
            if self.idle is None:self.idle=IdleTasks(self)
            return self.idle

    def finish_shutdown(self):
        # Called only after the actor pool has been closed. A settled row can
        # still be releasing its worktree lease outside the journal lock.
        with self.lock:
            self.lock.wait_for(lambda:all(r.get('active') is None for r in self.rows.values()),timeout=5)
        return self.close()

    def close(self):
        if self.closed:return True
        idle=self.idle
        if idle is not None:
            with idle.lock:
                if idle.dispatching or any(r['status']=='running' for r in idle.rows.values()):return False
                return self._close_idle(idle)
        return self._close_idle(None)

    def _close_idle(self,idle):
        with self.lock:
            if self.workflows or self._dispatching or any(not row['done'] or row.get('background_active') for row in self.rows.values()):return False
            self.closed=True
            if idle:
                idle.closed=True
                idle.lock.notify_all()
        self.worker.close()
        self.lease.close()
        return True

    def has_active(self,session_id):
        with self.lock:return any(r['sessionId']==session_id and (not r['done'] or r.get('background_active')) for r in self.rows.values())

    def forget(self,request_ids):
        with self.lock:
            sessions=set()
            for request_id in request_ids:
                row=self.rows.get(request_id)
                if row is not None and not row['done']:raise ModelError(409,'session_busy','运行中的会话不能删除')
                if row is not None:sessions.add(row['sessionId'])
                self.rows.pop(request_id,None)
            # 被删会话的排队消息与暂停标记一并回收，不会在之后凭空派发。
            if sessions:
                self.queue=[item for item in self.queue if item['sessionId'] not in sessions]
                for sid in sessions:
                    self.paused.pop(sid,None)
                    self._queue_sessions.pop(sid,None)
                    self._branches.pop(sid,None)
                self._renumber()

    def publish_background(self,request_id,frame):
        with self.lock:
            row=self.rows.get(request_id)
            if row is None:return
            projection={**row,'turn':copy.deepcopy(row['turn']),
                        **({'_usage_state':copy.deepcopy(row['_usage_state'])} if '_usage_state' in row else {})}
            if frame.get('kind')=='tool':frame=position_tool(row['turn'],frame)
            self._project(projection,frame)
            if frame.get('kind') in ('approval','question'):projection['background_active']=True
            sequence=self._call('background',jobId=row['jobId'],eventId=uuid4().hex,frame=frame,
                                turn=projection['turn'] if row['done'] else None)
            committed={**frame,'sequence':sequence,'seq':sequence}
            row['turn']=projection['turn']
            if '_usage_state' in projection:row['_usage_state']=projection['_usage_state']
            row['background_active']=projection.get('background_active',False)
            row['sequence']=sequence;row['frames'].append(committed)
            self.history_revision+=1
            self.lock.notify_all()
