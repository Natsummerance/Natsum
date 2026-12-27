"""Run the real mobile composer and mode service on a disposable local session."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend/natsum-service'))
import test_permissions_ui_016 as ui
from modes import Modes
from omlx import ModelError
from runs import Runs


class PocketKernelSwitch(unittest.TestCase):
    sid = 'pocket-kernel-switch-seed'
    setUp = ui.KernelPermissionsUI016.setUp

    def test_touch_switches_reload_and_desktop_plan(self):
        now = int(time.time() * 1000) - 30000
        sid = 'pocket-kernel-switch'
        self.server.history.call(dict(op='append', sessionId=sid, expectedTurnCount=0, turn=dict(
            id='proof', text='test', answer='Pocket kernel fixture', reasoning='', model='fixture-model',
            provider='oMLX', effort='high', executor='pi', requestedExecutor='pi',
            state='completedSuccess', started=now, ended=now+1)))
        before = self.server.preferences.call({}, self.server.history)['values'].get('defaultPermission')
        args = json.dumps(dict(origin=self.server.origin, sid=sid))
        subprocess.run(['node', 'tests/pocket-kernel-switch.cjs', args], cwd=ui.fixtures.ROOT,
                       env=dict(os.environ, TMPDIR=self.temp.name), check=True, timeout=180)
        self.assertEqual(before, self.server.preferences.call({}, self.server.history)['values'].get('defaultPermission'))
        state = self.server.modes.change(dict(op='get', sessionId=sid))
        self.assertFalse(state['plan']['active'])
        self.assertEqual(state['permissions']['effectiveValue'], 'read-only')
        self.assertFalse(self.model.calls)
        self.assertFalse(self.model.auxiliary_calls)

    def test_plan_selector_is_bound_to_same_activation_and_revision(self):
        def change(op='get', **kwargs):
            return self.server.modes.change(dict(op=op, sessionId=self.sid, **kwargs))
        change('permission', value='workspace-write')
        ready = change('plan', active=True, executor='claude')
        rev = ready['revision']
        plan = self.server.modes.queue_plan(self.sid)
        self.assertTrue(plan[0] and plan[1])
        self.assertNotIn('planActivation', ready)
        self.assertEqual(ready['planExecutor'], 'claude')
        for params in ({}, dict(executor='codex'), dict(expectedRevision=rev), dict(expectedRevision=True, executor='codex'),
                       dict(expectedRevision=rev, executor='pi'), dict(expectedRevision=rev, executor='unknown')):
            with self.assertRaises(ModelError):
                change('selectPlanExecutor', **params)
            self.assertEqual(change(), ready)
        switched = change('selectPlanExecutor', executor='codex', expectedRevision=rev)
        self.assertEqual(switched['revision'], rev+1)
        self.assertEqual(switched['planExecutor'], 'codex')
        self.assertEqual(switched['permissions'], ready['permissions'])
        self.assertEqual(self.server.modes.queue_plan(self.sid), plan)
        self.assertEqual(change('selectPlanExecutor', executor='codex', expectedRevision=rev+1), switched)
        with self.assertRaises(ModelError) as stale:
            change('selectPlanExecutor', executor='auto', expectedRevision=rev)
        self.assertEqual(stale.exception.code, 'stale_mode')
        self.server.modes = Modes(lambda: self.server.history)
        self.assertEqual(change(), switched)
        exited = change('plan', active=False, expectedRevision=rev+1)
        self.assertNotIn('planExecutor', exited)
        self.assertEqual(exited['permissions']['effectiveValue'], 'workspace-write')
        with self.assertRaises(ModelError):
            change('selectPlanExecutor', executor='codex', expectedRevision=exited['revision'])
        self.assertEqual(change(), exited)

    def test_native_plan_keeps_requested_route(self):
        for requested in ('auto', 'model', 'claude'):
            sid = 'route-'+requested
            self.server.modes.change(dict(op='get', sessionId=sid))
            turn = SimpleNamespace(executor='claude', requested_executor=requested, mode_revision=0)
            owner = SimpleNamespace(server=self.server)
            Runs._sync_plan(owner, dict(active=turn,sessionId=sid,done=False),
                            dict(kind='tool',name='EnterPlanMode',state='succeeded'))
            result = self.server.modes.change(dict(op='get', sessionId=sid))
            self.assertEqual(result['planExecutor'], requested)
            self.assertTrue(result['plan']['active'])
            self.assertNotIn('planActivation', result)


if __name__ == '__main__':
    unittest.main()
