"""The HTTP queue, real native engines, the local relay fixture and SQLite."""
import http.client
import json
import threading
import time
import unittest
from uuid import uuid4

import test_native_services as fixture


class NativeQueueTests(unittest.TestCase):
    def setUp(self):
        fixture.NativeServicesTests.setUp(self)
        models=self.bridge.models()
        self.bridge.models=lambda:[dict(model,name='Fixture model') for model in models]
        self.sid='queue-workspace'
        self.kernel='zcode'
        self.selection={'providerId':'oMLX','modelId':'fixture-model'}

    def runs(self, op, *, status=200, **params):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=35)
        conn.request('POST','/v1/natsum/runs',json.dumps(dict(op=op,sessionId=self.sid,**params)),
            {'Origin':self.server.origin,'X-Natsum-Intent':'1','Content-Type':'application/json'})
        response=conn.getresponse()
        raw=response.read()
        conn.close()
        self.assertEqual(response.status,status,raw[:500])
        data=json.loads(raw)
        return data.get('value',data)

    def enqueue(self,text,*,status=200,**options):
        return self.runs('enqueue',item=dict(text=text,requestId='request-'+text,provider='oMLX',
                         model='fixture-model',executor=self.kernel,**options),status=status)

    def command(self,kind,*,status=200,client='desktop',revision=None,identifier=None,**payload):
        return self.runs('queueCommand',type=kind,clientId=client,commandId=identifier or uuid4().hex,
                         payload=payload,status=status,**({'expectedRevision':revision} if revision is not None else {}))

    def settled(self):
        end=time.monotonic()+20
        while time.monotonic()<end:
            snapshot=self.runs('snapshot')
            rows=snapshot['runs']
            if rows and all(r['state']!='running' and not r.get('backgroundActive') for r in rows):
                self.assertTrue(all(r['state']=='completedSuccess' for r in rows),rows)
                return rows
            time.sleep(.075)
        self.fail((snapshot['queue'],[(r['state'],r.get('error')) for r in rows]))

    def test_lock_edit_batch_and_resume_dispatches_the_edited_native_turn(self):
        self.command('setAutoDrain',autoDrain=False)
        self.enqueue('one')
        queued=self.enqueue('two')
        first,second=[item['queueItemId'] for item in queued['items']]
        lock=dict(queueItemId=first,editorId='editor')
        locked=self.command('lockQueueItemEdit',identifier='lock',revision=queued['revision'],**lock)
        self.assertEqual(locked['items'][0]['editLock'],
                         {'clientId':'desktop','editorId':'editor','inputOrigin':'desktop'})
        self.assertEqual(self.command('lockQueueItemEdit',identifier='lock',revision=queued['revision'],
                                      **lock)['status'],'duplicate')
        self.command('deleteQueueItem',queueItemId=first,status=409)
        self.command('editQueueItem',newText='other',client='other',status=409,**lock)
        self.command('deleteQueueItem',queueItemId=second,revision=queued['revision'],status=409)
        state=self.command('applyQueueItemsConfig',queueItemIds=[first,second,'missing'],
                           mode='guarded',modelSelection=self.selection)
        self.assertNotIn('mode',state['items'][0])
        self.assertEqual(state['items'][1]['mode'],'guarded')
        self.assertEqual(self.command('applyQueueItemsConfig',queueItemIds=[first],
                                      mode='guarded')['status'],'noop')
        self.command('deleteQueueItem',queueItemId=second)
        self.command('setAutoDrain',autoDrain=True)
        self.assertFalse(self.model.calls)
        self.assertFalse(self.runs('snapshot')['runs'])
        self.command('editQueueItem',newText='edited-purpose',mode='plan',planEnabled=True,
                     conversationQuotes=[{'text':'quoted fixture','senderId':'not-relayed'}],**lock)
        row,=self.settled()
        self.assertEqual(row['id'],'request-one')
        self.assertEqual(row['text'],'edited-purpose')
        self.assertEqual(row['answer'],'fixed native response')
        self.assertFalse(self.runs('snapshot')['queue']['items'])
        actual=[req for _,req in self.model.calls if req.get('tools')][0]
        self.assertIn('quoted fixture',str(actual['messages']))
        self.assertNotIn('not-relayed',str(actual['messages']))
        offered={tool['function']['name'] for tool in actual['tools']}
        self.assertIn('ExitPlanMode',offered)
        self.assertFalse(offered & {'Write','Bash','Agent'})
        mode=self.server.modes.change({'op':'get','sessionId':self.sid})
        self.assertFalse(mode['plan']['active'])

    def test_recovery_preserves_order_autodrain_preference_and_rejects_orphaned_editors(self):
        from runs import Runs
        self.command('setAutoDrain',autoDrain=False)
        self.command('setFollowupMode',mode='guide')
        self.enqueue('one')
        state=self.enqueue('two')
        first,second=[item['queueItemId'] for item in state['items']]
        self.command('reorderQueueItem',queueItemId=second,beforeQueueItemId=first)
        lock=dict(queueItemId=second,editorId='orphan')
        self.command('lockQueueItemEdit',**lock)
        self.assertTrue(self.server.runs.close())
        self.server.runs=Runs(self.server,self.server.history.filename)
        state=self.runs('snapshot')['queue']
        self.assertEqual([row['text'] for row in state['items']],['two','one'])
        self.assertEqual(state['pauseReason'],'manual')
        self.assertEqual(state['followupMode'],'guide')
        self.assertNotIn('editLock',state['items'][0])
        self.command('editQueueItem',newText='stale',status=409,**lock)
        self.command('lockQueueItemEdit',**lock)
        self.command('releaseQueueItemEdit',queueItemId=second)
        self.assertEqual(self.command('releaseQueueItemEdit',queueItemId=second)['status'],'noop')
        self.assertFalse(self.model.calls)

    def test_v4_queue_commands_use_original_validation_and_compare_revision(self):
        def rpc(method, **params):
            return fixture.NativeServicesTests.call(self,'agent',method,
                {'workspacePath':str(self.work),**params},executor='pi')
        rpc('createSession',sessionId=self.sid,model=self.selection)
        services=self.server.native_services
        def view():
            return services.projection.conversation_snapshot(self.sid,services.epoch)
        snapshot=view()
        def command(command_id, mode):
            envelope={'workspace':{'workspacePath':str(self.work),'workspaceKey':str(self.work)},
                      'sessionId':self.sid,'clientId':'fixture','commandId':command_id,
                      'type':'setFollowupMode','payload':{'mode':mode},'issuedAt':int(time.time()*1000),
                      'baseLogEpoch':snapshot['logEpoch'],'baseRevision':snapshot['revision']}
            return rpc('sendConversationCommandV4',sessionId=self.sid,envelope=envelope)
        self.assertEqual(command('config-1','guide')['status'],'accepted')
        self.assertEqual(command('config-1','guide')['status'],'duplicate')
        self.assertEqual(command('config-2','queue')['status'],'stale')
        self.assertEqual(view()['config']['followupMode'],'guide')

    def check_steering(self,kernel):
        self.kernel=kernel
        started,release=threading.Event(),threading.Event()
        self.addCleanup(release.set)
        def peer(body):
            if body.get('tools') and not started.is_set():
                started.set()
                release.wait(16)
        self.model.tool_selector=peer
        self.command('setFollowupMode',mode='guide')
        self.enqueue('first')
        self.assertTrue(started.wait(12))
        state=self.enqueue('fixture-steer')
        receipt=state['guidedInput']
        self.assertEqual(receipt['delivery'],'guide')
        self.assertEqual(receipt['requestId'],'request-first')
        self.assertEqual(receipt['afterToolCount'],0)
        self.enqueue('fixture-steer',status=409)
        release.set()
        row,=self.settled()
        self.assertEqual(row['guidedInputs'],[receipt])
        self.assertEqual(sum('fixture-steer' in str(req.get('messages',req.get('input',[]))) for _,req in self.model.calls),1)
        stored,=self.server.history.call({'op':'load','sessionId':self.sid})['turns']
        self.assertEqual(stored['guidedInputs'],[receipt])
        self.assertFalse(self.runs('snapshot')['queue']['items'])

    def test_steer_zcode(self):self.check_steering('zcode')
    def test_steer_pi(self):self.check_steering('pi')
    def test_steer_dsh(self):self.check_steering('dsh')
    def test_steer_opencode(self):self.check_steering('opencode')
    def test_steer_codex(self):self.check_steering('codex')


if __name__=='__main__':
    unittest.main()
