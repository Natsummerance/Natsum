"""Original native prompt owns its Runs/History projection; no real inference."""
import sys
from pathlib import Path
import time
import threading
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend/natsum-service'),str(ROOT/'tests')]
import test_native_services as fixture

class DshNativeAdoption(unittest.TestCase):
    setUp=fixture.NativeServicesTests.setUp
    call=fixture.NativeServicesTests.call

    def remote(self,method,params):
        return self.call('nativeRemote',method,{'sessionId':'adoption-fixture',
            'selection':{'providerId':'oMLX','modelId':'fixture-model'},**params},executor='dsh')

    def wait_run(self, count):
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            runs=self.server.runs
            if runs is not None:
                values=runs.snapshot()['runs']
                if len(values)>=count and all(row['state']!='running' for row in values):return values
            time.sleep(.03)
        self.fail('Native turn did not settle: '+str(self.server.runs.snapshot() if self.server.runs else 'not admitted'))

    def test_original_prompt_two_turns_adopt_once_and_preserve_native_history(self):
        catalog=self.remote('describe',{})
        self.assertIn('sidechat/fork',{row['namespace']+'/'+row['method'] for row in catalog['methods']})
        actor=next(iter(self.server.native_actors.actors.values()));pid=actor.resources.process.pid
        self.assertEqual(self.model.calls,[])
        for index in range(2):
            result=self.remote('invoke',{'namespace':'session','method':'prompt','requestId':'wire-'+str(index),
                'args':{'request':{'sessionId':catalog['nativeSessionId'],'requestId':'prompt-'+str(index),
                'mode':'queue','content':[{'type':'text','text':'Native remote fixture '+str(index)}]}}})
            self.assertTrue(result['ok'],result)
            rows=self.wait_run(index+1)
            self.assertEqual({row['state'] for row in rows},{'completedSuccess'},rows)
            self.assertTrue(all('fixed native response' in row['answer'] for row in rows),rows)
        self.assertIsNone(actor.resources.process.poll());self.assertEqual(actor.resources.process.pid,pid)
        turns=self.server.history.call({'op':'load','sessionId':'adoption-fixture'})['turns']
        self.assertEqual(len(turns),2,turns)
        requests=[body for path,body in self.model.calls if path.endswith('/chat/completions')]
        self.assertEqual(len(requests),2,self.model.calls)
        self.assertIn('Native remote fixture 0',str(requests[-1]))
        self.assertIn('fixed native response',str(requests[-1]))
        self.assertEqual(len({row['id'] for row in turns}),2)
        frames=[frame for row in self.server.runs.rows.values() for frame in row['frames']]
        self.assertTrue(any(frame.get('scope')=='model-call' and frame.get('callId') for frame in frames if frame['kind']=='usage'))

    def test_sidechat_native_fork_adoption_and_owned_continuation_share_actual_ledger(self):
        catalog=self.remote('describe',{})
        parent=catalog['nativeSessionId']
        self.remote('invoke',{'namespace':'session','method':'prompt','args':{'request':{'sessionId':parent,
            'requestId':'parent-source','mode':'queue','content':[{'type':'text','text':'Parent fork fixture context'}]}}})
        self.wait_run(1)
        fork=self.remote('invoke',{'namespace':'sidechat','method':'fork','args':{'request':{'sessionId':parent}}})
        self.assertTrue(fork['ok'],fork);child=fork['value']['sessionId']
        self.remote('invoke',{'namespace':'session','method':'prompt','args':{'request':{'sessionId':child,
            'requestId':'child-source','mode':'queue','content':[{'type':'text','text':'Child native fixture turn'}]}}})
        self.wait_run(2)
        actors=list({id(value):value for value in self.server.native_actors.actors.values()}.values())
        self.assertEqual(len(actors),1);pid=actors[0].resources.process.pid
        metadata=self.server.native_services.sessions[child]
        self.assertEqual(metadata['nativeProfileOwner'],'adoption-fixture')
        self.assertEqual(metadata['parentSessionId'],parent)
        result=self.call('tasks','sendPrompt',{'taskId':child,'content':'Child owned continuation','queryId':'owned-child'},executor='dsh')
        self.assertEqual(result['status'],'accepted')
        list(self.server.runs.events('owned-child'))
        rows=self.server.runs.snapshot()['runs'];self.assertEqual({row['state'] for row in rows},{'completedSuccess'},rows)
        actors=list({id(value):value for value in self.server.native_actors.actors.values()}.values())
        self.assertEqual(len(actors),1);self.assertEqual(actors[0].resources.process.pid,pid)
        self.assertIn('Child native fixture turn',str(self.model.calls[-1]))
        self.assertIn('Parent fork fixture context',str(self.model.calls[-1]))
        self.assertEqual(len(self.server.history.call({'op':'load','sessionId':child})['turns']),2)
        self.call('tasks','sendPrompt',{'taskId':'adoption-fixture','content':'Parent still available','queryId':'owned-parent'},executor='dsh')
        list(self.server.runs.events('owned-parent'))
        self.assertNotIn('Child owned continuation',str(self.model.calls[-1]))
        self.assertIn('Parent fork fixture context',str(self.model.calls[-1]))

    def test_original_queue_runs_after_existing_turn_and_totals_match_real_calls(self):
        catalog=self.remote('describe',{});native_sid=catalog['nativeSessionId']
        entered=threading.Event();release=threading.Event()
        def wait_first(_body):
            if not entered.is_set():entered.set();release.wait(10)
            return None
        self.model.tool_selector=wait_first
        self.addCleanup(release.set)
        def prompt(index):
            return self.remote('invoke',{'namespace':'session','method':'prompt','args':{'request':{
                'sessionId':native_sid,'requestId':'queued-'+str(index),'mode':'queue',
                'content':[{'type':'text','text':'Queued native input '+str(index)}]}}})
        self.assertTrue(prompt(1)['ok']);self.assertTrue(entered.wait(5))
        self.assertTrue(prompt(2)['ok'])
        self.assertEqual(len(self.server.runs.snapshot()['runs']),1)
        release.set();rows=self.wait_run(2)
        self.assertEqual({row['state'] for row in rows},{'completedSuccess'},rows)
        self.assertEqual(len(self.model.calls),2,self.model.calls)
        self.assertTrue(all(row.get('usage',{}).get('prompt_tokens')==30 for row in rows),rows)
        self.assertTrue(all(row.get('usage',{}).get('completion_tokens')==3 for row in rows),rows)
        self.assertTrue(all(row.get('usage',{}).get('modelRequestCount')==1 for row in rows),rows)
        self.assertTrue(all(row.get('usageDiagnostics',{}).get('source')=='model-relay' for row in rows),rows)
        self.assertEqual(len(self.server.history.call({'op':'load','sessionId':'adoption-fixture'})['turns']),2)

    def test_native_stream_controls_remain_bound_to_original_producer(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from native_services import NativeServices
        ns=NativeServices(self.server);self.addCleanup(ns.close)
        calls=[]
        def make(label):return SimpleNamespace(dead=threading.Event(),native_session_id='native-'+label,request=lambda method,params:(calls.append((label,method,params)) or {'id':params.get('id')}))
        one,two=make('original'),make('replacement')
        scope={'sessionId':'stream-owner','id':'original-stream'}
        with patch.object(ns,'_authorized_actor',side_effect=[one,two]) as authorize,patch.object(ns,'_verify_remote_authority') as guard:
            ns._native_remote('stream/open',scope,self.bridge,'dsh')
            ns._native_remote('describe',{'sessionId':'stream-owner'},self.bridge,'dsh')
            ns._native_remote('stream/push',{**scope,'value':{'exact':'native-wire'}},self.bridge,'dsh')
            self.assertIs(guard.call_args.args[0],one)
            self.assertEqual(calls[-1][0],'original');self.assertEqual(authorize.call_count,2)

if __name__=='__main__':unittest.main()
