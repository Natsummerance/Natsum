"""Own native runs independently of browser subscriptions, using NatsumStore."""
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from uuid import uuid4
from history import LocalWorker
from omlx import ModelError
from native_usage import project_usage

TERMINAL={'completedSuccess','completedInterrupted','failed'}


class Runs:
    def __init__(self,server,path):
        self.server=server
        self.workspace=server.workspace.root
        self.lock=threading.Condition(threading.RLock())
        self.rows={}
        self.history_revision=0
        self.closed=False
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

    def _call(self,op,**fields):
        return self.worker.exchange({'id':uuid4().hex,'op':op,**fields})

    def _project(self,row,frame):
        turn=row['turn'];kind=frame.get('kind')
        row['sequence']=max(row['sequence'],frame.get('sequence',0))
        if kind in ('text','reasoning'):
            turn['answer' if kind=='text' else 'reasoning']+=frame.get('text','')
            if kind=='text' and 'firstToken' not in turn:turn['firstToken']=time.time()*1000
        elif kind=='tool':
            tools=turn.setdefault('tools',[])
            prior=next((t for t in tools if t['id']==frame.get('id')),None)
            if prior:prior.update(frame)
            else:tools.append(dict(frame))
        elif kind=='usage':project_usage(row,frame)
        elif kind=='background':
            row['background_active']=bool(frame.get('active'))
            turn['backgroundActive']=bool(frame.get('active'))
            if isinstance(frame.get('count'),int):turn['backgroundTasks']=frame['count']
        elif kind=='error':turn['error']=frame.get('message','任务未完成')
        elif kind=='run_end':turn.update(frame['turn'])

    def _append(self,row,frame):
        with self.lock:
            sequence=self._call('frame',jobId=row['jobId'],eventId=uuid4().hex,frame=frame)
            frame={**frame,'sequence':sequence,'seq':sequence}
            self._project(row,frame);row['frames'].append(frame);self.lock.notify_all()

    def start(self,request_id,session_id,active,payload,stream,provider,task,client_turn=None):
        now=time.time()*1000
        turn={k:copy.deepcopy(v) for k,v in (client_turn or {}).items() if k in ('text','textAttachments','workflowStep','selectedFile','started')}
        turn.update(id=request_id,text=turn.get('text') or payload['messages'][-1]['content'],answer='',reasoning='',model=payload['model'],
                    provider=provider,executor=active.executor,started=now,state='running')
        if payload.get('reasoning_effort'):turn['effort']=payload['reasoning_effort']
        with self.lock:
            if request_id in self.rows:
                raise ModelError(409,'duplicate_request','此请求已有持久记录，请接回原任务，不会重复执行')
            if any(r['sessionId']==session_id and not r['done'] for r in self.rows.values()):
                raise ModelError(409,'session_busy','此会话已有运行中的任务，请在原任务中继续或取消')
            job=self._call('open',workspace=self.workspace,guiSessionId=session_id,requestId=request_id,executor=active.executor,
                           model={'id':payload['model'],'provider':provider,**({'effort':payload['reasoning_effort']} if payload.get('reasoning_effort') else {})},task=task,turn=turn)
            row={'jobId':job['jobId'],'sessionId':session_id,'turn':turn,'frames':[],'active':active,'done':False,'sequence':0}
            self.rows[request_id]=row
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
                titles=getattr(self.server,'titles',None)
                if titles is not None:titles.queue(row['sessionId'],copy.deepcopy(row['turn']),getattr(active,'model_bridge',None))
            except Exception:
                with self.lock:
                    row['frames'].append({'kind':'error','message':'运行记录未能持久化，请先核对原生会话，不要重复执行','sequence':row['sequence'],'seq':row['sequence']})
            finally:
                self.server.omlx.finish(request_id,active)
                with self.lock:row['done']=True;row['active']=None;self.lock.notify_all()

    def snapshot(self,session_id=None):
        with self.lock:
            rows=[r for r in self.rows.values() if session_id is None or r['sessionId']==session_id]
            active=[r for r in rows if not r['done']]
            settled=sorted((r for r in rows if r['done']),key=lambda r:r['turn']['started'],reverse=True)[:100]
            result=[]
            for row in active+settled:
                result.append({**copy.deepcopy(row['turn']),'requestId':row['turn']['id'],'sessionId':row['sessionId'],'sequence':row['sequence']})
        return {'runs':result,'pendingApprovals':self.pending('approval'),'pendingQuestions':self.pending('question'),'historyRevision':self.history_revision}

    def pending(self,kind):
        found={}
        with self.lock:
            for row in self.rows.values():
                if row['done'] and not row.get('background_active'):continue
                for f in row['frames']:
                    if f.get('kind')==kind:found[f['id']]=f
                    elif f.get('kind')==kind+'_end':found.pop(f['id'],None)
        return list(found.values())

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
        return {'requestId':request_id,'accepted':True,'confirmed':False}

    def close(self):
        if self.closed:return True
        with self.lock:
            if any(not row['done'] or row.get('background_active') for row in self.rows.values()):return False
        self.worker.close()
        self.lease.close()
        self.closed=True
        return True

    def has_active(self,session_id):
        with self.lock:return any(r['sessionId']==session_id and (not r['done'] or r.get('background_active')) for r in self.rows.values())

    def forget(self,request_ids):
        with self.lock:
            for request_id in request_ids:
                row=self.rows.get(request_id)
                if row is not None and not row['done']:raise ModelError(409,'session_busy','运行中的会话不能删除')
                self.rows.pop(request_id,None)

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
