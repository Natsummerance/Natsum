"""Exercise original Runs, answer endpoints and browser under delayed transport."""
import http.client
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
from types import SimpleNamespace
import unittest

from omlx import ActiveRequest
from service import Workspace, _runs_of
import test_native_services as fixtures


class InteractionSync(unittest.TestCase):
    setUp = fixtures.NativeServicesTests.setUp

    def post(self, endpoint, payload, expected=200):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=15)
        try:
            conn.request('POST', '/v1/natsum/' + endpoint, json.dumps(payload),
                         {'Origin':self.server.origin, 'X-Natsum-Intent':'1', 'Content-Type':'application/json'})
            response = conn.getresponse()
            data = json.load(response)
            self.assertEqual(response.status, expected, data.get('error'))
            return data.get('value') if expected == 200 else data['error']
        finally:
            conn.close()

    def start(self, scenario):
        session = 'interaction-' + scenario
        rid = session + '-request'
        active = ActiveRequest()
        active.executor = 'pi'
        frames = queue.Queue()
        runs = _runs_of(self.server)
        self.answers = []
        self.released = {kind:threading.Event() for kind in ('question_end','approval_end')}
        self.delayed = {kind:threading.Event() for kind in self.released}

        def stream():
            while True:
                item = frames.get(timeout=60)
                yield item
                if item['kind'] == 'done':
                    break

        def emit(frame):
            if scenario == 'respond' and frame['kind'] in self.released:
                self.delayed[frame['kind']].set()
                self.released[frame['kind']].wait(20)
            frames.put(frame)

        agent = SimpleNamespace(id=rid, active=active, server=self.server, emit=emit)
        def ask():
            result = self.server.questions.wait(agent, {'questions':[dict(id='same-name',question='请选一项',
                allowFreeText=False, options=[dict(id='single', label='只选本项'),dict(id='other', label='另一项')])]})
            self.answers.append(result)

        def produce():
            try:
                if scenario == 'parallel':
                    other = threading.Thread(target=ask,daemon=True)
                    other.start()
                    with runs.lock:
                        runs.lock.wait_for(lambda:runs.pending('question',session),timeout=5)
                else:
                    ask()
                if scenario == 'held':
                    emit({'kind':'text','text':'remote-progress'})
                    # Same native form, including opaque field IDs. It is a separate invocation.
                    ask()
                if scenario in ('held','respond','parallel'):
                    result = self.server.approvals.wait(agent, dict(id='call',name='write_file',summary='写入本次测试文件'), 'proof.txt')
                    self.answers.append(result)
                if scenario == 'parallel':
                    other.join(15)
                emit({'kind':'text','text':'\n\nowner-complete'})
            finally:
                emit({'kind':'done'})
            if scenario=='replaced':
                with runs.lock:
                    runs.lock.wait_for(lambda:runs.rows[rid]['done'],timeout=6)
                replacement=ActiveRequest()
                replacement.executor='pi'
                replacement.replaces_turn=rid
                runs.start(rid+'-replay',session,replacement,
                    {'model':'fixture-model','messages':[{'role':'user','content':'updated prompt'}]},
                    iter([{'kind':'text','text':'edited-owner-complete'},{'kind':'done'}]),'oMLX','chat')

        runs.start(rid, session, active, {'model':'fixture-model','messages':[{'role':'user','content':'survey marker'}]},
                   stream(), 'oMLX', 'chat')
        thread = threading.Thread(target=produce,daemon=True)
        thread.start()
        def cleanup():
            active.cancelled.set()
            for release in self.released.values():
                release.set()
            thread.join(5)
            with runs.lock:
                runs.lock.wait_for(lambda:all(r['done'] for r in runs.rows.values()),timeout=5)
        self.addCleanup(cleanup)
        self.snap = dict(op='snapshot',sessionId=session,watch=True)
        with runs.lock:
            self.assertTrue(runs.lock.wait_for(lambda:runs.pending('question', session),timeout=6))
            if scenario == 'parallel':
                self.assertTrue(runs.lock.wait_for(lambda:runs.pending('approval',session),timeout=6))
        return session, rid

    def test_watch_request_recovery_only_in_current_session(self):
        runs = _runs_of(self.server)
        for rid,session in [('private','elsewhere'),('slow','mine'),('next','mine'),('fast','mine')]:
            active = ActiveRequest()
            active.executor = 'pi'
            stream = iter([{'kind':'text','text':'answer-'+rid},{'kind':'done'}])
            runs.start(rid,session,active,{'model':'fixture-model','messages':[{'role':'user','content':'check'}]},
                       stream,'oMLX','chat')
            with runs.lock:
                self.assertTrue(runs.lock.wait_for(lambda:runs.rows[rid]['done'],timeout=6))
        params = {'op':'snapshot','watch':True,'sessionId':'mine'}
        def watched(**extra):
            return [row['requestId'] for row in self.post('runs',{**params,**extra})['runs']]
        self.assertEqual(watched(),['fast','next'])
        self.assertEqual(watched(requestId='slow'),['fast','next','slow'])
        self.assertEqual(watched(requestId='next'),['fast','next'])
        self.assertEqual(watched(requestId='private'),['fast','next'])
        for invalid in [{'requestId':'slow','watch':False},{'requestId':{}},{'requestId':''}]:
            self.assertEqual(self.post('runs',{**params,**invalid},400)['code'],'invalid_watch')

    def test_owner_ack_precedes_delayed_journal_frame(self):
        session,rid = self.start('respond')
        runs = self.server.runs
        for kind,field,payload in [('question','pendingQuestions',{'answers':{'same-name':'single'}}),
                                  ('approval','pendingApprovals',{'allow':False})]:
            with runs.lock:
                self.assertTrue(runs.lock.wait_for(lambda:runs.pending(kind,session),timeout=6))
            current, = self.post('runs',self.snap)[field]
            response = dict(requestId=rid,id=current['id'],**payload)
            if kind=='question':
                self.assertEqual(self.post('question',{**response,'answers':{}},400)['code'],'invalid_question')
                self.assertEqual(self.post('runs',self.snap)[field][0]['id'],current['id'])
            self.assertEqual(self.post(kind,response),{'accepted':True})
            self.assertTrue(self.delayed[kind+'_end'].wait(3))
            self.assertEqual(self.post(kind,response,409)['code'],'expired_'+kind)
            self.assertFalse(self.post('runs',self.snap)[field], 'ACKed token must disappear before producer resumes')
            projection=self.server.native_services.projection
            self.assertFalse(projection._pending(projection._run_rows(session)))
            self.released[kind+'_end'].set()

    def browser(self,scenario):
        root = fixtures.ROOT
        dist = Path(os.getenv('NATSUM_PROJECT_DIST',root / 'frontend/gloom-app/natsum-web-dist'))
        self.server.frontend = Workspace(str(dist))
        self.addCleanup(self.server.frontend.close)
        models = self.bridge.models()
        self.bridge.models = lambda:[{**m,'name':'Interaction local','efforts':['high'],'defaultEffort':'high'} for m in models]
        session,rid = self.start(scenario)
        options = dict(scenario=scenario,session=session,requestId=rid,origin=self.server.origin,
                       report=os.getenv('NATSUM_PROJECT_REPORT'))
        result = subprocess.run(['node',str(root/'tests/interaction-sync-browser.cjs'),json.dumps(options)],
                                text=True,capture_output=True,cwd=root,timeout=80)
        self.assertEqual(result.returncode,0,result.stderr[-2000:])
        self.assertEqual(json.loads(result.stdout)['errors'],[])
        first={'answers':{'same-name':'single'},'cancelled':False}
        denial={'allow':False,'feedback':None}
        self.assertEqual(self.answers,{'held':[first,first,denial],'parallel':[first,denial]}.get(scenario,[first]))
        self.assertFalse(self.model.calls)

    def test_delayed_snapshot_does_not_reopen_answered_card(self):
        self.browser('stale')

    def test_first_subscription_failure_does_not_remount_card(self):
        self.browser('disconnect')

    def test_peer_expiration_while_stream_blocked_closes_once(self):
        self.browser('expired')

    def test_parallel_question_and_approval_keep_order_and_allow_retry(self):
        self.browser('parallel')

    def test_run_end_releases_reader_without_done_or_eof(self):
        self.browser('terminal')

    def test_peer_replaces_unobserved_tail_while_stream_stalled(self):
        self.browser('replaced')

    def test_switch_sessions_while_question_pending(self):
        self.browser('switch')

    def test_unresponsive_stream_follows_two_clients_and_new_request_tokens(self):
        self.browser('held')


if __name__ == '__main__':
    unittest.main()
