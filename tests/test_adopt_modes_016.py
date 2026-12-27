"""Use the real goal drivers, team notifications, relay and session stores."""
import io
import json
import threading
import time
import unittest

import test_queue_v4_delivery as fixture
from omlx import ModelError
from test_native_services import MockNativeServicesModel


class GoalModel(MockNativeServicesModel):
    """ZCode's verifier needs plain JSON while model turns still use SSE."""
    def do_POST(self):
        if not self.path.endswith('/chat/completions'):
            return super().do_POST()
        raw = self.rfile.read(int(self.headers['Content-Length']))
        body = json.loads(raw)
        if not body.get('stream') and 'nextAction' in str(body['messages'][-1]):
            self.server.calls.append((self.path, body))
            reply = self.server.response_for(body)
            return self.send_json({
                'id': 'verify', 'object': 'chat.completion', 'model': 'fixture-model', 'created': int(time.time()),
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': reply}, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 20, 'completion_tokens': 10, 'total_tokens': 30}})
        original = self.rfile
        try:
            self.rfile = io.BytesIO(raw)
            return super().do_POST()
        finally:
            self.rfile = original


class NativeContinuationModes(unittest.TestCase):
    setUp = fixture.Delivery.setUp
    call = fixture.Delivery.call
    send = fixture.Delivery.send
    accept = fixture.Delivery.accept
    rpc = fixture.Delivery.rpc
    wait = fixture.Delivery.wait
    runs = fixture.Delivery.runs

    def permission(self, value):
        self.server.modes.change(dict(op='permission', sessionId=self.sid, value=value))

    def two_rounds(self, kernel):
        self.kernel = kernel
        self.permission('danger-full-access')
        self.model.RequestHandlerClass = GoalModel
        turns = []
        def peer(body):
            if not body.get('tools'):
                return json.dumps(dict(passed=len(turns) >= 2, reason='Fixture checkpoint',
                                       nextAction='Verify the second fixture.'))
            turns.append(body)
            if len(turns) == 2:
                self.entered.set()
                self.release.wait(30)
            return 'Neutral fixture answer.'
        self.model.response_for = peer
        self.accept('narrow-goal', 'startNow', kind='sendGoalCommand', mode='build', text='Check two fixtures.')
        self.assertTrue(self.entered.wait(25))
        runs = self.server.runs
        actor, = self.server.native_services._actors(self.sid, kernel)
        with actor.lock:
            adopted = {key: row for key, row in actor.requests.items() if row.get('adopted')}
            self.assertEqual([r['settled'] for r in adopted.values()], [True, False])
            self.assertEqual(actor.resources.context['permission'], 'read-only')
            self.assertEqual([r['active'].runtime_context['permission'] for r in adopted.values()],
                             ['read-only', 'read-only'])
        with runs.lock:
            self.assertEqual(set(adopted), set(runs.rows))
            self.assertNotIn(self.sid, runs._adopting_goals)
        if kernel == 'dsh':
            self.server.native_services._gateway_goal(self.sid, self.bridge, 'pause')
        else:
            for body in turns:
                self.assertFalse({'Write', 'Edit', 'Bash'} & {t['function']['name'] for t in body['tools']})
        self.release.set()
        with runs.lock:
            self.assertTrue(runs.lock.wait_for(lambda: all(r['active'] is None for r in runs.rows.values()), 15))
            self.assertEqual(len(runs.rows), 2)
        state = self.server.modes.change(dict(op='get', sessionId=self.sid))
        self.assertEqual(state['permissions']['currentValue'], 'danger-full-access')

    def test_dsh_goal_uses_the_same_narrow_actor_for_both_rounds(self):
        self.two_rounds('dsh')

    def test_zcode_goal_reuses_query_id_but_admits_a_new_turn(self):
        self.two_rounds('zcode')

    def observe_rejection(self):
        service = self.server.native_services
        method = 'remote_admit' if self.kernel == 'dsh' else 'zcode_request_context'
        dispatch, rejected = getattr(service, method), threading.Event()
        def observe(*args, **kwargs):
            try:
                return dispatch(*args, **kwargs)
            except ModelError as error:
                if error.code == 'stale_mode':
                    rejected.set()
                raise
        setattr(service, method, observe)
        self.addCleanup(setattr, service, method, dispatch)
        return rejected

    def send_from_old_process(self, kernel, change):
        self.kernel = kernel
        root = str(self.work)
        if kernel == 'dsh':
            self.call('nativeRemote', 'describe', dict(sessionId=self.sid, selection=self.selection), executor=kernel)
        else:
            self.call('agent', 'createSession', dict(sessionId=self.sid, workspacePath=root, model=self.selection),
                      executor=kernel)
        service = self.server.native_services
        actor, = service._actors(self.sid, kernel)
        native = service.sessions[self.sid]['nativeSessionId']
        # Keep the original producer to exercise a late Pocket command.
        rejected = self.observe_rejection()
        self.server.modes.change(dict(sessionId=self.sid, **change))
        if kernel == 'dsh':
            prompt = dict(sessionId=native, requestId='late', mode='queue', content=[dict(type='text', text='Fixture')])
            actor.request('natsum/remote/invoke', dict(namespace='session', method='prompt', args=dict(request=prompt)))
        else:
            model = dict(providerId='natsum', modelId='fixture-model', options=dict(reasoningLevel='none'))
            actor.request('v4/command', dict(sessionId=native, workspace=dict(workspaceKey=root, workspacePath=root),
                commandId='late', clientId='test', type='sendText', issuedAt=int(time.time()*1000),
                payload=dict(text='Fixture', requestedDelivery='startNow', modelSelection=model)))
        self.assertTrue(rejected.wait(15))
        self.assertFalse(self.model.calls)

    def test_dsh_old_plan_is_not_registered_as_an_ordinary_read_only_turn(self):
        self.server.modes.change(dict(op='plan', sessionId=self.sid, active=True, executor='dsh'))
        self.send_from_old_process('dsh', dict(op='plan', active=False, executor='dsh'))

    def test_dsh_pre_turn_preset_change_survives_old_gateway_start(self):
        self.send_from_old_process('dsh', dict(op='preset', value='ptc'))
        current = self.server.modes.change(dict(op='get', sessionId=self.sid))
        self.assertEqual(current['preset'], 'ptc')
        self.assertFalse(current['presetLocked'])

    def test_zcode_team_disabled_rejects_old_process(self):
        self.server.modes.change(dict(op='team', sessionId=self.sid, enabled=True))
        self.send_from_old_process('zcode', dict(op='team', enabled=False))

    def tighten_before_background_result(self, kernel):
        self.kernel = kernel
        self.permission('danger-full-access')
        launched = threading.Event()
        def peer(body):
            if not body.get('tools'):
                return
            if not launched.is_set():
                launched.set()
                args = dict(description='Read fixture', prompt='Return 37.')
                if kernel == 'zcode':
                    return 'Agent', dict(args, subagent_type='general-purpose'), None
                return 'subagent', args, None
            if 'call_fixture_1' not in str(body['messages']) and not self.entered.is_set():
                self.entered.set()
                self.release.wait(30)
        self.model.tool_selector = peer
        self.model.response_for = lambda body: '37'
        self.accept('main', 'startNow', text='Run a fixture child.')
        self.assertTrue(self.entered.wait(20))
        task, = self.wait('main')['tools']
        self.assertEqual(task['state'], 'running')
        rejected = self.observe_rejection()
        self.permission('read-only')
        self.release.set()
        self.assertTrue(rejected.wait(20))
        runs = self.server.runs
        with runs.lock:
            self.assertTrue(runs.lock.wait_for(lambda: all(r['active'] is None for r in runs.rows.values()), 15))
            self.assertEqual({r['sessionId'] for r in runs.rows.values()}, {self.sid, task['childSessionId']})
            self.assertEqual([r['turn']['state'] for r in runs.rows.values()], ['completedSuccess'] * 2)

    def test_dsh_stale_background_does_not_interrupt_the_admitted_child(self):
        self.tighten_before_background_result('dsh')

    def test_zcode_stale_background_does_not_interrupt_the_admitted_child(self):
        self.tighten_before_background_result('zcode')


if __name__ == '__main__':
    unittest.main()
