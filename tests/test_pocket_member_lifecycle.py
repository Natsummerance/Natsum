"""Member device handoff and delayed replies. Local DeekSuck accounts only."""
import asyncio
import hashlib
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

SITE = Path(__file__).resolve().parents[2] / 'deeksuck'
if not (SITE / 'backend/tests/test_natsum_devices.py').is_file():
    raise unittest.SkipTest('Requires the DeekSuck website checkout')
sys.path.insert(0, str(SITE))
try:
    import httpx
    from backend.tests import test_natsum_devices as site
    from backend.dsh_pocket import ORIGIN, SITE_COOKIE
    from backend.natsum_devices import OwnedDevicePocket
except ModuleNotFoundError as missing:
    raise unittest.SkipTest('Run with the DeekSuck environment: ' + missing.name)


class MemberLifecycle(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = site.DeviceTests.asyncSetUp
    register = site.DeviceTests.register
    headers = site.DeviceTests.headers

    async def test_dumps_module_requires_matching_desktop_build_and_file_contents(self):
        from starlette.applications import Starlette
        binding=await self.register()
        did=binding['deviceId']
        self.relay.channels[did]={}
        self.addCleanup(self.relay.channels.clear)
        self.relay.frontend=Path(self.temp.name)/'bundle'
        folder=self.relay.frontend/'assets/dumps'
        folder.mkdir(parents=True)
        module=folder/'plugins.js'
        payload=b'/* built-in test plugin */'
        module.write_bytes(payload)
        digest=hashlib.sha256(payload).hexdigest()
        url='assets/dumps/plugins.js'
        tags=''.join(f'<meta name="natsum-module" content="/{path} {digest}">'
                     for path in [url,'assets/dumps/custom.js','assets/dumps/../personal.js'])
        react='assets/dumps/plugins/@dumps/dumps-client-ui-react/client.react.js'
        revision='rev='+'e'*64
        bootstrap=f'"plugins/??@dumps/dumps-client-ui-react/client.js&{revision}"'.encode()
        (folder/'bootstrap.js').write_bytes(bootstrap)
        component=self.relay.frontend/react
        component.parent.mkdir(parents=True)
        component.write_bytes(payload)
        tags+=f'<meta name="natsum-module" content="/{react} {digest}">'
        tags+=f'<meta name="natsum-module" content="/assets/dumps/bootstrap.js {hashlib.sha256(bootstrap).hexdigest()}">'
        html='<html><head>'+tags+'</head><body></body></html>'
        (self.relay.frontend/'natsum.html').write_text(html)
        (folder/'custom.js').write_bytes(payload)
        upstream=b'/* desktop response */'
        def desktop(request):
            if request.url.path=='/':return httpx.Response(200,text=html)
            return httpx.Response(200,stream=httpx.ByteStream(upstream),headers={'content-type':'text/javascript'})
        async def fetch(path=url,owner=2,**headers):
            mount=OwnedDevicePocket(Starlette(),self.gateway,self.relay,self.relay.row(did))
            mount.transport=httpx.MockTransport(desktop)
            async with httpx.AsyncClient(base_url=ORIGIN,transport=httpx.ASGITransport(app=mount)) as client:
                return await client.get(binding['pocketUrl']+path,headers={**self.headers(owner),**headers})
        self.assertEqual((await fetch()).content,upstream)
        self.assertEqual((await fetch('')).status_code,200)
        valid=await fetch()
        self.assertEqual(valid.content,payload)
        self.assertEqual(valid.headers['x-pocket-cache'],'matched-frontend')
        self.assertIn(digest,valid.headers['etag'])
        cache={'if-none-match':valid.headers['etag']}
        self.assertEqual((await fetch(**cache)).status_code,304)
        self.assertEqual((await fetch(owner=3,**cache)).status_code,404)
        self.assertEqual((await fetch(url+'?v=other')).content,upstream)
        self.assertEqual((await fetch(range='bytes=0-2')).content,upstream)
        self.assertEqual((await fetch('assets/dumps/custom.js')).content,upstream)
        self.assertEqual((await fetch(react+'?'+revision)).content,payload)
        self.assertEqual((await fetch(react+'?rev='+'c'*64)).content,upstream)
        self.assertEqual((await fetch(react+'?'+revision+'&raw=1')).content,upstream)
        (folder/'bootstrap.js').write_bytes(bootstrap+b' ')
        self.assertEqual((await fetch(react+'?'+revision)).content,upstream)
        module.write_bytes(b'/* different version */')
        self.assertEqual((await fetch(**cache)).content,upstream)
        module.write_bytes(payload)
        original=folder.rename(folder.with_name('original'))
        folder.symlink_to(original,target_is_directory=True)
        self.assertEqual((await fetch()).content,upstream)
        folder.unlink()
        original.rename(folder)
        html=html.replace(digest,'a'*64)
        await fetch('')
        self.assertEqual((await fetch()).content,upstream)

    def login(self, ident=2):
        token, csrf = self.gateway.store.create_session({
            'user': self.users[ident], 'access_token': 'synthetic-' + str(ident)})
        return {'cookie': SITE_COOKIE + '=' + token, 'x-csrf-token': csrf, 'origin': ORIGIN}

    async def change(self, device, action):
        url='/api/harness/devices/'+device['deviceId']+'/'+action
        reply=await self.client.post(url, headers=self.headers(2), json={})
        self.assertEqual(reply.status_code, 200)

    async def test_disable_or_remove_wins_over_a_registration_in_progress(self):
        for action in ('disable', 'revoke'):
            with self.subTest(action=action):
                initial=await self.register()
                entered, release=asyncio.Event(), asyncio.Event()
                original=self.relay.disconnect

                async def pause_first_disconnect(device_id):
                    if not entered.is_set():
                        entered.set()
                        await release.wait()
                    await original(device_id)

                self.relay.disconnect=pause_first_disconnect
                try:
                    replacement=asyncio.create_task(self.register())
                    await asyncio.wait_for(entered.wait(), 3)
                    retire=asyncio.create_task(self.change(initial, action))
                    # Allow an unlocked change to complete before registration resumes.
                    await asyncio.wait({retire}, timeout=.12)
                    release.set()
                    result, _=await asyncio.wait_for(asyncio.gather(replacement, retire), 3)
                finally:
                    release.set()
                    self.relay.disconnect=original
                self.assertEqual(initial['deviceId'], result['deviceId'])
                row=self.relay.row(initial['deviceId'])
                if action=='revoke':
                    self.assertIsNone(row)
                    self.assertFalse(self.relay.auth_path(initial['deviceId']).exists())
                else:
                    self.assertFalse(row['enabled'])

    async def test_pending_private_reply_rechecks_phone_and_same_device_grant(self):
        for change, status in [('logout',401), ('desktop_logout',401), ('disable',409),
                               ('revoke',404), ('reregister',409)]:
            with self.subTest(change=change):
                reg=await self.register()
                phone=self.login()
                device=self.relay.row(reg['deviceId'])
                proxy=OwnedDevicePocket(self.app, self.gateway, self.relay, device)
                calls=[]

                async def native(request):
                    calls.append(request.url.path)
                    if change=='logout':
                        self.gateway.store.delete_session(phone['cookie'].split('=',1)[1])
                    elif change=='desktop_logout':
                        self.gateway.store.delete_session(self.tokens[2])
                        new_login=self.login()
                        self.tokens[2]=new_login['cookie'].split('=',1)[1]
                        self.csrf[2]=new_login['x-csrf-token']
                    elif change=='reregister':
                        replacement=await self.register()
                        self.assertEqual(reg['deviceId'],replacement['deviceId'])
                    else:
                        await self.change(reg,change)
                    return httpx.Response(200,stream=httpx.ByteStream(b'{"value":"old-private-result"}'),
                                          headers={'Content-Type':'application/json'})

                proxy.transport=httpx.MockTransport(native)
                async with httpx.AsyncClient(base_url=ORIGIN, transport=httpx.ASGITransport(app=proxy)) as browser:
                    result=await browser.post(reg['pocketUrl']+'natsum-files/v1/natsum/history',
                                              headers=phone, json={'op':'list'})
                self.assertEqual(len(calls),1)
                self.assertEqual(result.status_code,status)
                self.assertNotIn('old-private-result',result.text)

    async def test_immediate_logout_stops_the_next_frame_before_the_heartbeat(self):
        reg=await self.register()
        phone=self.login()
        proxy=OwnedDevicePocket(self.app,self.gateway,self.relay,self.relay.row(reg['deviceId']))
        class Frames(httpx.AsyncByteStream):
            async def __aiter__(stream):
                yield b'{"kind":"first"}\n'
                self.gateway.store.delete_session(phone['cookie'].split('=',1)[1])
                yield b'{"kind":"late"}\n'
        proxy.transport=httpx.MockTransport(lambda _:httpx.Response(200,stream=Frames(),
            headers={'Content-Type':'application/x-ndjson'}))
        async with httpx.AsyncClient(base_url=ORIGIN,transport=httpx.ASGITransport(app=proxy)) as browser:
            reply=await browser.post(reg['pocketUrl']+'natsum-files/v1/natsum/runs',
                                     headers=phone,json={'op':'events'})
        self.assertEqual(reply.content,b'{"kind":"first"}\n')

    async def test_private_json_body_arriving_after_logout_is_not_forwarded(self):
        reg=await self.register()
        phone=self.login()
        proxy=OwnedDevicePocket(self.app,self.gateway,self.relay,self.relay.row(reg['deviceId']))
        class HistoryBody(httpx.AsyncByteStream):
            async def __aiter__(stream):
                # Headers passed the grant check. The login ends before the next bytes.
                yield b'{"value":'
                self.gateway.store.delete_session(phone['cookie'].split('=',1)[1])
                yield b'"late-history"}'
        proxy.transport=httpx.MockTransport(lambda _:httpx.Response(200,stream=HistoryBody(),
            headers={'Content-Type':'application/json', 'Content-Length':'24'}))
        async with httpx.AsyncClient(base_url=ORIGIN,transport=httpx.ASGITransport(app=proxy)) as browser:
            reply=await browser.post(reg['pocketUrl']+'natsum-files/v1/natsum/history',
                                     headers=phone,json={'op':'list'})
        self.assertNotIn(b'late-history',reply.content)
        self.assertEqual(reply.status_code,401)
        self.assertNotIn(b'{"value":',reply.content)

    async def test_portal_skips_logged_out_installations_but_keeps_multiple_choices(self):
        old=await self.register()
        phone=self.login()
        new=await self.client.post('/api/harness/devices/register',headers=self.login(),
            json={'installId':'second-computer','name':'Fixture second','localPort':5199})
        self.assertEqual(new.status_code,200)
        self.relay.probe=AsyncMock(return_value=True)
        async def portal():
            return await self.client.get('/natsum/',headers={**phone,'accept':'text/html'})
        self.assertEqual((await portal()).headers['location'],'/#natsum-devices')
        self.gateway.store.delete_session(self.tokens[2])
        self.assertEqual((await portal()).headers['location'],new.json()['pocketUrl'])
        self.assertEqual((await self.client.get(old['pocketUrl'],headers=phone)).status_code,401)
        another=await self.client.get('/natsum/',headers={**self.login(3),'accept':'text/html'})
        self.assertEqual(another.headers['location'],'/#natsum-devices')

    async def test_devices_and_portal_do_not_publish_obsolete_probe_results(self):
        for entry in ['/api/harness/devices','/natsum/']:
            with self.subTest(entry=entry):
                device=await self.register()
                async def probe(row):
                    await self.change(device,'revoke')
                    return True
                self.relay.probe=probe
                result=await self.client.get(entry,headers={**self.login(),'accept':'text/html'})
                if entry=='/natsum/':
                    self.assertEqual(result.headers['location'],'/#natsum-devices')
                else:
                    self.assertEqual(result.json()['devices'],[])


class MemberReconnect(unittest.IsolatedAsyncioTestCase):
    """Exercise real bundled Pocket clients. Each machine gets its own disposable profile."""
    headers=site.DeviceTests.headers
    login=MemberLifecycle.login

    async def asyncSetUp(self):
        from backend.tests import test_natsum_native_remote as native
        self.native=native
        await site.DeviceTests.asyncSetUp(self)
        del self.relay.ensure  # undo the synthetic fixture's transport stub
        self.port=native.port()
        self.origin=self.relay.public_origin=f'http://127.0.0.1:{self.port}'
        server=native.uvicorn.Server(native.uvicorn.Config(self.app,host='127.0.0.1',
            port=self.port,lifespan='off',log_level='error'))
        task=asyncio.create_task(server.serve())
        async def close():
            await self.relay.close()
            server.should_exit=True
            await task
        self.addAsyncCleanup(close)
        async with asyncio.timeout(5):
            while not server.started:await asyncio.sleep(.025)

    async def desktop(self,uid,frontend=None):
        native=self.native
        account=native.DeekSuckBridge(self.port)
        account.target=lambda:{'url':self.origin,'scheme':'http','host':'127.0.0.1','port':self.port,'prefix':''}
        token=account._store(self.tokens[uid],dict(id=uid,username='synthetic'+str(uid),role='member',
                             enabled=True),self.csrf[uid],None)
        profile=Path(self.temp.name)/str(uid)
        work=profile/'workspace'
        work.mkdir(parents=True)
        ws=native.Workspace(str(work))
        self.addCleanup(ws.close)
        port=native.port()
        server=native.Server(port,ws,f'http://127.0.0.1:{port}',deeksuck=account,frontend=frontend,
                             omlx=SimpleNamespace(finish=lambda *_:None))
        server.data_root=profile
        server.history=native.History(str(profile/'history.sqlite'),ws.root,None)
        self.addCleanup(server.history.close)
        marker='only-member-'+str(uid)
        now=int(time.time()*1000)
        server.history.call(dict(op='append',sessionId='same-fixture',expectedTurnCount=0,
            turn=dict(id='seed',text='Check',answer=marker,reasoning='',model='fixture-model',provider='oMLX',
                      effort='high',executor='pi',state='completedSuccess',started=now,ended=now+1)))
        binding=server.remote=native.binding_module.RemoteBinding(server)
        binding._install_id=lambda:'same-installation'
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        async def stop():
            await asyncio.to_thread(binding.stop,revoke=True)
            await asyncio.to_thread(server.shutdown)
            server.server_close()
            thread.join()
        self.addAsyncCleanup(stop)
        binding.ensure(account,token)
        async with asyncio.timeout(15):
            while not binding.state(account,token)['online']:await asyncio.sleep(.05)
        return binding.state(account,token)['deviceId'],marker

    async def test_ws_cache_follows_only_the_authenticated_desktop_revision(self):
        site_root=Path(self.temp.name)/'web'
        desktop_root=Path(self.temp.name)/'desktop'
        self.relay.frontend=site_root
        module='assets/dumps/plugins.js'
        binary=b'/* local synthetic Gloom plug-in */'
        digest=hashlib.sha256(binary).hexdigest()
        html=f'<html><head><meta name="natsum-module" content="/{module} {digest}"></head><body>app</body></html>'
        for root in (site_root,desktop_root):
            (root/module).parent.mkdir(parents=True)
            (root/module).write_bytes(binary)
            (root/'natsum.html').write_text(html)
        view=self.native.Workspace(str(desktop_root))
        self.addCleanup(view.close)
        did,_=await self.desktop(2,view)
        prefix='/natsum/devices/'+did+'/'
        first,other=self.login(2),self.login(3)
        before=await self.client.get(prefix+module,headers=first)
        self.assertEqual(before.content,binary)
        self.assertNotEqual(before.headers.get('x-pocket-cache'),'matched-frontend')
        self.assertEqual((await self.client.get(prefix,headers=first)).status_code,200)
        hit=await self.client.get(prefix+module,headers=first)
        self.assertEqual(hit.content,binary)
        self.assertEqual(hit.headers.get('x-pocket-cache'),'matched-frontend')
        self.assertEqual((await self.client.get(prefix+module,headers=other)).status_code,404)
        cached=await self.client.get(prefix+module,headers={**first,'if-none-match':hit.headers['etag']})
        self.assertEqual(cached.status_code,304)
        (site_root/'natsum.html').write_text(html+'<!-- newer build -->')
        (site_root/module).write_bytes(b'/* later desktop */')
        after=await self.client.get(prefix+module,headers=first)
        self.assertEqual(after.content,binary)
        self.assertNotEqual(after.headers.get('x-pocket-cache'),'matched-frontend')

    async def test_unresponsive_desktop_obeys_the_probe_timeout_and_releases_request(self):
        from backend.natsum_pocket_link import Connection
        packets=[]
        ws=SimpleNamespace(send_json=AsyncMock(side_effect=lambda data:packets.append(data['op'])))
        relay=SimpleNamespace(check_binding=lambda _:None,auth=lambda _:'test',links={})
        link=relay.links['fixture']=Connection(relay,{'id':'fixture'},ws)
        async with httpx.AsyncClient(transport=link,timeout=.02) as client:
            async with asyncio.timeout(2):
                with self.assertRaises(httpx.ReadTimeout):
                    await client.get('http://127.0.0.1/check',headers={'x-natsum-remote-auth':'test'})
        self.assertEqual(link.waiters,{})
        self.assertEqual(packets,['request','end','cancel'])


    async def test_identical_installation_and_session_ids_across_transport_loss(self):
        a,first=await self.desktop(2)
        b,second=await self.desktop(3)
        self.assertNotEqual(a,b)
        phone={2:self.login(2),3:self.login(3)}
        async def read(uid,did,expected):
            prefix='/natsum/devices/'+did+'/natsum-files/v1/natsum/'
            reply=await self.client.post(prefix+'history',headers={**phone[uid],'x-natsum-intent':'1'},
                                         json={'op':'load','sessionId':'same-fixture'})
            if expected is None:
                self.assertEqual(reply.status_code,404)
                self.assertNotIn('only-member-',reply.text)
            else:
                self.assertEqual(reply.status_code,200)
                self.assertEqual([r['answer'] for r in reply.json()['value']['turns']],[expected])
        await read(2,a,first)
        await read(3,b,second)
        await read(2,b,None)
        await read(3,a,None)
        other_channel=self.relay.links[b]
        grant=self.relay.row(a)
        async with self.relay.lock:
            await self.relay.links.pop(a).shutdown(1012)
            self.assertFalse(await self.relay.probe(grant))
            await read(3,b,second)
        async with asyncio.timeout(20):
            while a not in self.relay.links or not await self.relay.probe(grant):
                await asyncio.sleep(.08)
        self.assertEqual(grant,self.relay.row(a))
        self.assertIs(other_channel,self.relay.links[b])
        await read(2,a,first)
        await read(3,a,None)
        await read(3,b,second)
