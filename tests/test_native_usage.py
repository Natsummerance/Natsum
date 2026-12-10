"""Real protocol counter semantics, partial frames and unreported values."""
import json
import http.client
import http.server
import threading
from types import SimpleNamespace
import unittest
from native_usage import UsageObserver, project_usage
from native import InferenceHandler
from omlx import ActiveRequest, OmlxBridge


class NativeUsageTest(unittest.TestCase):
    def test_private_relay_preserves_provider_error_status_headers_and_bytes(self):
        body=b'{"error":{"type":"rate_limit_error","message":"native provider fixture"}}'
        class Provider(http.server.BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(429)
                self.send_header('Content-Type','application/json')
                self.send_header('Retry-After','7')
                self.send_header('X-Request-Id','native-fixture')
                self.end_headers();self.wfile.write(body)
        upstream=http.server.ThreadingHTTPServer(('127.0.0.1',0),Provider)
        bridge=OmlxBridge(upstream.server_port,'','','')
        target={'url':f'http://127.0.0.1:{upstream.server_port}','scheme':'http','host':'127.0.0.1','port':upstream.server_port,'prefix':''}
        bridge.endpoint=lambda active=None:target
        active=ActiveRequest();active.executor='pi';active.service_headers={'Content-Type':'application/json'}
        frames=[];active.agent=SimpleNamespace(emit=frames.append)
        relay=http.server.ThreadingHTTPServer(('127.0.0.1',0),InferenceHandler)
        relay.host=f'127.0.0.1:{relay.server_port}';relay.token='fixture'
        relay.active=active;relay.payload={'model':'fixture','messages':[{'role':'user','content':'fixture'}]}
        relay.bridge=bridge;relay.kernel=None;relay.native_mcp=None
        relay.lock=threading.Lock();relay.model_active=0;relay.issue=''
        threads=[]
        try:
            for server in (upstream,relay):
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();threads.append(thread)
            connection=http.client.HTTPConnection('127.0.0.1',relay.server_port,timeout=5)
            try:
                connection.request('POST','/v1/chat/completions',json.dumps(relay.payload),
                    {'Content-Type':'application/json','Authorization':'Bearer fixture'})
                response=connection.getresponse()
                self.assertEqual(response.status,429,relay.issue)
                self.assertEqual(response.getheader('Retry-After'),'7')
                self.assertEqual(response.getheader('X-Request-Id'),'native-fixture')
                self.assertEqual(response.read(),body)
            finally:connection.close()
            self.assertEqual(frames[-1]['callState'],'failed')
            self.assertEqual(frames[-1]['usage'],{})
        finally:
            for server in (relay,upstream):server.shutdown();server.server_close()
            for thread in threads:thread.join()

    def test_stream_updates_and_json_protocols_keep_reported_counters(self):
        examples=[('/v1/chat/completions', {'usage':{'prompt_tokens':10,'completion_tokens':4,
            'prompt_tokens_details':{'cached_tokens':2},'completion_tokens_details':{'reasoning_tokens':1}}}, 10,4),
            ('/v1/responses', {'response':{'usage':{'input_tokens':11,'output_tokens':5}}},11,5),
            ('/v1/messages', {'message':{'usage':{'input_tokens':10,'cache_read_input_tokens':3,
                'cache_creation_input_tokens':2,'output_tokens':4}}},15,4),
            ('/v1beta/models/fixture:generateContent', {'usageMetadata':{'promptTokenCount':12,
                'candidatesTokenCount':4,'thoughtsTokenCount':3,'totalTokenCount':19}},12,7),
            ('/v1beta/interactions', {'interaction':{'usage':{'total_input_tokens':13,
                'total_output_tokens':4,'total_thought_tokens':2,'total_tokens':19}}},13,6)]
        for path, event, prompt, output in examples:
            for sse in (True,False):
                with self.subTest(path=path,sse=sse):
                    rows=[];observer=UsageObserver(path,'text/event-stream' if sse else 'application/json',rows.append)
                    raw=json.dumps(event).encode()
                    body=b'data: '+raw+b'\r\n\r\n' if sse else raw
                    for part in (body[:7],body[7:]):observer.data(part)
                    observer.finish(True)
                    final=rows[-1]
                    self.assertEqual(final['usage']['prompt_tokens'],prompt)
                    self.assertEqual(final['usage']['completion_tokens'],output)
                    self.assertEqual(final['callState'],'completed')
                    self.assertNotIn('cost',final['usage'])
                    self.assertEqual(len({row['callId'] for row in rows}),1)

    def test_partial_and_unknown_scopes_are_not_reported_as_full_turn_total(self):
        row={'turn':{}}
        project_usage(row,{'scope':'session','usage':{'prompt_tokens':999}})
        self.assertEqual(row['turn']['usage'],{})
        self.assertEqual(row['turn']['usageDiagnostics']['nativeUsage']['prompt_tokens'],999)
        project_usage(row,{'scope':'model-call','source':'model-relay','callId':'a',
            'callState':'completed','usage':{'prompt_tokens':8,'completion_tokens':2}})
        project_usage(row,{'scope':'model-call','source':'model-relay','callId':'b',
            'callState':'failed','usage':{}})
        self.assertEqual(row['turn']['usage']['modelRequestCount'],2)
        self.assertEqual(row['turn']['usage']['modelErrorCount'],1)
        self.assertIn('prompt_tokens',row['turn']['usageDiagnostics']['incompleteCounters'])


if __name__=='__main__':unittest.main()
