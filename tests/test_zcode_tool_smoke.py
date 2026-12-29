#!/usr/bin/env python3
"""Repeatable ZCode kernel smoke test: one real write_file+read_file tool round.

Launches backend/natsum-zcode/runner.mjs exactly like the Natsum service
does (a private relay plus a task-scoped kernel MCP endpoint), scripts a
synthetic model that demands both file tools, and asserts the runner reports
native tool events and the written file really lands in the temporary
workspace.
"""
import http.client
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / 'backend/natsum-zcode/runner.mjs'
MARKER = 'smoke-zcode-tool-round'
TARGET = 'result.txt'


class KernelMcp(http.server.BaseHTTPRequestHandler):
    """The same JSON-RPC wire kernel_mcp.serve_rpc exposes to native kernels."""

    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.handle_request(json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}'))

    def handle_request(self, request):
        method, params = request.get('method'), request.get('params') or {}
        if 'id' not in request:
            self.send_response(202)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        response = {'jsonrpc': '2.0', 'id': request['id']}
        if method == 'initialize':
            response['result'] = {'protocolVersion': params.get('protocolVersion') or '2025-03-26',
                                  'capabilities': {'tools': {}},
                                  'serverInfo': {'name': 'natsum', 'version': '1.0'}}
        elif method == 'tools/list':
            response['result'] = {'tools': [
                {'name': 'write_file', 'description': 'Create or replace a UTF-8 text file.',
                 'inputSchema': {'type': 'object', 'properties': {'path': {'type': 'string'}, 'content': {'type': 'string'}},
                                 'required': ['path', 'content'], 'additionalProperties': False}},
                {'name': 'read_file', 'description': 'Read a UTF-8 text file.',
                 'inputSchema': {'type': 'object', 'properties': {'path': {'type': 'string'}},
                                 'required': ['path'], 'additionalProperties': False}}]}
        elif method == 'tools/call':
            response['result'] = self.call_tool(params.get('name'), params.get('arguments') or {})
        elif method == 'ping':
            response['result'] = {}
        else:
            response['error'] = {'code': -32601, 'message': 'Method not found'}
        raw = json.dumps(response).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def call_tool(self, name, arguments):
        workspace = Path(self.server.workspace)
        value = arguments.get('path')
        resolved = Path(value) if Path(value).is_absolute() else workspace / value
        if name == 'write_file':
            resolved.parent.mkdir(parents=True, exist_ok=True)
            resolved.write_text(str(arguments.get('content', '')))
            payload = {'path': str(resolved), 'created': True}
        elif name == 'read_file':
            if self.server.fail_read:
                return {'content': [{'type': 'text', 'text': MARKER}], 'isError': True}
            text = resolved.read_text()
            payload = {'path': str(resolved), 'content': text, 'bytesRead': len(text.encode())}
        else:
            return {'content': [{'type': 'text', 'text': 'unknown tool ' + str(name)}], 'isError': True}
        return {'content': [{'type': 'text', 'text': json.dumps(payload)}], 'isError': False}


class ModelRelay(http.server.BaseHTTPRequestHandler):
    """Scripted model: write_file, then read_file, then the answer. Title calls pass through."""

    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_GET(self):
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
        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        self.server.steps.append(body)
        try:
            raw = self.script(body)
        except AssertionError as error:
            self.server.failure = str(error)
            raw = json.dumps({'error': {'message': str(error)}}).encode()
            self.send_response(400)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def script(self, body):
        tools = [tool.get('function', tool).get('name', '') for tool in body.get('tools', [])]
        base = {'id': 'smoke', 'object': 'chat.completion.chunk', 'created': 1, 'model': body.get('model', 'smoke')}

        def frame(delta, finish=None):
            return {'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}

        if not tools:
            frames = [frame({'role': 'assistant', 'content': 'file smoke test'}, 'stop')]
        else:
            write = next((name for name in tools if name.endswith('_write_file') or name == 'write_file'), None)
            read = next((name for name in tools if name.endswith('_read_file') or name == 'read_file'), None)
            assert write and read, 'kernel file tools were not offered: ' + str(tools)[:160]
            results = [str(message.get('content', '')) for message in body.get('messages', [])
                       if isinstance(message, dict) and message.get('role') == 'tool']
            newest = results[-1] if results else ''
            if '"created"' in newest:
                frames = [frame({'role': 'assistant', 'tool_calls': [
                    {'index': 0, 'id': 'call_read', 'type': 'function',
                     'function': {'name': read, 'arguments': json.dumps({'path': TARGET})}}]},
                    'tool_calls')]
            elif MARKER in newest:
                frames = [frame({'role': 'assistant', 'content': MARKER}, 'stop')]
            else:
                frames = [frame({'role': 'assistant', 'tool_calls': [
                    {'index': 0, 'id': 'call_write', 'type': 'function',
                     'function': {'name': write, 'arguments': json.dumps({'path': TARGET, 'content': MARKER})}}]},
                    'tool_calls')]
        usage = {'prompt_tokens': 30, 'completion_tokens': 4, 'total_tokens': 34} if tools and frames[-1]['choices'][0].get('finish_reason') == 'stop' else None
        if usage:
            frames.append({'choices': [], 'usage': usage})
        return (''.join('data: ' + json.dumps({**base, **item}) + '\n\n' for item in frames) + 'data: [DONE]\n\n').encode()


class ZcodeToolSmoke(unittest.TestCase):
    def test_write_file_read_file_round_produces_native_tool_events_and_a_real_file(self):
        self.verify_round(False)

    def test_host_error_remains_visible_after_a_successful_mcp_transport(self):
        self.verify_round(True)

    def verify_round(self, fail_read):
        temporary = Path(tempfile.mkdtemp(prefix='natsum-zcode-smoke-')).resolve()
        self.addCleanup(shutil.rmtree, temporary, True)
        workspace, profile = temporary / 'workspace', temporary / 'profile'
        workspace.mkdir()
        profile.mkdir()

        kernel = http.server.ThreadingHTTPServer(('127.0.0.1', 0), KernelMcp)
        kernel.workspace = str(workspace)
        kernel.fail_read = fail_read
        threading.Thread(target=kernel.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        self.addCleanup(kernel.server_close)
        self.addCleanup(kernel.shutdown)

        relay = http.server.ThreadingHTTPServer(('127.0.0.1', 0), ModelRelay)
        relay.steps = []
        relay.failure = ''
        threading.Thread(target=relay.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        self.addCleanup(relay.server_close)
        self.addCleanup(relay.shutdown)

        env = {key: value for key, value in os.environ.items() if key in
               ('PATH', 'LANG', 'TMPDIR', 'HOME', 'SYSTEMROOT', 'SSL_CERT_DIR', 'SSL_CERT_FILE')}
        env.update({
            'NATSUM_OPENAI_BASE_URL': 'http://127.0.0.1:%d/v1' % relay.server_port,
            'NATSUM_OPENAI_API_KEY': 'smoke-task-key',
            'NATSUM_KERNEL_MCP_URL': 'http://127.0.0.1:%d/kernel/smoke' % kernel.server_port,
            'NATSUM_NATIVE_PROFILE': str(profile), 'HOME': str(profile),
            'XDG_CONFIG_HOME': str(profile / 'config'), 'XDG_DATA_HOME': str(profile / 'data'),
            'XDG_STATE_HOME': str(profile / 'state'), 'XDG_CACHE_HOME': str(profile / 'cache'),
        })
        env.pop('NATSUM_PARENT_SANDBOX', None)
        env.pop('NATSUM_AUX_MODEL', None)
        env.pop('NATSUM_WEB_MCP_URL', None)
        payload = {'model': 'smoke-model', 'requestId': 'zcode-smoke-1',
                   'messages': [{'role': 'user',
                                 'content': f'Write {MARKER} to {TARGET} with write_file, then read it back with read_file and reply with its content.'}],
                   'reasoning_effort': 'high', 'max_tokens': 512, 'stream': True,
                   'stream_options': {'include_usage': True},
                   'limits': {'contextWindow': 262144, 'maxOutputTokens': 512},
                   'runtime': {'workspace': str(workspace), 'profile': str(profile), 'sessionId': 'zcode-smoke',
                               'permission': 'danger-full-access', 'operation': 'turn'}}
        proc = subprocess.run(['node', str(RUNNER)], input=json.dumps(payload) + '\n', text=True,
                              capture_output=True, env=env, cwd=str(workspace), timeout=150)
        events = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith('{')]
        self.assertEqual(proc.returncode, 0, msg=str(events[-6:]) + proc.stderr[-800:])
        self.assertTrue(any(event.get('kind') == 'done' for event in events), msg=str(events[-6:]))
        kinds = [event.get('kind') for event in events]
        self.assertNotIn('error', kinds, msg=str([event for event in events if event.get('kind') == 'error']))

        tools = [event for event in events if event.get('kind') == 'tool']
        states = {}
        for event in tools:
            name = str(event.get('name', ''))
            if name.endswith('_write_file') or name == 'write_file':
                states.setdefault('write', set()).add(event.get('state'))
            elif name.endswith('_read_file') or name == 'read_file':
                states.setdefault('read', set()).add(event.get('state'))
        self.assertIn('running', states.get('write', set()), msg=str(tools)[:600])
        self.assertIn('succeeded', states.get('write', set()), msg=str(tools)[:600])
        self.assertIn('running', states.get('read', set()), msg=str(tools)[:600])
        self.assertEqual(states.get('read',set())-{'running'}, {'failed' if fail_read else 'succeeded'},
                         msg=str(tools)[:600])

        written = workspace / TARGET
        self.assertTrue(written.is_file(), 'the tool round did not commit the file')
        self.assertEqual(written.read_text(), MARKER)

        answer = ''.join(event.get('text', '') for event in events if event.get('kind') == 'text')
        self.assertIn(MARKER, answer)
        self.assertEqual(relay.failure, '', msg='the scripted model saw an unexpected exchange')
        conversation = [body for body in relay.steps if body.get('tools')]
        # ZCode may re-issue a step (tool-search/continuation retries); the three
        # scripted phases must all have happened, and nothing beyond retries.
        self.assertGreaterEqual(len(conversation), 3, msg='the scripted tool round did not run')
        self.assertLessEqual(len(conversation), 6, msg='unexpected model traffic: ' + str(len(conversation)))

        state = json.loads((profile / 'session.json').read_text())
        self.assertTrue(state.get('sessionId'), 'the runner did not report its native session')


if __name__ == '__main__':
    unittest.main()