"""Real scoped actors and committed Runs events, never a model installation."""
import http.client
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from urllib.parse import quote
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend/natsum-service'),str(ROOT/'tests')]
import test_native_services as fixture

class NativeRuntimeEvents(unittest.TestCase):
    setUp=fixture.NativeServicesTests.setUp
    call=fixture.NativeServicesTests.call
    def test_missing_session_listener_does_not_close_other_workspace_subscribers(self):
        scope={'workspacePath':str(self.work)}
        self.call('events','subscribe',{'id':'missing-session','service':'agent','event':'onDynamicSessionEvent','arg':{**scope,'sessionId':'not-created'}})
        self.call('events','subscribe',{'id':'healthy-index','service':'agent','event':'onDynamicSessionsIndexFrame','arg':scope})
        self.call('agent','subscribeSessionsIndexV4',{**scope,'runtimePolicy':'existing-only'})
        deadline=time.monotonic()+4;missing={};healthy={}
        while time.monotonic()<deadline:
            missing=self.call('events','poll',{'id':'missing-session','after':0})
            healthy=self.call('events','poll',{'id':'healthy-index','after':0})
            if missing.get('closed') and healthy.get('events'):break
            time.sleep(.03)
        self.assertTrue(missing.get('closed'),missing)
        self.assertEqual(missing.get('error',{}).get('code'),'session_not_found')
        self.assertFalse(healthy.get('closed'),healthy)
        self.assertTrue(healthy.get('events'),healthy)
        self.assertEqual(self.model.calls,[])
    def scoped(self,workspace,service,method,*args):
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=35)
        connection.request('POST','/v1/natsum/gloom',json.dumps({'service':service,'method':method,'args':list(args),'executor':'pi'}),
            {'Content-Type':'application/json','Origin':self.server.origin,'X-Natsum-Intent':'1','X-Natsum-Workspace':quote(str(workspace),safe='')})
        response=connection.getresponse();body=response.read();connection.close();self.assertEqual(response.status,200,body[:1000]);return json.loads(body)['value']
    def collect(self,workspace,identifier,predicate):
        deadline=time.monotonic()+5;rows=[];cursor=0
        while time.monotonic()<deadline:
            page=self.scoped(workspace,'events','poll',{'id':identifier,'after':cursor});cursor=page['cursor'];rows.extend(item['value'] for item in page['events'])
            if predicate(rows):return rows
            time.sleep(.03)
        self.fail('Missing original runtime fact '+str(rows))
    def test_host_lifecycle_covers_second_workspace_and_telemetry_uses_real_runs(self):
        second=self.work.parent/'second';second.mkdir()
        self.call('project','saveProject',{'roots':[str(second)]})
        self.call('events','subscribe',{'id':'host-lifecycle','service':'agent','event':'onAgentRuntimeLifecycle'})
        self.scoped(second,'events','subscribe',{'id':'second-turns','service':'agent','event':'onDynamicConversationTelemetryFact','arg':{'workspacePath':str(second)}})
        self.scoped(second,'session','createSession',{'workspacePath':str(second),'sessionId':'second-session','model':{'providerId':'oMLX','modelId':'fixture-model'}})
        available=self.collect(self.work,'host-lifecycle',lambda rows:any(row.get('state')=='available' and row.get('workspacePath')==str(second) for row in rows))
        self.assertTrue(all(row['workspacePath']==str(second) for row in available));self.assertIsNone(self.server.native_actors)
        entered=threading.Event();release=threading.Event();self.addCleanup(release.set)
        def wait_model(_body):entered.set();release.wait(10);return None
        self.model.tool_selector=wait_model
        self.scoped(second,'tasks','sendPrompt',{'workspacePath':str(second),'taskId':'second-session','queryId':'second-turn','content':'Own scoped runtime fixture'})
        # turn.started must be delivered while the model is still blocked.
        # Cold CLI startup precedes the HTTP request and has its own deadline.
        started=self.collect(second,'second-turns',lambda rows:any(row['kind']=='turn.started' for row in rows))
        self.assertTrue(entered.wait(20), 'Second workspace failed to reach the model after turn.started')
        start=next(row for row in started if row['kind']=='turn.started')
        self.assertEqual(start['sessionId'],'second-session');self.assertEqual(start['turnId'],'second-turn')
        self.assertIsInstance(start['eventSeq'],int);self.assertGreater(start['occurredAt'],0)
        context=self.server.workspace_contexts.contexts[str(second)]
        release.set();list(context.runs.events('second-turn'))
        terminal=self.collect(second,'second-turns',lambda rows:any(row['kind']=='turn.terminal' for row in rows))
        end=next(row for row in terminal if row['kind']=='turn.terminal');self.assertEqual(end['status'],'success')
        self.assertGreater(end['eventSeq'],start['eventSeq']);self.assertGreaterEqual(end['occurredAt'],start['occurredAt'])
        validated=context.native_services._local('nativeProjection','validateProjection',[{'kind':'telemetry','value':[start,end]}])
        self.assertEqual(len(validated),2)
        # A late Host observer replays the actual second-workspace runtime.
        self.call('events','subscribe',{'id':'late-host','service':'agent','event':'onAgentRuntimeLifecycle'})
        replay=self.collect(self.work,'late-host',lambda rows:bool(rows));self.assertEqual(replay[0]['workspacePath'],str(second))
        for actor in set(context.native_actors.actors.values()):actor.close()
        unavailable=self.collect(self.work,'host-lifecycle',lambda rows:any(row['state']=='unavailable' for row in rows))
        self.assertTrue(any(row['workspacePath']==str(second) and row['state']=='unavailable' for row in unavailable))

if __name__=='__main__':unittest.main()
