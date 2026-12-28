"""Reopen the same native sessions at different permission levels.

The CLIs, workspaces, persisted ledgers and tool results are real. Only the
HTTP model and the answers to its approval requests are deterministic.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import test_native_bridge_interactions as interactions
from native_sandbox import workspace_command


class NativeModeTransitions(unittest.TestCase):
    start = interactions.NativeInteractionTests.start
    send = interactions.NativeInteractionTests.send
    control = interactions.NativeInteractionTests.control
    wait_for = interactions.NativeInteractionTests.wait_for
    complete = interactions.NativeInteractionTests.complete
    reopen = interactions.NativeInteractionTests.reopen

    def prepare(self, kernel, **runtime):
        self.kernel = kernel
        temporary = tempfile.TemporaryDirectory(prefix='natsum-permissions-', dir='/tmp')
        self.addCleanup(temporary.cleanup)
        f = interactions.NativeInteractionTests.prepare(self, kernel, **runtime)
        f.native_env['TMPDIR'] = temporary.name
        f.native_env['NATSUM_LOOP_SOCKET_DIR'] = str(Path(temporary.name) / 'loop')
        return f

    def turn(self, permission, plan=False, prompts=False, *, refused=False):
        f = self.fixture
        runtime = f.native_data['runtime']
        runtime.update(permission=permission, planMode=plan, approvalPrompts=prompts)
        f.server.calls.clear()
        f.server.tool_sequence = 0
        env = dict(f.native_env)
        command = workspace_command(f.native_command, self.kernel, runtime, env)
        process = subprocess.run(command, cwd=f.work, env=env, text=True,
                                 input=json.dumps(f.native_data)+'\n', capture_output=True, timeout=45)
        self.frames = [json.loads(line) for line in process.stdout.splitlines() if line.startswith('{')]
        if refused:
            self.assertNotEqual(process.returncode, 0)
            self.assertFalse(f.server.calls)
            self.assertFalse((f.native_profile/'session.json').exists())
            return
        self.assertEqual(process.returncode, 0, [e.get('message') for e in self.frames if e['kind']=='error'])
        self.assertTrue(any(e['kind']=='done' for e in self.frames))
        sid = json.loads((f.native_profile/'session.json').read_text())['sessionId']
        self.assertEqual(getattr(self, 'native_id', sid), sid)
        self.native_id = sid
        return {t.get('function', t)['name'] for _, body in f.server.calls for t in body.get('tools', [])}

    def test_loop_returns_to_read_only_and_reapplies_the_host_choice_on_load(self):
        f = self.prepare('loop', permission='danger-full-access', planMode=True, approvalPrompts=False)
        f.server.question_decision = 'accept'
        f.server.tool_selector = lambda body: (
            ('exit_plan', {'plan': 'Check the file.'}, None)
            if body.get('tools') and not getattr(f.server, 'tool_sequence', 0) else None)
        question, = self.complete()
        self.assertEqual([o['id'] for o in question['options']], ['accept', 'reject'])
        def read_mode():
            session = json.loads((f.native_profile/'session.json').read_text())['session']
            result = self.control('session/permission_mode', {'session': session}, 'effective')['result']
            self.assertFalse(result['pending'])
            return session, result['mode']
        first, mode = read_mode()
        self.assertEqual(mode, 'read-only')
        response = self.control('session/permission_mode', {'session': first, 'mode': 'full-access'}, 'direct')
        self.assertIn('error', response)
        for permission, prompts, expected in [('workspace-write', False, 'accept-edits'),
                                               ('danger-full-access', False, 'full-access'),
                                               ('read-only', False, 'read-only'),
                                               ('workspace-write', True, 'accept-edits')]:
            f.native_data['runtime'].update(permission=permission, planMode=False, approvalPrompts=prompts)
            self.reopen()
            session, mode = read_mode()
            self.assertEqual(session['native_id'], first['native_id'])
            self.assertEqual(mode, expected)

    def test_zcode_yolo_to_plan_then_read_only(self):
        self.prepare('zcode')
        def mode():
            return next(e['snapshot']['settings']['permission']['mode']
                        for e in self.frames if e['kind']=='native_snapshot')
        self.assertIn('Write', self.turn('danger-full-access'))
        self.assertEqual(mode(), 'yolo')
        tools = self.turn('danger-full-access', plan=True)
        self.assertEqual(mode(), 'build')
        self.assertIn('ExitPlanMode', tools)
        self.assertFalse({'Bash', 'Write', 'Edit', 'Agent'} & tools)
        tools = self.turn('read-only')
        self.assertEqual(mode(), 'build')
        self.assertIn('Read', tools)
        self.assertFalse({'ExitPlanMode', 'Bash', 'Write', 'Edit', 'Agent'} & tools)
        self.assertIn('Write', self.turn('workspace-write', prompts=True))
        self.assertEqual(mode(), 'guarded' if sys.platform=='darwin' else 'build')

    def test_zcode_in_turn_plan_events_follow_the_review_decision(self):
        f = self.prepare('zcode')
        def peer(body):
            if not body.get('tools') or not body.get('stream'):
                return
            if not f.server.tool_sequence:
                return 'EnterPlanMode', {}, None
            if f.server.tool_sequence == 1:
                return 'ExitPlanMode', {'plan': '# Probe\nCheck a fixture.'}, None
        f.server.tool_selector = peer
        for decision, expected in [('approve', [True, False]), ('revise', [True])]:
            f.server.question_decision = decision
            self.turn('workspace-write')
            updates = [e['params']['payload'] for e in self.frames if e.get('method') == 'session/event'
                       and e['params']['type'] == 'session.updated' and e['params']['payload'].get('source') == 'tool'
                       and e['params']['sessionId'] == self.native_id and 'planEnabled' in e['params']['payload']]
            self.assertEqual([u['planEnabled'] for u in updates], expected)
            self.assertTrue(all(u['mode'] == u['previousMode'] for u in updates))
            self.assertEqual(sum(p == '/native/question' for p, _ in f.server.calls), 1)

    def test_zcode_read_only_blocks_implicit_native_permission_changes(self):
        f = self.prepare('zcode', permission='read-only', planMode=False, operation='initialize')
        self.complete()
        sid = json.loads((f.native_profile/'session.json').read_text())['sessionId']
        def direct(command, payload, key):
            message = dict(sessionId=sid, workspace=dict(workspaceKey=str(f.work), workspacePath=str(f.work)),
                           commandId=key, clientId='natsum', type=command, issuedAt=1000, payload=payload)
            return self.control('natsum/host/rpc', dict(method='v4/command', params=message), key)
        for key in ('fullAccess', 'allowAndSwitchGuarded', 'deny'):
            result = direct('resolveInteraction', dict(interactionId='gone', answer=dict(optionId=key)), key)
            if key == 'deny':
                # Native late responses remain idempotent.
                self.assertEqual(result['result']['status'], 'accepted')
            else:
                self.assertIn('权限', result['error']['message'])
        for kind in ('sendText', 'sendGoalCommand', 'editUserQuery', 'editQueueItem', 'applyQueueItemsConfig'):
            result = direct(kind, dict(mode='yolo', text='Check fixture'), kind)
            self.assertIn('权限', result['error']['message'])

    @unittest.skipUnless(sys.platform=='darwin', 'ZCode guarded uses the macOS file sandbox')
    def test_zcode_guarded_still_asks_for_mandatory_single_use_approval(self):
        f = self.prepare('zcode')
        f.server.question_decision = 'deny'
        f.server.tool_selector = lambda body: (
            ('Bash', {'command':'rm -rf -- ./natsum-absent-fixture-dir',
                      'description':'Check approval on a nonexistent temporary path'}, None)
            if body.get('tools') and not f.server.tool_sequence else None)
        self.turn('workspace-write')
        request, = [b for path, b in f.server.calls if path=='/native/question']
        self.assertEqual({o['id'] for o in request['questions'][0]['options']}, {'allow_once', 'deny'})
        self.assertFalse(any(e['kind']=='tool' and e.get('state')=='succeeded' for e in self.frames))

    def test_pi_tool_list_reloads_without_losing_its_session(self):
        f = self.prepare('pi')
        self.assertIn('write', self.turn('danger-full-access'))
        tools = self.turn('read-only')
        self.assertIn('read', tools)
        self.assertFalse({'write', 'edit', 'bash'} & tools)
        target = f.work/'restored.txt'
        f.server.tool_selector = lambda body: (
            ('write', {'path':str(target), 'content':'restored'}, None)
            if body.get('tools') and not f.server.tool_sequence else None)
        self.assertTrue({'bash', 'edit', 'write'} <= self.turn('workspace-write'))
        self.assertEqual(target.read_text(), 'restored')

    def test_dsh_minimal_rejects_plan_before_opening_a_session(self):
        self.prepare('dsh', preset='minimal')
        self.turn('danger-full-access', plan=True, refused=True)
        self.assertTrue(any(e['kind']=='error' and '极简' in e['message'] for e in self.frames))

    def test_dsh_sandbox_approval_cannot_exceed_the_session_permission(self):
        f = self.prepare('dsh')
        f.server.question_decision = 'allowed-once'
        for permission, plan, requested in [('read-only', False, 'workspace-write'),
                                             ('danger-full-access', True, 'workspace-write'),
                                             ('workspace-write', False, 'danger-full-access')]:
            def peer(body):
                if not body.get('tools'):
                    return
                if not f.server.tool_sequence:
                    return 'bash', {'command': 'printf test > ephemeral-fixture.txt',
                                    'description': 'Create an isolated fixture',
                                    'sandbox_permissions': requested,
                                    'justification': 'Verify on a disposable file only'}, None
                if f.server.tool_sequence == 1:
                    return 'bash', {'command': 'pwd', 'description': 'Read the workspace path'}, None
            f.server.tool_selector = peer
            self.turn(permission, plan)
            self.assertFalse((f.work/'ephemeral-fixture.txt').exists())
            self.assertFalse(any(p == '/native/question' for p, _ in f.server.calls))
            self.assertEqual([e['state'] for e in self.frames if e['kind'] == 'tool'
                              and e['state'] != 'running'], ['failed', 'succeeded'])

    def test_dsh_read_only_then_plan_then_workspace_on_one_ledger(self):
        f = self.prepare('dsh')
        f.server.question_decision = 'allowed-once'
        for i, (permission, plan, write) in enumerate([
                ('danger-full-access', False, True), ('read-only', False, False),
                ('danger-full-access', True, False), ('workspace-write', False, True)]):
            target = f.work / f'proof-{i}.txt'
            f.server.tool_selector = lambda body: (
                ('write', {'file_path': str(target), 'content': 'owned'}, None)
                if body.get('tools') and not f.server.tool_sequence else None)
            self.turn(permission, plan)
            self.assertEqual(target.exists(), write)
            if write:
                self.assertEqual(target.read_text(), 'owned')


if __name__ == '__main__':
    unittest.main()
