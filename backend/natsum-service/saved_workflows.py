"""ZCode owns saved definitions. Gloom's DWF engine delegates model turns to Runs."""
from pathlib import Path
from uuid import uuid4
import json
import os
import host_fs as fs
import re
import threading
import time

from omlx import ModelError


def require(ok,message):
    if not ok:
        raise ModelError(400,'invalid_workflow',message)


def launch_permission(settings, source=None):
    """New sessions can inherit a narrower mode, never a broader default from the renderer."""
    from modes import limit_permission
    from preferences import default_permission, PERMISSION_PRESETS
    require(source is None or source in PERMISSION_PRESETS, '工作流权限无效')
    default = 'read-only' if settings.get('plugin.ui-permission-presets') is False else default_permission(settings)
    return limit_permission(default, source)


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
    fd=fs.dup(server.workspace.fd)
    try:
        for part in ('.zcode','workflows'):
            try:fs.mkdir(part,0o700,dir_fd=fd)
            except FileExistsError:pass
            child=fs.open(part,os.O_RDONLY|fs.O_DIRECTORY|fs.O_NOFOLLOW,dir_fd=fd)
            fs.close(fd)
            fd=child
        tmp='.'+uuid4().hex
        with os.fdopen(fs.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|fs.O_NOFOLLOW,0o600,dir_fd=fd),'wb') as out:
            try:
                out.write(target.encode())
                out.flush()
                os.fsync(out.fileno())
                fs.link(tmp,name+'.dwf.ts',src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
            finally:fs.unlink(tmp,dir_fd=fd)
    except FileExistsError as exc:
        raise ModelError(409,'workflow_exists','项目已有同名工作流，请先重命名文件') from exc
    except OSError as exc:
        raise ModelError(409,'workflow_import_failed','无法写入当前项目工作流目录') from exc
    finally:fs.close(fd)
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
    if row.get('cwd',runs.workspace)!=runs.workspace:return None
    if row['status']=='running' and key not in runs.workflows:
        row.update(status='stopped',stopReason='interrupted')
    return row


def session_journals(runs,sid,limit=8):
    """Find a workspace's runs even before a model turn exists.

    The workspace owner holds the exclusive journal lease. Index IDs and
    timestamps once on cold open, then update on atomic publication. Reread
    every matched ID so removal, status and session ownership stay authoritative.
    """
    if not runs or not getattr(runs,'lease',None) or not isinstance(sid,str) or not sid:return []
    with runs.lock:
        index=getattr(runs,'_workflow_index',None)
        if index is None:
            index={}
            for path in directory(runs).glob('*.json'):
                row=journal(runs,path.stem)
                if row and isinstance(row['parentSessionId'],str) and type(row['updatedAt']) in (int,float):
                    index.setdefault(row['parentSessionId'],{})[path.stem]=row['updatedAt']
            runs._workflow_index=index
        keys=sorted(index.get(sid,{}).items(),key=lambda pair:pair[1],reverse=True)
    result=[]
    for key,_ in keys:
        row=journal(runs,key,sid)
        if row:
            result.append(row)
            if len(result)>=limit:break
    return result[::-1]


def owns_session(runs,sid,run_id=None):
    """Only the host's own runs should bypass a standalone CLI session."""
    if not runs or not isinstance(sid,str) or not sid:return False
    if run_id is not None:
        if not isinstance(run_id,str):return False
        with runs.lock:
            live=runs.workflows.get(run_id)
            if live:return live.sid==sid
        return journal(runs,run_id,sid) is not None
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,256}',sid):return False
    with runs.lock:
        if any(w.sid==sid for w in runs.workflows.values()):return True
    return bool(session_journals(runs,sid,1))


def cancel_workflow(runs,sid,key):
    if not isinstance(key,str) or not key or not isinstance(sid,str) or not sid or not runs:
        raise ModelError(404,'workflow_not_found','未找到该会话的工作流')
    with runs.lock:
        live=runs.workflows.get(key)
        if live and live.sid==sid:
            if live.row['status']!='running' or live.cancel_requested.is_set():return False
            live.cancel_requested.set()
            current=set(live.inflight)
            if live.current:current.add(live.current)
            for rid in current:
                if rid in runs.rows and not runs.rows[rid]['done']:runs.cancel(rid)
            runs.lock.notify_all()
            return True
    if journal(runs,key,sid):return False
    raise ModelError(404,'workflow_not_found','未找到该会话的工作流')


def summaries(row):
    latest={item['id']:item for item in row['artifacts']}
    return sorted(latest.values(),key=lambda item:not item.get('primary'))


def recoverable(runs,row):
    if not row or row.get('status')!='stopped' or row.get('supersededBy') or row.get('unsafeToResume'):return False
    return all((directory(runs)/(row['runId']+suffix)).is_file() for suffix in ('.state','.engine'))


def engine_snapshot(runs,row):
    if not row:return None
    try:data=json.loads((directory(runs)/(row['runId']+'.engine')).read_text())
    except (FileNotFoundError,ValueError):return None
    record=data.get('run') if isinstance(data,dict) else None
    if (not isinstance(record,dict) or record.get('runId')!=row['runId'] or
            record.get('parentSessionId')!=row['parentSessionId']):return None
    return data


def merge_history(runs,result,p):
    if not runs:return result
    entries={s['runId']:s for s in result['runs']}
    limit=min(200,max(1,int(p.get('limit',50))))
    for path in directory(runs).glob('*.json'):
        row=journal(runs,path.stem)
        if not row or row.pop('scope')!=p.get('scope','project'):continue
        if p.get('name') and p['name']!=row['name']:continue
        row={k:row[k] for k in ('name','runId','parentSessionId','toolCallId','status','stopReason','spentTokens',
             'createdAt','updatedAt','cwd','args','artifacts','supersededBy','resumedFrom') if k in row}
        row['artifacts']=summaries(row)
        entries[path.stem]=row
    return {**result,'runs':sorted(entries.values(),key=lambda r:r['updatedAt'],reverse=True)[:limit]}


class SavedRun:
    def __init__(self,runs,token,remote,params,inspection,*,session_id=None):
        self.runs=runs
        self.server=runs.server
        self.token=token
        self.remote=remote
        self.executor=params.get('executor')
        self.selection={k:v for k,v in (params.get('selection') or {}).items() if k in ('id','provider','effort') and isinstance(v,str)}
        self.sid=session_id or uuid4().hex
        self.key=uuid4().hex
        self.actors={}
        self.cancel_requested=threading.Event()
        self.current=None
        self.inflight={}
        self.admitting={}
        self.resume_results={}
        self.state={}
        self.restore_key=None
        self.state_lock=threading.RLock()
        self.finished=threading.Event()
        self.row=dict(name=params['name'],scope=params.get('scope','project'),runId=self.key,
                      parentSessionId=self.sid,toolCallId='launch-'+self.key,status='running',spentTokens=0,
                      createdAt=clock(),cwd=runs.workspace,args=params.get('args',{}),artifacts=[])

        display=dict(kind='create_workflow',ok=True,errorCount=0,diagnostics=[])
        if inspection.get('graph'):display['causalityGraph']=inspection['graph']
        self.launch=dict(name=self.row['name'],scope=self.row['scope'],toolCallId=self.row['toolCallId'],
                         runId=self.key,description=inspection['meta'].get('description','')[:500],display=display)
        if len(json.dumps(self.row['args']).encode())<=4096:self.launch['args']=self.row['args']

    def save(self):
        with self.state_lock:
            self.row['updatedAt']=clock()
            if self.state:self.write(self.key+'.state',self.state)
            self.write(self.key+'.json',self.row)

    def write(self,filename,data):
        root=directory(self.runs)
        root.mkdir(exist_ok=True,mode=0o700)
        tmp=root/(uuid4().hex+'.tmp')
        try:
            with os.fdopen(fs.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as stream:
                json.dump(data,stream,ensure_ascii=False)
            os.replace(tmp,root/filename)
            if filename.endswith('.json') and data.get('parentSessionId')==self.sid:
                with self.runs.lock:
                    index=getattr(self.runs,'_workflow_index',None)
                    if index is not None:
                        index.setdefault(self.sid,{})[data['runId']]=data['updatedAt']
        finally:tmp.unlink(missing_ok=True)

    def request(self,op,**fields):
        # Deliberately separate from /workflow. The browser cannot name a journal
        # directory, provide an inherited checkpoint, or answer a managed ask.
        metadata=dict(root=str(directory(self.runs)),limit=self.row.get('maxConcurrency',1),
                      toolCallId=self.row['toolCallId'],name=self.row['name'],restore=self.restore_key,
                      resumedFrom=self.row.get('resumedFrom'))
        return exchange(self.server,'managed',managed=metadata,request=dict(op=op,runId=self.key,**fields))

    def launch_packet(self,params):
        root=directory(self.runs)
        root.mkdir(exist_ok=True,mode=0o700)
        require(not root.is_symlink(),'工作流存储目录无效')
        with self.runs.lock:
            if self.runs.closed:raise ModelError(409,'closed','项目已关闭')
            if (any(w.sid==self.sid for w in self.runs.workflows.values()) or
                any(r['sessionId']==self.sid and not r['done'] for r in self.runs.rows.values())):
                raise ModelError(409,'session_busy','当前会话正在运行')
            self.runs.workflows[self.key]=self
        try:
            self.state=dict(version=1,runId=self.key,sessionId=self.sid,workspace=self.runs.workspace,
                principal=self.runs._principal(self.token),selection=self.selection,executor=self.executor,
                digest=params['digest'],definition=params['definition'],arguments=params.get('arguments',{}),
                allowWorkspace=params.get('allowWorkspace') is True,allowCommands=params.get('allowCommands') is True,
                permission=params['permission'],pending={},settled=getattr(self,'recovered_turns',[]))
            return self.request('start',sessionId=self.sid,templateId='gloom-dwf-v1',
                **{key:params[key] for key in ('digest','definition','arguments','permission',
                   'workspaceRoot','allowWorkspace','allowCommands') if key in params})
        except Exception:
            self.close()
            raise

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
        self.row['lastEventSequence']=frame['sequence']
        instance=event.get('instance')
        if instance and event['type'].startswith('node-'):
            key=instance['siteId']+'@'+str(instance['ordinal'])
            graph=self.row.setdefault('graph',{})
            node=graph.get(key)
            if not node and len(graph)<1024 and event.get('kind') in ('ask','world-read','world-run'):
                node=graph[key]=dict(siteId=instance['siteId'],ordinal=instance['ordinal'],
                    kind='ask' if event['kind']=='ask' else 'world-read',phase='queued')
            if node:
                phase=event['type'][5:]
                if phase in ('queued','dispatched','executing','waiting','repairing','nudged','settled'):
                    node['phase']=phase
                    if phase!='settled':
                        node.pop('outcome',None)
                        node.pop('cached',None)
                if event.get('actor'):
                    node.update(actorSiteId=event['actor']['siteId'],actorOrdinal=event['actor']['ordinal'])
                for prop in ('phaseName','instructionsHead','outcome','cached'):
                    if event.get(prop):node[prop]=event[prop]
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
                with os.fdopen(fs.open(path,os.O_WRONLY|os.O_APPEND|os.O_CREAT|fs.O_NOFOLLOW,0o600),'a') as stream:
                    stream.write(json.dumps(item,ensure_ascii=False)+'\n')
                entry['itemCount']+=1
                break

    def submit(self,frame):
        from workflow_commands import actor_selection
        who=frame.get('persona') or {}
        selected=actor_selection(self.selection,who.get('model') or self.row.get('subagentModel'),
                                 self.runs.server.omlx,remote=self.remote)
        actor=frame['actorId']
        history=self.actors.setdefault(actor,[dict(role='system',content=who['system'])] if who.get('system') else [])
        rid=uuid4().hex
        item=dict(requestId=rid,queueItemId=rid,task='workflow',provider=selected['provider'],model=selected['id'],
                  sessionId=self.sid,executor=self.executor,principal=self.state['principal'],remoteClient=self.remote,
                  permissionCeiling=self.state['permission'],effort=selected.get('effort'),text=frame['prompt'],
                  workflowStep=dict(runId=self.key,name=self.row['name'],actor=who.get('name') or actor,actorId=actor,
                                    stepId=frame['stepId'],**({'launch':self.launch} if self.launch else {})))
        # Persist the exact turn before admission. A crash between SQL settlement
        # and engine acknowledgement can then recover its answer, never run it twice.
        with self.state_lock:
            self.state['pending'][rid]=dict(stepId=frame['stepId'],actorId=actor)
            self.save()
        with self.runs.lock:
            self.admitting[rid]=(threading.get_ident(),actor)
        try:
            self.runs._dispatch(item,account_token=self.token,role_history=history)
        finally:
            with self.runs.lock:self.admitting.pop(rid,None)
        self.launch=None
        with self.runs.lock:
            self.inflight[rid]=frame
            self.current=next(iter(self.inflight))
            if self.cancel_requested.is_set() and not self.runs.rows[rid]['done']:
                self.runs.cancel(rid)

    def start(self,packet):
        try:
            # Only a real, admitted first turn (or a model-free result) can be navigated to.
            first=next((e for e in packet['events'] if e['type']=='model_request'),None)
            if first and (first['actorId'],first['stepId']) not in self.resume_results:
                self.submit(first)
            self.save()
            threading.Thread(target=self.drive,args=(packet,),daemon=True,name='natsum-workflow').start()
            return dict(sessionId=self.sid,runId=self.key,toolCallId=self.row['toolCallId'])
        except Exception:
            self.abort()
            self.close()
            raise

    def close(self):
        self.token=None
        with self.runs.lock:
            if self.runs.workflows.get(self.key) is self:self.runs.workflows.pop(self.key,None)
            self.runs.history_revision+=1
            self.runs.lock.notify_all()
        self.finished.set()
        if self.row['status']=='completed':self.runs._drain(self.sid)

    def abort(self):
        with self.runs.lock:
            for rid in self.inflight:
                if not self.runs.rows[rid]['done']:self.runs.cancel(rid)
        try:self.request('cancel')
        except ModelError:pass

    def interrupted(self,turn):
        if turn.get('tools'):
            # A cancelled native turn may have committed tool effects without a
            # final answer. Re-entering that ask cannot be guaranteed safe.
            self.row['unsafeToResume']=True

    def resolve(self,rid,frame,turn):
        if turn['state']!='completedSuccess' or not turn['answer'].strip():
            self.interrupted(turn)
            packet=self.request('reject',requestId=frame['requestId'],error=turn.get('error') or '模型未返回结果')
        else:
            packet=self.request('resolve',requestId=frame['requestId'],result={'text':turn['answer']})
            self.row['spentTokens']+=int((turn.get('usage') or {}).get('total_tokens') or 0)
            self.actors[frame['actorId']].extend([dict(role='user',content=frame['prompt']),dict(role='assistant',content=turn['answer'])])
        with self.state_lock:
            self.state['pending'].pop(rid,None)
            self.state.setdefault('settled',[]).append(rid)
        return packet

    def finish(self,settled):
        status=settled['status']
        self.row['status']={'completed':'completed','stopped':'stopped'}.get(status,'errored')
        if status=='stopped':self.row['stopReason']=settled.get('reason','interrupted')
        if status=='completed' and self.launch:
            value=settled.get('artifact')
            # Keep an empty string distinguishable from a missing result. The
            # public history bridge cannot attest to a native terminal frame.
            text=value if isinstance(value,str) and value.strip() else json.dumps(value,ensure_ascii=False)
            # No ask was dispatched by this run. Retain the original workflow
            # card and its real final result even in an existing conversation.
            try:count=len(self.server.history.call(dict(op='load',sessionId=self.sid))['turns'])
            except ModelError as exc:
                if exc.status!=404 and exc.code not in ('SESSION_NOT_FOUND','session_not_found','NOT_FOUND'):raise
                count=0
            self.server.history.call(dict(op='append',sessionId=self.sid,expectedTurnCount=count,turn=dict(
                id=self.key,text=self.row['name'],answer=text,reasoning='',started=self.row['createdAt'],ended=clock(),
                state='completedSuccess',executor=self.executor,provider=self.selection.get('provider'),
                model=self.selection.get('id'),workflowStep=dict(runId=self.key,name=self.row['name'],actor='workflow',stepId='result',launch=self.launch))))

    def drive(self,packet):
        try:
            while True:
                settled=None
                recovered=[]
                for event in packet['events']:
                    require(event.get('runId')==self.key,'工作流事件归属不符')
                    kind=event['type']
                    if kind=='model_request':
                        existing=any(f['requestId']==event['requestId'] for f in self.inflight.values())
                        if existing or self.cancel_requested.is_set():continue
                        replay=self.resume_results.pop((event['actorId'],event['stepId']),None)
                        if replay:
                            recovered.append((replay[0],event,replay[1]))
                        else:self.submit(event)
                    elif kind=='settlement':settled=event['settlement']
                    elif kind=='artifact':self.publish(event)
                    elif kind=='engine_event':self.engine_event(event)
                    elif kind=='model_cancel':
                        for rid,frame in tuple(self.inflight.items()):
                            if event['requestId']==frame['requestId'] and not self.runs.rows[rid]['done']:
                                self.runs.cancel(rid)
                if self.cancel_requested.is_set() or settled:
                    if self.inflight:
                        with self.runs.lock:
                            for rid in self.inflight:
                                if not self.runs.rows[rid]['done']:self.runs.cancel(rid)
                            self.runs.lock.wait_for(lambda:all(self.runs.rows[rid].get('active') is None for rid in self.inflight))
                            for rid in self.inflight:
                                turn=self.runs.rows[rid]['turn']
                                if turn['state']!='completedSuccess':self.interrupted(turn)
                    if settled:self.finish(settled)
                    else:
                        self.row.update(status='stopped',stopReason='user')
                        self.abort()
                    return
                if packet['events']:self.save()
                if recovered:
                    packets=[self.resolve(*args) for args in recovered]
                    packet=dict(events=[evt for p in packets for evt in p['events']],pending=packets[-1]['pending'])
                    continue
                require(packet['pending'],'工作流没有结算事件')
                with self.runs.lock:
                    def ready():
                        return next((rid for rid in self.inflight if self.runs.rows[rid]['done']
                                     and self.runs.rows[rid].get('active') is None),None)
                    if self.inflight:
                        self.runs.lock.wait_for(lambda:ready() or self.cancel_requested.is_set(),timeout=.2)
                    rid=ready()
                    if rid:
                        frame=self.inflight.pop(rid)
                        self.current=next(iter(self.inflight),None)
                        turn=self.runs.rows[rid]['turn']
                if not rid:
                    packet=self.request('poll') if not self.cancel_requested.is_set() else dict(events=[],pending=True)
                elif turn['state']=='completedInterrupted':
                    self.interrupted(turn)
                    self.cancel_requested.set()
                    packet=dict(events=[],pending=True)
                else:packet=self.resolve(rid,frame,turn)
        except Exception as exc:
            self.row['status']='errored'
            self.row['error']=str(exc)[:500] if isinstance(exc,ModelError) else '工作流执行中断'
            self.abort()
        finally:
            try:self.save()
            finally:self.close()
