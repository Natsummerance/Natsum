"""The official original rows/attachment RPCs, not flattened History replacements."""
import base64
import time
import unittest
import test_native_services as fixture


class ZCodeShareReadTests(unittest.TestCase):
    setUp = fixture.NativeServicesTests.setUp
    call = fixture.NativeServicesTests.call

    def create_import(self, sid):
        self.call('agent', 'createSession', {'workspacePath': str(self.work), 'sessionId': sid, 'mode': 'yolo',
                  'model': {'providerId': 'oMLX', 'modelId': 'fixture-model'}, 'importedHistory': {
                      'source': 'claudeCode', 'messages': [{'role': 'user', 'content': 'Original imported question', 'timestamp': 1000},
                          {'role': 'assistant', 'content': 'Original imported answer', 'timestamp': 2000}]}}, executor='zcode')
        return next(iter(self.server.native_actors.actors.values()))

    def test_original_rows_cold_read_needs_no_model_and_resident_only_does_not_start(self):
        sid = 'cold-share'
        actor = self.create_import(sid)
        scope = {'workspacePath': str(self.work), 'sessionId': sid, 'limit': 200}
        live = self.call('agent', 'conversationRowsRangeV4', scope, executor='zcode')
        self.assertEqual([row['text'] for row in live['rows'] if row['kind'] in ('userInput', 'assistantText')],
                         ['Original imported question', 'Original imported answer'])
        actor.close()
        self.bridge.models = lambda: []
        error = self.call('agent', 'conversationRowsRangeV4', {**scope, 'residency': 'resident-only'}, executor='zcode', status=409)
        self.assertEqual(error['error']['code'], 'proto.sessionNotResident')
        cold = self.call('agent', 'conversationRowsRangeV4', scope, executor='zcode')
        self.assertEqual(cold['rows'], live['rows'])
        workflows = self.call('agent', 'conversationWorkflowRunsV4', {'workspacePath': str(self.work), 'sessionId': sid}, executor='zcode')
        self.assertEqual(workflows['runs'], [])
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.server.history.call({'op': 'list'})['sessions'], [])

    def test_actual_file_attachment_stat_read_and_wrong_row_authorization(self):
        sid = 'file-share'
        actor = self.create_import(sid)
        scope = {'workspacePath': str(self.work), 'sessionId': sid}
        file = self.work / 'owned-share-text.txt'
        content = b'Owned original attachment fixture.'
        file.write_bytes(content)
        ack = actor.request('v4/command', {'workspace': {'workspacePath': str(self.work), 'workspaceKey': str(self.work)},
            'commandId': 'owned-file-input', 'clientId': 'fixture', 'issuedAt': int(time.time()*1000),
            'sessionId': actor.native_session_id, 'type': 'sendText', 'payload': {'text': 'Neutral input with owned file.',
                'attachments': [{'ref': str(file), 'fileName': file.name, 'mime': 'text/plain', 'bytes': len(content)}],
                'modelSelection': {'providerId': 'natsum', 'modelId': 'fixture-model', 'options': {'reasoningLevel': 'none'}}}})
        self.assertEqual(ack['status'], 'accepted', ack)
        deadline = time.monotonic()+8
        while time.monotonic() < deadline:
            runs = self.server.runs.snapshot()['runs'] if self.server.runs else []
            if runs and all(row['state'] != 'running' for row in runs):
                break
            time.sleep(.03)
        self.assertTrue(runs)
        self.assertTrue(all(row['state'] == 'completedSuccess' for row in runs), runs)
        rows = self.call('agent', 'conversationRowsRangeV4', {**scope, 'limit': 200}, executor='zcode')['rows']
        row = next(row for row in rows if row['kind'] == 'userInput' and row.get('attachments'))
        params = {**scope, 'ref': str(file), 'target': {'rowId': row['rowId'], 'entityId': row['entityId']}, 'attachmentIndex': 0}
        self.assertEqual(self.call('agent', 'conversationAttachmentStatV4', params, executor='zcode')['totalBytes'], len(content))
        read = self.call('agent', 'conversationAttachmentReadV4', {**params, 'offset': 0, 'limit': 1024}, executor='zcode')
        self.assertEqual(base64.b64decode(read['dataBase64']), content)
        self.assertIsNone(read['nextOffset'])
        first = next(row for row in rows if row['kind'] == 'userInput' and not row.get('attachments'))
        denied = self.call('agent', 'conversationAttachmentStatV4', {**params, 'target': {
            'rowId': first['rowId'], 'entityId': first['entityId']}}, executor='zcode', status=409)
        self.assertEqual(denied['error']['details']['data']['code'], 'fault.attachment.shareStatNotAuthorized')
        self.assertEqual(file.read_bytes(), content)


if __name__ == '__main__':
    unittest.main()
