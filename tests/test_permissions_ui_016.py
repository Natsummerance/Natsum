"""Exercise the built composer against an isolated Natsum host and local Claude SDK."""
import json
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import unittest

import test_native_services as fixtures
from service import Workspace


class KernelPermissionsUI016(unittest.TestCase):
    sid = 'native-permission-isolated'

    def setUp(self):
        fixtures.NativeServicesTests.setUp(self)
        dist = os.getenv('NATSUM_PROJECT_DIST', fixtures.ROOT / 'frontend/gloom-app/natsum-web-dist')
        self.server.frontend = Workspace(str(Path(dist).resolve()))
        self.addCleanup(self.server.frontend.close)
        models = self.bridge.models()
        self.bridge.models = lambda: [dict(m, name='Fixture model', efforts=['high'], defaultEffort='high')
                                      for m in models]
        now = int(time.time() * 1000) - 30000
        self.server.history.call(dict(op='append', sessionId=self.sid, expectedTurnCount=0, turn=dict(
            id='seed', text='Original', answer='Mode selector fixture', reasoning='', model='fixture-model',
            provider='oMLX', effort='high', executor='claude', requestedExecutor='claude',
            state='completedSuccess', started=now, ended=now + 10)))
        self.entered, self.exited = threading.Event(), threading.Event()

    def _browser(self, mobile, controlled=False):
        payload = dict(origin=self.server.origin, sid=self.sid, mobile=mobile, controlledClaude=controlled)
        cmd = ['node', 'tests/permissions-ui-016.cjs', json.dumps(payload)]
        lines = []
        with subprocess.Popen(cmd, cwd=fixtures.ROOT, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True) as proc:
            def read():
                for line in proc.stdout:
                    lines.append(line)
                    if line.strip() == 'observed enter':
                        self.entered.set()
                    elif line.strip() == 'observed exit':
                        self.exited.set()

            reader = threading.Thread(target=read, daemon=True)
            reader.start()
            try:
                proc.wait(timeout=120)
            finally:
                if proc.poll() is None:
                    proc.kill()
                self.entered.set()
                self.exited.set()
                reader.join(3)
        self.assertEqual(proc.returncode, 0, ''.join(lines)[-1500:])
        if controlled:
            initial = re.search(r'^initial revision (\d+)$', ''.join(lines), re.MULTILINE)
            self.assertIsNotNone(initial)
            return int(initial[1])
        self.assertFalse(self.model.calls)
        self.assertFalse(self.model.auxiliary_calls)

    def test_desktop(self):
        self._browser(mobile=False)

    def test_pocket_layout(self):
        self._browser(mobile=True)

    def _plan_reconnect(self, mobile):
        self.server.preferences.call({'patch': {
            'defaultPermission': 'workspace-write', 'approvalPrompts': False,
            'routeRules': [dict(provider='oMLX', model='fixture-model', task=task, executor='claude')
                           for task in ('chat', 'plan', 'coding')]}, 'expectedRevision': 0}, self.server.history)

        # Drive actual tool calls. Hold the loopback model at each transition until both
        # pages see the active turn, so a final history refresh cannot mask stale UI.
        before, after = self.work / 'before.txt', self.work / 'after.txt'

        def choose(body):
            if not body.get('tools'):
                return
            seq = getattr(self.model, 'tool_sequence', 0)
            if seq == 0:
                return 'ToolSearch', {'query': 'select:EnterPlanMode'}, None
            if seq == 1:
                return 'EnterPlanMode', {}, None
            if seq == 2:
                if not self.entered.wait(44):
                    return
                match = re.search(re.escape(str(self.server.data_root)) + r'[/\w.-]+/plans/[\w-]+\.md',
                                  str(body.get('messages')))
                if match and Path(match[0]).resolve().is_relative_to(Path(self.server.data_root).resolve()):
                    return 'Write', {'file_path': match[0], 'content': 'Native plan.'}, None
            if seq == 3:
                return 'Write', {'file_path': str(before), 'content': 'forbidden'}, None
            if seq == 4:
                return 'ToolSearch', {'query': 'select:ExitPlanMode'}, None
            if seq == 5:
                return 'ExitPlanMode', {}, None
            if seq == 6 and self.exited.wait(37):
                return 'Write', {'file_path': str(after), 'content': 'confirmed'}, None

        self.model.tool_selector = choose
        self.model.response_for = lambda body: 'controlled session complete'
        revision = self._browser(mobile=mobile, controlled=True)
        self.assertEqual(self.model.tool_sequence, 7)
        self.assertFalse(before.exists())
        self.assertEqual(after.read_text(), 'confirmed')
        turn = self.server.history.call(dict(op='load', sessionId=self.sid))['turns'][-1]
        expected = dict(executor='claude', requestedExecutor='auto', state='completedSuccess',
                        modeRevision=revision + 2, permission='workspace-write', planActive=False)
        self.assertEqual({k: turn.get(k) for k in expected}, expected)

    def test_desktop_claude_plan_reconnect(self):
        self._plan_reconnect(mobile=False)

    def test_pocket_claude_plan_reconnect(self):
        self._plan_reconnect(mobile=True)
