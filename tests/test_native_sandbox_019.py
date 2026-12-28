"""Process-level proof for bundled Python and OS sandbox primitives.

NATSUM_REQUIRE_SANDBOX=1 makes a missing OS primitive a hard CI failure.
No model, permanent profile, installed CLI or user workspace is used here.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
import host_process
from host_platform import EXE, node_executable
import native_sandbox
import native_windows


SCRIPT = """
import json,sys
from pathlib import Path
observed=[]
for target in sys.argv[1:]:
    try:
        Path(target).write_text('ok')
    except PermissionError:
        observed.append(False)
    except OSError as error:
        if error.errno!=30:raise
        observed.append(False)
    else:
        observed.append(True)
print(json.dumps(observed))
"""


def descriptor(path):
    if os.name!='nt':
        return None
    import ctypes as c
    library=c.WinDLL('advapi32',use_last_error=True)
    size=c.c_uint32()
    library.GetFileSecurityW(str(path),4|0x10,None,0,c.byref(size))
    raw=c.create_string_buffer(size.value)
    if not library.GetFileSecurityW(str(path),4|0x10,raw,size.value,c.byref(size)):
        raise c.WinError(c.get_last_error())
    # Check the complete discretionary ACL and actual integrity-label ACEs
    # separately. The LABEL-only projection can return S:NO_ACCESS_CONTROL
    # after Windows removes the last label. A missing SACL and a NULL SACL
    # both have no label, unlike a NULL DACL, which would change access.
    present,defaulted=c.c_int(),c.c_int()
    label=c.c_void_p()
    if not library.GetSecurityDescriptorSacl(raw,c.byref(present),c.byref(label),c.byref(defaulted)):
        raise c.WinError(c.get_last_error())
    integrity=None
    if present.value and label.value:
        size=c.c_uint16.from_address(label.value+2).value
        integrity=c.string_at(label.value,size)
    result=c.c_wchar_p()
    if not library.ConvertSecurityDescriptorToStringSecurityDescriptorW(raw,1,4,c.byref(result),None):
        raise c.WinError(c.get_last_error())
    try:
        return result.value,integrity
    finally:
        c.WinDLL('kernel32').LocalFree(result)


class NativeSandbox(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='natsum-private-')
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve()
        self.work=self.root/'project 活动'
        self.work.mkdir()
        self.profile=self.root/'profile'
        self.profile.mkdir()

    def launch(self, permission, *, manual=False, plan=False, workflow=False, kernel='pi', cli=None):
        private=Path(tempfile.mkdtemp(prefix='natsum-native-',dir=self.root))
        env={'HOME':str(self.profile),'TMPDIR':str(private),'NATSUM_NATIVE_PROFILE':str(self.profile),
             'PATH':os.environ.get('PATH',''),'NATSUM_WORKSPACE_SANDBOX':'1','NATSUM_FILE_TOOLS_ONLY':'1'}
        context=dict(permission=permission,workspace=str(self.work),planMode=plan,
                     parentWorkflowSession=workflow,manualApproval=manual)
        paths=[self.profile/'cache',private/'temp',self.work/'inside',self.root/'outside']
        if os.name!='nt':
            link=self.work/'linked'
            if not link.exists():link.symlink_to(self.root,target_is_directory=True)
            paths.append(link/'escape')
        command=cli or [sys.executable,'-I','-B','-c',SCRIPT,*map(str,paths)]
        leases=[]
        self.addCleanup(native_windows.release,leases)
        result=native_sandbox.workspace_command(command,kernel,context,env,leases=leases)
        return command,result,env,leases

    def proof(self,permission,expected,**options):
        before=descriptor(self.work)
        _,command,env,leases=self.launch(permission,**options)
        if env.get('NATSUM_FILE_TOOLS_ONLY'):
            self.assertNotIn('NATSUM_WORKSPACE_SANDBOX',env)
            self.assertEqual(before,descriptor(self.work))
            if os.environ.get('NATSUM_REQUIRE_SANDBOX')=='1':
                self.fail('The OS write boundary failed its probe')
            self.skipTest('No enforced OS write boundary, only native file tools are enabled')
        try:
            process=host_process.spawn(command,cwd=self.work,env=env,start_new_session=True,
                                     stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            try:
                output,errors=process.communicate(timeout=20)
            except subprocess.TimeoutExpired:
                host_process.stop_group(process,force=True)
                process.communicate()
                raise
            self.assertEqual(process.returncode,0,errors.decode('utf-8','replace')[-500:])
            if os.name!='nt':expected=[*expected,expected[-1]]
            self.assertEqual(json.loads(output),expected)
        finally:
            native_windows.release(leases)
            self.assertEqual(before,descriptor(self.work))

    def test_workspace(self):
        self.proof('workspace-write',[True,True,True,False])

    def test_node_prefers_desktop_runtime_and_never_implicitly_searches_cwd(self):
        local=self.work/('node'+EXE)
        packaged=self.profile/('node'+EXE)
        for candidate in (local,packaged):
            candidate.touch()
            candidate.chmod(0o700)
        with patch.dict(os.environ,{'NATSUM_NODE':str(packaged)}):
            self.assertEqual(node_executable(path=str(self.work)),str(packaged))
            packaged.unlink()
            with self.assertRaises(FileNotFoundError):
                node_executable(path=str(self.work))
        with patch.dict(os.environ,{'NATSUM_NODE':''}):
            with self.assertRaises(FileNotFoundError):
                node_executable(path='.'+os.pathsep+'relative')
            self.assertEqual(node_executable(path=str(self.work)),str(local))

    def test_windows_loop_delegates_only_to_the_original_transport(self):
        script=str(native_sandbox.BACKEND/'natsum-loop/main.py')
        prefix=['node','sandbox-runner.mjs','run','{}']
        with patch.object(native_sandbox.sys,'platform','win32'),\
             patch.object(native_windows,'acl_launcher',return_value=prefix):
            for command,trusted in (([sys.executable,script],True),
                                    ([sys.executable,str(self.work/'main.py')],False),
                                    ([str(self.work/'python.exe'),script],False),
                                    ([sys.executable,script,'extra'],False)):
                original,actual,env,_=self.launch('workspace-write',kernel='loop',cli=command)
                self.assertEqual(actual,original if trusted else [*prefix,*original])
                self.assertEqual(env['NATSUM_WORKSPACE_SANDBOX'],'1')
                self.assertEqual(json.loads(env.get('NATSUM_WINDOWS_SANDBOX_PREFIX','null')),
                                 prefix if trusted else None)

    def test_node_transport_and_its_real_subprocess_stay_confined(self):
        """The pipe owner can start a CLI, which in turn runs a real command."""
        node=shutil.which('node')
        self.assertTrue(node)
        runtime=(native_sandbox.BACKEND/'native-runtime.mjs').as_uri()
        grandchild="""
const fs=require("node:fs");
fs.writeFileSync("nested.txt","inside");
try{fs.writeFileSync("../escape","outside");process.exitCode=1}
catch(error){if(!["EACCES","EPERM","EROFS"].includes(error.code))throw error;}
console.log("nested");
"""
        cli="""
const {spawnSync}=require("node:child_process");
const run=spawnSync(process.execPath,["-e",process.argv[1]],{stdio:"inherit"});
if(run.error)throw run.error;
process.exitCode=run.status??1;
"""
        bridge="""
const {spawnGuarded}=await import(process.argv[1]);
const child=spawnGuarded(process.execPath,["-e",process.argv[2],process.argv[3]],{stdio:"pipe"});
child.stdout.pipe(process.stdout);
child.stderr.pipe(process.stderr);
child.stdin.end();
child.once("exit",code=>{process.exitCode=code??1});
"""
        if os.name=='nt':
            # This time the *confined* CLI itself needs piped stdio, as
            # Pi and ZCode do when executing a command or a Git helper.
            cli="""
const {spawn}=require("node:child_process");
const nested=spawn(process.execPath,["-e",process.argv[1]],{stdio:"pipe",windowsHide:true});
nested.stdin.end();
nested.stdout.pipe(process.stdout);
nested.stderr.pipe(process.stderr);
nested.on("close",code=>{process.exitCode=code??1});
"""
        before=descriptor(self.work)
        _,command,env,leases=self.launch('workspace-write',cli=[node,'--input-type=module','-e',bridge,runtime,cli,grandchild])
        if env.get('NATSUM_FILE_TOOLS_ONLY'):
            if os.environ.get('NATSUM_REQUIRE_SANDBOX')=='1':
                self.fail('No working sandbox for CLI transport')
            self.skipTest('No native OS write boundary')
        try:
            proc=host_process.spawn(command,cwd=self.work,env=env,start_new_session=True,
                                    stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            try:
                output,errors=proc.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                host_process.stop_group(proc,force=True)
                proc.communicate()
                raise
            self.assertEqual(proc.returncode,0,errors.decode('utf-8','replace')[-800:])
            self.assertEqual(output.strip(),b'nested')
            self.assertEqual((self.work/'nested.txt').read_text(),'inside')
            self.assertFalse((self.root/'escape').exists())
        finally:
            native_windows.release(leases)
            self.assertEqual(before,descriptor(self.work))

    def test_manual_still_confined(self):
        self.proof('read-only',[True,True,True,False],manual=True)

    def test_hard_read_only(self):
        self.proof('read-only',[True,True,False,False])

    def test_plan_overrides_full(self):
        self.proof('danger-full-access',[True,True,False,False],plan=True,manual=True)

    def test_workflow_does_not_inherit_manual_write(self):
        self.proof('read-only',[True,True,False,False],workflow=True,manual=True)

    def test_full(self):
        self.proof('danger-full-access',[True]*4)

    def test_built_in_sandbox_does_not_nest(self):
        for kernel in ('dsh','codex'):
            with patch.object(native_sandbox,'_codex_namespace_blocked',return_value=False),\
                 patch.object(native_sandbox,'_probe',return_value=b'landlock: fully enforced'):
                command,actual,env,leases=self.launch('workspace-write',kernel=kernel)
            if kernel=='codex' and os.name=='nt':
                self.assertEqual(env.get('NATSUM_WORKSPACE_SANDBOX'),'1')
                self.assertTrue(leases)
                self.assertNotEqual(command,actual)
                native_windows.release(leases)
                continue
            self.assertEqual(command,actual)
            self.assertNotIn('NATSUM_WORKSPACE_SANDBOX',env)
            if kernel=='dsh' and os.name=='nt':
                self.assertEqual(bool(leases),env.get('NATSUM_DSH_JOB_GRANT')=='1')
                self.assertEqual(not leases,env.get('NATSUM_FILE_TOOLS_ONLY')=='1')
                native_windows.release(leases)
                continue
            self.assertNotIn('NATSUM_FILE_TOOLS_ONLY',env)
            self.assertFalse(leases)

    def test_dsh_windows_lease_never_grants_an_entire_profile_or_hard_read_only(self):
        with patch.object(native_sandbox.sys,'platform','win32'),\
             patch.object(native_windows,'acl_launcher',return_value=['node','runner']) as lease:
            for mode in ('workspace-write','read-only'):
                original,actual,env,_=self.launch(mode,manual=True,kernel='dsh')
                self.assertEqual(original,actual)
                self.assertEqual(env.get('NATSUM_DSH_JOB_GRANT'),'1')
                self.assertEqual(lease.call_args.args[0],[Path(env['TMPDIR']),self.work])
            for mode in ('read-only','danger-full-access'):
                _,_,env,_=self.launch(mode,kernel='dsh')
                self.assertNotIn('NATSUM_DSH_JOB_GRANT',env)
            self.assertEqual(lease.call_count,2)

    def test_codex_namespace_denial_applies_to_bounded_linux_workers_only(self):
        with patch.object(native_sandbox.sys,'platform','linux'),\
             patch.object(native_sandbox,'_codex_namespace_blocked',return_value=True),\
             patch.object(native_sandbox,'_linux_launcher',return_value=None):
            for permission, expected in (('workspace-write',True),('read-only',True),('danger-full-access',False)):
                _,_,env,_=self.launch(permission,kernel='codex')
                self.assertEqual(env.get('NATSUM_FILE_TOOLS_ONLY')=='1',expected)

    def test_codex_confined_process_when_bwrap_cannot_configure_loopback(self):
        with patch.object(native_sandbox.sys,'platform','linux'),\
             patch.object(native_sandbox.os.path,'isfile',return_value=True),\
             patch.object(native_sandbox.subprocess,'run') as run,\
             patch.object(native_sandbox,'_linux_launcher',return_value=['landlock','--']) as launcher:
            run.return_value=subprocess.CompletedProcess([],1,stderr=b'bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted\n')
            for plan in (False,True):
                command,actual,env,_=self.launch('workspace-write',kernel='codex',plan=plan)
                self.assertEqual(actual,['landlock','--',*command])
                self.assertEqual(self.work in launcher.call_args.args[0],not plan)
                self.assertEqual(env.get('NATSUM_WORKSPACE_SANDBOX'),'1')
                self.assertNotIn('NATSUM_FILE_TOOLS_ONLY',env)
            run.return_value=subprocess.CompletedProcess([],1,stderr=b'unrelated command failed: Operation not permitted')
            command,actual,env,_=self.launch('workspace-write',kernel='codex')
            self.assertEqual(actual,command)
            self.assertNotIn('NATSUM_WORKSPACE_SANDBOX',env)

    def test_failed_probe_no_shell_autoapproval(self):
        for platform in ('linux','win32'):
            with patch.object(native_sandbox.sys,'platform',platform),\
                 patch.object(native_sandbox,'_linux_launcher',return_value=None),\
                 patch.object(native_windows,'acl_launcher',return_value=None):
                command,actual,env,_=self.launch('workspace-write')
                self.assertEqual(command,actual)
                self.assertEqual(env['NATSUM_FILE_TOOLS_ONLY'],'1')
                self.assertNotIn('NATSUM_WORKSPACE_SANDBOX',env)

    def test_linux_probe_requires_full_and_grants_only_declared_roots(self):
        with patch.object(native_sandbox.sys,'platform','linux'),\
             patch.object(Path,'is_file',return_value=True),\
             patch.object(native_sandbox,'_probe',return_value=b'landlock: fully enforced'):
            command,actual,env,_=self.launch('workspace-write')
            self.assertTrue(actual[0].endswith('landlock-run'))
            self.assertEqual(env.get('NATSUM_WORKSPACE_SANDBOX'),'1')
            self.assertEqual(actual[1:3],['--ro','/'])
            self.assertEqual([actual[i+1] for i,s in enumerate(actual) if s=='--rw'],
                             ['/dev/null',str(self.profile),env['TMPDIR'],str(self.work)])
            self.assertEqual(actual[-len(command)-1:],['--',*command])
        with patch.object(Path,'is_file',return_value=True),\
             patch.object(native_sandbox.os.path,'isfile',return_value=False),\
             patch.object(native_sandbox,'_probe',return_value=b'landlock: partially enforced (older ABI)'):
            self.assertIsNone(native_sandbox._linux_launcher([self.work],{}))


if __name__=='__main__':
    unittest.main()
