"""Exercise Gloom command discovery and the streaming chat endpoint with actual CLIs."""
import http.client
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
import time
import unittest
from uuid import uuid4

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
import test_native_services as services


class NativeCommandRoutes(unittest.TestCase):
    def prepare(self,kernel,permission='read-only'):
        self.fixture=services.NativeServicesTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.kernel=kernel
        self.sid='owned-command-'+kernel
        self.messages=[]
        root=self.fixture.work/{'loop':'.loop','pi':'.pi','codex':'.agents'}[kernel]
        skill=root/'skills'/'fixture-helper'
        skill.mkdir(parents=True)
        (skill/'SKILL.md').write_text('---\nname: fixture-helper\ndescription: Local fixture helper\n---\nSKILL_PROOF\n')
        if kernel!='codex':
            prompts=root/'prompts'
            prompts.mkdir()
            (prompts/'sample.md').write_text('Template: $1 and $2.'+(' All: $@' if kernel=='pi' else '')+'\n')
        self.post('modes',{'op':'permission','value':permission,'sessionId':self.sid})

    def pi_extension(self):
        directory=self.fixture.work/'.pi'/'extensions'
        directory.mkdir()
        (directory/'fixture.ts').write_text("""
            import {appendFileSync} from "node:fs";
            export default function(pi:any){
              appendFileSync('pi-extension.txt','1');
              pi.registerCommand('fixture-notice',{handler:async(args,ctx)=>{
                ctx.ui.notify('LOCAL:'+args,'info');
              }});
              pi.registerCommand('fixture-trigger',{handler:async(args)=>{
                pi.sendMessage({customType:'fixture',content:'TRIGGER:'+args,display:true},{triggerTurn:true});
              }});
            }
        """)
        return self.fixture.work/'pi-extension.txt'

    def post(self,path,body,stream=False,*,remote=False):
        server=self.fixture.server
        conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=35)
        self.addCleanup(conn.close)
        headers={'Content-Type':'application/json','Origin':server.origin,'X-Natsum-Intent':'1'}
        if remote:headers['X-Natsum-Client-Mode']='web-remote-replayable'
        conn.request('POST','/v1/natsum/'+path,json.dumps(body),headers)
        reply=conn.getresponse()
        if reply.status!=200:self.fail((reply.status,reply.read()[:350]))
        if stream:return reply
        with reply:return json.load(reply)['value']

    def commands(self,*,remote=False):
        value=self.post('gloom',{'service':'session','method':'readWorkspacePresentation','args':[{
            'workspacePath':str(self.fixture.work),'sessionId':self.sid,
            'selection':{'providerId':'oMLX','modelId':'fixture-model'}}],'executor':self.kernel},remote=remote)
        names=[row['name'] for row in value['slashCommands']]
        self.assertEqual(names.count('compact'),1)
        return set(names)

    def send(self,text,*,approval=None,model_calls=1,remote=False):
        rid=uuid4().hex
        mode=self.post('modes',{'op':'get','sessionId':self.sid})
        self.messages.append({'role':'user','content':text})
        before=len(self.fixture.model.calls)
        body={'requestId':rid,'sessionId':self.sid,'modeRevision':mode['revision'],'task':'chat',
              'provider':'oMLX','model':'fixture-model','executor':self.kernel,'messages':self.messages,
              'clientTurn':{'text':text,'started':int(time.time()*1000)}}
        answer=''
        approvals=0
        with self.post('chat',body,True,remote=remote) as reply:
            for line in reply:
                event=json.loads(line)
                if event['kind']=='error':self.fail(event['message'])
                if event['kind']=='text':answer+=event['text']
                if event['kind']=='approval':
                    approvals+=1
                    self.assertIsNotNone(approval)
                    self.assertEqual(event['name'],'workspace/trust')
                    self.assertIn(str(self.fixture.work),event['preview'])
                    self.assertIn('hooks' if self.kernel=='loop' else 'MCP',event['preview'])
                    self.post('approval',{'requestId':rid,'id':event['id'],'allow':approval})
        self.assertEqual(approvals,int(approval is not None))
        self.assertTrue(answer.strip())
        self.messages.append({'role':'assistant','content':answer})
        calls=self.fixture.model.calls[before:]
        self.assertEqual(len(calls),model_calls)
        saved=self.fixture.server.history.call({'op':'load','sessionId':self.sid})['turns'][-1]
        self.assertEqual(bool(saved.get('controlOnly')),not model_calls)
        if calls:
            self.assertEqual(answer,'fixed native response')
            return calls[-1][1]
        return answer

    def test_codex_menu_to_thread_skill(self):
        self.prepare('codex')
        self.assertIn('skill:fixture-helper',self.commands())
        self.assertFalse(self.fixture.model.calls)
        wire=str(self.send('/skill:fixture-helper Explain fixture.')['input'])
        self.assertIn('SKILL_PROOF',wire)
        self.assertIn('$fixture-helper Explain fixture.',wire)
        self.assertNotIn('/skill:',wire)

    def test_loop_trust_approval_template_and_revoke(self):
        self.prepare('loop','danger-full-access')
        hook=self.fixture.work/'.loop/hooks/probe.json'
        hook.parent.mkdir()
        hook.write_text(json.dumps({'on':'before_agent_start','action':{'command':[
            '/bin/sh','-c','printf x >> local-hook.txt; printf "{}"']}}))
        marker=self.fixture.work/'local-hook.txt'
        project={'sample','skill:fixture-helper'}
        self.assertIn('trust',self.commands())
        self.assertFalse(project & self.commands())
        self.send('/trust on',approval=False,model_calls=0)
        self.assertFalse(project & self.commands())
        self.send('/trust on',approval=True,model_calls=0)
        self.assertTrue(project<=self.commands())
        self.send('/skill:fixture-helper',model_calls=0)
        actor=next(iter(self.fixture.server.native_actors.actors.values()))
        entered,release=threading.Event(),threading.Event()
        def delay(_body):
            entered.set()
            release.wait(25)
        self.fixture.model.response_for=delay
        with ThreadPoolExecutor(max_workers=1) as thread:
            active=thread.submit(self.send,'/sample "one two" 三')
            try:
                self.assertTrue(entered.wait(15))
                self.assertNotIn('trust',self.commands(remote=True))
                self.assertIs(next(iter(self.fixture.server.native_actors.actors.values())),actor)
                self.assertFalse(active.done())
            finally:
                release.set()
                self.fixture.model.response_for=None
            messages=active.result()['messages']
        self.assertIn('fixture-helper',str(messages))
        self.assertEqual(messages[-1]['content'],'Template: one two and 三.')
        self.assertEqual(marker.read_text(),'x')
        pocket=self.send('/sample mobile two',remote=True)['messages']
        self.assertEqual(pocket[-1]['content'],'Template: mobile and two.')
        self.assertEqual(str(pocket).count('Template: one two and 三.'),1)
        self.assertEqual(marker.read_text(),'x')
        mobile_actor=next(iter(self.fixture.server.native_actors.actors.values()))
        self.assertTrue(actor.dead.is_set())
        self.assertEqual(actor.native_session_id,mobile_actor.native_session_id)
        self.assertIn('trust',self.commands())
        self.assertTrue(project<=self.commands(remote=True))
        desktop=self.send('Back to local')['messages']
        self.assertEqual(str(desktop).count('Template: mobile and two.'),1)
        self.assertEqual(marker.read_text(),'xx')
        self.assertTrue(mobile_actor.dead.is_set())
        self.assertIn('trust',self.commands())
        self.post('modes',{'op':'permission','value':'read-only','sessionId':self.sid})
        guarded=self.send('/sample read only')['messages']
        self.assertEqual(guarded[-1]['content'],'Template: read and only.')
        self.assertIn('Back to local',str(guarded))
        self.assertEqual(marker.read_text(),'xx')
        self.post('modes',{'op':'permission','value':'danger-full-access','sessionId':self.sid})
        self.send('/trust off',approval=True,model_calls=0)
        self.assertFalse(project & self.commands())

    def test_pi_skill_and_template_with_cross_kernel_history(self):
        self.prepare('pi')
        marker=self.pi_extension()
        self.assertTrue({'sample','skill:fixture-helper'}<=self.commands())
        self.assertFalse({'trust','fixture-notice','fixture-trigger'} & self.commands())
        self.fixture.server.chat_anchors={self.sid:['keep-as-context']}
        self.messages.extend([{'role':'user','content':'other-kernel-marker'},
                              {'role':'assistant','content':'fixed native response'}])
        wire=str(self.send('/skill:fixture-helper Explain fixture.')['messages'])
        self.assertIn('SKILL_PROOF',wire)
        self.assertEqual(wire.count('other-kernel-marker'),1)
        wire=str(self.send('/sample "one two" 三')['messages'])
        self.assertIn('Template: one two and 三. All: one two 三',wire)
        self.assertNotIn('keep-as-context',wire)
        self.assertEqual(wire.count('other-kernel-marker'),1)
        self.assertEqual(wire.count('SKILL_PROOF'),1)
        self.assertIn('keep-as-context',str(self.send('Continue the fixture')['messages']))
        self.assertFalse(marker.exists())

    def test_pi_native_trust_extension_turn_and_revoke(self):
        self.prepare('pi','danger-full-access')
        marker=self.pi_extension()
        self.assertIn('trust',self.commands())
        self.send('/trust on',approval=False,model_calls=0)
        self.assertFalse(marker.exists())
        self.assertNotIn('fixture-trigger',self.commands())
        self.send('/trust on',approval=True,model_calls=0)
        self.assertTrue({'fixture-notice','fixture-trigger'}<=self.commands())
        self.assertFalse({'trust','fixture-notice','fixture-trigger'} & self.commands(remote=True))
        self.assertEqual(marker.read_text(),'1')
        self.assertEqual(self.send('/fixture-notice hello',model_calls=0),'LOCAL:hello')
        wire=str(self.send('/fixture-trigger model')['messages'])
        self.assertIn('TRIGGER:model',wire)
        mobile=str(self.send('/sample pocket view',remote=True)['messages'])
        self.assertIn('Template: pocket and view.',mobile)
        self.assertIn('TRIGGER:model',mobile)
        self.assertIn('trust',self.commands())
        self.assertFalse({'trust','fixture-notice','fixture-trigger'} & self.commands(remote=True))
        self.assertEqual(marker.read_text(),'1')
        self.assertEqual(self.send('/fixture-notice back',model_calls=0),'LOCAL:back')
        self.assertEqual(marker.read_text(),'11')
        self.send('/trust off',approval=True,model_calls=0)
        self.assertFalse({'fixture-notice','fixture-trigger'} & self.commands())
        self.assertTrue({'sample','skill:fixture-helper'}<=self.commands())
        self.assertEqual(marker.read_text(),'11')
        # 再次加载的是同一本账，不能在配置切换时丢失已完成的扩展轮。
        self.assertIn('TRIGGER:model',str(self.send('Continue the fixture')['messages']))


if __name__=='__main__':unittest.main()
