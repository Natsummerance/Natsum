"""Complete original Agent factory through HTTP/NativeActors, never real LLMs."""
import http.client
import json
import time
import unittest
from types import SimpleNamespace

import test_native_services as fixture
from native_protocol_owner import NativeProtocolOwner


class OriginalAgentFacadeTests(unittest.TestCase):
    def setUp(self):
        fixture.NativeServicesTests.setUp(self)
        rows=self.bridge.models()
        self.bridge.models=lambda:[dict(row,name='Synthetic model') for row in rows]

    def rpc(self, method, value, *, service='agent', attachment='original-agent-fixture'):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=35)
        connection.request('POST', '/v1/natsum/gloom', json.dumps({
            'service': service, 'method': method, 'args': [value], 'executor': 'zcode',
            'attachmentId': attachment,
        }), {'Content-Type': 'application/json', 'Origin': self.server.origin, 'X-Natsum-Intent': '1'})
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        self.assertEqual(response.status, 200, raw[:2000])
        return json.loads(raw)['value']

    def settled(self, request_id):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            runs = self.server.runs
            rows = runs.snapshot()['runs'] if runs else []
            row = next((row for row in rows if row['requestId'] == request_id), None)
            if row and row['state'] != 'running':
                self.assertEqual(row['state'], 'completedSuccess', row)
                return row
            time.sleep(.03)
        self.fail(('Original native task did not settle', rows))

    def test_public_create_send_events_keep_actual_input_and_one_history_turn(self):
        sid, request_id = 'full-original-public', 'original-public-input'
        target = {'workspacePath': str(self.work), 'sessionId': sid}
        snapshot = self.rpc('createSession', {**target, 'mode': 'yolo', 'titleGenerationEnabled': False,
            'model': {'providerId': 'oMLX', 'modelId': 'fixture-model'}})
        self.assertEqual(snapshot['session']['sessionId'], sid)
        self.assertEqual(snapshot['messages'], [])
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.server.history.call({'op': 'list'})['sessions'], [])
        self.rpc('subscribe', {'id': 'original-events', 'service': 'agent',
            'event': 'onDynamicSessionEvent', 'arg': {**target, 'deliveryKind': 'desktop-continuous'}}, service='events')
        self.rpc('sendPrompt', {**target, 'inputId': request_id, 'content': 'Owned original public fixture',
            'modelSelection': {'providerId': 'oMLX', 'modelId': 'fixture-model'}})
        self.settled(request_id)
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            page = self.rpc('poll', {'id': 'original-events', 'after': 0}, service='events')
            if page['events']: break
            time.sleep(.03)
        self.assertTrue(page['events'], page)
        native_events=[row['value']['event'] for row in page['events'] if row['value'].get('type')=='session.event']
        self.assertTrue(native_events,page)
        self.assertTrue(all(row['sessionId'] == sid for row in native_events))
        turns = self.server.history.call({'op': 'load', 'sessionId': sid})['turns']
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]['id'], request_id)
        self.assertIn('fixed native response', turns[0]['answer'])
        # A late original title is a fact projection, not a second model job.
        owner=self.server.native_services
        native_sid=owner.sessions[sid]['nativeSessionId']
        owner._actor_event(sid,'zcode',{'kind':'native','method':'session.event','params':{
            'sessionId':native_sid,'event':{'sessionId':native_sid,'type':'session.titleUpdated',
                'payload':{'source':'generated','title':'Owned native title'}}}})
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            titles=self.server.history.call({'op':'list'})['sessions']
            if titles[0]['title']=='Owned native title':break
            time.sleep(.02)
        self.assertEqual(titles[0]['title'],'Owned native title')
        self.server.history.call({'op':'title','sessionId':sid,'source':'custom','title':'My custom title'})
        owner.mirror_native_title(sid)
        self.assertEqual(self.server.history.call({'op':'list'})['sessions'][0]['title'],'My custom title')
        self.assertEqual(len(self.server.runs.snapshot()['runs']),1)
        self.rpc('unsubscribe', {'id': 'original-events'}, service='events')

    def test_original_connection_scope_v4_first_input_has_one_real_run(self):
        hello = self.rpc('helloConversationV4', {})
        self.rpc('initializeConversationV4', {'kind': 'clientHello', 'protocolVersion': hello['protocolVersion'],
            'clientId': 'fixture-client', 'clientKind': 'desktop', 'appVersion': 'fixture'})
        sid, request_id = 'original-v4-scope', 'original-v4-first'
        ack = self.rpc('sendConversationCommandV4', {
            'workspacePath': str(self.work), 'envelope': {
                'workspace': {'workspacePath': str(self.work), 'workspaceKey': str(self.work)},
                'clientId': 'fixture-client', 'commandId': request_id, 'sessionId': None,
                'issuedAt': int(time.time()*1000), 'type': 'createSession',
                'payload': {'workspaceId': str(self.work), 'sessionId': sid,
                    'firstInput': {'text': 'Owned original first input',
                        'modelSelection': {'providerId': 'oMLX', 'modelId': 'fixture-model'}, 'mode': 'yolo'}},
            }})
        self.assertEqual(ack['status'], 'accepted', ack)
        self.settled(request_id)
        self.assertEqual(len(self.server.runs.snapshot()['runs']), 1)
        self.assertEqual(len(self.server.history.call({'op': 'load', 'sessionId': sid})['turns']), 1)

    def test_model_free_original_import_keeps_ledger_until_actual_selection(self):
        catalog = self.bridge.models()
        self.bridge.models = lambda: []
        sid = 'original-model-free-import'
        # Exercise the full original factory's private typed transport as well
        # as the public Session importer; no fake model is supplied to either.
        self.rpc('helloConversationV4', {})
        service = self.server.native_services
        snapshot = service._facade('createSession', [{'workspacePath': str(self.work), 'sessionId': sid,
            'titleGenerationEnabled': False, 'importedHistory': {'source': 'claudeCode', 'messages': [
                {'role': 'assistant', 'content': 'Original assistant first', 'timestamp': 1000},
                {'role': 'user', 'content': '', 'timestamp': 2000},
                {'role': 'user', 'content': 'Original imported context', 'timestamp': 3000},
            ]}}], None, 'desktop-continuous', 'model-free-fixture')
        self.assertEqual(snapshot['session']['sessionId'], sid)
        self.assertEqual([row['info']['role'] for row in snapshot['messages']], ['assistant', 'user', 'user'])
        self.assertTrue(service.sessions[sid]['nativeUnboundProfile'])
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.server.history.call({'op': 'list'})['sessions'], [])
        self.bridge.models = lambda: catalog
        self.rpc('sendPrompt', {'workspacePath': str(self.work), 'sessionId': sid,
            'inputId': 'original-import-next', 'content': 'Continue the owned import',
            'modelSelection': {'providerId': 'oMLX', 'modelId': 'fixture-model'}})
        self.settled('original-import-next')
        self.assertIn('Original imported context', json.dumps(self.model.calls[0]))
        self.assertIn('Original assistant first', json.dumps(self.model.calls[0]))
        self.assertEqual(len(self.server.history.call({'op': 'load', 'sessionId': sid})['turns']), 1)


class NativeTypedIdentityTests(unittest.TestCase):
    def test_aliases_only_touch_typed_header_fields_and_managed_directory(self):
        owner = NativeProtocolOwner(SimpleNamespace(sessions={
            'gui-parent': {'nativeSessionId': 'sess_parent'},
            'gui-child': {'nativeSessionId': 'sess_child', 'nativeWorktree': True,
                'workspacePath': '/owned/root', 'cwd': '/owned/worktree'},
        }))
        raw = {'sessions': [{'sessionId': 'sess_child', 'parentSessionId': 'sess_parent',
            'workspace': {'workspacePath': '/owned/worktree', 'workspaceKey': '/owned/worktree'},
            'sessionKind':'fork','createdAt':1000,'title': 'sess_parent'}], 'tool': {'sessionId': 'sess_parent'}}
        view = owner._view(raw)
        child = view['sessions'][0]
        self.assertEqual(child['sessionId'], 'gui-child')
        self.assertEqual(child['parentSessionId'], 'gui-parent')
        self.assertEqual(child['directorySessionId'], 'gui-child')
        self.assertEqual(child['workspace']['workspacePath'], '/owned/root')
        self.assertEqual(child['title'], 'sess_parent')
        self.assertEqual(view['tool'], raw['tool'])
        self.assertEqual(raw['sessions'][0]['workspace']['workspacePath'], '/owned/worktree')


if __name__ == '__main__':
    unittest.main()
