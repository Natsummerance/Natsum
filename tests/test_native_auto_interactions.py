"""Exercise real CLI question loops chosen by auto routing in one browser session."""
import json
import os
from pathlib import Path
import subprocess
import unittest

from native import installed
from service import Workspace
import test_native_services as fixtures


class AutomaticInteractions(unittest.TestCase):
    setUp = fixtures.NativeServicesTests.setUp

    def test_switching_kernels_and_windows(self):
        rules=[('chat','zcode','AUTO-FIRST'),('coding','claude','AUTO-SECOND python'),('office','dsh','AUTO-THIRD xlsx')]
        for _,kernel,_ in rules:
            self.assertTrue(installed(kernel),kernel)
        root=fixtures.ROOT
        dist=Path(os.getenv('NATSUM_PROJECT_DIST',root/'frontend/gloom-app/natsum-web-dist'))
        self.server.frontend=Workspace(str(dist))
        self.addCleanup(self.server.frontend.close)
        models=self.bridge.models()
        self.bridge.models=lambda:[{**m,'name':'Auto local','efforts':['high'],'defaultEffort':'high'} for m in models]
        self.server.preferences.call({'patch':{'routeRules':[
            dict(provider='oMLX',model='fixture-model',task=task,executor=kernel) for task,kernel,_ in rules]},
            'expectedRevision':0},self.server.history)
        dispatched=[]
        def latest(body):
            text=json.dumps(body)
            return next((i for i in reversed(range(len(rules))) if rules[i][2] in text),None)
        def selector(body):
            index=latest(body)
            # Deliberately ask exactly the same question twice in the same native turn.
            if index is None or dispatched.count(index)>=(2 if index==0 else 1):return
            kernel=rules[index][1]
            name='ask_user_question' if kernel=='dsh' else 'AskUserQuestion'
            offered=[tool.get('function',tool).get('name') for tool in body.get('tools',[])]
            if name not in offered:return
            dispatched.append(index)
            q=dict(question='Select one item',header='Decision',options=[
                dict(label='ChoiceA',description='First fixture option'),dict(label='ChoiceB',description='Second fixture option')])
            if kernel=='dsh':q.update(id='fixture_question',multi_select=False)
            else:q.update(multiSelect=False)
            return name,{'questions':[q]},None
        self.model.tool_selector=selector
        self.model.response_for=lambda body:'route-'+str(latest(body))+'-complete'
        options=dict(origin=self.server.origin,rules=rules,report=os.getenv('NATSUM_PROJECT_REPORT'))
        result=subprocess.run(['node',str(root/'tests/auto-interactions-browser.cjs'),json.dumps(options)],
                              text=True,capture_output=True,cwd=root,timeout=140)
        self.assertEqual(result.returncode,0,str(dispatched)+' '+result.stderr[-1800:])
        view=json.loads(result.stdout)
        self.assertEqual(dispatched,[0,0,1,2])
        rows=self.server.history.call(dict(op='load',sessionId=view['sid']))['turns']
        self.assertEqual([r['id'] for r in rows],view['ids'])
        self.assertEqual([r['executor'] for r in rows],[x[1] for x in rules])
        for i,row in enumerate(rows):
            self.assertEqual(row['requestedExecutor'],'auto')
            self.assertEqual(row['state'],'completedSuccess')
            self.assertIn('route-'+str(i)+'-complete',row['answer'])
            self.assertEqual([e['kind'] for e in self.server.runs.rows[row['id']]['frames']
                              if e['kind'].startswith('question')],['question','question_end']*(2 if i==0 else 1))


if __name__=='__main__':
    unittest.main()
