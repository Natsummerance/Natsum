"""Real automatic routing, plan review, queued replay and file edit in a disposable workspace."""
import json
import os
from pathlib import Path
import subprocess
import unittest

from service import Workspace
import test_native_services as fixtures


class AutoPlan(unittest.TestCase):
    setUp = fixtures.NativeServicesTests.setUp
    call = fixtures.NativeServicesTests.call

    def test_legacy_prompt_explicit_auto_uses_this_turn_and_restores_requested_executor(self):
        sid='native-auto'
        scope={'workspacePath':str(self.work),'sessionId':sid}
        rules=[dict(provider='oMLX',model='fixture-model',task=kind,executor=executor)
               for kind,executor in [('plan','zcode'),('coding','zcode'),('chat','pi')]]
        self.server.preferences.call({'patch':{'routeRules':rules},'expectedRevision':0},self.server.history)
        self.call('session','createSession',{**scope,'model':{'providerId':'oMLX','modelId':'fixture-model'}},executor='pi')
        def prompt(identifier,text):
            ack=self.call('tasks','sendPrompt',{'workspacePath':str(self.work),'taskId':sid,
                'queryId':identifier,'content':text},executor='auto')
            self.assertEqual(ack['status'],'accepted')
            list(self.server.runs.events(identifier))
            turn=self.server.history.call({'op':'load','sessionId':sid})['turns'][-1]
            self.assertEqual(turn['state'],'completedSuccess')
            return turn['executor'],turn.get('requestedExecutor')
        self.server.modes.change({'op':'plan','sessionId':sid,'active':True})
        self.assertEqual(prompt('plan-explicit','Inspect the fixture'),('zcode','auto'))
        self.server.modes.change({'op':'plan','sessionId':sid,'active':False})
        self.assertEqual(prompt('auto-talk','Talk about the fixture'),('pi','auto'))
        self.assertEqual(prompt('auto-code','Inspect python fixture'),('zcode','auto'))

    def test_dsh_preset_survives_automatic_mode_changes_and_manual_switches(self):
        from native_services import NativeServices
        services=NativeServices(self.server)
        self.addCleanup(services.close)
        rules=[dict(provider='oMLX',model='fixture-model',task=kind,executor='dsh') for kind in ('plan','chat')]
        self.server.preferences.call({'patch':{'routeRules':rules},'expectedRevision':0},self.server.history)
        selection={'providerId':'oMLX','modelId':'fixture-model'}
        for preset in ('standard','ptc','minimal','cordis'):
            with self.subTest(preset=preset):
                sid='fixture-'+preset
                def change(op,**params):
                    return self.server.modes.change(dict(op=op,sessionId=sid,**params))
                change('permission',value='workspace-write')
                change('preset',value=preset)
                self.server.modes.lock_preset(sid,preset)
                change('plan',active=True)
                def choose(executor):
                    request,active,_,_=services._prepare({'model':selection},sid,self.bridge,executor)
                    try:
                        ctx=active.runtime_context
                        if active.executor=='dsh':self.server.modes.check_preset(sid,ctx['preset'])
                        return active.executor,ctx['preset'],ctx['planMode'],ctx['permission']
                    finally:self.bridge.finish(request,active)
                self.assertEqual(choose('auto'),('zcode','standard',True,'read-only') if preset=='minimal'
                                 else ('dsh',preset,True,'read-only'))
                self.assertEqual(choose('pi'),('pi','standard',False,'read-only'))
                self.assertEqual(choose('codex'),('codex','standard',True,'read-only'))
                change('plan',active=False)
                self.assertEqual(choose('auto'),('dsh',preset,False,'workspace-write'))
                self.assertEqual(change('get')['preset'],preset)
                self.assertEqual(self.server.modes.check_preset(sid,preset),preset)
        self.assertFalse(self.model.calls)

    def test_automatic_plan_review_queue_and_implementation(self):
        root = fixtures.ROOT
        self.server.frontend = Workspace(str(Path(os.getenv('NATSUM_PROJECT_DIST', root/'frontend/gloom-app/natsum-web-dist'))))
        self.addCleanup(self.server.frontend.close)
        models = self.bridge.models()
        self.bridge.models = lambda: [dict(m, name='Auto model', efforts=['high'], defaultEffort='high') for m in models]
        # A Pi pin on plan is deliberately incompatible. Auto must pick an eligible engine.
        self.server.preferences.call({'patch':{'defaultPermission':'workspace-write','approvalPrompts':False,
            'routeRules':[dict(provider='oMLX',model='fixture-model',task=task,executor=kernel)
                          for task,kernel in [('plan','pi'),('chat','pi'),('coding','zcode')]]},
            'expectedRevision':0},self.server.history)
        target = self.work/'auto-plan.txt'
        phases = ['AUTO-FIRST', 'AUTO-QUEUED', 'AUTO-ORDINARY', 'AUTO-IMPLEMENT']
        offered = {}
        def phase(body):
            content=json.dumps(body)
            return next((key for key in reversed(phases) if key in content),None)
        def selector(body):
            key=phase(body)
            if not key or not body.get('tools') or key in offered:return None
            offered[key]={t.get('function',t)['name'] for t in body['tools']}
            if key=='AUTO-FIRST' and 'ExitPlanMode' in offered[key]:
                return 'ExitPlanMode',{'plan':'# Automatic fixture\n\n1. Inspect the fixture.'},None
            if key=='AUTO-IMPLEMENT':
                if 'Write' in offered[key]:
                    return 'Write',{'file_path':str(target),'content':'implementation proof'},None
                if 'Bash' in offered[key]:
                    return 'Bash',{'command':"printf 'implementation proof' > auto-plan.txt"},None
        self.model.tool_selector=selector
        self.model.response_for=lambda body:'done '+str(phase(body))
        result=subprocess.run(['node',str(root/'tests/auto-plan-browser.cjs'),json.dumps(dict(origin=self.server.origin))],
                              capture_output=True, text=True, timeout=140)
        self.assertEqual(result.returncode,0,(result.stderr[-1200:],[(k,sorted(v & {'Write','ExitPlanMode','Bash'})) for k,v in offered.items()]))
        for key in phases[:2]:
            self.assertIn('ExitPlanMode',offered[key])
            self.assertFalse({'Write','Edit','Bash'} & offered[key])
        self.assertEqual(target.read_text(),'implementation proof')
        session=json.loads(result.stdout.strip())
        turns=self.server.history.call({'op':'load','sessionId':session['sid']})['turns']
        self.assertEqual([t['executor'] for t in turns],['zcode','zcode','pi','zcode'])
        self.assertEqual([t['requestedExecutor'] for t in turns],['auto']*4)
        self.assertTrue(all(t['state']=='completedSuccess' for t in turns))
        mode=self.server.modes.change({'op':'get','sessionId':session['sid']})
        self.assertFalse(mode['plan']['active'])
        self.assertEqual(mode['permissions']['currentValue'],'workspace-write')

