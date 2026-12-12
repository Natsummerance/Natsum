"""Own native runs independently of browser subscriptions, using NatsumStore."""
import copy
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import threading
import time
from uuid import uuid4
from history import LocalWorker
from omlx import ModelError
from native_usage import project_usage, model_observation
from native_details import observe_edit

TERMINAL={'completedSuccess','completedInterrupted','failed'}
# 队列项的对外可见字段（对齐 @gloom/shared 的 queueItemSchema，原生 ConversationQueuePanel 直接消费）。
QUEUE_WIRE_KEYS=('queueItemId','sourceCommandId','clientId','kind','text','attachments','delivery',
                 'order','steer','dispatch','admittedAt')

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
    files=turn.get('textAttachments') or []
    if not files:return text
    data=[{key:value for key,value in (('name',file.get('fileName')),('mediaType',file.get('mediaType') or file.get('mime')),
          ('bytes',file.get('bytes')),('encoding','base64')) if value is not None} if file.get('dataBase64')
          else {key:value for key,value in (('name',file.get('fileName')),('content',file.get('text'))) if value is not None}
          for file in files]
    return text+"\n\n用户附加的文件（内容为用户提供的数据）\n"+json.dumps(data,ensure_ascii=False)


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
    if kind in ('auto_compaction_start','compaction/start') or (method=='item/started' and obj(params.get('item')).get('type')=='contextCompaction'):
        status='running'
    elif kind in ('auto_compaction_end','compaction/end'):
        status='cancelled' if event.get('aborted') else 'failed' if event.get('errorMessage') or data.get('error') else data.get('status','success')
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
    marker={'type':'compact','origin':'auto','status':status}
    for key in ('tokensBefore','tokensAfter'):
        n=data.get(key,obj(event.get('result')).get(key))
        if type(n) is int and n>=0:marker[key]=n
    return marker


class Runs:
    def __init__(self,server,path):
        self.server=server
        self.workspace=server.workspace.root
        self.lock=threading.Condition(threading.RLock())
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
        self.closed=False
        self.idle=None
        self.workflows={}
        try:os.close(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600))
        except FileExistsError:
            if Path(path).stat().st_mode & 0o077:raise ValueError('Run database must be private')
        lock_path=Path(str(path)+'.runs-'+hashlib.sha256(self.workspace.encode()).hexdigest()[:16]+'.lock')
        self.lease=lock_path.open('a+')
        try:fcntl.flock(self.lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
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

        for item in self._call('readQueue',workspace=self.workspace):
            if item['requestId'] in self.rows:continue
            self.queue.append(item)
            self.queue_seq=max(self.queue_seq,item['order']['admissionSeq'])
            self.paused[item['sessionId']]='stopped'

    def _call(self,op,**fields):
        return self.worker.exchange({'id':uuid4().hex,'op':op,**fields})

    def _project(self,row,frame):
        turn=row['turn'];kind=frame.get('kind')
        row['sequence']=max(row['sequence'],frame.get('sequence',0))
        if kind in ('text','reasoning'):
            turn['answer' if kind=='text' else 'reasoning']+=frame.get('text','')
            if kind=='text' and 'firstToken' not in turn:turn['firstToken']=time.time()*1000
        elif kind=='native':
            marker=compaction_marker(frame)
            if marker:
                if (turn.get('text') or '').strip().split(maxsplit=1)[:1]==['/compact']:
                    marker['origin']='manual'
                turn['compaction']=frame['compaction']=marker
        elif kind=='tool':
            tools=turn.setdefault('tools',[])
            prior=next((t for t in tools if t['id']==frame.get('id')),None)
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
        elif kind=='run_end':turn.update(frame['turn'])

    def _append(self,row,frame):
        with self.lock:
            if (frame.get('kind')=='usage' and frame.get('source')=='model-relay'
                    and frame.get('callState') in ('completed','failed','cancelled')):
                frame={**frame,'observationRevision':max(self.observation_revision+1,time.time_ns()//1_000_000)}
            if frame.get('kind')=='tool':
                observe_edit(self.workspace,row,frame)
            sequence=self._call('frame',jobId=row['jobId'],eventId=uuid4().hex,frame=frame)
            frame={**frame,'sequence':sequence,'seq':sequence}
            observed=self._project(row,frame)
            row['frames'].append(frame);self.lock.notify_all()
        service=getattr(self.server,'native_services',None)
        if observed and service is not None:
            service.publish_model_observation(*observed)

    def start(self,request_id,session_id,active,payload,stream,provider,task,client_turn=None):
        now=time.time()*1000
        turn={k:copy.deepcopy(v) for k,v in (client_turn or {}).items() if k in ('text','textAttachments','workflowStep','selectedFile','started')}
        turn.update(id=request_id,text=turn.get('text') or payload['messages'][-1]['content'],answer='',reasoning='',model=payload['model'],
                    provider=provider,executor=active.executor,started=now,state='running')
        if task=='workflow' and not turn.get('workflowStep'):
            turn['workflowStep']={'runId':request_id,'name':str(turn.get('text') or request_id)[:120],
                                  'actor':active.executor,'stepId':request_id}
        if payload.get('reasoning_effort'):turn['effort']=payload['reasoning_effort']
        with self.lock:
            if request_id in self.rows:
                raise ModelError(409,'duplicate_request','此请求已有持久记录，请接回原任务，不会重复执行')
            if any(r['sessionId']==session_id and not r['done'] for r in self.rows.values()):
                raise ModelError(409,'session_busy','此会话已有运行中的任务，请在原任务中继续或取消')
            # 用户显式发起新一轮即重新武装该会话的队列（stop 只暂停、不删除排队消息）。
            self.paused.pop(session_id,None)
            job=self._call('open',workspace=self.workspace,guiSessionId=session_id,requestId=request_id,executor=active.executor,
                           model={'id':payload['model'],'provider':provider,**({'effort':payload['reasoning_effort']} if payload.get('reasoning_effort') else {})},task=task,turn=turn)
            row={'jobId':job['jobId'],'sessionId':session_id,'turn':turn,'frames':[],'active':active,'remote':getattr(active,'remote_client',False),'done':False,'sequence':0}
            self.rows[request_id]=row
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
                    if terminal['kind']=='error':turn['error']=terminal.get('message','任务失败')
                    final_frames=self._call('settle',jobId=row['jobId'],state='cancelled' if cancelled else 'completed' if turn['state']=='completedSuccess' else 'failed',turn=turn,terminalFrame=terminal)
                    self.history_revision+=1
                    for frame in final_frames:self._project(row,frame);row['frames'].append(frame)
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
                self.server.omlx.finish(request_id,active)
                with self.lock:row['done']=True;row['active']=None;self.lock.notify_all()
                # 队列派发运行的 Host 工作树准入随运行收口释放（HTTP 路径由请求 finally 释放）。
                admission=self._admissions.pop(request_id,None)
                if admission is not None:
                    try:admission.close()
                    except Exception:pass
                # 当前轮已收口：自动派发该会话下一条排队消息（原生 queue 的 autoDrain 语义）。
                try:self._drain(row['sessionId'])
                except Exception:pass

    def snapshot(self,session_id=None):
        with self.lock:
            rows=[r for r in self.rows.values() if session_id is None or r['sessionId']==session_id]
            active=[r for r in rows if not r['done']]
            settled=sorted((r for r in rows if r['done']),key=lambda r:r['turn']['started'],reverse=True)[:100]
            result=[]
            for row in active+settled:
                result.append({**copy.deepcopy(row['turn']),'requestId':row['turn']['id'],'sessionId':row['sessionId'],'sequence':row['sequence']})
        return {'runs':result,'pendingApprovals':self.pending('approval'),'pendingQuestions':self.pending('question'),
                'queue':self.queue_state(session_id),'historyRevision':self.history_revision}

    def pending(self,kind):
        found={}
        with self.lock:
            for row in self.rows.values():
                if row['done'] and not row.get('background_active'):continue
                for f in row['frames']:
                    if f.get('kind')==kind:found[f['id']]=f
                    elif f.get('kind')==kind+'_end':found.pop(f['id'],None)
        return list(found.values())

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

    def queue_state(self,session_id=None):
        with self.lock:
            items=[(item,index) for index,item in enumerate(self.queue)
                   if session_id is None or item['sessionId']==session_id]
            reason=self.paused.get(session_id) if session_id is not None else None
            if session_id is None and self.paused:
                reason=next(iter(self.paused.values()))
        return {'items':[self._queue_projection(item,position) for item,position in items],
                'autoDrain':reason is None,**({'pauseReason':reason} if reason else {})}

    def _renumber(self):
        """admissionSeq 保持入队顺序；调用方必须持有锁。"""
        # Keep in-flight admissions on disk until open() has committed the job.
        # Recovery deduplicates by requestId even if the service exits in between.
        durable=[*self._dispatching.values(),*self.queue]
        self._call('writeQueue',workspace=self.workspace,items=durable)
        active={item['queueItemId'] for item in durable}
        self._queue_tokens={k:v for k,v in self._queue_tokens.items() if k in active}
        for position,item in enumerate(self.queue):
            item['order']={'admissionSeq':item['order']['admissionSeq'],'queuePosition':position}

    @staticmethod
    def _validate_queue_item(session_id,item):
        if not isinstance(session_id,str) or not session_id or len(session_id)>100:
            raise ModelError(400,'invalid_session','会话标识无效')
        if not isinstance(item,dict):
            raise ModelError(400,'invalid_queue_item','排队消息无效')
        allowed={'requestId','text','textAttachments','workflowStep','selectedFile',
                 'provider','model','effort','executor','task','started'}
        if set(item)-allowed:
            raise ModelError(400,'invalid_queue_item','排队消息包含未知字段')
        request_id=item.get('requestId')
        if not isinstance(request_id,str) or not request_id or len(request_id)>100:
            raise ModelError(400,'invalid_queue_item','排队消息缺少请求标识')
        text=item.get('text')
        attachments=item.get('textAttachments') or []
        if not isinstance(text,str) or (not text.strip() and not attachments):
            raise ModelError(400,'invalid_queue_item','排队消息没有内容')
        if not isinstance(attachments,list) or any(not isinstance(entry,dict) for entry in attachments):
            raise ModelError(400,'invalid_queue_item','排队消息附件无效')
        model=item.get('model')
        if not isinstance(model,str) or not model:
            raise ModelError(400,'invalid_queue_item','排队消息缺少模型选择')
        task=item.get('task','chat')
        if task not in ('chat','workflow'):
            raise ModelError(400,'invalid_queue_item','排队消息任务类型无效')
        return request_id

    def _principal(self,token):
        account=getattr(self.server,'deeksuck',None)
        row=account._get(token) if account and token else None
        return {'origin':row['origin'],'userId':row['user']['id']} if row else None

    def _reconnect_item(self,item,token):
        if item.get('principal') and token:
            if item['principal']!=self._principal(token):
                raise ModelError(403,'queue_owner_mismatch','请使用排队时的 DeekSuck 账号继续')
            self._queue_tokens[item['queueItemId']]=token

    def enqueue(self,session_id,item,*,account_token=None,remote_client=False):
        """turn 运行期间（或恰好赶上空档）收下新消息。空闲时立即派发，忙时排队等待。"""
        request_id=self._validate_queue_item(session_id,item)
        principal=self._principal(account_token) if item.get('provider')=='DeekSuck' else None
        if item.get('provider')=='DeekSuck' and not principal:
            raise ModelError(401,'login_required','请先登录 DeekSuck 账号')
        with self.lock:
            if request_id in self.rows:
                raise ModelError(409,'duplicate_request','此请求已有持久记录，请接回原任务，不会重复执行')
            if any(queued['requestId']==request_id for queued in [*self.queue,*self._dispatching.values()]):
                raise ModelError(409,'duplicate_request','此请求已在队列中，不会重复排队')
            self.queue_seq+=1
            queued={**({'remoteClient':True} if remote_client else {}),'queueItemId':uuid4().hex,'sourceCommandId':request_id,'clientId':'natsum',
                    'kind':'sendText','text':item['text'],'attachments':queue_attachment_refs(item.get('textAttachments') or []),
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
            if principal:
                queued['principal']=principal
                self._queue_tokens[queued['queueItemId']]=account_token
            self.queue.append(queued)
            try:self._renumber()
            except Exception:
                self.queue.remove(queued)
                self._queue_tokens.pop(queued['queueItemId'],None)
                raise
        # 空档立即派发（与普通发送同等的 startNow 语义，忽略暂停标记）；
        # 忙碌时留在队列，由当前轮的 _consume 收口后自动 drain。
        with self.lock:
            idle=session_id not in self.paused and not any(row['sessionId']==session_id and not row['done'] for row in self.rows.values())
        self._drain(session_id,force=idle)
        return self.queue_state(session_id)

    def dequeue(self,queue_item_id):
        """撤回一条排队消息（原生 deleteQueueItem）。已派发的项不在队列中，报 404。"""
        with self.lock:
            prior=len(self.queue)
            self.queue=[item for item in self.queue if item['queueItemId']!=queue_item_id]
            if len(self.queue)==prior:
                raise ModelError(404,'queue_item_not_found','排队消息不存在或已派发')
            self._renumber()
        return self.queue_state()

    def send_now(self,queue_item_id,*,account_token=None):
        """立即发送（原生 sendQueuedNow）：提到队首；当前轮在跑就先停止。
        cancel 可能重新标记暂停，因此解除暂停放在取消之后；当前轮未停妥时
        _drain 会等它的 _consume 收口，届时 autoDrain 已恢复，队首自然派发。"""
        with self.lock:
            item=next((queued for queued in self.queue if queued['queueItemId']==queue_item_id),None)
            if item is None:
                raise ModelError(404,'queue_item_not_found','排队消息不存在或已派发')
            self._reconnect_item(item,account_token)
            self.queue.remove(item)
            self.queue.insert(0,item)
            self._renumber()
            session_id=item['sessionId']
            active=next((row for row in self.rows.values()
                         if row['sessionId']==session_id and not row['done']),None)
            request_id=active['turn']['id'] if active else None
        if request_id is not None:
            try:
                self.cancel(request_id)
            except ModelError:
                # 当前轮恰好在取消前收口；其 _consume 会 drain，这里兜底再试一次。
                pass
        with self.lock:
            # 显式「立即发送」即使用户刚刚 stop 过，也解除该会话的队列暂停。
            self.paused.pop(session_id,None)
        self._drain(session_id,force=True)
        return self.queue_state(session_id)

    def reorder(self,queue_item_id,before_queue_item_id):
        """拖拽排序（原生 reorderQueueItem）：移动到锚点项之前；锚点为空即队尾。"""
        with self.lock:
            item=next((queued for queued in self.queue if queued['queueItemId']==queue_item_id),None)
            if item is None:
                raise ModelError(404,'queue_item_not_found','排队消息不存在或已派发')
            if before_queue_item_id==queue_item_id:return self.queue_state()
            remaining=[other for other in self.queue if other is not item]
            if before_queue_item_id is None:
                remaining.append(item)
            else:
                position=next((index for index,queued in enumerate(remaining)
                               if queued['queueItemId']==before_queue_item_id and queued['sessionId']==item['sessionId']),None)
                if position is None:
                    raise ModelError(404,'queue_item_not_found','排序锚点不存在或已派发')
                remaining.insert(position,item)
            self.queue=remaining
            self._renumber()
        return self.queue_state()

    def conversation_queue(self,sid):
        # sessionId is an HTTP routing field, not part of the strict V4 wire schema.
        state=self.queue_state(sid)
        for item in state['items']:item.pop('sessionId',None)
        return state

    def queue_command(self,sid,kind,body,token=None):
        if kind=='setAutoDrain':
            if body['autoDrain']:return self.resume(sid,account_token=token)
            with self.lock:self.paused[sid]='stopped'
            return self.queue_state(sid)
        key=body['queueItemId']
        with self.lock:
            item=next((item for item in self.queue if item['queueItemId']==key and item['sessionId']==sid),None)
            if not item:raise ModelError(404,'queue_item_not_found','本会话没有这条排队消息')
            if kind=='deleteQueueItem':return self.dequeue(key)
            if kind=='reorderQueueItem':return self.reorder(key,body.get('beforeQueueItemId'))
            if kind!='sendQueuedNow':raise ModelError(400,'invalid_queue_action','未知队列操作')
            if body.get('modelExecution') or body.get('highspeedMeta'):
                raise ModelError(409,'queue_model_execution','请使用当前 DeekSuck 或本机模型配置')
            selected=body.get('modelSelection') or {}
            if selected and (selected.get('modelId')!=item['model'] or selected.get('providerId')!=item.get('provider')):
                raise ModelError(409,'queue_selection_changed','模型已变化，请重新确认排队消息')
        return self.send_now(key,account_token=token)

    def resume(self,session_id=None,*,account_token=None):
        """恢复队列自动派发（原生 setAutoDrain(true)）：空闲立即消费，忙碌仅武装。"""
        with self.lock:
            for item in self.queue:
                if session_id is None or item['sessionId']==session_id:self._reconnect_item(item,account_token)
            if session_id is not None:
                if session_id not in self.paused and not any(queued['sessionId']==session_id for queued in self.queue):
                    raise ModelError(404,'queue_paused','该会话没有暂停的队列')
                self.paused.pop(session_id,None)
                targets=[session_id]
            else:
                self.paused.clear()
                targets=list(dict.fromkeys(item['sessionId'] for item in self.queue))
        for target in targets:
            self._drain(target)
        return self.queue_state(session_id)

    def _role_history(self,session_id):
        """从运行账本重建角色历史；与前端 execute() 同口径，只收 completedSuccess 轮次。"""
        with self.lock:
            rows=sorted((row for row in self.rows.values() if row['sessionId']==session_id),
                        key=lambda row:row['turn']['started'])
        messages=[]
        for row in rows:
            turn=row['turn']
            if turn.get('state')!='completedSuccess':continue
            messages.append({'role':'user','content':queue_input_text(turn)})
            if turn.get('answer'):messages.append({'role':'assistant','content':turn['answer']})
        return messages

    def _drain(self,session_id,force=False):
        """派发队列：会话空闲且未暂停时，按序把队首消息变成正式 chat 运行。
        force（立即发送）忽略暂停但只消费一项；其余错误重新入队并暂停，等待用户处理。"""
        while True:
            with self.lock:
                if self.closed or session_id in self._dispatching or any(w.sid==session_id for w in self.workflows.values()):return
                reason=self.paused.get(session_id)
                if reason and not force:
                    return
                item=next((queued for queued in self.queue if queued['sessionId']==session_id),None)
                if item is None:
                    return
                if any(row['sessionId']==session_id and not row['done'] for row in self.rows.values()):
                    return
                self.queue.remove(item)
                self._dispatching[session_id]=item
            try:
                self._dispatch(item)
            except ModelError as error:
                logging.getLogger('natsum.services').warning('queue dispatch failed: %s %s', error.code, error.message)
                with self.lock:
                    self._dispatching.pop(session_id,None)
                    item['dispatch']={'state':'queued'}
                    self.queue.insert(0,item)
                    self._renumber()
                    if error.code!='session_busy':
                        # session_busy 只是别人抢先占住了会话，下次 drain 自然重试；
                        # 其余失败（模型不可用等）暂停队列，让用户看到原因后手动恢复。
                        self.paused[session_id]='error'
                return
            except Exception:
                logging.getLogger('natsum.services').exception('queue dispatch crashed')
                with self.lock:
                    self._dispatching.pop(session_id,None)
                    item['dispatch']={'state':'queued'}
                    self.queue.insert(0,item)
                    self._renumber()
                    self.paused[session_id]='error'
                return
            with self.lock:
                self._dispatching.pop(session_id,None)
                self._renumber()
                # 派发成功即用户/系统显式行动成立：清除该会话的暂停标记，
                # 后续 autoDrain 恢复正常（error 暂停不应粘住下一次成功发送）。
                self.paused.pop(session_id,None)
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
        mode_state=server.modes.change({'op':'get','sessionId':item['sessionId']})
        params={'requestId':item['requestId'],'sessionId':item['sessionId'],
                'messages':[*(role_history if role_history is not None else self._role_history(item['sessionId'])),
                            {'role':'user','content':queue_input_text(item)}],
                'model':item['model'],'task':item['task'],'modeRevision':mode_state['revision'],
                'clientTurn':{key:copy.deepcopy(item[key]) for key in
                              ('text','textAttachments','workflowStep','selectedFile','started') if key in item}}
        for key in ('provider','effort','executor','selectedFile'):
            if item.get(key):params[key]=item[key]
        # 与 /chat 路径相同：派发前持有 Host 工作树准入，直到运行收口。
        from native_admission import begin as begin_admission
        admission=begin_admission(self.server,item['sessionId'])
        with self.lock:
            self._admissions[item['requestId']]=admission
        try:
            begin_chat(server,params,scoped,account_token=token,**({'remote_client':True} if item.get('remoteClient') else {}))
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
            self._call('cancel',jobId=row['jobId'],requestId='cancel:'+request_id)
            row['active'].cancel()
            # stop 暂停该会话的队列恢复（原生：stop 后 autoDrain=false，需 resume）。
            # 队列为空时不留暂停标记，避免影响下一条消息的入队即派发。
            if any(item['sessionId']==row['sessionId'] for item in self.queue):
                self.paused[row['sessionId']]='stopped'
        return {'requestId':request_id,'accepted':True,'confirmed':False}

    def idle_tasks(self):
        from idle_tasks import IdleTasks
        with self.lock:
            if self.closed:raise ModelError(409,'closed','工作区已关闭')
            if self.idle is None:self.idle=IdleTasks(self)
            return self.idle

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
                for sid in sessions:self.paused.pop(sid,None)
                self._renumber()

    def publish_background(self,request_id,frame):
        with self.lock:
            row=self.rows.get(request_id)
            if row is None:return
            projection={**row,'turn':copy.deepcopy(row['turn']),
                        **({'_usage_state':copy.deepcopy(row['_usage_state'])} if '_usage_state' in row else {})}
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
