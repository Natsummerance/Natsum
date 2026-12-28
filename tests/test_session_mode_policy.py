"""Cross-window and background permissions use the same host as the composer."""
import http.client
import json
import time
import unittest
from unittest.mock import patch

import test_native_services as fixture
import test_queue_native as queue
from modes import Modes, MODE_PERMISSIONS, limit_permission
from omlx import ModelError
from queue_commands import scheduled_config


class SessionModePolicy(unittest.TestCase):
    setUp = queue.NativeQueueTests.setUp
    call = fixture.NativeServicesTests.call

    def post(self,path,body,status=200):
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=45)
        try:
            conn.request('POST','/v1/natsum/'+path,json.dumps(body),{
                'Origin':self.server.origin,'Content-Type':'application/json','X-Natsum-Intent':'1'})
            result=conn.getresponse()
            data=json.loads(result.read())
            self.assertEqual(result.status,status,data)
            return data.get('value',data)
        finally:
            conn.close()

    def mode(self,op='get',status=200,**p):
        return self.post('modes',dict(op=op,sessionId=self.sid,**p),status)

    def test_exit_for_incompatible_engine_is_atomic_session_only_and_survives_restart(self):
        state=self.mode('permission',value='danger-full-access')
        self.mode('plan',active=True,executor='pi',status=409)
        self.assertEqual(state['revision'],self.mode()['revision'])
        self.mode('create',objective='Keep this objective')
        active=self.mode('plan',active=True,executor='auto')
        self.mode('exitPlanReadOnly',expectedRevision=state['revision'],status=409)
        self.assertTrue(self.mode()['plan']['active'])
        with patch.object(self.server.history,'exit_plan_read_only',side_effect=ModelError(409,'conflict','conflict')):
            self.mode('exitPlanReadOnly',expectedRevision=active['revision'],status=409)
        self.assertEqual(self.mode(),active)
        before=self.server.preferences.call({},self.server.history)
        final=self.mode('exitPlanReadOnly',expectedRevision=active['revision'])
        self.assertEqual(final['revision'],active['revision']+1)
        self.assertFalse(final['plan']['active'])
        self.assertEqual(final['permissions']['currentValue'],'read-only')
        self.server.modes=Modes(lambda:self.server.history)
        persisted=self.mode()
        self.assertEqual(persisted['permissions']['currentValue'],'read-only')
        self.assertFalse(persisted['plan']['active'])
        self.assertEqual(persisted['goal'],active['goal'])
        self.assertEqual(before,self.server.preferences.call({},self.server.history))
        self.mode('exitPlanReadOnly',expectedRevision=final['revision'],status=409)
        self.assertFalse(self.model.calls)

    def test_peer_cannot_overwrite_newer_permissions_or_widen_an_active_plan(self):
        before=self.mode()
        saved=self.mode('permission',value='workspace-write',expectedRevision=before['revision'])
        for invalid in (True,-1,'0'):
            self.mode('permission',value='danger-full-access',expectedRevision=invalid,status=400)
        conflict=self.mode('permission',value='danger-full-access',expectedRevision=before['revision'],status=409)
        self.assertEqual(conflict['error']['code'],'stale_mode')
        self.assertEqual(self.mode()['revision'],saved['revision'])
        plan=self.mode('plan',active=True,executor='auto',expectedRevision=saved['revision'])
        self.mode('permission',value='danger-full-access',expectedRevision=plan['revision'],status=409)
        final=self.mode('plan',active=False,expectedRevision=plan['revision'])
        self.assertEqual(final['permissions']['currentValue'],'workspace-write')
        self.assertFalse(self.model.calls)

    def test_selected_preset_bounds_native_plan(self):
        self.mode('preset',value='minimal')
        self.assertEqual(self.mode('plan',active=True,executor='dsh',status=409)['error']['code'],'unsupported_plan')
        self.assertFalse(self.mode()['plan']['active'])
        self.assertTrue(self.mode('plan',active=True,executor='model')['plan']['active'])
        self.assertFalse(self.model.calls)

    def test_auto_claude_loads_only_enabled_user_hooks(self):
        from local_features import workspace_features, kernel_hooks
        service=workspace_features(self.server)
        # Save through Gloom's settings API into this fixture's private profile.
        events=[dict(id=name,event=name,type="command",command="printf seen > hook-proof",enabled=True)
                for name in ('UserPromptSubmit','SessionStart')]
        service.call(dict(service='hooks',method='saveHooks',args=[
            dict(workspacePath=str(self.work),scope="user",hooks=events)]))
        self.assertEqual(kernel_hooks(self.server,'pi',{}),{})
        self.assertEqual(kernel_hooks(self.server,'claude',{'gloom.hooksEnabled':False}),{})
        self.assertEqual(set(kernel_hooks(self.server,'claude',{},continued=True)),{'UserPromptSubmit'})
        self.server.preferences.call(dict(patch=dict(routeRules=[
            dict(provider='oMLX',model='fixture-model',task='chat',executor='claude')]),
            expectedRevision=0),self.server.history)
        self.mode('permission',value='workspace-write')
        self.kernel='auto'
        queue.NativeQueueTests.enqueue(self,'use-auto')
        row,=queue.NativeQueueTests.settled(self)
        self.assertEqual(row['executor'],'claude')
        self.assertEqual((self.work/'hook-proof').read_text(),'seen')

    runs = queue.NativeQueueTests.runs

    def test_model_selector_reserves_visible_output_and_limits_choices_only_for_omlx(self):
        from routing import model_choice
        models=self.bridge.models()
        self.bridge.models=lambda:[dict(m,efforts=['high'],defaultEffort='high') for m in models]
        self.model.response_for=lambda _: '{"kernel":"zcode"}'
        for service in ('omlx','personal'):
            model={**self.bridge.models()[0],'service':service}
            candidates=[dict(id='zcode',ready=True),dict(id='pi',ready=False)]
            selected=model_choice(self.bridge,model,[dict(role='user',content='inspect')],'high',candidates,'plan')
            self.assertEqual(selected,'zcode')
            body=self.model.calls[-1]
            if not isinstance(body,dict):body=body[-1]
            if service=='omlx':
                self.assertEqual(body['thinking_budget'],512)
                self.assertEqual(body['reasoning_effort'],'high')
                self.assertEqual(body['max_tokens'],2048)
                schema=body['response_format']['json_schema']['schema']
                self.assertEqual(schema['properties']['kernel']['enum'],['zcode'])
            else:
                self.assertFalse({'thinking_budget','response_format'} & body.keys())

    def test_queued_modes_are_ceilings(self):
        order=['read-only','workspace-write','danger-full-access']
        for name,value in MODE_PERMISSIONS.items():
            for permission in order:
                self.assertEqual(limit_permission(permission,name),
                                 order[min(order.index(value),order.index(permission))])
        self.assertEqual(limit_permission('danger-full-access','build'),'read-only')
        self.assertEqual(limit_permission('danger-full-access','guarded'),'workspace-write')
        self.assertEqual(limit_permission('read-only','bypassPermissions'),'read-only')
        self.assertEqual(limit_permission('workspace-write','plan'),'read-only')

    def test_only_scheduler_can_start_a_background_session_with_selected_mode(self):
        body=dict(sessionId=self.sid,executor='auto',modeRevision=0,
                  scheduledTask={'newSession':True,'mode':'yolo'})
        denied=self.post('chat',body,403)
        self.assertEqual(denied['error']['code'],'internal_capability_required')
        self.assertEqual(self.mode()['permissions']['currentValue'],'workspace-write')
        fresh=self.server.preferences.call({},self.server.history)
        for mode,expected in [('build','read-only'),('guarded','workspace-write'),
                              ('plan','read-only'),('yolo','danger-full-access')]:
            self.sid='scheduled-'+mode
            params={**body,'sessionId':self.sid,'scheduledTask':dict(mode=mode,newSession=True)}
            config={}
            scheduled_config(self.server,params,config)
            saved=self.mode()
            self.assertEqual(saved['plan']['active'],mode=='plan')
            self.assertEqual(saved['permissions']['currentValue'],expected)
            self.assertEqual(config['mode'],mode)
            self.assertTrue(config['inputIntent']['backgroundDispatch'])
            self.assertEqual(params['modeRevision'],saved['revision'])
        self.assertEqual(self.server.preferences.call({},self.server.history),fresh)
        self.sid='existing'
        target=self.mode('permission',value='read-only')
        config={}
        params={**body,'sessionId':self.sid,'scheduledTask':dict(mode='yolo',newSession=False)}
        scheduled_config(self.server,params,config)
        task={'kind':'chat'}
        self.server.modes.apply(dict(sessionId=self.sid,executor='auto',modeRevision=target['revision'],
            messages=[dict(role='user',content='Review')]),None,task=task,queue_config=config)
        self.assertEqual(task['permission'],'read-only')
        self.assertEqual(self.mode(),target)

    def test_original_idle_task_service_rejects_pi_plan_and_runs_auto_plan(self):
        request=dict(title='Idle coverage',prompt='Inspect this workspace',permissionMode='plan',
                     workspacePath=str(self.work),modelSelection=self.selection)
        self.assertEqual(self.call('offPeakTask','createTask',request,executor='pi',status=409)['error']['code'],'unsupported_plan')
        self.assertFalse(self.call('offPeakTask','list',executor='pi'))
        result=self.call('offPeakTask','createTask',request,executor='auto')
        task=result['task']
        self.assertEqual(task['executor'],'auto')
        self.assertNotIn('_owner',task)
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            task=self.call('offPeakTask','get',task['offPeakTaskId'],executor='pi')
            if task['status'] not in ('queued','running'):break
            time.sleep(.2)
        self.assertEqual(task['status'],'completed',task.get('failureReason'))
        self.sid=task['sessionId']
        self.assertEqual(self.mode()['permissions']['currentValue'],'read-only')
        turns=self.server.history.call(dict(op='load',sessionId=self.sid))['turns']
        self.assertEqual(len(turns),1)
        self.assertNotEqual(turns[0]['executor'],'pi')
        self.assertTrue(self.model.calls)
