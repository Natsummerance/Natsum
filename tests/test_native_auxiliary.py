"""Actual native compact commands through the private relay to a fake 9B peer."""
import http.server
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_native_harness as fixtures

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend/natsum-service'))
from native import native_stream
from omlx import ActiveRequest,OmlxBridge


class AuxiliaryPeer(http.server.BaseHTTPRequestHandler):
    def log_message(self,*_):pass
    def do_GET(self):
        raw=b'{"model":"qwen3.5-9b-abliterated-4bit"}'
        self.send_response(200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));self.server.calls.append((self.path,body))
        if self.server.fail:
            raw=b'{"error":{"message":"synthetic 9B failure"}}';self.send_response(503)
        else:
            frame={'choices':[{'delta':{'role':'assistant','content':'9B checkpoint: synthetic native task is complete; no pending actions.'},'finish_reason':None}],
                   'usage':{'prompt_tokens':100,'completion_tokens':20,'total_tokens':120}}
            raw=('data: '+json.dumps(frame)+'\n\ndata: [DONE]\n\n').encode();self.send_response(200)
        self.send_header('Content-Type','text/event-stream');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)


class NativeAuxiliary(unittest.TestCase):
    def exercise(self,kernel,fail=False,budget_only=False):
        fixture=fixtures.NativeHarness('test_'+kernel);fixture.setUp();self.addCleanup(fixture.doCleanups)
        aux=http.server.ThreadingHTTPServer(('127.0.0.1',0),AuxiliaryPeer);aux.calls=[];aux.fail=fail
        thread=threading.Thread(target=aux.serve_forever,daemon=True);thread.start()
        self.addCleanup(thread.join);self.addCleanup(aux.server_close);self.addCleanup(aux.shutdown)
        target={'url':f'http://127.0.0.1:{fixture.server.server_port}','scheme':'http','host':'127.0.0.1','port':fixture.server.server_port,'prefix':''}
        aux_target={**target,'url':f'http://127.0.0.1:{aux.server_port}','port':aux.server_port}
        broker=patch('auxiliary.ensure_broker',return_value=aux_target);broker.start();self.addCleanup(broker.stop)
        bridge=OmlxBridge(fixture.server.server_port,'','','');bridge.endpoint=lambda active=None:target;bridge._headers=lambda active=None:{'Content-Type':'application/json'}
        owner=SimpleNamespace(native_actors=None,runs=None)
        def turn(request_id,messages):
            active=ActiveRequest();active.executor=kernel;active.native_owner=owner
            active.model_limits={'contextWindow':486400 if budget_only else 262144,'maxOutputTokens':262144 if budget_only else 2048,'backendContextWindow':1048576}
            active.runtime_context={'workspace':str(fixture.work),'profile':str(fixture.root/'owned'),'sessionId':'native-aux','permission':'danger-full-access','preset':'standard','planMode':False}
            payload={'model':'fixture-model','messages':messages,'stream':True,'max_tokens':2048}
            if budget_only:payload.pop('max_tokens')
            timer=threading.Timer(35,active.cancel);timer.start()
            try:return list(native_stream(bridge,request_id,active,payload))
            finally:timer.cancel()
        try:
            def primary_count():
                def native_memory(body):
                    messages=body.get('messages',[])
                    text=messages[-1].get('content') if messages else None
                    return kernel=='zcode' and bool(body.get('tools')) and isinstance(text,str) and text.startswith('You are now acting as the memory extraction subagent.')
                return sum(not native_memory(body) for _,body in fixture.server.calls)
            first=[{'role':'user','content':'Give the synthetic fixed response.'}]
            result=turn('first',first)
            self.assertTrue(any(f['kind']=='done' for f in result),result[-3:])
            if budget_only:
                request=fixture.server.calls[0][1]
                self.assertEqual(request.get('max_output_tokens',request.get('max_tokens')),128000 if kernel=='claude' else 262144)
                return
            count=primary_count()
            result=turn('compact',[*first,{'role':'assistant','content':'fixed native response'},{'role':'user','content':'/compact'}])
            self.assertTrue(aux.calls,'native compaction did not reach the 9B peer')
            self.assertTrue(all(body['model']=='qwen3.5-9b-abliterated-4bit' for _,body in aux.calls))
            time.sleep(.25)
            self.assertEqual(primary_count(),count,'compaction must never fall back to the main model; independent native memory work keeps its own model')
            self.assertTrue(any(f['kind']==('error' if fail else 'done') for f in result),result[-4:])
            if fail:
                resumed=turn('after-failure',[*first,{'role':'assistant','content':'fixed native response'},{'role':'user','content':'Continue with the normal synthetic response.'}])
                self.assertTrue(any(f['kind']=='done' for f in resumed),resumed[-4:])
                self.assertGreater(primary_count(),count)
        finally:
            if owner.native_actors:owner.native_actors.close()

    def test_codex(self):self.exercise('codex')
    def test_zcode(self):self.exercise('zcode')
    def test_claude(self):self.exercise('claude')
    def test_codex_auxiliary_failure(self):self.exercise('codex',True)
    def test_zcode_auxiliary_failure(self):self.exercise('zcode',True)
    def test_claude_auxiliary_failure(self):self.exercise('claude',True)
    def test_codex_default_budget_matches_pi(self):self.exercise('codex',budget_only=True)
    def test_claude_preserves_its_native_output_ceiling(self):self.exercise('claude',budget_only=True)


if __name__=='__main__':unittest.main()
