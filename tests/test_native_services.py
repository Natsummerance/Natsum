"""Native contract routing with owned SQLite and mock HTTP; no real inference."""
import http.client
import http.server
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import subprocess
import native

import test_native_harness as fixtures
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend/natsum-service'))
from history import History
from mcp_bridge import McpBridge
from omlx import OmlxBridge
from service import Server,Workspace


class MockNativeServicesModel(fixtures.MockModel):
    def do_POST(self):
        if self.path!='/v1/auxiliary/title':return super().do_POST()
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.auxiliary_calls.append((self.path,body))
        raw=json.dumps({'title':'Owned native fixture title','model':'qwen3.5-9b-abliterated-4bit'}).encode()
        self.send_response(200);self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)


class NativeServicesTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='natsum-native-services-');self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name).resolve();work=root/'workspace';work.mkdir()
        auxiliary_target={}
        broker=patch('auxiliary.ensure_broker',side_effect=lambda *_args,**_kwargs:dict(auxiliary_target))
        broker.start();self.addCleanup(broker.stop)
        model=http.server.ThreadingHTTPServer(('127.0.0.1',0),MockNativeServicesModel);model.calls=[];model.auxiliary_calls=[]
        mt=threading.Thread(target=model.serve_forever,daemon=True);mt.start()
        self.addCleanup(lambda:(model.shutdown(),model.server_close(),mt.join()))
        target={'url':f'http://127.0.0.1:{model.server_port}','scheme':'http','host':'127.0.0.1','port':model.server_port,'prefix':''}
        auxiliary_target.update(target)
        bridge=OmlxBridge(model.server_port,'','','');bridge.endpoint=lambda active=None:getattr(active,'service_endpoint',target)
        bridge._headers=lambda active=None:{'Content-Type':'application/json'}
        bridge.models=lambda:[{'id':'fixture-model','provider':'oMLX','efforts':[],'loaded':True,'loading':False,'contextWindow':262144,'maxOutputTokens':2048,'service':'omlx'}]
        workspace=Workspace(str(work));self.server=Server(0,workspace,'http://127.0.0.1:5188',omlx=bridge,title_provider=lambda _:None)
        self.server.origin='http://'+self.server.expected_host
        self.server.data_root=str(root/'private');self.server.history=History(str(root/'private/history.sqlite'),str(work),None)
        self.server.mcp=McpBridge(str(work))
        st=threading.Thread(target=self.server.serve_forever,daemon=True);st.start()
        self.addCleanup(lambda:(self.server.shutdown(),self.server.server_close(),st.join(),self.server.history.close(),workspace.close()))
        self.model=model;self.work=work;self.bridge=bridge
    def call(self,service,method,*args,executor='pi',status=200):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=45)
        connection.request('POST','/v1/natsum/gloom',json.dumps({'service':service,'method':method,'args':list(args),'executor':executor}),{'Content-Type':'application/json','Origin':self.server.origin,'X-Natsum-Intent':'1'})
        response=connection.getresponse();raw=response.read();connection.close()
        self.assertEqual(response.status,status,raw[:1000])
        return json.loads(raw).get('value') if status==200 else json.loads(raw)
    def test_initialize_control_create_no_history_then_owned_prompt(self):
        target={'workspacePath':str(self.work),'sessionId':'fixture','model':{'providerId':'oMLX','modelId':'fixture-model'}}
        snapshot=self.call('session','createSession',target)
        self.assertEqual(snapshot['session']['sessionId'],'fixture');self.assertEqual(snapshot['messages'],[])
        reconciled=self.call('agent','reconcileSessionsIndexV4',{'workspacePath':str(self.work),'sessionIds':['fixture','not-created']})
        self.assertEqual(reconciled['sessions'][0]['titleSource'],'default')
        self.assertEqual(reconciled['sessions'][1],{'sessionId':'not-created','exists':False,'deleted':False})
        self.assertEqual(self.server.history.call({'op':'list'})['sessions'],[])
        self.assertFalse([p for p,b in self.model.calls if p.endswith(('/chat/completions','/responses','/messages'))])
        pid=next(iter(self.server.native_actors.actors.values())).resources.process.pid
        ack=self.call('tasks','sendPrompt',{'workspacePath':str(self.work),'taskId':'fixture','content':'Neutral fixture prompt','queryId':'owned-fixture'})
        self.assertEqual(ack['status'],'accepted')
        frames=list(self.server.runs.events('owned-fixture'))
        self.assertEqual(self.server.runs.snapshot()['runs'][0]['state'],'completedSuccess',frames)
        self.assertFalse([f for f in frames if f['kind']=='error'],(frames,self.server.runs.snapshot()))
        self.assertEqual(len(self.server.native_actors.actors),1)
        self.assertEqual(next(iter(self.server.native_actors.actors.values())).resources.process.pid,pid)
        saved=self.server.history.call({'op':'load','sessionId':'fixture'})['turns']
        self.assertEqual(len(saved),1);self.assertIn('fixed native response',saved[0]['answer'])
        self.assertEqual(self.call('tasks','sendPrompt',{'taskId':'fixture','content':'repeat','queryId':'owned-fixture'})['status'],'duplicate')
        catalog=self.bridge.models()
        self.bridge.models=lambda:[*catalog,{**catalog[0],'id':'second-model'}]
        switched=self.call('session','setModel',{'sessionId':'fixture','model':{'providerId':'oMLX','modelId':'second-model'}})
        self.assertEqual(switched['settings']['model']['current']['modelId'],'second-model')
        actors=list(self.server.native_actors.actors.values());self.assertEqual(len(actors),1)
        self.assertNotEqual(actors[0].resources.process.pid,pid)
        self.call('tasks','sendPrompt',{'taskId':'fixture','content':'Continue the fixture','queryId':'next-model'})
        frames=list(self.server.runs.events('next-model'))
        self.assertFalse([frame for frame in frames if frame['kind']=='error'],frames)
        wire=self.model.calls[-1][1]
        self.assertEqual(wire['model'],'second-model')
        self.assertIn('Neutral fixture prompt',json.dumps(wire))
        self.assertIn('fixed native response',json.dumps(wire))
        self.assertEqual(len(self.server.history.call({'op':'load','sessionId':'fixture'})['turns']),2)

    def test_real_index_events_and_mcp_digest_trust(self):
        scope={'workspacePath':str(self.work)}
        self.call('events','subscribe',{'id':'index','service':'agent','event':'onDynamicSessionsIndexFrame','arg':scope})
        sub=self.call('agent','subscribeSessionsIndexV4',{**scope,'runtimePolicy':'existing-only'})
        self.assertIn('subscriptionId',sub['ack']);self.assertIsNone(self.server.native_actors)
        end=time.monotonic()+4;frames=[]
        while time.monotonic()<end:
            page=self.call('events','poll',{'id':'index','after':0});frames=page['events']
            if frames:break
            time.sleep(.03)
        self.assertTrue(frames,page)
        frame=frames[0]['value'];self.assertEqual(frame['subscriptionId'],sub['ack']['subscriptionId'])
        self.call('agent','unsubscribeSessionsIndexV4',{**scope,'subscriptionId':sub['ack']['subscriptionId']})
        statuses=self.call('agent','listMcpServerStatuses',scope)['statuses']
        demo=statuses['natsum-demo'];self.assertEqual(demo['status'],'untrusted');self.assertFalse(self.server.mcp.workers)
        result=self.call('agent','setWorkspaceMcpTrust',{**scope,'serverName':'natsum-demo','declarationDigest':'0'*64,'trusted':True})
        self.assertFalse(result['accepted']);self.assertFalse(self.server.mcp.workers)
        result=self.call('agent','setWorkspaceMcpTrust',{**scope,'serverName':'natsum-demo','declarationDigest':demo['workspaceTrust']['declarationDigest'],'trusted':True})
        self.assertTrue(result['accepted'])
        self.assertEqual(self.call('agent','listMcpServerStatuses',scope)['statuses']['natsum-demo']['status'],'connected')

    def test_zcode_native_plugin_catalog_and_presentation(self):
        scope={'workspacePath':str(self.work),'sessionId':'zcode-fixture','model':{'providerId':'oMLX','modelId':'fixture-model'}}
        original=subprocess.Popen
        log=self.work/'native-diagnostic.log'
        with log.open('w') as stream:
            def launch(*args,**kwargs):
                if 'natsum-zcode/runner.mjs' in str(args[0]):kwargs['stderr']=stream
                return original(*args,**kwargs)
            with patch.object(native.subprocess,'Popen',side_effect=launch):
                try:self.call('session','createSession',scope,executor='zcode')
                except AssertionError as error:raise AssertionError(str(error)+' '+log.read_text()) from error
        catalog=self.call('agent','listPlugins',{'workspacePath':str(self.work)},executor='zcode')
        self.assertIn('plugins',catalog)
        workflows=self.call('agent','listSavedWorkflows',{'workspacePath':str(self.work),'sessionId':'zcode-fixture'},executor='zcode')
        self.assertIn('workflows',workflows)
        # This pinned core reads subagent persistence, which a blank native
        # session has not committed yet. Preserve its original typed failure.
        subagents=self.call('agent','listSessionSubagents',{'workspacePath':str(self.work),'sessionId':'zcode-fixture'},executor='zcode',status=409)
        self.assertEqual(subagents['error']['details']['code'],-32004)
        presentation=self.call('session','readWorkspacePresentation',{'workspacePath':str(self.work),'sessionId':'zcode-fixture'},executor='zcode')
        self.assertTrue(presentation['slashCommands'])
        self.assertTrue(any(row['name'].lstrip('/')=='compact' for row in presentation['slashCommands']),presentation)
        self.assertFalse([path for path,_ in self.model.calls if path.endswith(('/chat/completions','/messages','/responses'))])

    def test_trusted_worktree_create_runs_in_real_cwd_and_receipt_is_durable(self):
        selection={'providerId':'oMLX','modelId':'fixture-model'}
        worktree=self.work.parent/'worktree';worktree.mkdir()
        envelope={'workspace':{'workspacePath':str(self.work)},'commandId':'worktree-command','clientId':'fixture',
            'sessionId':None,'issuedAt':1,'type':'createSession','payload':{'workspaceId':str(self.work),'sessionId':'worktree-session',
            'cwd':str(worktree),'firstInput':{'text':'Neutral worktree input','modelSelection':selection}}}
        self.call('agent','initialize',{'workspacePath':str(self.work)})
        service=self.server.native_services
        request={'workspacePath':str(self.work),'executor':'pi','envelope':envelope}
        ack=service.worktree_command(request,bridge=self.bridge)
        self.assertEqual(ack['status'],'accepted');self.assertIn('input',ack['result'])
        list(self.server.runs.events('worktree-command:input'))
        actor=next(actor for key,actor in self.server.native_actors.actors.items() if key[1]=='worktree-session')
        self.assertEqual(actor.resources.context['workspace'],str(worktree))
        self.assertEqual(next(key[0] for key,value in self.server.native_actors.actors.items() if value is actor),str(self.work))
        self.assertEqual(self.call('agent','queryCommandResult',{'workspacePath':str(self.work),'key':{'sessionId':None,'commandId':'worktree-command'}})['status'],'accepted')
        metadata=json.loads((service.descriptor_root/'worktree-session/owner.json').read_text())
        self.assertEqual(metadata['cwd'],str(worktree));self.assertEqual(metadata['workspacePath'],str(self.work))
        self.assertNotIn('Neutral worktree input',json.dumps(metadata))
        repeated=service.worktree_command(request,bridge=self.bridge);self.assertEqual(repeated['status'],'duplicate')
        self.assertEqual(len(self.server.history.call({'op':'load','sessionId':'worktree-session'})['turns']),1)

    def test_original_session_deferred_promotion_and_conditional_close(self):
        scope={'workspacePath':str(self.work),'model':{'providerId':'oMLX','modelId':'fixture-model'},'persistence':'deferred'}
        snapshot=self.call('session','createSession',{**scope,'sessionId':'blank-draft'})
        self.assertEqual(snapshot['messages'],[]);self.assertEqual(self.model.calls,[])
        self.assertTrue(self.call('session','closeDeferredDraftSession',{'workspacePath':str(self.work),'sessionId':'blank-draft'}))
        self.call('session','createSession',{**scope,'sessionId':'promoted-draft'})
        self.call('tasks','sendPrompt',{'taskId':'promoted-draft','content':'Neutral draft promotion','queryId':'promote-input'})
        list(self.server.runs.events('promote-input'))
        self.call('session','promoteDeferredDraftSession',{'workspacePath':str(self.work),'sessionId':'promoted-draft'})
        self.assertFalse(self.call('session','closeDeferredDraftSession',{'workspacePath':str(self.work),'sessionId':'promoted-draft'}))
        self.assertEqual(len(self.server.history.call({'op':'load','sessionId':'promoted-draft'})['turns']),1)
        self.assertNotIn('blank-draft',{row['id'] for row in self.server.history.call({'op':'list'})['sessions']})
