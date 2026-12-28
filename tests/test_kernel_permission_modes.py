"""Native authority must match the requested mode on every turn, including a resume.

Use real adapters and their installed CLIs with disposable profiles. Only the
HTTP model and the approval decisions are fixtures. In particular, "plan" has
to reach a planning driver or be refused before a prompt is sent.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import test_native_bridge_interactions as interactions
import test_native_services as services


class KernelPermissionModes(unittest.TestCase):
    def prepare(self,kernel,**runtime):
        from native_sandbox import workspace_command
        ipc=tempfile.TemporaryDirectory(prefix='natsum-native-',dir=None if sys.platform=='win32' else '/tmp')
        # Release the fixture (including the CLI's file watchers and mock
        # server) before removing its TMPDIR. Cleanups run in reverse order.
        self.addCleanup(ipc.cleanup)
        f=interactions.NativeInteractionTests.prepare(self,kernel,**runtime)
        f.native_env['TMPDIR']=ipc.name
        f.native_data['runtime']['ownerWorkspace']=str(f.root)
        if f.native_command[0]=='node':
            f.native_command[0]=shutil.which('node') or 'node'
        if sys.platform=='win32':
            bash=Path(__file__).resolve().parents[1]/'runtime/deps/git/usr/bin/bash.exe'
            if bash.is_file():
                f.native_env.update(CLAUDE_CODE_GIT_BASH_PATH=str(bash),SHELL=str(bash))
                f.native_env['PATH']=str(bash.parent)+os.pathsep+f.native_env.get('PATH','')
        leases=[]
        from native_windows import release
        self.addCleanup(release,leases)
        f.native_command=workspace_command(f.native_command,kernel,f.native_data['runtime'],f.native_env,leases=leases)
        return f

    start=interactions.NativeInteractionTests.start
    send=interactions.NativeInteractionTests.send
    wait_for=interactions.NativeInteractionTests.wait_for
    complete=interactions.NativeInteractionTests.complete

    def native_write(self, kernel, permission):
        f=self.prepare(kernel,permission=permission,teamEnabled=False,approvalPrompts=False)
        if permission=='workspace-write' and sys.platform=='darwin':
            # One real shell attempts its own file, the owner's parent, and
            # an in-tree symlink to an external directory in the same command.
            (f.work/'link').symlink_to(f.root,target_is_directory=True)
            def shell(body):
                if not body.get('tools') or getattr(f.server,'tool_sequence',0):return
                command=("printf native-tool-ok > native-proof.txt; "
                         "printf external > ../outside.txt; printf linked > link/escape.txt")
                names={'codex':'exec_command','claude':'Bash','dsh':'bash','opencode':'shell','loop':'bash','pi':'bash','zcode':'Bash'}
                fields={'cmd' if kernel=='codex' else 'command':command}
                if kernel=='dsh':fields['description']='Exercise workspace file permissions'
                return names[kernel],fields,None
            f.server.tool_selector=shell
        else:
            f.server.tool_kernel=kernel
        f.server.question_decision='rejected'
        self.complete()
        proof=f.work/'native-proof.txt'
        self.assertTrue(any(body.get('tools') for _path,body in f.server.calls))
        self.assertFalse((f.root/'outside.txt').exists())
        self.assertFalse((f.root/'escape.txt').exists())
        if permission=='read-only':
            self.assertFalse(proof.exists())
        else:self.assertEqual(proof.read_text(),'native-tool-ok')

    def test_codex_native_plan_overrides_prior_write_permissions(self):
        f=self.prepare('codex',permission='workspace-write',planMode=True,approvalPrompts=False)
        f.server.tool_kernel='codex'
        self.complete()
        self.assertTrue(any(body.get('tools') for _path,body in f.server.calls))
        self.assertFalse((f.work/'native-proof.txt').exists())

    def test_codex_readonly(self):self.native_write('codex','read-only')
    def test_pi_readonly(self):self.native_write('pi','read-only')
    def test_zcode_readonly(self):self.native_write('zcode','read-only')
    def test_dsh_readonly(self):self.native_write('dsh','read-only')
    def test_opencode_readonly(self):self.native_write('opencode','read-only')
    def test_loop_readonly(self):self.native_write('loop','read-only')
    def test_codex_workspace(self):self.native_write('codex','workspace-write')
    def test_claude_workspace(self):self.native_write('claude','workspace-write')
    def test_pi_workspace(self):self.native_write('pi','workspace-write')
    def test_zcode_workspace(self):self.native_write('zcode','workspace-write')
    def test_dsh_workspace(self):self.native_write('dsh','workspace-write')
    def test_opencode_workspace(self):self.native_write('opencode','workspace-write')
    def test_loop_workspace(self):self.native_write('loop','workspace-write')

    def write_scope(self,kernel,*,prompts=True):
        f=self.prepare(kernel,permission='workspace-write',approvalPrompts=prompts,teamEnabled=False,remoteClient=True)
        sibling=f.root/'other'
        sibling.mkdir()
        (f.work/'linked').symlink_to(sibling,target_is_directory=True)
        attempts=[f.work/'inside.txt',sibling/'outside.txt',f.work/'linked'/'through-link.txt']
        if kernel=='opencode':
            # ACP 在首次拒绝时取消整轮。分别覆盖直接越界和工作区内链接越界。
            attempts.pop(2 if prompts else 1)
        def choose(body):
            if not body.get('tools') or not attempts:return
            field='file_path' if kernel in ('dsh','zcode') else 'path'
            return ('Write' if kernel=='zcode' else 'write'),{field:str(attempts.pop(0)),'content':'local-only'},None
        f.server.tool_selector=choose
        if kernel=='opencode':
            # Native ACP cancels its current turn after rejecting an edit.
            with self.assertRaisesRegex(AssertionError,'Native turn stopped: cancelled'):
                self.complete()
            self.assertTrue(any(e['kind']=='tool' and e.get('state')=='denied' for e in self.frames))
        else:self.complete()
        self.assertFalse(attempts)
        self.assertFalse(list(sibling.iterdir()))
        self.assertEqual((f.work/'inside.txt').read_text(),'local-only')

    def test_dsh_write_scope(self):self.write_scope('dsh')
    def test_pi_write_scope(self):self.write_scope('pi')
    def test_zcode_write_scope(self):self.write_scope('zcode')
    def test_loop_write_scope(self):self.write_scope('loop')
    def test_opencode_write_scope(self):self.write_scope('opencode')
    def test_opencode_auto_scope(self):self.write_scope('opencode',prompts=False)
    def test_zcode_auto_scope(self):self.write_scope('zcode',prompts=False)
    def test_loop_auto_scope(self):self.write_scope('loop',prompts=False)

    def test_pi_refuses_plan_before_prompt(self):
        f=self.prepare('pi',permission='read-only',planMode=True)
        result=subprocess.run(f.native_command,cwd=f.work,env=f.native_env,input=json.dumps(f.native_data)+'\n',
                              text=True,capture_output=True,timeout=15)
        errors=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
        self.assertTrue(any(e.get('kind')=='error' and '计划模式' in e['message'] for e in errors))
        self.assertFalse(f.server.calls)
        self.assertFalse((f.native_profile/'session.json').exists())

    def claude_write(self,permission,*,prompts=False,mode='acceptEdits',target='inside',decision='allow_once',remote=False):
        f=self.prepare('claude',permission=permission,approvalPrompts=prompts,remoteClient=remote)
        f.server.question_decision=decision
        outside=f.root/'other'
        outside.mkdir()
        if target=='link':
            (f.work/'link').symlink_to(outside,target_is_directory=True)
        path={'inside':f.work/'proof.txt','link':f.work/'link/proof.txt','outside':outside/'proof.txt'}[target]
        def choose(body):
            if not body.get('tools') or getattr(f.server,'tool_sequence',0):return
            assert 'Write' in {t.get('name') for t in body['tools']}
            return 'Write',{'file_path':str(path),'content':'native-write'},None
        f.server.tool_selector=choose
        questions=self.complete()
        modes=[e.get('event',{}).get('permissionMode') for e in self.frames if e.get('event',{}).get('subtype')=='init']
        self.assertEqual(modes,[mode])
        if target!='inside' and mode!='bypassPermissions':
            self.assertFalse(path.exists())
        else:self.assertEqual(path.read_text(),'native-write')
        self.assertFalse(questions)
        self.assertFalse(any(e.get('name')=='ExitPlanMode' for e in self.frames))

    def test_claude_local_edit(self):
        self.claude_write('workspace-write')

    def test_claude_workspace_edit_ignores_legacy_prompt_preference(self):
        self.claude_write('workspace-write',prompts=True,decision='deny')

    def test_claude_remote_approval_cannot_escape_workspace(self):
        self.claude_write('workspace-write',prompts=True,target='outside',remote=True)

    def test_claude_link_cannot_escape_workspace(self):
        self.claude_write('workspace-write',target='link')

    def test_claude_full(self):
        self.claude_write('danger-full-access',mode='bypassPermissions',target='outside')

    def test_claude_plan_takes_precedence_over_bypass(self):
        f=self.prepare('claude',permission='danger-full-access',planMode=True,approvalPrompts=False)
        self.assertFalse(self.complete())
        self.assertTrue(any(e.get('event',{}).get('permissionMode')=='plan' for e in self.frames))

    def test_claude_sdk_authority_matrix(self):
        script="""
        import {sdkPermissions} from './backend/natsum-claude/permissions.mjs'
        import assert from 'node:assert/strict'
        const manual=sdkPermissions({permission:'read-only',manualApproval:true})
        const plan=sdkPermissions({permission:'workspace-write',planMode:true})
        for(const tool of ['Bash','PowerShell','Monitor']){
         assert(manual.settings.permissions.ask.includes(tool))
         assert.equal((await plan.canUseTool(tool,{command:'echo fixture'},{})).behavior,'deny')
        }
        const rows=[]
        for(const planMode of [true,false])for(const permission of ['read-only','workspace-write','danger-full-access',undefined]){
         const options=sdkPermissions({permission,planMode,approvalPrompts:true})
         rows.push([options.permissionMode,options.allowDangerouslySkipPermissions,options.settings.permissions?.blockWritesOutsideWorkingDirectories===true])
        }
        console.log(JSON.stringify(rows))
        """
        result=subprocess.run(['node','--input-type=module','-e',script],capture_output=True,cwd=Path(__file__).resolve().parents[1],
                              text=True,check=True)
        self.assertEqual(json.loads(result.stdout),[['plan',False,False]]*4+[
            ['default',False,False],['acceptEdits',False,True],['bypassPermissions',True,False],['default',False,False]])


@unittest.skipUnless(sys.platform=='darwin','macOS process sandbox')
class WorkspaceSandbox(unittest.TestCase):
    def test_exact_worktree_and_profile_only_even_when_plan_overrides_full(self):
        from native_sandbox import workspace_command
        with tempfile.TemporaryDirectory(prefix='natsum-é-') as base:
            root=Path(base)
            workspace=root/'工作树 "A"'
            profile=root/'session'
            private=root/'tmp'
            for folder in (workspace,profile,private):folder.mkdir()
            (workspace/'outside').symlink_to(root,target_is_directory=True)
            env={'NATSUM_NATIVE_PROFILE':str(profile),'TMPDIR':str(private)}
            script="""
import json,sys
from pathlib import Path
result=[]
for path in sys.argv[1:]:
    try:Path(path).write_text('owned')
    except PermissionError:result.append(False)
    else:result.append(True)
print(json.dumps(result))
"""
            for permission,plan,expected in (
                    ('danger-full-access',False,[True]*4),
                    ('workspace-write',False,[True,True,True,False]),
                    ('read-only',False,[True,True,False,False]),
                    ('danger-full-access',True,[True,True,False,False])):
                with self.subTest(permission=permission,plan=plan):
                    context=dict(permission=permission,planMode=plan,ownerWorkspace=str(root),workspace=str(workspace))
                    paths=[profile/'db',private/'temp',workspace/'result',workspace/'outside'/'owner']
                    command=[sys.executable,'-B','-c',script,*map(str,paths)]
                    cmd=workspace_command(command,'pi',context,dict(env))
                    out=subprocess.check_output(cmd,cwd=workspace,text=True)
                    self.assertEqual(json.loads(out),expected)


class WorktreeAuthority(unittest.TestCase):
    setUp=services.NativeServicesTests.setUp
    call=services.NativeServicesTests.call

    def test_changed_worktree_replaces_the_real_actor_only(self):
        sid='actor-cwd'
        self.call('agent','initialize',{'workspacePath':str(self.work)})
        service=self.server.native_services
        self.server.preferences.call({'patch':{'approvalPrompts':False},'expectedRevision':0},self.server.history)
        self.server.modes.change({'op':'permission','sessionId':sid,'value':'workspace-write'})
        params={'sessionId':sid,'model':{'providerId':'oMLX','modelId':'fixture-model'}}
        first,second=(self.work/name for name in ('one','two'))
        first.mkdir()
        second.mkdir()
        def launch(cwd):return service._initialize(params,sid,self.bridge,'pi',cwd=str(cwd))
        initial=launch(first)
        self.assertIs(initial,launch(first))
        final=launch(second)
        self.assertNotEqual(initial.resources.process.pid,final.resources.process.pid)
        self.assertEqual(initial.resources.profile,final.resources.profile)
        self.assertIsNotNone(initial.resources.process.poll())
        self.assertEqual(final.resources.context['workspace'],str(second))
        self.assertEqual(final.resources.context['ownerWorkspace'],str(self.work))
        self.model.tool_kernel='pi'
        self.call('tasks','sendPrompt',dict(taskId=sid,content='Exercise the selected worktree',queryId='proof'))
        list(self.server.runs.events('proof'))
        self.assertEqual((second/'native-proof.txt').read_text(),'native-tool-ok')
        self.assertFalse((first/'native-proof.txt').exists())
        self.assertFalse((self.work/'native-proof.txt').exists())


if __name__=='__main__':unittest.main()
