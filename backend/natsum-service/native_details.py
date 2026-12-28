"""Local translations of session queries. All results are scoped to the owning workspace."""
import base64
from collections import Counter
import difflib
import hashlib
import json
import re
from pathlib import Path

from omlx import ModelError

WORKFLOW_READ=frozenset('conversationWorkflowRun'+suffix+'V4' for suffix in
    ('Events','Artifacts','ArtifactData','ArtifactRead','Workspace','NodeResult'))
DETAIL_METHODS=WORKFLOW_READ|{'readSessionDebug','conversationInputPredictionV4',
    'backgroundBashOutputV4','conversationFileChangesV4','conversationFileRewindPreviewV4'}
MAX_TEXT=512*1024


def check(flag,message='请求参数无效'):
    if not flag:raise ModelError(400,'invalid_detail',message)


def number(p,k,default,maximum,minimum=0):
    value=p.get(k,default)
    check(type(value) is int and minimum<=value<=maximum)
    return value


def as_text(value):
    if value is None:return ''
    return value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,separators=(',',':'))


def clip(text,limit):
    return text.encode()[:limit].decode(errors='ignore')


def debug(sid,rows):
    rounds=[];network=[];seen=set();hits=inputs=reported=0
    for row in rows:
        turn=row['turn']
        for f in row.get('frames',[]):
            if f.get('kind')!='usage' or f.get('source')!='model-relay':continue
            request=f.get('callId');state=f.get('callState')
            if not request or (request,state) in seen:continue
            seen.add((request,state))
            key=request+':'+str(state)
            stamp=int(f.get('measuredAt') or turn.get('started') or 0)
            net=dict(eventKey=key,traceId=turn['id'],recordedAt=stamp,requestId=request,
                statusType='model_request_'+('started' if state=='running' else 'completed' if state=='completed' else 'failed'),
                modelId=turn.get('model') or '',providerId=turn.get('provider') or '',
                requestHeaders={},responseHeaders={},requestHeaderCount=0,responseHeaderCount=0)
            network.append(net)
            if state=='running':continue
            duration=f.get('durationMs')
            if duration is not None:net['durationMs']=duration
            usage=f.get('usage') or {}
            fields={dest:usage[src] for src,dest in [('prompt_tokens','inputTokens'),('completion_tokens','outputTokens'),
                ('cached_tokens','cachedInputTokens'),('cache_creation_input_tokens','cachedWriteInputTokens'),
                ('total_tokens','totalTokens'),('reasoning_tokens','reasoningTokens')] if src in usage}
            total=fields.get('inputTokens');cached=fields.get('cachedInputTokens')
            ratio=None
            if total and cached is not None:
                reported+=1;hits+=cached;inputs+=total;ratio=cached/total
            rate=fields['outputTokens']*1000/duration if duration and 'outputTokens' in fields else None
            rounds.append(dict(eventKey=key,requestId=request,requestIndex=len(rounds),recordedAt=stamp,
                usage=fields,hitRate=ratio,generationDurationMs=duration,tokensPerSecond=rate))
    cache=dict(hitRateRequestCount=reported,totalInputTokens=inputs,totalCacheReadTokens=hits,
               hitRate=hits/inputs) if inputs else None
    return dict(sessionId=sid,rounds=rounds[-200:],networkEntries=network[-100:],cache=cache)


def prediction(turns,p):
    """Predict from repeated prompts in this session only. Never submit on behalf of the user."""
    draft=p.get('draft','')
    check(isinstance(draft,str) and len(draft)<=4000)
    result=dict(decision='suppress_no_context',candidates=[],topConfidence=0)
    if 'requestId' in p:
        check(isinstance(p['requestId'],str) and 0<len(p['requestId'])<=128)
        result['requestId']=p['requestId']
    freq=Counter()
    for t in turns[-100:]:
        s=(t.get('text') or '').strip()
        if t.get('state')!='completedSuccess' or len(s)>40 or '\n' in s or '\r' in s:continue
        if s and s!=draft and s.startswith(draft) and not s.startswith(('/', '!', '$')):freq[s]+=1
    if not freq:return result
    size=sum(freq.values())
    items=[dict(text=text,confidence=n/size) for text,n in freq.most_common(3)]
    confident=items[0]['confidence']>=.6 and (draft or freq[items[0]['text']]>=2)
    return {**result,'decision':'show' if confident else 'suppress_below_threshold',
            'candidates':items,'topConfidence':items[0]['confidence']}


def tool_input(tool):
    value=tool.get('input')
    if isinstance(value,str):
        try:value=json.loads(value)
        except ValueError:return {}
    return value if isinstance(value,dict) else {}


def bash_output(turns,p):
    wid=p.get('workId')
    check(isinstance(wid,str) and wid)
    for turn in reversed(turns):
        for tool in reversed(turn.get('tools') or []):
            name=str(tool.get('name','')).lower()
            if name not in ('bash','shell','commandexecution','exec_command','terminal','run_shell_command',
                            'shell_command','powershell','pwsh','mcp__natsum_shell__powershell'):continue
            args=tool_input(tool)
            result=tool.get('result')
            meta=result if isinstance(result,dict) else {}
            ids=[tool.get('id'),tool.get('workId'),args.get('workId'),meta.get('task_id'),meta.get('workId'),meta.get('backgroundTaskId')]
            if wid not in ids:continue
            output=as_text(meta.get('output',meta.get('stdout',result)))
            if not output and not tool.get('ended'):return {'kind':'unavailable','workId':wid,'code':'pending_output'}
            status={'succeeded':'completed','denied':'cancelled','failed':'failed','cancelled':'cancelled',
                    'timed_out':'timed_out','spawn_error':'spawn_error'}.get(tool.get('state'),'running')
            snippet=clip(output,8192)
            return dict(kind='output',workId=wid,status=status,output=snippet,truncated=snippet!=output,
                        outputPath=meta.get('outputPath') or 'natsum://runs/'+turn['id']+'/tools/'+tool['id'])
    return dict(kind='unavailable',workId=wid,code='work_not_found')


def file_at(workspace,path):
    if not isinstance(path,str) or not path or '\x00' in path:return None
    root=Path(workspace).resolve()
    target=root/path
    if target.is_symlink():return None
    location=target.resolve()
    if not location.is_relative_to(root):return None
    rel=location.relative_to(root)
    if any(part in ('.git','.ssh','.gnupg') for part in rel.parts):return None
    if not location.exists():return str(rel),None,None
    if not location.is_file() or location.stat().st_size>MAX_TEXT:return str(rel),None,'unsupported'
    with location.open('rb') as reader:raw=reader.read(MAX_TEXT+1)
    if len(raw)>MAX_TEXT or b'\x00' in raw:return str(rel),None,'unsupported'
    return str(rel),raw.decode(),hashlib.sha256(raw).hexdigest()


def hunks(before,after):
    result=[]
    for line in difflib.unified_diff(before.splitlines(True),after.splitlines(True),lineterm=''):
        match=re.match(r'^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@',line)
        if match:
            a,b,c,d=match.groups()
            result.append(dict(oldStart=int(a),oldLines=int(b or 1),newStart=int(c),newLines=int(d or 1),lines=[]))
        elif result:result[-1]['lines'].append(line.rstrip('\n'))
    return result


def observe_edit(workspace,row,frame):
    """Only observe explicitly named write tools. Don't scan the user's project."""
    if frame.get('kind')!='tool' or not frame.get('id'):return
    key=frame['id'];prior=next((t for t in row['turn'].get('tools',[]) if t.get('id')==key),{})
    name=frame.get('name')
    if name in (None,'native_tool'):name=prior.get('name','')
    if str(name).lower().replace('_','') not in {'applypatch','edit','write','writefile','editfile','multiedit','patch','filechange','replace'}:return
    args=tool_input(frame) or tool_input(prior)
    paths=[args.get(k) for k in ('path','filePath','file_path','filename','relativePath') if args.get(k)]
    patch=args.get('patch') or args.get('input') or frame.get('input')
    if isinstance(patch,str):paths+=re.findall(r'^\*\*\* (?:Update|Add|Delete) File: (.+)$',patch,re.M)
    if isinstance(args.get('changes'),dict):paths+=list(args['changes'])
    if isinstance(args.get('changes'),list):paths.extend(c.get('path') for c in args['changes'] if isinstance(c,dict))
    saved=row.setdefault('_pending_edits',{})
    if frame.get('state') in ('running','pending','pendingApproval'):
        for path in paths[:20]:
            if len(saved)>=64:break
            try:stamp=file_at(workspace,path)
            except (OSError,UnicodeError,ValueError,RuntimeError):continue
            if stamp:saved.setdefault((key,stamp[0]),stamp)
        return
    records=[]
    for item in [k for k in saved if k[0]==key]:
        path,before,old=saved.pop(item)
        if frame.get('state')!='succeeded':continue
        try:current=file_at(workspace,path)
        except (OSError,ValueError,UnicodeError,RuntimeError):continue
        if not current:continue
        _,after,new=current
        if old==new and old!='unsupported':continue
        changes=hunks(before or '',after or '') if 'unsupported' not in (old,new) else []
        records.append(dict(path=path,before=old,after=new,patches=changes))
    # Some ACP adapters only attach the input at settlement. In that case the
    # tool's own exact replacement plus its returned diff can prove the edit.
    if not records and frame.get('state')=='succeeded' and len(paths)==1:
        old=args.get('oldText',args.get('old_string'))
        new=args.get('newText',args.get('new_string'))
        if isinstance(old,str) and isinstance(new,str) and new and new!=old and len(new)+len(old)<=MAX_TEXT:
            try:
                current=file_at(workspace,paths[0])
                response=frame.get('result') or prior.get('result')
                blocks=json.loads(response) if isinstance(response,str) else response
                if current and current[1] and current[1].count(new)==1 and isinstance(blocks,list):
                    path,after,digest=current
                    before=after.replace(new,old,1)
                    patches=hunks(before,after)
                    delta=[s for h in patches for s in h['lines'] if s.startswith(('+','-'))]
                    for block in blocks:
                        if not isinstance(block,dict) or block.get('type')!='unified_diff':continue
                        if (Path(workspace)/block['path']).resolve()!=Path(workspace).resolve()/path:continue
                        lines=[s for s in block['diff'].splitlines()[2:] if s.startswith(('+','-'))]
                        if delta and delta==lines:
                            records.append(dict(path=path,before=hashlib.sha256(before.encode()).hexdigest(),
                                                after=digest,patches=patches))
                            break
            except (OSError,UnicodeError,ValueError,RuntimeError,KeyError,TypeError,AttributeError):pass
    if records:frame['observedEdits']=records


def file_summary(turn):
    data={}
    for tool in turn.get('tools') or []:
        for edit in tool.get('observedEdits') or []:
            path=edit['path']
            entry=data.setdefault(path,dict(path=path,additions=0,deletions=0,writeCount=0,toolNames=[],patches=[]))
            entry['writeCount']+=1
            if tool['name'] not in entry['toolNames']:entry['toolNames'].append(tool['name'])
            for patch in edit['patches']:
                entry['patches'].append(patch)
                for line in patch['lines']:
                    if line.startswith('+'):entry['additions']+=1
                    if line.startswith('-'):entry['deletions']+=1
    return dict(files=len(data),additions=sum(d['additions'] for d in data.values()),
                deletions=sum(d['deletions'] for d in data.values()),items=list(data.values()))


def preview(workspace,turns):
    from native_rewind import plan
    return plan(workspace,turns)[0]


def workflow_instance(value,site,n):
    prefix,_,ordinal=str(value or '').rpartition('@')
    if prefix and ordinal.isdigit() and len(ordinal)<12:return prefix,int(ordinal)
    return site,n


def step_runs(turns):
    groups={}
    for turn in turns:
        step=turn.get('workflowStep')
        if not isinstance(step,dict) or not isinstance(step.get('runId'),str) or not step['runId']:continue
        key=step['runId']
        run=groups.setdefault(key,dict(runId=key,name=str(step.get('name') or key)[:128],status='running',
            lastEventSequence=0,usage=dict(spentTokens=0,nodesUsed=0),actors=[],nodes=[]))
        index=len(run['nodes'])
        state=turn.get('state')
        status={'completedSuccess':'completed','completedInterrupted':'stopped','failed':'errored'}.get(state,'running')
        run['status']=status
        site='turn-'+str(index)
        site,ordinal=workflow_instance(step.get('stepId'),site,index)
        actor_site,actor_ordinal=workflow_instance(step.get('actorId'),site,index)
        node=dict(siteId=site,ordinal=ordinal,kind='ask',phase='executing' if status=='running' else 'settled',
                  actorSiteId=actor_site,actorOrdinal=actor_ordinal,instructionsHead=(turn.get('text') or '')[:240])
        if status!='running':node['outcome']={'completed':'ok','stopped':'cancelled','errored':'failed'}[status]
        run['nodes'].append(node)
        actor=next((r for r in run['actors'] if (r['siteId'],r['ordinal'])==(actor_site,actor_ordinal)),None)
        if actor is None:
            actor=dict(siteId=actor_site,ordinal=actor_ordinal,name=str(step.get('actor') or turn.get('executor') or 'agent')[:128])
            run['actors'].append(actor)
        actor['status']='running' if status=='running' else 'completed'
        run['usage']['spentTokens']+=int((turn.get('usage') or {}).get('total_tokens',0))
        run['usage']['nodesUsed']+=1
        run['lastEventSequence']+=1+len(turn.get('tools') or [])+int(status!='running')
    return list(groups.values())


def page(items,p,events=False):
    cursor=number(p,'afterSequence',0,2**53-1)
    limit=number(p,'limit',200,500,1)
    page=[];size=0;more=False
    for row in items:
        if row['sequence']<=cursor:continue
        size+=len(as_text(row).encode())
        if len(page)==limit or (page and size>1024*1024):more=True;break
        page.append(row)
    return {'events' if events else 'items':page,'hasMore':more}


def workflow(projection,sid,turns,method,p):
    key=p.get('runId')
    check(isinstance(key,str) and 0<len(key)<=128)
    steps=[t for t in turns if isinstance(t.get('workflowStep'),dict) and t['workflowStep'].get('runId')==key]
    from saved_workflows import directory,journal,engine_snapshot
    runs=getattr(getattr(projection,'server',None),'runs',None)
    saved=journal(runs,key,sid)
    checkpoint=engine_snapshot(runs,saved) if method in ('conversationWorkflowRunEventsV4',
        'conversationWorkflowRunWorkspaceV4','conversationWorkflowRunNodeResultV4') else None
    events=[];nodes=[];outputs={};artifacts={};versions={}
    def event(kind,data):
        raw=as_text(data)
        small=len(raw.encode())<=32768
        events.append(dict(sequence=len(events)+1,type=kind[:64],
             payload=data if small else {'preview':clip(raw,32000)},**({} if small else {'truncated':True})))
    def result(site,n,kind,name,status,value,started,ended,args):
        text=as_text(value);size=len(text.encode())
        node=dict(siteId=site,ordinal=n,kind=kind,op=name[:32],status=status,
                  createdAt=int(started or 0),updatedAt=int(ended or started or 0),summary={'resultBytes':size})
        if args:
            if len(as_text(args).encode())<4096:node['args']=[args]
            else:node['inputTruncated']=True
        if status=='failed':node['error']=dict(code='tool_failed',message=text[:2000] or '工具运行失败')
        nodes.append(node);outputs[(site,n)]=(node,value)
    def artifact(site,n,title,text,stamp):
        if not text:return
        if len(text.encode())>20*1024*1024:return
        raw=text.encode()
        try:value=json.loads(text)
        except (ValueError,RecursionError):value=None
        if isinstance(value,list):
            items=value;kind='table';mime='application/json'
        else:
            items=[value if isinstance(value,dict) else {'text':text}]
            kind='markdown';mime='text/markdown'
        ident=site+'-'+str(n)
        version=dict(version=1,bytes=len(raw),contentType=mime,publishedAt=int(stamp or 0))
        artifacts[ident]=(dict(id=ident,kind=kind,title=title[:120],contentType=mime,version=1,versions=[version],
                               itemCount=len(items)),items,raw,site,n)
    for i,t in enumerate(steps):
        step=t['workflowStep'];site='turn-'+str(i)
        title=str(step.get('name') or step.get('stepId') or key)
        event('step.started',{'turnId':t['id'],'siteId':site,'stepId':step.get('stepId'),'actor':step.get('actor')})
        for ordinal,tool in enumerate(t.get('tools') or []):
            name=str(tool.get('name') or 'tool')
            state=tool.get('state')
            status={'succeeded':'completed','failed':'failed','cancelled':'failed','denied':'failed'}.get(state,'running')
            event('tool.call',dict(siteId=site,ordinal=ordinal,toolCallId=tool.get('id'),name=name,status=status))
            read=name.lower() in ('read','read_file','glob','grep','ls','list','search')
            result(site,ordinal,'world-read' if read else 'world-run',name,status,tool.get('result'),
                   tool.get('started') or t['started'],tool.get('ended'),tool_input(tool))
        if t.get('ended'):
            event('step.settled',dict(turnId=t['id'],siteId=site,state=t['state'],usage=t.get('usage')))
            if not saved:artifact(site,i,title,t.get('answer') or '',t['ended'])
        if saved:
            ask_site,ask_ord=workflow_instance(step.get('stepId'),site,i)
            result(ask_site,ask_ord,'ask','ask','completed' if t['state']=='completedSuccess' else 'running' if not t.get('ended') else 'failed',
                   t.get('answer'),t['started'],t.get('ended'),t.get('text'))
    if saved:
        if checkpoint:
            # The Gloom event cursor belongs to the engine, not to chat turns.
            # A resumed ask keeps its original graph coordinate and appends
            # native events without renumbering any prior event.
            events.clear()
            times={}
            for record in checkpoint['events']:
                item=record['event']
                event(item['type'],item)
                instance=item.get('instance')
                if instance:
                    path=(instance['siteId'],instance['ordinal'])
                    stamp=record.get('timeCreated',saved['createdAt'])
                    times.setdefault(path,[stamp,stamp])[1]=stamp
            for entry in checkpoint['nodes']:
                site,n=entry['siteId'],entry['ordinal']
                kind=entry['kind']
                if kind not in ('world-read','world-run','ask'):continue
                detail=entry.get('input') or {}
                start,end=times.get((site,n),(saved['createdAt'],saved['updatedAt']))
                value=entry.get('result')
                result(site,n,kind,detail.get('op',kind),entry['status'],value,start,end,None)
                node=nodes[-1]
                if 'args' in detail:node['args']=detail['args'][:16]
                if detail.get('truncated'):node['inputTruncated']=True
                if entry.get('error'):
                    error=entry['error']
                    node['error']=dict(code=error.get('code','workflow_error')[:64],message=error.get('message','')[:2000])
                if isinstance(value,list):node['summary']['resultCount']=len(value)
                if isinstance(value,dict) and kind=='world-run':
                    if type(value.get('exitCode')) is int:node['summary']['exitCode']=value['exitCode']
                    for key_name in ('stdout','stderr'):
                        if isinstance(value.get(key_name),str):
                            node['summary'][key_name+'Bytes']=len(value[key_name].encode())
        # 直接启动只展示引擎发布的产物，角色回复保留在节点详情。
        for pos,entry in enumerate(saved['artifacts']):
            try:f=json.loads((directory(runs)/(key+'-'+str(pos)+'.artifact')).read_text())
            except (FileNotFoundError,ValueError):continue
            record=f['record']
            ident=record['id']
            raw=base64.b64decode(f['base64']) if 'base64' in f else f.get('text','').encode()
            if record['kind'] in ('file','markdown'):
                versions[ident,record['version']]=raw,record['contentType']
            history=artifacts[ident][0]['versions'] if ident in artifacts else []
            common={k:v for k,v in record.items() if k in ('title','description','spec','sourcePath','contentType','version')}
            if record.get('primary'):common['primary']=True
            history.append({**common,**{k:record[k] for k in ('bytes','uri','publishedAt') if k in record}})
            meta=dict(**common,id=ident,kind=record['kind'],versions=history,itemCount=entry.get('itemCount',0))
            artifacts[ident]=(meta,[],raw,ident,pos)
    if not steps:
        for row in projection._event_rows(sid):
            frame=json.loads(row['event_json']).get('data',{}).get('frame') or {}
            if frame.get('kind')!='native' or frame.get('method')!='session.event':continue
            evt=(frame.get('params') or {}).get('event') or {}
            data=evt.get('data')
            kind=evt.get('type','')
            if not isinstance(data,dict) or data.get('runId')!=key or not kind.startswith('tool-workflow/'):continue
            event(kind,data)
            if kind in ('tool-workflow/agent-start','tool-workflow/agent-end'):
                n=int(data.get('seq') or 0);site='dwf-dsh:'+str(n)
                start=(outputs.get((site,n)) or [{}])[0].get('createdAt')
                stamp=evt.get('timestamp') or data.get('timestamp') or 0
                if not isinstance(stamp,(int,float)):stamp=0
                value=data.get('result',data.get('output',data.get('answer')))
                if (site,n) in outputs:nodes.remove(outputs[(site,n)][0])
                status='running' if kind.endswith('start') else 'failed' if data.get('error') else 'completed'
                title=str(data.get('label') or site)
                result(site,n,'world-run','agent',status,value,start or stamp,stamp,None)
                artifact(site,n,title,as_text(value),stamp)
    if not events:raise ModelError(404,'workflow_not_found','该会话没有此工作流记录')
    if method=='conversationWorkflowRunEventsV4':return page(events,p,True)
    if method=='conversationWorkflowRunWorkspaceV4':
        # The strict workspace schema only admits real workspace operations.
        # Ask output is available through the node-result query and timeline.
        nodes=[node for node in nodes if node['kind'] in ('world-read','world-run')]
        return dict(nodes=nodes[:2000],truncated=len(nodes)>2000)
    if method=='conversationWorkflowRunNodeResultV4':
        site=p.get('siteId')
        check(isinstance(site,str))
        found=outputs.get((site,number(p,'ordinal',None,2**53-1)))
        if not found:raise ModelError(404,'workflow_node_missing','未找到该节点')
        node,value=found;text=as_text(value);size=len(text.encode())
        limit=number(p,'maxBytes',32768,32768,1)
        answer=dict(status=node['status'],truncated=size>limit,totalBytes=size)
        if value is not None:answer['result']=clip(text,limit) if size>limit else value
        if 'error' in node:answer['error']=node['error']
        return answer
    if method=='conversationWorkflowRunArtifactsV4':
        return {'artifacts':sorted((v[0] for v in artifacts.values()),key=lambda item:not item.get('primary'))}
    ident=p.get('artifactId')
    check(isinstance(ident,str))
    if ident not in artifacts:raise ModelError(404,'workflow_artifact_missing','未找到该产物')
    meta,items,raw,site,n=artifacts[ident]
    if method=='conversationWorkflowRunArtifactReadV4':
        if saved:
            version=number(p,'version',None,2**53-1,1)
            check((ident,version) in versions)
            raw,mime=versions[ident,version]
        else:
            check(p.get('version')==1)
            mime=meta['contentType']
        offset=number(p,'offset',None,len(raw));length=number(p,'limit',None,512*1024,1)
        end=min(offset+length,len(raw))
        return dict(dataBase64=base64.b64encode(raw[offset:end]).decode(),totalBytes=len(raw),
                    nextOffset=end if end<len(raw) else None,mediaType=mime)
    fields=p.get('fields',[])
    check(isinstance(fields,list) and len(fields)<=32 and all(isinstance(f,str) and 0<len(f)<=256 for f in fields))
    def records():
        if saved:
            if not meta['itemCount']:return
            with (directory(runs)/f'{key}-{n}.ndjson').open() as stream:
                for index,line in enumerate(stream):
                    if index>=meta['itemCount']:break
                    yield json.loads(line)
        else:
            for i,value in enumerate(items,1):
                yield dict(sequence=i,siteId=site,ordinal=n,item=value)
    def project():
        for item in records():
            value=item['item']
            if fields:
                del item['item']
                item['fields']={}
                for path in fields:
                    v=value
                    for part in path.split('.'):
                        if isinstance(v,dict) and part in v:v=v[part]
                        elif isinstance(v,list) and part.isdigit() and int(part)<len(v):v=v[int(part)]
                        else:break
                    else:
                        if len(as_text(v).encode())<=4096:item['fields'][path]=v
            yield item
    return page(project(),p)


def detail(service,method,p):
    sid=service._sid(p)
    projection=service.projection
    config,_,turns,rows=projection._facts(sid)
    if method=='readSessionDebug':return debug(sid,rows)
    if method=='conversationInputPredictionV4':return prediction(turns,p)
    if method=='backgroundBashOutputV4':return bash_output(turns,p)
    if method in WORKFLOW_READ:return workflow(projection,sid,turns,method,p)
    target=p.get('target')
    check(isinstance(target,dict) and type(target.get('rowId')) is int)
    revision=config.get('revision',projection._event_seq(sid))
    if p.get('baseLogEpoch',service.epoch)!=service.epoch or p.get('baseRevision',revision)!=revision:
        raise ModelError(409,'stale_revision','消息已更新，请重新读取')
    entity=target.get('entityId')
    selected=next((r for r in projection._conversation_rows(sid,turns) if r['rowId']==target['rowId']
                   and entity in (r['turnId'],r.get('toolCallId')) and entity),None)
    if not selected and p.get('localRow') is True:
        selected=next(({'turnId':turn['id']} for pos,turn in enumerate(turns)
                       if turn['id']==entity and target['rowId']==pos*10000+1),None)
    if not selected:raise ModelError(404,'turn_not_found','该会话找不到目标消息')
    index=next(i for i,t in enumerate(turns) if t['id']==selected['turnId'])
    if method=='conversationFileChangesV4':return file_summary(turns[index])
    return preview(service.server.workspace.root,turns[index:])
