"""Original factories over synthetic state, including actual RPC events and bytes."""
from http.client import HTTPConnection
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend/natsum-service'))
from local_features import LocalFeatures
from omlx import ModelError


class OriginalExtraServices(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='natsum-extra-services-')
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.work = root / 'project'
        self.work.mkdir()
        self.worker = LocalFeatures(str(self.work), root / 'state')
        self.addCleanup(self.worker.close)

    def call(self, service, method, *args):
        return self.worker.call({'service': service, 'method': method, 'args': list(args)})

    def test_onboarding_persistence_and_device_sync_state(self):
        self.assertTrue(self.call('onboardingRecord', 'shouldOnboard', 'synthetic-device'))
        self.call('onboardingRecord', 'dismissOnboarding', 'synthetic-device')
        self.assertFalse(self.call('onboardingRecord', 'shouldOnboard', 'synthetic-device'))
        records = self.call('onboardingRecord', 'getRecords')
        self.assertEqual(records['decisions'][0]['status'], 'dismissed')
        state = self.call('deviceSyncState', 'recordDeviceSyncResult', {'sourceServerId': 'synthetic-device', 'result': 'success'})
        self.assertEqual(self.call('deviceSyncState', 'getDeviceSyncStates')['synthetic-device'], state)

    def test_original_broadcast_claim_and_event_producer(self):
        self.call('events', 'subscribe', {'id': 'synthetic-broadcast', 'service': 'broadcast', 'event': 'onMessage'})
        message = {'channel': 'gloom-task-updated', 'payload': {'workspacePath': str(self.work)}}
        self.call('broadcast', 'send', message)
        rows = self.call('events', 'poll', {'id': 'synthetic-broadcast', 'after': 0})['events']
        self.assertEqual([row['value'] for row in rows], [message])
        lease = self.call('broadcast', 'acquireClaim', 'synthetic-claim')
        self.assertEqual(lease['status'], 'acquired')
        self.assertEqual(self.call('broadcast', 'acquireClaim', 'synthetic-claim')['status'], 'busy')
        self.call('broadcast', 'releaseClaim', lease['lease'])
        self.assertTrue(self.call('broadcast', 'tryClaim', 'synthetic-claim'))
        self.assertFalse(self.call('broadcast', 'tryClaim', 'synthetic-claim'))

    def test_binary_media_preview_and_attachment_event_use_real_file(self):
        source = self.work / 'synthetic.wav'
        import struct
        content = b'RIFF' + struct.pack('<I', 38) + b'WAVEfmt ' + struct.pack('<IHHIIHH', 16, 1, 1, 8000, 16000, 2, 16) + b'data' + struct.pack('<Ih', 2, 0)
        source.write_bytes(content)
        preview = self.call('mediaPreview', 'prepare', {'path': str(source), 'expectedKind': 'audio'})
        # Gloom's media owner leases a local range URL. Exercise the actual
        # bytes instead of expecting an inline copy in the JSON control reply.
        self.assertEqual(preview['kind'], 'host-range-url')
        self.assertRegex(preview['url'], r'^natsum-files/v1/natsum/media/[a-f0-9]{64}/[a-f0-9]{64}$')
        token = preview['url'].rsplit('/', 1)[-1]
        resource = self.worker.media_resource({'token': token}, None)
        target = urlsplit(resource['url'])
        self.assertEqual((target.scheme, target.hostname, target.path),
                         ('http', '127.0.0.1', '/__gloom_media/' + token))
        connection = HTTPConnection('127.0.0.1', target.port, timeout=5)
        try:
            connection.request('GET', target.path)
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), content)
        finally:
            connection.close()
            self.call('mediaPreview', 'release', {'previewId': preview['previewId']})
        with self.assertRaises(ModelError) as released:
            self.worker.media_resource({'token': token}, None)
        self.assertEqual(released.exception.code, 'media_preview_not_found')
        self.call('events', 'subscribe', {'id': 'synthetic-attachment', 'service': 'promptAttachmentTransfer', 'event': 'onDynamicProgress', 'arg': 'synthetic-op'})
        result = self.call('promptAttachmentTransfer', 'stage', {'operationId': 'synthetic-op', 'sessionId': 'synthetic-session', 'workspacePath': str(self.work), 'localPath': str(source), 'fileName': source.name, 'mime': 'audio/wav'})
        self.assertEqual((result['ref'], result['bytes']), (str(source), len(content)))
        rows = self.call('events', 'poll', {'id': 'synthetic-attachment', 'after': 0})['events']
        # The original local factory uses a zero-copy reference, so it correctly
        # does not invent an upload or upload progress for this local attachment.
        self.assertFalse(result['staged'])
        self.assertEqual(rows, [])
        self.assertTrue(source.exists())

    def test_sync_factories_expose_original_contract_and_isolate_user_profile(self):
        methods = self.call('runtime', 'describe')
        for name in ('skillSync', 'mcpSync', 'pluginSync', 'userConfigSync'):
            self.assertTrue({'listSyncItems','getSyncContentHashes','checkSyncWriteAccess','exportSyncItems','importSyncItems'} <= set(methods[name]), name)
        self.assertIn('setWorkspaceMcpTrust', methods['mcpSync'])
        for name in ('skillSync', 'mcpSync', 'pluginSync'):
            result = self.call(name, 'checkSyncWriteAccess')
            self.assertIsInstance(result, dict)
        self.assertEqual(self.call('sourceServerWorkspace', 'getFailedPathCount'), 0)
        self.assertEqual(self.call('sourceServerWorkspace', 'getAbandonedPathCount'), 0)

    def test_original_credential_store_encrypts_and_keeps_recovery_on_local_desktop(self):
        self.call('credential', 'save', 'synthetic-key', 'synthetic-private-value')
        self.assertEqual(self.call('credential', 'load', 'synthetic-key'), 'synthetic-private-value')
        stored = list(self.work.parent.glob('state/features/**/credentials.json'))
        self.assertEqual(len(stored), 1)
        self.assertNotIn('synthetic-private-value', stored[0].read_text())
        self.assertEqual(self.call('credential', 'inspectStore'), {'status': 'healthy'})
        with self.assertRaises(ModelError):
            self.worker.call({'service': 'credential', 'method': 'inspectStore'}, client_mode='web-remote-replayable')
        self.call('credential', 'delete', 'synthetic-key')
        self.assertIsNone(self.call('credential', 'load', 'synthetic-key'))

    def test_original_workspace_creation_stays_under_owned_profile(self):
        first = self.call('file', 'createDefaultWorkspace')['path']
        scratch = self.call('file', 'createScratchWorkspace', {'name': 'Synthetic project'})['path']
        conversation = self.call('file', 'ensureConversationWorkspace')
        for directory in (first, scratch, conversation['path']):
            self.assertTrue(Path(directory).is_dir())
            self.assertTrue(Path(directory).is_relative_to(self.work.parent / 'state/features'))
        self.assertEqual(self.call('file', 'ensureConversationWorkspace')['created'], False)
        with self.assertRaises(ModelError):
            self.call('file', 'createScratchWorkspace', {'name': '../outside'})


if __name__ == '__main__':
    unittest.main()
