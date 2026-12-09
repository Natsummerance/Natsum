"""Native checkpoint summaries use the selected auxiliary peer, never live inference."""
import json
import subprocess
from pathlib import Path
import unittest
from tests import test_native_harness as fixtures

AUX='qwen3.5-9b-abliterated-4bit'
class NativeAuxCompaction(unittest.TestCase):
    def exercise(self,kernel,failure=False):
        f=fixtures.NativeHarness('test_'+kernel);f.setUp();self.addCleanup(f.doCleanups);f.prepare(kernel)
        f.server.aux_model=AUX
        env={**f.native_env,'NATSUM_AUX_MODEL':AUX,'NATSUM_AUX_MAX_TOKENS':'32768','NATSUM_AUX_CONTEXT_TOKENS':'2097152','NATSUM_NATIVE_DEBUG':'1'}
        if kernel=='pi':(f.native_profile/'settings.json').write_text(json.dumps({'compaction':{'keepRecentTokens':1,'reserveTokens':1024}}))
        data=f.native_data
        data['messages']=[{'role':'user','content':'Synthetic compaction fixture. '+('fixture-token '*18000)}]
        def turn():
            p=subprocess.run(f.native_command,input=json.dumps(data)+'\n',text=True,capture_output=True,cwd=f.work,env=env,timeout=65)
            events=[json.loads(line) for line in p.stdout.splitlines() if line.startswith('{')]
            if getattr(f.server,'aux_failure',False):
                self.assertEqual(p.returncode,1,(kernel,[{'kind':e.get('kind'),'method':e.get('method'),'message':e.get('message'),'update':e.get('params',{}).get('update',{}).get('_meta')} for e in events if e.get('kind')!='background'][-12:],p.stderr[-2500:]))
                self.assertTrue(any(e.get('kind')=='error' for e in events),(kernel,events[-10:]))
                self.assertFalse(any(e.get('kind')=='done' for e in events),(kernel,events[-10:]))
                return events
            self.assertEqual(p.returncode,0,(kernel,events[-8:],p.stderr[-2500:]))
            self.assertTrue(any(e.get('kind')=='done' for e in events),(kernel,events[-8:]))
            return events
        turn()
        data['messages'].extend([{'role':'assistant','content':'fixed native response'},{'role':'user','content':'Give the next fixture response.'}]);turn()
        before=len(f.server.calls);f.server.aux_failure=failure
        checkpoint_count=None
        if kernel=='pi':
            native_state=json.loads((f.native_profile/'session.json').read_text());session_path=Path(native_state['sessionFile'])
            self.assertTrue(session_path.resolve().is_relative_to(f.native_profile.resolve()))
            checkpoint_count=sum(json.loads(line).get('type')=='compaction' for line in session_path.read_text().splitlines())
        data['messages'].extend([{'role':'assistant','content':'fixed native response'},{'role':'user','content':'/compact'}]);events=turn()
        models=[body['model'] for path,body in f.server.calls[before:] if path not in ('/native/approval','/native/question') and not path.endswith('count_tokens')]
        self.assertTrue(models,(kernel,events[-10:]))
        self.assertEqual(set(models),{AUX},(kernel,models))
        calls=[body for path,body in f.server.calls[before:] if body.get('model')==AUX]
        self.assertTrue(all((b.get('max_tokens') or b.get('max_completion_tokens'))<=32768 for b in calls),(kernel,calls[-1].keys()))
        if kernel=='pi':
            after=sum(json.loads(line).get('type')=='compaction' for line in session_path.read_text().splitlines())
            self.assertEqual(after,checkpoint_count+(0 if failure else 1))
        elif kernel=='dsh':
            checkpoints=[e['params']['event'] for e in events if e.get('method')=='session.event' and e['params'].get('event',{}).get('type')=='compaction/summary']
            self.assertEqual(len(checkpoints),0 if failure else 1)
            if checkpoints:self.assertEqual(checkpoints[0]['data']['model'],AUX)
        else:
            statuses=[e.get('params',{}).get('update',{}).get('_meta',{}).get('opencode/compaction',{}).get('status') for e in events]
            self.assertIn('failed' if failure else 'completed',statuses)
            if failure:self.assertNotIn('completed',statuses)
    def test_pi(self):self.exercise('pi')
    def test_pi_failure(self):self.exercise('pi',True)
    def test_dsh_failure(self):self.exercise('dsh',True)
    def test_opencode_failure(self):self.exercise('opencode',True)
    def test_dsh(self):self.exercise('dsh')
    def test_opencode(self):self.exercise('opencode')

class PiNativeRequestBudget(unittest.TestCase):
    def exercise(self,maximum,logical,physical):
        f=fixtures.NativeHarness('test_pi');f.setUp();self.addCleanup(f.doCleanups);f.prepare('pi')
        f.native_data['max_tokens']=maximum;f.native_data['limits'].update(maxOutputTokens=maximum,contextWindow=logical,backendContextWindow=physical)
        proc=subprocess.run(f.native_command,input=json.dumps(f.native_data)+'\n',text=True,capture_output=True,cwd=f.work,env=f.native_env,timeout=30)
        self.assertEqual(proc.returncode,0,proc.stdout[-1200:])
        bodies=[body for path,body in f.server.calls if path.endswith('/chat/completions')]
        self.assertTrue(bodies)
        self.assertEqual(bodies[0].get('max_tokens') or bodies[0].get('max_completion_tokens'),maximum)
        model=json.loads((f.native_profile/'models.json').read_text())['providers']['natsum']['models'][0]
        self.assertEqual(model['contextWindow'],logical,'Compaction keeps the logical session window')
    def test_qwen4_uses_physical_request_room_without_changing_session_window(self):self.exercise(262144,262144,1048576)
    def test_flash_keeps_the_selected_pi_output_budget(self):self.exercise(129024,262144,262144)
    def test_dsh_uses_the_selected_main_context_and_output_budget(self):
        f=fixtures.NativeHarness('test_dsh');f.setUp();self.addCleanup(f.doCleanups);f.prepare('dsh')
        f.native_data['max_tokens']=262144;f.native_data['limits'].update(maxOutputTokens=262144,contextWindow=486400)
        proc=subprocess.run(f.native_command,input=json.dumps(f.native_data)+'\n',text=True,capture_output=True,cwd=f.work,env=f.native_env,timeout=30)
        self.assertEqual(proc.returncode,0,proc.stdout[-1200:])
        bodies=[body for path,body in f.server.calls if path.endswith('/chat/completions')]
        self.assertTrue(bodies);self.assertEqual(bodies[0]['max_tokens'],262144)

if __name__=='__main__':unittest.main()
