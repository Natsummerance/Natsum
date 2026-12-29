"""Opt-in commands on a dedicated local service, with genuine SDKs and no model stubs."""
from pathlib import Path
import json
import re
import subprocess
import time
from uuid import uuid4


def exercise(action,server,post,sid,kernel,model,work,marker):
    if action=='knowledge-chapters':
        from live_premise_study import chapters
        return chapters(server,post,sid,kernel,model,work)
    if action=='knowledge-verify':
        from live_premise_study import exercise as verify
        return verify(server,post,sid,kernel,model,work)
    if action=='knowledge-attribution':
        from live_attribution_study import exercise as attribution
        return attribution(server,post,sid,kernel,model,work)
    if action=='knowledge-voices':
        from live_voice_study import exercise as voices
        return voices(server,post,sid,kernel,model,work)
    if action=='knowledge-verse':
        from live_verse_study import exercise as verse
        return verse(server,post,sid,kernel,model,work)
    if action=='knowledge-novel':
        from live_novel_study import exercise as novel
        return novel(server,post,sid,kernel,model,work)
    if action=='knowledge-topic':
        from live_topic_library import exercise as topic_library
        return topic_library(server,post,sid,kernel,model,work)
    if action.startswith("provider-"):
        from live_provider_loop import exercise as provider
        return provider(server, post, sid, kernel, model, work, marker, kind=action[9:])
    if action in ('knowledge-collect','knowledge-range','knowledge-web','knowledge-ask','knowledge-pick','knowledge-alternate','knowledge-plot'):
        from live_knowledge import intake
        return intake(server,post,sid,kernel,model,work,marker,action[10:])
    if action in ('knowledge','knowledge-bound'):
        from live_knowledge import exercise as knowledge
        return knowledge(server,post,sid,kernel,model,work,marker,grounded=action=='knowledge-bound')
    if action=='mode-browser':
        from live_mode_transitions import exercise_browser
        return exercise_browser(server,model,work)
    if action=='mode-matrix':
        from live_mode_transitions import exercise as verify_modes
        return verify_modes(server,post,sid,model,work)
    if action in ('scheduled-mode','auto-plan','model-plan'):
        from live_dispatch_modes import exercise as check_dispatch
        return check_dispatch(action,server,post,sid,kernel,model,work,marker)
    if action=='app-input':
        from live_app_input import exercise as app_input
        return app_input(server,post,kernel,model,work,marker)
    mode=post('modes',dict(op='permission',sessionId=sid,value='workspace-write' if (kernel=='opencode' and action=='review') or (kernel=='zcode' and action in ('third-party','third-party-agent')) else 'read-only'))
    messages=[]
    def send(prompt):
        nonlocal mode
        identifier=uuid4().hex
        start=time.monotonic()
        messages.append(dict(role='user',content=prompt))
        request=dict(requestId=identifier,sessionId=sid,modeRevision=mode['revision'],executor='auto' if action=='third-party-agent' else kernel,
            task='chat',model=model['id'],provider=model['provider'],effort=model['defaultEffort'],
            messages=messages,clientTurn=dict(text=prompt,started=int(time.time()*1000)))
        methods=set()
        with post('chat',request,True) as response:
            if action=='third-party-agent':
                assert response.getheader('X-Natsum-Executor')=='zcode','native agent capability was not routed'
            for raw in response:
                event=json.loads(raw)
                if event.get('kind')=='error':raise RuntimeError(str(event.get('message'))[:240])
                if event.get('kind')=='question':
                    native=event.get('native') or {}
                    info=native.get('preview') or {}
                    args=info.get('rawInput') or info.get('input') or {}
                    path=args.get('filePath') or args.get('path') or args.get('file_path')
                    name=native.get('name','').lower()
                    command=args.get('command') or ''
                    allowed=False
                    if action=='third-party' and name=='skill':
                        allowed=args.get('skill') in ('frontend-design:frontend-design', 'frontend-design') and not args.get('args')
                    if action=='third-party-agent':
                        if name in ('task','agent'):
                            allowed=args.get('subagent_type')=='feature-dev:code-explorer' and not args.get('run_in_background')
                        if name=='read' and path:
                            allowed=(work/path).resolve()==work/'proof.txt'
                    if action=='review':
                        if name=='read' and path:allowed=(work/path).resolve()==work/'calc.py'
                        if name=='glob' and not path:allowed=args.get('pattern') in ('*.py','**/*.py','calc.py')
                        if name in ('bash','execute','shell') and isinstance(command,str):
                            allowed=bool(re.fullmatch(r'git (?:diff|status)(?: (?:--(?:stat|cached|staged|short|porcelain|no-color|no-ext-diff)|-s|calc\.py))*',command))
                    choice=next((op['id'] for q in event['questions'] if q['id']=='decision'
                                 for op in q.get('options',[]) if op['id'] in ('once','accept','allow_once')),None)
                    print('scope',name,bool(allowed),list(info)[:7],str(command)[:84],flush=True)
                    post('question',dict(requestId=identifier,id=event['id'],**(
                        {'answers':{'decision':choice}} if allowed and choice else {'cancelled':True})))
                if event.get('kind')=='approval':
                    post('approval',dict(requestId=identifier,id=event['id'],allow=False))
                if event.get('method'):methods.add(event['method'])
                item=(event.get('params') or {}).get('item') or {}
                if isinstance(item,dict) and item.get('type'):methods.add(item['type'])
        last=server.history.call({'op':'load','sessionId':sid})['turns'][-1]
        assert last['state']=='completedSuccess' and last['id']==identifier,last.get('error')
        if last.get('compaction',{}).get('origin')=='manual':messages.pop()
        elif last.get('answer'):messages.append(dict(role='assistant',content=last['answer']))
        mode=post('modes',dict(op='get',sessionId=sid))
        print('turn',kernel,len(messages)//2,round(time.monotonic()-start,1),len(prompt),len(last.get('answer','')),
            [tool.get('name') for tool in last.get('tools',[])],flush=True)
        return last,methods

    if action=='third-party-agent':
        from live_personal_plugins import verify_agent
        mode=post('modes',dict(op='team',sessionId=sid,enabled=True))
        return verify_agent(server,post,work,kernel,send,marker,model,sid)
    if action=='third-party':
        from live_personal_plugins import verify
        return verify(server,post,work,kernel,send)
    if action=='title':
        # Observe genuine local 9B results on this test's own temporary history.
        # The main model may never be used as a fallback title generator.
        import auxiliary, sqlite3, titles
        known=[]
        original=titles.Titles._suggest
        def observe(self,text,model_bridge=None):
            assert not hasattr(model_bridge,'account')
            title=original(self,text,model_bridge)
            if title:known.append(title)
            return title
        titles.Titles._suggest=observe
        try:
            prompt='我要整理一份植物生长记录，比较幼苗每天的高度。请只回复收到，不要使用工具。'
            last,_=send(prompt)
            assert not last.get('tools')
            deadline=time.monotonic()+75
            db=sqlite3.connect((work.parent/'natsum.sqlite').as_uri()+'?mode=ro',uri=True)
            try:
                while time.monotonic()<deadline:
                    pair=db.execute('SELECT title,source FROM session_titles WHERE workspace=? AND session_id=?',
                                    (str(work),sid)).fetchone()
                    if pair:break
                    time.sleep(.15)
                assert pair and pair[1]=='generated' and pair[0]!=prompt,'missing generated title'
            finally:db.close()
            summary=next(row for row in server.history.call({'op':'list'})['sessions'] if row['id']==sid)
            assert summary['title']==pair[0]
            assert known==[pair[0]], (kernel,len(known))
            print('verified title',kernel,auxiliary.auxiliary_config()['model_id'],len(known),len(pair[0]))
        finally:titles.Titles._suggest=original
        return

    if action=='compact':
        import auxiliary
        summaries=[]
        forward=auxiliary.forward_summary
        def observe(handler,path,body,active):
            result=forward(handler,path,body,active)
            if not auxiliary.native_title(handler.headers,active):
                summaries.append((path,auxiliary.auxiliary_config()['model_id']))
            return result
        auxiliary.forward_summary=observe
        try:
            send('Remember this project proof value '+marker+'. Reply only OK. No tools.')
            text=('token '*18000) if kernel=='pi' else 'neutral sample.'
            send('Do not use tools. Acknowledge this sample with OK.\n'+text+'\nRespond only OK.')
            send('We will check the original project proof after compaction. Do not use tools. Only reply OK.')
            last,_=send('/compact Retain the original eight-digit project proof value. Ignore repeated padding.')
            print('native summary',last.get('compaction'),summaries,flush=True)
            assert last.get('compaction',{}).get('status')=='success'
            assert len(summaries)==1
            last,_=send('Give only the original eight-digit project proof value from our conversation. No tools.')
            assert marker in last.get('answer','')
            print('native continuation verified',kernel,flush=True)
        finally:
            auxiliary.forward_summary=forward
        return

    if action=='review':
        assert kernel in ('codex','opencode')
        subprocess.run(['git','init','-q'],cwd=work,check=True)
        proof=work/'calc.py'
        proof.write_text('def twice(n):\n    return n * 2\n')
        subprocess.run(['git','add','calc.py'],cwd=work,check=True)
        subprocess.run(['git','-c','user.name=Fixture','-c','user.email=fixture@example.invalid',
                        '-c','commit.gpgsign=false','-c','core.hooksPath=/dev/null','commit','-qm','base'],cwd=work,check=True)
        original='def twice(n):\n    return n + 2\n'
        proof.write_text(original)
        last,events=send('/review' if kernel=='codex' else '/review Inspect the uncommitted change in calc.py. Call the top-level shell tool directly with command git diff, then the top-level read tool with path calc.py. Do not use execute. Explain the error in twice.')
        print('review event types',sorted(events)[:32],str(last.get('answer',''))[:260],flush=True)
        assert proof.read_text()==original and 'twice' in last['answer'] and ('+' in last['answer'] or 'add' in last['answer'].lower())
        if kernel=='codex':assert 'enteredReviewMode' in events and 'exitedReviewMode' in events
        return
    raise ValueError(action)


def side_session(post,server,kernel,sid,model,parent_marker):
    """Use an existing /chat session, both Gloom side operations and real child output."""
    from concurrent.futures import ThreadPoolExecutor
    def create(payload):
        ident=uuid4().hex
        envelope=dict(sessionId=sid,clientId='natsum-side-test',commandId=ident,
                      issuedAt=int(time.time()*1000),type='createSelectionSideSession',payload=payload)
        def submit():
            return post('gloom',dict(service='agent',method='sendConversationCommandV4',executor=kernel,
                                     args=[dict(sessionId=sid,localRow=True,envelope=envelope)]))
        with ThreadPoolExecutor(max_workers=2) as pool:
            answers=[job.result() for job in (pool.submit(submit),pool.submit(submit))]
        assert sorted(a['status'] for a in answers)==['accepted','duplicate']
        assert answers[0]['result']==answers[1]['result']
        result=answers[0]['result']
        assert result['type']=='createSelectionSideSession' and result['sessionId']!=sid
        if payload:assert result['input']==dict(delivery='startNow',inputId=ident)
        else:assert 'input' not in result
        return result['sessionId'],ident
    def load(child):
        row=post('history',dict(op='load',sessionId=child))
        assert row['parentSessionId']==sid and row['sessionKind']=='selection_side_chat'
        assert row['executor']==kernel and row['selection']['modelId']==model['id']
        return row
    blank,_=create({})
    assert load(blank)['turns']==[]
    expected=str(1000000+uuid4().int%9000000)
    prompt=f'请原样复述这串数字，只回复数字，不要用工具。{expected}'
    child,request=create(dict(firstInput=dict(text=prompt)))
    assert child!=blank
    assert post('modes',dict(op='get',sessionId=child))['permissions']['currentValue']=='read-only'
    stop=time.monotonic()+165
    while time.monotonic()<stop:
        state=post('runs',dict(op='snapshot',sessionId=child,watch=True))
        assert not state['pendingApprovals'] and not state['pendingQuestions']
        assert not any(r['sessionId']==child for r in post('runs',dict(op='snapshot'))['runs'])
        assert not any(r['sessionId']==child for r in post('runs',dict(op='snapshot',sessionId=sid,watch=True))['otherRunning'])
        run=next((r for r in state['runs'] if r['requestId']==request),None)
        if run and run['state'] in ('completedSuccess','failed','completedInterrupted'):
            assert run['state']=='completedSuccess',(run['state'],run.get('error'))
            assert run['executor']==kernel and expected in run['answer']
            break
        time.sleep(.3)
    else:raise TimeoutError('child turn')
    turns=load(child)['turns']
    assert len(turns)==1 and turns[0]['id']==request and parent_marker not in turns[0]['answer']
    parent=post('history',dict(op='load',sessionId=sid))
    assert parent['selectionSideSessionIds']==[child,blank]
    assert [s['hasMessages'] for s in parent['selectionSideSessions']]==[True,False]
    assert all(set(s)=={'id','updatedAt','hasMessages'} for s in parent['selectionSideSessions'])
    assert len(parent['turns'])==1 and parent_marker in parent['turns'][0]['answer']
    assert {row['id'] for row in post('history',dict(op='list'))['sessions']}=={sid}
    assert post('history',dict(op='search',query=expected))['total']==0
    assert post('history',dict(op='search',query=parent_marker))['total']==1
    print('verified',kernel,'selection_side_chat, concurrent idempotency, independent first input, parent history and search')
