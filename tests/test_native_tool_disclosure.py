"""Drive real Pi reads and Gloom's live and replayed tool rows on a local HTTP fixture."""
import json
import os
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import patch

from service import Workspace
import test_native_services as fixtures


class NativeDisclosure(unittest.TestCase):
    def test_native_batch_disclosure(self):
        fixtures.NativeServicesTests.setUp(self)
        root = fixtures.ROOT
        web = Path(os.getenv('NATSUM_PROJECT_DIST', root / 'frontend/gloom-app/natsum-web-dist'))
        self.server.frontend = Workspace(str(web))
        self.addCleanup(self.server.frontend.close)
        home = Path(self.temp.name) / 'profile'
        home.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'),
                                     NATSUM_DATA_ROOT=self.server.data_root, CODEX_HOME=str(home / '.codex')))
        original = self.bridge.models()
        self.bridge.models = lambda: [{**m, 'name': 'Disclosure test', 'efforts': ['high'],
                                       'defaultEffort': 'high'} for m in original]
        paths = ('one.txt', 'two.txt', 'three.txt')
        for i, file in enumerate(paths):
            (self.work / file).write_text(f'disclosure-{i}')

        def select(body):
            # Pause at deterministic model boundaries while the browser checks
            # the live native group. The model fixture never reads the files.
            index = getattr(self.model, 'tool_sequence', 0)
            if index >= 2:
                flag = 'continue' if index == 2 else 'finish'
                (self.work / f'{flag}.ready').touch()
                timeout = time.monotonic() + 40
                while not (self.work / flag).exists() and time.monotonic() < timeout:
                    time.sleep(0.05)
            if index < len(paths):
                return 'read', {'path': paths[index]}, None

        self.model.tool_selector = select
        self.model.response_for = lambda _: 'All three files read.'
        now = int(time.time() * 1000) - 60000

        def seed(session, answer, tools, *, executor='pi', requested='pi'):
            turn = dict(id='seed-' + session, text='Test ' + session, answer=answer, reasoning='',
                        model='fixture-model', provider='oMLX', effort='high', executor=executor, requestedExecutor=requested,
                        state='completedSuccess', started=now, ended=now + 12000, tools=tools)
            self.server.history.call(dict(op='append', sessionId=session, expectedTurnCount=0, turn=turn))

        def action(name, key, failed=False):
            return dict(id=key, name=name, input={'path': 'sample.txt'},
                        result='Fixture failure' if failed else 'Completed ' + key,
                        state='failed' if failed else 'succeeded')

        seed('live', 'Start a batch', [])
        seed('tools', 'Plugin results', [action('mcp__acme-docs__query_status', 'a'),
                                        action('mcp__acme.docs__transform', 'b'),
                                        action('external:format', 'c')])
        seed('failed', 'Partial result', [action('read_file', 'd'), action('exec_command', 'e', True)])
        seed('plan', 'Plan ready', [action('read_file', 'f'), action('read_file', 'g'),
                                    {**action('ExitPlanMode', 'plan-card'), 'input': {'plan': '# Read project'}}])
        seed('auto', 'Automatic routing', [
            {**action('read_file', 'r1'), 'input': {'path': 'a.txt'}},
            {**action('Read', 'r2'), 'input': {'file_path': './a.txt'}},
            {**action('readFile', 'r3'), 'input': {'filePath': 'b.txt'}},
            {**action('read', 'r4'), 'input': {'path': 'c.txt'}},
            {**action('edit_file', 'w1'), 'input': {'path': 'a.txt', 'old_string': 'a', 'new_string': 'A'}},
            {**action('write_file', 'w2'), 'input': {'file_path': 'b.txt', 'content': 'B'}},
        ], executor='codex', requested='auto')
        seed('incomplete', 'Partial output', [
            action('read_file', 'read-bad', True),
            {**action('edit_file', 'edit-cancelled'), 'state': 'cancelled'},
            {**action('exec_command', 'run-open'), 'input': {'cmd': 'pwd'}, 'state': 'running', 'result': ''},
        ])
        options = dict(origin=self.server.origin, work=str(self.work), report=os.getenv('NATSUM_PROJECT_REPORT'))
        try:
            proc = subprocess.run(['node', str(root / 'tests/native-tool-disclosure.cjs'), json.dumps(options)],
                                  capture_output=True, text=True, timeout=105)
        finally:
            for name in ('continue', 'finish'):
                (self.work / name).touch()
        self.assertEqual(proc.returncode, 0, proc.stderr[-2800:])
        result = json.loads(proc.stdout)
        turns = self.server.history.call(dict(op='load', sessionId='live'))['turns']
        self.assertEqual(len(turns), 2)
        last = turns[-1]
        self.assertEqual(last['executor'], 'pi')
        self.assertEqual(last['state'], 'completedSuccess')
        self.assertEqual([tool['state'] for tool in last['tools']], ['succeeded'] * 3)
        for i, tool in enumerate(last['tools']):
            self.assertIn(f'disclosure-{i}', tool['result'])
        self.assertEqual(self.model.tool_sequence, 3)
        print(json.dumps(result, ensure_ascii=False))
