"""Original Registry -> HTTP model directory -> real relay, with loopback SSE peers only."""
import copy
import http.client
import http.server
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from urllib.parse import urlsplit, parse_qs
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend/natsum-service'))
from history import History
from model_services import LocalModelServices
from provider_models import ProviderModels, provider_worker
from service import Server, Workspace

PROTOCOLS = {
    'openai-chat-completions': ('/mock/chat/v1', '/mock/chat/v1/chat/completions', 'reasoning_effort', 'max_tokens'),
    'openai-responses': ('/mock/responses/v1', '/mock/responses/v1/responses', 'reasoning.effort', 'max_output_tokens'),
    'anthropic-messages': ('/mock/anthropic', '/mock/anthropic/v1/messages', 'output_config.effort', 'max_tokens'),
    'google-generative-ai': ('/mock/google/v1beta', '/mock/google/v1beta/models/fixture-model:streamGenerateContent', 'generationConfig.thinkingConfig.thinkingLevel', 'generationConfig.maxOutputTokens'),
    'google-interactions': ('/mock/interactions/v1beta', '/mock/interactions/v1beta/interactions', 'generation_config.thinking_level', 'generation_config.max_output_tokens'),
}

def nested_object(path, value):
    for key in reversed(path.split('.')):
        value = {key: value}
    return value

def nested_value(body, path):
    for key in path.split('.'):
        body = body[key]
    return body

class ModelPeer(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args): pass
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append({'path': self.path, 'headers': dict(self.headers), 'body': body})
        path = urlsplit(self.path).path
        text = getattr(self.server, 'response_text', 'synthetic provider response')
        usage = {'input_tokens': 7, 'output_tokens': 3}
        if path.endswith('/chat/completions'):
            frames = [{'choices': [{'delta': {'content': text}}]}, {'choices': [], 'usage': {'prompt_tokens': 7, 'completion_tokens': 3}}]
            wire = ''.join('data: ' + json.dumps(frame) + '\n\n' for frame in frames) + 'data: [DONE]\n\n'
        elif path.endswith('/responses'):
            frames = [{'type': 'response.output_text.delta', 'delta': text}, {'type': 'response.completed', 'response': {'usage': usage}}]
            wire = ''.join('data: ' + json.dumps(frame) + '\n\n' for frame in frames)
        elif path.endswith('/messages'):
            frames = [{'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': text}}, {'type': 'message_delta', 'usage': usage}, {'type': 'message_stop'}]
            wire = ''.join('data: ' + json.dumps(frame) + '\n\n' for frame in frames)
        elif path.endswith(':streamGenerateContent'):
            frame = {'candidates': [{'content': {'parts': [{'text': text}]}, 'finishReason': 'STOP'}], 'usageMetadata': {'promptTokenCount': 7, 'candidatesTokenCount': 3}}
            wire = 'data: ' + json.dumps(frame) + '\n\n'
        elif path.endswith('/interactions'):
            frames = [{'event_type': 'content.delta', 'delta': {'type': 'text', 'text': text}}, {'event_type': 'interaction.completed', 'interaction': {'status': 'completed', 'usage': usage}}]
            wire = ''.join('data: ' + json.dumps(frame) + '\n\n' for frame in frames)
        else:
            self.send_error(404); return
        encoded = wire.encode()
        self.send_response(200); self.send_header('Content-Type', 'text/event-stream'); self.send_header('Content-Length', str(len(encoded))); self.end_headers(); self.wfile.write(encoded)

class ProviderModelIntegration(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='natsum-provider-models-')
        self.root = Path(self.temporary.name).resolve(); self.work = self.root / 'workspace'; self.work.mkdir()
        self.peer = http.server.ThreadingHTTPServer(('127.0.0.1', 0), ModelPeer); self.peer.calls = []
        self.peer_thread = threading.Thread(target=self.peer.serve_forever, daemon=True); self.peer_thread.start()
        bridge = LocalModelServices(1, '', '', ''); bridge.primary.models = lambda: []; bridge.splash.models = lambda: []
        sock = socket.socket(); sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]; sock.close()
        self.workspace = Workspace(str(self.work)); self.server = Server(port, self.workspace, f'http://127.0.0.1:{port}', omlx=bridge, title_provider=lambda _: None)
        self.server.data_root = str(self.root / 'private'); self.server.history = History(str(self.root / 'private/history.sqlite'), str(self.work), None)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True); self.thread.start()
    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        if self.server.local_features: self.server.local_features.close()
        self.server.history.close(); self.workspace.close(); self.peer.shutdown(); self.peer.server_close(); self.peer_thread.join(); self.temporary.cleanup()
    def post(self, action, body, status=200):
        client = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=30)
        client.request('POST', '/v1/natsum/' + action, json.dumps(body), {'Content-Type': 'application/json', 'Origin': self.server.origin, 'X-Natsum-Intent': '1'})
        response = client.getresponse(); payload = json.loads(response.read()); client.close()
        self.assertEqual(response.status, status, payload.get('error', {}).get('message'))
        return payload.get('value', payload)
    def setting(self, method, *args):
        return self.post('gloom', {'service': 'providerSettings', 'method': method, 'args': list(args)})
    def create(self, protocol, key='synthetic-key-not-real'):
        prefix, _, effort, budget = PROTOCOLS[protocol]
        api = {'type': protocol, 'baseUrl': f'http://127.0.0.1:{self.peer.server_port}{prefix}?region=fixture', 'headers': {'X-Fixture-Provider': protocol}}
        provider = self.setting('createPersonalProvider', {'providerName': 'Synthetic ' + protocol, 'initialConfig': {'access': {'type': 'api-key', 'apiKey': key}, 'api': api}})['providerId']
        model = {'properties': {'contextWindow': 32768}, 'optionSpecs': {
            'reasoningLevel': {'values': ['low', 'high'], 'map': json.dumps(nested_object(effort, 'VALUE')).replace('"VALUE"', 'reasoningLevel')},
            'maxOutputTokens': {'max': 4096, 'map': json.dumps(nested_object(budget, 'VALUE')).replace('"VALUE"', 'maxOutputTokens')},
        }}
        self.setting('addPersonalModel', provider, 'fixture-model', model)
        return provider, api, model
    def text(self, provider, status=200):
        return self.post('modelText', {'workspacePath': str(self.work), 'selection': {'providerId': provider, 'modelId': 'fixture-model', 'options': {'reasoningLevel': 'high', 'maxOutputTokens': 2048}}, 'prompt': 'Synthetic input', 'requestId': 'fixture-' + uuid4().hex}, status)
    def test_five_protocols_registry_directory_url_auth_cel_and_parser(self):
        for protocol, (_, expected_path, effort, budget) in PROTOCOLS.items():
            with self.subTest(protocol=protocol):
                provider, _, _ = self.create(protocol)
                models = self.post('models', {})['models']; model = next(row for row in models if row['provider'] == provider)
                self.assertEqual(model['service'], 'personal'); self.assertEqual(model['apiType'], protocol); self.assertEqual(model['contextWindow'], 32768); self.assertEqual(model['maxOutputTokens'], 4096); self.assertEqual(model['defaultEffort'], 'high')
                self.assertNotIn('synthetic-key-not-real', json.dumps(models))
                result = self.text(provider); self.assertEqual(result['text'], 'synthetic provider response'); self.assertIn('usage', result)
                actual = self.peer.calls[-1]; self.assertEqual(urlsplit(actual['path']).path, expected_path); self.assertEqual(parse_qs(urlsplit(actual['path']).query)['region'], ['fixture'])
                headers = {key.lower(): value for key, value in actual['headers'].items()}
                expected_auth = 'x-api-key' if protocol == 'anthropic-messages' else 'x-goog-api-key' if protocol.startswith('google-') else 'authorization'
                self.assertEqual(headers[expected_auth], ('Bearer ' if expected_auth == 'authorization' else '') + 'synthetic-key-not-real'); self.assertEqual(headers['x-fixture-provider'], protocol)
                self.assertEqual(nested_value(actual['body'], effort), 'high'); self.assertEqual(nested_value(actual['body'], budget), 2048)
                self.setting('deletePersonalProvider', provider)
        self.assertEqual(self.post('history', {'op': 'list'})['sessions'], [])
        self.post('gloom', {'service': 'providerRuntime', 'method': 'listRoutes', 'args': []}, 403)
    def test_provider_declared_no_reasoning_and_exclusive_output_limit(self):
        provider, _, _ = self.create('openai-chat-completions')
        saved = provider_worker(self.server).provider_call('resolveRoute', {'providerId': provider, 'modelId': 'fixture-model'})
        specs = saved['modelConfig']['optionSpecs']
        specs['reasoningLevel'] = {'values': ['none'], 'map': '{}'}
        specs['maxOutputTokens']['map'] = '{"max_completion_tokens": maxOutputTokens}'
        bridge = ProviderModels(self.server, saved)
        active, payload = bridge.begin({'requestId': uuid4().hex, 'model': 'fixture-model',
            'effort': 'none', 'messages': [{'role': 'user', 'content': 'test'}]})
        self.assertNotIn('reasoning_effort', payload)
        output = bridge.map_payload(dict(payload, max_tokens=750, reasoning_effort='high'), active)
        self.assertNotIn('max_tokens', output)
        self.assertNotIn('reasoning_effort', output)
        self.assertEqual(output['max_completion_tokens'], 750)

    def test_edits_disable_delete_and_frozen_route(self):
        provider, api, model = self.create('openai-chat-completions')
        route = provider_worker(self.server).provider_call('resolveRoute', {'providerId': provider, 'modelId': 'fixture-model'})
        frozen = ProviderModels(self.server, route)
        frozen_id = 'frozen-' + uuid4().hex
        active, payload = frozen.begin({'requestId': frozen_id, 'model': 'fixture-model', 'effort': 'high', 'maxOutputTokens': 2048, 'messages': [{'role': 'user', 'content': 'Synthetic frozen input'}]}, route=lambda _: 'model')
        updated_api = {**api, 'baseUrl': f'http://127.0.0.1:{self.peer.server_port}/changed/v1?region=edited'}
        self.setting('savePersonalProviderOverlay', provider, {'access': {'type': 'api-key', 'apiKey': 'synthetic-edited-key'}, 'api': updated_api})
        view = self.setting('getView'); edited = copy.deepcopy(model); edited['properties']['contextWindow'] = 65536; edited['optionSpecs']['maxOutputTokens']['max'] = 8192
        self.setting('savePersonalModelDraft', {'providerId': provider, 'originalModelId': 'fixture-model', 'nextModelId': 'fixture-model', 'personalConfig': edited, 'basedOnRevision': view['revision'], 'useRecommendedConfig': True})
        current = next(row for row in self.post('models', {})['models'] if row['provider'] == provider); self.assertEqual(current['contextWindow'], 65536); self.assertEqual(current['maxOutputTokens'], 8192)
        self.text(provider); self.assertEqual(urlsplit(self.peer.calls[-1]['path']).path, '/changed/v1/chat/completions'); self.assertEqual(self.peer.calls[-1]['headers']['Authorization'], 'Bearer synthetic-edited-key')
        frames = list(frozen.stream(frozen_id, active, payload)); self.assertTrue(any(frame['kind'] == 'done' for frame in frames)); self.assertEqual(urlsplit(self.peer.calls[-1]['path']).path, PROTOCOLS['openai-chat-completions'][1]); self.assertEqual(self.peer.calls[-1]['headers']['Authorization'], 'Bearer synthetic-key-not-real'); self.assertEqual(active.model_limits['maxOutputTokens'], 4096)
        count = len(self.peer.calls); self.setting('setPersonalModelEnabled', provider, 'fixture-model', False); self.assertFalse(any(row['provider'] == provider for row in self.post('models', {})['models'])); self.text(provider, 404); self.assertEqual(len(self.peer.calls), count)
        self.setting('setPersonalModelEnabled', provider, 'fixture-model', True); self.text(provider)
        self.setting('deletePersonalModel', provider, 'fixture-model'); self.text(provider, 404)
        self.setting('deletePersonalProvider', provider); self.assertFalse(any(row['provider'] == provider for row in self.post('models', {})['models']))

if __name__ == '__main__': unittest.main()
