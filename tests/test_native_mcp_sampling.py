"""MCP App provider boundaries over isolated real HTTP and account transports."""
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import test_native_services as fixtures
from model_services import LocalModelServices
from native_projection import NativeProjection
from native_sampling import AppSampling,dispatch
from omlx import ModelError


class SamplingTests(unittest.TestCase):
    def setUp(self):
        fixtures.NativeServicesTests.setUp(self)
        self.sid='mcp-fixture'
        self.key=(str(self.work),self.sid,'opened')
        self.binding=dict(pluginId='app',serverName='viewer',instance=dict(token='opened'))
        self.principal=(self.server.origin,'current')
        self.catalog={**self.bridge.models()[0],'inputFormats':['text','image'],
                      'efforts':['low','high'],'defaultEffort':'low'}
        self.config={'selection':dict(providerId='DeekSuck',modelId='fixture-model',options=dict(reasoningLevel='high'))}
        self.ask=dict(systemPrompt='System',includeContext='none',maxTokens=93,
                      messages=[dict(role='user',content=[dict(type='text',text='Host',_meta={'secret':'private'}),
                          dict(type='image',mimeType='image/png',data='YWJj')])])
        self.bridge.models=lambda:[self.catalog.copy()]
        routes=LocalModelServices(self.model.server_port,'','','')
        routes.primary=self.bridge
        self.server.account_token='isolated'
        def identity(token):
            return {'origin':self.server.origin,'user':{'id':'current' if token=='isolated' else 'other'},
                    'site_cookie':'fixture','csrf':'nonsecret'}
        self.server.deeksuck=SimpleNamespace(port=self.model.server_port,target=self.bridge.endpoint,
            _get=identity,_request=lambda *args,**kw:({'models':[self.catalog.copy()]},None))
        self.scoped=lambda token:routes.for_account(self.server.deeksuck,token)
        self.api=self.scoped('isolated')
        endpoint=patch('model_services.endpoint',return_value=None)
        endpoint.start()
        self.addCleanup(endpoint.stop)
        self.validated=[]
        manager=AppSampling()
        manager.register(self.key)
        row={**self.binding,'account':self.principal,'sampling':manager,'sampleKey':self.key}
        self.owner=SimpleNamespace(server=self.server,lock=threading.RLock(),closed=threading.Event(),
            _zcode_ui_instances={(self.sid,self.key[2]):row},
            _mcp_ui_request=lambda _,bridge,method,wire:self.validated.append((method,wire)),
            projection=SimpleNamespace(_selection=NativeProjection._selection,
                _thin_facts=lambda _: (self.config,[],[{'text':'previous-secret'}],None)))

    def call(self,**kw):
        return dispatch(self.owner,self.api,self.sid,self.binding,uuid4().hex,{**self.ask,**kw},
                        principal=self.principal)

    def test_authenticated_model_exact_route_and_explicit_content_only(self):
        self.assertEqual(self.call()['content']['text'],'fixed native response')
        self.assertEqual(len(self.model.calls),1)
        path,body=self.model.calls[0]
        self.assertEqual(path,'/api/harness/v1/chat/completions')
        self.assertEqual(body['reasoning_effort'],'high')
        self.assertEqual(body['max_tokens'],93)
        self.assertEqual(body['messages'],[{'role':'system','content':'System'},{'role':'user','content':[
            {'type':'text','text':'Host'},{'type':'image_url','image_url':{'url':'data:image/png;base64,YWJj'}}]}])
        self.assertNotIn('private',json.dumps(body))
        self.assertNotIn('previous-secret',json.dumps(body))
        self.assertEqual(self.validated,[('mcp/uiValidateInstance',self.binding)]*2)
        self.config['selection']['providerId']='oMLX'
        self.assertEqual(self.call()['model'],'fixture-model')
        self.assertEqual(self.model.calls[-1][0],'/v1/chat/completions')
        self.assertFalse(self.api.active)

    def test_no_other_account_personal_service_or_automatic_downgrade(self):
        def denied(code,**kw):
            with self.assertRaises(ModelError) as caught:self.call(**kw)
            self.assertEqual(caught.exception.code,code)
            self.assertFalse(self.api.active)
            self.assertFalse(self.model.calls)
        self.api=self.scoped('other')
        denied('sandbox_mismatch')
        self.api=self.scoped('isolated')
        self.principal=(self.server.origin,'other')
        denied('sandbox_mismatch')
        self.principal=(self.server.origin,'current')
        denied('invalid_mcp_sampling',includeContext='allServers')
        denied('invalid_mcp_sampling',model='override')
        denied('invalid_mcp_sampling',messages=[{'role':'system','content':{'type':'text','text':'override'}}])
        self.catalog['efforts']=['low']
        denied('sampling_effort_unavailable')
        self.config['selection']['providerId']='oMLX'
        self.catalog['service']='personal'
        denied('sampling_provider_unavailable')
        self.config.clear()
        denied('model_required')
