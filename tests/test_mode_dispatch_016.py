"""Mode ownership from Gloom commands to native execution, including automatic hand-off."""
import http.client
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import unquote
from uuid import uuid4

import executors
from modes import Modes
from native_actors import identity
from native_projection import NativeProjection
from native_services import NativeServices
from omlx import ModelError
from routing import KERNELS
import test_queue_native as fixture
import test_session_mode_policy as cases


class ModeRouting(unittest.TestCase):
    def test_only_real_permission_bindings_are_available(self):
        rows = [dict(id=k, ready=True, capabilities=executors.capabilities(k)) for k in KERNELS]
        keys = {'workspace-write', 'danger-full-access', 'read-only'}
        for row in rows:
            caps = row['capabilities']
            for preset in ('standard','minimal','ptc','cordis') if row['id']=='dsh' else ('standard',):
                effective = executors.preset_capabilities(caps, preset)
                expected = keys if row['id']=='pi' or preset=='minimal' else keys | {'plan'}
                self.assertEqual(set(effective['permissionModes']), expected, (row['id'], preset))
        # A capability bit alone is not a permission implementation.
        for executor in ('auto','model','pi','natsum'):
            prior = next(row for row in rows if row['id']=='pi')
            prior['capabilities']['permissionModes'].pop('workspace-write', None)
            task=dict(kind='chat', permission='workspace-write')
            prefs=dict(routeRules=[dict(provider='fixture',model='m',task='chat',executor='pi')])
            model=dict(provider='fixture',id='m',efforts=[])
            with patch('executors.catalog',return_value=rows),patch('executors.model_choice',return_value='codex') as selector:
                run=lambda:executors.route_task(dict(executor=executor),model,task,prefs,[],object())
                if executor in ('auto','model'):
                    self.assertNotEqual(run(),'pi')
                    if executor=='model':self.assertNotIn('pi',[x['id'] for x in selector.call_args.args[4]])
                else:
                    with self.assertRaises(ModelError):run()
        caps=next(row for row in rows if row['id']=='zcode')['capabilities']
        caps['permissionModes'].pop('plan')
        with patch('executors.catalog',return_value=rows):
            with self.assertRaises(ModelError):
                executors.route_for({'executor':'zcode'},model,'plan',{})

    def test_workflow_policy_changes_actor_not_ledger(self):
        for kernel in KERNELS:
            active=SimpleNamespace(executor=kernel,runtime_context={'sessionId':'s','workspace':'/tmp','permission':'read-only'})
            before=identity(None,active,{})
            active.runtime_context['parentWorkflowSession']='parent'
            after=identity(None,active,{})
            self.assertEqual(before[:3],after[:3])
            self.assertNotEqual(before[3],after[3],kernel)


class ModeDispatch(unittest.TestCase):
    setUp=fixture.NativeQueueTests.setUp
    runs=fixture.NativeQueueTests.runs
    post=cases.SessionModePolicy.post
    mode=cases.SessionModePolicy.mode
    call=cases.SessionModePolicy.call

    def test_grant_is_local_and_revision_survives_restart_without_goal(self):
        prefs=self.server.preferences.call({},self.server.history)
        saved=self.mode('permission',value='danger-full-access',expectedRevision=0)
        self.assertEqual(self.server.preferences.call({},self.server.history),prefs)
        self.assertEqual(self.post('modes',dict(op='get',sessionId='other'))['permissions']['currentValue'],'workspace-write')
        plan=self.mode('plan',active=True,executor='auto',expectedRevision=saved['revision'])
        self.assertEqual(plan['permissions']['effectiveValue'],'read-only')
        self.assertEqual(plan['permissions']['currentValue'],'danger-full-access')
        self.mode('permission',value='workspace-write',status=409)
        resumed=self.mode('plan',active=False,expectedRevision=plan['revision'])
        self.assertEqual(resumed['permissions']['effectiveValue'],'danger-full-access')
        self.server.modes=Modes(lambda:self.server.history)
        self.assertEqual(self.runs('snapshot',watch=True)['modeRevision'],resumed['revision'])
        self.assertEqual(self.mode(),resumed)
        self.mode('permission',value='read-only',expectedRevision=0,status=409)

    def test_auto_permission_is_bound_on_admission_not_probing_and_cold_restore(self):
        server=self.server
        modes=Modes(lambda:server.history)
        get=dict(op='get',sessionId=self.sid)
        def admit(prefs,sid,rev=0):
            modes.apply(dict(sessionId=sid,executor='auto',modeRevision=rev,
                messages=[dict(role='user',content='session permission check')]),server.workspace,prefs,task=dict(kind='chat'))
        modes.change(get)
        self.assertIsNone(server.history.mode_state(self.sid)['permission'])
        with self.assertRaises(ModelError):
            admit({},self.sid,False)
        admit({},self.sid)
        self.assertEqual(server.history.mode_state(self.sid)['permission'],'workspace-write')
        grant=dict(defaultPermission='danger-full-access')
        modes=Modes(lambda:server.history)
        self.assertEqual(modes.change(get,grant)['permissions']['effectiveValue'],'workspace-write')
        admit(grant,'full-admission')
        modes=Modes(lambda:server.history)
        self.assertEqual(modes.change(dict(get,sessionId='full-admission'))['permissions']['effectiveValue'],
                         'danger-full-access')

    def test_shutdown_of_plan_or_permission_plugin_is_durable_and_invalidates_stale_receipts(self):
        modes=Modes(lambda:self.server.history)
        def mode(prefs=None,op='get',**params):
            return modes.change(dict(sessionId=self.sid,op=op,**params),prefs)
        mode(op='permission',value='danger-full-access')
        before=mode(op='plan',active=True,executor='auto')
        narrowed=mode({'plugin.ui-plan':False})
        self.assertEqual(narrowed['revision'],before['revision']+1)
        self.assertFalse(narrowed['plan']['active'])
        self.assertEqual(narrowed['permissions']['effectiveValue'],'read-only')
        self.assertEqual(narrowed['permissions']['currentValue'],'read-only')
        modes=Modes(lambda:self.server.history)
        self.assertEqual(mode(),narrowed)
        with self.assertRaises(ModelError):
            mode(op='permission',value='workspace-write',expectedRevision=before['revision'])
        with self.assertRaises(ModelError):
            mode({'plugin.ui-plan':False},op='plan',active=True)
        mode(op='permission',value='danger-full-access')
        before=mode(op='plan',active=True,executor='auto')
        after=mode({'plugin.ui-permission-presets':False})
        self.assertEqual(after['revision'],before['revision']+1)
        self.assertTrue(after['plan']['active'])
        self.assertEqual(after['permissions']['currentValue'],'read-only')
        self.assertEqual(mode(op='plan',active=False)['permissions']['effectiveValue'],'read-only')

    def test_only_the_original_native_plan_can_exit_after_unrelated_mode_edits(self):
        self.runs('snapshot')
        state=self.mode('permission',value='danger-full-access')
        owner=self.server.runs
        active=SimpleNamespace(executor='claude',mode_revision=state['revision'],
            runtime_context=dict(sessionId=self.sid,permission='danger-full-access',planMode=False,approvalPrompts=False))
        def status(mode):
            return owner._sync_plan(dict(sessionId=self.sid,active=active,turn={}),dict(kind='native',
                event=dict(type='system',subtype='status',permissionMode=mode)))
        self.mode('team',enabled=True)
        self.assertEqual(status('plan')['permission'],'read-only')
        self.assertTrue(self.mode()['plan']['active'])
        changed=self.mode('team',enabled=False)
        receipt=status('bypassPermissions')
        self.assertEqual((receipt['permission'],receipt['planActive'],receipt['modeRevision']),
            ('danger-full-access',False,changed['revision']+1))
        self.assertFalse(self.mode()['plan']['active'])
        self.assertFalse(self.mode()['teamEnabled'])
        self.assertEqual(status('plan')['permission'],'read-only')
        self.mode('plan',active=False)
        new=self.mode('plan',active=True,executor='auto')
        self.assertFalse(status('bypassPermissions')['planActive'])
        self.assertEqual(self.mode(),new)

    def test_one_shot_plan_reports_its_own_exit_without_overwriting_active_plan(self):
        self.runs('snapshot')
        state=self.mode('plan',active=True,executor='auto')
        active=SimpleNamespace(executor='claude',mode_revision=state['revision'],plan_revision=None,
            runtime_context=dict(sessionId=self.sid,permission='read-only',planMode=True,approvalPrompts=False))
        row=dict(sessionId=self.sid,active=active,turn={})
        event=dict(kind='native',event=dict(type='system',subtype='status',permissionMode='default'))
        receipt=self.server.runs._sync_plan(row,event)
        self.assertEqual((receipt['planActive'],receipt['permission']),(False,'read-only'))
        self.assertIsNone(self.server.runs._sync_plan(row,event))
        self.assertEqual(self.mode(),state)

    def test_reconnect_can_narrow_one_turn_but_not_promote_or_clear_plan(self):
        service=NativeServices(self.server)
        self.addCleanup(service.close)
        def prepare(kernel,**params):
            rid,active,_,_=service._prepare(dict(selection=self.selection,**params),self.sid,self.bridge,kernel)
            try:return active.runtime_context['permission'],active.runtime_context['planMode']
            finally:self.bridge.finish(rid,active)
        state=self.mode('permission',value='read-only')
        for kernel in KERNELS:
            self.assertEqual(prepare(kernel,mode='yolo'),('read-only',False),kernel)
        self.assertEqual(self.mode(),state)
        plan=self.mode('plan',active=True,executor='auto')
        with self.assertRaises(ModelError) as failure:
            prepare('dsh',mode='guarded',modeRevision=state['revision'])
        self.assertEqual(failure.exception.code,'stale_mode')
        for kernel in KERNELS:
            if kernel=='pi':continue
            self.assertEqual(prepare(kernel,mode='guarded',planEnabled=False),('read-only',True),kernel)
        self.assertEqual(self.mode(),plan)
        self.mode('plan',active=False)
        full=self.mode('permission',value='danger-full-access')
        self.assertEqual(prepare('zcode',mode='build'),('read-only',False))
        self.assertEqual(prepare('dsh',mode='guarded'),('workspace-write',False))
        self.assertEqual(self.mode(),full)

    def test_native_exit_restores_each_grant_and_never_promotes(self):
        service=NativeServices(self.server)
        self.addCleanup(service.close)
        for kernel in KERNELS:
            if kernel=='pi':continue
            exit_mode='build' if kernel=='opencode' else 'guarded'
            for grant in ('read-only','workspace-write','danger-full-access'):
                with self.subTest(kernel=kernel,grant=grant):
                    self.mode('permission',value=grant)
                    service._apply_mode(self.sid,{'mode':'plan'},{},kernel)
                    self.assertEqual(self.mode()['permissions']['effectiveValue'],'read-only')
                    service._apply_mode(self.sid,{'mode':exit_mode},{},kernel)
                    state=self.mode()
                    self.assertFalse(state['plan']['active'])
                    self.assertEqual(state['permissions']['currentValue'],grant)
        self.mode('permission',value='read-only')
        for kernel in KERNELS:
            with self.subTest(kernel=kernel),self.assertRaises(ModelError):
                service._apply_mode(self.sid,{'mode':'yolo'},{},kernel)
            self.assertEqual(self.mode()['permissions']['currentValue'],'read-only')

    def test_auto_plan_wins_over_a_previous_pi_descriptor_even_cold(self):
        service=NativeServices(self.server)
        self.addCleanup(service.close)
        service.sessions[self.sid]=dict(executor='pi',mode='guarded',createdAt=1000,nativeSessionId='prior-pi')
        self.server.native_services=service
        self.mode('permission',value='workspace-write')
        self.mode('plan',active=True,executor='auto')
        for attempt in range(2):
            projection=NativeProjection(self.server)
            self.assertEqual(projection.session_snapshot(self.sid)['session']['mode'],'plan')
            self.assertEqual(projection.conversation_snapshot(self.sid,'test')['config']['mode'],'plan')
            self.server.modes=Modes(lambda:self.server.history)
        state=self.mode('plan',active=False)
        self.assertEqual(state['permissions']['currentValue'],'workspace-write')

    def test_header_run_reconnect_and_history_are_the_same_turn(self):
        state=self.mode('permission',value='workspace-write',executor='auto')
        for scope,engine in [('plan','zcode'),('chat','pi')]:
            before=self.server.preferences.call({},self.server.history)
            self.server.preferences.call(dict(patch=dict(routeRules=[
                dict(provider='oMLX',model='fixture-model',task=scope,executor=engine)]),
                expectedRevision=before['revision']),self.server.history)
            plan=scope=='plan'
            state=self.mode('plan',active=plan,executor='auto',expectedRevision=state['revision'])
            rid=uuid4().hex
            req=dict(requestId=rid,sessionId=self.sid,modeRevision=state['revision'],
                     provider='oMLX',model='fixture-model',executor='auto',messages=[dict(role='user',content='Describe this fixture')])
            conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=55)
            try:
                conn.request('POST','/v1/natsum/chat',json.dumps(req),{'Origin':self.server.origin,
                    'Content-Type':'application/json','X-Natsum-Intent':'1'})
                reply=conn.getresponse()
                self.assertEqual(reply.status,200)
                reply.read()
                expected='read-only' if plan else 'workspace-write'
                self.assertEqual(reply.getheader('X-Natsum-Executor'),engine)
                self.assertEqual(reply.getheader('X-Natsum-Permission'),expected)
                self.assertEqual(reply.getheader('X-Natsum-Plan-Active'),str(plan).lower())
                self.assertEqual(reply.getheader('X-Natsum-Mode-Revision'),str(state['revision']))
                native=unquote(reply.getheader('X-Natsum-Native-Mode'))
                self.assertTrue(native)
            finally:conn.close()
            row=next(t for t in self.runs('snapshot',watch=True)['runs'] if t['id']==rid)
            turn=self.server.history.call(dict(op='load',sessionId=self.sid))['turns'][-1]
            for t in (row,turn):
                self.assertEqual(t['state'],'completedSuccess')
                self.assertEqual(t['requestedExecutor'],'auto')
                self.assertEqual(t['executor'],engine)
                self.assertEqual((t['permission'],t['planActive'],t['modeRevision'],t['nativeMode']),
                                 (expected,plan,state['revision'],native))
            self.assertEqual(self.mode()['permissions']['currentValue'],'workspace-write')

    command=fixture.NativeQueueTests.command
    enqueue=fixture.NativeQueueTests.enqueue
    settled=fixture.NativeQueueTests.settled

    def test_auto_queue_keeps_lower_of_admission_and_dispatch_grants(self):
        from runs import Runs
        self.kernel='auto'
        self.command('setAutoDrain',autoDrain=False)
        state=self.mode('permission',value='read-only')
        self.enqueue('forged',permissionCeiling='danger-full-access',status=400)
        self.enqueue('read-first',expectedModeRevision=state['revision'])
        raised=self.mode('permission',value='danger-full-access')
        self.enqueue('late',expectedModeRevision=state['revision'],status=409)
        self.enqueue('full-second',expectedModeRevision=raised['revision'])
        self.assertTrue(self.server.runs.close())
        self.server.runs=Runs(self.server,self.server.history.filename)
        first,second=self.server.runs.queue
        self.assertEqual(first['permissionCeiling'],'read-only')
        self.assertEqual(second['permissionCeiling'],'danger-full-access')
        self.mode('permission',value='workspace-write')
        self.command('setAutoDrain',autoDrain=True)
        import time
        finish=time.monotonic()+55
        while time.monotonic()<finish:
            rows=self.runs('snapshot')['runs']
            if len(rows)==2 and all(t.get('state')=='completedSuccess' for t in rows):break
            time.sleep(.08)
        self.assertEqual({row['text']:row.get('permission') for row in rows},
                         {'read-first':'read-only','full-second':'workspace-write'})

    def test_native_enter_exit_frames_project_once_and_replay_without_new_commands(self):
        from omlx import ActiveRequest
        from runs import Runs
        self.runs('snapshot',watch=True)
        owner=self.server.runs
        state=self.mode('permission',value='workspace-write')
        rid=uuid4().hex
        status=dict(kind='native',executor='claude',event=dict(type='system',subtype='status',permissionMode='plan'))
        active=ActiveRequest()
        active.executor='claude'
        active.mode_revision=state['revision']
        active.runtime_context=dict(sessionId=self.sid,permission='workspace-write',planMode=False,approvalPrompts=False)
        frames=iter([{**status,'event':{**status['event'],'agent_id':'child'}},
            {**status,'origin':'replay'}, status, dict(kind='tool',name='EnterPlanMode',id='enter',state='succeeded'),
            {**status,'event':{**status['event'],'permissionMode':'acceptEdits'}},
            dict(kind='tool',name='ExitPlanMode',id='exit',state='succeeded'),
            dict(kind='text',text='complete'),dict(kind='done')])
        owner.start(rid,self.sid,active,dict(model='fixture-model',messages=[{'role':'user','content':'review'}]),frames,'oMLX','chat')
        committed=list(owner.events(rid))
        events=[(e['planActive'],e['permission'],e['modeRevision']) for e in committed if e.get('kind')=='mode']
        self.assertEqual(events,[(True,'read-only',state['revision']+1),(False,'workspace-write',state['revision']+2)])
        self.assertEqual(self.mode()['revision'],state['revision']+2)
        self.assertTrue(owner.close())
        other=self.server.runs=Runs(self.server,self.server.history.filename)
        # 心跳用于保活，不进入事件账本。对照同一序列的实际模式回执。
        self.assertEqual([e for e in other.events(rid) if e['kind']=='mode'],
                         [e for e in committed if e['kind']=='mode'])
        turn=other.snapshot(self.sid)['runs'][0]
        self.assertEqual(turn['modeRevision'],state['revision']+2)
        self.assertFalse(turn['planActive'])
        self.assertEqual(self.mode()['revision'],state['revision']+2)

    def test_stale_plan_frames_cannot_overwrite_a_new_activation(self):
        from runs import Runs
        self.runs('snapshot')
        owner=self.server.runs
        mode=self.mode('plan',active=True,executor='auto')
        active=SimpleNamespace(executor='loop',mode_revision=mode['revision'],plan_revision=mode['revision'])
        row=dict(active=active,sessionId=self.sid)
        params=dict(origin='replay',update=dict(type='tool_call_update',name='exit_plan',status='completed'))
        frame=dict(kind='native',method='session/update',params=params)
        owner._sync_plan(row,frame)
        self.assertEqual(self.mode(),mode)
        self.mode('plan',active=False)
        newer=self.mode('plan',active=True,executor='model')
        owner._sync_plan(row,{**frame,'params':{**params,'origin':'live'}})
        self.assertEqual(self.mode(),newer)
