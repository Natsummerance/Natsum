"""Opt-in production check for two new, empty member accounts.

Run with NATSUM_PUBLIC_MEMBERS=1 and "final", sending a JSON array with
two username/password objects through a private pipe. Only disposable usernames
of the form pn18 + 14 lowercase hex characters are accepted. Existing members, administrators
and profiles with any pre-existing device are not test fixtures. This script
does not create or remove accounts, invoke a paid model, or save login data.
"""
from contextlib import ExitStack, contextmanager, nullcontext
import json
import multiprocessing
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

import httpx
from live_pocket_device import API, ROOT, SITE, SITE_COOKIE, check, owned_host, status
from pocket_link_interrupt import interruptible_link

DEVICES = '/api/harness/devices'
WORKSPACE = API+'workspace/info'
NATIVE = API+'natsum/'


def safe(error):
    if type(error) in (RuntimeError, TimeoutError) and re.fullmatch(r'[ a-zA-Z0-9._-]{1,90}', str(error)):
        return str(error)
    return type(error).__name__


def note(*text):
    print(*text, flush=True)


def host(pipe, original):
    """Use separate processes, native state, model configuration and project directories."""
    try:
        credentials, sid = pipe.recv()
        with ExitStack() as resources:
            root = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix='natsum-pair-'))).resolve()
            binary = Path(os.environ.get('NATSUM_CHISEL_BINARY', ROOT/'runtime/deps/chisel/chisel'))
            link = resources.enter_context(interruptible_link(root, binary) if original else nullcontext())
            desktop, _, binding, name, work = resources.enter_context(owned_host(root))

            def call(path, **body):
                return status(desktop.post('/'+NATIVE+path, json=body)).json()['value']

            marker = str(secrets.randbelow(90_000_000)+10_000_000)
            (work/'proof.txt').write_text(marker)
            tap_marker = str(secrets.randbelow(900_000_000)+100_000_000)
            (work/'tap.txt').write_text(tap_marker)
            pipe.send(('name', name))
            identity = call('auth/login', **credentials)['user']
            resources.callback(call, 'auth/logout')
            check(identity['role'] == 'member', 'not a member')
            catalog = call('models')['models']
            local = [m for m in catalog if m['provider']=='oMLX' and m.get('loaded') and not m.get('loading')]
            remote = [m for m in catalog if m['provider']=='DeekSuck']
            check(len(local)==1 and remote, 'expected one resident local model and a real site catalog')
            site_model = next((m for m in remote if m['id']==local[0]['id']), remote[0])
            selection = dict(op='selection', provider='DeekSuck', model=site_model['id'])
            call('remote', **selection)

            def online(after=None):
                deadline = time.monotonic()+85
                while time.monotonic() < deadline:
                    current = call('remote', op='status')
                    check(current['enabled'], 'registration no longer enabled')
                    if current['online'] and (after is None or link.opened > after):
                        check(current['owner']['id']==identity['id'], 'desktop binding mismatch')
                        return current
                    time.sleep(.35)
                raise TimeoutError('native desktop tunnel failed to connect')

            remote = online()
            pipe.send(('ready', dict(uid=identity['id'], prefix=remote['pocketUrl'], marker=marker, tap=tap_marker,
                                     model=local[0]['id'], effort=local[0].get('defaultEffort'), root=str(work))))
            while True:
                command = pipe.recv()
                if command == 'end':
                    binding.stop(revoke=True)
                    with binding.register_lock:
                        pass
                    break
                if isinstance(command, dict):
                    check(command.get('op') in ('plan','selectPlanExecutor') and command.get('sessionId')==sid
                          and set(command) <= {'op','expectedRevision','sessionId','executor','active'},
                          'unknown test mode')
                    reply = call('modes', **command)
                elif command == 'reconnect':
                    check(link is not None, 'no disposable connection')
                    process = binding.process
                    after = link.disconnect()
                    current = online(after)
                    reply = (process is binding.process and current['deviceId']==remote['deviceId']
                             and current['pocketUrl']==remote['pocketUrl'])
                elif command == 'disable':
                    reply = not call('remote', op='selection', provider='oMLX', model=local[0]['id'])['enabled']
                elif command == 'enable':
                    call('remote', **selection)
                    reply = online()['deviceId']==remote['deviceId']
                elif command == 'history':
                    turns = call('history', op='load', sessionId=sid)['turns']
                    reply = [dict(id=t['id'], state=t['state'], permission=t.get('permission'),
                                  confirmed=(marker if i==0 else tap_marker) in t['answer']) for i,t in enumerate(turns)]
                elif command == 'modes':
                    reply = call('modes', op='get', sessionId=sid)
                elif command == 'enter':
                    reply = call('modes', op='plan', executor='claude', active=True, sessionId=sid)
                elif command == 'exit':
                    reply = call('modes', op='plan', executor='claude', active=False, sessionId=sid)
                elif command in ('read-only', 'workspace-write'):
                    reply = call('modes', op='permission', value=command, sessionId=sid)
                else:
                    raise RuntimeError('unknown test command')
                pipe.send(('ok', reply))
        note('pass stopped temporary relay and signed out desktop')
        pipe.send(('end', True))
    except Exception as exc:
        note('desktop failure', safe(exc))
        pipe.send(('error', safe(exc)))
    finally:
        pipe.close()


def receive(pipe, name, timeout=100):
    check(pipe.poll(timeout), 'desktop verification timeout')
    key, value = pipe.recv()
    if key=='error':
        raise RuntimeError(value)
    check(key==name, 'unexpected desktop result')
    return value


class Pair:
    def __init__(self, sid, phone, pipe, data):
        self.phone, self.pipe, self.sid = phone, pipe, sid
        self.data = data
        self.prefix = data['prefix']
        self.rid = uuid4().hex
        self.tap_id = None

    def desktop(self, command):
        self.pipe.send(command)
        return receive(self.pipe, 'ok')

    def access(self, path, body):
        result = status(self.phone.post(self.prefix+NATIVE+path,json=body))
        return result.json()['value']

    def mode(self):
        return self.access('modes', dict(op='get',sessionId=self.sid))

    def verify(self):
        check(status(self.phone.post(self.prefix+WORKSPACE,json={})).json()['value']['root']==self.data['root'],
              'wrong temporary project')
        check(self.access('auth/session', {})['user']['id']==self.data['uid'], 'wrong remote user')
        check(self.mode()['revision']==self.desktop('modes')['revision'], 'desktop and phone revisions differ')

    def receipt(self):
        ids = [self.rid] + ([self.tap_id] if self.tap_id else [])
        check(self.desktop('history')==[dict(id=rid, state='completedSuccess', permission='read-only',
                                              confirmed=True) for rid in ids], 'unexpected native transcript')
        turns = self.access('history', dict(op='load', sessionId=self.sid))['turns']
        check([t['id'] for t in turns]==ids and self.data['marker'] in turns[0]['answer'] and
              (not self.tap_id or self.data['tap'] in turns[1]['answer']), 'phone and desktop results differ')


@contextmanager
def member(login, sid, primary):
    with httpx.Client(base_url=SITE,trust_env=False, timeout=95, follow_redirects=False,
                      headers={'Origin':SITE,'X-Natsum-Intent':'1'}) as phone:
        identity = status(phone.post('/api/login', json=login)).json()
        phone.headers['X-CSRF-Token'] = identity['csrf_token']

        def devices():
            return status(phone.get(DEVICES)).json()['devices']

        process = pipe = owned = info = None
        try:
            user = identity['user']
            check(user['role']=='member' and user['username']==login['username'], 'member account required')
            check(not devices(), 'only new accounts with no devices are permitted')
            ctx=multiprocessing.get_context('spawn')
            pipe, child = ctx.Pipe()
            process = ctx.Process(target=host, args=(child,primary))
            process.start()
            child.close()
            pipe.send((login,sid))
            owned = receive(pipe, 'name')
            info = receive(pipe, 'ready', 155)
            prefix = info['prefix']
            check(info['uid']==user['id'] and re.fullmatch('/natsum/devices/[a-f0-9]{32}/',prefix),
                  'unexpected device binding')
            rows = devices()
            check(len(rows)==1 and rows[0]['name']==owned and rows[0]['online'] and
                  rows[0]['pocketUrl']==prefix, 'member must see just their own online installation')
            entry = status(phone.get('/natsum/', headers={'Accept':'text/html'}), 303)
            check(entry.headers.get('location')==prefix, 'wrong default device')
            status(phone.post('/natsum/'+WORKSPACE,json={}),403)
            pair=Pair(sid,phone,pipe,info)
            pair.verify()
            note('pass normal member, own device, public default route, direct station denied')
            yield pair
        finally:
            try:
                if process is not None:
                    unwinding=sys.exc_info()[0] is not None
                    try:
                        if process.is_alive() and info is not None:
                            try:
                                pipe.send('end')
                                receive(pipe,'end',90)
                            except (EOFError, BrokenPipeError):
                                if not unwinding:
                                    raise RuntimeError('desktop verification ended early')
                    finally:
                        pipe.close()
                        process.join(12)
                        if process.is_alive():
                            process.terminate()
                            process.join()
                            raise RuntimeError('temporary desktop could not shut down')
            finally:
                try:
                    if owned:
                        for row in devices():
                            if row['name']!=owned:
                                continue
                            check(re.fullmatch('[0-9a-f]{32}',row['deviceId']), 'invalid test device')
                            status(phone.post(DEVICES+'/'+row['deviceId']+'/revoke', json={}))
                        check(not any(row['name']==owned for row in devices()),'test device not removed')
                        note('pass temporary registration removed')
                finally:
                    status(phone.post('/api/logout', json={}))
                    check(not status(phone.get('/api/session')).json().get('authenticated'), 'phone not signed out')


def isolation(a,b):
    check(a.prefix!=b.prefix and a.data['uid']!=b.data['uid'] and a.data['marker']!=b.data['marker'],
          'independent members required')
    for current,other in ((a,b),(b,a)):
        rows = status(current.phone.get(DEVICES)).json()['devices']
        check(len(rows)==1 and rows[0]['pocketUrl']==current.prefix, 'unexpected device in account')
        # Follow only the other, explicitly owned test link. No discovery of third-party identifiers.
        for path,body in [(WORKSPACE,{}), (NATIVE+'history',dict(op='load', sessionId=current.sid)),
                          (NATIVE+'modes',dict(op='get', sessionId=current.sid))]:
            status(current.phone.post(other.prefix+path,json=body),404)
    note('pass both directions: separate listings, foreign project, history and mode links denied')


def exercise(members, credentials, kind):
    data=[]
    for item in members:
        data.append(dict(**{k:item.data[k] for k in ('marker','tap','prefix','model','effort')},
                         sid=item.sid,rid=item.rid,cookie=item.phone.cookies[SITE_COOKIE]))
    if kind=='final':
        for row,login in zip(data,credentials):
            row['login']=login
    with subprocess.Popen(['node', str(ROOT/'tests/pocket-members.cjs')], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE,text=True,bufsize=1) as browser:
        try:
            browser.stdin.write(json.dumps(dict(kind=kind, members=data))+'\n')
            browser.stdin.flush()
            for line in browser.stdout:
                req=json.loads(line)
                if 'message' in req:
                    check(re.fullmatch(r'[a-zA-Z0-9 .,():_-]{1,150}',req['message']), 'invalid verification message')
                    note(req['message'])
                    continue
                key=req['device']
                check(key in (0,1), 'invalid test desktop')
                item=members[key]
                if req['op']=='receipt':
                    if 'tapId' in req:
                        check(key==1 and not item.tap_id and re.fullmatch('[a-zA-Z0-9_-]{1,128}',req['tapId']),
                              'unexpected mobile request')
                        item.tap_id=req['tapId']
                    item.receipt()
                    result=True
                else:
                    result=item.desktop(req['op'])
                browser.stdin.write(json.dumps(result)+'\n')
                browser.stdin.flush()
            check(browser.wait(timeout=15)==0, 'mobile browser verification failed')
        finally:
            if browser.poll() is None:
                browser.terminate()


def run(kind, credentials):
    check(os.environ.get('NATSUM_PUBLIC_MEMBERS')=='1', 'explicit opt in required')
    check(kind in ('probe','resume','fast','final'), 'invalid test kind')
    check(isinstance(credentials,list) and len(credentials)==2 and
          all(isinstance(c,dict) and set(c)=={'username','password'} and
              re.fullmatch('pn18[0-9a-f]{14}', c['username']) and c['password'] for c in credentials) and
          credentials[0]['username']!=credentials[1]['username'], 'two fresh test accounts required')
    sid=uuid4().hex
    with member(credentials[0],sid,True) as a, member(credentials[1],sid,False) as b:
        isolation(a,b)
        check(a.desktop('workspace-write')['permissions']['effectiveValue']=='workspace-write', 'initial grant')
        check(b.desktop('read-only')['permissions']['effectiveValue']=='read-only', 'initial second grant')
        check(a.desktop('enter')['plan']['active'] and not b.mode()['plan']['active'], 'plan isolation')
        check(a.mode()['permissions']['effectiveValue']=='read-only', 'plan must be read only')
        check(a.desktop('exit')['permissions']['effectiveValue']=='workspace-write', 'plan must restore grant')
        check(b.mode()['permissions']['effectiveValue']=='read-only', 'other grant changed')
        note('pass identical session id, independent mode stores and plan restoration')
        if kind=='probe':
            check(a.desktop('reconnect'), 'transport changed registration')
            a.verify()
            b.verify()
            note('pass encrypted transport interrupted, original client and device reconnected')
        else:
            exercise((a,b),credentials,kind)
            a.receipt()
            b.receipt()
            note('pass independent local file results stored once per member')
            isolation(a,b)
        check(a.desktop('disable'), 'disabled device still enabled')
        denied=a.phone.post(a.prefix+WORKSPACE,json={})
        check(denied.status_code in (401,403,404,409,410), 'previous grant accepted')
        b.verify()
        check(a.desktop('enable'), 'installation identity lost')
        a.verify()
        if kind!='probe':
            a.receipt()
            b.receipt()
        note('pass provider disconnect and reconnect, independent member unaffected')
    note('pass both isolated desktop and phone pairs released')


if __name__=='__main__':
    try:
        run(sys.argv[1],json.load(sys.stdin))
    except Exception as failure:
        note('failed',safe(failure))
        raise SystemExit(1)
