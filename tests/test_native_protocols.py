"""Actual original kernels against disposable protocol peers; no real model/API key."""
import http.server,json,os,signal,subprocess,threading,unittest
from pathlib import Path
from urllib.parse import urlsplit
import test_native_harness as base

class ProtocolPeer(base.MockModel):
    def do_POST(self):
        if '/models/' not in self.path and '/interactions' not in self.path:return super().do_POST()
        body=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))));self.server.calls.append((self.path,body))
        if ':countTokens' in self.path:return self.send_json({'totalTokens':30})
        text='fixed native response'
        if '/interactions' in self.path:
            frames=[{'event_type':'interaction.created','interaction':{'id':'fixture','status':'in_progress','model':'fixture-model'}},
                {'event_type':'step.start','index':0,'step':{'type':'model_output'}},
                {'event_type':'step.delta','index':0,'delta':{'type':'text','text':text}},
                {'event_type':'step.stop','index':0},
                {'event_type':'interaction.completed','interaction':{'id':'fixture','status':'completed','outputs':[{'type':'text','text':text}],'usage':{'total_input_tokens':30,'total_output_tokens':3,'total_tokens':33}}}]
            raw=''.join('event: '+f['event_type']+'\ndata: '+json.dumps(f)+'\n\n' for f in frames).encode()
        else:
            frame={'candidates':[{'index':0,'content':{'role':'model','parts':[{'text':text}]},'finishReason':'STOP'}],'usageMetadata':{'promptTokenCount':30,'candidatesTokenCount':3,'totalTokenCount':33},'modelVersion':'fixture-model'}
            raw=('data: '+json.dumps(frame)+'\n\n').encode()
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)

class NativeProtocolTests(unittest.TestCase):
    def setUp(self):
        self.fixture=base.NativeHarness('test_pi');self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.fixture.server.RequestHandlerClass=ProtocolPeer
    def check(self,kernel,api,path):
        fixture=self.fixture;fixture.prepare(kernel)
        fixture.native_data['runtime']['modelApiType']=api
        fixture.native_data['runtime']['modelApiBasePath']='/v1beta' if api.startswith('google-') else '/v1'
        process=subprocess.Popen(fixture.native_command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,cwd=fixture.work,env=fixture.native_env,start_new_session=True)
        try:
            stdout,stderr=process.communicate(json.dumps(fixture.native_data)+'\n',timeout=15)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGTERM)
            stdout,stderr=process.communicate(timeout=4)
        finally:
            try:os.killpg(process.pid,signal.SIGTERM)
            except ProcessLookupError:pass
        process.stdout_text,process.stderr_text=stdout,stderr
        frames=[json.loads(line) for line in process.stdout_text.splitlines() if line.startswith('{')]
        if kernel=='zcode' and api.startswith('google-'):
            self.assertEqual(process.returncode,1,frames)
            self.assertIn('does not support provider API',json.dumps(frames))
            self.assertFalse(fixture.server.calls)
            return
        self.assertEqual(process.returncode,0,(kernel,api,frames[-5:],process.stderr_text[-500:]))
        self.assertIn('fixed native response',''.join(f.get('text','') for f in frames if f['kind']=='text'),(kernel,api,frames[-5:],fixture.server.calls[-1:]))
        paths=[urlsplit(p).path for p,_ in fixture.server.calls]
        self.assertIn(path,paths)
        self.assertFalse(any('/v1/v1/' in p or '/v1beta/v1beta/' in p for p in paths),paths)

for kernel,apis in {'pi':['openai-responses','anthropic-messages','google-generative-ai'],
                    'dsh':['openai-responses','anthropic-messages','google-generative-ai'],
                    'opencode':['openai-responses','anthropic-messages','google-generative-ai','google-interactions'],
                    'zcode':['openai-responses','anthropic-messages','google-generative-ai','google-interactions']}.items():
    for api in apis:
        path={'openai-responses':'/v1/responses','anthropic-messages':'/v1/messages',
              'google-generative-ai':'/v1beta/models/fixture-model:streamGenerateContent',
              'google-interactions':'/v1beta/interactions'}[api]
        setattr(NativeProtocolTests,'test_'+kernel+'_'+api.replace('-','_'),lambda self,kernel=kernel,api=api,path=path:self.check(kernel,api,path))
