"""Original ZCode CLI, Gloom service, SQLite and private model relay in owned workspaces."""
import json
import subprocess
import threading
import time
import unittest

import test_native_harness as harness
import test_native_services as fixture


class ZCodeGoalTests(unittest.TestCase):
    def setUp(self):
        fixture.NativeServicesTests.setUp(self)
        catalog = self.bridge.models()
        self.bridge.models = lambda: [dict(row, name='Fixture model') for row in catalog]
        self.selection = {'providerId': 'oMLX', 'modelId': 'fixture-model'}
        self.sid = 'owned-zcode-goal'

    def rpc(self, method, *, service='agent', status=200, **params):
        return fixture.NativeServicesTests.call(self, service, method,
            {'workspacePath': str(self.work), **params}, executor='zcode', status=status)

    def wait_for_runs(self, count):
        deadline = time.monotonic() + 14
        while time.monotonic() < deadline:
            rows = self.server.runs.snapshot(self.sid)['runs'] if self.server.runs else []
            if len(rows) == count and all(row['state'] != 'running' and not row.get('backgroundActive') for row in rows):
                return {row['requestId']: row for row in rows}
            time.sleep(.04)
        self.fail([(row['requestId'], row['state']) for row in rows])

    def envelope(self, command, **payload):
        return {'workspace': {'workspacePath': str(self.work), 'workspaceKey': str(self.work)},
                'commandId': 'owned-' + command, 'clientId': 'goal-fixture', 'issuedAt': int(time.time()*1000),
                'sessionId': None if command == 'createSession' else self.sid, 'type': command, 'payload': payload}

    def test_first_goal_from_legacy_create_survives_restart_and_receipt_replay(self):
        draft = self.rpc('createSession', sessionId=self.sid, mode='guarded',
                         persistence='immediate', model=self.selection)
        self.assertEqual(draft['session']['sessionId'], self.sid)
        self.assertFalse(draft['messages'])
        next(iter(self.server.native_actors.actors.values())).close()
        envelope = self.envelope('sendGoalCommand', text='Give the fixture response.', modelSelection=self.selection)
        for status in ('accepted', 'duplicate'):
            self.assertEqual(self.rpc('sendConversationCommandV4', envelope=envelope)['status'], status)
        row = self.wait_for_runs(1)[envelope['commandId']]
        self.assertEqual(row['state'], 'completedSuccess')
        self.assertEqual(row['text'], envelope['payload']['text'])
        self.assertEqual(row['answer'], 'fixed native response')
        self.assertEqual(len(self.server.history.call({'op': 'load', 'sessionId': self.sid})['turns']), 1)
        key = {'sessionId': self.sid, 'commandId': envelope['commandId']}
        missing = dict(key, commandId='absent')
        batch = self.rpc('queryConversationCommandsV4', commands=[missing, key, missing])
        self.assertEqual([item['key'] for item in batch['results']], [missing, key, missing])
        self.assertEqual(batch['results'][0]['result'], 'unknown')
        self.assertEqual(batch['results'][1]['result']['status'], 'accepted')
        self.assertEqual(batch['results'][1]['turn']['state'], 'completedSuccess')
        self.assertEqual(self.rpc('queryCommandResult', key=key), batch['results'][1]['result'])
        for actor in self.server.native_services._actors(self.sid, 'zcode'):
            actor.close()
        self.assertEqual(self.rpc('queryCommandResult', key=key)['status'], 'accepted')
        self.assertFalse(self.server.native_services._actors(self.sid, 'zcode'))
        # A late refresh from the Gloom host must also stay model-free.
        owner=self.server.native_services.protocol_owner
        snapshot=owner.request({'principal':None},'session/read',{'sessionId':self.sid},self.bridge)
        self.assertEqual(snapshot['session']['sessionId'],self.sid)
        self.assertFalse(self.server.native_services._actors(self.sid,'zcode'))
        probe = self.rpc('queryConversationCommandsV4', commands=[dict(missing, sessionId=None)], clock=True)
        self.assertTrue(probe['clock']['instanceId'])
        self.assertGreaterEqual(probe['clock']['sentAt'], probe['clock']['receivedAt'])

    def test_empty_unbound_draft_binds_once_at_first_v4_text(self):
        self.rpc('createSession', service='session', sessionId=self.sid, persistence='deferred')
        self.assertTrue(self.server.native_services.sessions[self.sid]['nativeUnboundProfile'])
        request = self.envelope('sendText', text='First owned text', modelSelection=self.selection)
        self.assertEqual(self.rpc('sendConversationCommandV4', envelope=request)['status'], 'accepted')
        self.assertEqual(self.wait_for_runs(1)[request['commandId']]['text'], 'First owned text')
        self.assertFalse(self.server.native_services.sessions[self.sid].get('nativeUnboundProfile'))

    def assert_native_tools(self, offered, permission='workspace-write'):
        # The manual mode exposes native writes but requires a one-shot grant.
        # Plans alone use the restricted tool set, tested below.
        self.assertTrue({'Read','Edit','Write','Bash'} <= offered)
        actor = self.server.native_services._actors(self.sid, 'zcode')[0]
        self.assertEqual(actor.resources.context['permission'],permission)
        self.assertEqual(actor.resources.context['manualApproval'],permission=='read-only')
        self.assertFalse(actor.resources.context['planMode'])

    def test_first_v4_input_uses_default_workspace_tools_and_one_create_receipt(self):
        envelope = self.envelope('createSession', workspaceId=str(self.work), sessionId=self.sid,
                                 config={'followupMode': 'guide'},
                                 firstInput={'text': 'First V4 fixture', 'modelSelection': self.selection})
        accepted = self.rpc('sendConversationCommandV4', envelope=envelope)
        self.assertEqual(accepted['status'], 'accepted')
        self.assertEqual(self.rpc('sendConversationCommandV4', envelope=envelope)['status'], 'duplicate')
        self.assertEqual(self.rpc('queryCommandResult', key={'sessionId': None, 'commandId': envelope['commandId']}), accepted)
        row, = self.wait_for_runs(1).values()
        self.assertEqual((row['state'], row['text']), ('completedSuccess', 'First V4 fixture'))
        offered = {tool.get('function', tool)['name'] for _, call in self.model.calls for tool in call.get('tools', [])}
        self.assert_native_tools(offered)

    def test_revoking_host_write_replaces_live_cli_without_forking_history(self):
        self.rpc('createSession', sessionId=self.sid, mode='yolo', model=self.selection)
        self.rpc('sendPrompt', sessionId=self.sid, content='First owned request', inputId='owned-writable',
                 modelSelection=self.selection)
        self.assertEqual(self.wait_for_runs(1)['owned-writable']['state'], 'completedSuccess')
        self.assertTrue(any(tool.get('function', tool)['name'] == 'Bash'
                            for _, body in self.model.calls for tool in body.get('tools', [])))
        first = self.server.native_services._actors(self.sid, 'zcode')[0]
        position = len(self.model.calls)
        self.server.modes.change({'op': 'permission', 'sessionId': self.sid, 'value': 'read-only'},
                                 self.server.preferences.call({}, self.server.history)['values'])
        request = self.envelope('sendText', text='Continue read-only', modelSelection=self.selection)
        self.assertEqual(self.rpc('sendConversationCommandV4', envelope=request)['status'], 'accepted')
        self.assertEqual(self.wait_for_runs(2)[request['commandId']]['state'], 'completedSuccess')
        self.assertTrue(first.dead.is_set())
        offered = {tool.get('function', tool)['name']
                   for _, body in self.model.calls[position:] for tool in body.get('tools', [])}
        self.assert_native_tools(offered, 'read-only')
        self.assertEqual(len(self.server.history.call({'op': 'load', 'sessionId': self.sid})['turns']), 2)

    def test_v4_model_plan_and_workspace_frames_survive_a_native_route_change(self):
        models=self.bridge.models()
        self.bridge.models=lambda:[*models,{**models[0],'id':'fixture-two','name':'Second'}]
        self.rpc('createSession',sessionId=self.sid,model=self.selection)
        def events(method,**params):
            return fixture.NativeServicesTests.call(self,'events',method,
                dict(service='agent',id='owned-config',**params),executor='zcode')
        events('subscribe',event='onDynamicWorkspaceConfigFrame',arg={'workspacePath':str(self.work)})
        ack=self.rpc('subscribeWorkspaceConfigV4',runtimePolicy='existing-only')['ack']
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            page=events('poll',after=0)
            if page['events']:break
            time.sleep(.04)
        frame=page['events'][0]['value']
        self.assertEqual(frame['subscriptionId'],ack['subscriptionId'])
        self.assertEqual(frame['deliveryKind'],'initial')
        self.assertIn('fixture-two',json.dumps(frame))
        self.rpc('unsubscribeWorkspaceConfigV4',subscriptionId=ack['subscriptionId'])
        events('unsubscribe')
        self.assertFalse(self.model.calls)
        self.rpc('sendPrompt',sessionId=self.sid,content='Initial owned turn',inputId='initial',modelSelection=self.selection)
        self.assertEqual(self.wait_for_runs(1)['initial']['state'],'completedSuccess')
        def change(kind,**payload):
            command=self.envelope(kind,**payload)
            command['baseRevision']=self.rpc('conversationRowsRangeV4',sessionId=self.sid,limit=4)['atRevision']
            return command
        switch=change('switchModelConfig',provider='oMLX',model='fixture-two',thought='')
        stale={**switch,'commandId':'stale-model','baseRevision':switch['baseRevision']+100}
        self.assertEqual(self.rpc('sendConversationCommandV4',envelope=stale)['status'],'stale')
        self.assertEqual(self.server.native_services.sessions[self.sid]['selection']['modelId'],'fixture-model')
        self.assertEqual(self.rpc('sendConversationCommandV4',envelope=switch)['status'],'accepted')
        selected=self.rpc('readSession',sessionId=self.sid)['settings']['model']['current']
        self.assertEqual(selected['modelId'],'fixture-two')
        plan=change('switchCollaborationMode',mode='plan')
        self.assertEqual(self.rpc('sendConversationCommandV4',envelope=plan)['status'],'accepted')
        self.assertEqual(self.server.native_services.projection.session_snapshot(self.sid)['session']['mode'],'plan')
        prompt=self.envelope('sendText',text='Read-only follow-up',modelSelection=dict(self.selection,modelId='fixture-two'))
        self.assertEqual(self.rpc('sendConversationCommandV4',envelope=prompt)['status'],'accepted')
        self.assertEqual(self.wait_for_runs(2)[prompt['commandId']]['state'],'completedSuccess')
        self.assertEqual([body['model'] for _,body in self.model.calls],['fixture-model','fixture-two'])
        tools={tool.get('function',tool)['name'] for tool in self.model.calls[-1][1]['tools']}
        self.assertIn('ExitPlanMode',tools)
        self.assertFalse({'Bash','Write','Edit','Agent','CreateWorkflow'} & tools)
        for command in (switch,plan):
            self.assertEqual(self.rpc('sendConversationCommandV4',envelope=command)['status'],'duplicate')

    def test_fresh_goal_can_be_paused_before_response_then_resumed_and_cleared(self):
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def hold_first_turn(request):
            if request.get('tools') and not started.is_set():
                started.set()
                release.wait(18)

        self.model.tool_selector = hold_first_turn

        def goal(action, **params):
            return self.rpc('goalSession', action=action, sessionId=self.sid, selection=self.selection,
                            inputId='owned-' + action, **params)

        self.assertTrue(goal('set', objective='Give the fixture response.')['startedTurn'])
        self.assertTrue(started.wait(8))
        active = goal('show')['snapshot']['projection']['target']
        self.assertEqual(active['status'], 'active')
        goal('pause', expectedTargetId='stale', status=409)
        paused = goal('pause', expectedTargetId=active['targetId'])
        self.assertEqual(paused['snapshot']['projection']['target']['status'], 'paused')
        release.set()
        self.assertEqual(self.wait_for_runs(1)['owned-set']['state'], 'completedInterrupted')
        self.assertTrue(goal('resume', expectedTargetId=active['targetId'])['startedTurn'])
        runs = self.wait_for_runs(2)
        self.assertEqual(runs['owned-resume']['state'], 'completedSuccess')
        self.assertNotIn('<system-reminder>', runs['owned-resume']['text'])
        self.assertFalse(goal('clear')['snapshot']['projection'].get('target'))
        self.assertFalse(self.server.native_services.protocol_owner.pending_inputs)
        offered = {tool.get('function', tool)['name'] for _, call in self.model.calls for tool in call.get('tools', [])}
        self.assert_native_tools(offered)


class ZCodeToolTests(unittest.TestCase):
    def test_real_shell_tool_keeps_input_and_does_not_create_a_phantom_batch_call(self):
        client = harness.NativeTools()
        client.setUp()
        self.addCleanup(client.doCleanups)
        client.exercise('zcode')
        tools = [entry for entry in client.last_events if entry['kind'] == 'tool']
        self.assertEqual({item['id'] for item in tools}, {'call_fixture'})
        self.assertEqual(tools[-1]['state'], 'succeeded')
        self.assertIn('native-proof.txt', tools[-1]['input']['command'])
        self.assertEqual(''.join(e['text'] for e in client.last_events if e['kind'] == 'text'), 'fixed native response')

    def test_native_plan_review_keeps_read_only_tools_after_approval_or_revision(self):
        plan = '## Confirm\n1. Verify the fixture.\n2. Report the result.'
        for decision, expected in [('approve', 'succeeded'), ('revise', 'cancelled')]:
            with self.subTest(decision=decision):
                client = harness.NativeHarness()
                client.setUp()
                self.addCleanup(client.doCleanups)
                client.plan = True
                client.prepare('zcode')
                client.native_data['runtime']['permission'] = 'read-only'
                client.server.question_decision = decision
                client.server.tool_selector = lambda _: ('ExitPlanMode', {'plan': plan}, None) if len(client.server.calls) == 1 else None
                process = subprocess.run(client.native_command, cwd=client.work, env=client.native_env,
                    text=True, input=json.dumps(client.native_data)+'\n', capture_output=True, timeout=45)
                self.assertEqual(process.returncode, 0, process.stderr)
                frames = [json.loads(line) for line in process.stdout.splitlines()]
                tools = [event for event in frames if event['kind'] == 'tool']
                self.assertEqual(tools[-1]['state'], expected)
                self.assertEqual(tools[-1]['name'], 'ExitPlanMode')
                request, = [req for path, req in client.server.calls if path == '/native/question']
                question, = request['questions']
                self.assertEqual(question['detail'], plan)
                self.assertEqual(question['intent'], {'kind': 'plan-review', 'approve': 'approve', 'callId': tools[-1]['id']})
                self.assertEqual({opt['id'] for opt in question['options']}, {'approve', 'revise'})
                self.assertTrue(question['allowFreeText'])
                for _, req in client.server.calls:
                    offered = {tool.get('function', tool)['name'] for tool in req.get('tools', [])}
                    self.assertFalse({'Bash', 'Write', 'Edit', 'Agent', 'DeferredToolCall'} & offered)


if __name__ == '__main__':
    unittest.main()
