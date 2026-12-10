"""A native terminal must release a compact RPC whose ack never arrives."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]

class ZcodeCompactTerminal(unittest.TestCase):
    def exercise(self,success):
        with tempfile.TemporaryDirectory(prefix='natsum-zcode-compact-terminal-') as temp:
            folder=Path(temp);cli=folder/'native.mjs'
            event={'type':'turn.completed' if success else 'turn.failed','payload':{'resultType':'success'} if success else {'turnPhase':'compact','error':{'message':'fixture compact failed'}}}
            cli.write_text("import {createInterface} from 'node:readline';const lines=createInterface({input:process.stdin});for await(const line of lines){const f=JSON.parse(line);if(f.method==='session/compact')process.stdout.write(JSON.stringify({method:'session/event',params:{event:"+json.dumps(event)+"}})+'\\n');else process.stdout.write(JSON.stringify({id:f.id,result:f.method==='session/read'?{projection:{status:'idle',backgroundJobs:[]}}:{}})+'\\n');}")
            payload={'model':'fixture-model','messages':[{'role':'user','content':'/compact'}],'runtime':{'profile':str(folder/'profile'),'workspace':str(folder),'sessionId':'fixture-session','permission':'danger-full-access'}}
            proc=subprocess.run(['node',str(ROOT/'backend/natsum-zcode/runner.mjs')],input=json.dumps(payload)+'\n',text=True,capture_output=True,timeout=8,
                env={**os.environ,'NATSUM_NATIVE_ACTOR':'1','NATSUM_ZCODE_CLI':str(cli),'NATSUM_OPENAI_API_KEY':'fixture','NATSUM_OPENAI_BASE_URL':'http://127.0.0.1:1/v1'})
            events=[json.loads(line) for line in proc.stdout.splitlines() if line.startswith('{')]
            self.assertEqual(proc.returncode,0,(events,proc.stderr))
            self.assertTrue(any(e['kind']==('done' if success else 'error') for e in events),events)
    def test_failed_terminal_releases_missing_ack(self):self.exercise(False)
    def test_completed_terminal_releases_missing_ack(self):self.exercise(True)

if __name__=='__main__':unittest.main()
