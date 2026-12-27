"""Native mode selectors against an isolated HTTP session with no inference."""
import json
import os
import subprocess
import time
import unittest
from pathlib import Path

from service import Workspace
import test_native_services as fixtures


class KernelModeUI(unittest.TestCase):
    setUp = fixtures.NativeServicesTests.setUp
    call = fixtures.NativeServicesTests.call

    def test_kernel_bound_permissions_and_plan(self):
        root = fixtures.ROOT
        self.server.frontend = Workspace(str(Path(os.getenv('NATSUM_PROJECT_DIST', root/'frontend/gloom-app/natsum-web-dist'))))
        self.addCleanup(self.server.frontend.close)
        models = self.bridge.models()
        self.bridge.models = lambda: [dict(item, name='Fixture model', efforts=['high'], defaultEffort='high') for item in models]
        sid = 'kernel-mode-isolated'
        now = int(time.time()*1000) - 20000
        self.server.history.call(dict(op='append', sessionId=sid, expectedTurnCount=0,
            turn=dict(id='seed', text='Initial', answer='Mode selector fixture', reasoning='',
                      model='fixture-model', provider='oMLX', effort='high', executor='claude',
                      requestedExecutor='claude', state='completedSuccess', started=now, ended=now+10)))
        proc = subprocess.run(['node', str(root/'tests/kernel-mode-ui.cjs'),
            json.dumps(dict(origin=self.server.origin, sid=sid))], text=True, capture_output=True, timeout=115)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1700:])
        self.assertFalse(self.model.calls)
        print(proc.stdout.strip())
