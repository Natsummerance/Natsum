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
    def test_startup_keeps_untitled_native_sessions_and_long_command_receipts(self):
        import hashlib,os
        from native_services import NativeServices
        root=Path(self.server.data_root)/'native-sessions'/hashlib.sha256(str(self.work).encode()).hexdigest()[:24]
        for name,count in [('untitled',1),('long',700)]:
            directory=root/name
            directory.mkdir(parents=True)
            data={'executor':'pi','nativeSessionId':name,'workspacePath':str(self.work),
                  'commandReceipts':{str(n):{'commandId':str(n),'status':'accepted','revisionAtDecision':n,
                   'result':{'type':'inputAccepted','inputId':str(n)}} for n in range(count)}}
            (directory/'owner.json').write_text(json.dumps(data))
            (directory/'ledger').write_text('native history')
            os.utime(directory,(time.time()-3600,)*2)
        instance=NativeServices(self.server)
        try:
            self.assertIn('untitled',instance.sessions)
            self.assertEqual((root/'untitled/ledger').read_text(),'native history')
            self.assertEqual(instance._command_result({'sessionId':'long','commandId':'699'})['status'],'accepted')
        finally:instance.close()

    def test_shared_workspace_methods_and_real_extension_subscriptions(self):
        scope={'workspacePath':str(self.work)}
        required={'syncDynamicWorkflowUserMode','hasActiveCuaOperationTurn','onDynamicOffPeakLifecycle',
                  'onDynamicSessionRuntimePreferencesRequest','onDynamicProviderRuntimeHeadersRequest',
                  'getPluginMentionItems','controlOffPeakExecutionV4','respondSessionRuntimePreferences',
                  'onDynamicRemoteConversationTelemetry','disposeAll','setConnectionFlowStateV4',
                  'readSessionDebug','conversationInputPredictionV4','backgroundBashOutputV4',
                  'conversationFileChangesV4','conversationFileRewindPreviewV4'}
        from native_details import WORKFLOW_READ
        self.assertEqual(len(required|WORKFLOW_READ),22)
        for name in ['pi','codex','claude','dsh','loop','opencode','zcode']:
            methods=self.call('runtime','describe',executor=name)['agent']
            self.assertTrue((required|WORKFLOW_READ)<=set(methods))
        self.call('agent','syncAppRuntimePreferences',{'modelIoFullRetentionEnabled':False})
        self.call('agent','syncDynamicWorkflowUserMode',{'mode':'onDemand'})
        self.assertIsInstance(self.call('agent','hasActiveCuaOperationTurn'),bool)
        for event in ('onDynamicOffPeakLifecycle','onDynamicProviderRuntimeHeadersRequest',
                      'onDynamicSessionRuntimePreferencesRequest'):
            target={**scope,'sessionId':'extension-fixture'} if 'ProviderRuntime' in event else scope
            sub={'id':'test-'+event,'service':'agent','event':event,'arg':target}
            self.call('events','subscribe',sub)
            self.call('events','poll',{'id':sub['id'],'service':'agent','after':0})
            self.call('events','unsubscribe',{'id':sub['id'],'service':'agent'})
        self.call('agent','setConnectionFlowStateV4',{'connectionId':'test','state':'saturated'})
        self.call('agent','setConnectionFlowStateV4',{'connectionId':'test','state':'drained'})
        self.call('agent','setConnectionFlowStateV4',{'connectionId':'test','state':'closed'})
        self.call('agent','disposeAll')
        self.assertFalse(self.model.calls)

    def test_runtime_description_recovers_on_the_next_request_after_worker_exit(self):
        before=self.call('runtime','describe')
        worker=self.server.local_features
        worker.process.terminate()
        worker.process.wait(timeout=5)
        self.assertEqual(self.call('runtime','describe'),before)
        self.assertIsNot(self.server.local_features,worker)
        self.assertFalse(self.model.calls)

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

    def test_native_attachment_chunks_scoped_retry_history_and_readback(self):
        import base64,hashlib
        blob=b'begin '+bytes([0x61])*30+b' end'
        def send(method,executor='pi',sid='uploads',status=200,**kw):
            return self.call('agent',method,{'sessionId':sid,**kw},executor=executor,status=status)
        for executor in ('pi','codex','dsh','claude','opencode','loop'):
            meta=dict(uploadId=executor,fileName='check.txt',mime='text/plain',totalBytes=len(blob),totalChunks=2,
                      checksum='sha256:'+hashlib.sha256(blob).hexdigest())
            self.assertEqual(send('attachmentBeginV4',executor,**meta)['state'],'staging')
            parts=[base64.b64encode(part).decode() for part in [blob[:10],blob[10:]]]
            send('attachmentChunkV4',executor,uploadId=executor,dataBase64=parts[1],chunkIndex=1,status=409)
            for i in (0,0,1):
                chunk=send('attachmentChunkV4',executor,uploadId=executor,dataBase64=parts[i],chunkIndex=i)
                self.assertEqual(chunk['nextChunkIndex'],i+1)
            ref=send('attachmentCommitV4',executor,uploadId=executor)['ref']
            self.assertEqual(send('attachmentBeginV4',executor,**meta)['ref'],ref)
            self.assertEqual(send('attachmentPreviewSourceV4',executor,ref=ref),{'kind':'chunked'})
            data=send('attachmentReadV4',executor,ref=ref,offset=10,limit=100)
            self.assertEqual(base64.b64decode(data['dataBase64']),blob[10:])
            send('attachmentBeginV4',executor,**{**meta,'uploadId':'throwaway'})
            send('attachmentAbortV4',executor,uploadId='throwaway')
            send('attachmentCommitV4',executor,uploadId='throwaway',status=404)
        self.call('session','createSession',{'sessionId':'uploads','model':{'providerId':'oMLX','modelId':'fixture-model'}})
        self.call('tasks','sendPrompt',{'taskId':'uploads','content':'Check attachment','queryId':'upload-turn',
                  'attachments':[{'ref':ref,'fileName':'check.txt','bytes':len(blob),'mime':'text/plain'}]})
        frames=list(self.server.runs.events('upload-turn'))
        self.assertFalse([r for r in frames if r.get('kind')=='error'])
        self.assertIn(blob.decode(),json.dumps(self.model.calls[-1][1]))
        target={'rowId':2,'entityId':'upload-turn'}
        loc=dict(ref=ref,target=target,attachmentIndex=0)
        self.assertEqual(send('conversationAttachmentStatV4',**loc)['totalBytes'],len(blob))
        self.assertEqual(send('conversationAttachmentStatV4','zcode',**loc)['totalBytes'],len(blob))
        send('conversationAttachmentStatV4','zcode',status=404,**{**loc,'attachmentIndex':1})
        self.assertEqual(send('conversationAttachmentReadV4',offset=0,limit=10,**loc)['dataBase64'],parts[0])
        send('conversationAttachmentStatV4',status=404,**{**loc,'attachmentIndex':1})
        send('conversationAttachmentStatV4',status=404,**{**loc,'target':{**target,'entityId':'other'}})

    def test_goal_session_roundtrip_uses_the_same_persistent_mode_as_the_composer(self):
        target={'workspacePath':str(self.work),'sessionId':'goal-fixture'}
        self.call('session','createSession',{**target,'model':{'providerId':'oMLX','modelId':'fixture-model'}})
        def change(action,**params):
            return self.call('agent','goalSession',{**target,'action':action,**params})['snapshot']
        state=change('set',objective='first')
        revision=state['runtime']['stateRevision']
        self.assertEqual(state['projection']['target']['objective'],'first')
        self.assertEqual(change('pause',expectedRevision=revision)['projection']['target']['status'],'paused')
        self.call('agent','goalSession',{**target,'action':'clear','expectedRevision':revision},status=409)
        self.server.modes.sessions.clear()
        self.assertEqual(change('show')['projection']['target']['status'],'paused')
        self.assertEqual(change('resume')['projection']['target']['status'],'active')
        self.assertEqual(change('replace',objective='second')['projection']['target']['objective'],'second')
        self.assertNotIn('target',change('clear')['projection'])
        self.assertIsNone(self.server.history.objectives('goal-fixture'))

    def test_shared_workspace_catalog_never_starts_inference(self):
        for executor in ('pi','claude','codex','opencode','loop','dsh','zcode'):
            with self.subTest(executor=executor):
                info=self.call('runtime','describe',executor=executor)
                self.assertIn('grantWorkspaceHookTrust',info['hooks'])
                self.assertIn('onDynamicPluginOperationProgress',info['agent'])
                for method,key in [('listPlugins','plugins'),('listSavedWorkflows','workflows')]:
                    self.assertIn(method, info['agent'])
                    self.assertIn(key,self.call('agent',method,{'workspacePath':str(self.work)},executor=executor))
        self.assertFalse([path for path,_ in self.model.calls if path.endswith(('/chat/completions','/messages','/responses'))])

    def test_zcode_skips_only_upstream_sites_and_preserves_custom_command(self):
        # The official plugin labels itself "custom" too. A name filter would
        # remove this independently installed command.
        base=Path(self.server.data_root)
        plugin=base/'local-preview'
        (plugin/'.zcode-plugin').mkdir(parents=True)
        (plugin/'.zcode-plugin/plugin.json').write_text(json.dumps(dict(
            name='local-preview',version='1.0.0',description='Local extension',commands='commands')))
        (plugin/'commands').mkdir()
        (plugin/'commands/site-deploy.md').write_text('---\ndescription: My local preview\n---\nLocal fixture.')
        config=base/'kernel-homes/zcode/.zcode/cli/config.json'
        config.parent.mkdir(parents=True,exist_ok=True)
        config.write_text(json.dumps(dict(features={'mcp':True},plugins=dict(
            enabled=True,dirs=[str(plugin)],enabledPlugins={'local-preview@inline':True}))))
        scope={'workspacePath':str(self.work)}
        for name in ('listPlugins','getPluginsOverview','getPluginReferenceCatalog','getSkillReferenceCatalog'):
            catalog=self.call('agent',name,scope,executor='zcode')
            self.assertNotIn('zcode-site@zcode-plugins-official',json.dumps(catalog))
        menu=self.call('session','readWorkspacePresentation',scope,executor='zcode')
        items=[(item['name'],item['description']) for item in menu['slashCommands'] if item['name'].startswith('site-')]
        self.assertEqual(items,[('site-deploy','My local preview')])
        unavailable=self.call('agent','restoreBuiltinPlugin',{**scope,'pluginId':'zcode-site@zcode-plugins-official'},
                              executor='zcode',status=409)
        self.assertEqual(unavailable['error']['code'],'retired_plugin')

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
        self.assertNotIn('zcode-site@zcode-plugins-official',json.dumps(catalog))
        workflows=self.call('agent','listSavedWorkflows',{'workspacePath':str(self.work),'sessionId':'zcode-fixture'},executor='zcode')
        self.assertIn('workflows',workflows)
        # This pinned core reads subagent persistence, which a blank native
        # session has not committed yet. Preserve its original typed failure.
        subagents=self.call('agent','listSessionSubagents',{'workspacePath':str(self.work),'sessionId':'zcode-fixture'},executor='zcode',status=409)
        self.assertEqual(subagents['error']['details']['code'],-32004)
        presentation=self.call('session','readWorkspacePresentation',{'workspacePath':str(self.work),'sessionId':'zcode-fixture'},executor='zcode')
        self.assertTrue(presentation['slashCommands'])
        self.assertFalse(any(row['name'].startswith('site-') for row in presentation['slashCommands']))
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
