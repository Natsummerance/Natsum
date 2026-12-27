"""Rerun and edit through the real V4 channel, native CLIs and disposable history."""
import json
import time
import unittest
from unittest.mock import patch

import test_queue_v4_delivery as fixtures
import test_native_projection as projection_fixtures
from runs import Runs


class AutoReplay(unittest.TestCase):
    setUp = fixtures.Delivery.setUp
    call = fixtures.Delivery.call
    accept = fixtures.Delivery.accept
    send = fixtures.Delivery.send
    rpc = fixtures.Delivery.rpc
    wait = fixtures.Delivery.wait
    runs = fixtures.Delivery.runs

    def seed(self, **extra):
        rules = [dict(provider='oMLX', model='fixture-model', task=task, executor=kernel)
                 for task, kernel in (('chat', 'pi'), ('coding', 'zcode'), ('plan', 'zcode'), ('goal', 'zcode'))]
        self.server.preferences.call({'patch': {'routeRules': rules}, 'expectedRevision': 0}, self.server.history)
        self.kernel = 'auto'
        self.accept('original', 'startNow', text='Reply with the fixture result.', **extra)
        self.kernel = 'pi'
        self.assertEqual(self.wait('original')['requestedExecutor'], 'auto')

    def replay(self, prior, rid, executor, expected, text=None, *, status=200):
        scope = {'workspacePath': str(self.work), 'sessionId': self.sid}
        body = {'target': {'entityId': prior, 'rowId': 1}}
        if text is not None:
            body.update(newText=text, workspaceMode='preserve')
        envelope = dict(sessionId=self.sid, clientId='fixture', commandId=rid, issuedAt=int(time.time() * 1000),
            type='retryTurn' if text is None else 'editUserQuery', payload=body,
            workspace={'workspacePath': str(self.work), 'workspaceKey': str(self.work)},
            baseLogEpoch='natsum-host', baseRevision=self.server.runs.history_revision)
        result = self.call('agent', 'sendConversationCommandV4', {**scope, 'localRow': True, 'envelope': envelope},
                           executor=executor, status=status)
        if status != 200:
            return result['error']['code']
        self.assertEqual(result['status'], 'accepted')
        self.kernel = expected
        turn = self.wait(rid)
        self.assertEqual(turn['replacesTurnId'], prior)
        self.assertEqual(turn['requestedExecutor'], executor or expected)
        self.assertNotIn(self.sid, self.server.runs._editing)
        actor, = [a for a in self.server.native_services._actors(self.sid, expected)
                  if a.resources.context.get('branch') == rid]
        self.assertNotIn('nativeSessionId', actor.resources.context)
        return actor.resources.context

    def test_auto_edit_and_manual_retry_follow_current_selection(self):
        self.seed()
        self.replay('original', 'edited', 'auto', 'zcode', 'Inspect this python fixture')
        self.replay('edited', 'retried', 'pi', 'pi')
        turns = self.server.history.call({'op': 'load', 'sessionId': self.sid})['turns']
        self.assertEqual([(row['id'], row['text']) for row in turns], [('retried', 'Inspect this python fixture')])

    def test_retry_and_edit_keep_quotes_for_execution_only(self):
        quoted='Python implementation from a quoted message.'
        self.seed(conversationQuotes=[dict(text=quoted)])
        self.replay('original','retry-plain','auto','pi')
        picked=[]
        def select(body):
            messages=body.get('messages',[])
            if messages and 'Select one available execution kernel' in str(messages[0]):
                picked.append(json.loads(messages[-1]['content'])['request'])
                return '{"kernel":"pi"}'
        self.model.response_for=select
        self.replay('retry-plain','edit-with-quote','model','pi','Describe the reference.')
        self.assertEqual(picked,['Describe the reference.'])
        self.assertIn(quoted,json.dumps(self.model.calls[-1][1]['messages']))

    def test_native_progress_is_removed_with_its_superseded_turn(self):
        called = []
        def selector(body):
            if called or not any(t.get('function', t).get('name') == 'todo_write' for t in body.get('tools', [])):
                return None
            called.append(True)
            return 'todo_write', {'todos': [{'content': 'Old branch step', 'status': 'in_progress'}]}, None
        self.model.tool_selector = selector
        self.kernel = 'dsh'
        self.accept('prior-plan', 'startNow', text='Sketch the fixture steps.')
        self.wait('prior-plan')
        self.assertTrue(called)
        self.assertEqual(self.runs('activity')['plan']['items'][0]['content'], 'Old branch step')
        self.replay('prior-plan', 'new-branch', 'pi', 'pi', 'Reply to the unrelated fixture.')
        self.assertIsNone(self.runs('activity')['plan'])
        self.assertIsNone(self.server.native_services.projection._plan_state(self.sid))

    def test_plan_and_goal_still_gate_auto_retry(self):
        self.seed()
        change = lambda op, **params: self.server.modes.change(dict(op=op, sessionId=self.sid, **params))
        change('permission', value='workspace-write')
        change('plan', active=True)
        context = self.replay('original', 'plan-retry', 'auto', 'zcode')
        self.assertEqual((context['planMode'], context['permission']), (True, 'read-only'))
        change('plan', active=False)
        change('create', objective='Isolated replay objective')
        context = self.replay('plan-retry', 'objective-retry', 'auto', 'zcode')
        self.assertEqual((context['planMode'], context['permission']), (False, 'workspace-write'))
        self.assertIn('Isolated replay objective', str(self.model.calls[-1]))

    def test_native_plugin_is_required_on_replay_and_manual_failure_preserves_history(self):
        self.seed()
        from service import _local_features_of
        worker = _local_features_of(self.server)
        original = worker.call
        text = 'Use [@Fixture](plugin://fixture@local)'
        def context(req, *args, **kwargs):
            if req.get('method') == 'promptContext' and req['args'][0]['prompt'] == text:
                return {'prompt': text, 'nativePlugin': True}
            return original(req, *args, **kwargs)
        with patch.object(worker, 'call', side_effect=context):
            self.replay('original', 'plugin-edit', 'auto', 'zcode', text)
            count = len(self.model.calls)
            self.assertEqual(self.replay('plugin-edit', 'denied', 'pi', None, status=409), 'unsupported_capability')
            self.assertEqual(len(self.model.calls), count)
            self.assertNotIn(self.sid, self.server.runs._editing)
            turns = self.server.history.call({'op': 'load', 'sessionId': self.sid})['turns']
            self.assertEqual([t['id'] for t in turns], ['plugin-edit'])

    def test_host_worktree_directory_survives_legacy_retry(self):
        directory = self.work.parent / 'owned-worktree'
        directory.mkdir()
        envelope = {'workspace': {'workspacePath': str(self.work)}, 'commandId': 'tree', 'clientId': 'fixture',
            'sessionId': None, 'issuedAt': 1, 'type': 'createSession', 'payload': {
                'workspaceId': str(self.work), 'sessionId': self.sid, 'cwd': str(directory),
                'firstInput': {'text': 'Neutral input', 'modelSelection': self.selection}}}
        self.call('agent', 'initialize', {'workspacePath': str(self.work)})
        ack = self.server.native_services.worktree_command({
            'workspacePath': str(self.work), 'executor': 'pi', 'envelope': envelope}, bridge=self.bridge)
        self.assertEqual(ack['status'], 'accepted')
        self.wait('tree:input')
        context = self.replay('tree:input', 'retry-tree', None, 'pi')
        self.assertEqual(context['workspace'], str(directory))
        self.assertEqual(context['ownerWorkspace'], str(self.work))


class DurableProgress(unittest.TestCase):
    setUp = projection_fixtures.NativeProjectionTests.setUp

    def test_reopening_after_edit_keeps_progress_of_unmodified_turns(self):
        sid = 'branch'
        owner = Runs(self.server, self.history.filename)
        self.addCleanup(owner.close)
        for i, name in enumerate(('retained', 'replaced', 'new')):
            start = int(time.time() * 1000)
            turn = dict(id=name, model='fixture-model', provider='oMLX', executor='dsh', text=name,
                        state='running', answer='', reasoning='', started=start)
            if name == 'new':
                turn['replacesTurnId'] = 'replaced'
            job = owner._call('open', workspace=self.server.workspace.root, guiSessionId=sid,
                requestId=name, executor='dsh', model={'id': 'fixture-model', 'provider': 'oMLX'}, task='chat', turn=turn)
            if name != 'new':
                for kind, data in [('todo/write', {'todos': [{'content': name, 'status': 'in_progress'}]}),
                                   ('goal/change', {'operation': 'create', 'objective': name, 'id': name})]:
                    owner._call('frame', jobId=job['jobId'], eventId=f'progress-{i}-{kind}',
                                frame={'kind': 'native', 'executor': 'dsh', 'method': 'session.event',
                                       'params': {'event': {'type': kind, 'data': data}}})
            turn.update(answer='ok', state='completedSuccess', ended=start+1)
            owner._call('settle', jobId=job['jobId'], state='completed', turn=turn, terminalFrame={'kind': 'done'})
            state = self.projection.activity(sid)
            expected = name if i != 2 else 'retained'
            self.assertEqual(state['plan']['items'][0]['content'], expected)
            self.assertEqual(state['nativeGoal']['objective'], expected)
        self.assertTrue(owner.close())
        self.server.runs = Runs(self.server, self.history.filename)
        self.addCleanup(self.server.runs.close)
        self.assertEqual(self.projection._plan_state(sid)['items'][0]['content'], 'retained')
        self.assertEqual(self.projection._dsh_goal_state(sid)['objective'], 'retained')
        self.assertEqual(self.projection.session_snapshot(sid)['projection']['target']['objective'], 'retained')


if __name__ == '__main__':
    unittest.main()
