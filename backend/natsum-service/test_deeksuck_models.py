"""Account-scoped model routing never mixes website credentials or provider IDs."""
import unittest
from types import SimpleNamespace
from model_services import LocalModelServices
from omlx import ModelError


class AccountModelsTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        def get(token):
            return {'site_cookie': 'site-' + token, 'csrf': 'csrf-' + token} if token in ('one', 'two') else None
        def request(method, path, **kwargs):
            self.calls.append((method, path, kwargs))
            return {'models': [{'id': 'shared-id', 'name': 'Website model', 'loaded': True, 'loading': False,
                                'efforts': ['high'], 'defaultEffort': 'high'}]}, None
        self.account = SimpleNamespace(port=8800, _get=get, _request=request,
            target=lambda: {'url': 'https://fixture.example', 'scheme': 'https', 'host': 'fixture.example', 'port': 443, 'prefix': ''})
        self.services = LocalModelServices(8000, '', '', '')
        self.services.primary.models = lambda: [{'id': 'shared-id', 'provider': 'oMLX', 'service': 'omlx',
            'name': 'Local model', 'loaded': True, 'loading': False, 'efforts': ['high'], 'defaultEffort': 'high'}]

    def test_provider_identity_and_request_scoped_credentials(self):
        first = self.services.for_account(self.account, 'one')
        second = self.services.for_account(self.account, 'two')
        self.assertEqual({(m['provider'], m['id']) for m in first.models()}, {('oMLX', 'shared-id'), ('DeekSuck', 'shared-id')})
        self.assertEqual(first.account_bridge._headers()['Cookie'], 'deeksuck_session=site-one')
        self.assertEqual(second.account_bridge._headers()['Cookie'], 'deeksuck_session=site-two')
        self.assertEqual(first.account_bridge.request_path('/v1/responses'), '/api/harness/v1/responses')
        self.assertIs(first.active, second.active)
        self.assertIsNone(self.services.account_bridge)
        self.assertEqual(len(self.services.for_account(self.account, 'invalid').models()), 1)

    def test_ambiguous_model_rejected_and_explicit_website_route_is_bound(self):
        scoped = self.services.for_account(self.account, 'one')
        params = {'requestId': 'fixture-ambiguous', 'model': 'shared-id', 'effort': 'high',
                  'messages': [{'role': 'user', 'content': 'synthetic task'}]}
        with self.assertRaises(ModelError) as caught:
            scoped.begin(params)
        self.assertEqual(caught.exception.code, 'ambiguous_model')
        active, payload = scoped.begin({**params, 'requestId': 'fixture-explicit'}, provider='DeekSuck', route=lambda model: 'codex')
        self.assertEqual(active.executor, 'codex')
        self.assertEqual(active.service_headers['Cookie'], 'deeksuck_session=site-one')
        self.assertEqual(active.model_bridge, scoped.account_bridge)
        self.services.finish('fixture-explicit', active)
        self.assertNotIn('fixture-explicit', scoped.active)
