"""V4 delivery through real Gloom validation, Natsum HTTP, SQLite and isolated CLI homes."""
import http.client
import json
import threading
import time
import unittest
from uuid import uuid4

import test_native_services as fixture
import test_queue_native as queue_fixture


class Delivery(unittest.TestCase):
    call = fixture.NativeServicesTests.call
    runs = queue_fixture.NativeQueueTests.runs
    command = queue_fixture.NativeQueueTests.command
    enqueue = queue_fixture.NativeQueueTests.enqueue

    def setUp(self):
        queue_fixture.NativeQueueTests.setUp(self)
        self.kernel='pi'
        self.entered=threading.Event()
        self.release=threading.Event()
        self.addCleanup(self.release.set)

    def send(self, rid, *, status=200, kind='sendText', mobile=False, **body):
        root=str(self.work)
        envelope={'sessionId':self.sid,'workspace':{'workspaceKey':root,'workspacePath':root},
                  'type':kind,'commandId':rid,'issuedAt':int(time.time()*1000),'clientId':'fixture-v4',
                  'payload':{'text':rid,'modelSelection':self.selection,**body}}
        params=dict(localRow=True,sessionId=self.sid,workspacePath=root,envelope=envelope)
        return self.rpc('agent','sendConversationCommandV4',params,mobile=mobile,status=status)

    def rpc(self,service,method,params,*,mobile=False,status=200):
        if not mobile:
            return self.call(service,method,params,executor=self.kernel,status=status)
        request=dict(service=service,method=method,executor=self.kernel,
                     attachmentId='phone',args=[params])
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=45)
        conn.request('POST','/v1/natsum/gloom',json.dumps(request),{
            'Origin':self.server.origin,'X-Natsum-Intent':'1','Content-Type':'application/json',
            'X-Natsum-Client-Mode':'web-remote-replayable'})
        response=conn.getresponse()
        raw=response.read()
        conn.close()
        self.assertEqual(response.status,status,raw[:400])
        return json.loads(raw)['value']

    def accept(self, rid, delivery, **body):
        ack=self.send(rid,**body)
        self.assertEqual(ack['status'],'accepted',ack)
        self.assertEqual(ack['result'],dict(type='inputAccepted',delivery=delivery,inputId=rid))

    def wait(self,rid,state='completedSuccess'):
        runs=self.server.runs
        with runs.lock:
            self.assertTrue(runs.lock.wait_for(lambda:rid in runs.rows and runs.rows[rid]['active'] is None,
                                               timeout=25),runs.queue_state(self.sid))
            turn=runs.rows[rid]['turn']
            self.assertEqual(turn['state'],state,turn.get('error'))
            self.assertEqual(turn['executor'],self.kernel)
            return turn

    def start(self,*,mobile=False):
        def pause(_body):
            if not self.entered.is_set():
                self.entered.set()
                self.release.wait(25)
        self.model.tool_selector=pause
        self.accept('main','startNow',mobile=mobile)
        self.assertTrue(self.entered.wait(18))

    def check_busy(self, kernel, steer=True):
        self.kernel=kernel
        self.start()
        self.command('setFollowupMode',mode='guide')
        self.accept('follow-up','queue',requestedDelivery='queue',conversationQuotes=[{'text':'proof-quote'}])
        self.assertEqual(self.send('follow-up')['status'],'duplicate')
        # The composer maps workspace-write to guarded. "build" is the
        # read-only ceiling and must queue instead of steering a writer.
        self.accept('direction','guide' if steer else 'queue',requestedDelivery='guide',planEnabled=False,mode='guarded')
        pending=self.runs('snapshot')['queue']
        self.assertEqual(pending['followupMode'],'guide')
        self.assertEqual(len(pending['items']),1 if steer else 2)
        first=pending['items'][0]
        self.assertEqual(first['sourceCommandId'],'follow-up')
        self.assertEqual(first['clientId'],'fixture-v4')
        self.assertEqual(first['conversationQuotes'],[{'text':'proof-quote'}])
        self.assertEqual(first['delivery'],dict(requested='queue',admitted='queue'))
        if not steer:self.assertEqual(pending['items'][1]['steer']['state'],'fellBack')
        self.release.set()
        main=self.wait('main')
        self.assertEqual(self.wait('follow-up')['conversationQuotes'],[{'text':'proof-quote'}])
        if steer:self.assertEqual([i['inputId'] for i in main['guidedInputs']],['direction'])
        else:self.wait('direction')
        self.assertTrue(any('proof-quote' in str(body) for _,body in self.model.calls))
        self.assertFalse(self.runs('snapshot')['queue']['items'])

    def test_narrower_permission_cannot_steer_a_writer(self):
        self.kernel='pi'
        self.start()
        self.accept('readonly','queue',requestedDelivery='guide',mode='build')
        item,=self.runs('snapshot')['queue']['items']
        self.assertEqual(item['steer']['state'],'fellBack')
        self.release.set()
        self.wait('main')
        self.assertEqual(self.wait('readonly')['permission'],'read-only')

    def test_pi(self):self.check_busy('pi')
    def test_zcode(self):self.check_busy('zcode')
    def test_dsh(self):self.check_busy('dsh')
    def test_opencode(self):self.check_busy('opencode')
    def test_codex(self):self.check_busy('codex')
    def test_claude(self):self.check_busy('claude',False)
    def test_loop(self):self.check_busy('loop',False)

    def held(self):
        self.command('setAutoDrain',autoDrain=False)
        return self.enqueue('held')['items'][0]['queueItemId']

    def test_held_keep_clear_and_stale_confirmation(self):
        key=self.held()
        self.assertEqual(self.send('unspecified')['reasonCode'],'heldQueueDispositionRequired')
        clear=dict(requestedDelivery='startNow',heldQueueDisposition='clearQueueAndSend')
        self.assertEqual(self.send('missing-ids',**clear)['reasonCode'],'guard.heldQueueConfirmationStale')
        self.assertEqual(self.send('duplicate-ids',**clear,expectedHeldQueueItemIds=[key,key])['reasonCode'],
                         'guard.heldQueueConfirmationStale')
        self.assertFalse(self.model.calls)
        self.accept('keep','startNow',heldQueueDisposition='keepQueueAndSend',expectedHeldQueueItemIds=[key])
        self.wait('keep')
        state=self.enqueue('later')
        self.assertFalse(state['autoDrain'])
        self.assertEqual(self.send('stale',**clear,expectedHeldQueueItemIds=[key])['reasonCode'],
                         'guard.heldQueueConfirmationStale')
        self.assertEqual(len(self.model.calls),1)
        ids=[row['queueItemId'] for row in state['items']]
        self.accept('clear','startNow',**clear,expectedHeldQueueItemIds=list(reversed(ids)))
        self.wait('clear')
        self.assertFalse(self.runs('snapshot')['queue']['items'])
        self.assertEqual(len(self.model.calls),2)
        self.assertFalse(any('request-held' in str(req) for _,req in self.model.calls))

    def test_original_task_keep_is_a_preference_unless_it_confirms_specific_items(self):
        self.accept('new','startNow',heldQueueDisposition='keepQueueAndSend')
        self.wait('new')
        for disposition in ('keepQueueAndSend','clearQueueAndSend'):
            ack=self.send('changed-'+disposition,heldQueueDisposition=disposition,expectedHeldQueueItemIds=['removed'])
            self.assertEqual(ack['reasonCode'],'guard.heldQueueConfirmationStale')
        self.assertEqual(len(self.model.calls),1)

    def test_one_input_tool_exclusions_preserved_and_browser_metadata_is_host_owned(self):
        self.start()
        self.accept('scoped','queue',requestedDelivery='guide',toolDisallowlist=['read','Read'],
                    browserAmbientContext={'tabCount':1,'currentUrl':'https://forged.invalid/abc'},genUiContext=[])
        queued=self.runs('snapshot')['queue']['items']
        self.assertEqual(len(queued),1)
        self.assertNotIn('toolDisallowlist',queued[0])
        self.release.set()
        self.wait('main')
        self.wait('scoped')
        self.accept('normal','startNow')
        self.wait('normal')
        self.assertEqual(len(self.model.calls),3)
        catalogs=[{t.get('function',t).get('name','').lower() for t in body.get('tools',[])}
                  for _,body in self.model.calls]
        self.assertIn('read',catalogs[0])
        self.assertNotIn('read',catalogs[1])
        self.assertIn('read',catalogs[2])
        self.assertNotIn('forged.invalid',str(self.model.calls))

    def test_idle_frozen_head_keeps_fifo(self):
        key=self.held()
        self.command('lockQueueItemEdit',queueItemId=key,editorId='editor')
        self.command('setAutoDrain',autoDrain=True)
        self.accept('after-edit','queue')
        service=self.server.native_services
        view=service.projection.conversation_snapshot(self.sid,service.epoch)
        self.assertEqual(view['inputRouting'],{'mode':'enqueue','reasonCode':'queueHeadEditLocked'})
        self.assertFalse(self.model.calls)
        self.command('releaseQueueItemEdit',queueItemId=key)
        first,second=self.wait('request-held'),self.wait('after-edit')
        self.assertLessEqual(first['ended'],second['started'])

    def test_start_now_preserves_auto_drain(self):
        self.start()
        self.accept('later','queue')
        self.accept('urgent','startNow',requestedDelivery='startNow')
        self.release.set()
        self.wait('main','completedInterrupted')
        fresh=self.wait('urgent')
        self.assertLessEqual(fresh['ended'],self.wait('later')['started'])
        self.assertTrue(self.runs('snapshot')['queue']['autoDrain'])

    def test_lost_receipt_after_admission_does_not_replay_tools(self):
        from unittest.mock import patch
        from omlx import ModelError
        self.held()
        self.enqueue('next')
        owner=self.server.runs
        submit=owner._dispatch
        def lose_receipt(item):
            submit(item)
            raise ModelError(503,'receipt_unavailable','fixture')
        with patch.object(owner,'_dispatch',lose_receipt):
            state=self.command('setAutoDrain',autoDrain=True)
        self.assertFalse(state['autoDrain'])
        self.assertEqual([r['sourceCommandId'] for r in state['items']],['request-next'])
        self.wait('request-held')
        self.command('setAutoDrain',autoDrain=True)
        self.wait('request-next')
        self.assertEqual(len(self.model.calls),2)

    def test_runs_preemption_guards_foreground_identity(self):
        self.start()
        self.enqueue('obsolete',status=409,requestedDelivery='startNow',expectedForegroundExecutionId='old')
        self.assertFalse(self.server.runs.rows['main']['active'].cancelled.is_set())
        self.enqueue('urgent',requestedDelivery='startNow',expectedForegroundExecutionId='main')
        self.release.set()
        self.wait('main','completedInterrupted')
        self.wait('request-urgent')

    def test_send_now_cannot_interrupt_another_accounts_turn(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from omlx import ModelError
        self.start()
        key=self.enqueue('pending')['items'][0]['queueItemId']
        runs=self.server.runs
        active=runs.rows['main']['active']
        account=SimpleNamespace(_get=lambda token:{'origin':'https://site.invalid','user':{'id':token}})
        bridge=SimpleNamespace(account=account,token='first')
        with patch.object(self.server,'deeksuck',account,create=True),patch.object(active,'catalog_bridge',bridge), \
                patch.dict(runs.rows['main']['turn'],provider='DeekSuck'):
            with self.assertRaises(ModelError) as error:
                runs.send_now(key,account_token='other')
            self.assertEqual(error.exception.code,'queue_owner_mismatch')
        self.assertFalse(active.cancelled.is_set())
        self.release.set()
        self.wait('main')
        self.wait('request-pending')

    def test_parallel_workflow_keeps_both_roles_until_ordinary_queued_turn(self):
        import test_workflow_native_commands as workflow
        workflow.ready(self.server)
        self.addCleanup(lambda:self.server.workflow.close())
        self.addCleanup(self.release.set)
        self.call('agent','createSession',dict(sessionId=self.sid,workspacePath=str(self.work),
                  persistence='deferred',model=self.selection),executor=self.kernel)
        workflow.install(self.server,'fixture',workflow.PARALLEL)
        def observe(_):
            if len(self.model.calls)>=2:self.entered.set()
            self.release.wait(25)
        self.model.tool_selector=observe
        def command(kind,**body):
            root=str(self.work)
            envelope=dict(clientId='fixture',commandId=uuid4().hex,issuedAt=int(time.time()*1000),
                          type=kind,payload=body,sessionId=self.sid,
                          workspace=dict(workspaceKey=root,workspacePath=root))
            return self.rpc('agent','sendConversationCommandV4',dict(sessionId=self.sid,localRow=True,
                            workspacePath=root,envelope=envelope))
        ack=command('startSavedWorkflow',name='fixture',scope='project')
        key=ack['result']['runId']
        self.assertEqual(command('amendWorkflowRunSettings',workId=key,maxConcurrency=2)['status'],'accepted')
        self.assertTrue(self.entered.wait(20))
        self.accept('follow','queue',requestedDelivery='guide')
        item,=self.runs('snapshot')['queue']['items']
        self.command('sendQueuedNow',status=409,queueItemId=item['queueItemId'])
        self.assertEqual(self.send('force',requestedDelivery='startNow')['reasonCode'],'session_busy')
        runs=self.server.runs
        with runs.lock:
            roles=[row['turn']['id'] for row in runs.rows.values() if not row['done']]
            self.assertEqual(len(roles),2)
            self.assertFalse(any(runs.rows[k]['active'].cancelled.is_set() for k in roles))
        self.release.set()
        turn=self.wait('follow')
        self.assertTrue(all(self.wait(k)['ended']<=turn['started'] for k in roles))
        self.assertEqual(len(self.model.calls),3)

    def test_busy_compact_runs_as_native_maintenance_exactly_once(self):
        self.kernel='dsh'
        self.model.aux_model='qwen3.5-9b-abliterated-4bit'
        self.start()
        self.command('setFollowupMode',mode='guide')
        self.accept('maintenance','queue',kind='compact')
        self.assertEqual(self.send('duplicate-compact',kind='compact')['reasonCode'],'compactOperationLock')
        entry,=self.runs('snapshot')['queue']['items']
        self.assertEqual(entry['kind'],'compact')
        self.assertEqual(entry['delivery'],{'requested':'queue','admitted':'queue'})
        self.command('editQueueItem',queueItemId=entry['queueItemId'],newText='overwrite',status=409)
        self.release.set()
        self.wait('main')
        self.assertEqual(self.wait('maintenance')['compaction']['origin'],'manual')
        self.assertEqual([body['model'] for _,body in self.model.calls],['fixture-model',self.model.aux_model])

    def test_held_compress_waits_for_fifo_and_ignores_guide(self):
        self.kernel='dsh'
        self.model.aux_model='qwen3.5-9b-abliterated-4bit'
        self.held()
        self.command('setFollowupMode',mode='guide')
        queued=self.runs('enqueue',item={'requestId':'alias-compress','text':'/compress','requestedDelivery':'guide',
                 'executor':self.kernel,'model':'fixture-model','provider':'oMLX'})
        self.assertEqual([row['kind'] for row in queued['items']],['sendText','compact'])
        self.assertEqual(queued['items'][1]['delivery']['admitted'],'queue')
        self.assertFalse(self.model.calls)
        self.command('setAutoDrain',autoDrain=True)
        self.wait('request-held')
        self.assertEqual(self.wait('alias-compress')['compaction']['origin'],'manual')
        self.assertEqual([body['model'] for _,body in self.model.calls],['fixture-model',self.model.aux_model])

    def test_raw_quotes_use_original_limits_and_preserve_literal_slash(self):
        self.command('setAutoDrain',autoDrain=False)
        self.enqueue('oversized-quote',status=400,conversationQuotes=[{'text':'x'*8001}])
        refs=[{'text':'example-quote','comment':'example-comment','senderId':'private-id','unknown':'ignored'}]
        queued=self.runs('enqueue',item={'requestId':'literal-compact','text':'/compact','conversationQuotes':refs,
                 'executor':self.kernel,'model':'fixture-model','provider':'oMLX'})
        first,=queued['items']
        self.assertEqual(first['kind'],'sendText')
        self.assertNotIn('unknown',first['conversationQuotes'][0])
        self.command('setAutoDrain',autoDrain=True)
        turn=self.wait('literal-compact')
        self.assertNotIn('compaction',turn)
        self.assertEqual(turn['text'],'/compact')
        self.assertEqual(turn['conversationQuotes'],first['conversationQuotes'])
        content=self.model.calls[-1][1]['messages'][-1]['content']
        self.assertIn('example-comment',str(content))
        self.assertEqual(str(content).count('example-quote'),1)
        self.assertNotIn('private-id',str(content))
        self.assertIn('/compact',str(content))

    def test_v4_attachment_is_scoped_and_keeps_literal_slash(self):
        import base64,hashlib
        blob=b'attachment proof 4261'
        def upload(method,**kwargs):
            return self.call('agent',method,dict(sessionId=self.sid,uploadId='piece',**kwargs),executor=self.kernel)
        upload('attachmentBeginV4',fileName='proof.txt',mime='text/plain',totalBytes=len(blob),
               totalChunks=1,checksum='sha256:'+hashlib.sha256(blob).hexdigest())
        upload('attachmentChunkV4',chunkIndex=0,dataBase64=base64.b64encode(blob).decode())
        ref=upload('attachmentCommitV4')['ref']
        files=[{'ref':ref,'fileName':'proof.txt','mime':'text/plain','bytes':len(blob)}]
        sid=self.sid
        self.sid='other-session'
        self.send('other-file',status=404,attachments=files)
        self.sid=sid
        self.start()
        self.accept('file','queue',requestedDelivery='guide',text='/compact',attachments=files)
        item,=self.runs('snapshot')['queue']['items']
        self.assertEqual(item['kind'],'sendText')
        self.assertNotIn(blob.decode(),str(item))
        self.release.set()
        self.wait('main')
        turn=self.wait('file')
        self.assertEqual(turn['text'],'/compact')
        self.assertNotIn('compaction',turn)
        self.assertEqual(str(self.model.calls[-1]).count(blob.decode()),1)
        rows=self.server.native_services.projection.conversation_rows_range(self.sid)['rows']
        user,=[i for i in rows if i.get('kind')=='userInput' and i.get('turnId')=='file']
        self.assertEqual(user['text'],'/compact')
        self.assertEqual(user['attachments'][0]['ref'],ref)

    def test_shared_reference_survives_queue_and_is_resolved_only_in_owner(self):
        import test_native_shared_context
        test_native_shared_context.ContextReference.create(self,self.sid)
        self.command('setAutoDrain',autoDrain=False)
        self.enqueue('wrong',status=409,sharedContextRefs=[{**self.refs[0],'context_id':'other'}])
        item,=self.enqueue('handover',sharedContextRefs=self.refs)['items']
        self.assertEqual(item['sharedContextRefs'],self.refs)
        self.command('setAutoDrain',autoDrain=True)
        self.assertEqual(self.wait('request-handover')['sharedContextRefs'],self.refs)
        self.assertEqual(str(self.model.calls[-1]).count('Isolated handover proof 7236.'),1)

    def test_streaming_chat_without_confirmation_does_not_rearm_held_items(self):
        key=self.held()
        def chat(status,**extra):
            body=dict(sessionId=self.sid,requestId=uuid4().hex,provider='oMLX',model='fixture-model',executor='pi',
                      modeRevision=self.server.modes.change(dict(op='get',sessionId=self.sid))['revision'],
                      messages=[{'role':'user','content':'chat fixture'}],**extra)
            conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=30)
            conn.request('POST','/v1/natsum/chat',json.dumps(body),
                         {'Origin':self.server.origin,'X-Natsum-Intent':'1','Content-Type':'application/json'})
            response=conn.getresponse()
            raw=response.read()
            conn.close()
            self.assertEqual(response.status,status,raw[:300])
            return json.loads(raw)['error']['code'] if status!=200 else self.wait(body['requestId'])
        self.assertEqual(chat(409),'heldQueueDispositionRequired')
        self.assertEqual(chat(409,heldQueueDisposition='clearQueueAndSend',expectedHeldQueueItemIds=['old']),
                         'guard.heldQueueConfirmationStale')
        self.assertFalse(self.model.calls)
        chat(200,heldQueueDisposition='keepQueueAndSend',expectedHeldQueueItemIds=[key])
        self.assertEqual(self.runs('snapshot')['queue']['items'][0]['queueItemId'],key)

    def check_goal(self,kernel,held=False,*,mobile=False,initial_mobile=False):
        self.kernel=kernel
        started,release=threading.Event(),threading.Event()
        self.addCleanup(release.set)
        body=dict(kind='sendGoalCommand',text='Give the fixture response.',mobile=mobile)
        if held:
            key=self.held()
            self.assertEqual(self.send('blocked',**body)['reasonCode'],'heldQueueDispositionRequired')
            body.update(heldQueueDisposition='clearQueueAndSend',expectedHeldQueueItemIds=[key])
        else:self.start(mobile=initial_mobile)
        def observe(body):
            # ZCode performs auxiliary title/goal inference before a queued
            # run is admitted. Wait for the actual agent tool-bearing turn.
            if not body.get('tools'):return
            started.set()
            release.wait(30)
        self.model.tool_selector=observe
        self.accept('new-goal','startNow' if held else 'queue',**body)
        self.assertEqual(self.send('new-goal',**body)['status'],'duplicate')
        if not held:
            item,=self.runs('snapshot')['queue']['items']
            self.assertEqual(item['kind'],'sendGoalCommand')
            self.assertEqual(item['text'],'/goal '+body['text'])
            self.assertFalse(started.is_set())
            self.release.set()
            self.wait('main')
        runs=self.server.runs
        self.assertTrue(started.wait(20),runs.queue_state(self.sid))
        with runs.lock:
            live=[r for r in runs.rows.values() if r['sessionId']==self.sid and not r['done']]
            self.assertEqual(len(live),1)
            turn=live[0]['turn']
            self.assertEqual(turn.get('sourceCommandId',turn['id']),'new-goal')
            self.assertEqual(turn['executor'],kernel)
            self.assertFalse(runs.queue_state(self.sid)['items'])
            owner=(live[0]['remote'],live[0]['active'].remote_client)
        if kernel in ('pi','loop'):
            goal=self.server.modes.change({'op':'get','sessionId':self.sid})['goal']
            self.assertEqual(goal['objective'],body['text'])
        if kernel=='dsh':
            self.server.native_services._gateway_goal(self.sid,self.bridge,'pause')
        else:runs.cancel(turn['id'])
        release.set()
        with runs.lock:self.assertTrue(runs.lock.wait_for(lambda:live[0]['active'] is None,timeout=15))
        self.assertEqual(owner,(mobile,mobile))

    def test_goal_pi(self):self.check_goal('pi')
    def test_goal_loop(self):self.check_goal('loop',True)
    def test_goal_dsh(self):self.check_goal('dsh')
    def test_goal_zcode(self):self.check_goal('zcode',True)
    def test_goal_codex(self):self.check_goal('codex')
    def test_goal_claude(self):self.check_goal('claude',True)
    def test_goal_opencode(self):self.check_goal('opencode')
    def test_desktop_to_mobile_dsh(self):self.check_goal('dsh',mobile=True)
    def test_desktop_to_mobile_zcode(self):self.check_goal('zcode',mobile=True)
    def test_mobile_to_desktop_dsh(self):self.check_goal('dsh',initial_mobile=True)
    def test_mobile_to_desktop_zcode(self):self.check_goal('zcode',initial_mobile=True)

    def test_dsh_direct_goal_create_and_resume_follow_initiating_window(self):
        """Same describe → get → invoke sequence as dshGoal in session-activity.ts."""
        self.kernel='dsh'
        self.start()
        self.release.set()
        self.wait('main')
        runs=self.server.runs
        scope=dict(sessionId=self.sid,selection=self.selection)
        def invoke(method,**args):
            response=self.rpc('nativeRemote','invoke',{**scope,'namespace':'goals','method':method,
                              'args':{'agentId':agent,**args}},mobile=mobile)
            self.assertTrue(response['ok'],response)
            return response.get('value')
        def ref():
            goal=invoke('get')
            return {k:goal[k] for k in ('id','revision')}
        for command,mobile in [('create',True),('resume',False)]:
            agent=self.rpc('nativeRemote','describe',scope,mobile=mobile)['nativeSessionId']
            started,release=threading.Event(),threading.Event()
            self.addCleanup(release.set)
            def observe(_,ready=started,gate=release):
                ready.set()
                gate.wait(30)
            self.model.tool_selector=observe
            if command=='create':
                self.assertIsNone(invoke('get'))
                invoke(command,request={'objective':'Return the fixture response.'})
            else:invoke(command,ref=ref())
            self.assertTrue(started.wait(15))
            with runs.lock:
                live,=[r for r in runs.rows.values() if r['sessionId']==self.sid and not r['done']]
                origin=(live['remote'],live['active'].remote_client)
            invoke('pause',ref=ref())
            release.set()
            with runs.lock:self.assertTrue(runs.lock.wait_for(lambda:live['active'] is None,timeout=15))
            self.assertEqual(origin,(mobile,mobile))
