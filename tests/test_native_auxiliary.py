"""Actual native compact commands through the private relay to a fake 9B peer."""
import http.server
import json
import sqlite3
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
from runs import compaction_marker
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
            active.runtime_context={'workspace':str(fixture.work),'profile':str(fixture.root/'owned'),'dataRoot':str(fixture.root),'sessionId':'native-aux','permission':'danger-full-access','preset':'standard','planMode':False}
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
            long_context=kernel in ('pi','loop')
            first=[{'role':'user','content':'Give the synthetic fixed response.'+('x'*2048 if long_context else '')}]
            result=turn('first',first)
            self.assertTrue(any(f['kind']=='done' for f in result),result[-3:])
            if budget_only:
                request=fixture.server.calls[0][1]
                self.assertEqual(request.get('max_output_tokens',request.get('max_tokens')),128000 if kernel=='claude' else 262144)
                return
            if long_context:
                # Pi 使用正常的 keepRecentTokens。构造足量中间轮次，让内核
                # 自行选保留边界，不改原生阈值、不向其账本注入虚假的压缩行。
                for name,text in [('second','fixture-beta. '+('token '*18000)),('third','Keep the last turn verbatim.')]:
                    first.extend([{'role':'assistant','content':'fixed native response'},{'role':'user','content':text}])
                    response=turn(name,first)
                    self.assertTrue(any(f['kind']=='done' for f in response),str(response[-3:])[:512])
                self.assertFalse(aux.calls)
            count=primary_count()
            result=turn('compact',[*first,{'role':'assistant','content':'fixed native response'},{'role':'user','content':'/compact'}])
            self.assertTrue(aux.calls,'native compaction did not reach the 9B peer')
            self.assertTrue(all(body['model']=='qwen3.5-9b-abliterated-4bit' for _,body in aux.calls))
            time.sleep(.25)
            self.assertEqual(primary_count(),count,'compaction must never fall back to the main model; independent native memory work keeps its own model')
            self.assertTrue(any(f['kind']==('error' if fail else 'done') for f in result),result[-4:])
            if long_context:
                markers=[m for f in result if (m:=compaction_marker(f))]
                self.assertEqual(len(aux.calls),1)
                if not fail:
                    self.assertTrue(markers)
                    self.assertEqual((markers[-1]['origin'],markers[-1]['status']),('manual','success'))
                    self.assertGreater(markers[-1]['tokensBefore'],0)
                elif kernel=='pi':
                    self.assertIn('failed',[m['status'] for m in markers])
                    self.assertNotIn('cancelled',[m['status'] for m in markers])
                owner.native_actors.close();owner.native_actors=None
                profile=fixture.root/'owned'
                state_path,=profile.rglob('session.json')
                state=json.loads(state_path.read_text())
                if kernel=='pi':
                    ledger=Path(state['sessionFile']).resolve()
                    self.assertTrue(ledger.is_relative_to(profile.resolve()))
                    checkpoints=[entry for line in ledger.read_text().splitlines()
                                 if (entry:=json.loads(line)).get('type')=='compaction']
                else:
                    ledger,=profile.rglob('sessions.db')
                    self.assertTrue(ledger.resolve().is_relative_to(profile.resolve()))
                    db=sqlite3.connect(ledger.as_uri()+'?mode=ro',uri=True)
                    try:
                        checkpoints=[json.loads(payload) for payload, in db.execute(
                            "SELECT payload FROM session_entries WHERE session_id=? AND json_extract(payload,'$.type')='compaction'",
                            (state['sessionId'],))]
                    finally:db.close()
                self.assertEqual(len(checkpoints),int(not fail))
                if not fail:self.assertIn('9B checkpoint:',str(checkpoints[0]))
                resumed=turn('after-restart',[*first,{'role':'assistant','content':'fixed native response'},
                                             {'role':'user','content':'Continue after the checkpoint.'}])
                self.assertTrue(any(f['kind']=='done' for f in resumed),resumed[-4:])
                wire=str(fixture.server.calls[-1][1]['messages'])
                self.assertEqual(wire.count('9B checkpoint:'),int(not fail))
                self.assertEqual(wire.count('Give the synthetic fixed response.'),int(fail))
                for phrase in ('fixture-beta.','Keep the last turn verbatim.','Continue after the checkpoint.'):
                    self.assertEqual(wire.count(phrase),1,phrase)
                self.assertEqual(primary_count(),count+1)
                self.assertEqual(len(aux.calls),1)
            elif fail:
                resumed=turn('after-failure',[*first,{'role':'assistant','content':'fixed native response'},{'role':'user','content':'Continue with the normal synthetic response.'}])
                self.assertTrue(any(f['kind']=='done' for f in resumed),resumed[-4:])
                self.assertGreater(primary_count(),count)
        finally:
            if owner.native_actors:owner.native_actors.close()

    def test_codex(self):self.exercise('codex')
    def test_zcode(self):self.exercise('zcode')
    def test_claude(self):self.exercise('claude')
    def test_loop(self):self.exercise('loop')
    def test_pi(self):self.exercise('pi')
    def test_pi_auxiliary_failure(self):self.exercise('pi',True)
    def test_loop_auxiliary_failure(self):self.exercise('loop',True)
    def test_codex_auxiliary_failure(self):self.exercise('codex',True)
    def test_zcode_auxiliary_failure(self):self.exercise('zcode',True)
    def test_claude_auxiliary_failure(self):self.exercise('claude',True)
    def test_codex_default_budget_matches_pi(self):self.exercise('codex',budget_only=True)
    def test_claude_preserves_its_native_output_ceiling(self):self.exercise('claude',budget_only=True)


if __name__=='__main__':unittest.main()
