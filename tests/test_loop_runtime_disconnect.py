"""Loop diagnostics using an isolated profile and no model requests."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ENTRY = Path(__file__).resolve().parents[1] / 'backend/natsum-loop/main.py'
bridge = runpy.run_path(str(ENTRY))
from host_platform import lock_exclusive


class RuntimeDisconnect(unittest.TestCase):
    def test_confined_runtime_receives_exact_lease_only_once(self):
        with tempfile.TemporaryDirectory(prefix='loop-') as tmp, patch.dict(os.environ):
            home=Path(tmp).resolve()
            project=home/'project'
            private=home/'temp'
            project.mkdir()
            private.mkdir()
            env=dict(NATSUM_WORKSPACE_SANDBOX='1',NATSUM_NATIVE_PROFILE=str(home),TMPDIR=str(private))
            node=home/'node.exe'
            node.touch()
            node.chmod(0o700)
            os.environ['NATSUM_NODE']=str(node)
            launcher=[str(node),str(ENTRY.parents[1]/'natsum-dsh/sandbox-runner.mjs'),'run']
            lease=dict(roots=list(map(str,(home,project,private))),id=str(private))
            prefix=[*launcher,json.dumps(lease)]
            grant='NATSUM_WINDOWS_SANDBOX_PREFIX'
            read=bridge['windows_prefix']
            for bad in (None,[],[str(project/'node.exe'),*prefix[1:]],
                        [launcher[0],str(project/'runner.mjs'),*prefix[2:]],
                        [*launcher,json.dumps({**lease,'roots':lease['roots']+[str(home.parent)]})]):
                env[grant]=json.dumps(bad)
                with self.assertRaisesRegex(ValueError,'启动凭证'):
                    read(home,project,'accept-edits',env)
            env[grant]=json.dumps(prefix)
            with self.assertRaisesRegex(ValueError,'启动凭证'):
                read(home,project,'plan',env)
            env[grant]=json.dumps(prefix)
            self.assertEqual(read(home,project,'accept-edits',env),prefix)
            self.assertNotIn(grant,env)
            with self.assertRaisesRegex(ValueError,'启动凭证'):
                read(home,project,'accept-edits',env)

    def test_profile_files_cannot_overwrite_an_alias_or_expose_startup_paths(self):
        with tempfile.TemporaryDirectory(prefix='loop-') as tmp:
            home=Path(tmp).resolve()
            victim=home/'keep'
            victim.write_bytes(b'unchanged')
            for name in ('session.json','settings.json','models.json'):
                path=home/name
                os.link(victim,path)
                with self.assertRaisesRegex(ValueError,'链接'):
                    bridge['save_private'](path,{'key':'value'})
            os.link(victim,home/'session.tmp')
            bridge['save_private'](home/'another.json',{'valid':True})
            self.assertEqual(victim.read_bytes(),b'unchanged')
            message=str(bridge['startup_error']('准备运行锁',OSError(5,'secret',str(home))))
            self.assertIn('准备运行锁',message)
            self.assertNotIn('secret',message)
            self.assertNotIn(str(home),message)

    def test_early_startup_error_reports_stage_without_user_path(self):
        with tempfile.TemporaryDirectory(prefix='loop-') as tmp:
            home=Path(tmp).resolve()
            with patch.object(Path,'mkdir',side_effect=PermissionError(5,'secret',str(home))):
                with self.assertRaisesRegex(ValueError,'准备会话目录') as caught:
                    bridge['run']({'runtime':{'profile':str(home),'workspace':str(home)}})
            self.assertNotIn('secret',str(caught.exception))
            self.assertNotIn(str(home),str(caught.exception))

    @unittest.skipUnless(os.name == 'nt', 'Windows profile metadata')
    def test_metadata_creation_preserves_existing_files_and_session_directory(self):
        prepare = bridge['prepare_runtime_files']
        with tempfile.TemporaryDirectory(prefix='loop-') as tmp:
            session = Path(tmp) / 'agent'
            agent = Path(tmp) / 'guarded-loop'
            session.mkdir()
            agent.mkdir()
            prepare(agent, session)
            files = [session / 'runtime.lock', agent / 'logs/runtime.log',
                     agent / 'run/runtime.pid', agent / 'run/runtime.lock']
            for item in files:
                self.assertTrue(item.is_file())
                item.write_bytes(b'unchanged')
            prepare(agent, session)
            for item in files:
                self.assertEqual(item.read_bytes(), b'unchanged')
            self.assertFalse((agent / 'runtime.lock').exists())

    def test_native_error_is_classified_without_echoing_untrusted_output(self):
        message = bridge['runtime_failure'](
            'session/new', 'EOF', 1, b'could not open the Event Log: secret/test.db (os error 5)')
        self.assertIn('session/new', message)
        self.assertIn('事件日志', message)
        self.assertIn('OS 5', message)
        self.assertNotIn('secret', message)
        message = bridge['runtime_failure']('invalid?secret', 'EOF', 2, b'Bearer secret')
        self.assertNotIn('secret', message)

    @unittest.skipUnless(bridge['LOOP'].is_file(), 'Requires the matching packaged Loop CLI')
    def test_native_lock_and_file_checks_remain_enforced_before_first_rpc(self):
        with tempfile.TemporaryDirectory(prefix='loop-') as tmp:
            root = Path(tmp).resolve()
            home = root / '用户 profile'
            run = home / 'agent/run'
            run.parent.mkdir(parents=True, mode=0o700)
            if os.name == 'nt':
                bridge['prepare_runtime_files'](run.parent, run.parent)
            else:
                run.mkdir(mode=0o700)
            project = root / 'project'
            project.mkdir()
            env = {k: v for k,v in os.environ.items() if k.upper() in {
                'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'USERDOMAIN', 'USERNAME',
                'COMSPEC', 'PATHEXT', 'PATH', 'LANG', 'TMP', 'TEMP', 'TMPDIR'}}
            env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home/'roaming'),
                       LOCALAPPDATA=str(home/'local'), NATSUM_LOOP_SOCKET_DIR=str(root/'ipc'),
                       NATSUM_OPENAI_BASE_URL='http://127.0.0.1:1/v1',
                       NATSUM_OPENAI_API_KEY='test-only')
            data = dict(model='fixture-model', messages=[], runtime=dict(
                operation='initialize', workspace=str(project), profile=str(home)))
            def assert_failure(reason):
                result = subprocess.run([sys.executable,'-B','-X','utf8',str(ENTRY)],
                    env=env, cwd=project, timeout=20, capture_output=True,
                    input=(json.dumps(data)+'\n').encode())
                self.assertNotEqual(result.returncode, 0)
                error = json.loads(result.stdout)
                self.assertEqual(error['kind'], 'error')
                self.assertIn('initialize', error['message'])
                self.assertIn(reason, error['message'])
                self.assertNotIn('test-only', error['message'])
                self.assertNotIn(str(home), error['message'])

            with (run/'runtime.lock').open('a+') as lock:
                lock_exclusive(lock)
                assert_failure('已有运行实例')
            # Loop would truncate the pid file if the link check was lost.
            unaffected = root / 'keep.txt'
            unaffected.write_bytes(b'unchanged')
            pid = run / 'runtime.pid'
            pid.unlink(missing_ok=True)
            os.link(unaffected, pid)
            assert_failure('运行目录所有者或权限不匹配')
            self.assertEqual(unaffected.read_bytes(), b'unchanged')


if __name__ == '__main__':
    unittest.main()
