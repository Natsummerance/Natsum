"""Actual original V4 dispatch, private relay admission, SQLite and native terminals."""
import threading
import time
import unittest
from unittest.mock import patch
import native
import test_native_services as fixture


class ZCodeAttributionTests(unittest.TestCase):
    setUp = fixture.NativeServicesTests.setUp
    call = fixture.NativeServicesTests.call

    def test_gated_child_terminal_requires_exact_execution_and_is_consumed_once(self):
        sid='team-owner'
        self.server.modes.change(dict(op='permission',sessionId=sid,value='danger-full-access'))
        self.call('agent','createSession',dict(workspacePath=str(self.work),sessionId=sid,
                  model=dict(providerId='oMLX',modelId='fixture-model')),executor='zcode')
        sent,entered,release=threading.Event(),threading.Event(),threading.Event()
        self.addCleanup(release.set)
        def peer(body):
            if not body.get('tools'):return
            if not sent.is_set():
                sent.set()
                return 'Agent',dict(description='Read fixture',prompt='Read the fixture.',subagent_type='general-purpose'),None
            if 'call_fixture_1' not in str(body['messages']):
                entered.set()
                release.wait(15)
        self.model.tool_selector=peer
        self.call('tasks','sendPrompt',dict(taskId=sid,content='Test child attribution',queryId='root-call'),executor='zcode')
        self.assertTrue(entered.wait(15))
        native=self.server.native_services
        actor=next(iter(self.server.native_actors.actors.values()))
        def team():
            return self.call('agent','listSessionSubagents',dict(workspacePath=str(self.work),sessionId=sid),executor='zcode')
        child=team()['running'][0]['childSessionId']
        self.assertEqual(native.sessions[child]['sessionKind'],'subagent_child')
        runs=self.server.runs
        with runs.lock:
            row,=[r for r in runs.rows.values() if r['sessionId']==child]
            parent,task,agent,execution=row['active'].zcode_child_key
        self.assertEqual(task,child)
        terminal=dict(childSessionId=child,agentId=agent,executionId=execution,status='completed')
        for delta in [dict(executionId='old'),dict(parked=True),dict(status='running'),dict(childSessionId='another')]:
            native.zcode_attribution.child_terminal(actor,parent,{**terminal,**delta})
        self.assertFalse(actor.requests[row['turn']['id']].get('finishing_child'))
        release.set()
        with runs.lock:self.assertTrue(runs.lock.wait_for(lambda:row['active'] is None,timeout=12))
        self.assertEqual(row['turn']['state'],'completedSuccess')
        self.assertEqual(row['turn']['answer'],'fixed native response')
        native.zcode_attribution.child_terminal(actor,parent,terminal)
        self.assertEqual(sum(f['kind']=='run_end' for f in row['frames']),1)
        self.assertEqual(team()['ended']['items'][0]['childSessionId'],child)
        self.assertNotIn(child,{r['sessionId'] for r in runs.snapshot()['runs']})

    def test_goal_control_and_model_turn_share_input_but_only_one_model_query(self):
        from zcode_attribution import ZCodeAttribution, ModelError
        control={'type':'turn.started','payload':{'inputId':'request'}}
        model={'type':'turn.started','payload':{'inputId':'request','queryId':'query_request'}}
        records=[control,model]
        class Journal:
            def request(self,method,args):
                return {'events':records} if method=='session/events' else {'runtime':{'eventSeq':4}}
        owner=ZCodeAttribution(None)
        event,_=owner._started(Journal(),'session','request')
        self.assertIs(event,model)
        records.append(dict(model))
        with self.assertRaises(ModelError):owner._started(Journal(),'session','request')

    def test_original_v4_turn_and_memory_use_actual_query_without_resubmission(self):
        sid = 'owned-attribution'
        self.call('agent', 'createSession', {'workspacePath': str(self.work), 'sessionId': sid, 'mode': 'yolo',
                  'model': {'providerId': 'oMLX', 'modelId': 'fixture-model'}}, executor='zcode')
        actor = next(iter(self.server.native_actors.actors.values()))
        seen = []
        original = native.InferenceHandler.do_POST
        def observe(handler):
            if handler.path.startswith('/v1/'):
                seen.append((handler.headers.get('x-zcode-query-source'), handler.headers.get('x-query-id')))
            return original(handler)
        with patch.object(native.InferenceHandler, 'do_POST', observe):
            self.call('tasks', 'sendPrompt', {'taskId': sid, 'content': 'Initial owned native fixture',
                      'queryId': 'owned-first'}, executor='zcode')
            list(self.server.runs.events('owned-first'))
            envelope = {'workspace': {'workspacePath': str(self.work), 'workspaceKey': str(self.work)},
                        'commandId': 'query_original-native-input', 'clientId': 'fixture',
                        'issuedAt': int(time.time()*1000), 'sessionId': actor.native_session_id, 'type': 'sendText',
                        'payload': {'text': 'Original native V4 second input', 'modelSelection': {
                            'providerId': 'natsum', 'modelId': 'fixture-model', 'options': {'reasoningLevel': 'none'}}}}
            ack = actor.request('v4/command', envelope)
            self.assertEqual(ack['status'], 'accepted', ack)
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                rows = self.server.runs.snapshot()['runs']
                if len(rows) == 2 and all(row['state'] == 'completedSuccess' and not row.get('backgroundActive') for row in rows):
                    break
                time.sleep(.03)
            self.assertEqual(len(rows), 2, rows)
            self.assertTrue(all(row['state'] == 'completedSuccess' for row in rows), rows)
            adopted = next(row for row in rows if row['requestId'] != 'owned-first')
            self.assertEqual(adopted['text'], 'Original native V4 second input')
            self.assertEqual(adopted['answer'], 'fixed native response')
            self.assertEqual(len(self.server.history.call({'op': 'load', 'sessionId': sid})['turns']), 2)
            self.assertEqual(actor.request('v4/command', envelope)['status'], 'duplicate')
            self.assertIn(('main_turn', 'original-native-input'), seen)
            # Original memory is an additional model call attributed to the
            # same turn, never a fabricated third user prompt/Run.
            self.assertTrue(all(source != 'project_memory_extract' or query in ('owned-first', 'original-native-input')
                                for source, query in seen), seen)
            self.assertEqual(sum(row['usage']['modelRequestCount'] for row in rows), len(self.model.calls))
            self.assertEqual(len(self.server.runs.snapshot()['runs']), 2)
            self.assertFalse(actor.dead.is_set())


if __name__ == '__main__':
    unittest.main()
