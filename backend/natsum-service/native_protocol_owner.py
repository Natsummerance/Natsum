"""Private transport for the complete original Agent service's native clients.

Original SDK/RPC performs every operation. This owns only correlated transport,
session registration, frozen provider routing and replay of original messages.
"""
import copy
import hashlib
import json
import threading
import time
from uuid import uuid4
from contextlib import nullcontext
from native_admission import admit
from native import native_stream
from native_actors import identity
from omlx import ModelError


def native_workspace(body,descriptor):
    """Translate an already trusted Host worktree namespace, not content."""
    workspace=body.get('workspace')
    if (descriptor.get('nativeWorktree') is True and descriptor.get('nativeWorkspacePath')
        and isinstance(workspace,dict) and workspace.get('workspacePath')==descriptor.get('workspacePath')
        and not workspace.get('workspaceIdentity') and not workspace.get('remoteSessionId')):
        body['workspace']={**workspace,'workspacePath':descriptor['nativeWorkspacePath'],
                           **({'workspaceKey':descriptor['nativeWorkspacePath']} if 'workspaceKey' in workspace else {})}
    return body


class NativeProtocolOwner:
    def __init__(self, services):
        self.services = services
        self.lock = threading.RLock()
        self.clients = {}
        self.policies = {}
        self.pending_creates = {}
        self.pending_inputs = {}
        self.reverse_requests = {}

    def _native_workspace(self,body,sid):
        return native_workspace(body,self.services.sessions.get(sid,{}))

    # A chat-lane observer is live only while the local worker keeps polling it;
    # a disposed or orphaned client stops refreshing its row within one poll
    # cycle. This threshold separates live rows from dead ones far below the
    # 120s row sweep, so a stale binding can never win over a live one.
    HOST_STALE_SECONDS=15

    def _deliver_host_request(self,client_id,row,actor,packet):
        """Queue one reverse request into the owner's event row; False if the row is full."""
        with self.lock:
            identifier='native-host:'+uuid4().hex
            self.reverse_requests[identifier]={'actor':actor,'id':packet['id'],'clientId':client_id,'created':time.monotonic(),'method':packet['method']}
            value={**copy.deepcopy(packet),'id':identifier,'params':self._view(packet.get('params',{}))}
            if packet['method'] in ('session/requestRuntimePreferences','subagents/readRuntimeConfig'):
                # These original schemas accept an optional workspace.
                # The actual producer, not model text, supplies its Host
                # namespace when an older CLI omits the negotiated field.
                value['params'].setdefault('workspace',{'workspacePath':self.services.server.workspace.root,'workspaceKey':self.services.server.workspace.root})
            size=len(json.dumps(value).encode())
            if row['bytes']+size<=64*1024*1024:
                row['seq']+=1;row['bytes']+=size;row['events'].append({'sequence':row['seq'],'value':value,'size':size})
                return True
            self.reverse_requests.pop(identifier,None)
        return False

    def _host_owner_rows(self,actor):
        """Live chat rows bound to this actor, freshest first. Caller holds the lock."""
        now=time.monotonic()
        rows=[(key,row) for key,row in self.clients.items() if actor in row['actors'] and row['lane']=='chat'
              and now-row['touched']<=self.HOST_STALE_SECONDS]
        rows.sort(key=lambda item:item[1]['touched'],reverse=True)
        return rows

    def _deliver_to_freshest(self,rows,actor,packet):
        """Deliver to the freshest bound row; retire the actor from staler duplicates."""
        client_id,row=rows[0]
        for stale_key,stale in rows[1:]:
            stale['actors'].discard(actor)
        return self._deliver_host_request(client_id,row,actor,packet)

    def forward_request(self,actor,packet):
        with self.lock:
            now=time.monotonic()
            for key,row in list(self.clients.items()):
                if now-row['touched']>120:self.clients.pop(key,None)
            rows=self._host_owner_rows(actor)
            if rows and self._deliver_to_freshest(rows,actor,packet):
                return
        # The binding written at turn start can be stale: the worker's original
        # Host client is lazily created, may be disposed and recreated under a
        # new client id, and its row ages out after 120s. Re-resolve the owner
        # off the reader thread, then deliver or reject exactly once.
        threading.Thread(target=self._forward_with_fallback,args=(actor,packet),daemon=True).start()

    def _forward_with_fallback(self,actor,packet):
        try:active,_=actor.lookup()
        except (KeyError,IndexError,TypeError):active=None
        bridge=getattr(getattr(getattr(actor,'resources',None),'server',None),'bridge',None)
        if bridge is not None and active is not None:
            # Reuse the turn-start wiring: it starts the worker's original Agent
            # service and subscribes a fresh chat client when none is live, then
            # retires dead rows so the actor binds to exactly one owner.
            try:self.services.prepare_original_host(actor,bridge,active,force=True)
            except (ModelError,OSError,ValueError,KeyError,AttributeError):pass
        with self.lock:
            rows=self._host_owner_rows(actor)
            if rows and self._deliver_to_freshest(rows,actor,packet):
                return
        # Never auto-approve an unowned Host request, or broadcast it twice.
        def reject():
            try:actor.request('natsum/host/respond',{'id':packet['id'],'error':{'code':-32000,'message':'No unique original Host owner is connected'}})
            except ModelError:pass
        threading.Thread(target=reject,daemon=True).start()

    def _view(self,value,sid=None):
        """Adapt typed session identity/model refs, never tool inputs or text."""
        if not isinstance(value,dict):return value
        value=copy.deepcopy(value)
        def public_id(identifier):
            matches=[key for key,row in self.services.sessions.items() if row.get('nativeSessionId')==identifier]
            return matches[0] if len(matches)==1 else identifier
        native=value.get('sessionId')
        matches=[key for key,row in self.services.sessions.items() if row.get('nativeSessionId')==native]
        target=sid or (matches[0] if len(matches)==1 else None)
        if target and native:value['sessionId']=target
        for field in ('parentSessionId','directorySessionId','callerSessionId'):
            if isinstance(value.get(field),str):value[field]=public_id(value[field])
        # This is the original Host's directory view of a trusted managed
        # worktree, not a rewrite of the kernel's persisted header/path. The
        # project repository reserved this child with its exact checkout dirs.
        descriptor=self.services.sessions.get(target,{})
        if descriptor.get('nativeWorktree') is True and isinstance(value.get('workspace'),dict):
            value['workspace']={**value['workspace'],'workspacePath':descriptor['workspacePath'],'workspaceKey':descriptor['workspacePath']}
            if 'sessionKind' in value and 'createdAt' in value:value['directorySessionId']=target
        if isinstance(value.get('topic'),str) and value['topic'].startswith('conversation/'):
            suffix=value['topic'][len('conversation/'):]
            match=[key for key,row in self.services.sessions.items() if row.get('nativeSessionId')==suffix]
            if len(match)==1:value['topic']='conversation/'+match[0]
        if isinstance(value.get('session'),dict):
            header=value['session'];native=header.get('sessionId')
            matches=[key for key,row in self.services.sessions.items() if row.get('nativeSessionId')==native]
            target=target or (matches[0] if len(matches)==1 else None)
            if target:
                header.update(sessionId=target)
            for field in ('parentSessionId','directorySessionId'):
                if isinstance(header.get(field),str):header[field]=public_id(header[field])
            descriptor=self.services.sessions.get(target,{})
            if descriptor.get('nativeWorktree') is True:
                header['workspace']={**header['workspace'],'workspacePath':descriptor['workspacePath'],'workspaceKey':descriptor['workspacePath']}
                header['directorySessionId']=target
            selection=self.services.sessions.get(target,{}).get('selection')
            if selection:
                def model(ref):
                    if isinstance(ref,dict) and ref.get('providerId')=='natsum':
                        ref['providerId']=selection['providerId']
                        if ref.get('options',{}).get('reasoningLevel')=='none' and not selection.get('options',{}).get('reasoningLevel'):
                            ref['options'].pop('reasoningLevel')
                model(header.get('model'))
                settings=value.get('settings',{}).get('model',{})
                for field in ('current','lastUsed'):model(settings.get(field))
                for available in settings.get('available',[]):model(available.get('ref'))
                for message in value.get('messages',[]):model(message.get('info',{}).get('model'))
            if target:
                if isinstance(value.get('projection'),dict):
                    value['projection']['sessionId']=target
                    goal=value['projection'].get('target')
                    if isinstance(goal,dict) and goal.get('sessionId')==native:goal['sessionId']=target
                for message in value.get('messages',[]):
                    message.get('info',{})['sessionId']=target
                    for part in message.get('parts',[]):part['sessionId']=target
        for field in ('snapshot','params','event'):
            if isinstance(value.get(field),dict):value[field]=self._view(value[field],target)
        if isinstance(value.get('events'),list):value['events']=[self._view(item,target) for item in value['events']]
        if isinstance(value.get('sessions'),list):value['sessions']=[self._view(item) for item in value['sessions']]
        if isinstance(value.get('sessionIds'),list):value['sessionIds']=[public_id(item) for item in value['sessionIds']]
        for field in ('forks','retainedArtifacts','referrers','results'):
            if isinstance(value.get(field),list):value[field]=[self._view(item) for item in value[field]]
        if isinstance(value.get('preview'),dict):value['preview']=self._view(value['preview'])
        return value

    def observe(self, frame, actor=None):
        if frame.get('kind') != 'native':
            return
        value = {'method': frame['method'], 'params': self._view(frame.get('params', {}))}
        with self.lock:
            for row in self.clients.values():
                if actor is not None and actor not in row['actors']:
                    continue
                size = len(json.dumps(value, ensure_ascii=False).encode())
                if row['bytes'] + size > 64*1024*1024:
                    row['error'] = 'native_protocol_overflow'
                    continue
                row['seq'] += 1
                row['events'].append({'sequence': row['seq'], 'value': value, 'size': size})
                row['bytes'] += size

    def call(self, params, bridge):
        op, client_id = params.get('op'), params.get('clientId')
        if not isinstance(client_id, str) or not 1 <= len(client_id) <= 128:
            raise ModelError(400, 'invalid_native_client', '原生客户端标识无效')
        from native_browser import principal
        caller=principal(bridge)
        with self.lock:
            now = time.monotonic()
            for key, row in list(self.clients.items()):
                if now-row['touched'] > 120:
                    self.clients.pop(key)
            row = self.clients.get(client_id)
            if row is not None and row['principal']!=caller:
                raise ModelError(403,'native_client_owner','原生客户端不属于当前已验证账号')
            if op == 'dispose':
                self.clients.pop(client_id, None)
                for identifier,pending in list(self.reverse_requests.items()):
                    if pending['clientId']!=client_id:continue
                    self.reverse_requests.pop(identifier)
                    def reject(pending=pending):
                        try:pending['actor'].request('natsum/host/respond',{'id':pending['id'],'error':{'code':-32000,'message':'Original Host observer disconnected'}})
                        except ModelError:pass
                    threading.Thread(target=reject,daemon=True).start()
                return {'closed': True}
            if op == 'subscribe':
                if row is None:
                    if len(self.clients) >= 256:
                        raise ModelError(409, 'native_client_capacity', '原生客户端已达容量')
                    row = {'seq': 0, 'ack': 0, 'events': [], 'bytes': 0, 'actors': set(),
                           'touched': now, 'lane': params.get('lane', 'chat'),'principal':caller}
                    self.clients[client_id] = row
                row['touched'] = now
                control = self.services._management_actor()
                return {'clientId': client_id, 'cursor': row['ack'], 'processId': control.process.pid,
                        'identity': self.services.epoch, 'generation': self.services.runtime_generation}
            if row is None:
                raise ModelError(410, 'native_client_expired', '原生客户端订阅已结束；任务仍保留')
            row['touched'] = now
            if row.get('error'):
                raise ModelError(409, row['error'], '原生协议帧积压超过64MiB，未丢弃未确认帧')
            if op == 'poll':
                after = params.get('after', 0)
                if type(after) is not int or not row['ack'] <= after <= row['seq']:
                    raise ModelError(400, 'invalid_native_cursor', '原生协议确认游标无效')
                row['ack'] = after
                row['events'] = [item for item in row['events'] if item['sequence'] > after]
                row['bytes'] = sum(item['size'] for item in row['events'])
                events = [{key: copy.deepcopy(item[key]) for key in ('sequence', 'value')} for item in row['events'][:128]]
                return {'events': events, 'cursor': events[-1]['sequence'] if events else after}
        if op in ('browser','hostCancel'):
            method=params.get('method');body=params.get('params')
            if not isinstance(body,dict):raise ModelError(400,'invalid_browser_request','Browser 请求无效')
            pending=self.reverse_requests.get(params.get('id'))
            if pending is not None:
                expected={'list':'interaction/browserList','execute':'interaction/browserExecute','appControl.openSession':'appControl/openSession'}.get(method)
                if pending['clientId']!=client_id or expected is None or pending['method']!=expected:
                    raise ModelError(403,'browser_request_owner','Browser 请求不属于此原生调用')
                active,_payload=pending['actor'].lookup()
                source_bridge=getattr(active,'catalog_bridge',None) or bridge
                cancelled=active.cancelled
            elif params.get('ambient') is True and (method=='list' or method in ('cuaState.report','cuaPip.lifecycle') or method=='execute' and body.get('command',{}).get('method') in ('list','listUserTabs')):
                source_bridge=bridge;cancelled=None
            else:raise ModelError(409,'native_reverse_request_unknown','Browser 请求缺少真实原生归属')
            sid=body.get('sessionId') or body.get('event',{}).get('sessionId') or body.get('session',{}).get('sessionId')
            if pending is not None and method=='appControl.openSession':
                # AppControl already authorized target navigation from the
                # original branded binding. The execution Host is the caller's
                # frozen actor; the target may be another registered session.
                sid=active.runtime_context['sessionId']
            descriptor=self.services.sessions.get(sid)
            if descriptor is None:raise ModelError(403,'browser_session_owner','Browser 会话没有当前工作区的真实归属')
            allowed={self.services.server.workspace.root,descriptor.get('cwd')}
            workspace=body.get('workspacePath') or body.get('event',{}).get('workspacePath') or body.get('workspace',{}).get('workspacePath')
            if method=='appControl.openSession':workspace=self.services.server.workspace.root
            if workspace not in allowed or body.get('workspaceIdentity') or body.get('remoteSessionId'):
                raise ModelError(403,'browser_workspace_owner','Browser 请求不属于当前本机工作区')
            from native_browser import browser_owner
            key=(client_id,params.get('id') or params.get('correlationId') or body.get('requestId'),method)
            if op=='hostCancel':return {'cancelled':browser_owner(self.services.server).cancel(key)}
            return browser_owner(self.services.server).dispatch(key,method,body,self.services.server.workspace.root,source_bridge,cancelled=cancelled)
        if op == 'respond':
            with self.lock:
                pending=self.reverse_requests.get(params.get('id'))
                if pending is None or pending['clientId']!=client_id:raise ModelError(409,'native_reverse_request_unknown','原生 Host 请求不属于此连接或已结束')
                self.reverse_requests.pop(params['id'])
            response={'id':pending['id'],**({'error':params['error']} if 'error' in params else {'result':params.get('result')})}
            try:
                return pending['actor'].request('natsum/host/respond',response)
            except ModelError as error:
                # A late reply to a retired CLI has no consumer. The original
                # Host transport is shared with other live sessions, so don't
                # terminate it or redirect this response to a replacement.
                if error.code=='native_exited':return False
                raise
        if op != 'request':
            raise ModelError(400, 'invalid_native_client', '原生客户端操作无效')
        return self.request(row, params.get('method'), params.get('params') or {}, bridge)

    def ensure_host(self,actor,bridge,*,enable=True,prepare=None,force=False):
        """Attach legacy /chat to the same original Host protocol client.

        force=True is a rebind: rows whose observer stopped polling are retired
        first, so a disposed client can never shadow the live one, and several
        live rows resolve to the freshest instead of failing as ambiguous.
        """
        from native_browser import principal
        identity=principal(bridge)
        with self.lock:
            if force:
                for key,row in list(self.clients.items()):
                    if row['lane']=='chat' and row['principal']==identity and time.monotonic()-row['touched']>self.HOST_STALE_SECONDS:
                        self.clients.pop(key,None)
            candidates=[row for row in self.clients.values() if row['lane']=='chat' and row['principal']==identity]
            attached=any(actor in row['actors'] for row in candidates)
        if not candidates or prepare is not None:
            account=getattr(bridge,'account_bridge',None)
            if account is None and hasattr(bridge,'account') and hasattr(bridge,'token'):account=bridge
            wire_account=None
            if account is not None:
                from deeksuck_auth import LOCAL_COOKIE
                row=account.account._get(account.token)
                if not row:raise ModelError(401,'account_required','原生 Host 身份已失效')
                wire_account={'cookie':LOCAL_COOKIE+'='+account.token,'origin':row['origin'],'userId':row['user']['id']}
            if prepare is not None:
                self.services._facade('__prepareSession',[prepare],wire_account,'desktop-continuous')
            # Original read-only startup wires all original reverse handlers.
            # It creates no conversation, model job, or replacement process.
            if not candidates:self.services._facade('readWorkspacePresentation',[{'workspacePath':self.services.server.workspace.root}],wire_account,'desktop-continuous')
        if attached:return
        with self.lock:
            candidates=sorted((row for row in self.clients.values() if row['lane']=='chat' and row['principal']==identity),
                              key=lambda row:row['touched'],reverse=True)
            if not candidates:raise ModelError(409,'native_host_ambiguous','没有唯一的原生 Host 协议所有者')
            if force:
                for row in candidates[1:]:row['actors'].discard(actor)
            elif len(candidates)!=1:raise ModelError(409,'native_host_ambiguous','没有唯一的原生 Host 协议所有者')
            candidates[0]['actors'].add(actor)
        if enable:actor.request('natsum/host/enable-reverse',{})

    def _bootstrap(self, params, sid, bridge):
        service = self.services
        request_id, active, payload, selected = service._prepare(params, sid, bridge, 'zcode', operation='control', creating=True)
        try:
            frames = list(native_stream(bridge, request_id, active, payload))
            error = next((item for item in frames if item.get('kind') == 'error'), None)
            if error:
                raise ModelError(409, 'native_bootstrap_failed', error['message'])
            actor = service.server.native_actors.actors[identity(bridge, active, payload)]
            if not actor.ready.wait(10):
                raise ModelError(409, 'native_busy', '原生控制连接尚未就绪')
            return actor, active, selected
        finally:
            bridge.finish(request_id, active)

    @staticmethod
    def _command_owner(client):
        account=client.get('principal')
        return hashlib.sha256(json.dumps(account,separators=(',',':')).encode()).hexdigest() if account else None

    def _query_commands(self, body, client):
        """Read V4 acks from each original CLI ledger, retaining the original key order."""
        service=self.services
        principal=self._command_owner(client)
        commands=body.get('commands')
        if (not isinstance(commands,list) or not 1<=len(commands)<=64
                or any(not isinstance(k,dict) or set(k)!={'sessionId','commandId'}
                    or not isinstance(k['commandId'],str) or not k['commandId']
                    or k['sessionId'] is not None and not isinstance(k['sessionId'],str) for k in commands)
                or 'clock' in body and (body['clock'] is not True or any(k['sessionId'] is not None for k in commands))):
            raise ModelError(400,'invalid_command_query','原生命令查询参数无效')
        output=[{'key':key,'result':'unknown'} for key in commands]
        groups={}
        with service.lock:
            for index,key in enumerate(commands):
                sid=key['sessionId']
                if sid is None:
                    # The createSession idempotency bucket is process-global.
                    # Resolve its owning profile without scanning other ledgers.
                    matches=[k for k,v in service.sessions.items() if v.get('nativeCreateCommandId')==key['commandId']]
                    if len(matches)>1:raise ModelError(409,'native_identity_ambiguous','此原生命令对应多个会话')
                    if not matches:
                        # Only Host-managed creations are stored outside the
                        # ZCode profile. A session command is never global.
                        ack=service._command_result(key)
                        if isinstance(ack,dict) and ack.get('result',{}).get('type')=='createSession':
                            output[index]['result']=ack
                        continue
                    sid=matches[0]
                descriptor=service.sessions.get(sid,{})
                if descriptor.get('nativeDeleted') or descriptor.get('nativeCommandOwner') not in (None,principal):
                    continue
                receipt=descriptor.get('commandReceipts',{}).get(key['commandId'])
                if key['sessionId'] is not None and receipt:
                    output[index]['result']=copy.deepcopy(receipt)
                    continue
                if descriptor.get('executor')!='zcode':
                    continue
                if key['sessionId'] is None and descriptor.get('nativeCreateReceipt'):
                    output[index]['result']=copy.deepcopy(descriptor['nativeCreateReceipt'])
                    continue
                native=descriptor.get('nativeSessionId')
                if not native:continue
                owner=descriptor.get('nativeProfileOwner') or sid
                wire={**key,'sessionId':native if key['sessionId'] is not None else None}
                groups.setdefault(owner,[]).append((index,sid,wire))
        response={'results':output}
        for group in groups.values():
            actor=service._read_zcode_actor({'sessionId':group[0][1]})
            try:
                keys=[key for _,_,key in group]
                batch=actor.request('v4/commands/query',{'commands':keys,**({'clock':True} if body.get('clock') else {})})
                if [entry.get('key') for entry in batch['results']]!=keys:
                    raise ModelError(409,'native_command_query_mismatch','原生命令查询结果与请求不一致')
                for (index,_,_),entry in zip(group,batch['results']):
                    output[index]={**entry,'key':commands[index]}
                if batch.get('clock') and len(groups)==1:response['clock']=batch['clock']
            finally:
                if getattr(actor,'read_only',False):actor.close()
        if body.get('clock') and 'clock' not in response:
            probe=service._management_actor().request('v4/commands/query',body)
            if 'clock' in probe:response['clock']=probe['clock']
        return response

    def request(self, client, method, body, bridge):
        if not isinstance(method, str) or not isinstance(body, dict):
            raise ModelError(400, 'invalid_native_rpc', '原生协议请求无效')
        service, server = self.services, self.services.server
        body = copy.deepcopy(body)
        if method=='v4/commands/query':
            return self._query_commands(body,client)
        sid = body.get('sessionId')
        if not sid and isinstance(body.get('topic'),str) and body['topic'].startswith('conversation/'):
            sid=body['topic'][len('conversation/'):]
        creating = method == 'session/create' or method == 'v4/command' and body.get('type') == 'createSession'
        if method.startswith('workspace/update') or method in ('runtime/capabilities', 'provider/refreshRegistry'):
            result = service._management_actor().request(method, body)
            if method.startswith('workspace/update') or method=='runtime/capabilities':
                with self.lock:
                    self.policies[method] = copy.deepcopy(body)
            return result
        if method.startswith(('plugins/', 'skills/')):
            return service._management_actor().request(method, body)
        if method=='v4/storage/sessionData/deletionPreviewBatch':
            # Different Natsum sessions may use different genuine CLI stores.
            # Keep the official batched scanner for every actual producer.
            groups={};carriers={};output=[None]*len(body['items'])
            for index,item in enumerate(body['items']):
                target=item['sessionId'];owner=service.sessions.get(target,{}).get('nativeProfileOwner') or target
                if owner not in carriers:carriers[owner]=service._read_zcode_actor({'sessionId':target},storage=True)
                actor=carriers[owner]
                encoded=self._native_workspace(copy.deepcopy(item),target)
                encoded['sessionId']=service.sessions.get(target,{}).get('nativeSessionId') or target
                groups.setdefault(actor,[]).append((index,encoded))
            for actor,items in groups.items():
                try:
                    wire={'items':[value for _index,value in items]}
                    result=actor.request(method,wire) if getattr(actor,'read_only',False) else actor.request('natsum/host/rpc',{'method':method,'params':wire})
                    if len(result['results'])!=len(items):raise ModelError(502,'native_result_invalid','原生批量删除预览条数不符')
                    for (index,_item),result in zip(items,result['results']):output[index]=result
                finally:
                    if getattr(actor,'read_only',False):actor.close()
            return self._view({'results':output})
        if method in ('v4/storage/sessionData/deletionPreview','v4/storage/sessionData/deletionExecute'):
            if not isinstance(sid,str) or sid not in service.sessions:raise ModelError(404,'native_session_not_found','原生会话尚未登记')
            descriptor=service.sessions[sid]
            from native_deletion import complete_deletion
            if method.endswith('deletionExecute') and descriptor.get('nativeDeleted') and descriptor.get('nativeDeletionResult'):
                actors=service._actors(sid,'zcode')
                return self._view(complete_deletion(service,actors[-1] if actors else None,sid,descriptor['nativeDeletionResult']))
            actor=service._read_zcode_actor({'sessionId':sid},storage=True)
            wire=self._native_workspace(body,sid);wire['sessionId']=descriptor.get('nativeSessionId') or sid
            try:
                result=actor.request(method,wire) if getattr(actor,'read_only',False) else actor.request('natsum/host/rpc',{'method':method,'params':wire})
                if method.endswith('deletionExecute'):result=complete_deletion(service,actor,sid,result)
                return self._view(result)
            finally:
                if getattr(actor,'read_only',False):actor.close()
        if method == 'session/list':
            result = {}
            with service.lock:
                targets = [key for key, value in service.sessions.items() if value.get('executor') == 'zcode']
                if isinstance(body.get('sessionIds'),list):
                    body['sessionIds']=[service.sessions.get(key,{}).get('nativeSessionId') or key for key in body['sessionIds']]
            for target in targets:
                actor = service._read_zcode_actor({'sessionId': target})
                try:
                    if 'runtime/capabilities' in self.policies:
                        actor.request('runtime/capabilities',self.policies['runtime/capabilities'])
                    listed = actor.request('session/list', self._native_workspace(copy.deepcopy(body),target))
                    for value in listed['sessions']:
                        result[value['sessionId']] = value
                finally:
                    if getattr(actor, 'read_only', False):
                        actor.close()
            return self._view({'sessions': list(result.values())})
        if not sid and method != 'v4/command':
            # Workspace presentation and global workflow discovery are genuine
            # model-free official management methods, never an empty fallback.
            return service._management_actor().request(method, body)
        command = body.get('payload', {}) if method == 'v4/command' else body
        if creating:
            if method=='v4/command' and body.get('commandId'):
                with service.lock:
                    previous=[row for row in service.sessions.values() if row.get('nativeCreateCommandId')==body['commandId']]
                    if previous:
                        if (len(previous)!=1 or previous[0].get('nativeCommandOwner') not in (None,self._command_owner(client))
                                or command.get('sessionId') not in (None,previous[0].get('nativeSessionId'))):
                            raise ModelError(409,'native_command_conflict','创建命令已绑定其他会话')
                        if previous[0].get('nativeDeleted'):
                            raise ModelError(404,'native_session_deleted','原生会话已永久删除，请新建会话')
                        if previous[0].get('nativeCreateReceipt'):
                            return {**copy.deepcopy(previous[0]['nativeCreateReceipt']),'status':'duplicate'}
            sid = command.get('sessionId') or sid or uuid4().hex
            if service.sessions.get(sid,{}).get('nativeDeleted'):raise ModelError(404,'native_session_deleted','原生会话已永久删除，请新建会话')
        if not isinstance(sid, str):
            raise ModelError(400, 'invalid_session', '原生会话请求缺少标识')
        if method=='session/read':
            # The original host may request a final snapshot after the turn
            # has settled. A snapshot must never reopen the sampling process.
            from native_storage import NativeStorage
            with NativeStorage(server).lock:
                descriptor=service.sessions.get(sid,{})
                if descriptor.get('nativeDeleted'):
                    raise ModelError(404,'native_session_deleted','原生会话已永久删除')
                if descriptor.get('nativeCommandOwner') not in (None,self._command_owner(client)):
                    raise ModelError(403,'native_client_owner','原生会话不属于当前已验证账号')
                if descriptor.get('executor')=='zcode' and descriptor.get('nativeSessionId'):
                    wire=self._native_workspace(body,sid)
                    wire['sessionId']=descriptor['nativeSessionId']
                    actor=service._read_zcode_actor({'sessionId':sid,'residency':body.get('residency')},
                                                    share_session=wire['sessionId'])
                    try:
                        if getattr(actor,'read_only',False):
                            actor.request('session/resume',{'sessionId':wire['sessionId']})
                            result=actor.request(method,wire)
                        else:
                            result=actor.request('natsum/host/rpc',{'method':method,'params':wire})
                        return self._view(result,sid)
                    finally:
                        if getattr(actor,'read_only',False):actor.close()

        selection = command.get('modelSelection')
        if selection is None and isinstance(command.get('model'),dict):selection=command['model']
        switch_model=method in ('session/setModel','session/setThoughtLevel') or method=='v4/command' and body.get('type')=='switchModelConfig'
        switch_mode=method=='session/setMode' or method=='v4/command' and body.get('type')=='switchCollaborationMode'
        setting_id=body.get('commandId') if method=='v4/command' and (switch_model or switch_mode) else None
        if setting_id:
            with service.lock:
                target=service.sessions.get(sid,{})
                if target.get('nativeDeleted'):raise ModelError(404,'native_session_deleted','原生会话已永久删除')
                if target.get('nativeCommandOwner') not in (None,self._command_owner(client)):
                    raise ModelError(403,'native_client_owner','原生会话不属于当前已验证账号')
                receipt=target.get('commandReceipts',{}).get(setting_id)
                if receipt:return {**copy.deepcopy(receipt),'status':'duplicate'}
        if switch_model and method=='v4/command':
            selection={'providerId':command.get('provider'),'modelId':command.get('model'),
                       **({'options':{'reasoningLevel':command['thought']}} if command.get('thought') not in (None,'','none') else {})}
        if method=='session/setThoughtLevel':
            selection=service._selection({},sid)
            selection.setdefault('options',{})['reasoningLevel']=command.get('thoughtLevel')
        if switch_mode:
            preferences=server.preferences.call({},server.history)['values']
            current=server.modes.change({'op':'get','sessionId':sid},preferences)
            from modes import MODE_PERMISSIONS
            if (isinstance(command.get('mode'),str) and MODE_PERMISSIONS.get(command['mode'])=='danger-full-access'
                    and current['permissions']['currentValue']!='danger-full-access'):
                raise ModelError(403,'native_mode_requires_permission','请先为当前会话授予完全访问权限')
            if command.get('mode')=='plan' and preferences.get('plugin.ui-plan') is False:
                raise ModelError(403,'plugin_disabled','计划模式已停用')
        if creating and method == 'v4/command':
            config = command.get('config', {})
            selection = command.get('firstInput', {}).get('modelSelection') or config.get('modelSelection') or selection
            if not selection and config.get('provider') and config.get('model'):
                selection = {'providerId': config['provider'], 'modelId': config['model'],
                             'options': {'reasoningLevel': config['thought']} if config.get('thought') else {}}
        if selection and selection.get('providerId') == 'natsum':
            prior = service.sessions.get(sid, {}).get('selection')
            if not prior or prior['modelId'] != selection.get('modelId'):
                raise ModelError(409, 'native_model_route_unavailable', '原生模型没有对应的宿主供应商身份')
            selection = {**prior, 'options': selection.get('options', prior.get('options', {}))}
        options = {'sessionId': sid, **({'selection': selection} if selection else {})}
        if creating:
            options.update({key: command[key] for key in ('mode', 'persistence', 'importedHistory', 'thoughtLevel') if key in command})
            if method=='v4/command':
                first=command.get('firstInput',{})
                requested_mode=first.get('mode') or config.get('mode')
                if requested_mode:options['mode']=requested_mode
                if 'planEnabled' in first or 'planEnabled' in config:
                    options['planEnabled']=first.get('planEnabled',config.get('planEnabled'))
            try:service._selection(options,sid)
            except ModelError as error:
                if error.code!='model_selection_required':raise
                if method!='session/create':raise ModelError(409,'model_selection_required','带执行首条输入的原生命令需要选择模型')
                from native_drafts import create_unbound
                result=create_unbound(service,options,sid,wire=body)
                with service.lock:service.sessions[sid]['nativeAgentFacade']=True;service._write_descriptor(sid)
                return self._view(result,sid)
        with admit(server, sid, cwd=service.sessions.get(sid, {}).get('cwd') or server.workspace.root):
            if creating:
                actor, active, selected = self._bootstrap(options, sid, bridge)
                with actor.lock:
                    client['actors'].add(actor)
                for policy, value in list(self.policies.items()):
                    actor.request('natsum/host/rpc', {'method': policy, 'params': value})
                with self.lock:self.pending_creates[sid]={'selection':copy.deepcopy(selected),'actor':actor}
            else:
                bind_input=(method in ('session/send','session/compact') or
                    method=='session/goal' and body.get('action') in ('set','replace','resume') or
                    method=='v4/command' and body.get('type') in ('sendText','sendGoalCommand','resumeGoal','retryTurn','editUserQuery','sendQueuedNow','compact'))
                actor = service._authorized_actor(options, bridge, 'zcode',register_model=switch_model,bind_input=bind_input)
                selected = service._selection(options, sid)
                with actor.lock:
                    client['actors'].add(actor)
                if 'runtime/capabilities' in self.policies:
                    actor.request('runtime/capabilities',self.policies['runtime/capabilities'])
            actor.request('natsum/host/enable-reverse',{})
            native_sid = service.sessions.get(sid, {}).get('nativeSessionId') or sid
            self._native_workspace(body,sid)
            if isinstance(body.get('topic'),str) and body['topic']=='conversation/'+sid:body['topic']='conversation/'+native_sid
            if method == 'v4/command':
                if creating:
                    command['sessionId'] = sid
                else:
                    body['sessionId'] = native_sid
                config = command.get('config', {})
                if config.get('provider'):
                    config['provider'] = 'natsum'
                for holder in (command, command.get('firstInput', {}), config):
                    if isinstance(holder.get('modelSelection'), dict):
                        holder['modelSelection']['providerId'] = 'natsum'
                        if not getattr(active if creating else actor.lookup()[0],'native_model_config',None):
                            holder['modelSelection'].setdefault('options',{}).setdefault('reasoningLevel',actor.lookup()[1].get('reasoning_effort') or 'none')
                if body.get('type') == 'switchModelConfig':
                    command['provider'] = 'natsum'
            else:
                body['sessionId'] = native_sid
                for field in ('model', 'modelSelection'):
                    if isinstance(body.get(field), dict):
                        body[field]['providerId'] = 'natsum'
                        if not getattr(active if creating else actor.lookup()[0],'native_model_config',None):
                            body[field].setdefault('options',{}).setdefault('reasoningLevel',actor.lookup()[1].get('reasoning_effort') or 'none')
            native_input=body.get('inputId') or (body.get('commandId') if method=='v4/command' else None)
            originating=(method=='session/send' or method=='session/goal' and body.get('action') in ('set','replace','resume')
                or method=='v4/command' and (body.get('type') in ('sendText','sendGoalCommand','resumeGoal','retryTurn','editUserQuery','sendQueuedNow')
                    or creating and bool(command.get('firstInput'))))
            pending_key=None
            if isinstance(native_input,str) and originating:
                from zcode_attribution import query_key
                key=(id(actor),native_sid,query_key(native_input))
                with self.lock:
                    if key not in self.pending_inputs:
                        self.pending_inputs[key]=native_input
                        pending_key=key
            try:
                result = actor.request('natsum/host/rpc', {'method': method, 'params': body})
                if pending_key and isinstance(result,dict) and (result.get('status') in ('duplicate','failed','stale','rejected')
                    or method=='session/goal' and not result.get('startedTurn')):
                    with self.lock:self.pending_inputs.pop(pending_key,None)
            except Exception:
                if pending_key:
                    with self.lock:self.pending_inputs.pop(pending_key,None)
                raise
            finally:
                if creating:
                    with self.lock:self.pending_creates.pop(sid,None)
            accepted = not (isinstance(result, dict) and result.get('status') in ('failed','stale','rejected'))
            if (switch_mode or switch_model) and accepted and (method!='v4/command' or result.get('status') in ('accepted','noop')):
                if switch_mode:
                    plan=command['mode']=='plan'
                    # 只在内核确认后提交当前会话的选择。旧模式回执不覆盖并发权限变更。
                    service._apply_mode(sid,{'mode':command['mode']},preferences,'zcode',
                                        expected_revision=current['revision'])
                with service.lock:
                    descriptor=service.sessions[sid]
                    if switch_model:
                        descriptor['selection']=copy.deepcopy(selected)
                        choice=next((item for item in descriptor.get('models',[])
                                     if all(item.get('ref',{}).get(key)==selected.get(key)
                                            for key in ('providerId','modelId'))),None)
                        if choice:
                            descriptor['thoughtLevels']=copy.deepcopy(choice.get('reasoning',{}).get('levels',[]))
                            descriptor['limits']={key:choice[key] for key in ('contextWindow','maxOutputTokens') if key in choice}
                    elif not plan:descriptor['mode']=command['mode']
                    if setting_id:
                        # The execution-policy change can retire this CLI before
                        # the caller has received its ACK. Keep only that ACK.
                        descriptor.setdefault('commandReceipts',{})[setting_id]=copy.deepcopy(result)
                    service._write_descriptor(sid)
                service._changed(sid,'state')
            if creating and accepted:
                snapshot = result.get('snapshot') if isinstance(result, dict) else None
                if snapshot is None and isinstance(result, dict) and isinstance(result.get('session'), dict):
                    snapshot = result
                native_sid = snapshot['session']['sessionId'] if snapshot else result.get('result', {}).get('sessionId', sid)
                with service.lock:
                    previous = service.sessions.get(sid, {})
                    service.sessions[sid] = {**previous, 'executor': 'zcode', 'selection': selected,
                        'createdAt': snapshot['session']['createdAt'] if snapshot else int(time.time()*1000),
                        'closed': False, 'workspacePath': server.workspace.root, 'cwd': server.workspace.root,
                        'nativeSessionId': native_sid, 'nativeAgentFacade': True,
                        'limits':copy.deepcopy(active.model_limits),'models':service._model_catalog(bridge),
                        'mode':(snapshot or {}).get('settings',{}).get('permission',{}).get('mode') or options.get('mode','guarded')}
                    if options.get('importedHistory'):
                        service.sessions[sid].update(nativeImported=True, importedHistorySource=options['importedHistory']['source'])
                    if method=='v4/command' and isinstance(body.get('commandId'),str):
                        service.sessions[sid]['nativeCreateCommandId']=body['commandId']
                        if active.runtime_context.get('permission')=='read-only':
                            # Native session/create + V4 sendText has no global
                            # command row. Keep its composed ACK, never the input.
                            service.sessions[sid]['nativeCreateReceipt']=copy.deepcopy(result)
                    if self._command_owner(client):
                        service.sessions[sid]['nativeCommandOwner']=self._command_owner(client)
                    service._write_descriptor(sid)
                actor.request('natsum/host/bind-session', {'sessionId': native_sid,
                    'importedHistory': bool(options.get('importedHistory'))})
                service._changed(sid, 'state')
            if method=='v4/command' and accepted and isinstance(result,dict):
                born=result.get('result',{})
                if born.get('type') in ('forkAssistant','createSelectionSideSession') and isinstance(born.get('sessionId'),str):
                    child=born['sessionId']
                    snapshot=actor.request('natsum/host/rpc',{'method':'session/read','params':{'sessionId':child}})
                    with service.lock:
                        parent=service.sessions.get(sid,{})
                        service.sessions[child]={**service.sessions.get(child,{}),'executor':'zcode','selection':copy.deepcopy(selected),
                            'nativeSessionId':child,'nativeProfileOwner':parent.get('nativeProfileOwner') or sid,'parentSessionId':sid,
                            'workspacePath':server.workspace.root,'cwd':snapshot['session'].get('cwd') or snapshot['session']['workspace']['workspacePath'],
                            'createdAt':snapshot['session']['createdAt'],'closed':False,'nativeAgentFacade':True,
                            **({'nativeCommandOwner':parent['nativeCommandOwner']} if parent.get('nativeCommandOwner') else {}),
                            **{key:copy.deepcopy(parent[key]) for key in ('models','limits','thoughtLevels','mode') if key in parent}}
                        service._write_descriptor(child)
                    service._changed(child,'state')
            return self._view(result,sid)
