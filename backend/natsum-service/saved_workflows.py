"""ZCode owns saved definitions. Gloom's DWF engine delegates model turns to Runs."""
from pathlib import Path
from uuid import uuid4
import json
import os
import re
import threading
import time

from omlx import ModelError


def require(ok,message):
    if not ok:
        raise ModelError(400,'invalid_workflow',message)


def clock():
    return int(time.time()*1000)


def exchange(server,op,**payload):
    return server.workflow.exchange(dict(id=uuid4().hex,op=op,**payload))


def inspect(server,**payload):
    info=exchange(server,'inspect',**payload)['inspection']
    require(info['ok'],'\n'.join(d.get('message','') for d in info.get('diagnostics',[]))[:1000] or '工作流格式无效')
    return info


def install(server,name,source):
    require(isinstance(source,str) and len(source.encode())<=131072,'工作流文件不得超过 128 KiB')
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}',name),'工作流文件名须使用字母、数字、点、下划线或连字符')
    # 两个原生解析器的标识不同，仅替换最前面的元数据标识。
    source=re.sub(r'\A/\* zcode-workflow','/* gloom-workflow',source,count=1)
    inspect(server,definition=source)
    target=re.sub(r'\A/\* gloom-workflow','/* zcode-workflow',source,count=1)
    fd=os.dup(server.workspace.fd)
    try:
        for part in ('.zcode','workflows'):
            try:os.mkdir(part,0o700,dir_fd=fd)
            except FileExistsError:pass
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd)
            fd=child
        tmp='.'+uuid4().hex
        with os.fdopen(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd),'wb') as out:
            try:
                out.write(target.encode())
                out.flush()
                os.fsync(out.fileno())
                os.link(tmp,name+'.dwf.ts',src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
            finally:os.unlink(tmp,dir_fd=fd)
    except FileExistsError as exc:
        raise ModelError(409,'workflow_exists','项目已有同名工作流，请先重命名文件') from exc
    except OSError as exc:
        raise ModelError(409,'workflow_import_failed','无法写入当前项目工作流目录') from exc
    finally:os.close(fd)
    return dict(name=name)


def directory(runs):
    return Path(runs.lease.name).with_suffix('.workflows')


def journal(runs,key,sid=None):
    if not runs or not isinstance(key,str) or not re.fullmatch(r'[a-f0-9]{32}',key):return None
    path=directory(runs)/(key+'.json')
    try:
        row=json.loads(path.read_text())
    except (FileNotFoundError,ValueError):return None
    if not isinstance(row,dict) or row.get('runId')!=key:return None
    if not all(k in row for k in ('parentSessionId','status','scope','name','updatedAt','artifacts')):return None
    if sid is not None and row['parentSessionId']!=sid:return None
    if row['status']=='running' and key not in runs.workflows:
        row.update(status='stopped',stopReason='interrupted')
    return row


def owns_session(runs,sid,run_id=None):
    """Only the host's own runs should bypass a standalone CLI session."""
    if not runs or not isinstance(sid,str) or not sid:return False
    if run_id is not None:
        if not isinstance(run_id,str):return False
        with runs.lock:
            live=runs.workflows.get(run_id)
            if live:return live.sid==sid
        return journal(runs,run_id,sid) is not None
    if not re.fullmatch(r'[a-f0-9]{32}',sid):return False
    with runs.lock:
        if any(w.sid==sid for w in runs.workflows.values()):return True
    return any(journal(runs,p.stem,sid) for p in directory(runs).glob('*.json'))


def cancel_workflow(runs,sid,key):
    if not isinstance(key,str) or not key or not isinstance(sid,str) or not sid or not runs:
        raise ModelError(404,'workflow_not_found','未找到该会话的工作流')
    with runs.lock:
        live=runs.workflows.get(key)
        if live and live.sid==sid:
            if live.row['status']!='running' or live.cancel_requested.is_set():return False
            live.cancel_requested.set()
            current=live.current
            if current and not runs.rows[current]['done']:runs.cancel(current)
            return True
    if journal(runs,key,sid):return False
    raise ModelError(404,'workflow_not_found','未找到该会话的工作流')


def summaries(row):
    latest={item['id']:item for item in row['artifacts']}
    return sorted(latest.values(),key=lambda item:not item.get('primary'))


def merge_history(runs,result,p):
    if not runs:return result
    entries={s['runId']:s for s in result['runs']}
    limit=min(200,max(1,int(p.get('limit',50))))
    for path in directory(runs).glob('*.json'):
        row=journal(runs,path.stem)
        if not row or row.pop('scope')!=p.get('scope','project'):continue
        if p.get('name') and p['name']!=row['name']:continue
        row['artifacts']=summaries(row)
        entries[path.stem]=row
    return {**result,'runs':sorted(entries.values(),key=lambda r:r['updatedAt'],reverse=True)[:limit]}


class SavedRun:
    def __init__(self,runs,token,remote,params,inspection):
        self.runs=runs
        self.server=runs.server
        self.token=token
        self.remote=remote
        self.executor=params.get('executor')
        self.selection=params.get('selection') or {}
        self.sid=uuid4().hex
        self.key=uuid4().hex
        self.actors={}
        self.cancel_requested=threading.Event()
        self.current=None
        self.row=dict(name=params['name'],scope=params.get('scope','project'),runId=self.key,
                      parentSessionId=self.sid,toolCallId='launch-'+self.key,status='running',spentTokens=0,
                      createdAt=clock(),cwd=runs.workspace,args=params.get('args',{}),artifacts=[])

        display=dict(kind='create_workflow',ok=True,errorCount=0,diagnostics=[])
        if inspection.get('graph'):display['causalityGraph']=inspection['graph']
        self.launch=dict(name=self.row['name'],scope=self.row['scope'],toolCallId=self.row['toolCallId'],
                         runId=self.key,description=inspection['meta'].get('description','')[:500],display=display)
        if len(json.dumps(self.row['args']).encode())<=4096:self.launch['args']=self.row['args']

    def save(self):
        self.row['updatedAt']=clock()
        self.write(self.key+'.json',self.row)

    def write(self,filename,data):
        root=directory(self.runs)
        root.mkdir(exist_ok=True,mode=0o700)
        tmp=root/(uuid4().hex+'.tmp')
        try:
            with os.fdopen(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as stream:
                json.dump(data,stream,ensure_ascii=False)
            os.replace(tmp,root/filename)
        finally:tmp.unlink(missing_ok=True)

    def publish(self,event):
        record=event['record']
        record.setdefault('publishedAt',clock())
        rows=self.row['artifacts']
        self.write(f'{self.key}-{len(rows)}.artifact',event)
        summary={k:v for k,v in record.items() if k in ('id','title','version','contentType','kind','bytes')}
        if record.get('primary'):summary['primary']=True
        rows.append(dict(**summary,itemCount=0))

    def engine_event(self,frame):
        event=frame['event']
        if event['type']=='artifact-published':
            # file / markdown 的字节由驱动传入。看板的结构和条目由原引擎单独发出。
            record=event['artifact']
            if record['kind'] in ('chart','table','metrics','board'):
                self.publish(dict(record=record))
        elif event['type']=='report' and event.get('artifactId'):
            for index,entry in enumerate(self.row['artifacts']):
                if entry['id']!=event['artifactId']:continue
                path=directory(self.runs)/f'{self.key}-{index}.ndjson'
                instance=event['instance']
                item=dict(sequence=frame['sequence'],siteId=instance['siteId'],ordinal=instance['ordinal'],item=event['item'])
                with os.fdopen(os.open(path,os.O_WRONLY|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW,0o600),'a') as stream:
                    stream.write(json.dumps(item,ensure_ascii=False)+'\n')
                entry['itemCount']+=1
                break

    def submit(self,frame):
        who=frame.get('persona') or {}
        requested=who.get('model')
        model=self.selection['id']
        provider=self.selection['provider']
        if requested:
            prefix,sep,tail=requested.partition('/')
            if sep and prefix in ('oMLX','DeekSuck'):provider,model=prefix,tail
            else:model=requested
        actor=frame['actorId']
        history=self.actors.setdefault(actor,[dict(role='system',content=who['system'])] if who.get('system') else [])
        rid=uuid4().hex
        item=dict(requestId=rid,queueItemId=rid,task='workflow',provider=provider,model=model,sessionId=self.sid,
                  executor=self.executor,principal=self.runs._principal(self.token),remoteClient=self.remote,
                  effort=self.selection.get('effort'),text=frame['prompt'],
                  workflowStep=dict(runId=self.key,name=self.row['name'],actor=who.get('name') or actor,actorId=actor,
                                    stepId=frame['stepId'],**({'launch':self.launch} if self.launch else {})))
        self.runs._dispatch(item,account_token=self.token,role_history=history)
        self.launch=None
        with self.runs.lock:
            self.current=rid
            if self.cancel_requested.is_set() and not self.runs.rows[rid]['done']:
                self.runs.cancel(rid)

    def start(self,packet):
        with self.runs.lock:
            if self.runs.closed:raise ModelError(409,'closed','项目已关闭')
            self.runs.workflows[self.key]=self
        try:
            # 首次准入完成才通知中枢导航。后续轮次由服务持有，页面重载不重发请求。
            first=next((e for e in packet['events'] if e['type']=='model_request'),None)
            if first:self.submit(first)
            self.save()
            threading.Thread(target=self.drive,args=(packet,),daemon=True,name='natsum-workflow').start()
            return dict(sessionId=self.sid,runId=self.key,toolCallId=self.row['toolCallId'])
        except Exception:
            self.close()
            try:exchange(self.server,'cancel',runId=self.key)
            except ModelError:pass
            raise

    def close(self):
        self.token=None
        with self.runs.lock:
            self.runs.workflows.pop(self.key,None)
            self.runs.history_revision+=1
            self.runs.lock.notify_all()
        if self.row['status']=='completed':self.runs._drain(self.sid)

    def stop(self):
        self.row.update(status='stopped',stopReason='user')
        try:exchange(self.server,'cancel',runId=self.key)
        except ModelError:pass

    def drive(self,packet):
        pending=[]
        try:
            while True:
                settled=None
                for e in packet['events']:
                    require(e.get('runId')==self.key,'工作流事件归属不符')
                    if e['type']=='model_request':pending.append(e)
                    elif e['type']=='settlement':settled=e['settlement']
                    elif e['type']=='artifact':self.publish(e)
                    elif e['type']=='engine_event':self.engine_event(e)
                if self.cancel_requested.is_set() and not self.current:
                    self.stop()
                    return
                if settled:
                    self.row['status']={'completed':'completed','stopped':'stopped'}.get(settled['status'],'errored')
                    if not self.actors and self.row['status']=='completed':
                        value=settled.get('artifact')
                        text=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)
                        self.server.history.call(dict(op='append',sessionId=self.sid,expectedTurnCount=0,turn=dict(
                            id=self.key,text=self.row['name'],answer=text,started=self.row['createdAt'],ended=clock(),
                            state='completedSuccess',executor=self.executor,provider=self.selection.get('provider'),
                            model=self.selection.get('id'),workflowStep=dict(runId=self.key,name=self.row['name'],actor='workflow',stepId='result',launch=self.launch))))
                    return
                self.save()
                if not pending:
                    require(packet['pending'],'工作流没有结算事件')
                    packet=exchange(self.server,'poll',runId=self.key)
                    continue
                frame=pending.pop(0)
                if not self.current:
                    if self.cancel_requested.is_set():
                        self.stop()
                        return
                    self.submit(frame)
                with self.runs.lock:
                    row=self.runs.rows[self.current]
                    # Runs publishes the terminal turn before releasing its active model request.
                    self.runs.lock.wait_for(lambda:row['done'] and row.get('active') is None)
                    turn=row['turn']
                self.current=None
                if self.cancel_requested.is_set() or turn['state']=='completedInterrupted':
                    self.stop()
                    return
                if turn['state']!='completedSuccess' or not turn['answer'].strip():
                    packet=exchange(self.server,'reject',runId=self.key,requestId=frame['requestId'],error=turn.get('error') or '模型未返回结果')
                    continue
                self.row['spentTokens']+=int((turn.get('usage') or {}).get('total_tokens') or 0)
                self.actors[frame['actorId']].extend([dict(role='user',content=frame['prompt']),dict(role='assistant',content=turn['answer'])])
                packet=exchange(self.server,'resolve',runId=self.key,requestId=frame['requestId'],result={'text':turn['answer']})
        except Exception:
            self.row['status']='errored'
            try:exchange(self.server,'cancel',runId=self.key)
            except ModelError:pass
        finally:
            try:self.save()
            finally:self.close()
