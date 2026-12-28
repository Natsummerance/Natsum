"""Real Gloom DWF sandbox, SQLite, private HTTP and native CLI processes."""
import http.client
import json
import threading
import time
import unittest
from unittest.mock import patch

import test_native_services as fixture
from native_actors import NativeActor
from saved_workflows import directory, install, journal
from workflow_commands import ready


SEQUENTIAL = '''/* gloom-workflow
description: Sequential fixture.
*/
const actor = agent("Reviewer", "Review the input.");
const first = await actor.ask("Review the fixture.");
const second = await actor.ask("Check it again: " + first);
await artifact.markdown("proof", second);
return second;'''

PARALLEL = '''/* gloom-workflow
description: Parallel fixture.
*/
const reader = agent("Reader", "Review the input.");
const checker = agent("Checker", "Check the input.");
const answers = await Promise.all([reader.ask("Read the fixture."), checker.ask("Check the fixture.")]);
await artifact.markdown("proof", answers.join(","));
return answers;'''


class WorkflowCommands(unittest.TestCase):
    executor = 'pi'

    def setUp(self):
        fixture.NativeServicesTests.setUp(self)
        catalog = self.bridge.models()
        self.bridge.models = lambda: [dict(row, name='Fixture model') for row in catalog]
        self.sid = 'wf-native-pi'
        ready(self.server)
        self.addCleanup(lambda: self.server.workflow.close())
        self.release = threading.Event()
        self.addCleanup(self.release.set)

    def rpc(self, method, **args):
        return fixture.NativeServicesTests.call(self, 'agent', method, dict(sessionId=self.sid, **args), executor=self.executor)

    def command(self, kind, command_id=None, **payload):
        scope = str(self.work)
        envelope = {'workspace': {'workspacePath':scope, 'workspaceKey':scope}, 'clientId':'fixture',
                    'commandId':command_id or kind, 'issuedAt':int(time.time()*1000), 'sessionId':self.sid,
                    'type':kind, 'payload':payload}
        return self.rpc('sendConversationCommandV4', envelope=envelope, localRow=True, workspacePath=scope)

    def saved(self, op, status=200, **args):
        data = {'op':op, 'id':'fixture-'+op, 'name':'fixture', 'scope':'project', **args}
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=28)
        conn.request('POST', '/v1/natsum/workflow', json.dumps(data), {'Content-Type':'application/json',
                     'Origin':self.server.origin, 'X-Natsum-Intent':'1'})
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        self.assertEqual(response.status, status, raw[:200])
        return json.loads(raw).get('value')

    def wait_for(self, predicate):
        deadline = time.monotonic()+28
        while time.monotonic()<deadline:
            if predicate():return
            time.sleep(.04)
        self.fail('Native workflow did not reach the expected boundary')

    def settled(self, key, expected='completed'):
        self.wait_for(lambda: key not in self.server.runs.workflows)
        row = journal(self.server.runs, key, self.sid)
        self.assertEqual(row['status'], expected, row)
        return row

    def open_session(self, source):
        self.rpc('createSession', workspacePath=str(self.work), persistence='deferred',
                 model={'providerId':'oMLX', 'modelId':'fixture-model'})
        install(self.server, 'fixture', source)

    def start(self, source, pause_at):
        self.open_session(source)
        started = threading.Event()

        def hold(_):
            if len(self.model.calls) >= pause_at:
                started.set()
                self.release.wait(40)

        self.model.tool_selector = hold
        ack = self.command('startSavedWorkflow', name='fixture', scope='project')
        self.assertEqual(ack['status'], 'accepted', ack)
        self.assertEqual(self.command('startSavedWorkflow', name='fixture', scope='project')['status'], 'duplicate')
        self.assertTrue(started.wait(20))
        key = ack['result']['runId']
        self.wait_for(lambda: key in self.server.runs.workflows and bool(self.server.runs.workflows[key].inflight))
        return key

    def stop(self,key):
        self.assertEqual(self.command('cancelBackgroundWork', workId=key)['status'], 'accepted')
        self.settled(key,'stopped')
        self.release.set()
        self.assertTrue(self.rpc('conversationWorkflowRunsV4')['runs'][0]['resumable'])
        self.server.workflow.close()

    def test_resume_after_worker_restart_replays_no_completed_asks(self):
        key = self.start(SEQUENTIAL,2)
        self.stop(key)
        (self.work/'.zcode/workflows/fixture.dwf.ts').write_text('Not a valid replacement')
        ack = self.command('resumeWorkflowRun', workId=key)
        self.assertEqual(ack['status'], 'accepted', ack)
        self.assertEqual(self.command('resumeWorkflowRun', workId=key)['status'], 'duplicate')
        self.assertEqual(self.settled(key)['artifacts'][0]['id'], 'proof')
        self.assertEqual(len(self.model.calls), 3)
        graph, = self.rpc('conversationWorkflowRunsV4')['runs']
        self.assertEqual([node['siteId'] for node in graph['nodes']], ['ask#1', 'ask#2'])
        self.assertNotIn('resumable', graph)
        self.assertTrue(self.command('resumeWorkflowRun','late',workId=key)['reasonCode'].endswith('not_resumable'))

    def assert_resume_during_role_startup(self, executor):
        self.executor = executor
        self.model.response_for = lambda _: '37' if len(self.model.calls) == 1 else '42'
        source = SEQUENTIAL.replace('const second = await actor.ask',
            'const verifier = agent("Verifier", "Verify the given value.");\nconst second = await verifier.ask')
        install(self.server, 'fixture', source)
        info = self.saved('inspectSaved')
        second = threading.Event()
        sent = []
        send = NativeActor._send

        def at_dispatch(actor, message):
            # Stop exactly between the host ready check and the second role's
            # first stdin write. Exercise real SDK startup, without timing sleeps.
            if 'messages' in message:
                sent.append((actor, message['requestId']))
                if len(sent) == 2:
                    second.set()
                    actor.resources.server.active.cancelled.wait(8)
            return send(actor, message)

        with patch.object(NativeActor, '_send', at_dispatch):
            launch = self.saved('launchSaved', executor=executor, selection={'id':'fixture-model','provider':'oMLX'},
                                digest=info['digest'])
            self.sid, key = launch['sessionId'], launch['runId']
            self.assertTrue(second.wait(20))
            self.assertEqual(self.command('cancelBackgroundWork',workId=key)['status'], 'accepted')
            self.settled(key, 'stopped')
            self.assertTrue(sent[1][0].ready.wait(3), 'cancelled role never became ready')
            self.assertEqual(len(self.model.calls), 1)
            self.assertEqual(self.command('resumeWorkflowRun',workId=key)['status'], 'accepted')
            self.assertEqual(self.settled(key)['artifacts'][0]['id'], 'proof')
        self.assertEqual(len(self.model.calls), 2)
        self.assertEqual(len(sent), 3)
        self.assertIs(sent[1][0], sent[2][0])
        self.assertNotEqual(sent[1][1], sent[2][1])
        turns = self.server.history.call(dict(op='load',sessionId=self.sid))['turns']
        self.assertEqual([turn['state'] for turn in turns], ['completedSuccess','completedInterrupted','completedSuccess'])
        self.assertEqual(turns[-1]['answer'].strip(),'42')

    def test_resume_during_zcode_role_startup(self):
        self.assert_resume_during_role_startup('zcode')

    def test_resume_during_claude_role_startup(self):
        self.assert_resume_during_role_startup('claude')

    def test_resume_during_opencode_role_startup(self):
        self.assert_resume_during_role_startup('opencode')

    def test_resume_during_loop_role_startup(self):
        self.assert_resume_during_role_startup('loop')

    def test_resume_during_pi_role_startup(self):
        self.assert_resume_during_role_startup('pi')

    def test_resume_during_dsh_role_startup(self):
        self.assert_resume_during_role_startup('dsh')

    def test_resume_during_codex_role_startup(self):
        self.assert_resume_during_role_startup('codex')

    def test_live_retune_admits_different_actors_concurrently_without_replacing_the_run(self):
        key = self.start(PARALLEL,1)
        self.assertEqual(len(self.model.calls), 1)
        self.saved('cancel', status=400, runId=key)
        self.saved('managed', status=400, runId=key)
        bad = self.command('amendWorkflowRunSettings','invalid-model',workId=key, subagentModel='oMLX/missing')
        self.assertTrue(bad['reasonCode'].endswith('model_unavailable'))
        ack = self.command('amendWorkflowRunSettings',workId=key,maxConcurrency=2)
        self.assertEqual(ack['result']['runId'], key)
        self.wait_for(lambda: len(self.model.calls) == 2 and len(self.server.runs.workflows[key].inflight)==2)
        graph, = self.rpc('conversationWorkflowRunsV4')['runs']
        self.assertEqual(graph['concurrency']['limit'], 2)
        self.assertEqual([actor['status'] for actor in graph['actors']], ['running','running'])
        self.release.set()
        self.settled(key)
        turns = self.server.history.call(dict(op='load',sessionId=self.sid))['turns']
        self.assertEqual({turn['workflowStep']['actor'] for turn in turns}, {'Reader','Checker'})

    def test_changed_model_uses_successor_checkpoint_and_preserves_predecessor(self):
        old = self.start(SEQUENTIAL,2)
        self.stop(old)
        ack = self.command('amendWorkflowRunSettings', workId=old, subagentModel='oMLX/fixture-model')
        new = ack['result']['runId']
        self.assertNotEqual(old, new)
        self.assertEqual(self.settled(new)['resumedFrom'], old)
        self.assertEqual(journal(self.server.runs,old,self.sid)['supersededBy'],new)
        self.assertEqual(len(self.model.calls),3)
        before, after = self.rpc('conversationWorkflowRunsV4')['runs']
        self.assertEqual(before['stopReason'],'superseded')
        self.assertEqual(after['subagentModel'],'oMLX/fixture-model')
        self.assertTrue(ack['result']['toolCallId'].startswith('settings-'))

    def test_hub_model_free_workflow_retains_a_real_result_and_owned_artifact(self):
        install(self.server, 'fixture', '/* gloom-workflow\ndescription: Small.\n*/\nawait artifact.markdown("proof","abc");\nreturn "abc";')
        info = self.saved('inspectSaved')
        ack = self.saved('launchSaved',executor='pi',selection={'id':'fixture-model','provider':'oMLX'},digest=info['digest'])
        self.sid = ack['sessionId']
        row = self.settled(ack['runId'])
        self.assertEqual(row['artifacts'][0]['id'],'proof')
        turn, = self.server.history.call(dict(op='load',sessionId=self.sid))['turns']
        self.assertEqual(turn['answer'],'abc')
        self.assertEqual(self.rpc('conversationWorkflowRunsV4')['runs'][0]['status'],'completed')
        self.assertFalse(self.model.calls)
        for ext in ('.state','.engine','.json'):
            self.assertEqual((directory(self.server.runs)/(ack['runId']+ext)).stat().st_mode&0o077,0)

    def test_hub_allows_project_reads_without_prompt_but_binds_auto_commands_to_session(self):
        from pathlib import Path
        (self.work/'sample.txt').write_text('first\nsecond\n')
        install(self.server, 'fixture', (Path(__file__).resolve().parents[1]/'examples/workflows/line-count.dwf.ts').read_text())
        info = self.saved('inspectSaved',permissionCeiling='workspace-write')
        self.assertEqual(info['commands'], ['wc'])
        self.assertFalse(info['requiresCommandConfirmation'])
        self.assertTrue(self.saved('inspectSaved',permissionCeiling='read-only')['requiresCommandConfirmation'])
        request=dict(executor='pi',selection={'id':'fixture-model','provider':'oMLX'},digest=info['digest'],
                     args={'path':'sample.txt'},allowWorkspace=True)
        self.saved('launchSaved',400,permissionCeiling='read-only',autoCommands=True,**request)
        self.saved('launchSaved',400,permissionCeiling='workspace-write',**request)
        for level,flags in [('workspace-write',dict(autoCommands=True)),('read-only',dict(allowCommands=True))]:
            ack=self.saved('launchSaved',permissionCeiling=level,**flags,**request)
            self.sid=ack['sessionId']
            self.settled(ack['runId'])
            state=self.server.modes.change({'op':'get','sessionId':self.sid})
            self.assertEqual(state['permissions']['effectiveValue'],level)
            turn,=self.server.history.call(dict(op='load',sessionId=self.sid))['turns']
            self.assertIn('2',turn['answer'])
        install(self.server,'other','/* gloom-workflow\ndescription: Read.\n*/\nreturn await files.read("sample.txt");')
        reads=self.saved('inspectSaved',name='other',permissionCeiling='read-only')
        self.assertTrue(reads['reads'])
        self.assertFalse(reads['requiresCommandConfirmation'])
        self.saved('launchSaved',400,name='other',permissionCeiling='workspace-write',autoCommands=True,**request)
        self.assertFalse(self.model.calls)

    def test_direct_v4_does_not_bypass_per_launch_file_consent(self):
        self.open_session('/* gloom-workflow\ndescription: Read.\n*/\nreturn await files.read("owned.txt");')
        (self.work/'owned.txt').write_text('fixture')
        ack = self.command('startSavedWorkflow', name='fixture', scope='project')
        self.assertEqual(ack['status'],'rejected')
        self.assertIn('授权',ack['message'])
        self.assertFalse(self.server.runs.workflows)
        self.assertFalse(self.model.calls)
