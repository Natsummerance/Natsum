#!/usr/bin/env python3
"""Exercise the real native relay and sandbox with a fixed local mock, never a model."""
import http.server
import json
from pathlib import Path
import sys
import threading

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend/natsum-service'))
import native

class Mock(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.requests.append((self.path, request))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        chunks = [
            {'choices': [{'index': 0, 'delta': {'role': 'assistant', 'reasoning_content': '固定思考'}, 'finish_reason': None}]},
            {'choices': [{'index': 0, 'delta': {'content': '固定回复'}, 'finish_reason': None}]},
            {'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}],
             'usage': {'prompt_tokens': 3, 'completion_tokens': 4, 'total_tokens': 7}},
        ]
        for chunk in chunks:
            chunk.update({'id': 'mock', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'mock-model'})
            self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode())
        self.wfile.write(b'data: [DONE]\n\n')
        self.wfile.flush()

class Active:
    executor = 'loop'
    model_limits = {'maxOutputTokens': 100, 'contextWindow': 4096}
    def __init__(self):
        self.cancelled = threading.Event()
    def bind(self, _connection):
        pass

class Bridge:
    def __init__(self, port):
        self.port = port
    def _headers(self):
        return {'Content-Type': 'application/json'}
    def finish(self, _request_id, _active):
        pass

server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Mock)
server.requests = []
threading.Thread(target=server.serve_forever, daemon=True).start()
payload = {'model': 'mock-model', 'messages': [
    {'role': 'system', 'content': '固定系统指令'},
    {'role': 'user', 'content': '固定历史问题'},
    {'role': 'assistant', 'content': '固定历史回答'},
    {'role': 'user', 'content': '固定问题'},
], 'reasoning_effort': 'high', 'max_tokens': 100, 'stream': True,
   'stream_options': {'include_usage': True}}
try:
    events = list(native.native_stream(Bridge(server.server_port), 'mock-task', Active(), payload))
    assert ''.join(e.get('text', '') for e in events if e['kind'] == 'text') == '固定回复', events
    assert ''.join(e.get('text', '') for e in events if e['kind'] == 'reasoning') == '固定思考', events
    assert any(e.get('usage') == {'prompt_tokens': 3, 'completion_tokens': 4, 'total_tokens': 7} for e in events), events
    assert events[-1] == {'kind': 'done'}, events
    assert len(server.requests) == 1, server.requests
    path, request = server.requests[0]
    assert path == '/v1/chat/completions', path
    assert not any(name in request for name in ('tools', 'functions', 'tool_choice', 'function_call')), request
    assert request['model'] == 'mock-model' and request['reasoning_effort'] == 'high', request
    assert [m['content'] for m in request['messages'][-3:]] == ['固定历史问题', '固定历史回答', '固定问题'], request
    assert any(m.get('role') == 'system' and '固定系统指令' in m.get('content', '') for m in request['messages']), request
    print('Loop native sandbox + relay: fixed text, reasoning, usage and history OK; tools stripped.')
finally:
    server.shutdown()
    server.server_close()
