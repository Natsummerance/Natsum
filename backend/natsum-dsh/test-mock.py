"""Isolated local mock of the Natsum native runner and its outer sandbox."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend/natsum-service'))
from native import sandbox

requests = []
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass
    def do_POST(self):
        requests.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        chunks = [
            {'id':'mock','object':'chat.completion.chunk','created':1,'model':'test-model','choices':[{'index':0,'delta':{'role':'assistant','content':'固定回复'},'finish_reason':None}]},
            {'id':'mock','object':'chat.completion.chunk','created':1,'model':'test-model','choices':[{'index':0,'delta':{},'finish_reason':'stop'}]},
            {'id':'mock','object':'chat.completion.chunk','created':1,'model':'test-model','choices':[],'usage':{'prompt_tokens':3,'completion_tokens':2,'total_tokens':5}},
        ]
        for chunk in chunks: self.wfile.write(('data: '+json.dumps(chunk,ensure_ascii=False)+'\n\n').encode())
        self.wfile.write(b'data: [DONE]\n\n')

server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
try:
    with tempfile.TemporaryDirectory(prefix='natsum-dsh-mock-') as temp:
        work = Path(temp) / 'work'; work.mkdir()
        node = shutil.which('node')
        env = {'HOME':temp, 'TMPDIR':temp, 'PATH':os.pathsep.join([str(Path(node).parent), '/usr/bin', '/bin', '/usr/sbin', '/sbin']),
               'LANG':'en_US.UTF-8','TERM':'dumb','NO_COLOR':'1','NO_PROXY':'127.0.0.1,localhost',
               'NATSUM_PARENT_SANDBOX':'1','NATSUM_OPENAI_BASE_URL':f'http://127.0.0.1:{server.server_port}/v1',
               'NATSUM_OPENAI_API_KEY':'mock-token'}
        cmd = sandbox([node, str(ROOT/'backend/natsum-dsh/runner.mjs')])
        payload = {'model':'test-model','messages':[{'role':'user','content':'固定测试'}], 'reasoning_effort':'high', 'max_tokens':64, 'stream':True}
        result = subprocess.run(cmd, cwd=work, env=env, input=json.dumps(payload)+'\n', capture_output=True, text=True, timeout=40)
        print('runner exit:',result.returncode,'events:',result.stdout.strip(),'stderr:',result.stderr[:1000])
        print('mock requests:',[p for p,_ in requests])
        assert result.returncode == 0
        events = [json.loads(line) for line in result.stdout.splitlines()]
        assert len(requests) == 1 and requests[0][0] == '/v1/chat/completions'
        request = requests[0][1]
        assert request.get('model') == 'test-model'
        assert request.get('tools') in (None, [])
        assert request.get('reasoning_effort') == 'high'
        assert request.get('max_tokens') == 64, request
        assert any(event.get('kind') == 'text' and event.get('text') == '固定回复' for event in events)
        assert events[-1].get('kind') == 'done'
finally:
    server.shutdown();server.server_close();thread.join()
