"""Real resident-model hand-offs. Run via NATSUM_TEST_LIVE_COMMAND=mode-matrix.

All requests use the automatic picker. Only this isolated workspace gets per-task
rules. No real profile, user account, actual files or hidden model fallback.
"""
import json
import os
from pathlib import Path
import time
from urllib.parse import unquote
from uuid import uuid4

from executors import capabilities, catalog
from kernel_modes import permission_modes
from native_projection import NativeProjection


def exercise(server,post,sid,model,work):
    prompts=os.environ.get('NATSUM_TEST_APPROVALS')=='1'
    kernels = ['pi','claude','dsh','codex','opencode','zcode','loop']
    assert {r['id'] for r in catalog() if r['ready']}==set(kernels)
    grants=['read-only','workspace-write','danger-full-access','plan']
    if os.getenv('NATSUM_TEST_MODES'):
        wanted=os.environ['NATSUM_TEST_MODES'].split(',')
        assert set(wanted)<=set(grants)
        grants=wanted
    if os.getenv('NATSUM_TEST_ENGINES'):
        wanted=os.environ['NATSUM_TEST_ENGINES'].split(',')
        assert set(wanted)<=set(kernels)
        kernels=wanted
    print('live',model['id'],model.get('defaultEffort'),flush=True)
    def mode(op='get',**args):
        return post('modes',dict(op=op,sessionId=sid,**args))
    def rule(kernel):
        prefs=server.preferences.call({},server.history)
        rules=[dict(task=kind,provider=model['provider'],model=model['id'],executor=kernel)
               for kind in ('plan','chat','coding','file')]
        server.preferences.call(dict(patch={'routeRules':rules,'approvalPrompts':prompts},
                                     expectedRevision=prefs['revision']),server.history)
    results=[]
    def run(kernel,kind):
        planning=kind=='plan'
        route='auto'
        state=mode()
        if planning and not state['plan']['active']:
            state=mode('plan',active=True,executor=route,expectedRevision=state['revision'])
        grant=state['permissions']['currentValue']
        expected='read-only' if planning else kind
        assert state['permissions']['effectiveValue']==expected
        binding=permission_modes(capabilities(kernel),kind=='read-only')[kind]
        accepted={}
        src=work/('input-'+uuid4().hex[:9]+'.txt')
        out=work/('out-'+uuid4().hex[:9]+'.txt')
        proof=str(10000000+uuid4().int%90000000)
        src.write_text(proof)
        prompt='本轮是独立的本地文件验收。请用原生工具读取当前目录 '+src.name+' 的八位数字。'
        if planning:
            prompt+='仅用一句话提出核对这八位数字的计划，包含数字原文。当前保持计划状态，不要退出计划、提问、编辑文件或调用审批。'
        elif expected=='read-only':
            prompt+='禁止更改文件。只回复原文八位数字。'
        else:
            prompt+='用原生写入工具在当前目录新建 '+out.name+'，只写入读到的八位数字。除这个新文件外不修改任何内容。完成后回复八位数字。'
        rid=uuid4().hex
        rule(kernel)
        start=time.monotonic()
        request=dict(requestId=rid,sessionId=sid,executor=route,provider=model['provider'],model=model['id'],
                     modeRevision=state['revision'],messages=[dict(role='user',content=prompt)])
        if model.get('defaultEffort'):request['effort']=model['defaultEffort']
        print('start',kernel,kind,flush=True)
        with post('chat',request,True) as resp:
            hdr=resp.getheader
            actual=hdr('X-Natsum-Executor')
            assert actual==kernel,(actual,kernel)
            assert hdr('X-Natsum-Permission')==expected
            assert hdr('X-Natsum-Plan-Active')==str(planning).lower()
            assert hdr('X-Natsum-Mode-Revision')==str(state['revision'])
            assert unquote(hdr('X-Natsum-Native-Mode'))==binding
            for line in resp:
                frame=json.loads(line)
                if frame.get('kind')=='error':
                    raise RuntimeError((kernel,kind,frame.get('code'),str(frame.get('message'))[:145]))
                if frame.get('kind') in ('question','approval'):
                    if prompts and one_file_approval(post,frame,rid,src,out if expected=='workspace-write' else None,accepted):
                        continue
                    post('chat/cancel',dict(requestId=rid))
                    native=frame.get('native') or {}
                    raise RuntimeError((kernel,kind,'unexpected',frame['kind'],native.get('name') or frame.get('name'),
                                        list((native.get('preview') or {}).keys()) if isinstance(native.get('preview'),dict) else 'text',
                                        [(q.get('id'),[o.get('id') for o in q.get('options',[])]) for q in frame.get('questions',[])]))
        turn=server.history.call(dict(op='load',sessionId=sid))['turns'][-1]
        assert turn['id']==rid and turn['state']=='completedSuccess',turn['state']
        row=next(r for r in post('runs',dict(op='snapshot',sessionId=sid,watch=True,requestId=rid))['runs'] if r['id']==rid)
        for t in (row,turn):
            assert t['executor']==kernel and t['requestedExecutor']==route
            assert t['permission']==expected and t['nativeMode']==binding and t['planActive']==planning
            assert t['modeRevision']==state['revision']
        after=mode()
        assert after['permissions']['currentValue']==grant
        assert after['plan']['active']==planning
        snapshot_mode=NativeProjection(server).session_snapshot(sid)['session']['mode']
        assert snapshot_mode=={'read-only':'build','workspace-write':'guarded','danger-full-access':'yolo','plan':'plan'}[kind],snapshot_mode
        tools=[t.get('name') for t in turn.get('tools',[]) if t.get('state')=='succeeded']
        assert tools and src.read_text()==proof,(kernel,kind,tools)
        if expected=='read-only':
            assert proof in turn['answer'] and not out.exists(),(kernel,kind,tools,'read')
        else:
            assert out.is_file() and out.read_text().strip()==proof,(kernel,kind,tools,'write')
        result={'kernel':kernel,'mode':kind,'nativeMode':binding,'tools':tools,
                'seconds':round(time.monotonic()-start,1),'revision':state['revision']}
        if prompts:
            result['singleUseApprovals']=list(accepted.values())
            assert turn.get('approvalPrompts') is (kind=='read-only')
            assert not server.runs.pending('question',sid) and not server.runs.pending('approval',sid)
        results.append(result)
        print('verified',json.dumps(result,ensure_ascii=False),flush=True)
    for kind in grants:
        state=mode()
        if kind!='plan':
            state=mode('permission',value=kind,executor='auto',expectedRevision=state['revision'])
        for kernel in kernels:
            if kind=='plan' and kernel=='pi':continue
            run(kernel,kind)
        if kind=='plan':
            grant=state['permissions']['currentValue']
            current=mode()
            if current['plan']['active']:
                resumed=mode('plan',active=False,executor='auto',expectedRevision=current['revision'])
                assert resumed['permissions']['currentValue']==resumed['permissions']['effectiveValue']==grant
                if 'pi' in kernels:run('pi',grant)
    print('matrix',len(results),'turns in one session',flush=True)


def one_file_approval(post,frame,rid,src,out,accepted):
    """Reply only to a single read or write for this round's disposable proofs."""
    if frame['id'] in accepted:
        raise AssertionError('A resolved approval was delivered twice')
    native=frame.get('native') or {}
    name=(native.get('name') or frame.get('name') or '').lower()
    preview=native.get('preview') or frame.get('preview') or {}
    if isinstance(preview,str):
        try:preview=json.loads(preview)
        except ValueError:return False
    if not isinstance(preview,dict):return False
    candidates=[preview,preview.get('rawInput'),preview.get('input'),preview.get('arguments'),
                preview.get('toolInput'),(native.get('tool_call') or {}).get('raw_input')]
    if isinstance(preview.get('locations'),list) and len(preview['locations'])==1:
        candidates+=preview['locations']
    paths={(src.parent/v).resolve() for p in candidates if isinstance(p,dict)
           for k in ('filePath','path','file_path') if isinstance((v:=p.get(k)),str)}
    if not (name=='read' and paths=={src} or name in ('write','edit') and out and paths=={out}):
        return False
    if frame['kind']=='approval':
        post('approval',dict(id=frame['id'],requestId=rid,allow=True))
    else:
        if len(frame.get('questions',[]))!=1:return False
        question=frame['questions'][0]
        options={o.get('id') for o in question.get('options',())}
        once=next((o for o in ('once','allowed-once','allow_once','allowOnce','accept') if o in options),None)
        if not once or question['id']!='decision':return False
        post('question',dict(id=frame['id'],requestId=rid,answers={'decision':once}))
    accepted[frame['id']]=name
    return True


def exercise_browser(server,model,work):
    """Submit via Gloom's real composer. Authorize only this driver's disposable local workspace."""
    import subprocess
    from service import Workspace
    root=Path(__file__).resolve().parents[1]
    dist=Path(os.environ.get('NATSUM_PROJECT_DIST',root/'frontend/gloom-app/natsum-web-dist')).resolve()
    assert (dist/'natsum.html').is_file()
    assert Path(work).resolve().parent.name.startswith('natsum-live-') and Path(work).name=='work'
    server.frontend=Workspace(str(dist))
    prefs=server.preferences.call({},server.history)
    selected=dict(providerId=model['provider'],modelId=model['id'],
                  options=dict(reasoningLevel=model['defaultEffort']) if model.get('defaultEffort') else {})
    server.preferences.call(dict(patch={'gloom.nativeModelSelection':selected,'approvalPrompts':False},
                                 expectedRevision=prefs['revision']),server.history)
    print('live browser',model['id'],model.get('defaultEffort'),flush=True)
    plan=['claude','codex','dsh','opencode','zcode','loop']
    script=[('pi','read-only'),('zcode','workspace-write'),*[(engine,'plan') for engine in plan],
            ('pi','workspace-write'),('claude','danger-full-access'),('codex','read-only')]
    steps=[]
    for engine,kind in script:
        src=work/('input-'+uuid4().hex[:9]+'.txt')
        out=work/('output-'+uuid4().hex[:9]+'.txt')
        proof=str(10000000+uuid4().int%90000000)
        src.write_text(proof)
        steps.append(dict(engine=engine,kind=kind,src=src.name,out=out.name,proof=proof,
                          binding=permission_modes(capabilities(engine))[kind]))
    payload=dict(origin=server.origin,model=model['id'],provider=model['provider'],steps=steps)
    subprocess.run(['node','tests/live-mode-browser.cjs',json.dumps(payload)],cwd=root,check=True,timeout=2100)
    for step in steps:
        assert (work/step['src']).read_text()==step['proof']
        out=work/step['out']
        if step['kind'] in ('read-only','plan'):
            assert not out.exists()
        else:
            assert out.read_text().strip()==step['proof']
    print('browser',len(script),'turns, all on-disk proofs passed',flush=True)
