"""Workspace-local owner of Gloom idle submissions. Execution stays with Runs."""
from copy import deepcopy
import json
import os
import host_fs as fs
from pathlib import Path
import threading
import time
from uuid import uuid4

from omlx import ModelError
from modes import MODE_PERMISSIONS, require_native_plan

METHODS = ('getCodingPlanSupport','getTakeNumberAvailability','createTask','cancelTask',
           'pauseTask','continueTask','deleteTask','deleteHistory','updateTask','get','list')
END = {'completed','failed','cancelled'}
LIMIT = 100
def now():
    return int(time.time()*1000)

def require(value,message='闲时任务参数无效'):
    if not value:
        raise ModelError(400,'invalid_idle_task',message)

class IdleTasks:
    def __init__(self,runs):
        self.runs=runs
        self.path=Path(runs.lease.name).with_suffix('.idle.json')
        self.lock=threading.Condition(threading.RLock())
        self.rows=json.loads(self.path.read_text()) if self.path.exists() else {}
        self.tokens={}
        self.thread=None
        self.closed=False
        self.dispatching=False
        for row in self.rows.values():
            if row['status']=='running':
                self._reconcile(row,recover=True)
            if row['status']=='queued':
                row.update(status='paused',updatedAt=now())
        if self.rows:
            with self.lock:self._save()

    def _save(self):
        path=self.path.with_suffix('.tmp')
        with os.fdopen(fs.open(path,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|fs.O_NOFOLLOW,0o600),'w') as stream:
            json.dump(self.rows,stream,ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(path,self.path)
        self.lock.notify_all()

    @staticmethod
    def _public(row):
        if not row:return None
        return deepcopy({**{k:v for k,v in row.items() if not k.startswith('_')},
                         "executor":row.get("_executor") or "auto"})

    def _reconcile(self,row,recover=False):
        with self.runs.lock:
            run=self.runs.rows.get(row['_request'])
            if run and (not run['done'] or run.get('background_active')):return
            if not run and not recover:return
            state=run['turn']['state'] if run else 'unknown'
        status={'completedSuccess':'completed','completedCancelled':'cancelled',
                'completedInterrupted':'cancelled' if row.get('_cancel') else 'failed'}.get(state,'failed')
        row.update(status=status,endedAt=now(),settledAt=now(),updatedAt=now())
        if status=='failed':
            row['failureReason']='任务中断，请核对会话后再试' if recover else '执行未完成，请查看会话'
        self.tokens.pop(row['offPeakTaskId'],None)

    def _validate(self,row):
        for field,limit in [('title',256),('prompt',100000)]:
            v=row.get(field)
            require(isinstance(v,str) and v.strip() and len(v)<=limit)
        require(isinstance(row.get('permissionMode'),str) and row['permissionMode'] in MODE_PERMISSIONS,'当前内核不支持此权限模式')
        if row['permissionMode']=='plan':
            require_native_plan(row['_executor'])
        sel=row.get('modelSelection')
        require(isinstance(sel,dict) and isinstance(sel.get('modelId'),str) and sel['modelId'].strip())
        from model_services import registered_model
        require(registered_model(self.runs.server.omlx, sel.get('providerId'), sel['modelId'],
                                 remote=row.get('_remote', False)), '请选择可用的模型')
        if sel['providerId']=='DeekSuck':
            require(row['_owner'] is not None,'请登录 DeekSuck 后再提交')
        options=sel.get('options') or {}
        require(isinstance(options,dict))
        effort=options.get('reasoningLevel')
        require(effort is None or isinstance(effort,str))
        row['modelSelection']=dict(providerId=sel['providerId'],modelId=sel['modelId'],
                                   options={'reasoningLevel':effort} if effort else {})

    def _queue(self,row,token):
        row.update(status='queued',queuedAt=now(),updatedAt=now(),schedulable=True)
        self.tokens[row['offPeakTaskId']]=token

    def call(self,method,args,token,executor,remote):
        require(method in METHODS and isinstance(args,list))
        owner=self.runs._principal(token)
        with self.lock:
            require(not self.closed,'工作区已关闭')
            visible=[r for r in self.rows.values() if r['_owner']==owner]
            available=sum(r['status'] not in END for r in self.rows.values())<LIMIT
            if method=='getCodingPlanSupport':return dict(supported=True,kind='local-idle',providerId='natsum')
            if method=='getTakeNumberAvailability':return dict(canTakeNumber=available)
            if method=='list':return [self._public(r) for r in reversed(visible)]
            require(args)
            if method=='createTask':
                if not available:raise ModelError(409,'idle_full','闲时队列已满')
                p=args[0]
                require(isinstance(p,dict))
                root=self.runs.workspace
                require(p.get('workspacePath')==root,'请在目标项目中创建闲时任务')
                require(not p.get('additionalDirectories'),'闲时任务仅使用当前项目目录')
                ident=uuid4().hex
                row={k:p[k] for k in ('title','prompt','permissionMode','modelSelection','projectId','hostId','workspaceIdentity') if k in p}
                row.update(offPeakTaskId=ident,workspacePath=root,workspaceKey=p.get('workspaceKey') or root,
                           createdAt=now(),_owner=owner,_executor=executor or 'auto',_remote=remote,_request=uuid4().hex,
                           _modeVersion=2)
                self._validate(row)
                self._queue(row,token)
                self.rows[ident]=row
            else:
                ident=args[0]
                require(isinstance(ident,str))
                row=self.rows.get(ident)
                if not row or row['_owner']!=owner:
                    if method=='get':return None
                    raise ModelError(404,'idle_missing','找不到该闲时任务')
                status=row['status']
                if method=='get':return self._public(row)
                if method=='deleteTask':
                    require(status in END,'请先取消或等待任务完成')
                    del self.rows[ident]
                elif method=='deleteHistory':
                    require(status in END)
                    row['historyDeletedAt']=now()
                elif method=='cancelTask':
                    if status=='running':
                        self.runs.cancel(row['_request'])
                        row['_cancel']=True
                    elif status not in END:
                        row.update(status='cancelled',endedAt=now(),settledAt=now())
                elif method=='pauseTask':
                    require(status=='queued','只能暂停待执行的任务')
                    row.update(status='paused',schedulable=False)
                elif method=='continueTask':
                    require(status=='paused','任务未暂停')
                    self._queue(row,token)
                elif method=='updateTask':
                    require(status in ('paused','queued') and len(args)==2 and isinstance(args[1],dict))
                    require(set(args[1])<={'title','prompt','permissionMode','modelSelection'})
                    updated={**row,**args[1]}
                    self._validate(updated)
                    if updated['permissionMode']!=row['permissionMode']:
                        updated['_modeVersion']=2
                    row.update(updated)
                row['updatedAt']=now()
                if row['status']!='queued':self.tokens.pop(ident,None)
            self._save()
            if row['status']=='queued' and not self.thread:
                self.thread=threading.Thread(target=self._work,daemon=True,name='natsum-idle')
                self.thread.start()
            if method=='createTask':
                return dict(ok=True,task=self._public(row),ticketInitialState='queued',providerName=row['modelSelection']['providerId'])
            return None if method=='deleteTask' else self._public(row)

    def _work(self):
        with self.lock:
            while not self.closed:
                queued=[]
                for row in self.rows.values():
                    if row['status']=='running':
                        self._reconcile(row)
                        if row['status']!='running':self._save()
                    if row['status']=='queued':queued.append(row)
                if not queued and all(r['status']!='running' for r in self.rows.values()):
                    self.thread=None
                    return
                with self.runs.lock:
                    busy=(self.runs.closed or self.runs.workflows or self.runs._dispatching or
                          any(i['sessionId'] not in self.runs.paused for i in self.runs.queue) or
                          any(not r['done'] or r.get('background_active') for r in self.runs.rows.values()))
                row=min(queued,key=lambda r:r['queuedAt']) if queued else None
                if busy or not row or now()-row['queuedAt']<3000:
                    self.lock.wait(0.5)
                    continue
                self.dispatching=True
                try:self._start(row)
                except Exception as exc:
                    row.update(status='failed',failureReason=getattr(exc,'message',None) or '派发失败，请检查模型与工作区',
                               endedAt=now(),updatedAt=now())
                    self._save()
                finally:
                    self.dispatching=False
                    self.tokens.pop(row['offPeakTaskId'],None)

    def _start(self,row):
        ident=row['offPeakTaskId']
        token=self.tokens.get(ident)
        if row['_owner']!=self.runs._principal(token):
            row.update(status='paused',updatedAt=now())
            self._save()
            return
        sid=uuid4().hex
        model=row['modelSelection']
        # 先记录唯一请求，再进入与普通会话相同的准入和工具授权流程。中断后不重发。
        row.update(status='running',sessionId=sid,conversationId=sid,sessionTitle=row['title'],
                   startedAt=now(),updatedAt=now())
        self._save()
        modes=self.runs.server.modes
        mode=row['permissionMode']
        # Previously queued guarded tasks carried a read-only ceiling. Reopening
        # an old queue must not grant new file privileges after an upgrade.
        permission=MODE_PERMISSIONS[mode]
        if mode=='guarded' and row.get('_modeVersion',1)<2:
            permission='read-only'
        modes.change(dict(op='permission',sessionId=sid,value=permission))
        if mode=='plan':
            modes.change(dict(op='plan',sessionId=sid,active=True,executor=row['_executor']))
        item=dict(queueItemId=ident,requestId=row['_request'],sessionId=sid,provider=model['providerId'],
                  model=model['modelId'],effort=model['options'].get('reasoningLevel'),text=row['prompt'],
                  task='chat',executor=row['_executor'],principal=row['_owner'],remoteClient=row['_remote'],
                  backgroundDispatch=True,toolDisallowlist=['OffPeakCreate'])
        self.runs._dispatch(item,account_token=token)
