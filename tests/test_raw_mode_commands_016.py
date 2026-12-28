"""Plain /plan and /goal share the composer's typed admissions. Isolated HTTP model fixture only."""
import http.client
import json
import unittest
from uuid import uuid4

from raw_mode_commands import parse, protect_literal
import test_native_services as native
import test_queue_native as queue
import test_session_mode_policy as policy


class RawCommands(unittest.TestCase):
    setUp = queue.NativeQueueTests.setUp
    runs = queue.NativeQueueTests.runs
    command = queue.NativeQueueTests.command
    settled = queue.NativeQueueTests.settled
    mode = policy.SessionModePolicy.mode
    post = policy.SessionModePolicy.post
    call = native.NativeServicesTests.call

    def chat(self, text, status=200, **options):
        rid = uuid4().hex
        params = dict(requestId=rid, sessionId=self.sid, modeRevision=self.mode()['revision'],
                      provider='oMLX',model='fixture-model',executor='auto',
                      messages=[dict(role='user',content=text)],clientTurn=dict(text=text))
        params.update(options)
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=50)
        try:
            conn.request('POST','/v1/natsum/chat',json.dumps(params),
                         {'Origin':self.server.origin,'X-Natsum-Intent':'1','Content-Type':'application/json'})
            response=conn.getresponse()
            raw=response.read()
            self.assertEqual(response.status,status,raw[:450])
            return response.headers, [json.loads(line) for line in raw.splitlines()]
        finally:
            conn.close()

    def rules(self):
        self.server.preferences.call(dict(expectedRevision=0,patch=dict(routeRules=[
            dict(provider='oMLX',model='fixture-model',task=task,executor=executor)
            for task,executor in [('chat','pi'),('goal','loop'),('plan','codex')]])),self.server.history)

    def test_toggle_uses_cas_and_no_model_or_history(self):
        before=self.mode('permission',value='danger-full-access')
        self.chat('/plan on',409,executor='pi')
        self.chat('/plan',409,modeRevision=0)
        self.assertEqual(self.mode()['revision'],before['revision'])
        headers,frames=self.chat('/PLAN')
        self.assertNotIn('X-Natsum-Run-Owner',headers)
        self.assertEqual(frames[0]['permission'],'read-only')
        self.assertTrue(frames[0]['planActive'])
        self.chat('/goal fail',409)
        self.chat('/plan off',409,modeRevision=before['revision'])
        self.assertTrue(self.mode()['plan']['active'])
        _,frames=self.chat('/plan off')
        self.assertEqual(frames[0]['permission'],'danger-full-access')
        self.assertFalse(frames[0]['planActive'])
        self.assertFalse(self.model.calls)
        self.assertFalse(self.runs('snapshot')['runs'])

    def test_plan_invokes_real_plan_owner_instead_of_chat_rule(self):
        self.rules()
        self.mode('permission',value='danger-full-access')
        headers,_=self.chat('/plan Describe this fixture')
        self.assertEqual(headers['X-Natsum-Executor'],'codex')
        self.assertEqual(headers['X-Natsum-Task'],'plan')
        self.assertEqual(headers['X-Natsum-Permission'],'read-only')
        self.assertEqual(headers['X-Natsum-Plan-Active'],'true')
        row,=self.settled()
        self.assertEqual(row['text'],'Describe this fixture')
        self.assertTrue(row['planActive'])

    def test_goal_uses_goal_route_and_typed_controls(self):
        self.rules()
        headers,_=self.chat('/target Describe this fixture')
        self.assertEqual(headers['X-Natsum-Executor'],'loop')
        self.assertEqual(headers['X-Natsum-Task'],'goal')
        row,=self.settled()
        self.assertEqual(row['text'],'Describe this fixture')
        self.assertEqual(row['inputKind'],'sendGoalCommand')
        self.assertEqual(row['requestedExecutor'],'auto')
        count=len(self.model.calls)
        _,frames=self.chat('/goal')
        self.assertEqual(frames[1]['text'],'Describe this fixture')
        self.chat('/goal edit Revised objective')
        self.chat('/goal pause')
        self.assertEqual(self.mode()['goal']['phase'],'paused')
        self.chat('/goal resume')
        self.assertEqual(self.mode()['goal']['objective'],'Revised objective')
        self.chat('/goal clear')
        self.assertIsNone(self.mode()['goal'])
        self.assertEqual(len(self.model.calls),count)

    def test_disabled_plugins_and_literal_inputs(self):
        self.server.preferences.call(dict(expectedRevision=0,patch={'plugin.ui-plan':False,'plugin.ui-goal':False}),self.server.history)
        self.chat('/plan disabled',403)
        self.chat('/target disabled',403)
        for text in ('/plan disabled','/goal disabled'):
            self.runs('enqueue',status=403,item=dict(requestId=uuid4().hex,model='fixture-model',text=text,executor='auto'))
            self.call('tasks','sendPrompt',dict(taskId=self.sid,selection=self.selection,content=text),executor='auto',status=403)
            self.assertIsNone(parse(text+'\nexample'))
            self.assertIsNone(parse('> '+text))
            for field in ('selectedFile','conversationQuotes','sharedContextRefs','textAttachments','workflowStep','source'):
                self.assertIsNone(parse(text,{field:'fixture'}))
        self.assertFalse(self.model.calls)

    def test_held_queue_preserves_permission_and_typed_kind(self):
        self.rules()
        self.command('setAutoDrain',autoDrain=False)
        for text in ('/goal Describe fixture','/plan Next fixture'):
            self.runs('enqueue',item=dict(requestId=uuid4().hex,model='fixture-model',provider='oMLX',text=text,executor='auto'))
        first,second=self.server.runs.queue
        self.assertEqual(first['kind'],'sendGoalCommand')
        self.assertEqual(first['permissionCeiling'],'workspace-write')
        self.assertTrue(second['planEnabled'])
        self.assertEqual(second['text'],'Next fixture')
        self.assertFalse(self.model.calls)

    def test_legacy_plan_exit_honors_a_narrower_permission(self):
        self.mode('permission',value='danger-full-access')
        before=self.mode('plan',active=True,executor='auto')
        command=dict(taskId=self.sid,selection=self.selection,content='/plan off',modeRevision=before['revision'])
        self.call('tasks','sendPrompt',{**command,'planEnabled':True},executor='auto',status=409)
        self.assertEqual(self.mode()['revision'],before['revision'])
        self.call('tasks','sendPrompt',{**command,'mode':'build'},executor='auto')
        self.assertEqual(self.mode()['permissions']['effectiveValue'],'read-only')
        self.assertFalse(self.mode()['plan']['active'])
        self.assertFalse(self.model.calls)

    def test_literal_examples_cannot_reenter_the_native_goal_parser(self):
        original='/goal clear\nThis is an example.'
        params=dict(messages=[dict(role='user',content=original)])
        display=protect_literal(params,None)
        self.assertEqual(display['text'],original)
        self.assertFalse(params['messages'][-1]['content'].lstrip().startswith('/'))

    def test_legacy_prompt_uses_actual_picker_and_keeps_ceiling(self):
        self.rules()
        self.mode('permission',value='danger-full-access')
        self.call('tasks','sendPrompt',dict(taskId=self.sid,selection=self.selection,content='/goal Describe fixture',
            mode='build'),executor='auto')
        row,=self.settled()
        self.assertEqual(row['inputKind'],'sendGoalCommand')
        self.assertEqual(row['executor'],'loop')
        self.assertEqual(row['permission'],'read-only')

    def test_mobile_v4_slash_ignores_previous_pi_when_automatic(self):
        from test_queue_v4_delivery import Delivery
        self.rules()
        self.kernel='auto'
        self.rpc=Delivery.rpc.__get__(self)
        self.runs('snapshot',watch=True)
        self.server.native_services.sessions[self.sid]=dict(executor='pi',createdAt=1000)
        response=Delivery.send(self,'phone-plan',text='/plan Describe this fixture',mobile=True)
        self.assertEqual(response['status'],'accepted')
        row,=self.settled()
        self.assertEqual((row['executor'],row['permission'],row['planActive']),('codex','read-only',True))
        self.assertEqual(row['text'],'Describe this fixture')
        self.assertTrue(self.server.runs.rows['phone-plan']['remote'])

    def test_mobile_v4_goal_uses_goal_rule(self):
        from test_queue_v4_delivery import Delivery
        self.rules()
        self.kernel='auto'
        self.rpc=Delivery.rpc.__get__(self)
        self.runs('snapshot',watch=True)
        self.server.native_services.sessions[self.sid]=dict(executor='pi',createdAt=1000)
        response=Delivery.send(self,'phone-goal',text='/goal Describe this fixture',mobile=True)
        self.assertEqual(response['status'],'accepted')
        row,=self.settled()
        self.assertEqual((row['executor'],row['inputKind']),('loop','sendGoalCommand'))
        self.assertEqual(row['text'],'Describe this fixture')
        self.assertTrue(self.server.runs.rows['phone-goal']['remote'])
