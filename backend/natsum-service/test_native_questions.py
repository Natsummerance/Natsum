"""Structured question validation and native preset locks on synthetic data."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from native_questions import Questions
from modes import Modes
from history import History
from omlx import ModelError

class NativeQuestionsTest(unittest.TestCase):
    def test_choice_ids_multi_text_cancel_and_stale(self):
        manager=Questions();events=[]
        def answer(event):
            events.append(event)
            if event['kind']!='question':return
            wrong={'id':event['id'],'requestId':'wrong','answers':{}}
            with self.assertRaises(ModelError):manager.respond(wrong)
            payload={'id':event['id'],'requestId':'test-request','answers':{'choice':['native/a','native/b'],'text':'own words'}}
            with self.assertRaises(ModelError):manager.respond({**payload,'answers':{**payload['answers'],'choice':['fabricated']}})
            manager.respond(payload)
            with self.assertRaises(ModelError):manager.respond(payload)
        agent=SimpleNamespace(id='test-request',active=SimpleNamespace(cancelled=threading.Event()),emit=answer)
        result=manager.wait(agent,{'questions':[{'id':'choice','question':'Pick','multiple':True,'allowFreeText':False,'options':[{'id':'native/a','label':'A'},{'id':'native/b','label':'B'}]},{'id':'text','question':'Text','allowFreeText':True}]})
        self.assertEqual(result,{'answers':{'choice':['native/a','native/b'],'text':'own words'},'cancelled':False})
        self.assertEqual(events[-1]['kind'],'question_end');self.assertEqual(manager.pending,{})
    def test_cancel_does_not_need_answers(self):
        manager=Questions()
        agent=SimpleNamespace(id='cancel-request',active=SimpleNamespace(cancelled=threading.Event()))
        agent.emit=lambda e:manager.respond({'id':e['id'],'requestId':agent.id,'cancelled':True}) if e['kind']=='question' else None
        self.assertTrue(manager.wait(agent,{'questions':[{'id':'q','question':'Question?'}]})['cancelled'])
    def test_native_preset_lock_persists_and_cannot_be_bypassed(self):
        with tempfile.TemporaryDirectory(prefix='natsum-preset-lock-') as temp:
            root=Path(temp);workspace=root/'work';workspace.mkdir()
            history=History(str(root/'state.sqlite'),str(workspace),None)
            self.addCleanup(history.close)
            modes=Modes(lambda:history)
            self.assertIsNone(modes.check_preset('fixture','standard'))
            modes.change({'op':'preset','sessionId':'fixture','value':'ptc'})
            modes.lock_preset('fixture','ptc')
            self.assertEqual(Modes(lambda:history).check_preset('fixture','ptc'),'ptc')
            snapshot=Modes(lambda:history).change({'op':'get','sessionId':'fixture'})
            self.assertTrue(snapshot['presetLocked']);self.assertEqual(snapshot['presetLockValue'],'ptc')
            with self.assertRaises(ModelError):modes.change({'op':'preset','sessionId':'fixture','value':'minimal'})
            with self.assertRaises(ModelError):history.call({'op':'sessionPreset','sessionId':'fixture','value':'standard'})
            with self.assertRaises(ModelError):Modes(lambda:history).check_preset('fixture','cordis')

if __name__=='__main__':unittest.main()
