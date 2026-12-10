"""Actual original V4 dispatch, private relay admission, SQLite and native terminals."""
import time
import unittest
from unittest.mock import patch
import native
import test_native_services as fixture


class ZCodeAttributionTests(unittest.TestCase):
    setUp = fixture.NativeServicesTests.setUp
    call = fixture.NativeServicesTests.call

    def test_original_v4_turn_and_memory_use_actual_query_without_resubmission(self):
        sid = 'owned-attribution'
        self.call('agent', 'createSession', {'workspacePath': str(self.work), 'sessionId': sid, 'mode': 'yolo',
                  'model': {'providerId': 'oMLX', 'modelId': 'fixture-model'}}, executor='zcode')
        actor = next(iter(self.server.native_actors.actors.values()))
        seen = []
        original = native.InferenceHandler.do_POST
        def observe(handler):
            if handler.path.startswith('/v1/'):
                seen.append((handler.headers.get('x-zcode-query-source'), handler.headers.get('x-query-id')))
            return original(handler)
        with patch.object(native.InferenceHandler, 'do_POST', observe):
            self.call('tasks', 'sendPrompt', {'taskId': sid, 'content': 'Initial owned native fixture',
                      'queryId': 'owned-first'}, executor='zcode')
            list(self.server.runs.events('owned-first'))
            envelope = {'workspace': {'workspacePath': str(self.work), 'workspaceKey': str(self.work)},
                        'commandId': 'query_original-native-input', 'clientId': 'fixture',
                        'issuedAt': int(time.time()*1000), 'sessionId': actor.native_session_id, 'type': 'sendText',
                        'payload': {'text': 'Original native V4 second input', 'modelSelection': {
                            'providerId': 'natsum', 'modelId': 'fixture-model', 'options': {'reasoningLevel': 'none'}}}}
            ack = actor.request('v4/command', envelope)
            self.assertEqual(ack['status'], 'accepted', ack)
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                rows = self.server.runs.snapshot()['runs']
                if len(rows) == 2 and all(row['state'] == 'completedSuccess' and not row.get('backgroundActive') for row in rows):
                    break
                time.sleep(.03)
            self.assertEqual(len(rows), 2, rows)
            self.assertTrue(all(row['state'] == 'completedSuccess' for row in rows), rows)
            adopted = next(row for row in rows if row['requestId'] != 'owned-first')
            self.assertEqual(adopted['text'], 'Original native V4 second input')
            self.assertEqual(adopted['answer'], 'fixed native response')
            self.assertEqual(len(self.server.history.call({'op': 'load', 'sessionId': sid})['turns']), 2)
            self.assertEqual(actor.request('v4/command', envelope)['status'], 'duplicate')
            self.assertIn(('main_turn', 'original-native-input'), seen)
            # Original memory is an additional model call attributed to the
            # same turn, never a fabricated third user prompt/Run.
            self.assertTrue(all(source != 'project_memory_extract' or query in ('owned-first', 'original-native-input')
                                for source, query in seen), seen)
            self.assertEqual(sum(row['usage']['modelRequestCount'] for row in rows), len(self.model.calls))
            self.assertEqual(len(self.server.runs.snapshot()['runs']), 2)
            self.assertFalse(actor.dead.is_set())


if __name__ == '__main__':
    unittest.main()
