"""A typed goal is routed once at drain. Only Pi/Loop create a host objective.
Native turns keep the requested picker, the dispatching client's permissions
and the account/worktree of the admitted session even after a queued handoff.
"""
import json
import threading
import time
import unittest

import test_queue_v4_delivery as fixtures


class AutoGoal(unittest.TestCase):
    setUp = fixtures.Delivery.setUp
    call = fixtures.Delivery.call
    accept = fixtures.Delivery.accept
    send = fixtures.Delivery.send
    rpc = fixtures.Delivery.rpc
    runs = fixtures.Delivery.runs
    wait = fixtures.Delivery.wait
    start = fixtures.Delivery.start

    def test_goal_uses_eligible_kernel_despite_saved_dsh_preset(self):
        from executors import route_task
        model = self.bridge.models()[0]
        preferences = {'routeRules': [
            dict(provider='oMLX', model='fixture-model', task='goal', executor='dsh'),
            dict(provider='oMLX', model='fixture-model', task='chat', executor='pi'),
        ]}
        for preset in ('standard', 'ptc', 'minimal', 'cordis'):
            sid = 'goal-' + preset
            modes = self.server.modes
            modes.change(dict(op='preset', sessionId=sid, value=preset))
            modes.lock_preset(sid, preset)
            state = modes.change(dict(op='create', sessionId=sid, objective='fixture objective'))
            for selected in ('auto', 'model'):
                with self.subTest(preset=preset, selected=selected):
                    task = {'kind': 'chat'}
                    request = modes.apply(dict(sessionId=sid, executor=selected, modeRevision=state['revision'],
                        messages=[{'role': 'user', 'content': 'continue'}]), self.server.workspace,
                        preferences, task=task)
                    self.assertEqual(task['kind'], 'goal')
                    self.assertIn('goals', task['requirements'])
                    self.assertIn('fixture objective', request['messages'][0]['content'])
                    if selected == 'auto':
                        kernel = route_task(request, model, task, preferences, request['messages'], self.bridge)
                        self.assertEqual(kernel == 'dsh', preset in ('standard', 'cordis'))
                        self.assertEqual(task['preset'], preset if kernel == 'dsh' else 'standard')
                    self.assertEqual(modes.change(dict(op='get', sessionId=sid))['preset'], preset)
        self.assertFalse(self.model.calls)

    def verify_owner(self,kernel,*,queued=False,requested='auto',preset='standard',mobile=False,guarded=False,with_rule=True):
        rules = [dict(provider='oMLX', model='fixture-model', task=task, executor=executor)
                 for task, executor in (('goal', kernel), ('chat', 'pi'))]
        if with_rule:
            self.server.preferences.call({'patch': {'routeRules': rules}, 'expectedRevision': 0}, self.server.history)
        self.server.modes.change(dict(op='preset',sessionId=self.sid,value=preset))
        self.server.modes.change(dict(op='permission',sessionId=self.sid,value='danger-full-access' if guarded else 'read-only'))
        if queued:self.start()
        objective='/compact is the literal subject.' if kernel=='pi' else 'Give the fixture response.'
        entered=threading.Event()
        release=threading.Event()
        self.addCleanup(release.set)
        routing=[]
        def wait_for_model(body):
            messages=body.get('messages',[])
            if messages and 'Select one available execution kernel' in str(messages[0]):
                routing.append(json.loads(messages[-1]['content']))
                return json.dumps({'kernel':kernel})
            entered.set()
            release.wait(30)
        self.model.tool_selector=None
        self.model.response_for=wait_for_model
        self.kernel=requested
        body=dict(kind='sendGoalCommand',text=objective,mobile=mobile)
        if guarded:body['mode']='guarded'
        self.accept('auto-goal','queue' if queued else 'startNow',**body)
        if queued:
            item,=self.runs('snapshot')['queue']['items']
            self.assertEqual(item['kind'],'sendGoalCommand')
            self.assertFalse(entered.is_set())
            self.release.set()
            self.kernel='pi'
            self.wait('main')
            self.kernel=requested
        runs=self.server.runs
        self.assertTrue(entered.wait(20),runs.queue_state(self.sid))
        with runs.lock:
            live,=[r for r in runs.rows.values() if r['sessionId']==self.sid and not r['done']]
            turn=live['turn']
            self.assertEqual(turn.get('sourceCommandId',turn['id']),'auto-goal')
            self.assertEqual(turn['executor'],kernel)
            self.assertEqual(turn.get('requestedExecutor'),requested)
            self.assertEqual((turn.get('inputKind'),turn['text']),('sendGoalCommand',objective))
            self.assertEqual(live['active'].runtime_context['permission'],'workspace-write' if guarded else 'read-only')
            self.assertIs(live['active'].remote_client,mobile)
        self.assertEqual(self.send('auto-goal',**body)['status'],'duplicate')
        state=self.server.modes.change(dict(op='get',sessionId=self.sid))
        self.assertEqual(state['preset'],preset)
        if kernel in ('pi','loop'):
            self.assertEqual(state['goal']['objective'],objective)
        else:
            self.assertIsNone(state['goal'])
            deadline=time.monotonic()+9
            while self.runs('activity').get('goalOwner')!=kernel and time.monotonic()<deadline:time.sleep(.1)
            self.assertEqual(self.runs('activity')['goalOwner'],kernel)
        if requested=='model':
            choice,=routing
            self.assertEqual(choice['task'],'goal')
            self.assertEqual(choice['request'],objective)
            if preset=='minimal':self.assertNotIn('dsh',choice['kernels'])
        if kernel=='dsh':
            self.server.native_services._gateway_goal(self.sid,self.bridge,'pause')
        else:runs.cancel(turn['id'])
        release.set()
        with runs.lock:self.assertTrue(runs.lock.wait_for(lambda:live['active'] is None,timeout=16))
        stored=self.server.history.call(dict(op='load',sessionId=self.sid))['turns'][-1]
        self.assertEqual((stored['executor'],stored['requestedExecutor']),(kernel,requested))
        self.assertEqual(stored['inputKind'],'sendGoalCommand')
        rows=self.server.native_services.projection._conversation_rows(self.sid,[stored])
        bubble,=[row for row in rows if row['kind']=='userInput']
        self.assertEqual(bubble.get('inputOrigin'),'mobile' if mobile else 'desktop')
        self.assertEqual((bubble.get('inputKind'),bubble['text'],bubble['sourceCommandId']),
                         ('sendGoalCommand',objective,'auto-goal'))
        self.assertFalse(self.runs('snapshot')['queue']['items'])

    def test_default_goal_prefers_native_zcode_without_a_rule(self):
        self.verify_owner('zcode',with_rule=False)

    def test_route_rechecks_session_and_catalog_constraints(self):
        from omlx import ModelError
        from queue_commands import _goal_route
        self.runs('snapshot',watch=True)
        service=self.server.native_services
        preferences={'routeRules':[dict(provider='oMLX',model='fixture-model',task='goal',executor='dsh')]}
        item={'executor':'auto','sessionId':self.sid,'modelSelection':self.selection,'model':'fixture-model','provider':'oMLX'}
        def select(preset='standard',**options):
            return _goal_route(service,{**item,**options},self.bridge,'Fix code in test.py',preferences,{'preset':preset})
        self.assertEqual(select(),'dsh')
        self.assertNotEqual(select('minimal'),'dsh')
        with self.assertRaises(ModelError) as exc:select('ptc',executor='dsh')
        self.assertEqual(exc.exception.code,'unsupported_capability')
        for key in ('nativeImported','nativeWorktree'):
            service.sessions[self.sid]={'executor':'zcode',key:True,'workspacePath':str(self.work)}
            self.assertEqual(select(),'zcode')
            with self.assertRaises(ModelError) as exc:select(executor='pi')
            self.assertEqual(exc.exception.code,'session_mismatch')
        with self.assertRaises(ModelError) as exc:select(provider='DeekSuck')
        self.assertEqual(exc.exception.code,'goal_model_mismatch')
        service.sessions[self.sid]={'workspacePath':str(self.work.parent)}
        with self.assertRaises(ModelError) as exc:select()
        self.assertEqual(exc.exception.code,'workspace_mismatch')
        self.assertFalse(self.model.calls)

    def test_account_and_pending_plan_checked_before_any_routing(self):
        self.kernel='model'
        rejected=self.send('goal-needs-login',kind='sendGoalCommand',text='No active account',
                           modelSelection={'providerId':'DeekSuck','modelId':'fixture-model'},status=401)
        self.assertEqual(rejected['error']['code'],'login_required')
        root=str(self.work)
        envelope=dict(workspace={'workspacePath':root,'workspaceKey':root},sessionId=self.sid,type='sendGoalCommand',
                      commandId='scope',clientId='client',issuedAt=int(time.time()*1000),
                      payload={'text':'Other session','modelSelection':self.selection})
        rejected=self.rpc('agent','sendConversationCommandV4',dict(workspacePath=root,sessionId='other',envelope=envelope),status=409)
        self.assertEqual(rejected['error']['code'],'session_mismatch')
        envelope['workspace']['workspacePath']=str(self.work.parent)
        rejected=self.rpc('agent','sendConversationCommandV4',dict(workspacePath=root,sessionId=self.sid,envelope=envelope),status=403)
        self.assertEqual(rejected['error']['code'],'workspace_mismatch')
        self.server.modes.change(dict(op='plan',sessionId=self.sid,active=True))
        rejected=self.send('goal-in-plan',kind='sendGoalCommand',text='Must not dispatch',status=409)
        self.assertEqual(rejected['error']['code'],'guard.planGoalMutuallyExclusive')
        self.assertFalse(self.model.calls)

    def test_dsh_native_continuation_preserves_automatic_picker(self):
        self.kernel='auto'
        rule=dict(provider='oMLX',model='fixture-model',task='goal',executor='dsh')
        self.server.preferences.call({'patch':{'routeRules':[rule]},'expectedRevision':0},self.server.history)
        gate=threading.Event()
        calls=[]
        def two_rounds(body):
            calls.append(1)
            if len(calls)>=2:
                gate.set()
                self.release.wait(30)
        self.model.response_for=two_rounds
        self.accept('goal-driver','startNow',kind='sendGoalCommand',text='Run this neutral fixture.')
        self.assertTrue(gate.wait(20))
        self.server.native_services._gateway_goal(self.sid,self.bridge,'pause')
        self.release.set()
        runs=self.server.runs
        with runs.lock:
            self.assertTrue(runs.lock.wait_for(lambda:all(r['active'] is None for r in runs.rows.values()),timeout=15))
        turns=self.server.history.call(dict(op='load',sessionId=self.sid))['turns']
        self.assertEqual(len(turns),2)
        self.assertEqual([t.get('requestedExecutor') for t in turns],['auto','auto'])
        self.assertEqual(turns[0]['inputKind'],'sendGoalCommand')
        self.assertNotIn('sourceCommandId',turns[1])

    def test_queued_auto_goal_routes_independently_of_running_pi(self):
        self.verify_owner('zcode',queued=True,preset='minimal',mobile=True)

    def test_fresh_zcode_with_narrower_queued_permission(self):
        self.verify_owner('zcode',guarded=True)

    def test_fresh_dsh(self):
        self.verify_owner('dsh')

    def test_fresh_codex(self):
        self.verify_owner('codex')

    def test_fresh_claude(self):
        self.verify_owner('claude')

    def test_model_opencode(self):
        self.verify_owner('opencode',requested='model',preset='minimal')

    def test_model_loop(self):
        self.verify_owner('loop',requested='model')

    def test_fresh_pi(self):
        self.verify_owner('pi')


if __name__ == '__main__':
    unittest.main()
