"""Logout remains local to one browser, including during upstream throttling."""
import asyncio
import importlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend/natsum-service'))
from deeksuck_auth import AuthError, DeekSuckBridge


class DesktopLogout(unittest.TestCase):
    def test_one_csrf_checked_mutation_for_local_logout_even_if_the_site_is_unavailable(self):
        for upstream_status in (200,429,503):
            with self.subTest(upstream_status=upstream_status):
                bridge=DeekSuckBridge(8800)
                bridge.origin=lambda:'http://127.0.0.1:8800'
                user={'id':11,'username':'fixture'}
                local=bridge._store('my-browser',user,'my-csrf',None)
                other=bridge._store('other-browser',user,'other-csrf',None)
                def request(*args,**kwargs):
                    self.assertIsNone(bridge._get(local))
                    if upstream_status!=200:
                        raise AuthError(upstream_status,'account_unavailable','fixture')
                    return {'success':True,'upstream_logout_confirmed':False,'upstream_status':429},None
                with patch.object(bridge,'_request',side_effect=request) as call:
                    result=bridge.logout(local)
                call.assert_called_once_with('POST','/api/logout',{},site_cookie='my-browser',csrf='my-csrf')
                self.assertTrue(result['success'])
                self.assertFalse(result['upstream_logout_confirmed'])
                self.assertEqual(result.get('site_logout_confirmed',True),upstream_status==200)
                self.assertIsNotNone(bridge._get(other))


class SiteLogout(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        try:
            import httpx
            import fastapi
        except ModuleNotFoundError as missing:
            self.skipTest('Run in the DeekSuck environment: '+missing.name)
        self.httpx=httpx
        self.tmp=tempfile.TemporaryDirectory(prefix='natsum-site-logout-')
        self.addCleanup(self.tmp.cleanup)
        self.seen=[]
        self.user={'id':2,'role':1,'status':1,'username':'synthetic'}
        self.fault=None

    async def exercise(self,module):
        httpx=self.httpx
        def upstream(request):
            self.seen.append(request.url.path)
            if request.url.path=='/api/user/login':
                return httpx.Response(200,json={'data':{'access_token':'synthetic','user':self.user}})
            if self.fault:
                self.assertIsNone(gateway.store.session(token))
                if request.url.path==self.fault:
                    return httpx.Response(429,content=b'')
                if self.fault=='offline':raise httpx.ConnectError('fixture')
            if request.url.path=='/api/user/self':
                return httpx.Response(200,json={'data':self.user})
            self.assertEqual(request.url.path,'/api/user/auth/logout')
            return httpx.Response(200,json={'success':True})

        app=module.create_app(state=Path(self.tmp.name),core_transport=httpx.MockTransport(upstream),
                              adapter_transport=httpx.MockTransport(lambda _:httpx.Response(200,json={})))
        gateway=app.state.gateway
        self.addAsyncCleanup(gateway.core.close)
        self.addAsyncCleanup(gateway.adapter.aclose)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='https://ai.iphone5.cn') as client:
            for failure in ('/api/user/self','/api/user/auth/logout','offline',None):
                with self.subTest(failure=failure):
                    self.fault=None
                    login=await client.post('/api/login',json={'username':'synthetic','password':'fixture-pass'})
                    self.assertEqual(login.status_code,200)
                    token=client.cookies.get(module.COOKIE)
                    other,_=gateway.store.create_session(dict(user=self.user,access_token='second'))
                    headers={'X-CSRF-Token':login.json()['csrf_token'],'Origin':'https://ai.iphone5.cn'}
                    self.seen.clear()
                    for invalid in [{'X-CSRF-Token':'bad'},{**headers,'Origin':'https://example.invalid'}]:
                        self.assertEqual((await client.post('/api/logout',headers=invalid)).status_code,403)
                        self.assertIsNotNone(gateway.store.session(token))
                    self.assertFalse(self.seen)
                    self.fault=failure
                    logout=await client.post('/api/logout',headers=headers)
                    self.assertEqual(logout.status_code,200)
                    self.assertTrue(logout.json()['success'])
                    self.assertEqual(logout.json().get('upstream_logout_confirmed',True),failure is None)
                    if failure:
                        self.assertEqual(logout.json()['upstream_status'],503 if failure=='offline' else 429)
                    self.assertIn('Max-Age=0',logout.headers['set-cookie'])
                    self.assertFalse(client.cookies.get(module.COOKIE))
                    self.assertIsNone(gateway.store.session(token))
                    self.assertIsNotNone(gateway.store.session(other))
                    self.assertEqual(self.seen.count('/api/user/self'),1)
                    self.assertEqual(self.seen.count('/api/user/auth/logout'),int(failure in (None,'/api/user/auth/logout')))
                    self.assertFalse((await client.get('/api/session')).json()['authenticated'])

    async def test_installed_site(self):
        site=ROOT.parent/'deeksuck'
        if not (site/'backend/server.py').is_file():self.skipTest('Separate site checkout required')
        sys.path.insert(0,str(site))
        self.addCleanup(sys.path.remove,str(site))
        await self.exercise(importlib.import_module('backend.server'))

    async def test_status_coalesces_only_the_same_session_and_honors_immediate_logout(self):
        site=ROOT.parent/'deeksuck'
        if not (site/'backend/tests/test_natsum_devices.py').is_file():
            self.skipTest('Separate site checkout required')
        sys.path.insert(0,str(site))
        self.addCleanup(sys.path.remove,str(site))
        from backend.tests.test_natsum_devices import DeviceTests
        from backend.dsh_pocket import SITE_COOKIE
        await DeviceTests.asyncSetUp(self)
        self.headers=DeviceTests.headers.__get__(self)
        self.relay.probe=AsyncMock(return_value=True)
        devices,phones={},{}
        for uid in (2,3):
            devices[uid]=(await DeviceTests.register(self,uid))['pocketUrl']
            phones[uid]=self.gateway.store.create_session({
                'user':self.users[uid],'access_token':'synthetic-'+str(uid)})[0]
        async def probe(uid):
            reply=await self.client.get(devices[uid]+'pocket-status',
                headers={'cookie':SITE_COOKIE+'='+phones[uid]})
            return reply.status_code
        core=self.gateway.core
        with patch.object(core,'self',wraps=core.self) as check:
            replies=await asyncio.gather(*(probe(uid) for _ in range(24) for uid in (2,3)))
            self.assertEqual(replies,[200]*48)
            self.assertEqual(check.await_count,4)  # two desktop and two phone logins
            self.gateway.store.delete_session(phones[2])
            self.assertEqual(await probe(2),401)
            self.assertEqual(await probe(3),200)

    async def test_embedded_site(self):
        name='_natsum_test_site'
        path=ROOT/'backend/natsum-deeksuck/site/backend'
        spec=importlib.util.spec_from_file_location(name,path/'__init__.py',submodule_search_locations=[str(path)])
        module=importlib.util.module_from_spec(spec)
        sys.modules[name]=module
        self.addCleanup(lambda:[sys.modules.pop(k,None) for k in list(sys.modules) if k==name or k.startswith(name+'.')])
        spec.loader.exec_module(module)
        await self.exercise(importlib.import_module(name+'.server'))
