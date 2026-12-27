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

    def test_local_begin_never_waits_for_an_account_or_unrelated_provider(self):
        from unittest.mock import Mock
        from model_services import models_for, known_models
        scoped = self.services.for_account(self.account, 'one')
        scoped.owner = SimpleNamespace(data_root='isolated')
        scoped.personal = Mock()
        scoped.personal.models.side_effect = AssertionError('unexpected custom lookup')
        scoped.account_bridge.models = Mock(side_effect=AssertionError('unexpected web lookup'))
        params = dict(requestId='local-only', model='shared-id', effort='high',
                      messages=[dict(role='user', content='test')])
        scoped.primary._headers = lambda: {}
        self.assertEqual(known_models(scoped,[dict(provider='oMLX',model='shared-id')]), {('oMLX','shared-id')})
        self.assertEqual(models_for(scoped,'oMLX','shared-id')[0]['service'], 'omlx')
        active, _ = scoped.begin(params, provider='oMLX', route=lambda model: 'pi')
        self.assertIs(active.model_bridge, scoped.primary)
        self.assertEqual(active.provider, 'oMLX')
        scoped.finish('local-only', active)
        self.assertFalse(self.calls)
        scoped.account_bridge.models.assert_not_called()
        scoped.personal.models.assert_not_called()

    def test_personal_provider_alias_is_not_an_account_or_builtin_lookup(self):
        from unittest.mock import Mock
        scoped = self.services.for_account(self.account, 'one')
        scoped.owner = SimpleNamespace(data_root='isolated')
        scoped.personal = Mock()
        scoped.personal.models.return_value = [dict(id='shared-id',provider='local-omlx',service='personal')]
        scoped.primary.models = Mock(side_effect=AssertionError('unexpected local lookup'))
        row = scoped._resolve('local-omlx', 'shared-id')
        scoped.route_bridge(row, 'high')
        scoped.personal.select.assert_called_once_with('local-omlx','shared-id','high')
        self.assertFalse(self.calls)

    def test_splash_shares_the_local_provider_and_respects_primary_priority(self):
        from unittest.mock import Mock, patch
        scoped = self.services.for_account(self.account, 'one')
        scoped.splash.models = Mock(return_value=[dict(id=k,provider='oMLX',service='splash')
                                                 for k in ('shared-id','splash-only')])
        with patch('model_services.endpoint', return_value={'url':'http://127.0.0.1:1'}):
            self.assertEqual(scoped._resolve('oMLX','shared-id')['service'], 'omlx')
            scoped.splash.models.assert_not_called()
            self.assertEqual(scoped._resolve('oMLX','splash-only')['service'], 'splash')
            self.assertFalse(self.calls)
            self.assertEqual(len(scoped.models()),3)
            self.assertEqual(len(self.calls),1)

    def test_site_selection_and_nested_signed_out_scope_do_not_cross_accounts(self):
        from unittest.mock import Mock
        from model_services import known_models
        scoped = self.services.for_account(self.account, 'one')
        scoped.primary.models = Mock(side_effect=AssertionError('unexpected local lookup'))
        rules = [dict(provider='DeekSuck', model='shared-id')]*4
        self.assertEqual(known_models(scoped,rules), {('DeekSuck','shared-id')})
        self.assertEqual(len(self.calls),1)
        signed_out = scoped.for_account(self.account,'invalid')
        self.assertIsNone(signed_out.account_bridge)
        with self.assertRaises(ModelError) as caught:
            signed_out._resolve('DeekSuck', 'shared-id')
        self.assertEqual(caught.exception.code,'model_unavailable')
        self.assertEqual(len(self.calls),1)

    def test_stream_recovery_keeps_the_active_provider(self):
        from unittest.mock import Mock
        scoped = self.services.for_account(self.account,'one')
        scoped.primary.models = Mock(side_effect=AssertionError('unexpected local lookup'))
        scoped.account_bridge.stream = Mock(return_value=iter([{'kind':'done'}]))
        active = SimpleNamespace(provider='DeekSuck')
        self.assertEqual(list(scoped.stream('restored',active,{'model':'shared-id'})),[{'kind':'done'}])
        with self.assertRaises(ModelError) as caught:
            scoped._resolve('other', 'shared-id')
        self.assertEqual(caught.exception.code,'model_unavailable')
