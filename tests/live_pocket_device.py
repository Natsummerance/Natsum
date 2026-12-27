"""Opt-in production account ➜ disposable Natsum ➜ real DeekSuck relay.

The operator supplies a website login on stdin. All model turns use a resident
local oMLX model. No personal Natsum profile or site content is loaded. Only
the random installation registered here is eligible for removal.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from uuid import uuid4

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend/natsum-service'))
from deeksuck_auth import DeekSuckBridge, SITE_COOKIE
from embedded_deeksuck import port
from history import History
from model_services import LocalModelServices
from remote import RemoteBinding
from service import Server, Workspace

SITE = 'https://ai.iphone5.cn'
API = 'natsum-files/v1/'
PHASE = 'opt-in'


def check(ok, label):
    if not ok:
        raise RuntimeError(label)


def stage(name):
    global PHASE
    PHASE = name
    print('stage', name, flush=True)


def status(response, code=200):
    if response.status_code != code:
        label = ''
        if response.headers.get('content-type','').startswith('application/json'):
            value = response.json().get('error',{})
            if isinstance(value,dict) and re.fullmatch('[a-z_]{1,42}',str(value.get('code',''))):
                label = ' '+value['code']
        raise RuntimeError('HTTP '+str(response.status_code)+label)
    return response


def run(state, credentials):
    with owned_host(state) as (desktop, phone, binding, name, work):
        verify(desktop, phone, credentials, binding, name, work)


@contextmanager
def owned_host(state):
    """One process per profile so even the native kernel homes stay isolated."""
    work = state / 'workspace'
    work.mkdir()
    config = state / 'services.json'
    config.write_text(json.dumps({'deeksuckBaseUrl': SITE, 'omlxBaseUrl': 'http://127.0.0.1:8000'}))
    os.environ.update(NATSUM_DATA_ROOT=str(state/'profile'), NATSUM_SERVICES_CONFIG=str(config),
                      NATSUM_DEEKSUCK_URL=SITE)
    account = DeekSuckBridge(8800)
    check(account.origin() == SITE, 'unexpected identity provider')
    cfg = json.loads((Path.home()/'Library/Application Support/Natsum/desktop.json').read_text())
    models = LocalModelServices(8000, cfg['omlxSettings'], cfg['modelCatalog'], cfg['modelPolicy'])
    p = port()
    origin = 'http://127.0.0.1:'+str(p)
    ws = Workspace(str(work))
    front = Workspace(os.environ.get('NATSUM_PROJECT_DIST') or str(ROOT/'frontend/gloom-app/natsum-web-dist'))
    srv = Server(p,ws,origin,frontend=front,deeksuck=account,omlx=models)
    srv.data_root = str(state/'profile')
    srv.history = History(str(state/'natsum.sqlite'),ws.root,None)
    binding = srv.remote = RemoteBinding(srv)
    name = 'Natsum-proof-'+secrets.token_hex(8)
    binding.info['deviceName'] = name
    worker = threading.Thread(target=srv.serve_forever, daemon=True)
    worker.start()
    try:
        with httpx.Client(base_url=origin, trust_env=False, timeout=40, headers={
                'Origin':origin, 'X-Natsum-Intent':'1'}) as desktop, httpx.Client(
                base_url=SITE, trust_env=False, timeout=95, headers={
                'Origin':SITE, 'X-Natsum-Intent':'1'}) as phone:
            yield desktop, phone, binding, name, work
    finally:
        binding.stop(revoke=True)
        srv.shutdown()
        worker.join()
        srv.server_close()
        if srv.runs is not None:srv.runs.close()
        if srv.terminals is not None:srv.terminals.close()
        srv.history.close()
        front.close()
        ws.close()


def verify(desktop, phone, credentials, binding, name, work):
    def local(path, **data):
        return status(desktop.post('/'+API+'natsum/'+path,json=data)).json()['value']

    def devices():
        return [row for row in status(phone.get('/api/harness/devices')).json()['devices']
                if row['name']==name]

    def online():
        end = time.monotonic()+60
        while time.monotonic()<end:
            result=local('remote',op='status')
            check(result['enabled'],'device registration failed')
            if result['online']:
                owned=devices()
                if (len(owned)==1 and owned[0]['deviceId']==result.get('deviceId') and
                        owned[0]['online'] and owned[0]['pocketUrl']==result.get('pocketUrl')):
                    return result
            time.sleep(.65)
        raise TimeoutError('reverse tunnel not ready')

    desktop_signed = phone_signed = registration = False
    try:
        stage('login on desktop')
        user = local('auth/login',**credentials)['user']
        desktop_signed = True
        stage('independent phone login')
        status(phone.post('/api/login',json=credentials))
        identity = status(phone.get('/api/session')).json()
        phone.headers['X-CSRF-Token'] = identity['csrf_token']
        phone_signed = True
        check(user['id']==identity['user']['id'] and user['username']==credentials['username'],'identity mismatch')
        check(not devices(),'unexpected duplicate test name')
        stage('select a real website model')
        catalog = local('models')['models']
        remote = [m for m in catalog if m['provider']=='DeekSuck']
        loaded = [m for m in catalog if m['provider']=='oMLX' and m.get('loaded') and not m.get('loading')]
        check(len(loaded)==1,'expected one resident local model')
        check(remote,'no model in account catalog')
        site_model = next((m for m in remote if m['id']==loaded[0]['id']),remote[0])
        selection = dict(op='selection',provider='DeekSuck',model=site_model['id'])
        registration = True
        local('remote',**selection)
        stage('verify real HTTPS device tunnel')
        current = online()
        did = current['deviceId']
        prefix = current['pocketUrl']
        check(re.fullmatch('[0-9a-f]{32}',did) and prefix=='/natsum/devices/'+did+'/', 'unexpected mount')
        check(current['owner']['id']==user['id'],'wrong owner')
        print('pass formal '+user['role']+' account, real catalog, registered device and public probe',flush=True)
        if user['role']=='member':
            entry = status(phone.get('/natsum/',headers={'accept':'text/html'}),303)
            check(entry.headers.get('location')==prefix,'member routing')
            status(phone.post('/natsum/'+API+'workspace/info',json={}),403)
            print('pass member redirected to own device, direct host denied',flush=True)

        def post(path, **data):
            return status(phone.post(prefix+API+path,json=data)).json()['value']

        stage('device scope and native session controls')
        check(post('workspace/info')['root']==str(work),'wrong workspace')
        check(post('natsum/auth/session')['user']['id']==user['id'],'wrong native account')
        status(phone.post(prefix+API+'natsum/remote',json={'op':'disable'}),403)
        status(phone.post(prefix+API+'natsum/auth/logout',json={}),403)
        sid = uuid4().hex
        def mode(op,**data):
            return post('natsum/modes',op=op,sessionId=sid,**data)
        mode('permission',value='workspace-write')
        active=mode('plan',executor='auto',active=True)
        read=local('modes',op='get',sessionId=sid)
        check(read['revision']==active['revision'] and read['plan']['active'] and
              read['permissions']['effectiveValue']=='read-only','plan state differs')
        local('modes',op='plan',executor='auto',active=False,sessionId=sid)
        released=mode('get')
        check(not released['plan']['active'] and released['permissions']['effectiveValue']=='workspace-write','grant restoration')
        print('pass phone plan and desktop exit restore original grant',flush=True)
        stage('mobile browser, file proof and history')
        rid=uuid4().hex
        marker=str(secrets.randbelow(90000000)+10000000)
        (work/'proof.txt').write_text(marker)
        proof={'cookie':phone.cookies[SITE_COOKIE], 'prefix':prefix, 'sid':sid, 'rid':rid,
               'marker':marker,'model':loaded[0]['id'],'effort':loaded[0].get('defaultEffort')}
        signal = work.parent / 'ready-to-detach'
        proof['signal'] = str(signal)
        with subprocess.Popen(['node',str(ROOT/'tests/pocket-device-browser.cjs')],
                              stdin=subprocess.PIPE,cwd=ROOT) as browser:
            try:
                browser.stdin.write(json.dumps(proof).encode())
                browser.stdin.close()
                deadline=time.monotonic()+410
                while not signal.is_file() and browser.poll() is None and time.monotonic()<deadline:
                    time.sleep(.2)
                if signal.is_file():
                    local('remote',op='selection',provider='oMLX',model=loaded[0]['id'])
                check(browser.wait(timeout=56)==0,'mobile check failed')
            finally:
                if browser.poll() is None:browser.terminate()
        turns=local('history',op='load',sessionId=sid)['turns']
        check(len(turns)==1 and turns[0]['id']==rid and turns[0]['state']=='completedSuccess' and
              marker in turns[0]['answer'] and turns[0]['permission']=='read-only','desktop proof')
        print('pass public device turn and desktop history agree',flush=True)
        stage('provider switch and same-device reconnect')
        check(not local('remote',op='status')['enabled'] and not devices()[0]['enabled'],'device still enabled')
        denied=phone.post(prefix+API+'workspace/info',json={})
        check(denied.status_code in (401,403,404,409,410,503),'previous grant still active')
        local('remote',**selection)
        check(online()['deviceId']==did,'registration did not reuse installation')
        check(post('workspace/info')['root']==str(work),'lost workspace after reconnect')
        check(mode('get')['permissions']['currentValue']=='read-only','grant after reconnect')
        print('pass switch to local disables the device, switch back reconnects the same installation',flush=True)
    finally:
        try:
            if registration:
                binding.stop(revoke=True)
                with binding.register_lock:pass
                for test in devices():
                    did=test['deviceId']
                    check(re.fullmatch('[0-9a-f]{32}',did) and test['name']==name,'cleanup ownership')
                    status(phone.post('/api/harness/devices/'+did+'/revoke',json={}))
                check(not devices(),'stale test device')
                print('pass removed only this temporary installation',flush=True)
        finally:
            try:
                if desktop_signed:local('auth/logout')
            finally:
                if phone_signed:status(phone.post('/api/logout',json={}))
        if desktop_signed and phone_signed:print('pass signed out both test sessions',flush=True)


if __name__=='__main__':
    check(os.environ.get('NATSUM_PUBLIC_DEVICE_PROOF')=='1','opt-in required')
    try:
        with tempfile.TemporaryDirectory(prefix='natsum-device-proof-') as directory:
            run(Path(directory).resolve(),json.load(sys.stdin))
    except Exception as error:
        reason=str(error) if type(error) in (RuntimeError,TimeoutError) else type(error).__name__
        # Never dump account responses or browser traces.
        print('failed',PHASE,reason if len(reason)<78 else type(error).__name__,flush=True)
        raise SystemExit(1)
