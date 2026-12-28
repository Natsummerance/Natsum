"""Plan state ownership across Gloom desktop, native routes and replayable clients."""
import json
import os
from pathlib import Path
import subprocess
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from modes import Modes
from native_projection import NativeProjection
from omlx import ModelError
from runs import Runs
from service import Workspace
import test_native_services as fixtures
import test_queue_native as queue

ROOT = fixtures.ROOT


class PlanLifecycle(unittest.TestCase):
    setUp = queue.NativeQueueTests.setUp
    runs = queue.NativeQueueTests.runs
    command = queue.NativeQueueTests.command
    enqueue = queue.NativeQueueTests.enqueue
    call = fixtures.NativeServicesTests.call

    def change(self, op='get', **params):
        return self.server.modes.change(dict(op=op, sessionId=self.sid, **params))

    def test_plan_is_distinct_from_permissions_in_cold_and_warm_snapshots(self):
        self.change('permission', value='read-only')
        projection = NativeProjection(self.server)
        self.server.history.call(dict(op='append', sessionId=self.sid, expectedTurnCount=0,
            turn=dict(id='seed', text='Read', answer='ok', reasoning='', executor='claude', started=1000,
                      ended=1200, state='completedSuccess', model='fixture-model', provider='oMLX')))
        for engine in ['pi', 'codex', 'opencode', 'claude', 'zcode', 'dsh', 'loop']:
            self.assertEqual(projection._mode(self.sid, {'executor':engine})[0], 'build', engine)
        self.change('plan', active=True)
        self.assertEqual(projection._mode(self.sid, {'executor':'pi'})[0], 'build')
        prior = dict(executor='claude', mode='guarded')
        self.assertEqual(projection.session_snapshot(self.sid,configuration=prior)['session']['mode'],'plan')
        self.assertEqual(projection.conversation_snapshot(self.sid,'ok')['config']['mode'],'plan')
        self.server.modes = Modes(lambda: self.server.history)
        self.assertEqual(projection.session_snapshot(self.sid,configuration=prior)['session']['mode'],'plan')
        self.assertNotIn(self.sid,self.server.modes.sessions)
        self.assertEqual(self.change('plan',active=False)['permissions']['currentValue'],'read-only')
        prior['mode']='plan'
        self.assertEqual(projection.session_snapshot(self.sid,configuration=prior)['session']['mode'],'build')
        self.server.modes = Modes(lambda: self.server.history)
        self.assertEqual(projection.session_snapshot(self.sid,configuration=prior)['session']['mode'],'build')

    def test_plan_compare_and_set_does_not_overwrite_another_window(self):
        initial = self.change()
        state = self.change('plan',active=True,expectedRevision=initial['revision'])
        self.assertEqual(self.runs('snapshot',watch=True)['modeRevision'], state['revision'])
        self.assertEqual(self.change('plan',active=True,expectedRevision=state['revision'])['revision'], state['revision'])
        with self.assertRaises(ModelError) as stale:
            self.change('plan',active=False,expectedRevision=initial['revision'])
        self.assertEqual(stale.exception.code,'stale_mode')
        self.assertTrue(self.change()['plan']['active'])
        self.assertNotIn('modeRevision',self.runs('snapshot'))

    def test_explicit_plan_configuration_preserves_permission(self):
        self.change('permission',value='workspace-write')
        self.call('session','createSession',dict(workspacePath=str(self.work),sessionId=self.sid,
                    mode='plan',model=self.selection),executor='claude')
        state=self.change()
        self.assertTrue(state['plan']['active'])
        self.assertEqual(state['permissions']['currentValue'],'workspace-write')
        actor=next(iter(self.server.native_actors.actors.values()))
        self.assertEqual(actor.resources.context['permission'],'read-only')
        self.assertTrue(actor.resources.context['planMode'])
        self.assertEqual(self.change('plan',active=False)['permissions']['currentValue'],'workspace-write')
        self.assertFalse(self.model.calls)

    def test_readonly_session_stays_readonly_after_exiting_native_plan(self):
        for kernel in ('pi','codex'):
            with self.subTest(kernel=kernel):
                self.sid='read-only-'+kernel
                self.change('permission',value='read-only')
                scope={'workspacePath':str(self.work),'sessionId':self.sid}
                self.call('session','createSession',{**scope,'model':self.selection},executor=kernel)
                for mode in ('plan','build' if kernel=='pi' else 'guarded'):
                    if kernel=='pi' and mode=='plan':
                        prior=self.change()
                        response=self.call('session','setMode',{**scope,'mode':mode},executor=kernel,status=409)
                        self.assertEqual(response['error']['code'],'unsupported_plan')
                        self.assertEqual(self.change(),prior)
                        continue
                    self.call('session','setMode',{**scope,'mode':mode},executor=kernel)
                    state=self.change()
                    self.assertEqual(state['plan']['active'],mode=='plan')
                    self.assertEqual(state['permissions']['currentValue'],'read-only')
                    actors=[actor for key,actor in self.server.native_actors.actors.items() if key[1]==self.sid]
                    context=actors[-1].resources.context
                    self.assertEqual(context['permission'],'read-only')
                    self.assertEqual(context['planMode'],mode=='plan' and kernel!='pi')
        self.assertFalse(self.model.calls)

    def test_unsupported_engine_cannot_dispatch_an_inherited_plan_as_chat(self):
        self.command('setAutoDrain',autoDrain=False)
        self.change('permission',value='workspace-write')
        state=self.change('plan',active=True)
        self.kernel='pi'
        self.enqueue('rejected',status=409,planEnabled=True,expectedModeRevision=state['revision']-1)
        self.enqueue('unsupported',status=409,planEnabled=True,expectedModeRevision=state['revision'])
        self.enqueue('inherited',status=409)
        self.assertFalse(self.server.runs.queue)
        # Emulate an old durable Pi entry: current admission will never issue it.
        self.kernel='zcode'
        self.enqueue('old')
        item,=self.server.runs.queue
        item={**item,'executor':'pi'}
        self.change('plan',active=False)
        def admitted(server,params,scoped,*,queue_config,**kwargs):
            task={'kind':'chat'}
            server.modes.apply(params,self.work,task=task,queue_config=queue_config)
            self.fail('An inherited plan cannot be dispatched as ordinary Pi chat')
        with patch('service.begin_chat',side_effect=admitted), self.assertRaises(ModelError) as exc:
            self.server.runs._dispatch(item)
        self.assertEqual(exc.exception.code,'queued_plan_unavailable')
        self.assertFalse(self.model.calls)

    def test_old_queued_plan_cannot_exit_a_new_plan_even_after_owner_recreation(self):
        self.command('setAutoDrain',autoDrain=False)
        self.change('permission',value='workspace-write')
        self.enqueue('before')
        self.change('plan',active=True)
        self.enqueue('spoof',status=400,planEnabled=True,planActivation='client-cannot-set')
        for i in ('live','expired'):
            self.assertNotIn('planActivation',self.enqueue(i,planEnabled=True)['items'][-1])
        self.assertTrue(self.server.runs.close())
        queue_owner=self.server.runs=Runs(self.server,self.server.history.filename)
        before,live,expired=queue_owner.queue
        current=SimpleNamespace(executor='zcode')
        def admitted(server,params,scoped,*,queue_config,**kwargs):
            task={'kind':'chat'}
            server.modes.apply(params, self.work, task=task, queue_config=queue_config)
            self.assertEqual((task['kind'],task['permission']),('plan','read-only'))
            current.plan_revision=task.get('planRevision')
            raise ModelError(409,'inspected','Test stopped before model request')
        def check(item):
            with patch('service.begin_chat',side_effect=admitted), self.assertRaises(ModelError) as exc:
                queue_owner._dispatch(item)
            self.assertEqual(exc.exception.code,'inspected')
            queue_owner._sync_plan({'active':current,'sessionId':self.sid,'done':False},
                dict(kind='tool',name='ExitPlanMode',state='succeeded'))
        self.server.modes=Modes(lambda:self.server.history)
        check(before)
        self.assertTrue(self.change()['plan']['active'])
        check(live)
        self.assertFalse(self.change()['plan']['active'])
        self.server.modes=Modes(lambda:self.server.history)
        self.change('plan',active=True)
        check(expired)
        self.assertTrue(self.change()['plan']['active'])
        check({k:v for k,v in expired.items() if k!='planActivation'})
        self.assertTrue(self.change()['plan']['active'])
        self.assertFalse(self.model.calls)
        self.change('plan',active=False)
        check(expired)
        self.assertFalse(self.change()['plan']['active'])

    def test_composer_ownership_and_typed_plan(self):
        self.server.frontend=Workspace(str(Path(os.environ.get('NATSUM_PROJECT_DIST', ROOT/'frontend/gloom-app/natsum-web-dist'))))
        self.addCleanup(self.server.frontend.close)
        original=self.bridge.models()
        self.bridge.models=lambda:[dict(m,efforts=['high'],defaultEffort='high') for m in original]
        now=int(time.time()*1000)-30000
        self.server.history.call(dict(op='append', sessionId=self.sid, expectedTurnCount=0,
            turn=dict(id='seed',text='Initial',answer='Plan test fixture',reasoning='',model='fixture-model',
                      provider='oMLX',effort='high',executor='zcode',requestedExecutor='zcode',
                      state='completedSuccess',started=now,ended=now+10)))
        self.model.response_for=lambda b: 'Ordinary response fixture' if 'do not invoke' in json.dumps(b) else 'Plan response fixture'
        proc=subprocess.run(['node',str(ROOT/'tests/plan-lifecycle-browser.cjs'),
            json.dumps(dict(origin=self.server.origin,sid=self.sid))],text=True,capture_output=True,timeout=95)
        self.assertEqual(proc.returncode,0,proc.stderr[-1900:])
        turns=self.server.history.call(dict(op='load',sessionId=self.sid))['turns']
        self.assertEqual([t['text'] for t in turns],['Initial','inspect-record','do not invoke /plan as a command'])
        # Native ZCode advertises both transition tools in normal manual
        # mode. The latest mode reminder and active tool scope distinguish
        # the modes, even when history still includes an earlier reminder.
        plan,manual=[b for _,b in self.model.calls if b.get('tools')]
        def names(body):
            return {t['function']['name'] for t in body['tools']}
        def reminder(body):
            return str(next(m['content'] for m in reversed(body['messages']) if m['role']=='system'))
        self.assertIn('Plan mode is active',reminder(plan))
        self.assertIn('ExitPlanMode',names(plan))
        self.assertFalse(names(plan)&{'Write','Edit','Bash'})
        self.assertIn('You have exited plan mode',reminder(manual))
        self.assertTrue({'Read','Write','Bash','EnterPlanMode'}<=names(manual))
        self.assertFalse(self.change()['plan']['active'])
        self.assertEqual(self.change()['permissions']['currentValue'],'read-only')
