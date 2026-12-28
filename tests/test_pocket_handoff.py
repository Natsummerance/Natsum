"""Switch members on one loopback desktop without moving local workspace data.

Use the DeekSuck test environment. A private New API database supplies site
logins. Only the model picker has a fixture entry; no model call is made.
"""
import asyncio
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT.parent / 'deeksuck'
CORE = ROOT / 'runtime/deps/new-api/new-api'
if not (SITE / 'backend/server.py').is_file() or not CORE.is_file():
    raise unittest.SkipTest('Needs the local DeekSuck checkout and packaged New API')
sys.path[:0] = [str(ROOT / 'backend/natsum-service'), str(SITE)]
try:
    import httpx
    import uvicorn
    from backend.server import create_app
    from backend.dsh_pocket import ORIGIN
except ModuleNotFoundError as missing:
    raise unittest.SkipTest('Use the DeekSuck test environment: ' + missing.name)

import embedded_deeksuck as core
from deeksuck_auth import DeekSuckBridge
from history import History
from native import sandbox
from remote import RemoteBinding
from service import Server, Workspace


class SameDesktopHandoff(unittest.IsolatedAsyncioTestCase):
    sid = 'single-installation'
    api = 'natsum-files/v1/natsum/'

    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='natsum-handoff-'))).resolve()
        core_port, site_port, desktop_port = core.port(), core.port(), core.port()
        base = f'http://127.0.0.1:{core_port}'
        origin = f'http://127.0.0.1:{site_port}'
        local = f'http://127.0.0.1:{desktop_port}'
        self.enterContext(patch.dict(os.environ, {
            'NATSUM_DATA_ROOT': str(root), 'NATSUM_SERVICES_CONFIG': str(root / 'only-this-check.json'),
            'NATSUM_DEEKSUCK_URL': origin, 'DEEKSUCK_NATSUM_UPSTREAM': local,
            'NATSUM_CHISEL_BINARY': str(root/'no-chisel.exe'), 'DEEKSUCK_CHISEL_BINARY': str(root/'missing'),
        }))
        self.enterContext(patch.object(core, 'managed_core_port', core_port))
        env = dict(PATH=os.environ['PATH'], HOME=str(root), PORT=str(core_port),
                   SQLITE_PATH=str(root / 'new-api.db'), SESSION_SECRET=secrets.token_urlsafe(48),
                   GIN_MODE='release', ENABLE_PPROF='false', GOMAXPROCS='2')
        child = subprocess.Popen(sandbox([str(CORE), '--port', str(core_port)]), cwd=root, env=env,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def stop_core():
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        self.addCleanup(stop_core)
        async with asyncio.timeout(18):
            while not await asyncio.to_thread(core.ready, core_port, '/api/status'):
                self.assertIsNone(child.poll())
                await asyncio.sleep(.08)
        password = secrets.token_urlsafe(16)
        await asyncio.to_thread(core.core_request, 'POST', '/api/setup', dict(
            username='localowner', password=password, confirmPassword=password,
            SelfUseModeEnabled=False, DemoSiteEnabled=False))
        self.members = [{
            'username': name,
            'password': secrets.token_urlsafe(16),
        } for name in ('memberfirst', 'membersecond')]
        for member in self.members:
            await asyncio.to_thread(core.core_request, 'POST', '/api/user/register', member)
        app = create_app(state=root / 'site', core_url=base, adapter_url=base)
        gateway = app.state.gateway
        self.relay = gateway.natsum_devices
        self.relay.public_origin = origin
        uv = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=site_port,
                                         lifespan='off', log_level='error', access_log=False))
        worker = asyncio.create_task(uv.serve())

        async def stop_gateway():
            await self.relay.close()
            uv.should_exit = True
            await worker
            await gateway.core.close()
            await gateway.adapter.aclose()
        self.addAsyncCleanup(stop_gateway)
        async with asyncio.timeout(10):
            while not uv.started:
                await asyncio.sleep(.03)
        bridge = DeekSuckBridge(site_port)
        self.assertEqual(bridge.origin(), origin)
        self.work = root / 'workspace'
        self.work.mkdir()
        workspace = Workspace(str(self.work))
        self.addCleanup(workspace.close)
        catalog = SimpleNamespace(models=lambda: [dict(provider='DeekSuck', id='fixture')],
                                  finish=lambda *_: None)
        project=Path(os.environ.get('NATSUM_PROJECT_DIST',ROOT/'frontend/gloom-app/natsum-web-dist'))
        if not (project/'natsum.html').is_file():
            project=root/'web'
            project.mkdir()
            (project/'natsum.html').write_text('<html><head><title>Natsum</title></head><body></body></html>')
        frontend=Workspace(str(project.resolve()))
        self.addCleanup(frontend.close)
        host = Server(desktop_port, workspace, local, deeksuck=bridge, omlx=catalog,frontend=frontend)
        host.data_root = root / 'desktop'
        host.history = History(str(root / 'history.sqlite'), workspace.root, None)
        self.addCleanup(host.history.close)
        self.binding = host.remote = RemoteBinding(host)
        thread = threading.Thread(target=host.serve_forever, daemon=True)
        thread.start()

        async def stop_host():
            await asyncio.to_thread(self.binding.stop, revoke=True)
            await asyncio.to_thread(host.shutdown)
            host.server_close()
            thread.join()
        self.addAsyncCleanup(stop_host)
        self.desktop = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=local, trust_env=False, headers={'Origin': local, 'X-Natsum-Intent': '1'}))
        # Production-format URLs are handled in process by ASGI, not DNS.
        self.phones = [await self.enterAsyncContext(httpx.AsyncClient(
            base_url=ORIGIN, transport=httpx.ASGITransport(app=app), trust_env=False,
            headers={'Origin': ORIGIN, 'X-Natsum-Intent': '1'})) for _ in self.members]
        self.marker = secrets.token_hex(8)
        now = int(time.time() * 1000)
        host.history.call(dict(op='append', sessionId=self.sid, expectedTurnCount=0, turn=dict(
            id='local-turn', text='Local fixture', answer=self.marker, reasoning='', model='fixture',
            provider='DeekSuck', executor='pi', state='completedSuccess', started=now, ended=now+1)))

    async def device(self, path, **body):
        result = await self.desktop.post('/' + self.api + path, json=body)
        self.assertEqual(result.status_code, 200, path)
        return result.json()['value']

    async def login_phone(self, index):
        phone = self.phones[index]
        response = await phone.post('/api/login', json=self.members[index])
        self.assertEqual(response.status_code, 200)
        phone.headers['X-CSRF-Token'] = response.json()['csrf_token']
        return response.json()['user']['id']

    async def attach(self, index):
        user = (await self.device('auth/login', **self.members[index]))['user']
        self.assertEqual(user['role'], 'member')
        self.assertFalse((await self.device('remote', op='status'))['enabled'])
        await self.device('remote', op='selection', provider='DeekSuck', model='fixture')
        async with asyncio.timeout(18):
            while True:
                state = await self.device('remote', op='status')
                self.assertTrue(state['enabled'])
                if state['online'] and await self.relay.probe(self.relay.row(state['deviceId'])):
                    break
                await asyncio.sleep(.06)
        self.assertEqual(state['owner']['id'], user['id'])
        with self.binding.lock:
            self.assertEqual(self.binding.registration[2]['transport'],'natsum-pocket-v1')
            receipt = self.binding.registration[2]['auth']
        self.assertTrue(bool(self.binding.authorize(receipt)))
        return state['pocketUrl'], receipt

    async def portal(self, index, mount, *, connected):
        phone = self.phones[index]
        response = await phone.get('/api/harness/devices')
        self.assertEqual(response.status_code, 200)
        devices = response.json()['devices']
        self.assertEqual([(d['pocketUrl'], d['enabled'], d['online']) for d in devices],
                         [(mount, connected, connected)] if mount else [])
        entry = await phone.get('/natsum/', headers={'Accept': 'text/html'})
        self.assertEqual(entry.status_code, 303)
        self.assertEqual(entry.headers['location'], mount if connected else '/#natsum-devices')
        if connected:
            auth = await phone.post(mount + self.api + 'auth/session', json={})
            self.assertEqual(auth.status_code, 200)
            self.assertEqual(auth.json()['value']['user']['username'], self.members[index]['username'])

    async def control(self, index, mount, permission, status=200):
        phone = self.phones[index]
        history = await phone.post(mount + self.api + 'history', json=dict(op='load', sessionId=self.sid))
        self.assertEqual(history.status_code, status)
        change = await phone.post(mount + self.api + 'modes',
                                  json=dict(op='permission', sessionId=self.sid, value=permission))
        self.assertEqual(change.status_code, status)
        if status == 200:
            self.assertEqual(history.json()['value']['turns'][0]['answer'], self.marker)
            self.assertEqual(change.json()['value']['permissions']['currentValue'], permission)
        else:
            self.assertNotIn(self.marker, history.text)

    async def verify_desktop(self, permission):
        record = await self.device('history', op='load', sessionId=self.sid)
        self.assertEqual([t['answer'] for t in record['turns']], [self.marker])
        mode = await self.device('modes', op='get', sessionId=self.sid)
        self.assertEqual(mode['permissions']['currentValue'], permission)
        info = await self.desktop.post('/natsum-files/v1/workspace/info', json={})
        self.assertEqual(info.json()['value']['root'], str(self.work))

    async def test_no_external_runtime_and_full_reconnect(self):
        await self.login_phone(0)
        mount, receipt = await self.attach(0)
        device=mount.split('/')[-2]
        await self.portal(0,mount,connected=True)
        await self.control(0,mount,'read-only')
        self.assertFalse(self.relay.channels)
        self.assertIn("revision", self.binding.registration[2])
        stale=await self.phones[0].post('/api/harness/devices/'+device+'/disable',json={'revision':'older'})
        self.assertEqual(stale.status_code,409)
        self.assertTrue(self.relay.row(device)['enabled'])
        # Trigger an actual WebSocket service restart while both application
        # and site sessions remain alive. No desktop re-login.
        original=self.relay.links[device]
        await original.shutdown(1012)
        async with asyncio.timeout(16):
            while self.relay.links.get(device) in (None,original) or not await self.relay.probe(self.relay.row(device)):
                await asyncio.sleep(.12)
        await self.portal(0,mount,connected=True)
        self.assertTrue(self.binding.authorize(receipt))
        await self.control(0,mount,'workspace-write')
        await self.verify_desktop('workspace-write')
        page=await self.phones[0].get(mount,headers={'Accept':'text/html'})
        self.assertEqual(page.status_code,200)
        self.assertIn('Natsum',page.text)

    async def test_local_workspace_survives_owner_and_phone_changes(self):
        first, second = await self.login_phone(0), await self.login_phone(1)
        self.assertNotEqual(first, second)
        mount_a, first_receipt = await self.attach(0)
        install = self.binding._install_id()
        await self.portal(0, mount_a, connected=True)
        await self.portal(1, None, connected=False)
        await self.control(0, mount_a, 'read-only')
        await self.control(1, mount_a, 'workspace-write', status=404)
        await self.verify_desktop('read-only')

        # A single desktop switches members, without replacing its profile.
        mount_b, second_receipt = await self.attach(1)
        self.assertNotEqual(mount_a, mount_b)
        self.assertEqual(self.binding._install_id(), install)
        self.assertTrue(self.binding.authorize(first_receipt) is None)
        await self.portal(0, mount_a, connected=False)
        await self.portal(1, mount_b, connected=True)
        await self.control(0, mount_a, 'workspace-write', status=409)
        await self.control(0, mount_b, 'workspace-write', status=404)
        await self.verify_desktop('read-only')
        await self.control(1, mount_b, 'workspace-write')
        await self.verify_desktop('workspace-write')

        # Signing out of the phone does not sign out the currently bound desktop.
        result = await self.phones[1].post('/api/logout', json={})
        self.assertEqual(result.status_code, 200)
        await self.control(1, mount_b, 'read-only', status=401)
        self.assertTrue((await self.device('remote', op='status'))['enabled'])
        self.assertEqual(await self.login_phone(1), second)
        await self.portal(1, mount_b, connected=True)
        await self.control(1, mount_b, 'read-only')
        await self.verify_desktop('read-only')

        # Registering A again keeps the same installation but rotates its grant.
        self.assertTrue((await self.device('auth/logout'))['success'])
        mount_a2, current = await self.attach(0)
        self.assertEqual(mount_a2, mount_a)
        self.assertEqual(self.binding._install_id(), install)
        self.assertFalse(first_receipt == current)
        self.assertTrue(self.binding.authorize(first_receipt) is None)
        self.assertTrue(self.binding.authorize(second_receipt) is None)
        await self.portal(1, mount_b, connected=False)
        await self.portal(0, mount_a2, connected=True)
        await self.control(1, mount_b, 'workspace-write', status=409)
        await self.control(1, mount_a2, 'workspace-write', status=404)
        await self.control(0, mount_a2, 'workspace-write')
        await self.verify_desktop('workspace-write')


if __name__ == '__main__':
    unittest.main()
