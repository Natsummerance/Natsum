"""Exercise the real Gloom stop control, native worker and durable run state."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import unittest
from unittest.mock import patch

from omlx import ModelError
from runs import Runs
from service import Handler, Workspace
import test_sandbox_native_ui as fixtures


class StopUI(unittest.TestCase):
    setUp = fixtures.SandboxRendererTests.setUp

    def _composer(self,workflow=False,slow=False):
        web=Path(os.getenv('NATSUM_PROJECT_DIST',fixtures.ROOT/'frontend/gloom-app/natsum-web-dist'))
        self.server.frontend=Workspace(str(web))
        self.addCleanup(self.server.frontend.close)
        kernel=os.getenv('NATSUM_GOAL_KERNEL','')
        if not self.live:
            models=self.bridge.models()
            self.bridge.models=lambda:[{**m,'name':'Local fixture','efforts':['high'],'defaultEffort':'high'} for m in models]
            gate=threading.Event()
            self.addCleanup(gate.set)
            def deferred(body):
                gate.wait(65)
                return 'finished'
            self.model.response_for=deferred
            self.model.tool_selector=None
        selected,=[m for m in self.bridge.models() if m.get('loaded') and m.get('service')=='omlx' and m['provider']=='oMLX']
        if kernel:
            rule=dict(provider='oMLX',model=selected['id'],task='workflow' if workflow else 'goal',executor=kernel)
            self.server.preferences.call({'patch':{'routeRules':[rule]},'expectedRevision':0},self.server.history)
        receipts=[]
        if slow:
            respond=Handler._response
            def delayed(handler,status,payload,*args,**kwargs):
                value=payload.get('value') if isinstance(payload,dict) else None
                if status==200 and isinstance(value,dict):
                    # Count the renderer's command, not the internal native
                    # facade's delivery of the same id to the ZCode actor.
                    if handler.api_path.endswith('/gloom') and value.get('commandId') and value.get('status')=='accepted':
                        receipts.append('command')
                        time.sleep(18)
                    if handler.api_path.endswith('/chat/cancel'):
                        receipts.append('stop')
                        time.sleep(7)
                return respond(handler,status,payload,*args,**kwargs)
            self.enterContext(patch.object(Handler,'_response',delayed))
        options={'origin':self.server.origin,'workflow':workflow,'kernel':kernel,'slow':slow}
        proc=subprocess.run(['node',str(fixtures.ROOT/'tests/goal-composer-browser.cjs'),json.dumps(options)],
                            capture_output=True,text=True,timeout=100)
        self.assertEqual(proc.returncode,0,proc.stderr[-2100:])
        result=json.loads(proc.stdout)
        record=self.server.runs.rows[result['request']]
        self.assertEqual(record['turn']['state'],'completedInterrupted',result)
        if slow:self.assertCountEqual(receipts,['command','stop'])
        if kernel:self.assertEqual(record['turn']['executor'],kernel)
        print(record['turn']['executor'],result['events'][-8:])

    def test_auto_goal_and_stop(self):
        self._composer()

    def test_late_command_and_stop_receipts(self):
        self._composer(slow=True)

    def test_inline_workflow_and_stop(self):
        self._composer(workflow=True)

    def test_owner_confirms_stop(self):
        root = fixtures.ROOT
        web = Path(os.getenv('NATSUM_PROJECT_DIST', root / 'frontend/gloom-app/natsum-web-dist'))
        self.server.frontend = Workspace(str(web))
        self.addCleanup(self.server.frontend.close)
        kernel = os.getenv('NATSUM_SANDBOX_KERNEL', 'pi')
        session = 'stop-test'
        if not self.live:
            # Keep the first real CLI request in flight at the private HTTP endpoint.
            original = self.bridge.models()
            self.bridge.models = lambda: [{**m, 'name': 'Local fixture', 'efforts': ['high'], 'defaultEffort': 'high'} for m in original]
            release = threading.Event()
            self.addCleanup(release.set)

            def reply(body):
                # Some CLI engines append a system reminder after the prompt.
                payload = json.dumps(body)
                if 'stop-owner-1' in payload and 'stop-owner-2' not in payload:
                    (self.work / 'received').touch()
                    release.wait(45)
                else:
                    time.sleep(.8)
                return 'finished-by-owner'

            self.model.response_for = reply
            cancel, consume = Runs.cancel, Runs._consume
            attempts = []

            def reject_once(owner, request_id):
                attempts.append(request_id)
                if len(attempts) == 1:
                    raise ModelError(409, 'stop_fixture', '测试拒绝停止')
                return cancel(owner, request_id)

            def delayed_settlement(owner, request_id, row, stream):
                def draining():
                    try:
                        yield from stream
                    finally:
                        if row['active'].cancelled.is_set():
                            time.sleep(1.4)
                return consume(owner, request_id, row, draining())

            self.enterContext(patch.object(Runs, 'cancel', reject_once))
            self.enterContext(patch.object(Runs, '_consume', delayed_settlement))
        loaded = [m for m in self.bridge.models() if m.get('loaded') and m.get('service') == 'omlx' and m['provider'] == 'oMLX']
        self.assertEqual(len(loaded), 1, 'One already-loaded local oMLX model is required')
        model = loaded[0]
        now = int(time.time()*1000)-30000
        seed = dict(id='seed', text='Initial', answer='Stop test fixture', reasoning='', model=model['id'],
                    provider=model['provider'], effort=model['defaultEffort'], executor=kernel, requestedExecutor=kernel,
                    state='completedSuccess', started=now, ended=now+100)
        self.server.history.call(dict(op='append',sessionId=session,expectedTurnCount=0,turn=seed))
        options = dict(origin=self.server.origin, kernel=kernel, session=session, work=str(self.work), live=self.live,
                       report=os.getenv('NATSUM_PROJECT_REPORT'))
        proc = subprocess.run(['node', str(root / 'tests/stop-browser.cjs'), json.dumps(options)], capture_output=True,
                              text=True, timeout=100)
        self.assertEqual(proc.returncode, 0, proc.stderr[-2200:])
        result = json.loads(proc.stdout)
        turns = self.server.history.call(dict(op='load',sessionId=session))['turns']
        self.assertEqual([turn['id'] for turn in turns], ['seed', *result['requests']])
        self.assertEqual(turns[1]['state'], 'completedInterrupted')
        self.assertEqual(turns[1]['executor'], kernel)
        self.assertNotIn('error', turns[1])
        if not self.live:
            self.assertEqual(attempts, [turns[1]['id'], turns[1]['id'], turns[2]['id']])
            self.assertEqual(turns[2]['state'], 'completedSuccess')
            self.assertEqual(turns[2]['answer'], 'finished-by-owner')
        print(json.dumps(dict(kernel=kernel, live=self.live, states=[t['state'] for t in turns[1:]], **result)))
