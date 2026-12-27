"""Independent desktop, embedded and legacy subscribers to the same native V4 topics."""
import http.client
import json
import time
import unittest

import test_native_services as fixtures


class SubscriptionIdentity(unittest.TestCase):
    setUp = fixtures.NativeServicesTests.setUp

    def call(self, attachment, method, params, *, service='agent', status=200):
        payload = dict(service=service, method=method, args=[params], executor='pi')
        if attachment is not None:
            payload['attachmentId'] = attachment
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=15)
        try:
            conn.request('POST', '/v1/natsum/gloom', json.dumps(payload),
                         {'Origin': self.server.origin, 'X-Natsum-Intent': '1', 'Content-Type': 'application/json'})
            response = conn.getresponse()
            data = json.loads(response.read())
            self.assertEqual(response.status, status, data.get('error'))
            return data['value'] if status == 200 else data['error']
        finally:
            conn.close()

    def test_config_index_and_conversation_frames_are_connection_scoped(self):
        sid = 'subscription-owner'
        scope = {'workspacePath': str(self.work)}
        self.server.history.call(dict(op='append', sessionId=sid, expectedTurnCount=0,
            turn=dict(id='seed', text='Read fixture', answer='ok', reasoning='', executor='pi',
                      state='completedSuccess', started=1000, ended=1200, model='fixture-model', provider='oMLX')))
        clients = (None, 'desktop', 'internal')
        for topic in ('WorkspaceConfig', 'Conversation', 'SessionsIndex'):
            with self.subTest(topic=topic):
                ids = {a: topic + '-' + (a or 'legacy') for a in clients}
                for a, name in ids.items():
                    self.call(a, 'subscribe', dict(id=name, service='agent',
                        event=f'onDynamic{topic}Frame', arg=scope), service='events')
                params = {**scope, **({'sessionId': sid} if topic == 'Conversation' else {})}
                subscriptions = {a: self.call(a, f'subscribe{topic}V4', params)['ack']['subscriptionId']
                                 for a in clients}
                self.assertEqual(len(set(subscriptions.values())), len(clients))
                # Read the last attachment first, so that the producer has built every initial frame.
                for a in reversed(clients):
                    deadline = time.monotonic() + 8
                    while True:
                        page = self.call(a, 'poll', dict(id=ids[a], after=0), service='events')
                        self.assertNotIn('error',page)
                        if page['events'] or time.monotonic() >= deadline:
                            break
                        time.sleep(.03)
                    self.assertEqual({r['value']['subscriptionId'] for r in page['events']}, {subscriptions[a]})
                    self.call(a, f'unsubscribe{topic}V4', {**scope, 'subscriptionId':subscriptions[a]})
                    self.call(a, 'unsubscribe', dict(id=ids[a]), service='events')
        self.assertFalse(self.model.calls)

    def test_neighbour_cannot_read_or_close_existing_subscriptions(self):
        scope = {'workspacePath': str(self.work)}
        for a, neighbour in ((None, 'desktop'), ('desktop', None), ('desktop', 'internal')):
            with self.subTest(owner=a, neighbour=neighbour):
                name = 'config-' + (a or 'legacy') + '-' + (neighbour or 'legacy')
                self.call(a, 'subscribe', dict(id=name, service='agent',
                    event='onDynamicWorkspaceConfigFrame', arg=scope), service='events')
                sub = self.call(a, 'subscribeWorkspaceConfigV4', scope)['ack']['subscriptionId']
                args = {**scope, 'subscriptionId':sub}
                for op in ('poll', 'unsubscribe'):
                    self.assertEqual(self.call(neighbour, op, dict(id=name), service='events', status=409)['code'],
                                     'event_conflict')
                for op in ('resync', 'unsubscribe'):
                    self.assertEqual(self.call(neighbour, op+'WorkspaceConfigV4', args, status=409)['code'],
                                     'subscription_expired')
                self.assertEqual(self.call(a, 'resyncWorkspaceConfigV4', args)['ack']['subscriptionId'], sub)
                page = self.call(a, 'poll', dict(id=name, after=0), service='events')
                self.assertFalse(page['closed'],page.get('error'))
                self.call(a, 'unsubscribeWorkspaceConfigV4', args)
                self.call(a, 'unsubscribe', dict(id=name), service='events')
        self.assertFalse(self.model.calls)

