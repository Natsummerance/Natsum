"""Actual native processes in disposable homes. Only the model HTTP peer is deterministic."""
from contextlib import suppress
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import unittest

import test_native_harness as fixtures

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend/natsum-service'))
from native_projection import NativeProjection
import host_process
from runs import Runs
import test_dsh_native_adoption as adoption


class NativeInteractionTests(unittest.TestCase):
    def prepare(self,kernel,**runtime):
        f=fixtures.NativeHarness('test_'+kernel)
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.prepare(kernel)
        f.fixture_kernel = kernel
        f.native_data.update(requestId='parent')
        f.native_data['runtime'].update(runtime)
        f.native_env.update(CLAUDE_CODE_TMPDIR=str(f.root/'scratch'))
        self.fixture=f
        return f

    def start(self):
        f=self.fixture
        env={**f.native_env,'NATSUM_NATIVE_ACTOR':'1'}
        proc=host_process.spawn(f.native_command,cwd=f.work,env=env,stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',
                                errors='replace',start_new_session=True)
        self.proc=proc
        self.frames=[];self.inbox=queue.Queue();self.errors=[]
        def read():
            for line in proc.stdout:
                if line.startswith('{'):self.inbox.put(json.loads(line))
        threads=[threading.Thread(target=read,daemon=True),
                 threading.Thread(target=self.errors.extend,args=(proc.stderr,),daemon=True)]
        for worker in threads:worker.start()
        def close():
            if proc.poll() is None:
                with suppress(OSError):self.send({'kind':'shutdown'})
                try:proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    host_process.stop_group(proc)
                    try:proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:host_process.stop_group(proc,force=True);proc.wait()
            if os.name=='nt':host_process.stop_group(proc)
            for worker in threads:worker.join(timeout=1)
            for stream in (proc.stdin,proc.stdout,proc.stderr):stream.close()
        self.addCleanup(close)
        self.send(f.native_data)

    def send(self,value):
        self.proc.stdin.write(json.dumps(value)+'\n');self.proc.stdin.flush()

    def wait_for(self,predicate,timeout=15):
        deadline=time.monotonic()+timeout
        for event in self.frames:
            if predicate(event):return event
        while time.monotonic()<deadline:
            try:e=self.inbox.get(timeout=.15)
            except queue.Empty:
                if self.proc.poll() is not None:break
                continue
            self.frames.append(e)
            self.assertNotEqual(e.get('kind'),'error',e.get('message'))
            if predicate(e):return e
        self.fail((self.errors[-3:],[(e['kind'],e.get('method'),e.get('state')) for e in self.frames[-8:]]))

    def control(self,method,params,ident):
        self.send({'kind':'native_request','method':method,'id':ident,'params':params})
        return self.wait_for(lambda e:e['kind']=='native_response' and e.get('id')==ident)

    def steer(self,kernel):
        f=self.prepare(kernel)
        entered=threading.Event();release=threading.Event()
        def peer(body):
            if body.get('tools') and not entered.is_set():
                entered.set();release.wait(12)
        f.server.tool_selector=peer
        self.start();self.addCleanup(release.set)
        self.assertTrue(entered.wait(10))
        method='natsum/steer'
        text='fixture-steer-not-a-new-turn'
        params={'text':text,'inputId':'input-1','requestId':'parent'}
        rejected=self.control(method,{**params,'requestId':'other'},'wrong')
        self.assertIs(rejected['result']['accepted'],False)
        accepted=self.control(method,params,'right')
        self.assertTrue(accepted.get('result',{}).get('accepted'),accepted)
        release.set()
        self.wait_for(lambda e:e['kind']=='actor_ready')
        self.assertEqual(sum(e['kind']=='done' for e in self.frames),1)
        self.assertEqual(sum(text in str(body.get('messages',[])) for _,body in f.server.calls),1,
                         [(path,len(body.get('messages',[]))) for path,body in f.server.calls])
        idle=self.control(method,{**params,'inputId':'input-2'},'idle')
        self.assertIs(idle['result']['accepted'],False)

    def test_pi_steer(self):self.steer('pi')
    def test_dsh_steer(self):self.steer('dsh')
    def test_opencode_steer(self):self.steer('opencode')

    def child_stop(self,kernel):
        f=self.prepare(kernel,teamEnabled=True)
        launched=threading.Event();child=threading.Event();release=threading.Event()
        task='Read fixture facts and summarize.'
        name,args={
            'loop':('subagent',{'task':task}),
            'opencode':('subagent',{'agent':'general','description':'fixture-task','prompt':task}),
            'dsh':('subagent',{'description':'fixture-task','prompt':task}),
            'codex':('spawn_agent',{'message':task}),
            'claude':('Agent',{'description':'fixture-task','prompt':task,'subagent_type':'general-purpose','run_in_background':True}),
        }[kernel]
        def peer(body):
            if not body.get('tools'):return
            if not launched.is_set():
                launched.set()
                if kernel=='codex':
                    ns=next((row for row in body['tools'] if row.get('name')=='multi_agent_v1'),{})
                    assert any(tool.get('name')==name for tool in ns.get('tools',[])), 'missing spawn_agent'
                    return name,args,ns['name']
                assert name in [t.get('function',t).get('name') for t in body['tools']]
                return name,args,None
            if 'call_fixture_1' not in str(body.get('messages',body.get('input',[]))):
                child.set();release.wait(12)
        f.server.tool_selector=peer
        self.start();self.addCleanup(release.set)
        active=self.wait_for(lambda e:e['kind']=='tool' and 'stopControl' in e)
        self.assertTrue(child.wait(5))
        control=active['stopControl']
        self.assertEqual(active.get('childSessionId'),control['taskId'])
        projection=NativeProjection.__new__(NativeProjection)
        current=projection._subagents_projection_state([{'state':'running','tools':[active]}])
        self.assertEqual(current['running'][0]['stopControl'],control)
        # A running tool exists before its child id. The tool call id is not
        # a child session, and tool arguments alone cannot grant a stop button.
        pending={'id':'parent','state':'running','tools':[
            {'name':name,'id':'forged','state':'running','input':{'stopControl':control}}]}
        self.assertEqual(projection._subagents_projection_state([pending])['running'],[])
        card,=[r for r in projection._conversation_rows('parent',[pending]) if r['kind']=='toolCall']
        self.assertEqual((card['toolCallId'],card['status']),('forged','running'))
        pending['tools'][0]['childSessionId']=control['taskId']
        self.assertNotIn('stopControl',projection._subagents_projection_state([pending])['running'][0])
        method='natsum/subagent/stop'
        wrong=self.control(method,{**control,'executionId':'stale'},'stale')
        self.assertIn('error',wrong)
        stopped=self.control(method,control,'stop')
        self.assertTrue(stopped.get('result',{}).get('accepted'),stopped)
        ended=self.wait_for(lambda e:e['kind']=='tool' and e.get('id')==active['id'] and e.get('state')=='cancelled')
        release.set()
        self.assertEqual(ended.get('requestId'),'parent')
        self.assertNotIn('stopControl',projection._subagents_projection_state([{'tools':[{**active,**ended}]}])['ended'][0])
        self.assertIn('error',self.control(method,control,'expired'))
        done=self.wait_for(lambda e:e['kind']=='done')
        self.assertFalse(done.get('cancelled'),done)
        self.assertEqual(done['requestId'],'parent')

    def test_loop_stop_only_child(self):self.child_stop('loop')
    def test_codex_stop_only_child(self):self.child_stop('codex')
    def test_dsh_stop_only_child(self):self.child_stop('dsh')
    def test_claude_stop_only_child(self):self.child_stop('claude')
    def test_opencode_stop_only_child(self):self.child_stop('opencode')

    def complete(self, *, shell_invocations=1):
        self.start()
        # An unsigned Intel CLI may need a one-time translation on Apple
        # silicon. Keep the same actor-ready and terminal event requirements.
        cold_intel=sys.platform=='darwin' and os.uname().machine=='x86_64'
        # Each fixture creates empty databases and a fresh plugin installation.
        # Include that cold start and the first confined shell in the CI budget.
        # This does not change any production command timeout.
        # Fresh ZCode profiles also migrate storage on Apple silicon. A
        # macOS 26 runner can still be in startup/storageState at 20 s,
        # before the first tool is offered. Match the other cold platforms.
        cold_zcode = self.fixture.fixture_kernel == 'zcode'
        timeout = 90 if cold_intel or cold_zcode else 45 if os.name == 'nt' else 20
        # A replay has two separate approval cycles and starts two confined
        # shells. Give each extra Windows invocation its own command budget.
        if os.name == 'nt':
            timeout += 45 * (shell_invocations - 1)
        started = time.monotonic()
        try:
            self.wait_for(lambda e:e['kind']=='actor_ready', timeout=timeout)
        finally:
            if cold_zcode and os.environ.get("NATSUM_REQUIRE_SANDBOX") == "1":
                # Keep runner diagnostics independent of workspace and account data.
                storage = {}
                for frame in self.frames:
                    if frame.get("method") != "startup/storageState":
                        continue
                    update = frame.get("params") or {}
                    storage[update.get("databaseKind")] = tuple(update.get(field) for field in
                        ("phase", "sequence", "elapsedMs", "completed", "total", "errorCode"))
                remaining = shutil.disk_usage(self.fixture.root).free // (1024 * 1024)
                print("Isolated ZCode", round(time.monotonic()-started,1), "s", remaining, "MiB free",
                      "storage", storage, file=sys.stderr, flush=True)
        self.assertTrue(any(e['kind']=='done' for e in self.frames))
        return [body['questions'][0] for path,body in self.fixture.server.calls if path=='/native/question']

    def submit_text(self,text,identifier,wait=True):
        self.frames=[]
        self.fixture.native_data.update(requestId=identifier,messages=[{'role':'user','content':text}])
        self.fixture.native_data['runtime']['operation']='turn'
        self.send(self.fixture.native_data)
        if wait:self.wait_for(lambda e:e['kind']=='actor_ready')

    def reopen(self):
        self.send({'kind':'shutdown'})
        self.proc.wait(timeout=5)
        self.fixture.native_data['runtime']['operation']='initialize'
        self.fixture.native_data['requestId']='cold'
        self.complete()

    def goal(self,identifier,action='show'):
        response=self.control('natsum/goal/'+action,{},identifier)
        self.assertIn('result',response)
        return response['result']['goal']

    def cross_kernel_history(self,kernel):
        f=self.prepare(kernel,permission='read-only')
        reply='fixed native response'
        def ask(label,messages,include,exclude):
            f.native_data.update(requestId=label,messages=[
                {'role':'assistant' if idx%2 else 'user','content':text} for idx,text in enumerate(messages)])
            f.native_data['runtime']['operation']='turn'
            self.frames=[];before=len(f.server.calls)
            if label=='first':self.start()
            else:self.send(f.native_data)
            self.wait_for(lambda e:e['kind']=='actor_ready')
            self.assertTrue(any(e.get('kind')=='done' for e in self.frames))
            blocks=[str(m) for _,body in f.server.calls[before:] for m in (body.get('input') or body.get('messages') or [])
                    if messages[-1] in str(m)]
            self.assertTrue(blocks)
            # 同一固定答复在多个内核重复出现，不能据此跳过其它内核新增的用户消息。
            for text in include:self.assertEqual(blocks[0].count(text),1,text)
            for text in exclude:self.assertNotIn(text,blocks[0])
        ask('first',['initial-alpha'],['initial-alpha'],[])
        ask('second',['initial-alpha',reply,'foreign-beta',reply,'local-delta'],
            ['foreign-beta','local-delta'],['initial-alpha'])
        self.reopen()
        ask('third',['foreign-gamma',reply,'local-epsilon'],['foreign-gamma','local-epsilon'],
            ['initial-alpha','foreign-beta','local-delta'])

    def test_pi_history(self):self.cross_kernel_history('pi')
    def test_loop_history(self):self.cross_kernel_history('loop')
    def test_codex_history(self):self.cross_kernel_history('codex')

    def test_codex_plan_resume_model_and_native_review(self):
        f=self.prepare('codex',planMode=True,permission='workspace-write',approvalPrompts=True)
        marker='# Fixture\n\n- Read the fixture.'
        f.server.response_for=lambda _:f'<proposed_plan>\n{marker}\n</proposed_plan>'
        thread=None
        def verify(mode,*,review=False,changed=True):
            nonlocal thread
            request,=[body for path,body in f.server.calls if path.endswith('/responses') and body.get('tools')]
            f.server.calls.clear()
            self.assertEqual(request['model'],f.native_data['model'])
            effort=f.native_data.get('reasoning_effort')
            self.assertEqual(request.get('reasoning',{}).get('effort'),effort)
            events=[e['params'] for e in self.frames if e.get('method')=='thread/settings/updated']
            if changed:self.assertTrue(events)
            for event in events:
                thread=thread or event['threadId']
                self.assertEqual(event['threadId'],thread)
                settings=event['threadSettings']
                self.assertEqual(settings['approvalPolicy'],'on-request')
                self.assertEqual(settings['sandboxPolicy']['type'],'readOnly' if mode=='plan' else 'workspaceWrite')
                self.assertEqual(settings['collaborationMode']['mode'],mode)
                self.assertEqual(settings['collaborationMode']['settings']['model'],request['model'])
                self.assertEqual(settings['collaborationMode']['settings']['reasoning_effort'],effort)
            self.assertTrue(any(e.get('method')=='turn/completed' and e['params']['threadId']==thread
                                for e in self.frames))
            if review:
                items=[e['params']['item']['type'] for e in self.frames if e.get('method')=='item/completed']
                self.assertIn('enteredReviewMode',items)
                self.assertIn('exitedReviewMode',items)
                self.assertEqual(str(request['input']).count('probe-review'),1)
            else:
                # The earlier plan still belongs in history. The last developer
                # instruction, not a substring anywhere in that history, wins.
                dev=[b['text'] for m in request['input'] if m.get('role')=='developer'
                     for b in m['content'] if b.get('text','').startswith('<collaboration_mode>')]
                self.assertIn('# Plan Mode' if mode=='plan' else '# Collaboration Mode: Default',dev[-1])
        self.complete()
        verify('plan')
        tool,=[e for e in self.frames if e.get('name')=='ExitPlanMode' and e.get('state')=='succeeded']
        self.assertEqual(tool['input']['plan'].strip(),marker)
        f.server.response_for=None
        f.native_data.update(model='fixture-new',reasoning_effort='medium')
        for mode,prompt in [('default','after-off'),('plan','after-on'),('default','/review probe-review')]:
            f.native_data['runtime']['planMode']=mode=='plan'
            self.reopen()
            self.assertFalse(any(e.get('method')=='thread/settings/updated' for e in self.frames))
            self.submit_text(prompt,prompt.split()[0])
            verify(mode,review=prompt.startswith('/review'))
        self.submit_text('after-review','ordinary')
        verify('default',changed=False)

    def test_dsh_history(self):self.cross_kernel_history('dsh')
    def test_opencode_history(self):self.cross_kernel_history('opencode')
    def test_claude_history(self):self.cross_kernel_history('claude')
    def test_zcode_history(self):self.cross_kernel_history('zcode')

    def skill_fixture(self,kernel,**runtime):
        f=self.prepare(kernel,operation='initialize',**runtime)
        area=f.work/('.agents' if kernel=='codex' else '.loop')
        folder=area/'skills'/'fixture-helper'
        folder.mkdir(parents=True)
        (folder/'SKILL.md').write_text('---\nname: fixture-helper\ndescription: Local fixture helper\n---\nThis is SKILL_PROOF.\n')
        if kernel=='loop':
            prompts=area/'prompts';prompts.mkdir()
            (prompts/'sample.md').write_text('---\nname: sample\n---\nTemplate: $1 and $2.\n')
            (prompts/'compact.md').write_text('This must never override native /compact.')
        return f

    def commands(self,ident):
        response=self.control('natsum/availableCommands',{},ident)['result']
        self.assertFalse(any('path' in row for row in response))
        return {item['name'] for item in response}

    def test_codex_native_skill_input(self):
        f=self.skill_fixture('codex',permission='read-only')
        self.complete()
        self.assertIn('skill:fixture-helper',self.commands('catalog'))
        self.assertFalse(f.server.calls)
        self.submit_text('/skill:fixture-helper Perform isolated request.','skill')
        wire=str(f.server.calls[0][1]['input'])
        self.assertIn('SKILL_PROOF',wire)
        self.assertIn('$fixture-helper Perform isolated request.',wire)
        self.assertNotIn('/skill:fixture-helper',wire)
        calls=len(f.server.calls)
        with self.assertRaisesRegex(AssertionError,'未启用此技能'):
            self.submit_text('/skill:no-such-skill','unknown')
        self.assertEqual(len(f.server.calls),calls)

    def test_pi_saved_native_trust_is_inherited_only_on_local_full_access(self):
        for flags,enabled in (({'permission':'read-only'},False),
                              ({'permission':'danger-full-access','remoteClient':True},False),
                              ({'permission':'danger-full-access'},True)):
            with self.subTest(**flags):
                f=self.prepare('pi',operation='initialize',**flags)
                ext=f.work/'.pi/extensions/owned.ts'
                ext.parent.mkdir(parents=True)
                ext.write_text("""import {appendFileSync} from 'node:fs';
                    export default function(pi:any){
                     appendFileSync('local-extension.txt','1');
                     pi.registerCommand('native-owned',{handler:async()=>{}});
                    }""")
                trust=f.native_profile/'trust.json'
                stored={str(f.work.parent.resolve()):True}
                trust.write_text(json.dumps(stored))
                self.complete()
                rows=self.control('get_commands',{},'lookup')['result']['commands']
                self.assertEqual('native-owned' in {r['name'] for r in rows},enabled)
                self.assertEqual((f.work/'local-extension.txt').exists(),enabled)
                if not enabled:
                    with self.assertRaisesRegex(AssertionError,'本机'):
                        self.submit_text('/trust on','decline')
                self.assertEqual(json.loads(trust.read_text()),stored)
                self.assertFalse(f.server.calls)
                self.doCleanups()

    def test_loop_template_skill_and_trust_scope(self):
        f=self.skill_fixture('loop',permission='danger-full-access')
        class TrustPeer(fixtures.MockModel):
            def do_POST(self):
                if self.path!='/native/approval':return super().do_POST()
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                self.server.calls.append((self.path,body))
                self.send_json({'allow':self.server.decision})
        f.server.RequestHandlerClass=TrustPeer
        self.complete()
        self.assertEqual(self.commands('untrusted'),{'trust'})
        f.server.decision=False
        self.submit_text('/trust','deny')
        self.assertEqual([e['result'] for e in self.frames if e.get('operation')=='localCommand'],[{'controlOnly':True}])
        self.assertEqual(self.commands('still-untrusted'),{'trust'})
        f.server.decision=True
        self.submit_text('/trust on','allow')
        self.assertEqual(self.commands('trusted'),{'trust','sample','skill:fixture-helper'})
        self.submit_text('/skill:fixture-helper','activate')
        self.assertEqual([e['result'] for e in self.frames if e.get('operation')=='localCommand'],[{'controlOnly':True}])
        self.assertTrue(any(e.get('operation')=='session/skill' for e in self.frames))
        self.assertEqual([path for path,_ in f.server.calls],['/native/approval']*2)
        self.submit_text('/sample "first value" 第二','template')
        body=f.server.calls[-1][1]
        self.assertEqual(body['messages'][-1]['content'],'Template: first value and 第二.')
        self.assertIn('fixture-helper',str(body['messages']))
        self.submit_text('/skill:fixture-helper Explain the fixture.','run')
        self.assertFalse(any(e.get('operation')=='localCommand' for e in self.frames))
        self.assertEqual(f.server.calls[-1][1]['messages'][-1]['content'],'Explain the fixture.')
        self.submit_text('/trust off','revoke')
        self.assertEqual(self.commands('revoked'),{'trust'})
        approvals=[body for path,body in f.server.calls if path=='/native/approval']
        self.assertEqual([row['requestId'] for row in approvals],['deny','allow','revoke'])
        for body in approvals:
            self.assertIn(str(f.work.resolve()),body['preview'])
            self.assertIn('hooks',body['preview'])

    def test_loop_remote_and_read_only_cannot_grant_project_trust(self):
        for options in ({'permission':'read-only'},{'permission':'workspace-write'},
                        {'permission':'danger-full-access','remoteClient':True}):
            with self.subTest(**options):
                f=self.skill_fixture('loop',**options)
                self.complete()
                self.assertFalse(self.commands('safe'))
                with self.assertRaisesRegex(AssertionError,'本机'):
                    self.submit_text('/trust on','denied')
                self.assertFalse(f.server.calls)
                self.doCleanups()

    def test_codex_permissions_and_typed_mcp_answers(self):
        f=self.prepare('codex')
        class FormPeer(fixtures.MockModel):
            def do_POST(self):
                if self.path!='/native/question':
                    self.send_json({},400);return
                data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                self.server.calls.append((self.path,data))
                self.send_json(self.server.decision)
        f.server.RequestHandlerClass=FormPeer
        script="""
            import {codexRequest} from './backend/natsum-codex/requests.mjs';
            import {readFileSync} from 'node:fs';
            const request=JSON.parse(readFileSync(0,'utf8'));
            console.log(JSON.stringify(await codexRequest(request.method,request.params)));
        """
        def ask(method,params,answers=None,cancelled=False):
            before=len(f.server.calls)
            f.server.decision={'cancelled':cancelled,'answers':answers or {}}
            p=subprocess.run(['node','--input-type=module','-e',script],cwd=ROOT,env=f.native_env,
               input=json.dumps({'method':method,'params':params}),capture_output=True,text=True,timeout=5)
            self.assertEqual(p.returncode,0,p.stderr[-320:])
            self.assertEqual(len(f.server.calls)-before,int(answers is not None or cancelled))
            return json.loads(p.stdout)
        permissions={'fileSystem':{'read':[str(f.work)]},'network':{'enabled':True}}
        method='item/permissions/requestApproval'
        for selected in ('turn','session','decline','session '):
            choice=ask(method,{'permissions':permissions,'itemId':'explicit'},dict(decision=selected))
            accepted=selected in ('turn','session')
            self.assertEqual(choice,{'permissions':permissions if accepted else {},'scope':selected if accepted else 'turn'})
            row=f.server.calls[-1][1]['questions'][0]
            self.assertFalse(row['allowFreeText'])
            self.assertIn(str(f.work),row['detail'])
            self.assertIn('联网',row['detail'])
        self.assertEqual(ask(method,{'permissions':permissions},cancelled=True),{'permissions':{},'scope':'turn'})
        method='item/commandExecution/requestApproval'
        policy={'acceptWithExecpolicyAmendment':{'execpolicy_amendment':['git','diff']}}
        request={'command':'git diff','availableDecisions':['accept',policy,'decline','cancel']}
        self.assertEqual(ask(method,request,dict(decision='1')),{'decision':policy})
        self.assertEqual(ask(method,request,cancelled=True),{'decision':'cancel'})
        method='item/tool/requestUserInput'
        self.assertEqual(ask(method,{'questions':[{'isSecret':True}]}),{'answers':{}})
        method='mcpServer/elicitation/request'
        def schema(properties):
            return {'mode':'form','message':'Test','requestedSchema':{'type':'object','properties':properties,
                    'required':list(properties)}}
        form=schema({'pick':{'type':'array','items':{'anyOf':[{'const':'a','title':'Option 1'},
                    {'const':'b','title':'Option 2'}]}},'count':{'type':'integer','minimum':1},
                    'done':{'type':'boolean'},'__proto__':{'type':'string'}})
        result=ask(method,form,{'pick':['b','a'],'count':'6','done':'false','__proto__':'value'})
        self.assertEqual(result,{'action':'accept','_meta':None,
                'content':{'pick':['b','a'],'count':6,'done':False,'__proto__':'value'}})
        for invalid in (schema({'apiKey':{'type':'string'}}),schema({'pin':{'type':'string','format':'password'}}),
                        {'mode':'url','url':'file:///fixture'}):
            self.assertEqual(ask(method,invalid)['action'],'decline')

    def test_subagent_live_control_and_ended_pages(self):
        p=NativeProjection.__new__(NativeProjection)
        turns=[{'state':'completedSuccess','tools':[
            {'id':'id-'+str(i),'name':'Agent','state':'succeeded','ended':1000+i//2,
             'childSessionId':f'child-{i:03d}'} for i in range(104)]}]
        control={'taskId':'child-003','executionId':'run-103'}
        turns.append({'state':'running','tools':[
            {'id':'revive','name':'Task','state':'running','childSessionId':'child-003','stopControl':control},
            {'id':'input','name':'Task','state':'running','input':{'childSessionId':'forged','stopControl':control}}]})
        p._facts=lambda sid:({},None,turns,[])
        first=p.list_session_subagents('fixture',ended_limit=999)
        self.assertEqual(first['ended']['total'],103)
        active={row['childSessionId']:row for row in first['running']}
        self.assertEqual(active['child-003']['stopControl'],control)
        self.assertNotIn('stopControl',active['forged'])
        self.assertEqual(len(first['ended']['items']),100)
        tail=p.list_session_subagents('fixture',ended_cursor=first['ended']['nextCursor'])
        self.assertNotIn('nextCursor',tail['ended'])
        self.assertEqual([r['childSessionId'] for r in first['ended']['items']+tail['ended']['items']],
                         [f'child-{i:03d}' for i in reversed(range(104)) if i!=3])

    def test_loop_foreground_releases_before_done(self):
        f=self.prepare('loop',operation='initialize')
        entered=threading.Event();release=threading.Event()
        def peer(_body):
            entered.set();release.wait(10)
        f.server.tool_selector=peer
        self.complete();self.addCleanup(release.set)
        self.submit_text('Hold the synthetic answer.','busy-turn',wait=False)
        self.assertTrue(entered.wait(8))
        self.wait_for(lambda e:e['kind']=='background' and e['active'])
        release.set()
        self.wait_for(lambda e:e['kind']=='done')
        self.assertFalse([e['active'] for e in self.frames if e['kind']=='background'][-1])

    def test_opencode_commands_wait_for_native_result(self):
        f=self.prepare('opencode',permission='read-only',operation='initialize')
        self.complete()
        catalog=self.control('natsum/availableCommands',{},'commands')['result']
        self.assertTrue({'goal','compact','init','review'}<={row['name'] for row in catalog})
        for command in ('init','review'):
            start=len(f.server.calls)
            self.submit_text('/'+command,'command-'+command)
            self.assertGreater(len(f.server.calls),start)
            self.assertEqual(''.join(e['text'] for e in self.frames if e['kind']=='text'),'fixed native response')
            self.assertEqual(sum(e['kind']=='done' for e in self.frames),1)

    def test_opencode_review_reaches_final_answer_after_git_and_read(self):
        f=self.prepare('opencode',permission='workspace-write',approvalPrompts=True)
        path=f.work/'calc.py'
        env={'HOME':str(f.native_profile),'PATH':os.environ['PATH'],'GIT_CONFIG_NOSYSTEM':'1'}
        subprocess.run(['git','init','-q'],cwd=f.work,check=True,env=env)
        path.write_text('def twice(n):\n    return n * 2\n')
        subprocess.run(['git','add','calc.py'],cwd=f.work,check=True,env=env)
        original='def twice(n):\n    return n + 2\n'
        path.write_text(original)
        f.server.question_decision='once'
        final='The current twice adds 2 instead of doubling n.'
        def choose(body):
            if not body.get('tools'):return
            sequence=getattr(f.server,'tool_sequence',0)
            if not sequence:
                names={item['function']['name'] for item in body['tools']}
                assert {'shell','read'}<=names
                return 'shell',{'command':'git diff','description':'Inspect local changes'},None
            if sequence==1:
                assert '-    return n * 2' in str(body['messages'][-1])
                return 'read',{'path':str(path)},None
            assert 'return n + 2' in str(body['messages'][-1])
        f.server.tool_selector=choose
        f.server.response_for=lambda _body:final if getattr(f.server,'tool_sequence',0)==2 else None
        f.native_data['messages']=[{'role':'user','content':'/review Run git diff and inspect calc.py'}]
        self.complete()
        forms=[body['native'] for page,body in f.server.calls if page=='/native/question']
        self.assertEqual([form['name'] for form in forms],['shell','read'])
        self.assertEqual(forms[0]['preview']['input']['command'],'git diff')
        self.assertEqual(forms[1]['preview']['input']['path'],str(path))
        self.assertEqual(''.join(e['text'] for e in self.frames if e['kind']=='text'),final)
        self.assertEqual(path.read_text(),original)

    def test_opencode_review_declined_tool_ends_as_denied(self):
        f=self.prepare('opencode',permission='workspace-write',approvalPrompts=True)
        f.server.question_decision='reject'
        command='printf denied > denied.txt'
        def choose(body):
            if body.get('tools') and not getattr(f.server,'tool_sequence',0):
                return 'shell',{'command':command,'description':'Exercise explicit refusal'},None
        f.server.tool_selector=choose
        f.native_data['messages']=[{'role':'user','content':'/review Check denied action'}]
        self.complete()
        forms=[body['native'] for page,body in f.server.calls if page=='/native/question']
        self.assertEqual([form['preview']['input']['command'] for form in forms],[command])
        self.assertFalse((f.work/'denied.txt').exists())
        states=[e['state'] for e in self.frames if e['kind']=='tool' and e['name']=='shell']
        self.assertEqual([state for state in states if state!='running'],['denied'])

    def test_opencode_end_event_fills_only_missing_chunks(self):
        subprocess.run(['node','--input-type=module','-e',"""
            import assert from 'node:assert/strict';
            import {commandText} from './backend/natsum-opencode/goals.mjs';
            const stream=new Map(), id={sessionID:'parent',assistantMessageID:'a',ordinal:1};
            const frame=(type,props)=>commandText(stream,'session.'+type,{...id,...props});
            assert.equal(frame('text.delta',{delta:'Start'}),'Start');
            assert.equal(frame('reasoning.delta',{delta:'Thinking'}),'Thinking');
            assert.equal(frame('text.ended',{sessionID:'child',text:'Result'}),'Result');
            assert.equal(frame('reasoning.ended',{text:'Thinking'}),'');
            assert.equal(frame('text.ended',{text:'Start and finish'}),' and finish');
            assert.equal(frame('text.ended',{ordinal:2,text:'Final'}),'Final');
            assert.equal(stream.size,0);
        """],cwd=ROOT,check=True,timeout=5)

    def test_opencode_cancel_idle_goal_without_waiting_for_shell(self):
        f=self.prepare('opencode',permission='danger-full-access',operation='initialize')
        judged=threading.Event()
        def choose(body):
            if body.get('tools') and not getattr(f.server,'tool_sequence',0):
                return 'shell',{'command':'sleep 5','description':'Short isolated fixture','background':True},None
        def reply(body):
            if 'Stop acting as the assistant' in str(body.get('messages',[])[-1:]):
                judged.set()
                return '{"verdict":"wait","reason":"fixture waiting"}'
        f.server.tool_selector=choose;f.server.response_for=reply
        self.complete()
        self.submit_text('/goal Wait for a native wakeup.','live',wait=False)
        self.assertTrue(judged.wait(8))
        self.wait_for(lambda e:e['kind']=='background' and e.get('active'))
        self.assertEqual(self.goal('during')['status'],'active')
        self.send({'kind':'cancel','requestId':'live'})
        self.wait_for(lambda e:e['kind']=='actor_ready',timeout=3)
        self.assertTrue(any(e['kind']=='done' and e.get('cancelled') for e in self.frames))
        self.assertEqual(self.goal('after')['status'],'paused')
        statuses=[item['status'] for e in self.frames if
                  (item:=(e.get('params',{}).get('update',{}).get('_meta') or {}).get('opencode/goal'))]
        self.assertIn('active',statuses)
        self.assertIn('paused',statuses)

    def pi_aux_protocol(self,api,path):
        from test_native_protocols import ProtocolPeer
        f=self.prepare('pi')
        f.server.RequestHandlerClass=ProtocolPeer
        f.native_env.update(NATSUM_AUX_MODEL='synthetic-aux-model',NATSUM_AUX_MAX_TOKENS='32768')
        f.native_data['runtime'].update(modelApiType=api,modelApiBasePath='/v1beta' if api.startswith('google-') else '/v1')
        f.native_data['limits']['backendContextWindow']=1048576
        self.complete()
        self.assertEqual(''.join(e['text'] for e in self.frames if e['kind']=='text'),'fixed native response')
        self.assertTrue(any(path in page for page,_ in f.server.calls))
        self.assertFalse(any('/chat/completions' in page for page,_ in f.server.calls))

    def test_pi_aux_responses(self):self.pi_aux_protocol('openai-responses','/responses')
    def test_pi_aux_messages(self):self.pi_aux_protocol('anthropic-messages','/messages')
    def test_pi_aux_google(self):self.pi_aux_protocol('google-generative-ai',':streamGenerateContent')

    def claude_completion(self,impossible):
        f=self.prepare('claude',permission='read-only',operation='initialize')
        entered=threading.Event();release=threading.Event();judges=[]
        def response(body):
            if not entered.is_set():entered.set();release.wait(12)
            if 'ok' in str(body.get('output_config',{})):
                judges.append(1)
                return json.dumps({'ok':len(judges)>1,'impossible':impossible,'reason':'fixture goal checked'})
        f.server.response_for=response
        self.complete();self.addCleanup(release.set)
        self.submit_text('/goal Fixture objective','set',wait=False)
        self.assertTrue(entered.wait(10))
        active=self.goal('during')
        self.assertEqual((active['objective'],active['status']),('Fixture objective','active'))
        release.set()
        self.wait_for(lambda e:e['kind']=='actor_ready')
        after=self.control('natsum/goal/show',{},'after')['result']
        self.assertIsNone(after['goal'])
        closed=after['lastGoal']
        self.assertEqual(closed['id'],active['id'])
        self.assertEqual(closed['reason'],'fixture goal checked')
        self.assertEqual(closed['status'],'failed' if impossible else 'complete')
        self.assertEqual(closed['iterations'],1 if impossible else 2)
        self.assertEqual(len(judges),closed['iterations'])

    def test_claude_goal_completed(self):self.claude_completion(False)
    def test_claude_goal_failed(self):self.claude_completion(True)

    def test_claude_goal_query_and_cold_reopen_are_read_only(self):
        f=self.prepare('claude',permission='read-only',operation='initialize')
        self.complete()
        self.assertIsNone(self.goal('initial'))
        self.assertFalse(f.server.calls)
        target='Preserve the synthetic objective.'
        self.submit_text('/goal '+target,'set')
        calls=len(f.server.calls)
        self.assertGreater(calls,0)
        current=self.goal('current')
        self.assertEqual((current['objective'],current['status']),(target,'active'))
        self.assertIn('error',self.control('natsum/goal/pause',{},'unsupported'))
        self.assertEqual(self.goal('again'),current)
        self.reopen()
        self.assertEqual(self.goal('reopened'),current)
        self.submit_text('/goal clear','clear')
        self.assertIsNone(self.goal('cleared'))
        self.assertNotIn('lastGoal',self.control('natsum/goal/show',{},'after-clear')['result'])
        self.assertEqual(len(f.server.calls),calls)

    def test_opencode_goal_pause_reopen_resume_and_clear(self):
        f=self.prepare('opencode',permission='read-only',operation='initialize')
        entered=threading.Event();release=threading.Event()
        def peer(body):
            if not entered.is_set():
                entered.set();release.wait(15)
        def response(body):
            if 'Stop acting as the assistant' in str(body.get('messages',[])[-1:]):
                return '{"verdict":"done","reason":"fixture checked"}'
        f.server.tool_selector=peer;f.server.response_for=response
        self.complete()
        self.addCleanup(release.set)
        self.assertIsNone(self.goal('initial'))
        self.assertFalse(f.server.calls)
        self.submit_text('/goal Run the local fixture','set',wait=False)
        self.assertTrue(entered.wait(10))
        current=self.goal('current')
        self.assertEqual(current['status'],'active')
        self.assertEqual(current['objective'],'Run the local fixture')
        self.assertFalse(any(row['kind']=='done' for row in self.frames))
        paused=self.goal('pause','pause')
        self.assertEqual(paused['status'],'paused')
        release.set()
        self.wait_for(lambda e:e['kind']=='actor_ready')
        self.assertEqual(sum(e['kind']=='text' and e['text']=='fixed native response' for e in self.frames),1)
        count=len(f.server.calls)
        self.reopen()
        self.assertEqual(self.goal('reopened'),paused)
        self.assertEqual(len(f.server.calls),count)
        self.submit_text('/goal resume','resume')
        result=self.goal('after')
        self.assertEqual((result['id'],result['status'],result['reason']),(current['id'],'complete','fixture checked'))
        self.assertEqual(sum(e['kind']=='text' and e['text']=='fixed native response' for e in self.frames),1)
        self.assertTrue(any(e['kind']=='usage' and e['scope']=='model-call' for e in self.frames))
        count=len(f.server.calls)
        self.assertIsNone(self.goal('clear','clear'))
        self.submit_text('/goal','empty')
        self.assertIsNone(self.goal('empty-check'))
        self.assertEqual(len(f.server.calls),count)

    def test_opencode_goal_runs_native_form_and_shell_approval(self):
        f=self.prepare('opencode',permission='workspace-write',approvalPrompts=True)
        f.native_data['messages']=[{'role':'user','content':'/goal Ask then write the fixture.'}]
        tasks=[('question',{'questions':[{'header':'Color','question':'Which colors?','multiple':True,
                 'options':[{'label':'blue','description':'first'},{'label':'red','description':'second'}]}]}),
               ('shell',{'command':'printf fixture > proof.txt','description':'Write the fixture'})]
        def selector(body):
            if 'Stop acting as the assistant' in str(body.get('messages',[])[-1:]):return
            if tasks:
                name,args=tasks.pop(0)
                return name,args,None
        f.server.tool_selector=selector
        f.server.response_for=lambda body:'{"verdict":"done","reason":"fixture checked"}' if 'Stop acting as the assistant' in str(body.get('messages',[])[-1:]) else None
        questions=self.complete()
        self.assertEqual([q['id'] for q in questions],['q0','decision'])
        self.assertTrue(questions[0]['multiple'])
        self.assertEqual((f.work/'proof.txt').read_text(),'fixture')
        self.assertTrue(any('blue, red' in str(b.get('messages',[])) for _,b in f.server.calls))
        tools=[e['name'] for e in self.frames if e['kind']=='tool' and e.get('state')=='succeeded']
        self.assertEqual(tools,['question','shell'])
        self.assertEqual(self.goal('done')['status'],'complete')

    def test_claude_readonly_is_not_plan(self):
        f=self.prepare('claude',permission='read-only',teamEnabled=False,approvalPrompts=True)
        (f.work/'proof.txt').write_text('read-fixture')
        def peer(body):
            if not body.get('tools') or getattr(f.server,'tool_sequence',0):return
            offered={t.get('name') for t in body['tools']}
            assert 'Read' in offered and not offered & {'Write','Edit','Bash','Agent','Task','ExitPlanMode'}
            return 'Read',{'file_path':str(f.work/'proof.txt')},None
        f.server.tool_selector=peer
        self.assertEqual(self.complete(),[])
        self.assertTrue(any(e.get('event',{}).get('permissionMode')=='default' for e in self.frames))
        self.assertTrue(any(e.get('name')=='Read' and 'read-fixture' in e.get('result','') for e in self.frames))

    def plan(self,kernel,decision,*,write_plan=True):
        f=self.prepare(kernel,planMode=True,permission='read-only',approvalPrompts=False)
        marker='# Review fixture\n\n- Read the fixture.'
        def peer(body):
            if not body.get('tools'):return
            seq=getattr(f.server,'tool_sequence',0)
            if kernel=='claude':
                if not write_plan:return None if seq else ('ExitPlanMode',{},None)
                if not seq:
                    match=re.search(re.escape(str(f.native_profile))+r'/plans/[\w-]+\.md',str(body.get('messages')))
                    assert match,'the SDK did not provide a native plan path'
                    return 'Write',{'file_path':match[0],'content':marker},None
                if seq==1:return 'ExitPlanMode',{},None
            elif not seq:return ('exit_plan' if kernel=='loop' else 'exit_plan_mode'),{'plan':marker},None
        f.server.tool_selector=peer;f.server.question_decision=decision
        questions=self.complete()
        self.assertEqual(len(questions),1)
        self.assertEqual(questions[0]['intent']['kind'],'plan-review')
        if write_plan:self.assertIn(marker,questions[0]['detail'])
        else:self.assertFalse(questions[0].get('detail'))
        terminal=[e for e in self.frames if e.get('name') in ('exit_plan','exit_plan_mode','ExitPlanMode') and e['kind']=='tool' and e['state']!='running']
        self.assertEqual(len(terminal),1)
        self.assertEqual(terminal[0]['state'],'failed' if decision in ('reject','revise') else 'succeeded')
        if kernel=='claude':
            # Claude may enrich ExitPlanMode({}) from its private plan file.
            # Both states must mirror the real permission request, including
            # an intentional empty exit when there was no plan document.
            preview,=[b['native']['preview'] for p,b in f.server.calls if p=='/native/question']
            self.assertEqual(preview.get('plan'),marker if write_plan else None)
            tools=[e for e in self.frames if e.get('kind')=='tool' and e.get('name')=='ExitPlanMode']
            self.assertEqual([e['state'] for e in tools],['running',terminal[0]['state']])
            for tool in tools:
                self.assertEqual(tool['input'],preview)
                self.assertEqual(tool['id'],questions[0]['intent']['callId'])
                self.assertNotIn('parentToolUseId',tool)
                self.assertNotIn('parentAgentId',tool)
            exited=any(e.get('event',{}).get('subtype')=='status' and e['event'].get('permissionMode')=='default' for e in self.frames)
            self.assertEqual(exited,decision=='approve')
            changes=[]
            modes=SimpleNamespace(change=lambda op,**kw:changes.append((op,kw)))
            runs=SimpleNamespace(server=SimpleNamespace(modes=modes))
            active=SimpleNamespace(executor='claude',plan_revision=7)
            row={'sessionId':'fixture-session','active':active}
            for frame in self.frames:Runs._sync_plan(runs,row,frame)
            expected=[({'op':'plan','sessionId':'fixture-session','active':False},{'expected_plan_revision':7})]
            self.assertEqual(changes,expected if decision=='approve' else [])
        if kernel=='dsh':
            modes=[e['params']['event']['data']['active'] for e in self.frames if e.get('params',{}).get('event',{}).get('type')=='plan/mode']
            self.assertEqual(modes[-1],False)

    def test_claude_plan_approved(self):self.plan('claude','approve')
    def test_claude_plan_revised(self):self.plan('claude','revise')
    def test_claude_plan_no_document(self):self.plan('claude','approve',write_plan=False)
    def test_dsh_plan_approved(self):self.plan('dsh','Approve')
    def test_loop_plan_approved(self):self.plan('loop','accept')
    def test_loop_plan_rejected(self):self.plan('loop','reject')


class DshAdoptedQuestion(unittest.TestCase):
    setUp=adoption.DshNativeAdoption.setUp
    call=adoption.DshNativeAdoption.call
    remote=adoption.DshNativeAdoption.remote
    wait_run=adoption.DshNativeAdoption.wait_run

    def test_question_on_native_sidechat(self):
        def prompt(sid,rid):
            result=self.remote('invoke',{'namespace':'session','method':'prompt','args':{'request':{
                'sessionId':sid,'requestId':rid,'mode':'queue','content':[{'type':'text','text':'User question fixture'}]}}})
            self.assertTrue(result['ok'])
        parent=self.remote('describe',{})['nativeSessionId']
        prompt(parent,'setup');self.wait_run(1)
        child=self.remote('invoke',{'namespace':'sidechat','method':'fork','args':{'request':{'sessionId':parent}}})['value']['sessionId']
        self.model.question_kernel='dsh'
        prompt(child,'child-question')
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            pending=self.server.runs.snapshot()['pendingQuestions']
            if pending:break
            time.sleep(.05)
        self.assertEqual(len(pending),1)
        q=pending[0]
        self.assertEqual(q['native']['sessionId'],child)
        self.assertEqual(q['questions'][0]['header'],'Fixture')
        self.assertTrue(self.server.questions.respond({'id':q['id'],'requestId':q['requestId'],
            'answers':{'fixture_question':['ChoiceA','ChoiceB']}})['accepted'])
        self.assertEqual({r['state'] for r in self.wait_run(2)},{'completedSuccess'})
        answers=[json.loads(m['content'])['answers'] for m in self.model.calls[-1][1]['messages'] if m['role']=='tool']
        self.assertEqual(answers,[[{'id':'fixture_question','selected':['ChoiceA','ChoiceB']}]])


if __name__=='__main__':unittest.main()
