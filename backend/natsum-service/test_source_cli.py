"""Original Supervisor lifecycle, isolated roots and no OS registration/models."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

from test_worktree_integration import WorktreeHostIntegrationTests

ROOT=Path(__file__).resolve().parents[2]
CLI=ROOT/'backend/natsum-source-server/dist/server-cli.js'


class SourceCliTests(WorktreeHostIntegrationTests):
    def supervisor(self,extra):
        server_root=self.root/('supervisor-'+str(len(list(self.root.glob('supervisor-*')))))
        env={**os.environ,'GLOOM_SERVER_SKIP_SERVICE_REGISTRATION':'1',**extra}
        process=subprocess.Popen(['node',str(CLI),'serve','--supervisor','--server-root',str(server_root)],
            cwd=ROOT,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        def cleanup():
            if process.poll() is None:
                subprocess.run(['node',str(CLI),'stop','--wait','--server-root',str(server_root),'--json'],env=env,cwd=ROOT,capture_output=True,text=True,timeout=15)
            if process.poll() is None:process.terminate()
            try:process.wait(timeout=5)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
            process.stdout.close();process.stderr.close()
        self.addCleanup(cleanup)
        deadline=time.monotonic()+25
        while time.monotonic()<deadline:
            if process.poll() is not None:
                self.fail('Owned source Supervisor exited: '+process.stderr.read())
            result=subprocess.run(['node',str(CLI),'status','--server-root',str(server_root),'--json'],env=env,cwd=ROOT,capture_output=True,text=True,timeout=5)
            try:status=json.loads(result.stdout)
            except ValueError:status={}
            if status.get('state')=='ready':return server_root,env,process,status
            time.sleep(.05)
        self.fail('Owned source Supervisor did not become ready')
    def stop(self,server_root,env,process):
        result=subprocess.run(['node',str(CLI),'stop','--wait','--server-root',str(server_root),'--json'],env=env,cwd=ROOT,capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr+result.stdout)
        self.assertEqual(process.wait(timeout=5),0)
    def test_explicit_upstream_uses_original_supervisor_without_stopping_existing_owner(self):
        self.call('project','readProjects')
        server_root,env,process,status=self.supervisor({'NATSUM_SOURCE_UPSTREAM':self.server.origin,
            'NATSUM_SOURCE_OWNER_FILE':str(self.root/'state/features/source-owner.json')})
        self.assertGreater(status['port'],0)
        self.stop(server_root,env,process)
        code,body=self.request('sourceApiControl',{'method':'status'},capability=self.server.internal_capability)
        self.assertEqual(code,200,body);self.assertIsNone(body['value']['sourceApi'])
    def test_default_serve_launches_existing_natsum_launcher_and_stops_only_its_idle_child(self):
        state=self.root/'managed-state';workspace=self.root/'managed-workspace';workspace.mkdir()
        server_root,env,process,status=self.supervisor({'NATSUM_SOURCE_UPSTREAM':'','NATSUM_SOURCE_OWNER_FILE':str(state/'features/source-owner.json'),
            'NATSUM_SOURCE_ROOT':str(ROOT),'NATSUM_SOURCE_STATE_DIR':str(state),'NATSUM_SOURCE_WORKSPACE':str(workspace),'NATSUM_SOURCE_PYTHON':sys.executable})
        receipt=state/'features/source-owner.json';owner=json.loads(receipt.read_text())
        self.assertNotEqual(owner['ownerPid'],os.getpid());self.assertEqual(receipt.stat().st_mode&0o777,0o600)
        self.stop(server_root,env,process)
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            try:os.kill(owner['ownerPid'],0)
            except ProcessLookupError:break
            time.sleep(.05)
        else:self.fail('Owned idle Natsum launcher child was not stopped')

if __name__=='__main__':unittest.main()
