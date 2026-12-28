"""Loop diagnostics using an isolated profile and no model requests."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

ENTRY = Path(__file__).resolve().parents[1] / 'backend/natsum-loop/main.py'
bridge = runpy.run_path(str(ENTRY))
from host_platform import lock_exclusive


class RuntimeDisconnect(unittest.TestCase):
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
