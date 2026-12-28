"""Process-level proof for bundled Python and OS sandbox primitives.

NATSUM_REQUIRE_SANDBOX=1 makes a missing OS primitive a hard CI failure.
No model, permanent profile, installed CLI or user workspace is used here.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
import host_process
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
    result=c.c_wchar_p()
    if not library.ConvertSecurityDescriptorToStringSecurityDescriptorW(raw,1,4|0x10,c.byref(result),None):
        raise c.WinError(c.get_last_error())
    try:
        return result.value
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

    def launch(self, permission, *, manual=False, plan=False, workflow=False, kernel='pi'):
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
        command=[sys.executable,'-I','-B','-c',SCRIPT,*map(str,paths)]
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
            command,actual,env,leases=self.launch('workspace-write',kernel=kernel)
            self.assertEqual(command,actual)
            self.assertNotIn('NATSUM_FILE_TOOLS_ONLY',env)
            self.assertNotIn('NATSUM_WORKSPACE_SANDBOX',env)
            self.assertFalse(leases)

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
