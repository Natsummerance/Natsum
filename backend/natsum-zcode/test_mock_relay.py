#!/usr/bin/env python3
"""End-to-end check with only a temporary loopback OpenAI-compatible mock."""
import json
import os
from pathlib import Path
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / 'backend/natsum-zcode/runner.mjs'


class Mock(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        body = json.loads(raw)
        self.server.calls.append((self.path, body))
        if self.path != '/v1/chat/completions' or self.headers.get('Authorization') != 'Bearer fake-task-key':
            self.send_error(403)
            return
        if getattr(self.server, 'block', False):
            self.server.started.set()
            self.server.release.wait(10)
            try:
                self.send_error(500)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return
        if self.server.failure:
            self.send_error(500)
            return
        base = {'id': 'mock', 'object': 'chat.completion.chunk', 'created': 1, 'model': 'fake-model'}
        frames = [
            {**base, 'choices': [{'index': 0, 'delta': {'role': 'assistant', 'reasoning_content': 'fixed thought'}, 'finish_reason': None}]},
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


class ZCodeRelayTest(unittest.TestCase):
    def exercise_one_model_call_and_completion(self, prompt, failure=False):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Mock)
        server.calls = []
        server.failure = failure
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = dict(os.environ, NATSUM_OPENAI_BASE_URL='http://127.0.0.1:%d/v1' % server.server_port,
                   NATSUM_OPENAI_API_KEY='fake-task-key')
        env.pop('NATSUM_PARENT_SANDBOX', None)
        payload = {'model': 'fake-model', 'messages': [{'role': 'user', 'content': prompt}],
                   'reasoning_effort': 'high', 'max_tokens': 64, 'stream': True,
                   'stream_options': {'include_usage': True},
                   'limits': {'contextWindow': 4096, 'maxOutputTokens': 64}}
        try:
            proc = subprocess.run(['node', str(RUNNER)], input=json.dumps(payload) + '\n', text=True,
                                  capture_output=True, env=env, cwd=ROOT, timeout=90)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
        events = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(server.calls), 1, msg='unexpected model requests: ' + str(len(server.calls)) + ' ' + str(events) + ' stderr=' + proc.stderr)
        if failure:
            self.assertNotEqual(proc.returncode, 0, msg=str(events))
            self.assertEqual(events[-1]['kind'], 'error')
            return
        self.assertEqual(proc.returncode, 0, msg=str(events))
        self.assertEqual(events[-1]['kind'], 'done', msg=str(events))
        self.assertIn('fixed thought', ''.join(e.get('text', '') for e in events if e['kind'] == 'reasoning'))
        self.assertIn('fixed mock response', ''.join(e.get('text', '') for e in events if e['kind'] == 'text'))
        self.assertEqual(server.calls[0][0], '/v1/chat/completions')
        self.assertEqual(server.calls[0][1]['model'], 'fake-model')
        self.assertEqual(server.calls[0][1]['max_tokens'], 64)
        self.assertEqual(server.calls[0][1]['reasoning_effort'], 'high')
        self.assertTrue(server.calls[0][1]['stream'])
        self.assertEqual(server.calls[0][1].get('stream_options'), {'include_usage': True})
        self.assertEqual([e['usage'] for e in events if e['kind'] == 'usage'],
                         [{'prompt_tokens': 7, 'completion_tokens': 3, 'total_tokens': 10}])

    def test_cancellation_stops_worker(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Mock)
        server.calls, server.block = [], True
        server.started, server.release = threading.Event(), threading.Event()
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        env = dict(os.environ, NATSUM_OPENAI_BASE_URL='http://127.0.0.1:%d/v1' % server.server_port,
                   NATSUM_OPENAI_API_KEY='fake-task-key')
        env.pop('NATSUM_PARENT_SANDBOX', None)
        proc = subprocess.Popen(['node', str(RUNNER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=env, cwd=ROOT)
        try:
            payload = {'model': 'fake-model', 'messages': [{'role': 'user', 'content': 'synthetic cancellation'}],
                       'reasoning_effort': 'high', 'max_tokens': 64}
            proc.stdin.write(json.dumps(payload) + '\n')
            proc.stdin.close()
            self.assertTrue(server.started.wait(10), 'mock did not receive request')
            proc.terminate()
            proc.wait(timeout=5)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(len(server.calls), 1)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            server.release.set()
            server.shutdown()
            server.server_close()
            thread.join()
            proc.stdout.close()
            proc.stderr.close()

    def test_provider_failure_does_not_retry(self):
        self.exercise_one_model_call_and_completion('Natsum failure test', failure=True)

    def test_one_model_call_and_completion(self):
        self.exercise_one_model_call_and_completion('Natsum mock user input')

    def test_long_message_does_not_trigger_background_summary(self):
        self.exercise_one_model_call_and_completion('synthetic input ' * 400)


if __name__ == '__main__':
    unittest.main()
