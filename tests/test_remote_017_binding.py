"""Device ownership and delayed replies while a Pocket tunnel changes provider."""
import http.client
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from omlx import ModelError
from remote import RemoteBinding
import test_queue_native as fixture


class Relay:
    """Like the website, re-registering an installation reuses its device ID."""
    def __init__(self):
        self.events = []
        self.first = threading.Event()
        self.release = threading.Event()
        self.second = threading.Event()
        self.sessions = {'primary': 2, 'other': 3}

    def _get(self, token):
        if token in self.sessions:
            return dict(user=dict(id=self.sessions[token], username=token, role='member'),
                        site_cookie='fixture', csrf='fixture', origin=self.origin())

    def origin(self):
        return 'http://127.0.0.1:9898'

    def _request(self, method, path, *args, **kwargs):
        if path == '/api/harness/devices/register':
            self.events.append('register')
            number = self.events.count('register')
            if number == 1:
                self.first.set()
                self.release.wait(5)
            else:
                self.second.set()
            return dict(deviceId='shared', auth='fixture-'+str(number), remotePort=45000,
                        serverUrl=self.origin()+'/api/harness/tunnel/shared'), None
        if path == '/api/harness/devices/shared/disable':
            self.events.append('disable')
            return {}, None
        raise AssertionError(path)


class BindingChanges(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='natsum-binding-')
        self.addCleanup(temp.cleanup)
        self.relay = Relay()
        self.binding = RemoteBinding(SimpleNamespace(data_root=Path(temp.name), server_port=5123))
        self.enterContext(patch.dict(os.environ, NATSUM_CHISEL_BINARY=sys.executable))
        self.spawn = self.enterContext(patch('remote.subprocess.Popen'))
        self.ready = threading.Event()
        self.end = threading.Event()

        def lines():
            yield 'Connected'
            self.ready.set()
            self.end.wait(5)

        self.spawn.return_value.stderr.__iter__.side_effect = lines
        self.addCleanup(self.binding.stop, revoke=True)
        self.addCleanup(self.end.set)
        self.addCleanup(self.relay.release.set)

    def select(self, provider):
        self.binding.call(dict(op='selection', provider=provider), self.relay, 'primary')

    def test_late_disable_cannot_revoke_replacement(self):
        self.select('DeekSuck')
        self.assertTrue(self.relay.first.wait(2))
        self.select('oMLX')
        self.select('DeekSuck')
        self.assertFalse(self.relay.second.wait(.15))
        self.relay.release.set()
        self.assertTrue(self.ready.wait(2))
        self.assertEqual(self.relay.events, ['register', 'disable', 'register'])
        self.spawn.assert_called_once()
        self.assertTrue(self.binding.state(self.relay, 'primary')['online'])
        self.assertIsNone(self.binding.authorize('fixture-1'))
        self.assertEqual(self.binding.authorize('fixture-2'), 'primary')

    def test_account_expires_during_registration(self):
        row = self.relay._get('primary')
        self.relay.sessions.pop('primary')
        self.relay.release.set()
        self.binding._connect(self.relay, 'primary', row, self.binding.generation)
        self.spawn.assert_not_called()
        self.assertEqual(self.relay.events, ['register', 'disable'])
        self.assertFalse(self.binding.info['enabled'])

    def test_startup_failure_disables_the_unused_device(self):
        self.relay.release.set()
        self.spawn.side_effect = OSError('fixture')
        self.binding._connect(self.relay, 'primary', self.relay._get('primary'), self.binding.generation)
        self.assertEqual(self.relay.events, ['register', 'disable'])
        self.assertIsNone(self.binding.registration)
        self.assertFalse(self.binding.info['enabled'])

    def test_ended_tunnel_drops_online_status_and_registration(self):
        self.relay.release.set()
        self.end.set()
        self.spawn.return_value.poll.return_value = 1
        self.binding._connect(self.relay, 'primary', self.relay._get('primary'), self.binding.generation)
        self.assertTrue(self.ready.is_set())
        self.assertFalse(self.binding.info['online'])
        self.assertNotIn('pocketUrl', self.binding.info)
        self.assertIsNone(self.binding.registration)
        self.assertEqual(self.relay.events, ['register', 'disable'])

    def test_delayed_chat_from_previous_owner_cannot_switch_device(self):
        self.relay.release.set()
        self.select('DeekSuck')
        self.assertTrue(self.ready.wait(2))
        self.binding.ensure(self.relay, 'other')
        self.assertEqual(self.relay.events, ['register'])
        self.assertEqual(self.binding.authorize('fixture-1'), 'primary')
        self.assertFalse(self.binding.state(self.relay, 'other')['enabled'])

    def test_invalid_enable_preserves_manual_disable(self):
        self.binding.call(dict(op='disable'), self.relay, 'primary')
        with self.assertRaises(ModelError):
            self.binding.call(dict(op='enable', provider='oMLX'), self.relay, 'primary')
        self.select('DeekSuck')
        self.assertFalse(self.binding.info['enabled'])
        self.spawn.assert_not_called()


class RemoteChat(unittest.TestCase):
    """Real HTTP, queue and native Pi with a disposable local model endpoint."""
    setUp = fixture.NativeQueueTests.setUp
    runs = fixture.NativeQueueTests.runs
    settled = fixture.NativeQueueTests.settled

    def request(self, path, body, *, remote=True, status=200):
        headers = {'Origin': self.server.origin, 'Content-Type': 'application/json',
                   'X-Natsum-Intent': '1', 'Cookie': 'natsum_deeksuck_session=primary'}
        if remote:
            headers['X-Natsum-Client-Mode'] = 'web-remote-replayable'
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=35)
        try:
            conn.request('POST', '/v1/natsum/'+path, json.dumps(body), headers)
            response = conn.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, data[:250])
            return response.headers
        finally:
            conn.close()

    def test_remote_chat_and_queue_do_not_register_a_second_device(self):
        self.server.deeksuck = Relay()
        self.server.remote = RemoteBinding(self.server)
        models = self.bridge.models()
        self.bridge.models = lambda: [dict(model, provider='DeekSuck') for model in models]
        ensure = self.enterContext(patch.object(self.server.remote, 'ensure'))
        selection = dict(model='fixture-model', provider='DeekSuck', executor='pi')
        chat = dict(**selection, sessionId=self.sid, modeRevision=0,
                    messages=[dict(role='user', content='Only read this probe')])
        self.request('auth/login', {}, status=403)
        self.request('auth/logout', {}, status=403)
        headers = self.request('chat', dict(chat, requestId='phone'))
        self.assertEqual(headers.get('X-Natsum-Permission'), 'workspace-write')
        self.assertTrue(self.server.runs.rows['phone']['remote'])
        ensure.assert_not_called()
        self.request('runs', dict(op='enqueue', sessionId=self.sid,
                                  item=dict(**selection, text='Second probe', requestId='queue')))
        with self.server.runs.lock:
            self.assertTrue(self.server.runs.lock.wait_for(lambda: 'queue' in self.server.runs.rows, timeout=20))
        self.settled()
        self.assertTrue(self.server.runs.rows['queue']['remote'])
        ensure.assert_not_called()
        desktop = self.request('chat', dict(chat, requestId='desktop'), remote=False)
        self.assertEqual(desktop.get('X-Natsum-Permission'),headers.get('X-Natsum-Permission'))
        ensure.assert_called_once_with(self.server.deeksuck, 'primary')
