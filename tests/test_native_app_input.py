"""Original AppControl, Node transport, real CLI process, temporary HTTP model.

NATSUM_APP_INPUT_KERNEL selects an already installed native adapter. No live
model or existing desktop account, plugin data, or user sessions are required.
"""
import http.client
import json
import os
import threading
import time
import unittest

import test_native_services as fixtures
from live_app_input import run_host


class AppInputTests(unittest.TestCase):
    setUp = fixtures.NativeServicesTests.setUp
    call = fixtures.NativeServicesTests.call

    def run_host(self, kernel, reasoning):
        from native import installed
        self.assertTrue(installed(kernel), kernel)
        rows = self.bridge.models()
        self.bridge.models = lambda: [{**r, 'name': 'Fixture model', **(
            {'efforts': ['low', 'high'], 'defaultEffort': 'high'} if reasoning else {})} for r in rows]
        self.server.preferences.call({'patch': {'routeRules': [
            {'provider': 'oMLX', 'model': 'fixture-model', 'task': task, 'executor': kernel}
            for task in ('chat', 'coding', 'arithmetic', 'office')]}, 'expectedRevision': 0}, self.server.history)
        hold = threading.Event()
        self.model.response_for = lambda _: hold.wait(60) and 'fixed native response'
        prefix = '' if reasoning else '/compact '
        first = prefix + 'Neutral extension create fixture'
        second = prefix + 'Neutral extension queued fixture'
        try:
            actual = run_host(self.server, self.work, 'oMLX/fixture-model', first, second, held=True)
            sid = actual['session']
            owner = self.server.native_services
            self.assertEqual(list(owner.sessions), [sid])
            self.assertEqual(owner.sessions[sid]['executor'], kernel)
            self.assertEqual(owner.sessions[sid]['projectId'], actual['project'])
            self.assertEqual(owner.sessions[sid]['selection'].get('options', {}).get('reasoningLevel'),
                             'high' if reasoning else None)
            sources = [{'kind': 'extension', 'pluginId': p + '@fixture'} for p in ('first', 'second')]
            queue = self.server.runs.queue_state(sid)['items']
            self.assertEqual([row['source'] for row in queue], sources[1:])
        finally:
            hold.set()
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            with self.server.runs.lock:
                if all(self.server.runs.rows.get(k, {}).get('done') for k in actual['ids']):
                    break
            time.sleep(.04)
        self.assertEqual(list(self.server.runs.rows), actual['ids'])
        self.assertEqual(self.server.runs.queue_state(sid)['items'], [])
        turns = self.server.history.call({'op': 'load', 'sessionId': sid})['turns']
        self.assertEqual([turn['source'] for turn in turns], sources)
        self.assertEqual([turn['state'] for turn in turns], ['completedSuccess'] * 2)
        self.assertTrue(all('fixed native response' in turn['answer'] for turn in turns))
        rows = owner.projection.conversation_snapshot(sid, 'extension-test')['rows']['window']
        self.assertEqual([row['source'] for row in rows if row['kind'] == 'userInput'], sources)
        self.assertEqual([row['text'] for row in rows if row['kind'] == 'userInput'], [first, second])
        for prompt in (first, second):
            self.assertTrue(any(prompt in json.dumps(body) for _, body in self.model.calls))
        if not reasoning:
            self.assertFalse(any(turn.get('compaction') or turn.get('effort') for turn in turns))

    def test_session_retry_queue_and_original_ui_rows(self):
        self.run_host(os.environ.get('NATSUM_APP_INPUT_KERNEL', 'pi'), True)

    def test_no_reasoning_option(self):
        self.run_host('pi', False)

    def test_public_source_and_malformed_private_writes_rejected(self):
        def submit(arg, private):
            conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=15)
            body = {'method': 'appControl.command', 'args': [arg], 'workspacePath': str(self.work)}
            headers = {'Content-Type': 'application/json', 'Origin': self.server.origin, 'X-Natsum-Intent': '1'}
            if private:
                headers['X-Natsum-Local-Capability'] = self.server.internal_capability
            conn.request('POST', '/v1/natsum/electronHost', json.dumps(body), headers)
            response = conn.getresponse()
            actual = json.load(response)
            conn.close()
            self.assertEqual(response.status, 403, actual)
            self.assertEqual(actual['error']['code'], 'untrusted_extension_source' if private else 'internal_capability_required')

        source = {'kind': 'extension', 'pluginId': 'test@fixture'}
        text = {'text': 'fixture', 'requestedDelivery': 'queue', 'source': source}
        command = {'type': 'sendText', 'sessionId': 'test', 'clientId': 'local:client:extension:test@fixture',
                   'commandId': 'app-control-' + '0' * 64, 'issuedAt': 1, 'payload': text}
        target = {'workspacePath': str(self.work), 'connectionId': 'extension-host:1:test@fixture', 'envelope': command}
        submit(target, False)
        submit(target, True)
        submit({**target, 'connectionId': 'extension-host:1:other@fixture',
                'envelope': {**command, 'payload': {'text': 'fixture', 'requestedDelivery': 'queue'}}}, True)
        for executor in ('auto', 'pi', 'zcode'):
            for envelope in (command, {**command, 'type': 'createSession', 'sessionId': None,
                                         'payload': {'workspaceId': str(self.work), 'firstInput': text}}):
                result = self.call('agent', 'sendConversationCommandV4', {
                    'workspacePath': str(self.work), 'envelope': envelope,
                    '__gloomTrustedV4Connection': {'connectionId': target['connectionId'], 'clientMode': 'desktop-continuous'}
                }, status=403, executor=executor)
                self.assertEqual(result['error']['code'], 'untrusted_extension_source')
        # History writes must not be able to bypass the V4 provenance check.
        turn = dict(id='extension-history', text='fixture', answer='fixture', reasoning='',
                    model='fixture-model', started=1, ended=2, state='completedSuccess', source=source)
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=10)
        conn.request('POST', '/v1/natsum/history', json.dumps(dict(op='append', sessionId='test', turn=turn,
                                                                  expectedTurnCount=0)),
                     {'Content-Type': 'application/json', 'Origin': self.server.origin, 'X-Natsum-Intent': '1'})
        response = conn.getresponse()
        result = json.load(response)
        conn.close()
        self.assertEqual(response.status, 403, result)
        self.assertEqual(result['error']['code'], 'untrusted_extension_source')
        self.assertEqual(self.server.history.call({'op': 'list'})['sessions'], [])
        self.assertFalse(self.model.calls)
        self.assertFalse(getattr(self.server.runs, 'rows', {}))
