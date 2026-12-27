"""Opt in via native-live-resume.py. Exercises the real local scheduler and model router."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from uuid import uuid4


def exercise(action,server,post,sid,kernel,model,work,marker):
    from executors import capabilities
    selected={'providerId':model['provider'],'modelId':model['id'],
              'options':{'reasoningLevel':model.get('defaultEffort')}}
    prompt='用内核原生的只读文件工具读取当前目录 proof.txt，把其中 8 位数字原样写进回复。不要改文件，不要提问。'
    if action=='scheduled-mode':
        # One immediate submission using the exact owner that a due Gloom job
        # would call. No persistent timers, scheduled records or external login.
        env={k:v for k,v in os.environ.items() if k in ('PATH','LANG','TMPDIR')}
        env.update(HOME=str(work.parent),NATSUM_LOCAL_ORIGIN=server.origin,NATSUM_WORKSPACE_ROOT=str(work),
                   NATSUM_LOCAL_CAPABILITY=server.internal_capability)
        # Exercise a real scheduled plan on this disposable server. An
        # unattended ExitPlanMode must remain pending until a reviewer acts.
        reviewed=[]
        stop=threading.Event()
        failures=[]
        def review_plan():
            try:
                while not stop.wait(.1):
                    owner=server.runs
                    if not owner:continue
                    questions=owner.pending('question')
                    if not questions:continue
                    assert len(questions)==1, 'duplicate pending plans'
                    question=questions[0]
                    if (question['requestId'],question['id']) in reviewed:
                        continue
                    review,=question['questions']
                    intent=review.get('intent') or {}
                    detail=review.get('detail') or ''
                    assert (not reviewed and intent.get('kind')=='plan-review'
                            and marker in detail and 'proof.txt' in detail and len(detail)<4096)
                    assert any(o.get('id')==intent['approve'] for o in review['options'])
                    time.sleep(.5)
                    again,=owner.pending('question')
                    assert (again['id'],again['requestId'])==(question['id'],question['requestId'])
                    record=owner.rows[question['requestId']]
                    before=post('modes',dict(op='get',sessionId=record['sessionId']))
                    assert before['plan']['active'] and before['permissions']['effectiveValue']=='read-only'
                    post('question',dict(id=question['id'],requestId=question['requestId'],
                                         answers={review['id']:intent['approve']}))
                    reviewed.append((question['requestId'],question['id']))
                    print('verified scheduled plan, single review of the random file proof',flush=True)
            except Exception as error:
                failures.append(error)
                if server.runs:
                    for q in server.runs.pending('question'):
                        post('chat/cancel',dict(requestId=q['requestId']))
        reviewer=None
        if kernel=='plan':
            prompt+='先在计划正文中写出 proof.txt 和本次刚读到的八位原文数字，用 ExitPlanMode 提交这一步核对计划供审批。批准后仅在回复中复述原文数字，不操作任何其他工具。'
            reviewer=threading.Thread(target=review_plan,daemon=True)
            reviewer.start()
        try:
            proc=subprocess.run(['node','--input-type=module','-e',"""
            import {dispatchScheduled} from './backend/natsum-core/src/local-dispatch.mjs'
            import {readFileSync} from 'node:fs'
            const request=JSON.parse(readFileSync(0,'utf8'))
            const result=await dispatchScheduled(request)
            console.log(JSON.stringify(result))
        """],input=json.dumps(dict(mode=kernel,modelSelection=selected,prompt=prompt,workspacePath=str(work))),
            cwd=Path(__file__).resolve().parents[1],env=env,text=True,capture_output=True,timeout=150)
        finally:
            stop.set()
            if reviewer:reviewer.join(timeout=5)
        if failures:raise failures[0]
        if proc.returncode:raise RuntimeError(proc.stderr[-750:])
        sid=json.loads(proc.stdout.strip())['sessionId']
        state=post('modes',dict(op='get',sessionId=sid))
        from modes import MODE_PERMISSIONS
        assert state['permissions']['currentValue']==MODE_PERMISSIONS[kernel]
        if kernel=='plan':
            assert len(reviewed)==1 and not state['plan']['active'] and not server.runs.pending('question')
        expected='auto'
    else:
        expected='model' if action=='model-plan' else 'auto'
        state=post('modes',dict(op='plan',active=True,sessionId=sid,executor=expected))
        data=dict(requestId=uuid4().hex,sessionId=sid,executor=expected,model=model['id'],
                  provider=model['provider'],modeRevision=state['revision'],
                  messages=[dict(role='user',content=prompt+'只提出一步核对计划，然后结束本轮，不要调用退出计划或审批工具。')])
        if model.get('defaultEffort'):data['effort']=model['defaultEffort']
        with post('chat',data,True) as stream:
            for line in stream:
                frame=json.loads(line)
                if frame.get('kind')=='error':raise RuntimeError(str(frame.get('code')))
                if frame.get('kind') in ('question','approval'):
                    post('chat/cancel',dict(requestId=data['requestId']))
                    raise RuntimeError('Unexpected interactive plan approval')
        assert post('modes',dict(op='get',sessionId=sid))['permissions']['currentValue']=='read-only'
    turns=server.history.call({'op':'load','sessionId':sid})['turns']
    assert len(turns)==1
    turn=turns[0]
    actual=turn['executor']
    assert turn['requestedExecutor']==expected
    if action!='scheduled-mode' or kernel=='plan':
        assert actual!='pi' and all(capabilities(actual).get(name) for name in ('planMode','nativePlan'))
    assert turn['state']=='completedSuccess' and marker in turn['answer'],(turn['state'],actual)
    assert turn.get('tools') and (work/'proof.txt').read_text()==marker
    print('verified',action,kernel,'routed',actual,'proof and permissions',flush=True)
