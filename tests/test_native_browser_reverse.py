"""Original ZCode/MCP Browser reverse RPC with a synthetic physical Host.

The reusable model selector can also run against the real Electron Host fixture;
this test alone verifies the native core/transport half, not a browser engine.
"""
import threading
import time
import unittest
import http.client
import json
from unittest.mock import patch
import test_native_services as fixture
from native_browser import browser_owner
from native_protocol_owner import NativeProtocolOwner

BROWSER_LIST_CODE = '''const {join}=await import("node:path");
const {pathToFileURL}=await import("node:url");
const pluginRoot=process.env.ZCODE_PLUGIN_ROOT||process.env.CLAUDE_PLUGIN_ROOT;
const {setupBrowserRuntime}=await import(pathToFileURL(join(pluginRoot,"scripts/browser-client.mjs")).href);
await setupBrowserRuntime({globals:globalThis});
nodeRepl.write(await agent.browsers.list());'''


def install_browser_list_fixture(model, code=BROWSER_LIST_CODE):
    """Supply two deterministic mock replies; the real native loop executes."""
    phase=[]
    def selector(body):
        names=[item.get('function',item).get('name') for item in body.get('tools',[])]
        search=next((name for name in ('LocalToolSearch','ToolSearch') if name in names),None)
        if search and not phase:
            phase.append('search')
            return (search,{'query':'select:mcp__node_repl__js'},None)
        if 'DeferredToolCall' in names and phase==['search']:
            phase.append('browser')
            return ('DeferredToolCall',{'name':'mcp__node_repl__js','input':{
                'code':code,'title':'List the owned Browser fixture backends'}},None)
        return None
    model.tool_selector=selector
    return phase


class NativeBrowserReverseTests(unittest.TestCase):
    def setUp(self):
        fixture.NativeServicesTests.setUp(self)
        before=self.server.preferences.call({},self.server.history)
        self.server.preferences.call({'expectedRevision':before['revision'],'patch':{'gloom.toolSearchMode':'auto'}},self.server.history)
    call=fixture.NativeServicesTests.call

    def test_legacy_chat_attaches_original_host_without_a_second_prompt(self):
        rows=self.bridge.models()
        self.bridge.models=lambda:[dict(row,name='Synthetic model') for row in rows]
        broker=browser_owner(self.server)
        lease=broker.call('register',{'hostId':'legacy-physical-host','workspacePath':str(self.work),
            'clientMode':'desktop-continuous'},str(self.work),self.bridge)
        self.addCleanup(lambda:broker.call('unregister',lease,str(self.work),self.bridge))
        stop=threading.Event();calls=[]
        def host():
            after=0
            while not stop.wait(.01):
                page=broker.call('poll',{**lease,'after':after},str(self.work),self.bridge)
                after=page['cursor']
                for request in page['requests']:
                    calls.append(request)
                    broker.call('respond',{**lease,'id':request['id'],'result':[]},str(self.work),self.bridge)
        thread=threading.Thread(target=host,daemon=True);thread.start()
        self.addCleanup(lambda:(stop.set(),thread.join(timeout=2)))
        phase=install_browser_list_fixture(self.model)
        def post(path,body):
            connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=35)
            connection.request('POST','/v1/natsum/'+path,json.dumps(body),{'Content-Type':'application/json',
                'Origin':self.server.origin,'X-Natsum-Intent':'1'})
            response=connection.getresponse();raw=response.read();connection.close()
            self.assertEqual(response.status,200,raw[:2000])
            return [json.loads(row) for row in raw.splitlines()] if path=='chat' else json.loads(raw)['value']
        sid='legacy-browser-fixture'
        mode=post('modes',{'op':'permission','sessionId':sid,'value':'danger-full-access'})
        frames=post('chat',{'requestId':'legacy-browser-input','sessionId':sid,'modeRevision':mode['revision'],
            'executor':'zcode','provider':'oMLX','model':'fixture-model',
            'messages':[{'role':'user','content':'List only the owned fixture Browser backends.'}]})
        self.assertTrue(any(row['kind']=='done' for row in frames),frames[-8:])
        self.assertEqual(phase,['search','browser'])
        self.assertEqual(len(calls),1,calls)
        self.assertEqual(calls[0]['params']['sessionId'],sid)
        self.assertEqual(len(self.server.runs.snapshot()['runs']),1)
        self.assertEqual(len(self.server.history.call({'op':'load','sessionId':sid})['turns']),1)
        self.assertFalse(self.server.native_services.has_native_title_owner(sid))
        self.assertTrue(any(frame.get('name')=='mcp__node_repl__js' and frame.get('state')=='succeeded'
                            and '"originalBytes":2' in frame.get('result','') for frame in frames),frames[-10:])

    def test_actual_native_node_repl_original_request_id_roundtrip(self):
        catalog=self.bridge.models()
        self.bridge.models=lambda:[dict(row,name='Synthetic model') for row in catalog]
        sid='original-browser-fixture'
        scope={'workspacePath':str(self.work),'sessionId':sid}
        self.call('agent','createSession',{**scope,'mode':'yolo','model':{
            'providerId':'oMLX','modelId':'fixture-model'}},executor='zcode')
        broker=browser_owner(self.server)
        lease=broker.call('register',{'hostId':'synthetic-physical-host','workspacePath':str(self.work),
            'clientMode':'desktop-continuous'},str(self.work),self.bridge)
        self.addCleanup(lambda:broker.call('unregister',lease,str(self.work),self.bridge))
        stopped=threading.Event();calls=[];errors=[]
        def physical_host():
            after=0
            try:
                while not stopped.wait(.01):
                    page=broker.call('poll',{**lease,'after':after},str(self.work),self.bridge)
                    after=page['cursor']
                    for request in page['requests']:
                        calls.append(request)
                        broker.call('respond',{**lease,'id':request['id'],'result':[]},str(self.work),self.bridge)
            except Exception as error:errors.append(error)
        thread=threading.Thread(target=physical_host,daemon=True);thread.start()
        self.addCleanup(lambda:(stopped.set(),thread.join(timeout=2)))
        phase=install_browser_list_fixture(self.model)
        reverse=[];original=NativeProtocolOwner.forward_request
        def observe(owner,actor,packet):
            reverse.append((packet['id'],packet['method'],packet.get('params',{})))
            return original(owner,actor,packet)
        with patch.object(NativeProtocolOwner,'forward_request',observe):
            self.call('agent','sendPrompt',{**scope,'inputId':'actual-browser-reverse',
                'content':'List only the owned fixture Browser backends.',
                'modelSelection':{'providerId':'oMLX','modelId':'fixture-model'}},executor='zcode')
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                rows=self.server.runs.snapshot()['runs'] if self.server.runs else []
                if rows and all(row['state']!='running' for row in rows):break
                time.sleep(.03)
        self.assertEqual(phase,['search','browser'])
        self.assertEqual(rows[0]['state'],'completedSuccess',rows)
        self.assertTrue(any(method=='interaction/browserList' for _id,method,_params in reverse),reverse)
        self.assertEqual(len({identity for identity,_method,_params in reverse}),len(reverse))
        self.assertEqual([request['method'] for request in calls],['list','list'])
        self.assertTrue(all(request['params']['sessionId']==sid for request in calls))
        self.assertFalse(errors,errors)
        self.assertFalse(self.server.native_services.protocol_owner.reverse_requests)
        self.assertEqual(len(self.server.history.call({'op':'load','sessionId':sid})['turns']),1)
        frames=list(self.server.runs.events('actual-browser-reverse'))
        self.assertTrue(any(frame.get('name')=='mcp__node_repl__js' and frame.get('state')=='succeeded'
                            and '"originalBytes":2' in frame.get('result','') for frame in frames),frames[-10:])


class BrowserContextTests(unittest.TestCase):
    setUp=fixture.NativeServicesTests.setUp

    def host(self,method,params,*,private=True,status=200,endpoint='electronHost',length=None):
        headers={'Content-Type':'application/json','Origin':self.server.origin,'X-Natsum-Intent':'1'}
        if private:headers['X-Natsum-Local-Capability']=self.server.internal_capability
        body=json.dumps({'method':'browser.'+method,'args':[params],'workspacePath':str(self.work)})
        if length is not None:
            headers['Content-Length']=str(length);body=''
        conn=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=8)
        try:
            conn.request('POST','/v1/natsum/'+endpoint,body,headers)
            response=conn.getresponse();result=json.load(response)
        finally:conn.close()
        self.assertEqual(response.status,status,str(result)[:160])
        return result.get('value',result.get('error'))

    def register(self,name):
        return self.host('register',dict(hostId=name,clientMode='desktop-continuous',
             workspacePath=str(self.work),ports=['ambient']))

    def test_ambient_private_body_limit_and_one_shot_delivery(self):
        broker=browser_owner(self.server)
        self.assertIsNone(broker.ambient('active',str(self.work),self.bridge))
        lease=self.register('owner')
        second=self.register('other')
        self.assertIsNone(broker.ambient('active',str(self.work),self.bridge))
        self.assertIsNone(broker.ambient('active',str(self.work.parent),self.bridge))
        self.assertEqual(self.host('poll',lease)['requests'],[])
        self.host('unregister',second)
        after=0
        def request(value):
            nonlocal after
            result=[]
            worker=threading.Thread(target=lambda:result.append(broker.ambient('active',str(self.work),self.bridge)))
            worker.start()
            for _ in range(20):
                page=self.host('poll',dict(lease,after=after))
                if page['requests']:break
                time.sleep(.01)
            row,=page['requests'];after=page['cursor']
            self.assertEqual(row['method'],'ambient')
            self.assertEqual(row['params'],dict(sessionId='active',workspacePath=str(self.work),clientMode='desktop-continuous'))
            answer=dict(lease,id=row['id'],result=value)
            self.assertTrue(self.host('respond',answer)['accepted'])
            worker.join(2)
            self.assertEqual(len(result),1)
            self.assertFalse(broker.requests)
            return result[0]
        widgets=[dict(path='chart.html',state={'marker':'x'*48000})]
        url='https://example.invalid/demo'
        state=dict(browser=dict(tabCount=1,currentUrl=url),widgets=widgets)
        self.assertEqual(request(state),state)
        for bad in ('file:///private','https://user:secret@example.invalid/',url+'?token=x',url+'#x'):
            self.assertEqual(request(dict(browser=dict(tabCount=2,currentUrl=bad))),dict(browser=dict(tabCount=2)))
        self.assertIsNone(request(dict(widgets=[dict(path='x',state='y'*65536)])))
        self.assertIsNone(request(dict(widgets=[dict(path='x',state=1,privateContent='hidden')])))
        self.assertEqual(self.host('respond',{},private=False,status=403,length=60000)['code'],'internal_capability_required')
        self.assertEqual(self.host('respond',{},status=413,length=(16<<20)+1)['code'],'too_large')
        self.assertEqual(self.host('respond',{},private=False,status=413,endpoint='modes',length=60000)['code'],'too_large')
        self.host('unregister',lease)

    def test_timeout_late_reply_does_not_replay_or_drop_the_physical_host(self):
        broker=browser_owner(self.server)
        lease=self.register('timeout')
        self.assertIsNone(broker.ambient('sid',str(self.work),self.bridge))
        page=self.host('poll',lease)
        first,cancel=page['requests']
        self.assertEqual(cancel['method'],'host.cancel')
        self.assertEqual(cancel['params'],dict(requestId=first['id']))
        for row in [first,cancel]:
            self.assertTrue(self.host('respond',dict(lease,id=row['id'],result={'late':True}))['accepted'])
        self.assertFalse(self.host('poll',dict(lease,after=page['cursor']))['requests'])
        self.assertNotIn('late',str(broker.requests))
        self.host('unregister',lease)

if __name__=='__main__':unittest.main()
