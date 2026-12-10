#!/usr/bin/env python3
"""End-to-end check with only a temporary loopback OpenAI-compatible mock."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / 'backend/natsum-opencode/runner.mjs'


class Mock(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_GET(self):
        # The runner's idle gate polls the private relay status endpoint, exactly
        # like the Natsum service implements it.
        if self.path == '/native/status':
            raw = json.dumps({'modelActive': 0, 'auxiliaryFailed': False}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_error(404)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        body = json.loads(raw)
        self.server.calls.append((self.path, body))
        if self.path != '/v1/chat/completions' or self.headers.get('Authorization') != 'Bearer fake-task-key':
            self.send_error(403)
            return
        base = {'id': 'mock', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'fake-model'}
        frames = [
            {**base, 'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': 'fixed mock response'}, 'finish_reason': None}]},
            {**base, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}],
             'usage': {'prompt_tokens': 7, 'completion_tokens': 3, 'total_tokens': 10}},
        ]
        data = ''.join('data: ' + json.dumps(frame) + '\n\n' for frame in frames) + 'data: [DONE]\n\n'
        data = data.encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class OpenCodeRelayTest(unittest.TestCase):
    def exercise_one_model_call_and_completion(self, prompt):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Mock)
        server.calls = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        # The runner keeps its native session under runtime.profile; without an
        # owned profile it would write session.json into the checkout and leak
        # state between exercises. Isolate profile and workspace per exercise.
        temporary = tempfile.mkdtemp(prefix='natsum-opencode-relay-')
        self.addCleanup(shutil.rmtree, temporary, True)
        profile = Path(temporary) / 'profile'
        work = Path(temporary) / 'work'
        profile.mkdir()
        work.mkdir()
        env = dict(os.environ, NATSUM_OPENAI_BASE_URL='http://127.0.0.1:%d/v1' % server.server_port,
                   NATSUM_OPENAI_API_KEY='fake-task-key',
                   NATSUM_NATIVE_PROFILE=str(profile), HOME=str(profile),
                   XDG_CONFIG_HOME=str(profile / 'config'), XDG_DATA_HOME=str(profile / 'data'),
                   XDG_STATE_HOME=str(profile / 'state'), XDG_CACHE_HOME=str(profile / 'cache'))
        env.pop('NATSUM_PARENT_SANDBOX', None)
        env.pop('NATSUM_AUX_MODEL', None)
        payload = {'model': 'fake-model', 'messages': [{'role': 'user', 'content': prompt}],
                   'reasoning_effort': 'high', 'max_tokens': 64, 'stream': True,
                   'stream_options': {'include_usage': True},
                   'limits': {'contextWindow': 4096, 'maxOutputTokens': 64}}
        try:
            proc = subprocess.run(['node', str(RUNNER)], input=json.dumps(payload) + '\n', text=True,
                                  capture_output=True, env=env, cwd=str(work), timeout=90)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(proc.returncode, 0, msg=str(events))
        self.assertEqual(events[-1]['kind'], 'done', msg=str(events))
        self.assertIn('fixed mock response', ''.join(e.get('text', '') for e in events if e['kind'] == 'text'))
        # ACP's built-in title agent may spend one tool-less request naming a new
        # session (the standalone bridge's fixed local title never did). The
        # conversation turn itself must be exactly one tool-carrying request.
        conversation = [(path, body) for path, body in server.calls if body.get('tools')]
        self.assertEqual(len(conversation), 1, msg='unexpected conversation requests: ' + str(len(server.calls)))
        background = [body for _, body in server.calls if not body.get('tools')]
        self.assertLessEqual(len(background), 1, msg='unexpected background requests: ' + str(len(server.calls)))
        path, body = conversation[0]
        self.assertEqual(path, '/v1/chat/completions')
        self.assertEqual(body['model'], 'fake-model')
        self.assertEqual(body['max_tokens'], 64)
        self.assertEqual(body['reasoning_effort'], 'high')
        self.assertTrue(body['stream'])
        self.assertEqual([e['usage'] for e in events if e['kind'] == 'usage'],
                         [{'prompt_tokens': 7, 'completion_tokens': 3, 'total_tokens': 10}])

    def test_one_model_call_and_completion(self):
        self.exercise_one_model_call_and_completion('Natsum mock user input')

    def test_long_message_does_not_trigger_background_summary(self):
        self.exercise_one_model_call_and_completion('synthetic input ' * 400)


if __name__ == '__main__':
    unittest.main()
