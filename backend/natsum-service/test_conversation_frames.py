"""v4 conversation subscriptions: ack/expiry lifecycle plus real wire frames.

Uses the owned SQLite fixture and the original Zod frame builders; the node
worker validates every emitted snapshot exactly like the renderer assembler.
"""
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

from history import History
from native_services import NativeServices
from omlx import ModelError

ROOT=Path(__file__).resolve().parents[2]
BUILD_COMMAND=("import {buildConversationFrames} from './backend/natsum-core/src/native-projection.mjs';"
 "let text='';for await(const chunk of process.stdin)text+=chunk;"
 "process.stdout.write(JSON.stringify(buildConversationFrames(JSON.parse(text))));")
VALIDATE_COMMAND=("import {validateProjection} from './backend/natsum-core/src/native-projection.mjs';"
 "let text='';for await(const chunk of process.stdin)text+=chunk;const request=JSON.parse(text);"
 "const value=validateProjection(request);"
 "process.stdout.write(JSON.stringify({valid:true,rows:value.rows.totalCount}));")


def run_node(command, value):
    return subprocess.run(['node','--input-type=module','-e',command],cwd=ROOT,
        input=json.dumps(value),text=True,capture_output=True,timeout=60)


class ConversationSubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='natsum-conversation-');self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name).resolve();workspace=root/'workspace';workspace.mkdir()
        self.history=History(str(root/'state/history.sqlite'),str(workspace),None);self.addCleanup(self.history.close)
        descriptors={'session':{'executor':'dsh','createdAt':1000,'closed':False,
            'selection':{'providerId':'fixture','modelId':'fixture-model','options':{'reasoningLevel':'high'}},
            'limits':{'contextWindow':100000},'thoughtLevels':['high']}}
        self.server=SimpleNamespace(workspace=SimpleNamespace(root=str(workspace)),history=self.history,runs=None,
            data_root=str(root/'data'),origin='http://127.0.0.1:1',feature_account=None,local_features_lock=threading.RLock(),
            native_services=SimpleNamespace(lock=threading.RLock(),sessions=descriptors),
            modes=SimpleNamespace(lock=threading.RLock(),sessions={}),native_actors=None,owner=None)
        self.native=NativeServices(self.server);self.addCleanup(self.native.close)

    def describe_covers_v4_conversation(self):
        for executor in ('auto','zcode','dsh'):
            methods=self.native.describe(executor)['agent']
            for name in ('subscribeConversationV4','resyncConversationV4','unsubscribeConversationV4','onDynamicConversationFrame'):
                self.assertIn(name,methods,executor+'.'+name)

    def test_subscribe_ack_resync_and_expiry(self):
        self.describe_covers_v4_conversation()
        ack=self.native._conversation_call('subscribeConversationV4',{'sessionId':'session'})
        self.assertEqual(ack['ack']['mode'],'snapshot');self.assertEqual(ack['ack']['logEpoch'],self.native.epoch)
        identifier=ack['ack']['subscriptionId']
        self.assertIn(identifier,self.native.conversation_subscriptions)
        self.assertTrue(self.native.conversation_subscriptions[identifier]['initial'])
        # resync re-arms the initial snapshot for the same subscription.
        self.native.conversation_subscriptions[identifier]['initial']=False
        resynced=self.native._conversation_call('resyncConversationV4',{'subscriptionId':identifier})
        self.assertEqual(resynced['ack']['subscriptionId'],identifier)
        self.assertTrue(self.native.conversation_subscriptions[identifier]['initial'])
        # unsubscribe removes it; a later resync of the old id expires.
        self.native._conversation_call('unsubscribeConversationV4',{'subscriptionId':identifier})
        self.assertNotIn(identifier,self.native.conversation_subscriptions)
        with self.assertRaises(ModelError) as raised:
            self.native._conversation_call('resyncConversationV4',{'subscriptionId':identifier})
        self.assertEqual(raised.exception.code,'subscription_expired')
        # resubscription of the same session receives a fresh identity.
        again=self.native._conversation_call('subscribeConversationV4',{'sessionId':'session'})
        self.assertNotEqual(again['ack']['subscriptionId'],identifier)
        with self.assertRaises(ModelError) as raised:
            self.native._conversation_call('subscribeConversationV4',{})
        self.assertEqual(raised.exception.code,'invalid_session')

    def test_call_routes_subscribe_conversation_v4_for_auto_executor(self):
        # The rebuilt renderer reaches this exact entry with executor auto; the
        # adapter must answer with an ack instead of native_adapter_missing.
        result=self.native.call({'service':'agent','method':'subscribeConversationV4',
            'args':[{'workspacePath':self.server.workspace.root,'sessionId':'session'}]})
        self.assertEqual(result['ack']['mode'],'snapshot')
        self.assertIn(result['ack']['subscriptionId'],self.native.conversation_subscriptions)
        self.assertEqual(self.native.call({'service':'agent','method':'unsubscribeConversationV4',
            'args':[{'subscriptionId':result['ack']['subscriptionId']}]}),None)

    def test_live_subscription_emits_original_wire_frames(self):
        usage={'prompt_tokens':12,'completion_tokens':4,'total_tokens':16}
        turn={'id':'turn-1','text':'Fixture input','answer':'Fixture answer','reasoning':'','model':'fixture-model',
              'provider':'fixture','executor':'dsh','started':1000,'ended':2000,'state':'completedSuccess','usage':usage,
              'tools':[{'id':'tool-1','name':'read','summary':'fixture.txt','result':'fixture bytes','started':1200,'ended':1300,'state':'succeeded'}]}
        self.history.call({'op':'append','sessionId':'session','turn':turn,'expectedTurnCount':0})
        compact={'id':'turn-2','text':'/compact','answer':'','reasoning':'','model':'fixture-model','provider':'fixture',
                 'executor':'dsh','started':3000,'ended':4000,'state':'failed','error':'Nothing to compact yet','usage':usage,'tools':[]}
        self.history.call({'op':'append','sessionId':'session','turn':compact,'expectedTurnCount':1})
        def feature_call(params):
            self.assertEqual((params['service'],params['method']),('nativeProjection','buildConversationFrames'))
            result=run_node(BUILD_COMMAND,params['args'][0])
            self.assertEqual(result.returncode,0,result.stderr)
            return json.loads(result.stdout)
        self.server.local_features=SimpleNamespace(call=feature_call)
        subscribed=self.native.events_call('subscribe',[{'id':'listener-1','service':'agent','event':'onDynamicConversationFrame',
            'arg':{'workspacePath':self.server.workspace.root}}])
        self.assertEqual(subscribed['id'],'listener-1')
        ack=self.native.call({'service':'agent','method':'subscribeConversationV4',
            'args':[{'workspacePath':self.server.workspace.root,'sessionId':'session'}]})
        identifier=ack['ack']['subscriptionId']
        deadline=time.time()+10;poll=None
        while time.time()<deadline:
            poll=self.native.events_call('poll',[{'id':'listener-1','after':0}])
            if poll['events']:break
            time.sleep(0.1)
        self.assertTrue(poll['events'],'no onDynamicConversationFrame reached the listener')
        wire=poll['events'][0]['value']
        self.assertEqual(wire['topic'],'conversation/session')
        self.assertEqual(wire['subscriptionId'],identifier)
        self.assertEqual(wire['kind'],'complete');self.assertEqual(wire['deliveryKind'],'initial')
        snapshot=wire['frame']['payload']['snapshot']
        validation=run_node(VALIDATE_COMMAND,{'kind':'conversation','value':snapshot})
        self.assertEqual(validation.returncode,0,validation.stderr)
        validated=json.loads(validation.stdout)
        self.assertTrue(validated['valid'])
        self.assertEqual(snapshot['sessionId'],'session');self.assertEqual(snapshot['logEpoch'],self.native.epoch)
        self.assertEqual(snapshot['protocolVersion'],1)
        kinds=[row['kind'] for row in snapshot['rows']['window']]
        self.assertEqual(kinds,['turnHeader','userInput','toolCall','assistantText','turnHeader','timelineMarker'])
        tool=next(row for row in snapshot['rows']['window'] if row['kind']=='toolCall')
        self.assertEqual((tool['toolName'],tool['status'],tool['output']['text']),('read','success','fixture bytes'))
        marker=next(row for row in snapshot['rows']['window'] if row['kind']=='timelineMarker')
        self.assertEqual(marker['marker']['type'],'compact')
        self.assertEqual(snapshot['rows']['totalCount'],len(snapshot['rows']['window']))
        self.assertEqual(snapshot['control']['lastError']['message'],'Nothing to compact yet')
        # A second poll with the same cursor stays empty; resync re-arms a snapshot.
        self.assertEqual(self.native.events_call('poll',[{'id':'listener-1','after':poll['cursor']}])['events'],[])
        self.native._conversation_call('resyncConversationV4',{'subscriptionId':identifier})
        deadline=time.time()+10;resynced=None
        while time.time()<deadline:
            resynced=self.native.events_call('poll',[{'id':'listener-1','after':poll['cursor']}])
            if resynced['events']:break
            time.sleep(0.1)
        self.assertTrue(resynced['events'],'resync did not re-emit a conversation snapshot')
        self.assertEqual(resynced['events'][0]['value']['subscriptionId'],identifier)
        self.native._conversation_call('unsubscribeConversationV4',{'subscriptionId':identifier})
        self.assertNotIn(identifier,self.native.conversation_subscriptions)


if __name__=='__main__':unittest.main()