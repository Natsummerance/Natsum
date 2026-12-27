"""Owned DeekSuck ASGI mount -> real loopback Natsum HTTP server, no model.

Run in the DeekSuck environment beside the website source. The relay's two
loopback ports are joined directly in its private SQLite file. No public tunnel,
real logins, pre-existing projects or production session stores are used.
"""
import asyncio
import base64
import hashlib
import json
import secrets
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import quote
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT.parent / 'deeksuck'
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'backend/natsum-service')]
if not (SITE / 'backend/tests/test_natsum_devices.py').is_file():
    raise unittest.SkipTest('Requires the DeekSuck website checkout')
try:
    import httpx
    sys.path.insert(0, str(SITE))
    from backend.tests import test_natsum_devices as site
    from backend.dsh_pocket import ORIGIN, SITE_COOKIE
    from backend.natsum_devices import AdminLocalPocket, OwnedDevicePocket
except ModuleNotFoundError as missing:
    raise unittest.SkipTest('Run with the DeekSuck environment: '+missing.name)

import test_native_services as desktop
from omlx import ActiveRequest
from remote import RemoteBinding
from service import _runs_of


class RemoteBridge(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await site.DeviceTests.asyncSetUp(self)
        self.fixture=desktop.NativeServicesTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.server=self.fixture.server
        self.work=self.fixture.work
        models=self.fixture.bridge.models()
        self.fixture.bridge.models=lambda:[dict(model,name='Fixture model') for model in models]
        self.selection={'providerId':'oMLX','modelId':'fixture-model'}
        self.sid='private-member-session'
        ident=2
        registration=await self.client.post('/api/harness/devices/register',headers=self.headers(ident),
            json={'installId':'isolated-device','name':'Local integration','localPort':self.server.server_port})
        self.assertEqual(registration.status_code,200)
        registered=registration.json()
        self.device_id=registered['deviceId']
        with self.gateway.store.db() as db:
            db.execute('UPDATE natsum_devices SET remote_port=? WHERE id=?',(self.server.server_port,self.device_id))
        self.api=registered['pocketUrl']+'natsum-files/v1/natsum/'
        self.phone,_=self.gateway.store.create_session({'user':self.users[ident],'access_token':'synthetic-2'})
        self.row={'user':self.users[ident],'site_cookie':self.tokens[ident],'csrf':self.csrf[ident],'origin':ORIGIN}
        desktop_token=secrets.token_urlsafe(32)
        self.account=SimpleNamespace(_get=lambda token:self.row.copy() if token==desktop_token else None,
                                     origin=lambda:ORIGIN)
        self.server.deeksuck=self.account
        binding=self.server.remote=RemoteBinding(self.server)
        binding.owner=self.row['user'].copy()
        binding.token=desktop_token
        binding.account=self.account
        binding.registration=(self.account,self.row.copy(),registered)
        binding.info.update(enabled=True,online=True)
        self.addCleanup(binding.stop)

    async def asyncTearDown(self):
        self.assertFalse(self.fixture.model.calls)
        self.assertFalse(self.fixture.model.auxiliary_calls)

    def headers(self,ident=2):
        headers=site.DeviceTests.headers(self,ident)
        if ident==2 and hasattr(self,'phone'):headers['cookie']=SITE_COOKIE+'='+self.phone
        return {**headers,'x-natsum-intent':'1','x-natsum-workspace':quote(str(self.work),safe='')}

    async def post(self,path,body,*,status=200,ident=2):
        response=await self.client.post(self.api+path,headers=self.headers(ident),json=body)
        self.assertEqual(response.status_code,status,response.content[:410])
        return response.json().get('value') if status==200 else response.json()

    async def rpc(self,method,params,*,service='agent',kernel='pi',status=200,ident=2,attachment='owned-phone'):
        return await self.post('gloom',dict(service=service,method=method,args=[params],
            executor=kernel,attachmentId=attachment),status=status,ident=ident)

    async def command(self,kind,*,sid=None,kernel='pi',command_id=None,consent=None,snapshot=None,**payload):
        path=str(self.work)
        target=sid or self.sid
        envelope=dict(workspace={'workspacePath':path,'workspaceKey':path},clientId='mobile',
            commandId=command_id or uuid4().hex,issuedAt=int(time.time()*1000),sessionId=target,
            type=kind,payload=payload)
        if snapshot is not None:
            envelope.update(baseRevision=snapshot['revision'],baseLogEpoch=snapshot['logEpoch'])
        params=dict(sessionId=target,workspacePath=path,localRow=True,envelope=envelope)
        if consent is not None:params['workflowConsent']=consent
        return await self.rpc('sendConversationCommandV4',params,kernel=kernel)

    async def wait_for(self,read,timeout=15):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            value=read()
            if value:return value
            await asyncio.sleep(.035)
        self.fail('The isolated native event did not arrive')

    async def test_handshake_permissions_account_boundary_and_plan_goal(self):
        for kernel in ('pi','loop','codex','claude','opencode','dsh','zcode'):
            hello=await self.rpc('helloConversationV4',{},kernel=kernel)
            self.assertEqual(hello['clientMode'],'web-remote-replayable',kernel)
            self.assertEqual(hello['deliveryProfile'],'replayable',kernel)
            self.assertFalse(hello['capabilities']['nativeDialogs'])
            self.assertFalse(hello['capabilities']['localTerminal'])
            await self.rpc('initializeConversationV4',dict(kind='clientHello',protocolVersion=hello['protocolVersion'],
                clientId='mobile',clientKind='mobileRemote',appVersion='fixture'),kernel=kernel)
        await self.rpc('helloConversationV4',{},ident=3,status=404)
        await self.rpc('getStatus',{},service='cuaPermission',status=403)
        await self.post('remote',{'op':'disable'},status=403)
        await self.post('auth/logout',{},status=403)
        for service in ('hooks','agent'):
            grant=await self.rpc('grantWorkspaceHookTrust',{'workspacePath':str(self.work)},service=service)
            self.assertFalse(grant['accepted'])
        spoof={**self.headers(),'x-natsum-local-capability':self.server.internal_capability,
               'x-natsum-client-mode':'desktop-continuous'}
        denied=await self.client.post(self.api+'nativeClient',headers=spoof,json={})
        self.assertEqual(denied.status_code,403)
        await self.post('modes',dict(op='plan',active=True,sessionId=self.sid))
        result=await self.post('modes',dict(op='get',sessionId=self.sid))
        self.assertTrue(result['plan']['active'])
        await self.post('modes',dict(op='plan',active=False,sessionId=self.sid))
        goal=await self.post('modes',dict(op='create',objective='Read fixture',sessionId=self.sid))
        for op,phase in [('pause','paused'),('resume','active'),('clear',None)]:
            ref={key:goal['goal'][key] for key in ('id','revision')}
            goal=await self.post('modes',dict(op=op,ref=ref,sessionId=self.sid))
            self.assertEqual((goal['goal'] or {}).get('phase'),phase)
        self.row['user']=self.users[3]
        await self.post('modes',dict(op='get',sessionId=self.sid),status=403)

    async def test_online_check_allows_a_slow_workspace_response(self):
        row=self.relay.row(self.device_id)
        async def delayed(reader,writer):
            try:
                await reader.readuntil(b'\r\n\r\n')
                await reader.readexactly(2)
                await asyncio.sleep(1.7)
                body=b'{"value":{"root":"test-workspace"}}'
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Length: '+str(len(body)).encode()+b'\r\nConnection: close\r\n\r\n'+body)
                await writer.drain()
            finally:
                writer.close()
        async with await asyncio.start_server(delayed,'127.0.0.1',0) as listener:
            self.assertTrue(await self.relay.probe({**dict(row),'remote_port':listener.sockets[0].getsockname()[1]}))

    async def test_device_static_code_compressed_before_tunnel_and_delivered_once(self):
        assets=self.work/'assets'
        assets.mkdir()
        script=b'export const proof="'+b'transport '*24000+b'";'
        path='/assets/runtime-testabcde.js'
        (self.work/path[1:]).write_bytes(script)
        self.server.frontend=desktop.Workspace(str(self.work))
        self.addCleanup(self.server.frontend.close)
        headers={'Accept-Encoding':'gzip','X-Natsum-Client-Mode':'web-remote-replayable'}
        async with httpx.AsyncClient(base_url=self.server.origin,trust_env=False) as local:
            first=await local.get(path,headers=headers)
            self.assertEqual(first.headers.get('content-encoding'),'gzip')
            self.assertEqual(first.content,script)
            self.assertLess(int(first.headers['content-length']),len(script)//4)
            for opt in ({'Range':'bytes=0-100'}, {'Accept-Encoding':'identity'},
                        {'X-Natsum-Client-Mode':'desktop-continuous'}):
                self.assertNotIn('content-encoding',(await local.get(path,headers={**headers,**opt})).headers)
        url='/natsum/devices/'+self.device_id+path
        reply=await self.client.get(url,headers={**self.headers(),'accept-encoding':'gzip'})
        self.assertEqual(reply.status_code,200)
        self.assertEqual(reply.headers.get('content-encoding'),'gzip')
        self.assertEqual(reply.content,script)
        self.assertEqual(int(reply.headers['content-length']),int(first.headers['content-length']))
        denied=await self.client.get(url,headers=self.headers(3))
        self.assertEqual(denied.status_code,404)

    async def test_plan_receipt_headers_match_the_native_stream_for_both_mounts(self):
        # No model call. A plain control command is handled by the desktop's
        # native mode dispatcher and must publish the same result to the phone.
        state=await self.post('modes',dict(op='permission',sessionId=self.sid,value='workspace-write'))
        proxy=AdminLocalPocket(self.app,gateway=self.gateway,mount='/natsum',product='Natsum',upstream=self.server.origin)
        async with httpx.AsyncClient(base_url=ORIGIN,transport=httpx.ASGITransport(app=proxy)) as admin:
            for client,api,ident in ((self.client,self.api,2),(admin,'/natsum/natsum-files/v1/natsum/',1)):
                for enabled in (True,False):
                    text='/plan on' if enabled else '/plan off'
                    data=dict(requestId=uuid4().hex,sessionId=self.sid,modeRevision=state['revision'],
                              provider='oMLX',model='fixture-model',executor='codex',
                              messages=[dict(role='user',content=text)],clientTurn=dict(text=text))
                    reply=await client.post(api+'chat',headers=self.headers(ident),json=data)
                    self.assertEqual(reply.status_code,200,reply.content[:200])
                    frame=json.loads(reply.content.splitlines()[0])
                    self.assertEqual(frame['kind'],'mode')
                    self.assertIs(frame['planActive'],enabled)
                    self.assertNotIn('x-natsum-run-owner',reply.headers)
                    self.assertEqual(reply.headers.get('x-natsum-task'),'plan')
                    self.assertEqual(reply.headers.get('x-natsum-permission'),frame['permission'])
                    self.assertEqual(reply.headers.get('x-natsum-plan-active'),str(enabled).lower())
                    self.assertEqual(reply.headers.get('x-natsum-mode-revision'),str(frame['modeRevision']))
                    self.assertNotIn('x-natsum-remote-auth',reply.headers)
                    state=await self.post('modes',dict(op='get',sessionId=self.sid))
                    self.assertEqual(frame['modeRevision'],state['revision'])
                    self.assertEqual(frame['permission'],'read-only' if enabled else 'workspace-write')

    async def test_admin_mount_and_device_are_distinct_login_scopes(self):
        proxy=AdminLocalPocket(self.app,self.gateway,mount='/natsum',product='Natsum',upstream=self.server.origin)
        url='/natsum/natsum-files/v1/natsum/gloom'
        body=dict(service='agent',method='helloConversationV4',args=[{}],executor='pi',attachmentId='admin-phone')
        async with httpx.AsyncClient(base_url=ORIGIN,transport=httpx.ASGITransport(app=proxy)) as client:
            response=await client.post(url,json=body,headers=self.headers(1))
            self.assertEqual(response.status_code,200,response.content[:180])
            self.assertEqual(response.json()['value']['clientMode'],'web-remote-replayable')
            self.assertEqual((await client.post(url,json=body,headers=self.headers(2))).status_code,403)
            self.assertEqual((await client.post(url,json=body)).status_code,401)
        await self.post('gloom',body,ident=1,status=404)
        self.gateway.store.delete_session(self.tokens[2])
        await self.post('gloom',body,status=401)

    async def test_chunked_attachments_queue_large_edit_and_locks(self):
        key={'sessionId':self.sid,'uploadId':'natsum-wire:phone'}
        data=bytes(range(256))*256
        begin=dict(**key,fileName='测试.bin',mime='application/octet-stream',totalBytes=len(data),
                   totalChunks=2,checksum='sha256:'+hashlib.sha256(data).hexdigest())
        self.assertEqual((await self.rpc('attachmentBeginV4',begin))['state'],'staging')
        for index in (0,0,1):
            part=data[index*32768:(index+1)*32768]
            reply=await self.rpc('attachmentChunkV4',dict(**key,chunkIndex=index,dataBase64=base64.b64encode(part).decode()))
            self.assertEqual(reply['nextChunkIndex'],index+1)
        ref=(await self.rpc('attachmentCommitV4',key))['ref']
        read=dict(sessionId=self.sid,ref=ref,offset=32,limit=20)
        self.assertEqual(base64.b64decode((await self.rpc('attachmentReadV4',read))['dataBase64']),data[32:52])
        await self.rpc('attachmentReadV4',dict(read,sessionId='other'),status=404)
        await self.rpc('attachmentReadV4',read,ident=3,status=404)
        async def queue(kind,command_id=None,**payload):
            return await self.post('runs',dict(op='queueCommand',sessionId=self.sid,type=kind,clientId='owned-phone',
                commandId=command_id or uuid4().hex,payload=payload))
        self.assertFalse((await queue('setAutoDrain',autoDrain=False))['autoDrain'])
        await queue('setFollowupMode',mode='guide')
        body=dict(text='x'*40000,requestId='queued-remote-item',provider='DeekSuck',model='fixture-model',
                  executor='pi',textAttachments=[{'stagedRef':ref,'ref':ref}])
        queued=await self.post('runs',dict(op='enqueue',sessionId=self.sid,item=body))
        self.assertEqual(queued['followupMode'],'guide')
        self.assertEqual(self.server.runs.queue[0]['principal'],dict(origin=ORIGIN,userId=2))
        self.assertTrue(self.server.runs.queue[0]['remoteClient'])
        uploaded=self.server.runs.queue[0]['textAttachments'][0]
        self.assertEqual(base64.b64decode(uploaded['dataBase64']),data)
        lock=dict(queueItemId=queued['items'][0]['queueItemId'],editorId='phone-editor')
        state=await queue('lockQueueItemEdit','lock',**lock)
        self.assertEqual(state['items'][0]['editLock']['inputOrigin'],'mobile')
        self.assertEqual((await queue('lockQueueItemEdit','lock',**lock))['status'],'duplicate')
        state=await queue('editQueueItem',newText='y'*41000,**lock)
        self.assertEqual(state['items'][0]['text'],'y'*41000)
        self.assertFalse((await queue('deleteQueueItem',queueItemId=lock['queueItemId']))['items'])
        await self.rpc('attachmentAbortV4',key)
        await self.rpc('attachmentReadV4',read,status=404)

    async def test_v4_goal_cas_pause_and_resume(self):
        await self.rpc('createSession',dict(sessionId=self.sid,workspacePath=str(self.work),
            persistence='deferred',model=self.selection))
        await self.rpc('goalSession',dict(sessionId=self.sid,action='set',objective='Only read local proof'))
        owner=self.server.native_services
        def snapshot():return owner.projection.conversation_snapshot(self.sid,owner.epoch)
        prior=snapshot()
        paused=await self.command('pauseGoal',snapshot=prior)
        self.assertEqual(paused['status'],'accepted',paused)
        self.assertEqual((await self.command('resumeGoal',snapshot=prior))['status'],'stale')
        self.assertEqual((await self.command('resumeGoal',snapshot=snapshot()))['status'],'accepted')
        current=await self.post('modes',dict(op='get',sessionId=self.sid))
        self.assertEqual(current['goal']['phase'],'active')
        await self.rpc('goalSession',dict(sessionId=self.sid,action='clear'))

    async def test_event_batches_preserve_individual_receipts_and_owner(self):
        async def batch(method, rows, attachment='owned-phone', status=200, ident=2):
            return await self.post('gloom', dict(service='events',method=method,args=rows,executor='pi',
                attachmentId=attachment), status=status, ident=ident)
        await self.rpc('helloConversationV4',{})
        keys=[dict(id='event-'+str(i),service='agent') for i in range(3)]
        enabled=[dict(key,event='onDynamicConversationFrame',arg={'sessionId':self.sid}) for key in keys]
        active=self.server.native_services.listeners
        initial=set(active)
        # 校验整批结构后再登记。子项不能伪造所属窗口、方法、内核或客户端模式。
        for rows in [[],enabled*11,[enabled[0],dict(enabled[1],attachmentId='other')],
                     [enabled[0],dict(enabled[1],method='sendConversationCommandV4')],
                     [enabled[0],dict(enabled[1],executor='claude')],
                     [enabled[0],dict(enabled[1],trustedClientMode='desktop-continuous')]]:
            await batch('subscribeBatch',rows,status=400)
        await batch('subscribeBatch',enabled,status=404,ident=3)
        self.assertEqual(set(active),initial)
        partial=await batch('subscribeBatch',[enabled[0],dict(enabled[1],event='onMissingEvent'),enabled[2]])
        self.assertEqual(partial[1]['status'],409)
        self.assertEqual(partial[1]['error']['code'],'native_capability_unavailable')
        self.assertEqual([partial[i]['value']['id'] for i in (0,2)],['event-0','event-2'])
        self.assertEqual(set(active)-initial,{'event-0','event-2'})
        for k in set(active)-initial:
            row=active[k]
            self.assertTrue(row['mobile'])
            self.assertEqual(row['attachment'],'owned-phone')
        # 同一标识重发只确认一次。不同窗口不能领取游标或退订。
        ack=await batch('subscribeBatch',enabled)
        self.assertEqual([a['value']['id'] for a in ack],[a['id'] for a in keys])
        self.assertEqual(len(set(active)-initial),3)
        reads=[dict(key,after=0,limit=100) for key in keys]
        for method, rows in [('pollBatch',reads),('subscribeBatch',enabled),('unsubscribeBatch',keys)]:
            failed=await batch(method,rows,attachment='other-phone')
            self.assertEqual([r['status'] for r in failed],[409]*3)
        self.assertEqual(len(set(active)-initial),3)
        reports=await batch('pollBatch',reads)
        self.assertEqual([r['value']['closed'] for r in reports],[False]*3)
        closed=await batch('unsubscribeBatch',keys)
        self.assertEqual([r['value']['closed'] for r in closed],[True]*3)
        self.assertEqual(set(active),initial)

    async def test_snapshot_subscriptions_follow_their_remote_attachment(self):
        await self.rpc('createSession',dict(sessionId=self.sid,workspacePath=str(self.work),
            persistence='deferred',model=self.selection))
        owner=self.server.native_services
        for attachment in ('owned-phone','second-phone'):
            await self.rpc('subscribe',dict(id=attachment,service='agent',event='onDynamicConversationFrame',
                arg={'sessionId':self.sid}),service='events',attachment=attachment)
        for lane,registry in [('Conversation',owner.conversation_subscriptions),
                              ('SessionsIndex',owner.index_subscriptions),('WorkspaceConfig',owner.config_subscriptions)]:
            ack=await self.rpc('subscribe'+lane+'V4',dict(sessionId=self.sid))
            sub=ack['ack']['subscriptionId']
            self.assertIn(sub,registry)
            await self.rpc('resync'+lane+'V4',dict(subscriptionId=sub),attachment='second-phone',status=409)
            await self.rpc('unsubscribe'+lane+'V4',dict(subscriptionId=sub),attachment='second-phone',status=409)
            self.assertIn(sub,registry)
        await self.wait_for(lambda:owner.listeners['owned-phone']['queue'])
        self.assertFalse(owner.listeners['second-phone']['queue'])
        await self.rpc('poll',dict(id='owned-phone',after=0),service='events',attachment='second-phone',status=409)
        await self.rpc('disposeAll',{})
        self.assertNotIn('owned-phone',owner.listeners)
        self.assertIn('second-phone',owner.listeners)
        for registry in (owner.conversation_subscriptions,owner.index_subscriptions,owner.config_subscriptions):
            # An independent desktop task-index subscription may be active.
            self.assertFalse(any(row.get('attachment')=='owned-phone' for row in registry.values()))

    async def test_dsh_original_gateway_binary_frames_and_replay(self):
        async def remote(method,**params):
            return await self.rpc(method,dict(sessionId=self.sid,selection=self.selection,**params),
                                  service='nativeRemote',kernel='dsh')
        catalog=await remote('describe')
        self.assertTrue(catalog['nativeSessionId'])
        request=json.dumps(dict(type='client-request',rpcId='owned-request',method='llm/listProviders',
                                payload={'args':{}})).encode()
        route='api/llm/listProviders'
        reply=await remote('fetch',route=route,headers=[['content-type','application/json']],body=request.decode())
        result=json.loads(base64.b64decode(reply['body']['__natsumBytes']))
        self.assertTrue(result['result']['ok'])
        async def chunks():
            yield request[:26]
            await asyncio.sleep(.01)
            yield request[26:]
        headers={**self.headers(),'content-type':'application/json','x-natsum-executor':'dsh',
                 'x-natsum-native-session':quote(self.sid),'x-natsum-native-route':quote(route,safe=''),
                 'x-natsum-native-method':'POST'}
        for data in (request,chunks()):
            response=await self.client.post(self.api+'nativeFetch',content=data,headers=headers)
            self.assertEqual(response.status_code,200,response.content[:240])
            self.assertEqual(response.json(),result)
        subscription=dict(id='owned-listener',service='nativeRemote')
        async def events(method,**params):
            return await self.rpc(method,dict(**subscription,**params),service='events',kernel='dsh')
        await events('subscribe',event='onDynamicFrame',arg=dict(sessionId=self.sid,workspacePath=str(self.work)))
        self.assertTrue(self.server.native_services.listeners['owned-listener']['mobile'])
        await remote('stream/open',id='owned-stream',endpoint='remoteAccess/follow',payload={'args':{}})
        await self.wait_for(lambda:any(row['value'].get('kind')=='data'
            for row in self.server.native_services.listeners['owned-listener']['queue']))
        first=await events('poll',after=0)
        self.assertTrue(first['events'])
        replay=await events('poll',after=0)
        self.assertEqual(first['events'],replay['events'][:len(first['events'])])
        self.assertIn({'type':'baseline','owner':True},[row['value'].get('value') for row in replay['events']])
        await self.rpc('disposeWorkspace',dict(workspacePath=str(self.work)),kernel='dsh')
        self.assertNotIn('owned-listener',self.server.native_services.listeners)
        await remote('stream/cancel',id='owned-stream')
        self.assertEqual(len(self.server.native_actors.actors),1)

    async def test_loop_v4_trust_control_cannot_be_upgraded_by_phone(self):
        folder=self.work/'.loop/prompts'
        folder.mkdir(parents=True)
        (folder/'sample.md').write_text('Owned example')
        await self.post('modes',dict(op='permission',value='danger-full-access',sessionId=self.sid))
        common=dict(sessionId=self.sid,workspacePath=str(self.work),selection=self.selection)
        desktop_commands=await asyncio.to_thread(self.fixture.call,'agent','readWorkspacePresentation',common,executor='loop')
        self.assertIn('trust',[c['name'] for c in desktop_commands['slashCommands']])
        mobile=await self.rpc('readWorkspacePresentation',common,kernel='loop')
        self.assertNotIn('trust',[c['name'] for c in mobile['slashCommands']])
        rid='owned-remote-trust'
        ack=await self.command('sendText',command_id=rid,kernel='loop',text='/trust on',modelSelection=self.selection)
        self.assertEqual(ack['status'],'accepted')
        runs=self.server.runs
        try:
            self.assertTrue(runs.rows[rid]['remote'])
            await self.wait_for(lambda:runs.rows[rid]['done'] or runs.pending('approval',self.sid))
            self.assertFalse(runs.pending('approval',self.sid))
            self.assertIn('本机',runs.rows[rid]['turn'].get('error',''))
        finally:
            if not runs.rows[rid]['done']:runs.cancel(rid)
        again=await asyncio.to_thread(self.fixture.call,'agent','readWorkspacePresentation',common,executor='loop')
        self.assertIn('trust',[c['name'] for c in again['slashCommands']])
        self.assertNotIn('sample',[c['name'] for c in again['slashCommands']])

    async def test_gloom_saved_workflow_launch_retune_stop_resume(self):
        from saved_workflows import journal
        from workflow_commands import ready
        ready(self.server)
        self.addCleanup(self.server.workflow.close)
        await self.rpc('createSession',dict(sessionId=self.sid,workspacePath=str(self.work),
            persistence='deferred',model=self.selection))
        (self.work/'sample.txt').write_text('Owned data')
        source='''/* gloom-workflow
description: Read isolated local fixture files.
*/
phase("Observe");
let text = "";
for (let i = 0; i < 96; i++) {
    text = await files.read("sample.txt");
}
await artifact.markdown("proof", text);
return text;'''
        options=dict(name='pocket-fixture',scope='project')
        await self.post('workflow',dict(op='importSaved',id='save-owned',definition=source,**options))
        info=await self.post('workflow',dict(op='inspectSaved',id='check-owned',**options))
        self.assertTrue(info['reads'])
        blocked=await self.command('startSavedWorkflow',**options)
        self.assertEqual(blocked['status'],'rejected')
        consent={'digest':info['digest'],'allowWorkspace':True}
        start=await self.command('startSavedWorkflow',command_id='owned-launch',consent=consent,**options)
        self.assertEqual(start['status'],'accepted',start)
        key=start['result']['runId']
        runs=self.server.runs
        self.assertTrue(runs.workflows[key].remote)
        self.assertEqual(runs.workflows[key].state['principal'],dict(origin=ORIGIN,userId=2))
        changed=await self.command('amendWorkflowRunSettings',workId=key,maxConcurrency=2)
        self.assertEqual(changed['status'],'accepted',changed)
        self.assertEqual((await self.command('cancelBackgroundWork',workId=key))['status'],'accepted')
        await self.wait_for(lambda:key not in runs.workflows)
        self.assertEqual(journal(runs,key,self.sid)['status'],'stopped')
        restored=await self.command('resumeWorkflowRun',workId=key)
        self.assertEqual(restored['status'],'accepted',restored)
        await self.wait_for(lambda:key not in runs.workflows,timeout=45)
        row=journal(runs,key,self.sid)
        self.assertEqual(row['status'],'completed',str(row)[:420])
        self.assertEqual([item['id'] for item in row['artifacts']],['proof'])
        history=await self.rpc('conversationWorkflowRunsV4',dict(sessionId=self.sid))
        self.assertEqual(history['runs'][0]['runId'],key)
        self.assertEqual(history['runs'][0]['nodes'][0]['kind'],'world-read')
        self.assertEqual(history['runs'][0]['artifacts'][0]['id'],'proof')
        unrelated=await self.rpc('conversationWorkflowRunsV4',dict(sessionId='unrelated'))
        self.assertFalse(unrelated['runs'])

    async def test_real_pending_approval_question_resolution_and_event_cursor(self):
        runs=_runs_of(self.server)
        rid='owned-native-interaction'
        active=ActiveRequest()
        active.executor='pi'
        active.remote_client=True
        choices=[]
        api=self.server
        def stream():
            agent=SimpleNamespace(id=rid,active=active,emit=lambda frame:runs._append(runs.rows[rid],frame))
            choices.append(api.approvals.wait(agent,dict(id='file-access',name='read',summary='Read fixture'),'sample.txt'))
            if not active.cancelled.is_set():
                choices.append(api.questions.wait(agent,dict(questions=[dict(id='exit',question='Exit plan?',
                    intent=dict(kind='plan-review',approve='approve',callId='review'),
                    options=[dict(id='approve',label='Approve'),dict(id='stay',label='Continue planning')])])))
            yield {'kind':'done'}
        runs.start(rid,self.sid,active,{'model':'fixture-model','messages':[{'content':'Owned approval'}]},
                   stream(),'oMLX','chat')
        try:
            await self.wait_for(lambda:runs.pending('approval',self.sid))
            snapshot=await self.post('runs',dict(op='snapshot',sessionId=self.sid))
            token=snapshot['pendingApprovals'][0]['id']
            wrong=await self.post('approval',dict(requestId=rid,id=token,allow=True),ident=3,status=404)
            self.assertEqual(wrong['error']['code'],'device_not_found')
            answer=await self.command('resolveInteraction',interactionId=token,answer={'optionId':'deny'})
            self.assertEqual(answer['status'],'accepted')
            await self.wait_for(lambda:runs.pending('question',self.sid))
            snapshot=await self.post('runs',dict(op='snapshot',sessionId=self.sid))
            question=snapshot['pendingQuestions'][0]
            self.assertEqual(question['questions'][0]['intent']['kind'],'plan-review')
            token=question['id']
            await self.command('snoozeInteractionAutoResolution',interactionId=token)
            self.assertTrue(self.server.questions.pending[token]['snoozed'])
            answer=await self.command('resolveInteraction',interactionId=token,answer={'optionId':'stay'})
            self.assertEqual(answer['status'],'accepted')
            await self.wait_for(lambda:runs.rows[rid]['done'])
            self.assertEqual(choices,[dict(allow=False,feedback=None),dict(answers={'exit':'stay'},cancelled=False)])
        finally:
            active.cancel()
        async def events(after):
            response=await self.client.post(self.api+'runs',headers=self.headers(),json=dict(op='events',requestId=rid,after=after))
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.headers['x-natsum-run-owner'],'server')
            self.assertEqual(response.headers['x-accel-buffering'],'no')
            self.assertTrue(response.headers['content-type'].startswith('application/x-ndjson'))
            return [json.loads(line) for line in response.content.splitlines()]
        all_events=await events(0)
        self.assertEqual([r['kind'] for r in all_events],['approval','approval_end','question','question_end','run_end','done'])
        self.assertEqual(await events(all_events[1]['sequence']),all_events[2:])

    async def test_phone_logout_while_streaming_discloses_no_later_frames(self):
        # Delay between two byte fragments, including a blank line. The exact
        # bytes must survive the heartbeat and revocation must close the reader.
        closed=asyncio.Event()
        started=asyncio.Event()
        first=b'{"kind":"first"}\n\n'
        second=b'{"kind":"second"}\n'
        class Records(httpx.AsyncByteStream):
            async def __aiter__(iterator):
                yield first
                started.set()
                await asyncio.sleep(.08)
                yield second
            async def aclose(iterator):closed.set()
        proxy=OwnedDevicePocket(self.app,self.gateway,self.relay,self.relay.row(self.device_id))
        proxy.transport=httpx.MockTransport(lambda _:httpx.Response(200,stream=Records(),
            headers={'content-type':'application/x-ndjson; charset=utf-8'}))
        async with httpx.AsyncClient(base_url=ORIGIN,transport=httpx.ASGITransport(app=proxy)) as client:
            with patch('backend.dsh_pocket.EVENT_HEARTBEAT',.015):
                reply=await client.post(self.api+'runs',headers=self.headers(),json={'op':'events'})
                self.assertEqual(reply.content,first+second)
                self.assertTrue(closed.is_set())
                closed.clear()
                started.clear()
                async def revoke():
                    await asyncio.wait_for(started.wait(),timeout=2)
                    self.gateway.store.delete_session(self.phone)
                reply,_=await asyncio.gather(client.post(self.api+'runs',headers=self.headers(),json={'op':'events'}),revoke())
                self.assertEqual(reply.content,first)
                self.assertTrue(closed.is_set())
