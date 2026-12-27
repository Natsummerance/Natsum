"""No host process, accounts, models or user files are required."""
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend/natsum-service'))
from native_services import NativeServices, ModelError


class PocketFacadeLease(unittest.TestCase):
    def setUp(self):
        self.native = host = NativeServices.__new__(NativeServices)
        host.lock = threading.RLock()
        host.listeners = {}
        host.facade_subscriptions = {}
        host._facade = lambda method, *args, **kwargs: {'closed': method == 'unsubscribe'}
        self.now = 0
        timer = patch('native_services.time.monotonic', side_effect=lambda: self.now)
        timer.start()
        self.addCleanup(timer.stop)

    def call(self, method, key='event', page='tab', user='owner', mobile=True):
        item = dict(id=key, service='agent')
        if method == 'subscribe':
            item['event'] = 'onAgentRuntimeExited'
        return self.native.events_call(method, [item], attachment_id=page,
            client_mode='web-remote-replayable' if mobile else 'desktop-continuous',
            account={'origin': 'workspace', 'userId': user})

    def sweep(self, now):
        self.now = now
        with self.native.lock:
            self.native._expire_facade_subscriptions(now)

    def test_lost_tab_owner_and_resume(self):
        self.call('subscribe')
        self.call('subscribe', 'desktop', mobile=False)
        self.call('subscribe', 'lost', page='lost')
        self.sweep(120)
        self.assertTrue(self.native.owns_subscription('lost'))
        self.call('poll')
        self.sweep(121)
        self.assertFalse(self.native.owns_subscription('lost'))
        for other in [{'page': 'other'}, {'user': 'other'}, {'mobile': False}]:
            with self.assertRaises(ModelError) as error:
                self.call('unsubscribe', **other)
            self.assertEqual(error.exception.code, 'event_conflict')
        self.assertTrue(self.native.owns_subscription('event'))
        self.call('unsubscribe')
        self.assertEqual(list(self.native.facade_subscriptions), ['desktop'])

    def test_pending_and_failed_subscriptions(self):
        self.call('subscribe')
        def slow(*args, **kwargs):
            self.sweep(125)
            self.assertTrue(self.native.owns_subscription('event'))
            return {'closed': False}
        self.native._facade = slow
        self.call('poll')
        self.sweep(245)
        self.assertTrue(self.native.owns_subscription('event'))
        self.sweep(246)
        self.assertFalse(self.native.owns_subscription('event'))

    def test_late_closed_poll_does_not_drop_reused_identifier(self):
        self.call('subscribe')
        original = self.native._facade
        def late(*args, **kwargs):
            self.native._facade = original
            self.call('unsubscribe')
            self.call('subscribe', page='replacement')
            return {'closed': True}
        self.native._facade = late
        self.assertTrue(self.call('poll')['closed'])
        self.assertTrue(self.native.owns_subscription('event'))
        self.call('unsubscribe', page='replacement')
        self.assertFalse(self.native.owns_subscription('event'))
        with patch.object(self.native, '_facade', side_effect=RuntimeError('offline')):
            with self.assertRaises(RuntimeError):
                self.call('subscribe')
        self.assertFalse(self.native.owns_subscription('event'))


if __name__ == '__main__':
    unittest.main()
