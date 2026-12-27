"""Original GenUI and MCP services + isolated Natsum server + real CLI, local HTTP fixture."""
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

import test_native_services as fixtures


class SandboxInputTests(unittest.TestCase):
    setUp=fixtures.NativeServicesTests.setUp
    call=fixtures.NativeServicesTests.call

    def enable_plugin(self):
        root=Path(self.server.data_root)
        name='e2e-mcp-viewer'
        fixture=fixtures.ROOT/'frontend/gloom-app/packages/desktop/test/e2e/fixtures/fs/plugins/plugin-extension-entries'/name
        plugin=root/name
        shutil.copytree(fixture,plugin)
        meta=plugin/'.zcode-plugin'
        (plugin/'.gloom-plugin').rename(meta)
        manifest=meta/'plugin.json'
        manifest.write_text(manifest.read_text().replace('$'+'{GLOOM_PLUGIN_ROOT}',str(plugin)))
        config=root/'kernel-homes/zcode/.zcode/cli/config.json'
        config.parent.mkdir(parents=True,exist_ok=True)
        config.write_text(json.dumps(dict(features=dict(mcp=True),plugins=dict(enabled=True,dirs=[str(plugin)],
                                                                            enabledPlugins={name+'@inline':True}))))

    def exercise(self,kind,*,negative=False):
        kernel=os.environ.get('NATSUM_SANDBOX_KERNEL','pi')
        rows=self.bridge.models()
        self.bridge.models=lambda:[{**r,'name':'Fixture model','efforts':['low','high'],'defaultEffort':'high'} for r in rows]
        if kind=='pluginUi':self.enable_plugin()
        if negative:
            def hold(body):
                if 'SAMPLE-HOLD-MARKER' in json.dumps(body):
                    (self.work/'sample-in-flight').touch()
                    deadline=time.monotonic()+15
                    while time.monotonic()<deadline and not (self.work/'sample-released').exists():time.sleep(.02)
            self.model.response_for=hold
        sid='sandbox-input'
        scope={'workspacePath':str(self.work),'sessionId':sid}
        selection=dict(providerId='oMLX',modelId='fixture-model',options={'reasoningLevel':'high'})
        self.call('session','createSession',{**scope,'model':selection},executor=kernel)
        attachments=[]
        if kind=='pluginUi':
            data=b'attachment-marker'
            def upload(method,**params):
                return self.call('agent',method,{**scope,'localRow':True,'uploadId':'test',**params},executor=kernel)
            upload('attachmentBeginV4',fileName='sample.txt',mime='text/plain',totalBytes=len(data),totalChunks=1,
                   checksum='sha256:'+hashlib.sha256(data).hexdigest())
            upload('attachmentChunkV4',chunkIndex=0,dataBase64=base64.b64encode(data).decode())
            ref=upload('attachmentCommitV4')['ref']
            self.assertTrue(ref.startswith('natsum-attachment:'))
            attachments=[dict(ref=ref,fileName='sample.txt',mime='text/plain',bytes=len(data))]
        owner=dict(workspace=str(self.work),profile=str(Path(self.server.data_root)/'features'),ownerPid=os.getpid(),
                   capability=self.server.internal_capability,origin=self.server.origin)
        decisions=['deny','cancel','allow_once'] if negative else ['allow_once']
        command=dict(owner=owner,kernel=kernel,sid=sid,kind=kind,attachments=attachments,rejections=len(decisions)-1)
        with ThreadPoolExecutor(max_workers=1) as pool:
            task=pool.submit(subprocess.run,['node','tests/native-sandbox-input-host.mjs'],cwd=fixtures.ROOT,
                             input=json.dumps(command),text=True,capture_output=True,timeout=70,
                             env={'PATH':os.environ['PATH'],'HOME':str(self.work)})
            approved=False
            seen=set()
            try:
                deadline=time.monotonic()+35
                while kind=='pluginUi' and not task.done() and time.monotonic()<deadline:
                    runs=self.server.runs
                    pending=runs.snapshot(sid,watch=True)['pendingQuestions'] if runs else []
                    if not pending or pending[0]['id'] in seen:
                        time.sleep(.05)
                        continue
                    self.assertEqual(len(pending),1)
                    frame=pending[0]
                    seen.add(frame['id'])
                    self.assertTrue(frame['requestId'].startswith('sandbox-tool-'))
                    self.assertEqual(frame['sessionId'],sid)
                    self.assertFalse(runs.pending('question',sid+'-other'))
                    self.assertFalse(runs.pending('question',None))
                    self.assertIn('open_document',frame['questions'][0]['detail'])
                    self.assertFalse((self.work.parent/'private/e2e-mcp-viewer-calls.jsonl').exists())
                    decision=decisions.pop(0)
                    if decision=='allow_once' and negative:
                        # The real SDK reissues the permission with another
                        # transport id after one second. Keep the same card.
                        time.sleep(2.2)
                        current=runs.pending('question',sid)
                        self.assertEqual([item['id'] for item in current],[frame['id']])
                        self.assertFalse((self.work.parent/'private/e2e-mcp-viewer-calls.jsonl').exists())
                    if decision=='cancel':
                        services=self.server.native_services
                        with services.lock:
                            action=services._mcp_ui_actions[frame['requestId']]
                            binding=services._zcode_ui_instances[sid,action.token]
                        target={**scope,'callId':action.call_id,**{k:binding[k] for k in ('pluginId','serverName','instance')}}
                        response=self.call('agent','cancelMcpToolCallForUi',target,executor=kernel)
                        self.assertIsInstance(response.get('cancelled'),bool)
                        self.assertTrue(action.cancelled.is_set())
                        continue
                    envelope=dict(sessionId=sid,clientId='test',commandId='approve-'+str(len(seen)),issuedAt=1,
                                  type='resolveInteraction',payload={'interactionId':frame['id'],
                                  'answer':{'optionId':decision}})
                    ack=self.call('agent','sendConversationCommandV4',{**scope,'localRow':True,'envelope':envelope},executor=kernel)
                    self.assertEqual(ack['status'],'accepted')
                    if decision=='deny':continue
                    approved=True
                    break
            finally:
                if not approved and kind=='pluginUi':
                    for action in list(self.server.native_services._mcp_ui_actions.values()):action.cancelled.set()
            p=task.result()
        self.assertEqual(p.returncode,0,p.stderr[-1600:]+p.stdout[-500:])
        row=json.loads(p.stdout.strip().splitlines()[-1])
        rid=row['ack']['commandId']
        deadline=time.monotonic()+45
        while time.monotonic()<deadline and not (run:=self.server.runs.rows.get(rid,{})).get('done'):
            time.sleep(.05)
        self.assertTrue(run.get('done'))
        turn=run['turn']
        self.assertEqual(turn['state'],'completedSuccess',turn.get('error'))
        self.assertEqual(turn['executor'],kernel)
        self.assertEqual(turn['source']['kind'],kind)
        self.assertNotIn('genUiContext',turn)
        self.assertNotIn('private-marker',json.dumps(turn))
        self.assertNotIn('private-marker',json.dumps(self.model.calls))
        self.assertEqual(len(self.server.runs.rows),1)
        latest=self.server.native_services.projection.conversation_snapshot(sid,self.server.native_services.epoch)
        self.assertEqual([r['source'] for r in latest['rows']['window'] if r['kind']=='userInput'],[turn['source']])
        calls=[body for path,body in self.model.calls if not path.endswith('/count_tokens')]
        self.assertTrue(calls)
        if kind=='genUi':
            self.assertEqual(turn['text'],'Inspect the current widget.')
            self.assertEqual(turn['source'],row['source'])
            self.assertEqual(turn['source']['title'],'Chart')
            self.assertNotIn('visible-marker',json.dumps(turn))
            self.assertTrue(any('visible-marker' in json.dumps(body) for body in calls),'missing modelContent')
        else:
            self.assertTrue(approved)
            samples=[body for body in calls if 'SAMPLE-TEST-MARKER' in json.dumps(body)]
            self.assertEqual(len(samples),1)
            self.assertEqual(sum('SAMPLE-HOLD-MARKER' in json.dumps(body) for body in calls),int(negative))
            sample=samples[0]
            self.assertEqual(sample['model'],'fixture-model')
            self.assertEqual(sample['max_tokens'],96)
            self.assertEqual(sample['reasoning_effort'],'high')
            self.assertNotIn('never-switch-model',json.dumps(sample))
            self.assertNotIn('attachment-marker',json.dumps(sample))
            self.assertNotIn('tools',sample)
            self.assertNotIn('SAMPLE-TEST-MARKER',json.dumps(turn))
            self.assertEqual(self.server.runs.sandbox_questions,{})
            self.assertEqual(self.server.native_services._mcp_ui_actions,{})
            self.assertEqual(turn['source'],dict(kind=kind,pluginId=row['source']['pluginId'],toolCallId='surface:panel'))
            self.assertEqual(turn['text'],'Inspect the current plugin.')
            self.assertIn('attachment-marker',json.dumps(calls))
            log=(Path(self.server.data_root)/'e2e-mcp-viewer-calls.jsonl').read_text().splitlines()
            self.assertEqual([json.loads(line)['path'] for line in log],[str(self.work/'fixture.e2edoc')])
            self.assertEqual(self.server.zcode_control.sandbox_sessions,{})
            self.assertEqual(self.server.zcode_control.sandbox_aliases,{})
            self.assertEqual(self.server.native_services._zcode_ui_instances,{})

    def test_gen_ui(self):
        self.exercise('genUi')

    def test_plugin_ui(self):
        self.exercise('pluginUi')

    def test_deny_and_cancel_before_approval(self):
        self.exercise('pluginUi',negative=True)

    def test_untrusted_source_and_wrong_account(self):
        sid='forged'
        for method in ('sampleMcpApp','cancelMcpAppSampling'):
            raw=self.call('agent',method,dict(workspacePath=str(self.work),sessionId=sid),status=403)
            self.assertEqual(raw['error']['code'],'inactive_sandbox')
        source={'kind':'genUi','path':'/outside/doc.html'}
        for claimed in [source,{'kind':'pluginUi','pluginId':'p','toolCallId':'surface:t'}]:
            envelope=dict(sessionId=sid,clientId='test',commandId='forged',issuedAt=1,type='sendText',
                          payload={'text':'forged','source':claimed})
            for executor in ('pi','zcode'):
                raw=self.call('agent','sendConversationCommandV4',dict(envelope=envelope,sessionId=sid,localRow=True),
                              status=403,executor=executor)
                self.assertEqual(raw['error']['code'],'untrusted_extension_source')
        for private in (False,True):
            for account in (dict(provider='DeekSuck',userId='other',origin='fake'),dict(provider=None,userId=None,origin=None)):
                target=dict(workspacePath=str(self.work),sessionId=sid,account=account,binding=source,text='hello',
                            requestId='00000000-0000-0000-0000-000000000000')
                body={'method':'sandbox.command','args':[target],'workspacePath':str(self.work)}
                headers={'Content-Type':'application/json','Origin':self.server.origin,'X-Natsum-Intent':'1'}
                if private:headers['X-Natsum-Local-Capability']=self.server.internal_capability
                conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=10)
                conn.request('POST','/v1/natsum/electronHost',json.dumps(body),headers)
                response=conn.getresponse()
                result=json.load(response)
                conn.close()
                self.assertEqual(response.status,403,result)
                self.assertEqual(result['error']['code'],'untrusted_extension_source' if private else 'internal_capability_required')
        self.assertFalse(self.model.calls)
        self.assertFalse(getattr(self.server.runs,'rows',{}))
