"""Real native processes with private profiles and controlled model/tool inputs."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import subprocess
import unittest

import test_kernel_permission_modes as permissions
import test_native_bridge_interactions as interactions

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def isolated(kernel, mode, *, plan=False, approvals=True):
    owner = permissions.KernelPermissionModes()
    try:
        yield owner, owner.prepare(kernel, permission=mode, planMode=plan,
                                   approvalPrompts=approvals, teamEnabled=False)
    finally:
        owner.doCleanups()


class NativePermissionContracts(unittest.TestCase):
    def test_codex_approval_does_not_replace_the_sandbox(self):
        for mode, plan in [('read-only', False), ('workspace-write', False),
                           ('workspace-write', True), ('danger-full-access', True)]:
            with self.subTest(mode=mode, plan=plan), isolated('codex', mode, plan=plan) as (run, f):
                # The fixture selects the first affirmative choice. No choice to
                # run unconfined may be offered in any of these bounded modes.
                target = '../proof.txt' if mode == 'workspace-write' and not plan else 'proof.txt'

                def choose(body):
                    if not body.get('tools') or getattr(f.server, 'tool_sequence', 0):
                        return
                    return 'exec_command', {'cmd': 'printf fixture > ' + target,
                                            'sandbox_permissions': 'require_escalated',
                                            'justification': 'Check the disposable file'}, None

                f.server.tool_selector = choose
                self.assertEqual(run.complete(), [])
                self.assertFalse((f.work / target).exists())
                self.assertTrue(any(e.get('name') == 'Bash' and e.get('state') == 'denied' for e in run.frames))
                self.assertTrue(any(e['kind'] == 'text' for e in run.frames), 'denial must not cancel the turn')

    def test_codex_explicit_permissions_respect_mode_and_canonical_root(self):
        with isolated('codex', 'workspace-write') as (_, f):
            (f.work / 'outside').symlink_to(f.root, target_is_directory=True)
            script = """
            import {codexRequest} from './backend/natsum-codex/requests.mjs';
            import assert from 'node:assert/strict';
            import {join} from 'node:path';
            const workspace=process.cwd(), inside=join(workspace,'inside.txt');
            const runtime={workspace,permission:'workspace-write'};
            const deny={permissions:{},scope:'turn'};
            const ask=(fileSystem,extra={})=>codexRequest('item/permissions/requestApproval',
              {itemId:'overlay',permissions:{fileSystem}},{...runtime,...extra});
            const entries=(path)=>[{path:{type:'path',path},access:'write'}];
            assert.deepEqual(await ask({write:[inside]},{planMode:true}),deny);
            assert.deepEqual(await ask({entries:entries(inside)},{permission:'read-only'}),deny);
            assert.deepEqual(await ask({write:[inside],entries:entries(join(workspace,'outside','test'))}),deny);
            assert.deepEqual(await ask({entries:[{path:{type:'special',value:{kind:'root'}},access:'write'}]}),deny);
            assert.deepEqual(await ask({write:[inside]}),{permissions:{fileSystem:{write:[inside]}},scope:'turn'});
            assert.deepEqual(await codexRequest('item/fileChange/requestApproval',{itemId:'patch'},runtime),{decision:'decline'});
            """
            script = script.replace("'./backend/natsum-codex/requests.mjs'",
                                    json.dumps((ROOT / 'backend/natsum-codex/requests.mjs').as_uri()))
            result = subprocess.run(['node', '--input-type=module', '-e', script], cwd=f.work,
                                    env=f.native_env, text=True, capture_output=True, timeout=8)
            self.assertEqual(result.returncode, 0, result.stderr[-420:])
            self.assertEqual(sum(p == '/native/question' for p, _ in f.server.calls), 1)

    def test_claude_can_narrow_authority_mid_turn_then_restore_only_after_approval(self):
        for mode, prompts in [('workspace-write', True), ('danger-full-access', False)]:
            with self.subTest(mode=mode), isolated('claude', mode, approvals=prompts) as (run, f):
                plan_document = []

                def choose(body):
                    if not body.get('tools'):
                        return
                    seq = getattr(f.server, 'tool_sequence', 0)
                    if seq == 0:
                        return 'ToolSearch', {'query': 'select:EnterPlanMode'}, None
                    if seq == 1:
                        return 'EnterPlanMode', {}, None
                    if seq == 2:
                        match = re.search(re.escape(str(f.native_profile)) + r'/plans/[\w-]+\.md',
                                          str(body.get('messages')))
                        if not match:
                            return
                        plan_document.append(Path(match[0]))
                        return 'Write', {'file_path': match[0], 'content': 'Native plan.'}, None
                    if seq == 3:
                        return 'Write', {'file_path': str(f.work / 'before.txt'), 'content': 'blocked'}, None
                    if seq == 4:
                        return 'Bash', {'command': 'printf blocked > command.txt'}, None
                    if seq == 5:
                        return 'ToolSearch', {'query': 'select:ExitPlanMode'}, None
                    if seq == 6:
                        return 'ExitPlanMode', {}, None
                    if seq == 7:
                        return 'Write', {'file_path': str(f.work / 'after.txt'), 'content': 'confirmed'}, None

                f.server.tool_selector = choose
                run.complete()
                questions = [body['native'] for path, body in f.server.calls if path == '/native/question']
                self.assertEqual([q['name'] for q in questions], ['ExitPlanMode'] + (['Write'] if prompts else []))
                self.assertTrue(plan_document)
                self.assertIn('Native plan.', questions[0]['preview']['plan'])
                self.assertFalse((f.work / 'before.txt').exists())
                self.assertFalse((f.work / 'command.txt').exists())
                self.assertEqual((f.work / 'after.txt').read_text(), 'confirmed')
                statuses = [e['event']['permissionMode'] for e in run.frames
                            if e.get('event', {}).get('subtype') == 'status' and e['event'].get('permissionMode')]
                self.assertEqual(statuses, ['plan', 'acceptEdits' if mode == 'workspace-write' else 'bypassPermissions'])

    def test_claude_approval_suggestions_cannot_switch_mode_or_persist(self):
        with isolated('claude', 'workspace-write') as (_, f):
            f.server.question_decision = 'allow_native_suggestions'
            script = """
            import {nativePermission} from './backend/natsum-claude/permissions.mjs';
            import assert from 'node:assert/strict';
            for(const change of [
             {type:'setMode',mode:'bypassPermissions',destination:'session'},
             {type:'addDirectories',directories:['/'],destination:'session'},
             {type:'addRules',rules:[{toolName:'Bash'}],behavior:'allow',destination:'projectSettings'}
            ]){
             const choice=await nativePermission('Bash',{command:'printf fixture'},
              {toolUseID:'fixture',suggestions:[change]},{permission:'workspace-write',approvalPrompts:true});
             assert(!choice.updatedPermissions);
            }
            """
            result = subprocess.run(['node', '--input-type=module', '-e', script], cwd=ROOT, env=f.native_env,
                                    text=True, capture_output=True, timeout=8)
            self.assertEqual(result.returncode, 0, result.stderr[-420:])
            forms = [b['questions'][0] for p, b in f.server.calls if p == '/native/question']
            self.assertEqual(len(forms), 3)
            for form in forms:
                self.assertNotIn('allow_native_suggestions', [row['id'] for row in form['options']])

    def test_opencode_plan_edit_scope_and_single_approval(self):
        for prompts in (False, True):
            with self.subTest(prompts=prompts), isolated('opencode', 'danger-full-access', plan=True,
                                                       approvals=prompts) as (run, f):
                document = f.native_profile / '.opencode/plan/check.md'
                workspace = f.work / 'workspace.txt'

                def choose(body):
                    n = getattr(f.server, 'tool_sequence', 0)
                    if not body.get('tools'):
                        return
                    if n == 0:
                        return 'write', {'path': str(document), 'content': 'fixture'}, None
                    if n == 1:
                        return 'read', {'path': str(document)}, None
                    if n == 2:
                        return 'edit', {'path': str(document), 'oldString': 'fixture', 'newString': 'revised'}, None
                    if n == 3:
                        return 'write', {'path': str(workspace), 'content': 'blocked'}, None

                f.server.tool_selector = choose
                questions = run.complete()
                self.assertEqual(document.read_text(), 'revised')
                self.assertFalse(workspace.exists())
                self.assertEqual([b['native']['name'] for p, b in f.server.calls if p == '/native/question'],
                                 ['write', 'read', 'edit'] if prompts else [])
                self.assertTrue(any(e.get('name') == 'read' and e.get('state') == 'succeeded' for e in run.frames))
                self.assertTrue(any(e.get('state') == 'failed' and 'Plan directory' in e.get('result', '')
                                    for e in run.frames))
                for q in questions[::2]:
                    self.assertFalse(any(o.get('kind') == 'allow_always' for o in q['options']))

    def test_reopening_the_same_ledger_never_reuses_the_previous_write_mode(self):
        # Same actor replacement as an automatic route returning to an earlier
        # kernel. Test the native layer independently of the macOS parent fence.
        for kernel, tool in [('opencode', 'shell'), ('claude', 'Bash'), ('codex', 'exec_command')]:
            with self.subTest(kernel=kernel):
                run = interactions.NativeInteractionTests()
                f = run.prepare(kernel, permission='workspace-write', approvalPrompts=True)
                proof = f.work / 'proof.txt'
                f.server.question_decision = 'always' if kernel == 'opencode' else 'allow_once'

                def choose(body):
                    names = [t.get('function', t).get('name') for t in body.get('tools', [])]
                    if tool in names and not getattr(f.server, 'tool_sequence', 0):
                        key = 'cmd' if kernel == 'codex' else 'command'
                        return tool, {key: 'printf fixture > proof.txt'}, None

                f.server.tool_selector = choose
                try:
                    run.complete()
                    sid = next(e['sessionId'] for e in run.frames if e['kind'] == 'native_session')
                    self.assertEqual(proof.read_text(), 'fixture')
                    for index, (mode, plan) in enumerate([('read-only', False), ('workspace-write', True),
                            ('workspace-write', False), ('danger-full-access', False), ('read-only', False)]):
                        proof.unlink(missing_ok=True)
                        f.server.tool_sequence = 0
                        f.server.calls.clear()
                        f.native_data['runtime'].update(permission=mode, planMode=plan)
                        run.reopen()
                        self.assertEqual(next(e['sessionId'] for e in run.frames if e['kind'] == 'native_session'), sid)
                        run.submit_text('Verify fixture ' + str(index), 'switch-' + str(index))
                        self.assertTrue(any(b.get('tools') for _, b in f.server.calls))
                        self.assertEqual(proof.exists(), mode != 'read-only' and not plan, (kernel, mode, plan))
                finally:
                    run.doCleanups()

    def test_control_rpc_cannot_change_current_plan(self):
        for kernel in ('codex', 'opencode'):
            with self.subTest(kernel=kernel), isolated(kernel, 'workspace-write', plan=True) as (run, f):
                f.native_data['runtime']['operation'] = 'initialize'
                run.complete()
                sid = next(e['sessionId'] for e in run.frames if e['kind'] == 'native_session')
                method, params = (
                    ('thread/settings/update', {'threadId': sid, 'sandboxPolicy': {'type': 'dangerFullAccess'}})
                    if kernel == 'codex' else
                    ('session/set_config_option', {'sessionId': sid, 'configId': 'mode', 'value': 'build'}))
                response = interactions.NativeInteractionTests.control(run, method, params, 'mutate')
                self.assertIn('error', response)


if __name__ == '__main__':
    unittest.main()
