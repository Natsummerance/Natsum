"""Native protocols against a deterministic HTTP peer, never real inference or user data."""
import http.server
import json
import os
import queue
import signal
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
class MockModel(http.server.BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def log_message(self,*_):pass
    def handle(self):
        try:super().handle()
        except (ConnectionResetError,BrokenPipeError):pass
    def do_GET(self):
        self.send_json({'object':'list','data':[{'id':'fixture-model','object':'model'}]})
    def send_json(self,body,status=200):
        raw=json.dumps(body).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))))
        self.server.calls.append((self.path,body))
        if self.path=='/native/approval':self.send_json({'allow':getattr(self.server,'allow_action',True)});return
        if self.path=='/native/question':
            answers={}
            for q in body['questions']:
                options=q.get('options') or []
                chosen=next((o for o in options if o['id']==getattr(self.server,'question_decision',None)),next((o for o in options if any(x in o['id'].lower() for x in ('allow','accept','yes'))),options[0] if options else {'id':'fixture text'}))['id']
                answers[q['id']]=[o['id'] for o in options] if q.get('multiple') else chosen
            self.send_json({'answers':answers,'cancelled':False});return
        if self.path.endswith('/count_tokens'):self.send_json({'input_tokens':30});return
        if body.get('model')==getattr(self.server,'aux_model',None) and getattr(self.server,'aux_failure',False):
            self.send_json({'error':{'type':'invalid_request_error','message':'Fixture auxiliary model unavailable'}},400);return
        reply_text=getattr(self.server,'auxiliary_text','## Objective\n- Preserve the fixture context.\n\n## Next Move\n- Continue the fixture task.') if body.get('model')==getattr(self.server,'aux_model',None) else 'fixed native response'
        if getattr(self.server,'summary_mode',False):reply_text='## Objective\n- Preserve the fixture context.'
        if response_for:=getattr(self.server,'response_for',None):
            reply_text=response_for(body) or reply_text
        kernel=getattr(self.server,'tool_kernel',None)
        names={'codex':'exec_command','claude':'Bash','dsh':'bash','opencode':'shell','loop':'bash','pi':'bash','zcode':'Bash'}
        wanted=names.get(kernel)
        question_kernel=getattr(self.server,'question_kernel',None)
        if question_kernel:wanted={'codex':'request_user_input','claude':'AskUserQuestion','dsh':'ask_user_question','opencode':'question','zcode':'AskUserQuestion'}[question_kernel]
        offered=[x.get('function',x).get('name') for x in body.get('tools',[])]
        dispatch=bool(wanted and wanted in offered and not getattr(self.server,'dispatched',False))
        if dispatch:
            self.server.dispatched=True
            arguments={'cmd':"printf native-tool-ok > native-proof.txt"} if kernel=='codex' else {'command':"printf native-tool-ok > native-proof.txt"}
            if kernel=='dsh':arguments['description']='Create the native shell fixture proof file'
            if getattr(self.server,'delay',0):arguments['cmd' if kernel=='codex' else 'command']=f'sleep {self.server.delay}; printf native-tool-ok > native-proof.txt'
            if getattr(self.server,'background',False):
                arguments['cmd' if kernel=='codex' else 'command']='sleep 2; printf native-tool-ok > native-proof.txt'
                if kernel in ('claude','dsh','zcode'):arguments['run_in_background']=True
                if kernel=='opencode':arguments['background']=True
                if kernel=='codex':arguments['yield_time_ms']=1000
        if dispatch and question_kernel:
            q={'question':'Choose fixture options?','header':'Fixture','options':[{'label':'ChoiceA','description':'First fixture option'},{'label':'ChoiceB','description':'Second fixture option'}]}
            if question_kernel in ('codex','dsh'):q['id']='fixture_question'
            if question_kernel in ('claude','zcode'):q['multiSelect']=True
            if question_kernel=='dsh':q['multi_select']=True
            if question_kernel=='opencode':q['multiple']=True
            arguments={'questions':[q]}
        namespace=None;call_id='call_fixture';item_id='fc_fixture'
        if selector:=getattr(self.server,'tool_selector',None):
            try:choice=selector(body)
            except AssertionError as error:
                self.send_json({'error':{'type':'invalid_request_error','message':str(error)}},400);return
            dispatch=choice is not None
            if dispatch:
                wanted,arguments,namespace=choice
                sequence=getattr(self.server,'tool_sequence',0)+1;self.server.tool_sequence=sequence
                call_id+='_'+str(sequence);item_id+='_'+str(sequence)
        if dispatch and self.path.split('?')[0].endswith('/responses'):
            call={'id':item_id,'type':'function_call','call_id':call_id,'name':wanted,'arguments':json.dumps(arguments),'status':'completed'}
            if namespace:call['namespace']=namespace
            frames=[{'type':'response.created','response':{'id':'resp_tool','object':'response','status':'in_progress','output':[]}},
             {'type':'response.output_item.added','output_index':0,'item':{**call,'arguments':'','status':'in_progress'}},
             {'type':'response.function_call_arguments.delta','item_id':item_id,'output_index':0,'delta':json.dumps(arguments)},
             {'type':'response.function_call_arguments.done','item_id':item_id,'output_index':0,'arguments':json.dumps(arguments)},
             {'type':'response.output_item.done','output_index':0,'item':call},
             {'type':'response.completed','response':{'id':'resp_tool','object':'response','status':'completed','output':[call],'usage':{'input_tokens':30,'output_tokens':12,'total_tokens':42,'input_tokens_details':{'cached_tokens':0},'output_tokens_details':{'reasoning_tokens':0}}}}]
            raw=''.join('event: '+f['type']+'\ndata: '+json.dumps(f)+'\n\n' for f in frames).encode()
        elif dispatch and self.path.split('?')[0].endswith('/messages'):
            frames=[{'type':'message_start','message':{'id':'msg_tool','type':'message','role':'assistant','model':'fixture-model','content':[],'stop_reason':None,'stop_sequence':None,'usage':{'input_tokens':30,'output_tokens':0}}},
             {'type':'content_block_start','index':0,'content_block':{'type':'tool_use','id':call_id,'name':wanted,'input':{}}},
             {'type':'content_block_delta','index':0,'delta':{'type':'input_json_delta','partial_json':json.dumps(arguments)}},
             {'type':'content_block_stop','index':0},{'type':'message_delta','delta':{'stop_reason':'tool_use','stop_sequence':None},'usage':{'output_tokens':12}},{'type':'message_stop'}]
            raw=''.join('event: '+f['type']+'\ndata: '+json.dumps(f)+'\n\n' for f in frames).encode()
        elif dispatch:
            base={'id':'fixture','object':'chat.completion.chunk','created':1,'model':'fixture-model'}
            frames=[{**base,'choices':[{'index':0,'delta':{'role':'assistant','tool_calls':[{'index':0,'id':call_id,'type':'function','function':{'name':wanted,'arguments':json.dumps(arguments)}}]},'finish_reason':None}]},
             {**base,'choices':[{'index':0,'delta':{},'finish_reason':'tool_calls'}],'usage':{'prompt_tokens':30,'completion_tokens':12,'total_tokens':42}}]
            if getattr(self.server,'tool_preface',None):frames[0]['choices'][0]['delta']['content']=self.server.tool_preface
            raw=(''.join('data: '+json.dumps(f)+'\n\n' for f in frames)+'data: [DONE]\n\n').encode()
        elif self.path.split('?')[0].endswith('/responses'):

            output={'id':'msg_fixture','type':'message','status':'completed','role':'assistant','content':[{'type':'output_text','text':reply_text,'annotations':[]}]}
            frames=[{'type':'response.created','response':{'id':'resp_fixture','object':'response','status':'in_progress','output':[]}},
             {'type':'response.output_item.added','output_index':0,'item':{**output,'status':'in_progress','content':[]}},
             {'type':'response.content_part.added','item_id':'msg_fixture','output_index':0,'content_index':0,'part':{'type':'output_text','text':'','annotations':[]}},
             {'type':'response.output_text.delta','item_id':'msg_fixture','output_index':0,'content_index':0,'delta':reply_text},
             {'type':'response.output_text.done','item_id':'msg_fixture','output_index':0,'content_index':0,'text':reply_text},
             {'type':'response.output_item.done','output_index':0,'item':output},
             {'type':'response.completed','response':{'id':'resp_fixture','object':'response','status':'completed','output':[output],'usage':{'input_tokens':30,'output_tokens':3,'total_tokens':33,'input_tokens_details':{'cached_tokens':0},'output_tokens_details':{'reasoning_tokens':0}}}}]
            raw=''.join('event: '+f['type']+'\ndata: '+json.dumps(f)+'\n\n' for f in frames).encode()
        elif self.path.split('?')[0].endswith('/messages'):
            frames=[{'type':'message_start','message':{'id':'msg_fixture','type':'message','role':'assistant','model':'fixture-model','content':[],'stop_reason':None,'stop_sequence':None,'usage':{'input_tokens':30,'output_tokens':0}}},
             {'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}},
             {'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':reply_text}},
             {'type':'content_block_stop','index':0},{'type':'message_delta','delta':{'stop_reason':'end_turn','stop_sequence':None},'usage':{'output_tokens':3}}, {'type':'message_stop'}]
            raw=''.join('event: '+f['type']+'\ndata: '+json.dumps(f)+'\n\n' for f in frames).encode()
        else:
            base={'id':'fixture','object':'chat.completion.chunk','created':1,'model':'fixture-model'}
            frames=[{**base,'choices':[{'index':0,'delta':{'role':'assistant','content':reply_text},'finish_reason':None}]},
             {**base,'choices':[{'index':0,'delta':{},'finish_reason':'stop'}],'usage':{'prompt_tokens':30,'completion_tokens':3,'total_tokens':33}}]
            raw=(''.join('data: '+json.dumps(f)+'\n\n' for f in frames)+'data: [DONE]\n\n').encode()
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)

class NativeHarness(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='natsum-native-test-');self.addCleanup(self.temp.cleanup)
        # Match the host Workspace, whose path is canonical even when the
        # Windows TEMP variable originally used an 8.3 directory alias.
        self.root=Path(self.temp.name).resolve();self.work=self.root/'workspace';self.work.mkdir()
        self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),MockModel);self.server.calls=[]
        threading.Thread(target=self.server.serve_forever,daemon=True).start();self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
    def prepare(self,kernel):
        command=[sys.executable,str(ROOT/'backend/natsum-loop/main.py')] if kernel=='loop' else ['node',str(ROOT/f'backend/natsum-{kernel}'/('native-runner.mjs' if kernel=='pi' else 'run.mjs' if kernel in ('codex','claude') else 'runner.mjs'))]
        profile=self.root/kernel;profile.mkdir()
        data={'model':'fixture-model','messages':[{'role':'user','content':'Give the fixture response.'}],'stream':True,'max_tokens':2048,'limits':{'contextWindow':262144,'maxOutputTokens':2048},'runtime':{'workspace':str(self.work),'profile':str(profile),'sessionId':'fixture-session','permission':'danger-full-access','preset':getattr(self,'preset','standard'),'planMode':getattr(self,'plan',False)}}
        env={**os.environ,'NATSUM_OPENAI_BASE_URL':f'http://127.0.0.1:{self.server.server_port}/v1','NATSUM_OPENAI_API_KEY':'fixture-key','NATSUM_NATIVE_PROFILE':str(profile),'HOME':str(profile),'XDG_DATA_HOME':str(profile/'data'),'XDG_CONFIG_HOME':str(profile/'config'),'XDG_STATE_HOME':str(profile/'state'),'XDG_CACHE_HOME':str(profile/'cache')}
        # Match start_native: do not inherit the test launcher's indexed Git
        # config, especially if the child shell redacts *_KEY_* variables.
        for key in tuple(env):
            if key.startswith("GIT_CONFIG_") or key in ("GIT_DIR","GIT_WORK_TREE","GIT_INDEX_FILE"):
                del env[key]
        env['CLAUDE_CODE_TMPDIR']=str(self.root/'scratch')
        env.pop('NATSUM_CC_SWITCH_FILE',None)
        self.native_command,self.native_data,self.native_env,self.native_profile=command,data,env,profile
    def exercise(self,kernel,repeat=True):
        self.prepare(kernel)
        command,data,env,profile=self.native_command,self.native_data,self.native_env,self.native_profile
        saved=None
        for turn in range(2 if repeat else 1):
            proc=subprocess.run(command,input=json.dumps(data)+'\n',text=True,capture_output=True,cwd=self.work,env=env,timeout=75)
            events=[json.loads(line) for line in proc.stdout.splitlines() if line.startswith('{')]
            self.last_events,self.last_stderr=events,proc.stderr
            self.assertEqual(proc.returncode,0,(kernel,events[-8:],proc.stderr[-1500:]))
            self.assertTrue(any(e.get('kind')=='done' for e in events),(kernel,events))
            self.assertIn('fixed native response',''.join(e.get('text','') for e in events if e.get('kind')=='text'),(kernel,events))
            state=json.loads((profile/'session.json').read_text())
            self.assertTrue(state['sessionId'])
            if saved:self.assertEqual(state['sessionId'],saved)
            saved=state['sessionId']
        calls=[b for p,b in self.server.calls if p!='/native/approval']
        self.assertTrue(any(b.get('tools') for b in calls),f'{kernel} did not expose native tools')
    def test_codex(self):self.exercise('codex')
    def test_claude(self):self.exercise('claude')
    def test_opencode(self):self.exercise('opencode')
    def test_loop(self):self.exercise('loop')
    def test_dsh(self):self.exercise('dsh')
    def test_pi(self):self.exercise('pi')
    def test_zcode(self):self.exercise('zcode')
class NativeTools(NativeHarness):
    def exercise(self,kernel,repeat=True):
        self.server.tool_kernel=kernel
        super().exercise(kernel,False)
        self.assertEqual((self.work/'native-proof.txt').read_text(),'native-tool-ok')

class NativeMcp(NativeHarness):
    def setUp(self):
        super().setUp()
        self.web=subprocess.Popen(['node',str(ROOT/'backend/natsum-mcp/pi-web/native-server.mjs')],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        def close():
            self.web.terminate()
            try:self.web.wait(timeout=3)
            except subprocess.TimeoutExpired:self.web.kill();self.web.wait()
            self.web.stdout.close();self.web.stderr.close()
        self.addCleanup(close)
        endpoint=json.loads(self.web.stdout.readline())['url']
        env=patch.dict(os.environ,{'NATSUM_WEB_MCP_URL':endpoint});env.start();self.addCleanup(env.stop)
    def exercise(self,kernel,repeat=True):
        super().exercise(kernel,False)
        tools=[t.get('function',t).get('name','') for _,b in self.server.calls for t in b.get('tools',[])]
        if kernel in ('pi','dsh'):
            # 两个内核由原生扩展注册；不允许重复暴露同名 MCP 搜索。
            self.assertTrue({'web_search','web_fetch'} <= set(tools),(kernel,tools))
            self.assertFalse(any('natsum_web' in name for name in tools),(kernel,tools))
        else:
            self.assertTrue(any('natsum_web' in name for name in tools) or any('natsum_web' in json.dumps(b) for _,b in self.server.calls),(kernel,tools))

class NativeCompaction(NativeHarness):
    def exercise(self,kernel,repeat=True):
        super().exercise(kernel,False)
        state=json.loads((self.native_profile/'session.json').read_text())
        if kernel=='opencode':self.server.summary_mode=True
        self.native_data['messages']=[*self.native_data['messages'],{'role':'assistant','content':'fixed native response'},{'role':'user','content':'/compact'}]
        proc=subprocess.run(self.native_command,input=json.dumps(self.native_data)+'\n',text=True,capture_output=True,cwd=self.work,env=self.native_env,timeout=35)
        events=[json.loads(line) for line in proc.stdout.splitlines() if line.startswith('{')]
        if kernel in ('loop','pi'):
            # 短会话不产生摘要。终态和失败、成功写入检查点要明确区分。
            markers=[e.get('result') for e in events if e.get('executor')==kernel and e.get('operation')=='compact']
            self.assertEqual(markers,[{'status':'noop'}],(kernel,events[-6:]))
            self.assertFalse(any(e.get('kind') in ('error','text') for e in events))
        self.assertEqual(proc.returncode,0,(kernel,events[-6:],proc.stderr[-1000:]))
        self.assertTrue(any(e.get('kind')=='done' for e in events),(kernel,events[-6:]))
        self.assertEqual(json.loads((self.native_profile/'session.json').read_text())['sessionId'],state['sessionId'])

class NativeBackground(NativeTools):
    def exercise(self,kernel,repeat=True):
        self.server.background=True
        started=time.monotonic()
        super().exercise(kernel,False)
        self.assertGreaterEqual(time.monotonic()-started,1.8,'The native process ended before its task settled')

class DshPresets(NativeHarness):
    # These exercise the upstream declarations and registry, rather than prompts
    # that claim to implement a preset.
    def exercise(self,kernel='dsh',repeat=False):
        super().exercise('dsh',False)
        selected=[e['params']['event'] for e in self.last_events if e.get('method')=='session.event' and e['params'].get('event',{}).get('type')=='agent-preset/selected']
        self.assertTrue(any(e['data']['agentPreset']==self.preset for e in selected),selected)
        names={t.get('function',t).get('name') for _,b in self.server.calls for t in b.get('tools',[])}
        if self.preset in ('standard','cordis'):self.assertIn('ask_user_question',names)
        if self.preset=='minimal':self.assertEqual(names,{'bash','read_image'})
        # Official PTC projects the whole toolkit behind its run_code entry.
        if self.preset=='ptc':self.assertEqual(names,{'run_code'})
        if self.preset=='cordis':self.assertIn('cordis_inspect',names)
        if self.preset=='standard':self.assertIn('bash',names)
        self.tools=names
    def test_standard(self):self.preset='standard';self.exercise()
    def test_ptc(self):self.preset='ptc';self.exercise()
    def test_minimal(self):self.preset='minimal';self.exercise()
    def test_cordis(self):self.preset='cordis';self.exercise()
    test_codex=test_claude=test_opencode=test_loop=test_dsh=test_pi=test_zcode=None

class NativeActors(NativeHarness):
    def exercise(self,kernel,repeat=True):
        self.prepare(kernel)
        self.server.tool_kernel=kernel;self.server.background=not getattr(self,'cancel_mode',False)
        if getattr(self,'cancel_mode',False):self.server.delay=10
        env={**self.native_env,'NATSUM_NATIVE_ACTOR':'1'}
        proc=subprocess.Popen(self.native_command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,cwd=self.work,env=env,start_new_session=True)
        frames=queue.Queue();errors=[];observed=[]
        def output():
            for line in proc.stdout:
                try:frames.put(json.loads(line))
                except ValueError:pass
        def stderr():
            for line in proc.stderr:errors.append(line)
        reader=threading.Thread(target=output,daemon=True);reader.start()
        err_reader=threading.Thread(target=stderr,daemon=True);err_reader.start()
        def close():
            if proc.poll() is None:
                try:proc.stdin.write('{"kind":"shutdown"}\n');proc.stdin.flush();proc.wait(timeout=5)
                except (BrokenPipeError,subprocess.TimeoutExpired):
                    os.killpg(proc.pid,signal.SIGTERM)
                    try:proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
            reader.join(timeout=2);err_reader.join(timeout=2)
            for stream in (proc.stdin,proc.stdout,proc.stderr):stream.close()
        self.addCleanup(close)
        cancelled=False
        def ready(cancelling=False):
            nonlocal cancelled
            deadline=time.monotonic()+45;turn=[]
            while time.monotonic()<deadline:
                try:f=frames.get(timeout=.2)
                except queue.Empty:
                    if proc.poll() is not None:self.fail((kernel,'actor exited',proc.returncode,errors[-5:],observed[-5:]))
                    continue
                observed.append(f);turn.append(f)
                if cancelling and f.get('kind')=='tool' and f.get('state')=='running' and not cancelled:
                    proc.stdin.write('{"kind":"cancel"}\n');proc.stdin.flush();cancelled=True
                if f.get('kind')=='error' and not cancelling:self.fail((kernel,f,errors[-5:]))
                if f.get('kind')=='actor_ready':
                    self.assertTrue(any(x.get('kind') in (('done','error') if cancelling else ('done',)) for x in turn),(kernel,turn[-5:]))
                    return turn
            self.fail((kernel,'actor timeout',observed[-5:],errors[-5:]))
        self.native_data['requestId']='fixture-first'
        proc.stdin.write(json.dumps(self.native_data)+'\n');proc.stdin.flush();first=ready(getattr(self,'cancel_mode',False))
        if kernel in ('codex','claude','dsh','opencode','zcode') or getattr(self,'cancel_mode',False):
            self.assertFalse((self.work/'native-proof.txt').exists(),f'{kernel} held the root turn until its background job exited')
        saved=json.loads((self.native_profile/'session.json').read_text())['sessionId']
        self.native_data['requestId']='fixture-second'
        if getattr(self,'cross_branch',False):
            self.native_data['messages'].extend([{'role':'assistant','content':'fixed native response'},
                {'role':'tool','content':'SECRET_NONVISIBLE_TOOL'}, {'role':'reasoning','content':'SECRET_NONVISIBLE_REASONING'},
                {'role':'user','content':'UNSEEN_BRANCH_USER_CONTEXT'},{'role':'assistant','content':'UNSEEN_BRANCH_ASSISTANT_CONTEXT'}])
        self.native_data['messages'].append({'role':'user','content':'Give another fixture response.'})
        proc.stdin.write(json.dumps(self.native_data)+'\n');proc.stdin.flush();second=ready()
        self.assertEqual(json.loads((self.native_profile/'session.json').read_text())['sessionId'],saved)
        self.assertIn('fixed native response',''.join(e.get('text','') for e in second))
        if getattr(self,'cancel_mode',False):
            self.assertTrue(cancelled);self.assertFalse((self.work/'native-proof.txt').exists())
            self.assertTrue(any(e.get('kind')=='done' and e.get('cancelled') is True for e in first),(kernel,first[-5:]))
        else:
            deadline=time.monotonic()+8
            while not (self.work/'native-proof.txt').exists() and time.monotonic()<deadline:time.sleep(.05)
            self.assertEqual((self.work/'native-proof.txt').read_text(),'native-tool-ok')
        self.assertIsNone(proc.poll(),'The native actor died after its foreground turn')
        self.assertTrue(any(e.get('requestId')=='fixture-second' for e in second))
        self.last_events=observed
        if getattr(self,'cross_branch',False):
            body=json.dumps([b for p,b in self.server.calls if p not in ('/native/approval','/native/question')])
            self.assertIn('UNSEEN_BRANCH_USER_CONTEXT',body);self.assertIn('UNSEEN_BRANCH_ASSISTANT_CONTEXT',body)
            self.assertNotIn('SECRET_NONVISIBLE_TOOL',body);self.assertNotIn('SECRET_NONVISIBLE_REASONING',body)

class NativeBranch(NativeActors):
    cross_branch=True

class NativeUserQuestions(NativeHarness):
    def exercise(self,kernel,repeat=True):
        self.server.question_kernel=kernel
        self.plan=kernel=='codex'
        super().exercise(kernel,False)
        questions=[b for p,b in self.server.calls if p=='/native/question']
        self.assertTrue(questions,(kernel,self.last_events[-6:]))
        q=questions[-1]['questions'][0]
        self.assertTrue(all(isinstance(o['id'],str) and o['id'] for o in q['options']))
        if kernel!='codex':self.assertTrue(q.get('multiple'),(kernel,q))
    test_pi=test_loop=None

class NativeCancel(NativeActors):
    cancel_mode=True

class NativeInteractionHelpers(unittest.TestCase):
    def test_claude_native_suggestions_cannot_expand_a_single_approval(self):
        fixture=NativeHarness('test_claude');fixture.setUp();self.addCleanup(fixture.doCleanups)
        fixture.server.question_decision='allow_once'
        suggestions=[{'type':'addRules','rules':[{'toolName':'Bash','ruleContent':'printf *'}],'behavior':'allow','destination':'session'}]
        script="import {nativePermission} from "+json.dumps((ROOT/'backend/natsum-claude/permissions.mjs').as_uri())+";console.log(JSON.stringify(await nativePermission('Bash',{command:'printf fixture'},"+json.dumps({'toolUseID':'native-call','suggestions':suggestions})+",{permission:'workspace-write',approvalPrompts:true})));"
        proc=subprocess.run(['node','--input-type=module','-e',script],capture_output=True,text=True,check=True,env={**os.environ,'NATSUM_OPENAI_BASE_URL':f'http://127.0.0.1:{fixture.server.server_port}/v1','NATSUM_OPENAI_API_KEY':'fixture'})
        result=json.loads(proc.stdout)
        self.assertNotIn('updatedPermissions',result)
        self.assertEqual(result['behavior'],'allow')
        self.assertEqual(result['toolUseID'],'native-call')
        choices=[o['id'] for route,body in fixture.server.calls if route=='/native/question'
                 for question in body['questions'] for o in question['options']]
        self.assertIn('allow_once',choices)
        self.assertNotIn('allow_native_suggestions',choices)
        self.assertEqual(result['updatedInput'],{'command':'printf fixture'})
        self.assertEqual(result['decisionClassification'],'user_temporary')

if __name__=='__main__':unittest.main()
