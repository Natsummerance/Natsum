"""Durable native run ownership, detach/replay and interrupted-run recovery."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from history import History
from omlx import ActiveRequest, OmlxBridge, ModelError
from runs import Runs
from service import Server, Workspace


class RunOwnershipTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='natsum-run-owner-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);work=self.root/'workspace';work.mkdir()
        self.workspace=Workspace(str(work));self.addCleanup(self.workspace.close)
        self.server=SimpleNamespace(workspace=self.workspace,omlx=SimpleNamespace(finish=lambda *_:None))
        self.path=self.root/'history.sqlite'
        self.owner=Runs(self.server,self.path);self.addCleanup(self.owner.close)

    def start(self,name,stream,session='shared'):
        active=ActiveRequest();active.executor='pi'
        self.owner.start(name,session,active,{'model':'fixture','messages':[{'role':'user','content':'synthetic task'}]},stream,'oMLX','chat')
        return active

    def test_native_tool_and_command_terminals_persist_without_invented_answer(self):
        for name, frames in (('tools-only', [
            {'kind':'tool','id':'native-proof','name':'native_fixture_tool','state':'succeeded','result':'fixture completion'},
            {'kind':'done'}]), ('native-command', [{'kind':'done'}])):
            with self.subTest(name=name):
                self.start(name, iter(frames), session=name)
                completed=list(self.owner.events(name))
                self.assertEqual(self.owner.rows[name]['turn']['state'],'completedSuccess',completed)
                self.assertTrue(any(frame['kind']=='done' for frame in completed),completed)
                self.owner.publish_background(name, {'kind':'background','active':False,'count':0,'scope':'actor'})
                history=History(str(self.path),str(self.workspace.root),None)
                try:
                    stored=history.call({'op':'load','sessionId':name})['turns']
                    self.assertEqual(len(stored),1)
                    self.assertEqual(stored[0]['answer'],'')
                    self.assertEqual(stored[0]['state'],'completedSuccess')
                finally:history.close()

    def test_usage_updates_sum_calls_without_double_counting_sdk_aggregate(self):
        frames = [
            {'kind':'usage','scope':'model-call','source':'model-relay','callId':'first','usage':{'prompt_tokens':10}},
            {'kind':'usage','scope':'model-call','source':'model-relay','callId':'first','callState':'completed',
             'usage':{'prompt_tokens':15,'completion_tokens':3,'total_tokens':18}},
            {'kind':'usage','scope':'model-call','callId':'sdk-copy','usage':{'prompt_tokens':15,'completion_tokens':3,'total_tokens':18}},
            {'kind':'usage','scope':'model-call','source':'model-relay','callId':'second','callState':'completed',
             'usage':{'prompt_tokens':20,'completion_tokens':4,'total_tokens':24}},
            {'kind':'usage','scope':'turn','usage':{'prompt_tokens':35,'completion_tokens':7,'total_tokens':42}},
            {'kind':'text','text':'two native calls'}, {'kind':'done'}]
        self.start('usage', iter(frames)); list(self.owner.events('usage'))
        def check():
            turn=self.owner.snapshot()['runs'][0]
            self.assertEqual(turn['usage'], {'prompt_tokens':35,'completion_tokens':7,'total_tokens':42,
                'modelRequestCount':2,'modelErrorCount':0})
            self.assertEqual(turn['usageDiagnostics']['source'],'model-relay')
            self.assertIn('reasoning_tokens',turn['usageDiagnostics']['incompleteCounters'])
        check()
        self.owner.close();self.owner=Runs(self.server,self.path)
        try:check()
        finally:self.owner.close()

    def test_original_native_cancel_terminal_marks_interrupted(self):
        active=self.start('native-cancel',iter([{'kind':'done','cancelled':True}]))
        list(self.owner.events('native-cancel'))
        self.assertFalse(active.cancelled.is_set())
        self.assertEqual(self.owner.snapshot()['runs'][0]['state'],'completedInterrupted')

    def test_detach_does_not_cancel_and_replay_is_exclusive(self):
        release=threading.Event();self.addCleanup(release.set)
        def native():
            yield {'kind':'text','text':'first'}
            release.wait(5)
            yield {'kind':'text','text':' second'}
            yield {'kind':'done'}
        active=self.start('detach',native())
        attached=self.owner.events('detach')
        first=next(frame for frame in attached if frame['kind']=='text');attached.close()
        self.assertFalse(active.cancelled.is_set())
        with self.assertRaises(ModelError):self.start('conflict',iter([]))
        release.set()
        replay=list(self.owner.events('detach',first['sequence']))
        self.assertTrue(all(frame['sequence']>first['sequence'] for frame in replay if frame['kind']!='heartbeat'))
        self.assertEqual([f['text'] for f in replay if f['kind']=='text'],[' second'])
        self.assertEqual(self.owner.snapshot()['runs'][0]['answer'],'first second')
        self.assertEqual(self.owner.snapshot()['runs'][0]['state'],'completedSuccess')
        history=History(str(self.path),self.workspace.root,None)
        try:self.assertEqual(history.call({'op':'load','sessionId':'shared'})['turns'][0]['answer'],'first second')
        finally:history.close()
        self.assertTrue(self.owner.close())
        self.owner=Runs(self.server,self.path)
        self.assertEqual(self.owner.snapshot()['runs'][0]['answer'],'first second')
        repeated=[]
        def repeat():
            repeated.append(True)
            yield {'kind':'done'}
        with self.assertRaises(ModelError):self.start('detach',repeat())
        self.assertEqual(repeated,[],'a persisted request must never execute again after restart')
        self.owner.close()

    def test_explicit_cancel_pending_interaction_and_owner_lease(self):
        def native():
            yield {'kind':'question','id':'native-option','requestId':'cancel','questions':[{'id':'q','question':'synthetic'}]}
            while not active.cancelled.wait(.01):pass
            yield {'kind':'error','message':'cancelled'}
        active=ActiveRequest();active.executor='pi'
        self.owner.start('cancel','approval',active,{'model':'fixture','messages':[{'role':'user','content':'synthetic'}]},native(),'oMLX','chat')
        subscriber=self.owner.events('cancel')
        next(frame for frame in subscriber if frame['kind']=='question');subscriber.close()
        self.assertEqual(self.owner.snapshot()['pendingQuestions'][0]['id'],'native-option')
        with self.assertRaises(ModelError):Runs(self.server,self.path)
        self.owner.cancel('cancel');list(self.owner.events('cancel'))
        self.assertTrue(active.cancelled.is_set())
        self.assertEqual(self.owner.snapshot()['runs'][0]['state'],'completedInterrupted')
        self.assertEqual(self.owner.snapshot()['pendingQuestions'],[])

    def test_interrupted_durable_run_is_reconciled_without_reexecution(self):
        initial={'id':'interrupted','text':'synthetic interrupted task','answer':'','reasoning':'','model':'fixture','started':1,'state':'running'}
        self.owner._call('open',workspace=self.workspace.root,guiSessionId='old-session',requestId='interrupted',executor='pi',
                         model={'id':'fixture','provider':'oMLX'},task='chat',turn=initial)
        self.owner.close()
        self.owner=Runs(self.server,self.path)
        try:
            record=self.owner.snapshot()['runs'][0]
            self.assertEqual(record['state'],'completedInterrupted')
            self.assertIn('没有自动重发',record['error'])
        finally:self.owner.close()

    def test_terminal_history_and_frames_roll_back_as_one_transaction(self):
        initial={'id':'atomic','text':'synthetic task','answer':'','reasoning':'','model':'fixture','started':2,'state':'running'}
        job=self.owner._call('open',workspace=self.workspace.root,guiSessionId='atomic-session',requestId='atomic',executor='pi',
                             model={'id':'fixture','provider':'oMLX'},task='chat',turn=initial)
        invalid={**initial,'answer':'result','ended':4,'firstToken':1,'state':'completedSuccess'}
        with self.assertRaises(ModelError):self.owner._call('settle',jobId=job['jobId'],state='completed',turn=invalid)
        stored=self.owner._call('list',workspace=self.workspace.root)[0]
        self.assertEqual(stored['job']['state'],'running')
        self.assertEqual(stored['frames'],[])

    def test_native_background_events_update_settled_history_without_new_turn(self):
        self.start('background',iter([{'kind':'tool','id':'shell','name':'native-shell','summary':'native-shell','started':1,'state':'running'},
                                      {'kind':'text','text':'server started'},{'kind':'done'}]))
        list(self.owner.events('background'))
        self.owner.publish_background('background',{'kind':'background','active':True,'count':1})
        self.assertTrue(self.owner.has_active('shared'))
        before=self.owner.snapshot()
        with patch.object(self.owner,'_call',side_effect=ModelError(503,'worker_unavailable','synthetic storage failure')):
            with self.assertRaises(ModelError):
                self.owner.publish_background('background',{'kind':'text','text':'must not project uncommitted text'})
        self.assertEqual(self.owner.snapshot(),before)
        self.owner.publish_background('background',{'kind':'tool','id':'shell','name':'native-shell','state':'succeeded','ended':2,'result':'native exit'})
        self.owner.publish_background('background',{'kind':'background','active':False,'count':0})
        history=History(str(self.path),self.workspace.root,None)
        try:
            saved=history.call({'op':'load','sessionId':'shared'})['turns']
            self.assertEqual(len(saved),1)
            self.assertEqual(saved[0]['tools'][0]['state'],'succeeded')
            self.assertFalse(saved[0]['backgroundActive'])
        finally:history.close()

    def test_native_tools_only_terminal_is_success(self):
        self.start('tools-only',iter([{'kind':'tool','id':'shell','name':'native-shell','state':'succeeded'}, {'kind':'done'}]))
        list(self.owner.events('tools-only'))
        self.assertEqual(self.owner.snapshot()['runs'][0]['state'],'completedSuccess')

    def test_http_subscriber_disconnect_keeps_same_server_run(self):
        origin='http://127.0.0.1:5188'
        bridge=OmlxBridge(8000,'','','')
        bridge.models=lambda:[{'id':'fixture','provider':'oMLX','loaded':True,'loading':False,'efforts':[],'service':'omlx'}]
        bridge._headers=lambda *_:{'Content-Type':'application/json'}
        server=Server(0,self.workspace,origin,omlx=bridge,title_provider=lambda _:None)
        server.data_root=self.root/'native-profile'
        server.history=History(str(self.root/'http.sqlite'),self.workspace.root,None)
        release=threading.Event()
        def native(*_):
            yield {'kind':'text','text':'desktop'}
            release.wait(5)
            yield {'kind':'text','text':' and phone'}
            yield {'kind':'done'}
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def post(action,payload):
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
            conn.request('POST','/v1/natsum/'+action,json.dumps(payload),{'Origin':origin,'Content-Type':'application/json'})
            return conn,conn.getresponse()
        try:
            with patch('service.dispatch',native):
                conn,response=post('chat',{'requestId':'http-owned','model':'fixture','messages':[{'role':'user','content':'synthetic'}]})
                self.assertEqual(response.status,200)
                self.assertEqual(response.getheader('X-Natsum-Run-Owner'),'server')
                while json.loads(response.readline())['kind']!='text':pass
                response.close();conn.close()
                conn,response=post('runs',{'op':'snapshot'})
                snapshot=json.load(response)['value'];conn.close()
                self.assertEqual(snapshot['runs'][0]['id'],'http-owned')
                self.assertEqual(snapshot['runs'][0]['state'],'running')
                release.set()
                conn,response=post('runs',{'op':'events','requestId':'http-owned','after':0})
                frames=[json.loads(line) for line in response.read().splitlines()];conn.close()
                self.assertEqual([f['text'] for f in frames if f['kind']=='text'],['desktop',' and phone'])
                self.assertEqual(frames[-1]['kind'],'done')
        finally:
            release.set();server.shutdown();server.server_close();thread.join()
            if server.runs:server.runs.close()
            server.history.close()
