"""Opt-in real inference acceptance. No account, existing history, mock model or auto-download."""
from pathlib import Path
import http.client,json,os,socket,sys,tempfile,threading,time,uuid
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend/natsum-service'))
from service import Server,Workspace
from history import History
from model_services import LocalModelServices

def run(kernel):
    desktop=Path.home()/'Library/Application Support/Natsum'
    settings=desktop/'desktop.json'
    config=json.loads(settings.read_text())
    with tempfile.TemporaryDirectory(prefix='natsum-live-') as folder:
        data=Path(folder).resolve()
        work=data/'work'
        work.mkdir()
        marker=str(10000000+uuid.uuid4().int%90000000)
        attachment=os.environ.get('NATSUM_TEST_ATTACHMENT')=='1'
        if not attachment:(work/'proof.txt').write_text(marker)
        os.environ.update(NATSUM_SERVICES_CONFIG=str(settings),NATSUM_DATA_ROOT=str(data))
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port=sock.getsockname()[1]
        origin='http://127.0.0.1:'+str(port)
        def post(action,params,stream=False):
            conn=http.client.HTTPConnection('127.0.0.1',port,timeout=180)
            conn.request('POST','/v1/natsum/'+action,json.dumps(params),{'Origin':origin,'Content-Type':'application/json','X-Natsum-Intent':'1'})
            resp=conn.getresponse()
            if resp.status!=200:
                error=json.loads(resp.read()).get('error',{})
                raise RuntimeError((action,resp.status,error.get('code'),str(error.get('message'))[:130]))
            if stream:return resp
            return json.load(resp)['value']
        ws=Workspace(str(work))
        model=LocalModelServices(config.get('omlxPort',8000),config['omlxSettings'],config['modelCatalog'],config['modelPolicy'])
        action=os.getenv('NATSUM_TEST_LIVE_COMMAND')
        renderer=os.environ.get('NATSUM_LIVE_TOPIC_DIST') if action in ('knowledge-topic','knowledge-novel') else None
        if action=='knowledge-novel' and not renderer and os.getenv('NATSUM_NOVEL_REPORT'):
            dist=Path(__file__).resolve().parents[1]/'frontend/gloom-app/natsum-web-dist'
            if (dist/'natsum.html').is_file():renderer=str(dist)
        frontend=Workspace(str(Path(renderer).resolve(strict=True))) if renderer else None
        server=Server(port,ws,origin,omlx=model,frontend=frontend)
        server.data_root=str(data)
        server.history=History(str(data/'natsum.sqlite'),str(work),None)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        old_temp=tempfile.tempdir
        if attachment:tempfile.tempdir=str(data)
        try:
            models=[m for m in post('models',{})['models'] if m.get('loaded') and m['provider']=='oMLX']
            if len(models)!=1:raise RuntimeError('select one resident model before this opt-in test')
            current=models[0]
            sid=uuid.uuid4().hex
            rid=uuid.uuid4().hex
            if action:=os.getenv('NATSUM_TEST_LIVE_COMMAND'):
                from live_kernel_commands import exercise
                return exercise(action,server,post,sid,kernel,current,work,marker)
            if os.getenv('NATSUM_TEST_CHAT_SWITCH')=='1':
                # 只将隔离服务地址及合成会话参数交给真实 Web 客户端。
                import subprocess
                subprocess.run(['node',str(ROOT/'tests/live-chat-switch.mjs'),origin,kernel,marker],cwd=ROOT,check=True,timeout=240)
                return
            verify_context=os.environ.get('NATSUM_TEST_CONTEXT')=='1' and kernel!='zcode'
            preset=os.getenv("NATSUM_TEST_PRESET")
            if preset:
                assert kernel=='dsh'
                post('modes',dict(op='preset',sessionId=sid,value=preset))
            if os.getenv('NATSUM_TEST_COMMANDS')=='1':
                pick=dict(providerId=current['provider'],modelId=current['id'],options=dict(reasoningLevel=current['defaultEffort']))
                catalog=post('gloom',dict(service='session',method='readWorkspacePresentation',executor=kernel,
                    args=[dict(sessionId=sid,workspacePath=str(work),selection=pick)]))
                names=[row['name'] for row in catalog['slashCommands']]
                print('catalog',kernel,len(names),[n for n in names if os.getenv('NATSUM_TEST_COMMAND_NAMES')=='1' or n in ('compact','goal','plan')])
                assert names and all(names)
                return
            def allow_proof_read(question):
                native=question.get('native') or {}
                info=native.get('preview') or {}
                args=info.get('rawInput') or info.get('input') or {}
                path=args.get('filePath') or args.get('path') or args.get('file_path')
                if not path and len(info.get('locations',[]))==1:path=info['locations'][0].get('path')
                allowed=native.get('name')=='read' and path and (work/path).resolve()==work/'proof.txt'
                choice=next((o.get('id') for q in question['questions'] if q.get('id')=='decision'
                             for o in q.get('options',[]) if o.get('id') in ('once','accept','allow_once')),None)
                assert allowed and choice,(str(info)[:450],path)
                return choice
            if os.getenv('NATSUM_TEST_SESSION_GOAL')=='1':
                assert kernel in ('zcode','codex','claude','opencode')
                selection=dict(providerId=current['provider'],modelId=current['id'],options=dict(reasoningLevel=current['defaultEffort']))
                post('modes',{'op':'permission','value':'read-only','sessionId':sid})
                def goal(action,**kw):
                    return post('gloom',dict(service='agent',method='goalSession',executor=kernel,args=[dict(
                        sessionId=sid,selection=selection,action=action,inputId=uuid.uuid4().hex,**kw)]))
                objective='只读取工作目录下 proof.txt，最终仅回复文件内的八位数字，禁止修改或联网。'
                if kernel=='codex':objective+='核对无误后用 update_goal 标记完成。'
                if kernel=='opencode':objective+='只调用 read，路径为 '+str(work/'proof.txt')+'。'
                start=time.monotonic()
                response=goal('set',objective=objective,**({'tokenBudget':80000} if kernel=='codex' else {}))
                assert response['startedTurn'] is True
                read=goal('show')['snapshot']['projection'].get('target') or {}
                print('goal created',kernel,read.get('status'),read.get('objective')==objective,flush=True)
                assert read.get('objective')==objective or (kernel=='claude' and not read),repr(read.get('objective'))[:180]
                last=''
                responded=set()
                for _ in range(280):
                    snap=post('runs',dict(op='snapshot',sessionId=sid))
                    rows=snap['runs']
                    for question in snap.get('pendingQuestions') or []:
                        if question['id'] in responded:continue
                        choice=allow_proof_read(question)
                        post('question',dict(id=question['id'],requestId=next(r['id'] for r in rows if r['state']=='running'),
                            answers={'decision':choice}))
                        responded.add(question['id'])
                    assert not snap['pendingApprovals']
                    state=[(r['state'],[t['name'] for t in r.get('tools',[])],marker in r['answer']) for r in rows]
                    if state!=last:print('goal turns',kernel,state,flush=True);last=state
                    if rows and all(r['state']!='running' and not r.get('backgroundActive') for r in rows):
                        result=goal('show')['snapshot']['projection'].get('target') or {}
                        if result.get('status')!='active':break
                    time.sleep(.5)
                else:
                    if kernel!='claude':goal('pause')
                    raise AssertionError('goal did not settle')
                print('goal completed',kernel,result.get('status'),round(time.monotonic()-start,1))
                assert all(r['state']=='completedSuccess' for r in rows),[r.get('error') for r in rows]
                assert any(marker in r['answer'] for r in rows)
                if kernel=='claude' and not result:
                    # Successful completion and explicit clear have different native markers.
                    projection=goal('show')['snapshot']['projection']
                    assert not projection.get('target')
                    assert projection.get('lastTarget',{}).get('status')=='complete',projection.get('lastTarget',{}).get('reason')
                    assert projection['lastTarget']['objective']==objective
                    return
                assert result.get('status') in ('complete','verified'),result.get('status')
                assert not goal('clear',expectedTargetId=result['targetId'])['snapshot']['projection'].get('target')
                assert not goal('show')['snapshot']['projection'].get('target')
                return
            if os.getenv('NATSUM_TEST_V4_GOAL')=='1':
                selection=dict(providerId=current['provider'],modelId=current['id'],options=dict(reasoningLevel=current['defaultEffort']))
                def rpc(service,method,arg):
                    return post('gloom',dict(service=service,method=method,executor=kernel,args=[dict(workspacePath=str(work),**arg)]))
                if kernel=='zcode':
                    begin=uuid.uuid4().hex
                    legacy=os.environ.get('NATSUM_TEST_V4_LEGACY')=='1'
                    draft=legacy or os.environ.get('NATSUM_TEST_V4_DRAFT')=='1'
                    if legacy:
                        reply=rpc('agent','createSession',dict(sessionId=sid,model=selection,mode='guarded',persistence='immediate'))
                        assert reply['session']['sessionId']==sid and not reply['messages']
                    else:
                        create=dict(config=dict(provider='oMLX',model=current['id'],mode='guarded')) if draft else dict(
                            firstInput=dict(text='只回答 Ready。',modelSelection=selection,mode='guarded'))
                        reply=rpc('agent','sendConversationCommandV4',dict(envelope=dict(
                            workspace=dict(workspacePath=str(work),workspaceKey=str(work)),clientId='natsum-fixture',commandId=begin,
                            sessionId=None,issuedAt=int(time.time()*1000),type='createSession',
                            payload=dict(workspaceId=str(work),sessionId=sid,**create))))
                        assert reply['status']=='accepted',str(reply)[:180]
                    for _ in range(160):
                        if draft:break
                        rows=post('runs',dict(op='snapshot',sessionId=sid))['runs']
                        if rows and rows[-1]['state']=='completedSuccess':break
                        time.sleep(.25)
                    else:raise AssertionError('ZCode first turn')
                else:rpc('session','createSession',dict(sessionId=sid,model=selection,persistence='immediate'))
                def command(name,command_id,**payload):
                    envelope=dict(workspace=dict(workspacePath=str(work),workspaceKey=str(work)),clientId='natsum-fixture',
                        sessionId=sid,commandId=command_id,issuedAt=int(time.time()*1000),type=name,payload=payload)
                    if name in ('pauseGoal','resumeGoal'):
                        svc=server.native_services
                        snapshot=svc.projection.conversation_snapshot(sid,svc.epoch)
                        envelope.update(baseRevision=snapshot['revision'],baseLogEpoch=snapshot['logEpoch'])
                    return rpc('agent','sendConversationCommandV4',dict(envelope=envelope) if kernel=='zcode' else dict(sessionId=sid,envelope=envelope))
                objective='/goal 只读取工作目录下 proof.txt，最终仅回复文件内的八位数字。'
                for expected in ('accepted','duplicate'):
                    reply=command('sendGoalCommand',rid,text=objective,modelSelection=selection)
                    print('V4',kernel,reply['status'],flush=True)
                    assert reply['status']==expected,str(reply)[:450]
                responded=set()
                for _ in range(280):
                    info=post('runs',dict(op='snapshot',sessionId=sid))
                    runs=info['runs']
                    for q in info.get('pendingQuestions') or []:
                        if q['id'] in responded:continue
                        choice=allow_proof_read(q)
                        for name,fields in [('snoozeInteractionAutoResolution',{}),('resolveInteraction',dict(answer=dict(optionId=choice)))]:
                            reply=command(name,uuid.uuid4().hex,interactionId=q['id'],**fields)
                            assert reply['status']=='accepted',str(reply)[:450]
                        responded.add(q['id'])
                    if runs and all(r.get('state')!='running' and not r.get('backgroundActive') for r in runs) and (kernel!='zcode' or draft or len(runs)>1):break
                    time.sleep(.4)
                else:raise AssertionError('V4 goal did not settle')
                assert runs and any(marker in r.get('answer','') and r['state']=='completedSuccess' for r in runs),[(r['state'],r.get('error')) for r in runs]
                if kernel=='zcode':
                    key=dict(sessionId=sid,commandId=rid)
                    receipt=rpc('agent','queryConversationCommandsV4',dict(commands=[key]))['results'][0]
                    assert receipt['key']==key and receipt['result']['status']=='accepted'
                    assert rpc('agent','queryCommandResult',dict(key=key))==receipt['result']
                    assert not any(tool.get('id')=='undefined' or tool.get('state')=='running'
                                   for run in runs for tool in run.get('tools',[]))
                if kernel in ('codex','claude','opencode'):
                    projection=rpc('agent','goalSession',dict(sessionId=sid,action='show',selection=selection))['snapshot']['projection']
                    target=projection.get('target') or {}
                    assert target.get('objective')==objective[6:] or (kernel=='claude' and not target)
                    if target:rpc('agent','goalSession',dict(sessionId=sid,action='clear',selection=selection,expectedTargetId=target['targetId']))
                if kernel in ('pi','loop'):
                    assert len(runs)==1 and runs[0]['id']==rid
                    for action,phase in [('pauseGoal','paused'),('resumeGoal','active')]:
                        assert command(action,uuid.uuid4().hex)['status']=='accepted'
                        assert post('modes',dict(op='get',sessionId=sid))['goal']['phase']==phase
                print('verified goal',kernel,len(runs))
                return
            if os.getenv('NATSUM_TEST_DSH_GOAL')=='1':
                assert kernel=='dsh'
                selection=dict(providerId=current['provider'],modelId=current['id'],options=dict(reasoningLevel=current['defaultEffort']))
                def remote(api,**fields):
                    return post('gloom',dict(service='nativeRemote',method=api,executor=kernel,args=[dict(sessionId=sid,selection=selection,**fields)]))
                desc=remote('describe')
                ns=desc['nativeSessionId']
                def goal(method,**fields):
                    response=remote('invoke',namespace='goals',method=method,args=dict(agentId=ns,**fields))
                    assert response['ok'],response.get('error')
                    return response.get('value')
                objective='只读取 proof.txt 后报告其中的数字，不使用其他工具。第一轮先读取文件，第二轮核对数字并报告。'
                item=goal('create',request=dict(objective=objective,maxGoalRounds=2))
                print('goal shape',list(item),item.get('phase'))
                deadline=time.monotonic()+110
                while time.monotonic()<deadline:
                    state=post('runs',dict(op='snapshot',sessionId=sid))
                    if state['pendingApprovals'] or state['pendingQuestions']:raise RuntimeError('unexpected interaction')
                    item=goal('get')
                    if item['phase']!='active' and all(t['state']!='running' for t in state['runs']):break
                    time.sleep(.75)
                print('settled',item['phase'],item.get('roundsStarted'),[(t['state'],marker in t.get('answer','')) for t in state['runs']])
                activity=post('runs',dict(op='activity',sessionId=sid))
                assert not any('<goal_round>' in t['text'] for t in state['runs'])
                assert activity['nativeGoal']['objective']==objective
                assert activity['nativeGoal']['status']==('verified' if item['phase']=='complete' else 'paused')
                assert item['phase']!='active' and any(marker in t.get('answer','') for t in state['runs'])
                assert 1<=len(state['runs'])<=2
                goal('clear',ref=dict(id=item['id'],revision=item['revision']))
                return
            if os.getenv("NATSUM_TEST_IDLE")=="1":
                def idle(method,*args):
                    return post('gloom',dict(service='offPeakTask',method=method,args=list(args),executor=kernel))
                assert idle('getCodingPlanSupport')['supported'] and idle('getTakeNumberAvailability')['canTakeNumber']
                assert not idle('list')
                def create():
                    return idle('createTask',dict(title='proof',prompt='Read proof.txt',workspacePath=str(work),
                        permissionMode='guarded',modelSelection=dict(providerId='oMLX',modelId=current['id'],
                        options=dict(reasoningLevel=current['defaultEffort']))))['task']['offPeakTaskId']
                cancelled=create()
                assert idle('cancelTask',cancelled)['status']=='cancelled'
                idle('deleteTask',cancelled)
                ident=create()
                assert idle('pauseTask',ident)['status']=='paused'
                assert idle('updateTask',ident,dict(title='changed',prompt='请用原生 read 工具直接读取文件 '+str(work/'proof.txt')+'，只回复文件中的数字。禁止运行命令、写入或联网。'))['title']=='changed'
                assert idle('continueTask',ident)['status']=='queued'
                responded=set()
                for _ in range(300):
                    task=idle('get',ident)
                    if task.get('sessionId') and task['status']=='running':
                        state=post('runs',dict(op='snapshot',sessionId=task['sessionId']))
                        for question in state.get('pendingQuestions') or []:
                            if question['id'] in responded:continue
                            native=question.get('native') or {}
                            info=native.get('preview') or {}
                            args=info.get('rawInput') or info.get('input') or {}
                            path=args.get('filePath') or args.get('path') or args.get('file_path')
                            if not path and len(info.get('locations',[]))==1:path=info['locations'][0].get('path')
                            allowed=native.get('name')=='read' and path and (work/path).resolve()==work/'proof.txt'
                            if native.get('name')=='glob' and args.get('pattern') in ('proof.txt','**/proof.txt','*.txt'):
                                allowed=not path or (work/path).resolve()==work
                            print('idle permission',native.get('name'),list(info)[:12],bool(allowed),flush=True)
                            request_id=next(r['id'] for r in state['runs'] if r['state']=='running')
                            choice=next((o.get('id') for q in question['questions'] if q.get('id')=='decision'
                                         for o in q.get('options',[]) if o.get('id') in ('once','accept','allow_once')),None)
                            post('question',dict(id=question['id'],requestId=request_id,**(
                                {'answers':{'decision':choice}} if allowed and choice else {'cancelled':True})))
                            responded.add(question['id'])
                        for f in state.get('pendingApprovals') or []:
                            if f.get('name','').lower()=='read' and 'proof.txt' in f.get('preview',''):
                                post('approval',dict(id=f['id'],requestId=f['requestId'],allow=True))
                    if task['status'] not in ('queued','running'):break
                    time.sleep(.4)
                assert task['status']=='completed',task.get('failureReason',task['status'])
                turns=server.history.call({'op':'load','sessionId':task['sessionId']})['turns']
                assert len(turns)==1 and marker in turns[0]['answer'] and turns[0]['executor']==kernel
                assert idle('deleteHistory',ident)['historyDeletedAt']
                idle('deleteTask',ident)
                assert not idle('list')
                print('real idle dispatch',kernel,'11 operations, saved proof verified',flush=True)
                return
            def observe(method,event):
                params={'id':rid+event,'service':'agent','event':event,'arg':{'sessionId':sid}}
                return post('gloom',dict(service='events',method=method,args=[params],executor=kernel))
            events=['onDynamicContextCompositionChanged','onDynamicModelRequestMetrics']
            if verify_context:
                for name in events:observe('subscribe',name)
            edit=os.environ.get('NATSUM_TEST_EDIT')=='1'
            mode=post('modes',{'op':'permission','sessionId':sid,'value':'workspace-write' if edit or os.getenv('NATSUM_TEST_TEAM')=='1' else 'read-only'})
            prompt='工作目录下有一个 proof.txt。请用文件读取工具读取它。最后只回复文件内容，不要执行命令、修改文件或使用网络。'
            plan=os.getenv('NATSUM_TEST_PLAN')=='1'
            reviewed=False
            if plan:
                assert kernel!='pi' and not edit
                mode=post('modes',{'op':'plan','active':True,'sessionId':sid})
                assert mode['plan']['active']
                prompt='请先用工具只读 proof.txt，回复其中的数字和一句简短的后续检查计划，不要执行任何改动。'
                if os.getenv('NATSUM_TEST_PLAN_REVIEW')=='1':
                    prompt='请仅用文件读取工具读取 proof.txt，调用原生退出计划工具提交计划审批。计划正文仅写“确认 proof.txt 的值为（填入实际的八位数字），无需更改”。批准后只回复该数字。全程禁止任何修改、执行命令或联网。'
            team=os.environ.get('NATSUM_TEST_TEAM')=='1'
            if team:
                mode=post('modes',{'op':'team','enabled':True,'sessionId':sid})
                assert mode['teamEnabled']
                prompt='使用原生子代理工具只创建一名子代理。子代理只需读取文件 '+str(work/'proof.txt')+'，然后把文件中的八位数字返回给你。等待子代理回复，再向我直接回复该八位数字。父代理不要自己读文件。全程只读，禁止联网、写入或执行命令。'
            chain=int(os.environ.get('NATSUM_TEST_CHAIN','0'))
            if chain:
                assert 2<=chain<=80 and not edit and not attachment
                paths=['proof.txt']+[uuid.uuid4().hex[:12]+'.txt' for _ in range(chain-1)]
                for i,name in enumerate(paths):
                    content='下一份文件 '+paths[i+1] if i+1<chain else '终点校验值 '+marker
                    (work/name).write_text(content)
                prompt=f'请从 proof.txt 开始按文件内容逐一读取这条链，共 {chain} 份文件。必须使用原生 read 工具，每次读一份，直到找到终点校验值，最后只回复校验值。不要使用命令或脚本，禁止写入或联网。'
            if attachment:
                import base64,hashlib
                def file_rpc(method,**kw):
                    return post('gloom',dict(service='agent',method=method,args=[dict(sessionId=sid,uploadId='natsum-wire:'+rid,**kw)],executor=kernel))
                raw=marker.encode()
                file_rpc('attachmentBeginV4',fileName='proof.txt',mime='application/octet-stream',totalBytes=len(raw),totalChunks=2,checksum='sha256:'+hashlib.sha256(raw).hexdigest())
                for i,part in enumerate((raw[:4],raw[4:])):
                    file_rpc('attachmentChunkV4',chunkIndex=i,dataBase64=base64.b64encode(part).decode())
                ref=file_rpc('attachmentCommitV4')['ref']
                prompt='请用原生文件工具读取本轮附件1的本机只读副本，回复文件里的数字。不要执行命令。'
            if edit:
                (work/'calc.py').write_text('def twice(n):\n    return n + 2\n')
                prompt='只修改当前工作目录下的 calc.py。把 twice 函数的 return n + 2 修复为 return n * 2。只用文件读写工具，不要联网，不要执行命令。完成后回复“完成”。'
            req=dict(requestId=rid,sessionId=sid,modeRevision=mode['revision'],executor=kernel,task='chat',provider=current['provider'],model=current['id'],effort=current['defaultEffort'],messages=[dict(role='user',content=prompt)],clientTurn=dict(text=prompt,started=int(time.time()*1000)))
            details=os.environ.get('NATSUM_TEST_DETAILS')=='1' and kernel!='zcode'
            if details:
                req['clientTurn']['workflowStep']=dict(runId=rid,name='Acceptance',actor=kernel,stepId='proof')
            if attachment:req['clientTurn']['textAttachments']=[dict(ref=ref,stagedRef=ref)]
            start=time.monotonic()
            with post('chat',req,True) as response:
                assert response.getheader('X-Natsum-Run-Owner')=='server'
                actual=response.getheader('X-Natsum-Executor')
                assert actual==kernel,actual
                initial=json.loads(response.readline())
                seq=initial.get('sequence',0)
            if attachment:file_rpc('attachmentAbortV4')
            print('disconnected',kernel,current['id'],seq,flush=True)
            queued=not edit and os.environ.get('NATSUM_TEST_QUEUE')=='1'
            rounds=int(os.environ.get('NATSUM_TEST_ROUNDS','1'))
            if rounds>1:
                assert 2<=rounds<=50 and not edit and not attachment and not queued
                tasks=[(rid,marker)]
                for index in range(1,rounds):
                    nonce=str(10000000+uuid.uuid4().int%90000000)
                    filename='part-%02d.txt'%index
                    (work/filename).write_text(nonce)
                    another=uuid.uuid4().hex
                    tasks.append((another,nonce))
                    instruction=f'第 {index+1} 步，请用原生文件读取工具读当前目录 {filename}，只回复该文件中的数字。不要修改文件或联网。'
                    post('runs',dict(op='enqueue',sessionId=sid,item=dict(requestId=another,text=instruction,
                        provider=current['provider'],model=current['id'],effort=current['defaultEffort'],executor=kernel,task='chat')))
            if queued:
                followup=uuid.uuid4().hex
                post('runs',dict(op='enqueue',sessionId=sid,item=dict(requestId=followup,text='请直接重复上一条回复的数字，不使用任何工具。',provider=current['provider'],model=current['id'],effort=current['defaultEffort'],executor=kernel,task='chat')))
            time.sleep(2)
            done=None
            tools=set()
            with post('runs',dict(op='events',requestId=rid,after=seq),True) as resumed:
                for line in resumed:
                    f=json.loads(line)
                    if f['kind']=='tool':
                        tools.add(f.get('name',''))
                        print('tool',f.get('name'),f.get('state'),flush=True)
                        if team and f.get('state')=='failed':print('team error',str(f.get('result',''))[:158],flush=True)
                    if f['kind']=='approval':
                        print('approval',f.get('name'),flush=True)
                        read=f.get('name','').lower()=='read' and 'proof.txt' in str(f.get('preview',''))
                        try:args=json.loads(f.get('preview',''))
                        except (ValueError,TypeError):args={}
                        path=args.get('path') if isinstance(args,dict) else None
                        write=edit and f.get('name','').lower() in ('edit','write') and isinstance(path,str) and (work/path).resolve()==work/'calc.py'
                        post('approval',dict(id=f['id'],requestId=rid,allow=read or write))
                    if f['kind']=='question':
                        native=f.get('native') or {}
                        preview=native.get('preview') or {}
                        print('question',native.get('name'),list(preview)[:12],flush=True)
                        review=next((q for q in f['questions'] if (q.get('intent') or {}).get('kind')=='plan-review'),None)
                        if review and plan:
                            detail=review.get('detail') or ''
                            approved=marker in detail and 'proof.txt' in detail and len(detail)<4096
                            print('plan review',kernel,'has expected proof:',approved,flush=True)
                            if approved:
                                assert any(o.get('id')==review['intent']['approve'] for o in review['options'])
                                post('question',dict(id=f['id'],requestId=rid,answers={review['id']:review['intent']['approve']}))
                                reviewed=True
                            else:post('question',dict(id=f['id'],requestId=rid,cancelled=True))
                            continue
                        raw=preview.get('rawInput') or (native.get('tool_call') or {}).get('raw_input') or {}
                        path=raw.get('filePath') or raw.get('path') or raw.get('file_path')
                        if not path and len(preview.get('locations',[]))==1:path=preview['locations'][0].get('path')
                        if edit and not path:
                            for entry in [preview,preview.get('input'),preview.get('arguments'),preview.get('toolInput')]:
                                if not isinstance(entry,dict):continue
                                path=entry.get('filePath') or entry.get('path') or entry.get('file_path')
                                if path:break
                        read=(native.get('name')=='read' and path and (work/path).resolve() in
                              {work/name for name in (paths if chain else ['proof.txt'])})
                        if attachment and native.get('name','').lower()=='read' and isinstance(path,str):
                            candidate=Path(path).resolve()
                            read=(candidate.parent.parent==data and candidate.parent.name.startswith('natsum-turn-')
                                  and candidate.name=='0.txt' and candidate.is_file() and candidate.read_bytes()==marker.encode())
                        allow_edit=(edit and native.get('name','').lower() in ('read','edit','write','read_file','write_file') and isinstance(path,str) and (work/path).resolve()==work/'calc.py')
                        opts={o.get('id') for q in f['questions'] if q.get('id')=='decision' for o in q.get('options',[])}
                        decision=next((o for o in ('once','allowed-once','allow_once','allowOnce','accept') if o in opts),None)
                        if team and native.get('name') in ('Agent','Task','task','subagent','spawn_agent') and 'proof.txt' in str(preview):
                            read=True
                        print('decision',decision,bool(allow_edit or read),flush=True)
                        post('question',dict(id=f['id'],requestId=rid,**({'answers':{'decision':decision}} if (read or allow_edit) and decision else {'cancelled':True})))
                    if f['kind']=='error':raise RuntimeError(str(f.get('message','error'))[:200])
                    if f['kind']=='run_end':done=f['turn']
                    if f['kind']=='settled':break
                    if time.monotonic()-start>max(240,chain*12):
                        post('chat/cancel',{'requestId':rid})
                        raise TimeoutError(kernel)
            if rounds>1:
                deadline=time.monotonic()+max(360,rounds*40)
                finished=0
                replied=set()
                while time.monotonic()<deadline:
                    snap=post('runs',dict(op='snapshot',sessionId=sid))
                    if snap['queue'].get('pauseReason'):raise RuntimeError(('queue paused',snap['queue']['pauseReason']))
                    if snap.get('pendingApprovals'):raise RuntimeError('unexpected permission request')
                    for question in snap.get('pendingQuestions') or []:
                        if question['id'] in replied:continue
                        native=question.get('native') or {}
                        info=native.get('preview') or {}
                        args=info.get('rawInput') or {}
                        path=args.get('filePath') or args.get('path') or args.get('file_path')
                        if not path and len(info.get('locations',[]))==1:path=info['locations'][0].get('path')
                        request_id=next(r['id'] for r in snap['runs'] if r['state']=='running')
                        n=next(i for i,t in enumerate(tasks) if t[0]==request_id)
                        assert native.get('name')=='read' and path and (work/path).resolve()==work/('part-%02d.txt'%n)
                        assert any(o.get('id')=='once' for q in question['questions'] for o in q.get('options',[]))
                        post('question',dict(id=question['id'],requestId=request_id,answers={'decision':'once'}))
                        replied.add(question['id'])
                    turns={r['id']:r for r in snap['runs']}
                    while finished<rounds:
                        req_id,nonce=tasks[finished]
                        row=turns.get(req_id)
                        if not row or row['state']=='running':break
                        assert row['state']=='completedSuccess' and nonce in row.get('answer',''), (kernel,finished,row['state'])
                        finished+=1
                        print('verified',kernel,finished,round(time.monotonic()-start,1),flush=True)
                    if finished==rounds:break
                    time.sleep(1)
                saved=server.history.call({'op':'load','sessionId':sid})['turns']
                assert len(saved)==rounds==finished
                assert all(t['id']==i and n in t['answer'] and t.get('executor')==kernel for (i,n),t in zip(tasks,saved))
                assert not snap['queue']['items']
                verified_files=0
                if chain and os.getenv('NATSUM_TEST_VERIFY_CHAIN')=='1':
                    # Check the recorded invocations, not the model's assertion that it read each file.
                    # Codex uses its built-in shell to read files. The other CLIs use Read variants.
                    for number,row in enumerate(saved):
                        expected=paths if not number else ['part-%02d.txt'%number]
                        calls=[t for t in row.get('tools',[]) if t.get('state')=='succeeded'
                               and t.get('name','').lower() in ('read','read_file','bash','shell','exec_command')]
                        seen=set()
                        position=0
                        for call in calls:
                            if not call.get('id') or call['id'] in seen:continue
                            seen.add(call['id'])
                            details=json.dumps([call.get('input'),call.get('summary')],ensure_ascii=False)
                            if expected[position] in details:
                                position+=1
                                verified_files+=1
                                if position==len(expected):break
                        else:raise AssertionError((kernel,'read chain failed',number,len(calls),verified_files))
                    assert verified_files==chain+rounds-1
                print(json.dumps(dict(executor=kernel,seconds=round(time.monotonic()-start,1),verified=finished,
                    persisted=len(saved),verifiedFiles=verified_files,tokens=sum(t.get('usage',{}).get('total_tokens',0) for t in saved))),flush=True)
                return
            if queued:
                deadline=time.monotonic()+120
                while time.monotonic()<deadline:
                    snap=post('runs',dict(op='snapshot',sessionId=sid))
                    if snap['queue'].get('pauseReason'):raise RuntimeError('queue paused')
                    if any(r['id']==followup and r['state']!='running' for r in snap['runs']):break
                    time.sleep(.5)
                else:raise TimeoutError('followup')
            if team:
                for _ in range(60):
                    recent=post('runs',dict(op='snapshot',sessionId=sid))
                    if any(marker in r.get('answer','') for r in recent['runs']):break
                    time.sleep(.5)
                print('team session responses',[(r.get('state'),marker in r.get('answer','')) for r in recent['runs']],flush=True)
            saved=server.history.call({'op':'load','sessionId':sid})['turns']
            assert done and (len(saved)>=1 if team else len(saved)==(2 if queued else 1)),(bool(done),len(saved))
            if queued:assert saved[1]['id']==followup and marker in saved[1].get('answer','') and saved[1]['state']=='completedSuccess'
            proof=saved[0]
            if os.getenv('NATSUM_TEST_SIDE')=='1':
                from live_kernel_commands import side_session
                side_session(post,server,kernel,sid,current,marker)
            if os.getenv('NATSUM_TEST_TURN_ACTIONS')=='1':
                for _ in range(50):
                    current_status=post('runs',dict(op='snapshot',sessionId=sid))
                    if not any(r.get('backgroundActive') for r in current_status['runs']):break
                    time.sleep(.1)
                else:raise AssertionError('native children still active')
                def command(kind,entity,**fields):
                    identifier=uuid.uuid4().hex
                    envelope=dict(sessionId=sid,clientId='natsum-test',commandId=identifier,
                                  baseLogEpoch='natsum-host',baseRevision=post('runs',dict(op='snapshot',sessionId=sid))['historyRevision'],
                                  issuedAt=int(time.time()*1000),type=kind,payload=dict(target=dict(entityId=entity,rowId=1),**fields))
                    def submit():
                        return post('gloom',dict(service='agent',method='sendConversationCommandV4',executor=kernel,
                                                 args=[dict(sessionId=sid,localRow=True,envelope=envelope)]))
                    receipt=submit()
                    assert receipt['status']=='accepted',str(receipt)[:200]
                    assert submit()['status']=='duplicate'
                    return identifier,receipt.get('result')
                if edit:
                    path=work/'calc.py'
                    assert 'n * 2' in path.read_text() or 'n*2' in path.read_text()
                    content=path.read_bytes()
                    path.write_bytes(content+b'# external change\n')
                    _,blocked=command('applyFileRewind',rid)
                    assert not blocked['applied'] and not blocked['preview']['canApply']
                    assert path.read_bytes()==content+b'# external change\n'
                    path.write_bytes(content)
                    _,applied=command('applyFileRewind',rid)
                    assert applied['applied'],applied
                    assert path.read_text()=='def twice(n):\n    return n + 2\n'
                    assert server.history.call({'op':'load','sessionId':sid})['turns'][0]['filesReverted'] is True
                    assert not command('applyFileRewind',rid)[1]['applied']
                    print('verified guarded rewind, conflict refusal and persistent state',kernel)
                    return
                assert marker in proof['answer']
                second=str(10000000+uuid.uuid4().int%90000000)
                (work/'alternate.txt').write_text(second)
                replacement='请直接使用文件读取工具读取当前工作目录下 alternate.txt，只回复文件中的数字，禁止改动和联网。'
                previous=rid
                for kind in ('editUserQuery','retryTurn'):
                    identifier,result=command(kind,previous,**(dict(newText=replacement,workspaceMode='preserve') if kind=='editUserQuery' else {}))
                    print('accepted',kernel,kind,result,flush=True)
                    if kind=='editUserQuery':assert result['disposition']=='rewind'
                    with post('runs',dict(op='events',requestId=identifier,after=0),True) as response:
                        for line in response:
                            event=json.loads(line)
                            if event['kind']=='question':
                                native=event.get('native') or {}
                                preview=native.get('preview') or {}
                                args=preview.get('rawInput') or preview.get('input') or {}
                                path=args.get('filePath') or args.get('path') or args.get('file_path')
                                if not path and len(preview.get('locations',[]))==1:path=preview['locations'][0].get('path')
                                decision=next((o.get('id') for q in event['questions'] if q.get('id')=='decision'
                                               for o in q.get('options',[]) if o.get('id') in ('once','accept','allow_once')),None)
                                ok=native.get('name')=='read' and path and (work/path).resolve()==work/'alternate.txt'
                                post('question',dict(id=event['id'],requestId=identifier,**(
                                     {'answers':{'decision':decision}} if ok and decision else {'cancelled':True})))
                            if event['kind']=='approval':post('approval',dict(id=event['id'],requestId=identifier,allow=False))
                            if event['kind']=='error':raise AssertionError(str(event.get('message'))[:235])
                            if event['kind']=='settled':break
                    history=server.history.call({'op':'load','sessionId':sid})['turns']
                    assert len(history)==1 and history[0]['id']==identifier,(len(history),kind)
                    assert history[0]['state']=='completedSuccess' and second in history[0]['answer'],history[0].get('error')
                    assert history[0]['text']==replacement and history[0]['replacesTurnId']==previous
                    assert len(post('runs',dict(op='snapshot',sessionId=sid))['runs'])==1
                    previous=identifier
                print('verified native edit, retry, duplicate delivery and one visible branch',kernel)
                return
            if os.getenv('NATSUM_TEST_COMPACT')=='1':
                instruction='/compact Preserve the eight digit marker from proof.txt'
                cid=uuid.uuid4().hex
                revision=post('modes',dict(op='get',sessionId=sid))['revision']
                compact={**req,'requestId':cid,'modeRevision':revision,
                    'messages':[*req['messages'],dict(role='assistant',content=proof['answer']),dict(role='user',content=instruction)],
                    'clientTurn':dict(text=instruction,started=int(time.time()*1000))}
                with post('chat',compact,True) as response:
                    assert response.getheader('X-Natsum-Executor')==kernel
                    for line in response:
                        frame=json.loads(line)
                        if frame.get('type')=='error':raise AssertionError(str(frame.get('message'))[:250])
                last=server.history.call({'op':'load','sessionId':sid})['turns'][-1]
                print('compact',kernel,last.get('state'),last.get('compaction'),str(last.get('answer'))[:120])
                assert last['id']==cid and last['state']=='completedSuccess',last.get('error')
                assert last['compaction']['origin']=='manual' and last['compaction']['status'] in ('success','noop')
                return
            if details:
                def query(method,**fields):
                    return post('gloom',dict(service='agent',method=method,executor=kernel,args=[dict(sessionId=sid,**fields)]))
                def workflow(method,**fields):
                    return query('conversationWorkflowRun'+method+'V4',runId=rid,**fields)
                debug=query('readSessionDebug')
                assert debug['rounds'] and debug['networkEntries']
                assert query('conversationInputPredictionV4',revision=1,draft='未出现')['decision']=='suppress_no_context'
                if os.environ.get('NATSUM_TEST_TOOL_SHAPE')=='1':
                    for tool in proof.get('tools',[]):
                        if tool.get('name') in ('ApplyPatch','edit','write'):
                            print('shape',str(tool.get('input'))[:400],str(tool.get('summary'))[:120],str(tool.get('result'))[:210],flush=True)
                changes=query('conversationFileChangesV4',target=dict(entityId=rid,rowId=1))
                rewind=query('conversationFileRewindPreviewV4',target=dict(entityId=rid,rowId=1))
                print('details',kernel,'calls',len(debug['rounds']),'changes',changes['files'],'preview',rewind['canApply'],flush=True)
                if edit:
                    assert changes['files']==1 and Path(changes['items'][0]['path']).name=='calc.py'
                    assert rewind['canApply'] and len(rewind['safeFiles'])==1
                    path=work/'calc.py'
                    initial=path.read_bytes()
                    try:
                        path.write_bytes(initial+b'\n# external change\n')
                        stale=query('conversationFileRewindPreviewV4',target=dict(entityId=rid,rowId=1))
                        assert not stale['canApply'] and stale['unsafeFiles'][0]['reason']=='external_modified'
                    finally:
                        path.write_bytes(initial)
                assert workflow('Events',limit=1)['hasMore']
                nodes=workflow('Workspace')['nodes']
                assert nodes
                for node in nodes:
                    record=workflow('NodeResult',siteId=node['siteId'],ordinal=node['ordinal'])
                    assert record['status']==node['status']
                meta=workflow('Artifacts')['artifacts'][0]
                import base64
                data=workflow('ArtifactRead',artifactId=meta['id'],version=meta['version'],offset=0,limit=524288)
                assert base64.b64decode(data['dataBase64']).decode()==proof['answer']
                assert workflow('ArtifactData',artifactId=meta['id'])['items']
                if kernel=='codex':
                    bash=next((tool for tool in proof['tools'] if tool['name']=='Bash'),None)
                    if bash:assert query('backgroundBashOutputV4',workId=bash['id'])['kind']=='output'
            if chain:
                seen={t['id'] for t in proof['tools'] if t.get('state')=='succeeded' and t.get('name','').lower()=='read'}
                print('verified chain reads',len(seen),flush=True)
                assert len(seen)>=chain
            if verify_context:
                value=post('gloom',dict(service='agent',method='getContextComposition',executor=kernel,args=[dict(sessionId=sid)]))
                facts=[[item['value'] for item in observe('poll',name)['events']] for name in events]
                for name in events:observe('unsubscribe',name)
                changes,metrics=facts
                print('context',kernel, bool(value),len(changes),len(metrics),flush=True)
                assert value and changes and metrics
                assert value['revision']==changes[-1]['revision']
                assert value['model']['contextWindow']==current['contextWindow']
                assert value['freeTokens']==max(0,current['contextWindow']-value['providerContextTokens'])
                assert value['estimatedTokens']==sum(group['tokens'] for group in value['categories'])
                assert value['providerInputTokens']==metrics[-1]['inputTokens']
                assert value['providerContextTokens']==metrics[-1]['inputTokens']+metrics[-1]['outputTokens']
                assert all(row['durationMs']>0 and row['sessionId']==sid for row in metrics)
                assert len({row['requestId'] for row in metrics})==len(metrics)
                assert marker not in json.dumps([value,metrics])
            if attachment:
                stat=post('gloom',dict(service='agent',method='conversationAttachmentStatV4',executor=kernel,args=[dict(sessionId=sid,ref=ref,target=dict(rowId=2,entityId=rid),attachmentIndex=0)]))
                assert stat['totalBytes']==len(marker.encode())

            if edit:
                import ast
                expected=ast.parse('def twice(n): return n * 2')
                changed=ast.parse((work/'calc.py').read_text())
                fixed=ast.dump(changed)==ast.dump(expected)
                print(json.dumps(dict(executor=actual,tools=sorted(tools),state=proof['state'],fileRepaired=fixed)),flush=True)
                assert fixed and proof['state']=='completedSuccess'
                return
            print(json.dumps(dict(executor=actual,seconds=round(time.monotonic()-start,1),tools=sorted(tools),state=proof['state'],readMarker=marker in proof.get('answer',''),persisted=len(saved),tokens=proof.get('usage',{}).get('total_tokens'))),flush=True)
            if team and marker not in proof.get('answer',''):
                print('team final',str(proof.get('answer'))[:198])
                for tool in proof.get('tools',[]):
                    if tool['name'] in ('Agent','Task','task','subagent'):
                        print('agent detail',tool['state'],str(tool.get('result',''))[:190])
            assert (marker in proof.get('answer','') or plan and reviewed or team and any(marker in t.get('answer','') for t in saved)) and proof['state']=='completedSuccess'
            if team:
                from native_projection import SUBAGENT_NAMES
                assert set(tools)&SUBAGENT_NAMES,tools
                print('team verified',kernel,sorted(tools))
            if preset:
                bound=post('modes',dict(op='get',sessionId=sid))
                assert bound['presetLocked'] and bound['presetLockValue']==preset
                print('native preset',preset,'locked')
            if plan:
                assert (work/'proof.txt').read_text()==marker
                after=post('modes',dict(op='get',sessionId=sid))
                if os.getenv('NATSUM_TEST_PLAN_REVIEW')=='1':assert reviewed,'no native plan approval'
                if reviewed:
                    assert not after['plan']['active'] and after['permissions']['currentValue']=='read-only',after['plan']
                    print('native plan acceptance propagated, read-only unchanged')
                else:assert not post('modes',{'op':'plan','active':False,'sessionId':sid})['plan']['active']
                print('plan mode',kernel,'read, persisted and exited')
        finally:
            tempfile.tempdir=old_temp
            server.shutdown()
            thread.join()
            if server.terminals:server.terminals.close()
            server.server_close()
            if frontend:frontend.close()
            server.history.close()
            ws.close()

if __name__=='__main__':
    for name in sys.argv[1:]:run(name)
