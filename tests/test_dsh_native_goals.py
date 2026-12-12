"""Original round-goal driver and native API; every step is a local mock call."""
import sys
import time
from pathlib import Path
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend/natsum-service'),str(ROOT/'tests')]
import test_dsh_native_adoption as fixture
from runs import Runs

class NativeDshGoals(unittest.TestCase):
    setUp=fixture.DshNativeAdoption.setUp
    call=fixture.DshNativeAdoption.call
    remote=fixture.DshNativeAdoption.remote
    wait_run=fixture.DshNativeAdoption.wait_run
    def test_original_goal_driver_two_rounds_join_actual_terminal_commit(self):
        catalog=self.remote('describe',{});sid=catalog['nativeSessionId']
        methods={row['namespace']+'/'+row['method'] for row in catalog['methods']}
        self.assertIn('goals/create',methods);self.assertIn('goals/get',methods)
        original=Runs._call;delayed=[]
        def write(store,op,**fields):
            if op=='settle' and not delayed:delayed.append(True);time.sleep(.25)
            return original(store,op,**fields)
        with patch.object(Runs,'_call',write):
            result=self.remote('invoke',{'namespace':'goals','method':'create','args':{'agentId':sid,
                'request':{'objective':'Complete the two-round neutral fixture.','maxGoalRounds':2}}})
            self.assertTrue(result['ok'],result)
            rows=self.wait_run(2)
        self.assertEqual({row['state'] for row in rows},{'completedSuccess'},rows)
        self.assertEqual(len(self.model.calls),2,self.model.calls)
        # The DSH driver updates its goal after the second turn commits to Runs.
        # Wait for that separate acknowledgement, rejecting unexpected phases immediately.
        deadline=time.monotonic()+5
        while True:
            goal=self.remote('invoke',{'namespace':'goals','method':'get','args':{'agentId':sid}})
            self.assertTrue(goal['ok'],goal)
            if goal['value']['phase']!='active' or time.monotonic()>=deadline:break
            self.assertLessEqual(goal['value']['roundsStarted'],2)
            time.sleep(.05)
        self.assertEqual(len(self.model.calls),2,self.model.calls)
        self.assertEqual(goal['value']['roundsStarted'],2)
        self.assertEqual(goal['value']['maxGoalRounds'],2)
        self.assertIn(goal['value']['phase'],['blocked','paused'])
        self.assertEqual(len(self.server.history.call({'op':'load','sessionId':'adoption-fixture'})['turns']),2)
        self.assertTrue(delayed)
        self.assertEqual(self.remote('invoke',{'namespace':'goals','method':'clear','args':{'agentId':sid,
            'ref':{'id':goal['value']['id'],'revision':goal['value']['revision']}}})['ok'],True)

if __name__=='__main__':unittest.main()
