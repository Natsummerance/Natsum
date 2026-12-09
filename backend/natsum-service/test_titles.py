"""Synthetic 9B HTTP titles, real history CAS, and safe Pi config projections."""
import http.server
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from history import History
from titles import Titles
from pi_config import safe_client_config, apply_client_policy, compactor_config_path


class TitlePeer(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def do_POST(self):
        value = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append((self.path, value)); self.server.received.set()
        self.server.release.wait(3)
        raw = json.dumps(self.server.reply).encode()
        self.send_response(self.server.status); self.send_header('Content-Length', str(len(raw)))
        self.end_headers(); self.wfile.write(raw)


class TitleIntegration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='natsum-title-fixture-')
        self.root = Path(self.temp.name); self.work = self.root/'work'; self.work.mkdir()
        self.history = History(str(self.root/'history.sqlite'), str(self.work), None)
        self.turn = {'id':'first','text':'合成首轮请求','answer':'synthetic answer','reasoning':'','model':'fixture','started':1,'ended':2,'state':'completedSuccess'}
        self.history.call({'op':'append','sessionId':'synthetic','turn':self.turn,'expectedTurnCount':0})
        self.peer = http.server.ThreadingHTTPServer(('127.0.0.1',0),TitlePeer)
        self.peer.calls=[];self.peer.received=threading.Event();self.peer.release=threading.Event();self.peer.release.set()
        self.peer.status=200;self.peer.reply={'title':'九B合成标题','model':'fixture-9b'}
        self.peer_thread=threading.Thread(target=self.peer.serve_forever,daemon=True);self.peer_thread.start()
        self.patchers=[patch('titles.auxiliary_config',return_value={'model_id':'fixture-9b','title_timeout_seconds':1}),
                       patch('titles.ensure_broker',return_value={'scheme':'http','host':'127.0.0.1','port':self.peer.server_port,'prefix':''})]
        for patcher in self.patchers:patcher.start()
        self.server=SimpleNamespace(history=self.history,runs=SimpleNamespace(history_revision=0,lock=threading.Condition()))
        self.manager=Titles(self.server)

    def tearDown(self):
        self.peer.release.set();self.manager.close();self.history.close()
        self.peer.shutdown();self.peer.server_close();self.peer_thread.join()
        for patcher in self.patchers:patcher.stop()
        self.temp.cleanup()

    def title(self):return self.history.call({'op':'list'})['sessions'][0]['title']
    def wait(self, condition):
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            if condition():return
            time.sleep(.02)
        self.fail('title fixture did not settle')

    def test_first_title_persists_and_notifies_history_revision(self):
        self.manager.queue('synthetic',self.turn)
        self.wait(lambda:self.server.runs.history_revision==1)
        self.assertEqual(self.title(),'九B合成标题')
        self.assertEqual(self.peer.calls,[('/v1/auxiliary/title',{'text':self.turn['text']})])
        self.manager.queue('synthetic',{**self.turn,'id':'second'})
        time.sleep(.1);self.assertEqual(len(self.peer.calls),1)

    def test_user_rename_wins_against_inflight_title(self):
        self.peer.release.clear();self.manager.queue('synthetic',self.turn)
        self.assertTrue(self.peer.received.wait(3))
        self.history.call({'op':'title','sessionId':'synthetic','title':'用户自定义','source':'custom'})
        self.peer.release.set();time.sleep(.15)
        self.assertEqual(self.title(),'用户自定义');self.assertEqual(self.server.runs.history_revision,0)

    def test_failure_preserves_original_without_chat_model_fallback(self):
        self.peer.status=503;self.manager.queue('synthetic',self.turn)
        self.assertTrue(self.peer.received.wait(3));time.sleep(.1)
        self.assertEqual(self.title(),self.turn['text']);self.assertEqual(self.server.runs.history_revision,0)
        self.assertEqual([path for path,_ in self.peer.calls],['/v1/auxiliary/title'])

    def test_deeksuck_title_uses_captured_request_account_and_website(self):
        calls=[]
        def remote(method,path,body,**headers):
            calls.append((method,path,body,headers))
            return {'title':'本站九B标题','model':'fixture-9b'},None
        source=SimpleNamespace(_get=lambda token:{'site_cookie':'synthetic-account-A','csrf':'synthetic-csrf-A'} if token=='captured-A' else None,_request=remote)
        bridge=SimpleNamespace(account=source,token='captured-A')
        self.server.account_token='new-global-account-B'
        self.manager.queue('synthetic',{**self.turn,'provider':'DeekSuck'},bridge)
        self.wait(lambda:self.server.runs.history_revision==1)
        self.assertEqual(self.title(),'本站九B标题');self.assertEqual(self.peer.calls,[])
        self.assertEqual(calls,[('POST','/api/harness/auxiliary/title',{'text':self.turn['text']},{'site_cookie':'synthetic-account-A','csrf':'synthetic-csrf-A'})])


class PiProjection(unittest.TestCase):
    def test_current_registry_budget_is_safe_endpoint_scoped_and_does_not_load(self):
        with tempfile.TemporaryDirectory(prefix='natsum-pi-config-fixture-') as temp:
            root=Path(temp)
            (root/'models.json').write_text(json.dumps({'providers':{
                'local-omlx':{'baseUrl':'http://127.0.0.1:8000/v1','apiKey':'SYNTHETIC_PRIVATE_KEY','headers':{'Private':'SYNTHETIC_HEADER'},'models':[
                    {'id':'fixture','name':'Pi fixture','contextWindow':486400,'maxTokens':262144},
                    {'id':'disabled','contextWindow':1,'maxTokens':1}]},
                'remote-unsupported':{'baseUrl':'https://remote.invalid/v1','apiKey':'SYNTHETIC_REMOTE_KEY','models':[{'id':'fixture'}]},
            }}))
            extension=root/'configs/pi-extensions/quality-compaction.ts';extension.parent.mkdir(parents=True);extension.write_text('// fixture metadata only')
            auxiliary=root/'configs/context-compaction/service.json';auxiliary.parent.mkdir(parents=True);auxiliary.write_text('{"model_id":"fixture-9b"}')
            (root/'settings.json').write_text(json.dumps({'defaultThinkingLevel':'max','enabledModels':['local-omlx/fixture'],'extensions':[str(extension)]}))
            with patch.dict('os.environ',{'NATSUM_PI_AGENT_DIR':temp}):
                config=safe_client_config();raw=json.dumps(config)
                self.assertEqual(compactor_config_path(),auxiliary.resolve())
                self.assertNotIn('PRIVATE',raw);self.assertNotIn('HEADER',raw);self.assertNotIn('REMOTE_KEY',raw)
                self.assertEqual(len(config['models']),1)
                model={'id':'fixture','provider':'oMLX','baseUrl':'http://127.0.0.1:8000','contextWindow':1048576,'maxOutputTokens':65536,'loaded':False,'efforts':['high','xhigh']}
                models=apply_client_policy([dict(model)])
                self.assertEqual((models[0]['contextWindow'],models[0]['maxOutputTokens'],models[0]['defaultEffort']),(486400,262144,'xhigh'))
                self.assertEqual(models[0]['backendContextWindow'],1048576);self.assertFalse(models[0]['loaded'])
                self.assertEqual(models[0]['backendDefaultOutputTokens'],65536)
                repeated=apply_client_policy(models)[0]
                self.assertEqual((repeated['backendContextWindow'],repeated['backendDefaultOutputTokens'],repeated['maxOutputTokens']),(1048576,65536,262144))
                hard=apply_client_policy([{**model,'hardMaxOutputTokens':98304}])[0]
                self.assertEqual((hard['maxOutputTokens'],hard['backendDefaultOutputTokens']),(98304,65536))
                physical=apply_client_policy([{**model,'contextWindow':200000}])[0]
                self.assertEqual((physical['contextWindow'],physical['maxOutputTokens']),(200000,200000))
                from omlx import OmlxBridge
                bridge=OmlxBridge(8000,'','','')
                bridge.models=lambda:[{**model,'loaded':True,'loading':False}]
                bridge.endpoint=lambda:{'url':'http://127.0.0.1:8000','scheme':'http','host':'127.0.0.1','port':8000,'prefix':''}
                bridge._headers=lambda:{}
                active,payload=bridge.begin({'requestId':'pi-budget-fixture','model':'fixture','effort':'xhigh','maxOutputTokens':262144,'messages':[{'role':'user','content':'synthetic only'}]})
                self.assertEqual(payload['max_tokens'],262144)
                self.assertEqual((active.model_limits['maxOutputTokens'],active.model_limits['backendDefaultOutputTokens']),(262144,65536))
                bridge.finish('pi-budget-fixture',active)
                other=apply_client_policy([{'id':'fixture','provider':'oMLX','baseUrl':'http://127.0.0.1:9000','contextWindow':100}])[0]
                self.assertEqual(other['contextWindow'],100);self.assertNotIn('clientPolicy',other)


if __name__=='__main__':unittest.main()
