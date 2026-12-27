"""Original Bot factory over real local HTTP/SQLite/credentials/native task owner.

Only a synthetic webhook participant and the existing local mock model are used.
No Telegram/Feishu/Weixin account, private chat, or real model is contacted.
"""
import json
import http.server
from pathlib import Path
import sys
import time
import threading
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend/natsum-service'),str(ROOT/'tests')]
import test_native_services as fixture


class BotServices(unittest.TestCase):
    call=fixture.NativeServicesTests.call

    def setUp(self):
        fixture.NativeServicesTests.setUp(self)
        self.server.origin=f'http://127.0.0.1:{self.server.server_port}'
        original=self.bridge.models
        self.bridge.models=lambda:[{**model,'name':model.get('name',model['id'])} for model in original()]
        class Webhook(http.server.BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_POST(self):
                self.server.messages.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                self.send_response(200);self.end_headers();self.wfile.write(b'{}')
        receiver=http.server.ThreadingHTTPServer(('127.0.0.1',0),Webhook);receiver.messages=[]
        thread=threading.Thread(target=receiver.serve_forever,daemon=True);thread.start()
        self.addCleanup(lambda:(receiver.shutdown(),receiver.server_close(),thread.join()))
        self.receiver=receiver

    def test_original_config_binding_native_dispatch_and_credential_isolation(self):
        methods=self.call('runtime','describe')['bots']
        self.assertGreaterEqual(len(methods),30)
        self.assertNotIn('disposeAll',methods)
        self.assertNotIn('disposeAllAndWait',methods)
        self.assertEqual(self.call('bots','listBots'),[])
        projects=self.call('bots','listWorkspaceRefs')
        self.assertTrue(projects)
        self.assertEqual(projects[0]['workspacePath'],str(self.work))
        bot={'id':'fixture-webhook','name':'Synthetic local webhook','provider':'webhook','enabled':True,
             'webhookUrl':f'http://127.0.0.1:{self.receiver.server_port}/outbound',
             'allowedWorkspaces':[projects[0]['id']],
             'allowedCommands':{'status':True,'new':True,'workspace':True,'model':True,'mode':True,'thoughtLevel':True,'reply':True},
             'currentOptions':{'modelSelection':{'providerId':'oMLX','modelId':'fixture-model'}},
             'replyMode':'assistant_changes'}
        saved=self.call('bots','saveBot',{'bot':bot,'webhookSecretValue':'synthetic-webhook-secret'})
        self.assertNotIn('webhookSecretValue',saved)
        self.assertTrue(saved['webhookSecretRef'])
        self.assertTrue(self.call('bots','testBot',bot['id'])['ok'])
        actor={'provider':'webhook','botId':bot['id'],'providerUserId':'synthetic-participant','chatType':'private'}
        denied=self.call('bots','handleInboundMessage',{'botId':bot['id'],'actor':actor,'text':'Neutral unbound request'})
        self.assertTrue(denied)
        self.assertEqual(self.model.calls,[])
        code=self.call('bots','createBindCode',{'botId':bot['id'],'allowedWorkspaces':[projects[0]['id']]})
        bound=self.call('bots','handleInboundMessage',{'botId':bot['id'],'actor':actor,'text':'/bind '+code['code']})
        self.assertTrue(bound)
        self.assertEqual(self.call('bots','listBots')[0]['providerUserId'],actor['providerUserId'])
        self.call('events','subscribe',{'id':'bot-completion','service':'broadcast','event':'onMessage'})
        self.call('bots','handleInboundMessage',{'botId':bot['id'],'actor':actor,'text':'Neutral Bot fixture request'})
        deadline=time.monotonic()+10;cursor=0;broadcasts=[]
        while time.monotonic()<deadline:
            page=self.call('events','poll',{'id':'bot-completion','service':'broadcast','after':cursor})
            broadcasts.extend(frame['value'] for frame in page['events']);cursor=page['cursor']
            delivered=[message for message in self.receiver.messages if message.get('type')=='gloom.bot.message' and 'fixed native response' in message.get('text','')]
            completed=[message for message in broadcasts if message.get('channel')=='bots:task' and message.get('payload',{}).get('event')=='completed']
            if delivered and completed:break
            time.sleep(.05)
        self.call('events','unsubscribe',{'id':'bot-completion','service':'broadcast'})
        self.assertTrue(self.model.calls,'authorized Bot message must reach the real native mock-model chain')
        self.assertTrue(delivered,'original Bot provider must deliver the completed assistant reply to the owned local webhook')
        self.assertEqual(delivered[-1]['userId'],actor['providerUserId'])
        self.assertTrue(completed,'original Bot must broadcast terminal completion, not only prompt acceptance')
        states=self.call('bots','getBotStates')
        state=next(row for row in states if row.get('activeTaskId'))
        sid=state['activeTaskId']
        saved=self.server.history.call({'op':'load','sessionId':sid})
        self.assertEqual(saved['turns'][0]['text'],'Neutral Bot fixture request')
        self.assertIn('fixed native response',saved['turns'][0]['answer'])
        self.assertEqual(saved['turns'][0]['permission'],'read-only')
        state=self.server.modes.change(dict(op='get',sessionId=sid))
        self.assertEqual(state['permissions']['currentValue'],'read-only')
        private=Path(self.server.data_root)
        for path in private.rglob('*.json'):
            self.assertNotIn('synthetic-webhook-secret',path.read_text(),str(path))
        self.call('bots','deleteBot',bot['id'])
        self.assertEqual(self.call('bots','listBots'),[])


if __name__=='__main__':unittest.main()
