"""Real HTTP service, native processes and SQLite, using only a synthetic model peer."""
import http.client
import http.server
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

import test_native_harness as fixtures

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend/natsum-service'))
from history import History
from omlx import OmlxBridge
from service import Server,Workspace


class ServiceNativeActors(unittest.TestCase):
    def exercise(self,kernel):
        with tempfile.TemporaryDirectory(prefix='natsum-service-native-') as temporary:
            root=Path(temporary).resolve();work=root/'workspace';work.mkdir()
            model=http.server.ThreadingHTTPServer(('127.0.0.1',0),fixtures.MockModel)
            model.calls=[];model.tool_kernel=kernel;model.background=True
            model_thread=threading.Thread(target=model.serve_forever,daemon=True);model_thread.start()
            target={'url':f'http://127.0.0.1:{model.server_port}','scheme':'http','host':'127.0.0.1','port':model.server_port,'prefix':''}
            bridge=OmlxBridge(model.server_port,'','','')
            bridge.endpoint=lambda active=None:getattr(active,'service_endpoint',target)
            bridge._headers=lambda active=None:{'Content-Type':'application/json'}
            bridge.models=lambda:[{'id':'fixture-model','provider':'oMLX','efforts':[],'loaded':True,'loading':False,
                                   'contextWindow':262144,'maxOutputTokens':2048,'service':'omlx'}]
            workspace=Workspace(str(work));server=Server(0,workspace,'http://127.0.0.1:5188',omlx=bridge,title_provider=lambda _:None)
            server.data_root=str(root/'private');server.history=History(str(root/'private/history.sqlite'),str(work),None)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def post(path,body):
                connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=60)
                connection.request('POST','/v1/natsum/'+path,json.dumps(body),{'Content-Type':'application/json','Origin':server.origin,'X-Natsum-Intent':'1'})
                response=connection.getresponse();raw=response.read();kind=response.getheader('Content-Type','');status=response.status
                connection.close()
                self.assertEqual(status,200,raw[:500])
                return [json.loads(line) for line in raw.splitlines()] if kind.startswith('application/x-ndjson') else json.loads(raw)['value']
            try:
                mode=post('modes',{'op':'permission','sessionId':'fixture-session','value':'danger-full-access'})
                def chat(request_id,text):
                    return post('chat',{'requestId':request_id,'sessionId':'fixture-session','modeRevision':mode['revision'],
                        'executor':kernel,'provider':'oMLX','model':'fixture-model',
                        'messages':[{'role':'user','content':text}]})
                first=chat('first','Create the synthetic native proof and return.')
                self.assertTrue(any(f['kind']=='done' for f in first),first[-5:])
                self.assertTrue(any(f['kind']=='tool' for f in first))
                actors=list(server.native_actors.actors.values());self.assertEqual(len(actors),1)
                pid=actors[0].resources.process.pid
                # Re-read the native mode revision, which may include a preset lock.
                mode=post('modes',{'op':'get','sessionId':'fixture-session'})
                second=chat('second','Return the fixed native response.')
                self.assertTrue(any(f['kind']=='done' for f in second),second[-5:])
                self.assertEqual(list(server.native_actors.actors.values())[0].resources.process.pid,pid)
                for _ in range(100):
                    if (work/'native-proof.txt').exists():break
                    time.sleep(.05)
                self.assertEqual((work/'native-proof.txt').read_text(),'native-tool-ok')
                if kernel in ('codex','dsh'):
                    for _ in range(120):
                        if not server.runs.has_active('fixture-session'):break
                        time.sleep(.05)
                    self.assertFalse(server.runs.has_active('fixture-session'),server.runs.snapshot())
                saved=post('history',{'op':'load','sessionId':'fixture-session'})['turns']
                # DSH can deliver the job-completed follow-up as a distinct native turn.
                self.assertEqual([t['id'] for t in saved if t['id'] in ('first','second')],['first','second'])
                extra=[t for t in saved if t['id'] not in ('first','second')]
                if extra:
                    self.assertEqual(kernel,'dsh')
                    self.assertEqual(len(extra),1)
                    self.assertTrue(extra[0]['id'].startswith('dsh-remote:'))
                    self.assertIn('background job bash-',extra[0]['text'])
                    self.assertIn('native-proof.txt',extra[0]['text'])
                self.assertTrue(all(t['state']=='completedSuccess' for t in saved),saved)
                self.assertTrue(all('fixed native response' in t['answer'] for t in saved))
            finally:
                server.shutdown();server.server_close();thread.join();server.history.close();workspace.close()
                model.shutdown();model.server_close();model_thread.join()

    def test_codex(self):self.exercise('codex')
    def test_dsh(self):self.exercise('dsh')
    def test_pi(self):self.exercise('pi')


if __name__=='__main__':unittest.main()
