"""Native relay → isolated local/website auxiliary HTTP fixtures; no real 8014 POST."""
import copy
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import auxiliary
from deeksuck_models import DeekSuckModels
from native import InferenceHandler
from omlx import ActiveRequest, ModelError

MODEL = 'qwen3.5-9b-abliterated-4bit'
PINNED_COMPACT = ('CRITICAL: Respond with TEXT ONLY. Do NOT call any tools.\n\n'
    '- Do NOT use Read, Bash, Grep, Glob, Edit, Write, or ANY other tool.'
    '\n\nYour task is to create a detailed summary of the conversation so far, preserving synthetic evidence.')
USAGE = {'prompt_tokens': 17, 'completion_tokens': 5, 'total_tokens': 22}


def wire_frames(raw):
    return [json.loads(line[5:].strip()) for line in raw.splitlines()
            if line.startswith(b'data:') and line[5:].strip() != b'[DONE]']


class FixtureAuxiliaryHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def raw(self, status, content, kind='application/json'):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(content)))
        self.end_headers();self.wfile.write(content);self.wfile.flush()

    def do_GET(self):
        self.raw(200, json.dumps({'service':'local-context-compactor','model':MODEL}).encode())

    def do_POST(self):
        value = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append((self.path, value, dict(self.headers)))
        if '/auxiliary/title' in self.path or self.path.endswith('/auxiliary/title'):
            title = None if self.server.mode == 'empty_title' else '合成会话标题'
            return self.raw(200, json.dumps({'title':title,'model':MODEL},ensure_ascii=False).encode())
        if self.path.startswith('/primary/'):
            return self.raw(200, b'data: {"choices":[{"delta":{"content":"synthetic main response"}}]}\n\ndata: [DONE]\n\n', 'text/event-stream')
        if self.server.mode == 'status_error':
            return self.raw(503, b'{"error":"synthetic upstream failure"}')
        chunks = [{'choices':[{'index':0,'delta':{'content':'synthetic auxiliary summary'},'finish_reason':None}]}]
        if self.server.mode == 'error_frame':
            chunks.append({'error':{'message':'synthetic worker failure'}})
        elif self.server.mode != 'missing_usage':
            chunks.append({'choices':[{'index':0,'delta':{},'finish_reason':'stop'}],'usage':USAGE})
        raw = b': synthetic heartbeat\n\n' + b''.join(b'data: '+json.dumps(row).encode()+b'\n\n' for row in chunks)
        if self.server.mode != 'incomplete':raw += b'data: [DONE]\n\n'
        self.raw(200, raw, 'text/event-stream')


class AuxiliaryNativeHttpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='natsum-auxiliary-fixture-')
        self.addCleanup(self.temp.cleanup)
        self.target = ThreadingHTTPServer(('127.0.0.1',0), FixtureAuxiliaryHandler)
        self.target.requests=[];self.target.mode='ok'
        self.target_thread=threading.Thread(target=self.target.serve_forever,daemon=True);self.target_thread.start()
        self.addCleanup(self.target.server_close);self.addCleanup(self.target.shutdown)
        config = Path(self.temp.name)/'service.json'
        config.write_text(json.dumps({'model_id':MODEL,'port':self.target.server_port,'max_output_tokens':32768,
            'native_context_tokens':262144,'pipeline_context_tokens':2097152}))
        self.environ=patch.dict(os.environ,{'NATSUM_CONTEXT_CONFIG':str(config)})
        self.environ.start();self.addCleanup(self.environ.stop)
        self.settings=patch.object(auxiliary,'settings',return_value={})
        self.settings.start();self.addCleanup(self.settings.stop)
        original=auxiliary.connection
        def isolated(target,timeout=10):
            # An incorrect default can only fail the fixture; it cannot reach
            # the user's actual service or load a real model.
            self.assertEqual(target['port'],self.target.server_port)
            return original(target,timeout)
        self.connections=patch.object(auxiliary,'connection',side_effect=isolated)
        self.connections.start();self.addCleanup(self.connections.stop)
        target = self.target
        class PrimaryBridge:
            def connection(self,timeout=180,active=None):return http.client.HTTPConnection('127.0.0.1',target.server_port,timeout=timeout)
            def request_path(self,path,active=None):return '/primary'+path
            def _headers(self,active=None):return {'Content-Type':'application/json','Authorization':'Bearer synthetic-primary-only'}
        self.primary=PrimaryBridge()
        self.active=ActiveRequest();self.active.executor='pi'
        self.relay=ThreadingHTTPServer(('127.0.0.1',0),InferenceHandler)
        self.relay.host=f'127.0.0.1:{self.relay.server_port}';self.relay.token='synthetic-native-relay-token'
        self.relay.active=self.active;self.relay.bridge=self.primary
        self.relay.payload={'model':'primary-model','messages':[{'role':'user','content':'synthetic foreground request'}],
            'nativeRuntime':True}
        self.relay.kernel=None;self.relay.native_mcp=False;self.relay.lock=threading.Lock()
        self.relay.started=False;self.relay.model_active=0;self.relay.issue=None;self.relay.usage={}
        self.relay_thread=threading.Thread(target=self.relay.serve_forever,daemon=True);self.relay_thread.start()
        self.addCleanup(self.relay.server_close);self.addCleanup(self.relay.shutdown)

    def post(self,path,body,headers=None):
        conn=http.client.HTTPConnection('127.0.0.1',self.relay.server_port,timeout=3)
        try:
            conn.request('POST',path,json.dumps(body,ensure_ascii=False).encode(),
                {'Authorization':'Bearer '+self.relay.token,'Content-Type':'application/json',**(headers or {})})
            response=conn.getresponse();return response.status,response.read()
        finally:conn.close()

    def remote(self):
        base=f'http://127.0.0.1:{self.target.server_port}'
        account=SimpleNamespace(port=self.target.server_port,
            target=lambda:{'scheme':'http','host':'127.0.0.1','port':self.target.server_port,'prefix':'/website','url':base+'/website'},
            _get=lambda token:{'site_cookie':'synthetic-owner-one','csrf':'synthetic-owner-one-csrf'} if token=='local-owner-one' else None)
        self.active.model_bridge=DeekSuckModels(account,'local-owner-one')

    def body(self,path,*,title=False,stream=False):
        base={'model':MODEL+'-title' if title else MODEL,'stream':stream}
        if path.startswith('/v1/responses'):
            return {**base,'instructions':'Preserve synthetic decisions','input':[{'role':'user','content':'synthetic history'}]}
        return {**base,'messages':[{'role':'user','content':'synthetic history'}]}

    def test_local_native_http_three_wire_formats_keep_usage_and_terminal(self):
        for path in ('/v1/chat/completions','/v1/responses','/v1/messages'):
            with self.subTest(path=path):
                status,raw=self.post(path,self.body(path,stream=True))
                self.assertEqual(status,200,raw)
                frames=wire_frames(raw)
                if path=='/v1/responses':
                    self.assertEqual(frames[-1]['type'],'response.completed')
                    self.assertEqual(frames[-1]['response']['usage'],{'input_tokens':17,'output_tokens':5,'total_tokens':22})
                elif path=='/v1/messages':
                    self.assertEqual(frames[-1]['type'],'message_stop')
                    self.assertEqual(frames[-2]['usage'],{'output_tokens':5})
                else:
                    self.assertIn(b'data: [DONE]',raw)
                    self.assertEqual(frames[-1]['usage'],USAGE)
                self.assertEqual(self.relay.usage,USAGE)
                self.assertEqual(self.relay.model_active,0)
                target,body,headers=self.target.requests[-1]
                self.assertEqual(target,'/v1/chat/completions')
                self.assertEqual((body['model'],body['max_tokens'],body['stream']),(MODEL,32768,True))
                self.assertNotIn('Authorization',headers)

    def test_remote_uses_same_owner_auxiliary_prefix_without_primary_fallback(self):
        self.remote()
        status,raw=self.post('/v1/responses',self.body('/v1/responses'))
        self.assertEqual(status,200,raw)
        self.assertEqual(json.loads(raw)['usage']['output_tokens'],5)
        path,body,headers=self.target.requests[-1]
        self.assertEqual(path,'/website/api/harness/auxiliary/v1/chat/completions')
        self.assertEqual(headers['Cookie'],'deeksuck_session=synthetic-owner-one')
        self.assertEqual(headers['X-CSRF-Token'],'synthetic-owner-one-csrf')
        self.assertNotIn('Authorization',headers)
        self.assertEqual(body['model'],MODEL)
        self.target.mode='status_error'
        status,_=self.post('/v1/responses',self.body('/v1/responses'))
        self.assertEqual(status,502)
        self.assertFalse(any(path.startswith('/primary/') for path,_,_ in self.target.requests))

    def test_title_all_formats_local_and_remote_never_invent_usage(self):
        for remote in (False,True):
            if remote:self.remote()
            for path in ('/v1/chat/completions','/v1/responses','/v1/messages'):
                for streaming in (False,True):
                    with self.subTest(remote=remote,path=path,stream=streaming):
                        status,raw=self.post(path,self.body(path,title=True,stream=streaming))
                        self.assertEqual(status,200,raw)
                        self.assertNotIn(b'"usage"',raw)
                        self.assertIn('合成会话标题',raw.decode())
                        target,body,_=self.target.requests[-1]
                        self.assertEqual(target,'/website/api/harness/auxiliary/title' if remote else '/v1/auxiliary/title')
                        self.assertEqual(body,{'text':'synthetic history'})

    def test_official_zcode_title_purpose_uses_same_9b_with_primary_model_name(self):
        self.active.executor='zcode'
        for remote in (False,True):
            if remote:self.remote()
            body={'model':'primary-model','stream':True,'messages':[{'role':'user','content':'synthetic history'}]}
            status,raw=self.post('/v1/chat/completions',body,{'x-zcode-query-source':'session_title'})
            self.assertEqual(status,200,raw);self.assertIn('合成会话标题',raw.decode())
            self.assertEqual(self.target.requests[-1][0],'/website/api/harness/auxiliary/title' if remote else '/v1/auxiliary/title')
            self.assertFalse(any(path.startswith('/primary/') for path,_,_ in self.target.requests))

    def test_failure_and_missing_terminal_or_usage_do_not_commit_or_retry_primary(self):
        for mode in ('status_error','missing_usage','incomplete','error_frame'):
            with self.subTest(mode=mode):
                self.active=ActiveRequest();self.active.executor='pi';self.relay.active=self.active
                self.relay.auxiliary_phase=False;self.relay.auxiliary_failed=False
                self.target.mode=mode
                before=len(self.target.requests)
                status,raw=self.post('/v1/responses',self.body('/v1/responses',stream=True))
                self.assertEqual(len(self.target.requests),before+1)
                self.assertNotIn(b'response.completed',raw)
                self.assertTrue(status==502 or b'"error"' in raw)
                # The HTTP body may arrive before InferenceHandler's finally runs.
                deadline=time.monotonic()+2
                while self.relay.model_active and time.monotonic()<deadline:time.sleep(.01)
                self.assertEqual(self.relay.model_active,0)
        self.assertFalse(any(path.startswith('/primary/') for path,_,_ in self.target.requests))

    def test_ordinary_chat_keywords_stay_on_primary_outside_explicit_zcode_phase(self):
        for executor in ('pi','dsh','opencode','codex','loop','zcode','claude'):
            with self.subTest(executor=executor):
                self.active.executor=executor
                self.relay.auxiliary_phase=executor!='zcode'
                status,raw=self.post('/v1/chat/completions',{'model':'primary-model','stream':True,
                    'messages':[{'role':'user','content':'Please summarize and compact the project documentation'}]})
                self.assertEqual(status,200,raw)
                self.assertIn(b'synthetic main response',raw)
                self.assertEqual(self.target.requests[-1][0],'/primary/v1/chat/completions')

    def test_zcode_phase_does_not_reclassify_native_memory_work_as_compaction(self):
        self.active.executor='zcode'
        self.assertEqual(self.post('/native/auxiliary-phase',{'active':True})[0],200)
        status,raw=self.post('/v1/chat/completions',{'model':'primary-model','messages':[
            {'role':'user','content':'You are now acting as the memory extraction subagent. Analyze the synthetic fixture.'}]})
        self.assertEqual(status,200,raw)
        self.assertEqual(self.target.requests[-1][0],'/primary/v1/chat/completions')
        self.assertEqual(self.target.requests[-1][1]['model'],'primary-model')

    def test_failure_is_sticky_for_current_run_after_phase_off_but_new_run_can_chat(self):
        self.active.executor='zcode'
        self.assertEqual(self.post('/native/auxiliary-phase',{'active':True})[0],200)
        self.target.mode='status_error'
        self.assertEqual(self.post('/v1/chat/completions',self.body('/v1/chat/completions'))[0],502)
        self.assertTrue(self.active.auxiliary_failed)
        self.assertEqual(self.post('/native/auxiliary-phase',{'active':False})[0],200)
        self.target.mode='ok';before=len(self.target.requests)
        ordinary={'model':'primary-model','messages':[{'role':'user','content':'synthetic next normal task'}]}
        self.assertEqual(self.post('/v1/chat/completions',ordinary)[0],502)
        self.assertEqual(len(self.target.requests),before)
        # NativeActor resets these only when the next distinct run is ready.
        self.active=ActiveRequest();self.active.executor='zcode';self.relay.active=self.active
        self.relay.auxiliary_phase=False;self.relay.auxiliary_failed=False
        status,raw=self.post('/v1/chat/completions',ordinary)
        self.assertEqual(status,200,raw)
        self.assertIn(b'synthetic main response',raw)
        self.assertEqual(self.target.requests[-1][0],'/primary/v1/chat/completions')

    def test_structural_codex_loop_and_pinned_claude_requests_use_9b(self):
        cases=[('codex',{'model':'primary-model','input':'synthetic history','client_metadata':{'request_kind':'compaction'}},'/v1/responses',{}),
               ('codex',{'model':'primary-model','input':'synthetic history'},'/v1/responses',{'x-codex-turn-metadata':'{"request_kind":"compaction"}'}),
               ('loop',{'model':'primary-model','messages':[{'role':'system','content':auxiliary.LOOP_SUMMARY_SYSTEM},{'role':'user','content':'fixture'}]},'/v1/chat/completions',{}),
               ('zcode',{'model':'primary-model','messages':[{'role':'user','content':PINNED_COMPACT}]},'/v1/chat/completions',{}),
               ('claude',{'model':'primary-model','messages':[{'role':'user','content':PINNED_COMPACT}]},'/v1/messages',{})]
        self.relay.auxiliary_phase=True
        for executor,body,path,headers in cases:
            with self.subTest(executor=executor,path=path):
                self.active.executor=executor
                status,raw=self.post(path,body,headers)
                self.assertEqual(status,200,raw)
                self.assertEqual(self.target.requests[-1][0],'/v1/chat/completions')
                self.assertEqual(self.target.requests[-1][1]['model'],MODEL)


class AuxiliaryProjectionTests(unittest.TestCase):
    def test_anthropic_tools_are_evidence_images_are_markers_and_original_is_immutable(self):
        body={'system':[{'type':'text','text':'native instructions'}], 'messages':[
            {'role':'assistant','content':[{'type':'tool_use','id':'tool-id','name':'read_file','input':{'path':'fixture.py'}}]},
            {'role':'user','content':[{'type':'tool_result','tool_use_id':'tool-id','content':[
                {'type':'text','text':'synthetic tool evidence'},
                {'type':'image','source':{'type':'base64','media_type':'image/png','data':'BASE64_MUST_NOT_ENTER_SUMMARY'}}]}]}]}
        before=copy.deepcopy(body)
        messages=auxiliary.summary_messages('/v1/messages',body)
        result='\n'.join(m['content'] for m in messages)
        self.assertIn('read_file',result);self.assertIn('fixture.py',result)
        self.assertIn('synthetic tool evidence',result);self.assertIn('tool-id',result)
        self.assertIn(auxiliary.IMAGE_EVIDENCE,result)
        self.assertNotIn('BASE64_MUST_NOT_ENTER_SUMMARY',result)
        self.assertEqual(body,before)

    def test_count_tokens_and_unmarked_claude_never_generate_auxiliary_text(self):
        active=SimpleNamespace(executor='claude');server=SimpleNamespace(auxiliary_phase=True)
        with patch.object(auxiliary,'auxiliary_config',return_value={'model_id':MODEL}):
            self.assertFalse(auxiliary.is_compaction('/v1/messages/count_tokens',{'model':MODEL,'messages':[]},{},active,server))
            self.assertFalse(auxiliary.is_compaction('/v1/messages',{'model':'primary','messages':[{'role':'user','content':'ordinary request'}]}, {},active,server))
            server.auxiliary_phase=False
            self.assertFalse(auxiliary.is_compaction('/v1/messages',{'model':'primary','messages':[{'role':'user','content':PINNED_COMPACT}]},{},active,server))
            server.auxiliary_phase=True
            self.assertTrue(auxiliary.is_compaction('/v1/messages',{'model':'primary','messages':[
                {'role':'user','content':[{'type':'text','text':PINNED_COMPACT}]}]},{},active,server))


if __name__=='__main__':unittest.main()

class AuxiliaryGoogleTests(AuxiliaryNativeHttpTests):
    def setUp(self):
        super().setUp()
        self.active.model_api_type='google-generative-ai'
    def test_google_generation_summary_and_count_tokens_exclusion(self):
        path='/v1beta/models/'+MODEL+':streamGenerateContent?alt=sse'
        body={'contents':[{'role':'user','parts':[{'text':'Neutral summary source'},{'inlineData':{'mimeType':'image/png','data':'PRIVATE-FIXTURE-IMAGE'}}]}]}
        status,raw=self.post(path,body,{'x-goog-api-key':self.relay.token})
        self.assertEqual(status,200,raw)
        frames=wire_frames(raw)
        self.assertEqual(frames[0]['candidates'][0]['content']['parts'][0]['text'],'synthetic auxiliary summary')
        request=self.target.requests[-1]
        self.assertEqual(request[0],'/v1/chat/completions');self.assertEqual(request[1]['model'],MODEL)
        self.assertNotIn('PRIVATE-FIXTURE-IMAGE',json.dumps(request[1]))
        self.assertFalse(auxiliary.is_compaction('/v1beta/models/'+MODEL+':countTokens',{}, {},self.active,self.relay))
        self.assertFalse([p for p,_,_ in self.target.requests if p.startswith('/primary')])
    def test_google_interactions_summary_current_stream_and_failure(self):
        path='/v1beta/interactions'
        status,raw=self.post(path,{'model':MODEL,'input':'Neutral summary source','stream':True},{'x-goog-api-key':self.relay.token})
        self.assertEqual(status,200,raw)
        frames=wire_frames(raw)
        self.assertIn('step.delta',[f['event_type'] for f in frames]);self.assertEqual(frames[-1]['event_type'],'interaction.completed')
        self.assertEqual(frames[-1]['interaction']['usage']['total_tokens'],22)
        self.target.mode='status_error'
        status,raw=self.post(path,{'model':MODEL,'input':'Neutral summary source','stream':True},{'x-goog-api-key':self.relay.token})
        self.assertIn(status,(502,503),raw)
        self.assertFalse([p for p,_,_ in self.target.requests if p.startswith('/primary')])
    def test_google_generation_title_uses_same_auxiliary_title_service(self):
        path='/v1beta/models/'+MODEL+'-title:streamGenerateContent?alt=sse'
        status,raw=self.post(path,{'contents':[{'role':'user','parts':[{'text':'Neutral fixture title'}]}]},{'x-goog-api-key':self.relay.token})
        self.assertEqual(status,200,raw)
        self.assertIn('合成会话标题',raw.decode())
        self.assertEqual(self.target.requests[-1][0],'/v1/auxiliary/title')
