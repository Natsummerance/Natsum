"""Real original DSH Gateway and codecs, isolated profile and zero model calls."""
import base64
import http.client
import json
from pathlib import Path
import sys
import time
import unittest
from urllib.parse import quote

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend/natsum-service'),str(ROOT/'tests')]
import test_native_services as fixture


class DshRemoteGateway(unittest.TestCase):
    setUp=fixture.NativeServicesTests.setUp
    call=fixture.NativeServicesTests.call

    def remote(self,method,params):
        return self.call('nativeRemote',method,{'sessionId':'gateway-fixture',
            'selection':{'providerId':'oMLX','modelId':'fixture-model'},**params},executor='dsh')

    def test_raw_original_rpc_retains_binary_response_and_large_streamed_request(self):
        self.remote('describe',{})
        def raw(parts,length=None):
            connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=45)
            connection.putrequest('POST','/natsum-files/v1/natsum/nativeFetch')
            for name,value in {'Content-Type':'application/json','Origin':self.server.origin,
                'X-Natsum-Intent':'1','X-Natsum-Executor':'dsh',
                'X-Natsum-Native-Session':quote('gateway-fixture'),
                'X-Natsum-Native-Route':quote('api/llm/listProviders',safe=''),
                'X-Natsum-Native-Method':'POST'}.items():connection.putheader(name,value)
            connection.putheader('Content-Length',str(length)) if length is not None else connection.putheader('Transfer-Encoding','chunked')
            connection.endheaders()
            for part in parts:
                connection.send(part if length is not None else f'{len(part):x}\r\n'.encode()+part+b'\r\n')
            if length is None:connection.send(b'0\r\n\r\n')
            response=connection.getresponse();body=response.read();connection.close()
            self.assertEqual(response.status,200,body[:1000])
            return json.loads(body)
        small=json.dumps({'type':'client-request','rpcId':'raw-small','method':'llm/listProviders','payload':{'args':{}}}).encode()
        self.assertTrue(raw(iter([small]),len(small))['result']['ok'])
        self.assertTrue(raw(iter([small]))['result']['ok'])
        # Cross the former control-channel cap without constructing a base64
        # copy. The original schema, rather than our carrier, rejects this arg.
        prefix=b'{"type":"client-request","rpcId":"raw-large","method":"llm/listProviders","payload":{"args":{"unexpected":"'
        suffix=b'"}}}'
        size=65*1024*1024
        def large():
            yield prefix
            for _ in range(65):yield b'x'*(1024*1024)
            yield suffix
        result=raw(large(),len(prefix)+size+len(suffix))
        self.assertEqual(result['rpcId'],'raw-large')
        self.assertFalse(result['result']['ok'])
        self.assertEqual(result['result']['error']['code'],'gateway/arguments-invalid')
        self.assertEqual(self.server.history.call({'op':'list'})['sessions'],[])
        self.assertEqual(self.model.calls,[])

    def test_original_fetch_permission_failure_and_stream_share_initialized_actor(self):
        catalog=self.remote('describe',{})
        self.assertEqual(catalog['nativeSessionId'],catalog['natsumSessionId'])
        methods={row['namespace']+'/'+row['method']:row for row in catalog['methods']}
        self.assertIn('llm/listProviders',methods)
        self.assertIn('remoteAccess/follow',methods)
        process=next(iter(self.server.native_actors.actors.values())).resources.process
        def fetch(endpoint,payload,rpc_id):
            wire=self.remote('fetch',{'route':'api/'+endpoint,'headers':[['content-type','application/json']],
                'body':json.dumps({'type':'client-request','rpcId':rpc_id,'method':endpoint,'payload':{'args':payload}})})
            self.assertEqual(wire['status'],200)
            return json.loads(base64.b64decode(wire['body']['__natsumBytes']))
        result=fetch('llm/listProviders',{},'original-provider-fixture')
        self.assertEqual(result['rpcId'],'original-provider-fixture')
        self.assertTrue(result['result']['ok'],result)
        rejected=fetch('llm/listProviders',{'invalidField':True},'original-invalid-fixture')
        self.assertFalse(rejected['result']['ok'])
        self.assertEqual(rejected['result']['error']['code'],'gateway/arguments-invalid')
        self.call('events','subscribe',{'id':'gateway-events','service':'nativeRemote','event':'onDynamicFrame',
            'arg':{'sessionId':'gateway-fixture','workspacePath':str(self.work)}},executor='dsh')
        self.assertEqual(self.remote('stream/open',{'id':'original-access-stream','endpoint':'remoteAccess/follow','payload':{'args':{}}}),{'id':'original-access-stream'})
        cursor=0;rows=[];deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            result=self.call('events','poll',{'id':'gateway-events','service':'nativeRemote','after':cursor},executor='dsh')
            cursor=result['cursor'];rows.extend(row['value'] for row in result['events'])
            if any(row['kind']=='data' for row in rows):break
            time.sleep(.03)
        baseline=next(row['value'] for row in rows if row['kind']=='data')
        self.assertEqual(baseline,{'type':'baseline','owner':True})
        self.remote('stream/cancel',{'id':'original-access-stream'})
        self.call('events','unsubscribe',{'id':'gateway-events','service':'nativeRemote'},executor='dsh')
        self.assertIsNone(process.poll())
        self.assertEqual(len(self.server.native_actors.actors),1)
        self.assertEqual(self.server.history.call({'op':'list'})['sessions'],[])
        self.assertEqual(self.model.calls,[])


if __name__=='__main__':unittest.main()
