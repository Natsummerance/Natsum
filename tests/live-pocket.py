"""Opt-in loopback acceptance with disposable New API accounts and real Chisel.
Run using the DeekSuck Python environment. All account databases are temporary.
"""
import asyncio,json,os,secrets,subprocess,sys,tempfile,threading
from pathlib import Path
import httpx,uvicorn
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend/natsum-service'),str(ROOT.parent/'deeksuck')]
from backend.server import create_app
from backend.dsh_pocket import ORIGIN
import embedded_deeksuck as core
from native import sandbox
from deeksuck_auth import DeekSuckBridge
from service import Server,Workspace
from history import History
from model_services import LocalModelServices
from remote import RemoteBinding

async def main(state):
    os.environ.update(NATSUM_DATA_ROOT=str(state),NATSUM_SERVICES_CONFIG=str(state/'local.json'))
    os.environ.pop('NATSUM_DEEKSUCK_URL',None)
    cp,wp,np=core.port(),core.port(),core.port()
    base=f'http://127.0.0.1:{cp}'
    origin=f'http://127.0.0.1:{wp}'
    env=dict(PATH=os.environ['PATH'],HOME=str(state),PORT=str(cp),SQLITE_PATH=str(state/'new-api.db'),
             SESSION_SECRET=secrets.token_urlsafe(48),GIN_MODE='release',ENABLE_PPROF='false',GOMAXPROCS='2')
    child=subprocess.Popen(sandbox([str(ROOT/'runtime/deps/new-api/new-api'),'--port',str(cp)]),
        cwd=state,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    core.children.append(child)
    for _ in range(150):
        if core.ready(cp,'/api/status'):break
        if child.poll() is not None:raise RuntimeError('New API startup failed')
        await asyncio.sleep(.1)
    else:raise TimeoutError('New API startup')
    core.managed_core_port=cp
    admin={'username':'pocketadmin','password':secrets.token_urlsafe(15)}
    member={'username':'pocketmember','password':secrets.token_urlsafe(15)}
    core.core_request('POST','/api/setup',{**admin,'confirmPassword':admin['password'],'SelfUseModeEnabled':False,'DemoSiteEnabled':False})
    core.core_request('POST','/api/user/register',member)
    print('temporary accounts created',flush=True)
    os.environ['DEEKSUCK_NATSUM_UPSTREAM']=f'http://127.0.0.1:{np}'
    site=create_app(state=state/'site',core_url=base,adapter_url=base)
    gateway=site.state.gateway
    gateway.natsum_devices.public_origin=origin
    uv=uvicorn.Server(uvicorn.Config(site,host='127.0.0.1',port=wp,lifespan='off',log_level='error',access_log=False))
    worker=asyncio.create_task(uv.serve())
    for _ in range(100):
        if uv.started:break
        await asyncio.sleep(.05)
    assert uv.started
    account=DeekSuckBridge(wp)
    work=state/'workspace';work.mkdir()
    ws=Workspace(str(work))
    front=Workspace(os.environ.get('NATSUM_PROJECT_DIST') or str(ROOT/'frontend/gloom-app/natsum-web-dist'))
    if os.environ.get('NATSUM_TEST_MOBILE')=='1':
        cfg=json.loads((Path.home()/'Library/Application Support/Natsum/desktop.json').read_text())
        models=LocalModelServices(cfg.get('omlxPort',8000),cfg['omlxSettings'],cfg['modelCatalog'],cfg['modelPolicy'])
    else:models=LocalModelServices(8000,'','','')
    native=Server(np,ws,f'http://127.0.0.1:{np}',frontend=front,deeksuck=account,omlx=models)
    native.data_root=str(state/'profile');native.history=History(str(state/'history.sqlite'),ws.root,None)
    binding=RemoteBinding(native);native.remote=binding
    thread=threading.Thread(target=native.serve_forever,daemon=True);thread.start()
    try:
        auth,key=await asyncio.to_thread(account.login,member,None)
        assert auth['user']['role']=='member'
        print('native member login',flush=True)
        if os.environ.get('NATSUM_TEST_BILLING')=='1':
            # An isolated gateway, temporary assets and disposable member only.
            # No real payments, approvals or account balance changes.
            assert Path(gateway.state).resolve().is_relative_to(state.resolve())
            qr=Path(gateway.state)/'recharge'/'wechat-collection.png'
            qr.parent.mkdir(exist_ok=True)
            import base64
            qr.write_bytes(base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLttQAAAABJRU5ErkJggg=='))
            async def billing(path,body=None):
                payload={'path':'/api/'+path,'method':'GET' if body is None else 'POST'}
                if body is not None:payload['body']=body
                return await asyncio.to_thread(account.site,key,payload)
            plans=await billing('recharge')
            assert plans['enabled'] and plans['plans'] and not plans['orders']
            plan=plans['plans'][0]
            initial=(await billing('overview'))['credits']['balance']
            order=await billing('recharge/orders',{'plan':plan['id']})
            assert order['status']=='pending' and order['amount_fen']==plan['amount_fen']
            assert (await billing('recharge/orders',{'plan':plan['id']}))['id']==order['id']
            result=await billing('recharge/orders/'+order['id']+'/submit',{'transaction_ref':'0'*20})
            assert result['status']=='submitted'
            assert (await billing('recharge'))['orders'][0]['status']=='submitted'
            assert (await billing('overview'))['credits']['balance']==initial
            print('DeekSuck isolated plans, pending order, idempotent order, submitted receipt, unchanged credits',flush=True)
        # Directly exercise the account binding after model selection. The test
        # site owns no paid model catalog and never submits inference.
        await asyncio.to_thread(binding.ensure,account,key)
        for _ in range(200):
            status=binding.state(account,key)
            if status['online'] or not status['enabled']:break
            await asyncio.sleep(.08)
        assert status['online'],status.get('reason')
        prefix=status['pocketUrl']
        print('reverse tunnel online',flush=True)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=site),base_url=ORIGIN,headers={'Origin':ORIGIN,'X-Natsum-Intent':'1'}) as portal:
            login_page=await portal.get('/natsum/',headers={'Accept':'text/html'})
            assert login_page.status_code==401 and 'data-dp-member="true"' in login_page.text
            response=await portal.post('/api/login',json=member)
            response.raise_for_status()
            portal.headers['X-CSRF-Token']=response.json()['csrf_token']
            devices=(await portal.get('/api/harness/devices')).json()['devices']
            assert len(devices)==1 and devices[0]['online']
            entry=await portal.get('/natsum/',headers={'Accept':'text/html'})
            assert entry.status_code==303 and entry.headers['location']==prefix,(entry.status_code,entry.headers.get('location'))
            denied=await portal.post('/natsum/natsum-files/v1/workspace/info',json={})
            assert denied.status_code==403
            page=await portal.get(prefix,headers={'Accept':'text/html'})
            assert page.status_code==200 and '__NATSUM_POCKET__' in page.text,page.status_code
            import re
            entries=re.findall(r"""<(?:script|link)\b[^>]*?\b(?:src|href)=["']([^"']+)""",page.text)
            assert entries and all(not url.startswith('/assets/') for url in entries)
            import urllib.parse
            script=next(url for url in entries if url.endswith('.js'))
            src=urllib.parse.urljoin(prefix,script)
            assert src.startswith(prefix)
            loaded=await portal.get(src)
            assert loaded.status_code==200 and 'javascript' in loaded.headers['content-type']
            if os.environ.get('NATSUM_TEST_MOBILE')=='1':
                browser=await asyncio.create_subprocess_exec('node',str(ROOT/'tests/pocket-browser.cjs'),str(wp),
                    stdin=asyncio.subprocess.PIPE)
                await browser.communicate(json.dumps(member).encode())
                assert browser.returncode==0
            async def request(path,payload):
                result=await portal.post(prefix+'natsum-files/v1/'+path,json=payload)
                result.raise_for_status()
                return result.json()['value']
            assert (await request('workspace/info',{}))['root']==str(work)
            assert (await request('natsum/auth/session',{}))['user']['role']=='member'
            services=await request('natsum/gloom',dict(service='runtime',method='describe',args=[]))
            assert 'saveProject' in services['project'] and 'deleteProject' in services['project']
            async def project(method,*args):
                return await request('natsum/gloom',dict(service='project',method=method,args=list(args)))
            child_root=work/'pocket-demo'
            child_root.mkdir()
            saved=await project('saveProject',{'roots':[str(child_root)]})
            assert any(item['id']==saved['id'] for item in await project('readProjects'))
            await project('deleteProject',saved['id'])
            assert child_root.is_dir()
            assert all(item['id']!=saved['id'] for item in await project('readProjects'))
            print('Pocket HTML, account, workspace, project create/read/remove and runtime',flush=True)
            await asyncio.to_thread(binding.call,{'op':'selection','provider':'oMLX'},account,key)
            assert not binding.state(account,key)['enabled']
            assert not (await portal.get('/api/harness/devices')).json()['devices'][0]['enabled']
            offline=await portal.get('/natsum/',headers={'Accept':'text/html'})
            assert offline.status_code==303 and offline.headers['location']=='/#natsum-devices'
            print('switch to oMLX revoked device',flush=True)
            if os.environ.get('NATSUM_TEST_MOBILE')=='1':
                if os.environ.get('NATSUM_TEST_INFERENCE')=='1':
                    check=secrets.token_hex(6)
                    (work/'pocket-proof.txt').write_text(check)
                    events=native.native_services
                    sub={'service':'agent','event':'onDynamicRemoteConversationTelemetry','id':'local-observer','arg':{}}
                    events.events_call('subscribe',[sub],executor='pi')
                browser=await asyncio.create_subprocess_exec('node',str(ROOT/'tests/pocket-browser.cjs'),str(wp),'admin',
                    stdin=asyncio.subprocess.PIPE)
                await browser.communicate(json.dumps(admin).encode())
                assert browser.returncode==0
                if os.environ.get('NATSUM_TEST_INFERENCE')=='1':
                    records=events.events_call('poll',[sub],executor='pi')['events']
                    assert [e['value']['elementName'] for e in records]==['agent_step','message_completion']
                    assert check not in json.dumps(records)
                    assert native.history.call({'op':'load','sessionId':records[-1]['value']['talkId']})['turns'][-1]['answer'].find(check)>=0
                    events.events_call('unsubscribe',[sub],executor='pi')
                    print('Real Pocket -> Pi -> oMLX -> tools -> saved reply + local telemetry',flush=True)
    finally:
        await asyncio.to_thread(binding.stop,revoke=True)
        await asyncio.to_thread(native.shutdown)
        native.server_close();thread.join();native.history.close();front.close();ws.close()
        await gateway.natsum_devices.close()
        uv.should_exit=True;await worker
        await gateway.core.close();await gateway.adapter.aclose()

if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='natsum-live-pocket-') as directory:
        try:asyncio.run(main(Path(directory).resolve()))
        finally:core.stop()
