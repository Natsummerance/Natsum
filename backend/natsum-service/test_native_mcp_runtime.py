"""A foreground stop must not revoke the resident actor's background MCP."""
import http.client
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from types import SimpleNamespace
from kernel_mcp import NativeMcp,serve_rpc

class NativeMcpLifetimeTest(unittest.TestCase):
    def setUp(self):
        self.active=SimpleNamespace(cancelled=threading.Event());self.active.cancelled.set()
        self.actor=SimpleNamespace(closing=threading.Event())
        self.observed=[]
        def call(name,args,**kwargs):
            self.observed.append(kwargs['cancelled'])
            return {'content':[{'type':'text','text':'fixture MCP result'}]}
        self.bridge=SimpleNamespace(tools=lambda:[{'function':{'name':'fixture_tool','parameters':{'type':'object'}}}],
                                    binding=lambda _:('fixture',self),call=call)
        self.kernel=NativeMcp(self.bridge,self.active);self.kernel.actor=self.actor
    def test_background_call_uses_actor_lifetime(self):
        result=self.kernel.rpc({'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':'fixture_tool','arguments':{}}})
        self.assertEqual(result['result']['content'][0]['text'],'fixture MCP result')
        self.assertIs(self.observed[0],self.actor.closing)
        self.actor.closing.set()
        with self.assertRaises(ValueError):self.kernel.rpc({'jsonrpc':'2.0','id':2,'method':'tools/call','params':{}})
    def test_http_gate_keeps_turn_cancel_and_session_close_separate(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_POST(self):serve_rpc(self,self.path)
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        server.kernel=self.kernel;server.actor=self.actor;server.active=self.active
        server.host=f'127.0.0.1:{server.server_port}';server.kernel_path='/kernel/fixture'
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        def status():
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port)
            try:
                conn.request('POST',server.kernel_path,json.dumps({'jsonrpc':'2.0','id':1,'method':'tools/list'}),{'Content-Type':'application/json'})
                reply=conn.getresponse();reply.read();return reply.status
            finally:conn.close()
        self.assertEqual(status(),200)
        self.actor.closing.set();self.assertEqual(status(),403)

if __name__=='__main__':unittest.main()
