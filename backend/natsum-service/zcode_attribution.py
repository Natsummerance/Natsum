"""Bind official ZCode HTTP attribution to the existing Natsum Runs owner.

The native app-server remains the scheduler and conversation writer. Admission
happens synchronously at its private model relay, using the original typed
turn.started fact. Memory/title/compaction calls never invent another turn.
"""
import copy
import threading
import time
from uuid import uuid4
from native_admission import admit
from native_adoption_mode import prepare_adoption
from native_actors import authority
from omlx import ModelError


def session_key(value):
    value = value.removeprefix('sess_')
    return value.removeprefix('subagent_agent_') or value


def query_key(value):
    return value.removeprefix('query_') or value


class ZCodeAttribution:
    def __init__(self, services):
        self.services = services
        self.lock = threading.RLock()
        self.bindings = {}

    def context(self, actor, headers, explicit=None):
        source = headers.get('x-zcode-query-source')
        native_id, query = headers.get('x-session-id'), headers.get('x-query-id')
        if not source or not native_id or not query:
            return actor.lookup(explicit)
        key = (id(actor), native_id, query)
        if source == 'workflow_child' and native_id.startswith('dwf-'):
            return self._workflow_owner(actor, native_id)
        check_live = source in ('main_turn', 'workflow_child')
        with self.lock:
            if key in self.bindings:
                # ZCode reuses the original queryId across /goal rounds.
                # Only live model requests for the same turn share its grant.
                with actor.lock:
                    prior = actor.requests.get(self.bindings[key])
                    if not check_live or prior and not prior.get('settled'):
                        return actor.lookup(self.bindings[key])
            if source == 'subagent':
                # 子智能体子会话在运行期内不进入 ready 态，session/read 与
                # session/events 都被生命周期门挡住；spawn/execution 生命周期
                # 事件已携带 childSessionId 与完整任务文本，优先用缓存事实归属。
                fact = self._subagent_fact(actor, native_id)
                if fact is not None:
                    native_sid = fact.get('childSessionId') or ('sess_subagent_agent_' + native_id)
                    return self._adopt_subagent(actor, fact, native_sid, query, key)
            native_sid = self._session(actor, native_id, source)
            service = self.services
            with service.lock:
                gui_sids = [sid for sid, row in service.sessions.items()
                            if row.get('nativeSessionId') == native_sid]
            if len(gui_sids) > 1:
                raise ModelError(409, 'native_identity_ambiguous', '原生会话对应多个宿主身份，未猜测运行归属')
            gui_sid = gui_sids[0] if gui_sids else native_sid
            with actor.lock:
                matches = [(rid, row) for rid, row in actor.requests.items()
                           if query_key(rid) == query and getattr(row['active'], 'session_id', None) == gui_sid
                           and not (check_live and row.get('settled'))]
            if len(matches) > 1:
                raise ModelError(409, 'native_identity_ambiguous', '原生查询对应多个宿主请求，未猜测运行归属')
            if matches:
                identifier, row = matches[0]
                self.bindings[key] = identifier
                return actor.lookup(identifier)
            # These native system operations keep their original model and
            # billing authority. Their purpose is not a user execution trigger.
            if source not in ('main_turn', 'subagent', 'workflow_child'):
                return actor.lookup(explicit)
            event, snapshot = self._started(actor, native_sid, query)
            if event['type']=='turn.steerDrained':
                # ZCode gives an inline guide a fresh queryId but keeps the
                # running turn. Bind only the original target, never the most
                # recent request or a same-name session under another actor.
                identifier=actor.request('natsum/host/turn-binding',{
                    'sessionId':native_sid,'turnId':event['payload']['targetTurnId']})
                with actor.lock:
                    request=actor.requests.get(identifier)
                    if (not request or request.get('settled')
                            or getattr(request['active'],'session_id',None)!=gui_sid):
                        raise ModelError(409,'native_guide_stale','引导所属的原生任务已变化')
                    self.bindings[key]=identifier
                    return actor.lookup(identifier)
            return self._adopt(actor, native_sid, gui_sid, query, key, event, snapshot)

    def _workflow_owner(self, actor, native_id):
        """A dynamic workflow runs behind the child session's readiness gate.

        Its native job and launch event identify the *original* input even
        after the parent answers or a later prompt takes over the actor.
        A child model call is part of that job, not another user turn.
        """
        workspace = self.services.server.workspace.root
        with actor.lock:
            parents = list(dict.fromkeys((actor.native_session_id, *actor.native_snapshots)))
        for parent in parents:
            if not parent:
                continue
            params = {'sessionId': parent, 'workspace': {'workspacePath': workspace, 'workspaceKey': workspace}}
            try:
                runs = actor.request('v4/conversation/workflowRuns', {**params, 'limit': 64})['runs']
            except ModelError:
                # A resumed actor may also carry snapshots of closed forks.
                continue
            matches = [r for r in runs if r.get('status') == 'running' and r.get('toolCallId')
                       and native_id.startswith('dwf-' + r['runId'] + '-')]
            if len(matches) != 1:
                continue
            job = matches[0]
            events = actor.request('v4/conversation/workflowRunEvents',
                                   {**params, 'runId': job['runId'], 'limit': 16})['events']
            launches = [e['payload'] for e in events if e['type'] == 'run-launched'
                        and e['payload'].get('parentSessionId') == parent
                        and e['payload'].get('toolCallId') == job.get('toolCallId')]
            if len(launches) != 1 or not isinstance(launches[0].get('inputId'), str) or not launches[0]['inputId']:
                continue
            query = query_key(launches[0]['inputId'])
            with self.services.lock:
                aliases = {sid for sid, row in self.services.sessions.items()
                           if row.get('nativeSessionId') == parent} or {parent}
            if len(aliases) != 1:
                continue
            with self.lock:
                bound = self.bindings.get((id(actor), session_key(parent), query))
            with actor.lock:
                owners = [rid for rid, row in actor.requests.items()
                          if (rid == bound or query_key(rid) == query)
                          and getattr(row['active'], 'session_id', None) in aliases]
                if len(owners) == 1:
                    return actor.lookup(owners[0])
        raise ModelError(409, 'native_workflow_owner_unavailable', '工作流缺少对应的原生启动记录')

    def _session(self, actor, native_id, source=None):
        with actor.lock:
            candidates = set(actor.native_snapshots)
            if actor.native_session_id:
                candidates.add(actor.native_session_id)
        known = [sid for sid in candidates if session_key(sid) == native_id]
        if not known and source == 'subagent':
            # 子智能体的子会话 ID 由 agentId 确定性派生（sess_subagent_agent_<agentId>），
            # 而运行时的 session/list 只列顶层会话、native_snapshot 事件也不覆盖子会话；
            # 直接探测构造 ID，命中即视为唯一身份。
            for candidate in ('sess_subagent_agent_' + native_id, 'subagent_agent_' + native_id):
                try:
                    actor.request('session/read', {'sessionId': candidate})
                except ModelError:
                    continue
                known = [candidate]
                break
        if not known:
            workspace = self.services.server.workspace.root
            result = actor.request('session/list', {'workspace': {'workspacePath': workspace, 'workspaceKey': workspace}})
            known = [row['sessionId'] for row in result['sessions'] if session_key(row['sessionId']) == native_id]
        if len(known) != 1:
            raise ModelError(409, 'native_identity_unavailable', '没有唯一的官方原生会话身份，未转发模型请求')
        return known[0]

    def _subagent_fact(self, actor, native_id):
        """取 actor 缓存的 zcode 子智能体生命周期事实。

        首个模型请求与生命周期事件几乎同时到达，这里最多等 1.5 秒让事件入
        缓存；仍无则返回 None，由运行时重试退避兜底。"""
        deadline = time.monotonic() + 1.5
        while True:
            with actor.lock:
                facts = getattr(actor, 'subagent_facts', None) or {}
                for candidate in ('agent_' + native_id, native_id):
                    fact = facts.get(candidate)
                    if isinstance(fact, dict):
                        return fact
            if time.monotonic() >= deadline:
                return None
            time.sleep(0.05)

    def _lookup_base(self, actor):
        """actor.lookup 加退路：子智能体的模型请求可能落在刚派生的子 actor 上
        （登记为空），或父轮次已结算出登记；退回该 actor 最近登记的请求行，
        再退回 relay 服务当前活动上下文。"""
        try:
            return actor.lookup()
        except KeyError:
            with actor.lock:
                rows = list(actor.requests.items())
            if rows:
                return rows[-1][1]['active'], rows[-1][1]['payload']
            relay_server = getattr(getattr(actor, 'resources', None), 'server', None)
            base = getattr(relay_server, 'active', None) or getattr(self.services.server, 'active', None)
            base_payload = (getattr(relay_server, 'payload', None)
                            or getattr(self.services.server, 'payload', None) or {})
            if base is None:
                raise ModelError(503, 'native_context_unavailable', '子智能体模型请求缺少可用的原生运行上下文')
            return base, base_payload

    def _adopt_subagent(self, actor, fact, native_sid, query, key):
        """用缓存的子智能体事实完成归属：合成等价的 turn.started 事实与
        会话头，随后走与主轮次相同的 _adopt 流程。"""
        service = self.services
        with service.lock:
            gui_sids = [sid for sid, row in service.sessions.items()
                        if row.get('nativeSessionId') == native_sid]
        if len(gui_sids) > 1:
            raise ModelError(409, 'native_identity_ambiguous', '原生会话对应多个宿主身份，未猜测运行归属')
        gui_sid = gui_sids[0] if gui_sids else native_sid
        with actor.lock:
            matches = [(rid, row) for rid, row in actor.requests.items()
                       if query_key(rid) == query and getattr(row['active'], 'session_id', None) == gui_sid]
        if len(matches) > 1:
            raise ModelError(409, 'native_identity_ambiguous', '原生查询对应多个宿主请求，未猜测运行归属')
        if matches:
            identifier, row = matches[0]
            self.bindings[key] = identifier
            return actor.lookup(identifier)
        base, base_payload = self._lookup_base(actor)
        model = base_payload.get('model')
        workspace = service.server.workspace.root
        event = {
            'type': 'turn.started',
            'sessionId': native_sid,
            'turnId': 'turn_' + query,
            'payload': {
                'input': fact.get('prompt') or fact.get('description') or '',
                'queryId': query,
                'intent': {'sourceCommandId': query,
                           'modelSelection': {'providerId': 'natsum', 'modelId': model}},
            },
        }
        snapshot = {'session': {
            'model': {'providerId': 'natsum', 'modelId': model},
            'workspace': {'workspacePath': workspace, 'workspaceKey': workspace},
            'sessionKind': 'subagent_child',
            'parentSessionId': fact.get('parentSessionId'),
            'createdAt': int(time.time() * 1000),
        }}
        return self._adopt(actor, native_sid, gui_sid, query, key, event, snapshot,
                           child_key=self._execution(fact.get('parentSessionId'),fact),
                           parent_call=fact.get('parentToolCallId'))

    @staticmethod
    def _execution(parent,fact):
        key=(parent,fact.get('childSessionId'),fact.get('agentId'),fact.get('executionId'))
        return key if all(isinstance(v,str) and v for v in key) else None

    def _child_answer(self,actor,sid,remote):
        """Read the last committed child turn, including long tool runs spanning pages."""
        workspace=self.services.server.workspace.root
        params={'sessionId':sid,'workspace':{'workspacePath':workspace,'workspaceKey':workspace},
                'clientMode':'web-remote-replayable' if remote else 'desktop-continuous','limit':200}
        chunks=[]
        revision=None
        while True:
            page=actor.request('v4/conversation/rowsRange',params)
            current=(page['atLogEpoch'],page['atRevision'],page['atSeq'])
            if revision is not None and revision!=current:return ''
            revision=current
            rows=page['rows']
            for item in reversed(rows):
                if item.get('kind')=='turnHeader':
                    return '\n\n'.join(reversed(chunks)) if item.get('state')=='completedSuccess' else ''
                if item.get('kind')=='assistantText' and item.get('state')=='complete' and item.get('text'):
                    chunks.append(item['text'])
            if not rows or not page.get('hasMore'):return ''
            cursor=rows[0]['rowId']
            if 'beforeRowId' in params and cursor>=params['beforeRowId']:return ''
            params['beforeRowId']=cursor

    def child_terminal(self,actor,parent,fact):
        """A gated child cannot subscribe. Only the parent's exact execution can finish it."""
        status=fact.get('status')
        if fact.get('parked') or status not in ('completed','failed','cancelled','stopped','aborted'):return
        key=self._execution(parent,fact)
        if key is None:return
        with actor.lock:
            matches=[(rid,row) for rid,row in actor.requests.items()
                     if row.get('adopted') and not row['settled'] and getattr(row['active'],'zcode_child_key',None)==key]
            if len(matches)!=1:return
            rid,row=matches[0]
            if row.get('pending') or row.get('finishing_child'):return
            row['finishing_child']=True
        # The notification reader must remain free to deliver the rowsRange response.
        def finish():
            text=''
            if status=='completed':
                try:
                    text=self._child_answer(actor,key[1],getattr(row['active'],'remote_client',False))
                except (ModelError, KeyError, TypeError, AttributeError, OSError):
                    pass  # the original terminal is authoritative even if the view is no longer resident
            with actor.lock:
                if actor.requests.get(rid) is not row or row['settled'] or row.get('pending'):return
                if text:actor.publish(rid,{'kind':'text','text':text})
                if status=='failed':actor.publish(rid,{'kind':'error','message':fact.get('errorMessage') or 'ZCode 子任务失败'})
                else:actor.publish(rid,{'kind':'done','cancelled':status!='completed'})
        threading.Thread(target=finish,name='natsum-zcode-child-terminal',daemon=True).start()

    def _started(self, actor, sid, query):
        snapshot = actor.request('session/read', {'sessionId': sid})
        sequence = snapshot.get('runtime', {}).get('eventSeq', 0)
        result = actor.request('session/events', {'sessionId': sid, 'afterSeq': max(0, sequence - 128), 'limit': 128})
        events,drained = [],[]
        ended = {e['turnId'] for e in result.get('events', []) if e.get('turnId')
                 and e.get('type') in ('turn.completed', 'turn.failed')}
        for event in result.get('events', []):
            if event.get('turnId') in ended:
                continue
            payload = event.get('payload', {})
            identifiers = (payload.get('queryId'), payload.get('inputId'), payload.get('intent', {}).get('sourceCommandId'))
            if event.get('type') == 'turn.started' and any(isinstance(value, str) and query_key(value) == query for value in identifiers):
                events.append(event)
            if (event.get('type')=='turn.steerDrained' and payload.get('targetTurnId')
                    and any(isinstance(value,str) and query_key(value)==query for value in payload.get('queryIds',[]))):
                drained.append(event)
        if not events and len(drained)==1:return drained[0],snapshot
        # A native /goal emits a completed control turn and a model turn
        # sharing the same inputId. Only the latter carries the model queryId.
        # Never choose the latest event when two actual model queries collide.
        exact=[event for event in events if isinstance(event['payload'].get('queryId'),str)
               and query_key(event['payload']['queryId'])==query]
        if exact:events=exact
        if len(events) != 1:
            raise ModelError(409, 'native_turn_fact_unavailable', '缺少唯一的原生 turn.started 事实，未捏造输入或启动新推理')
        return events[0], snapshot

    def _adopt(self, actor, native_sid, gui_sid, query, key, event, snapshot, *, child_key=None, parent_call=None):
        service, server = self.services, self.services.server
        base, base_payload = self._lookup_base(actor)
        header, fact = snapshot['session'], event['payload']
        selected_native = fact.get('intent', {}).get('modelSelection') or header.get('model', {})
        if selected_native.get('providerId') != 'natsum' or selected_native.get('modelId') != base_payload.get('model'):
            raise ModelError(409, 'native_model_route_unavailable', '此原生任务选择的模型没有对应冻结路由，未改投主模型')
        runs = getattr(server, 'runs', None)
        if runs is not None:
            deadline = time.monotonic() + 10
            with runs.lock:
                while True:
                    pending = [(rid, row) for rid, row in runs.rows.items() if row['sessionId'] == gui_sid and not row['done']]
                    if not pending:
                        break
                    if any(not actor.requests.get(rid, {}).get('settled') for rid, _ in pending):
                        raise ModelError(409, 'native_session_busy', '前一原生任务尚未结束，未抢占运行归属')
                    if time.monotonic() >= deadline:
                        raise ModelError(503, 'native_settlement_pending', '前一原生任务持久化尚未完成，未重发输入')
                    runs.lock.wait(.05)
        bridge = getattr(base, 'catalog_bridge', None) or server.omlx
        parent = actor.resources.context.get('nativeProfileOwner') or actor.resources.context['sessionId']
        # A fork shares storage with its parent, not the parent's subsequent
        # model choices. Prefer the relay's immutable authenticated selection.
        selection = copy.deepcopy(getattr(base,'zcode_selection',None)
                                  or service.sessions.get(gui_sid,{}).get('selection')
                                  or service.sessions.get(parent,{}).get('selection',{}))
        protocol=vars(service).get('protocol_owner')
        if not selection and protocol is not None:
            with protocol.lock:selection=copy.deepcopy(protocol.pending_creates.get(parent,{}).get('selection',{}))
        if not selection or selection.get('modelId')!=selected_native.get('modelId'):
            raise ModelError(409, 'native_model_route_unavailable', '原生任务缺少已冻结的供应商选择')
        selection['options'] = copy.deepcopy(selected_native.get('options', selection.get('options', {})))
        if selection['options'].get('reasoningLevel') == 'none' and not base_payload.get('reasoning_effort'):
            # The native personal model's explicit no-reasoning enum is not a
            # reasoning tier in an oMLX catalog that exposes no such option.
            selection['options'].pop('reasoningLevel')
        identifier = None
        if protocol is not None:
            with protocol.lock:identifier=protocol.pending_inputs.pop((id(actor),native_sid,query),None)
        identifier = identifier or 'zcode-remote:' + uuid4().hex
        cwd = header.get('cwd') or header['workspace']['workspacePath']
        with admit(server, gui_sid, cwd=cwd):
            child_task = header.get('sessionKind') in ('subagent_child', 'workflow_child', 'nested_workflow_child')
            active, payload = prepare_adoption(service, actor, gui_sid, bridge, 'zcode', selection,
                identifier, cwd, child_task=child_task and bool(header.get('parentSessionId')))
            # The relay adopts on a different thread. Inherit the initiating
            # client's scope from the authenticated actor, not a ContextVar.
            for field in ('service_endpoint', 'service_headers', 'model_bridge', 'model_api_type', 'native_model_config', 'remote_client'):
                if hasattr(base, field):
                    value = getattr(base, field)
                    setattr(active, field, copy.deepcopy(value) if isinstance(value, (dict, list)) else value)
            if authority(bridge, active) != actor.authority:
                bridge.finish(identifier, active)
                raise ModelError(403, 'native_authority_mismatch', '原生任务不能借用另一个账号的模型路由')
            text = fact.get('input')
            if not isinstance(text, str):
                bridge.finish(identifier, active)
                raise ModelError(409, 'native_input_fact_unavailable', '原生任务尚未提供可投影的输入事实')
            payload['messages'] = [{'role': 'user', 'content': text}]
            visible=text
            if fact.get('inputSource')=='background_task' and fact.get('inputVisibility')=='model-only':
                # A batch does not have a single originMeta. Preserve that
                # distinction without showing the model-only XML as a prompt.
                active.background_result={}
                meta=fact.get('originMeta')
                if (isinstance(meta,dict) and meta.get('backgroundSource') in ('subagent','bash','workflow')
                        and all(isinstance(meta.get(k),str) and meta[k].strip() for k in ('workId','title'))):
                    active.background_result={k:copy.deepcopy(meta[k]) for k in (
                        'backgroundSource','workId','title','subagentResult','workflowNotification','workflowBlocked') if k in meta}
            if fact.get('inputSource')=='goal-continuation' and fact.get('inputVisibility')=='model-only':
                service._goal_followup(gui_sid,active)
                # The continuation prompt is private runtime context. Keep
                # the unchanged prompt in the native relay, but persist only
                # the submitted objective in the visible conversation.
                intent=fact.get('intent') or {}
                target=snapshot.get('projection',{}).get('target') or {}
                visible=(intent.get('text') if intent.get('kind')=='sendGoalCommand' else None)
                if not visible and fact.get('targetId')==target.get('targetId'):
                    visible=target.get('objective')
                visible=visible or '/goal resume'
            from runs import Runs
            with server.runs_lock:
                if server.runs is None:
                    server.runs = Runs(server, server.history.filename)
                runs = server.runs
            with service.lock:
                previous = service.sessions.get(gui_sid, {})
                native_parent=header.get('parentSessionId')
                parent_aliases=[sid for sid,descriptor in service.sessions.items() if native_parent and descriptor.get('nativeSessionId')==native_parent]
                public_parent=parent_aliases[0] if len(parent_aliases)==1 else native_parent
                service.sessions[gui_sid] = {**previous, 'executor': 'zcode', 'selection': selection,
                    'nativeSessionId': native_sid, 'nativeProfileOwner': parent, 'workspacePath': server.workspace.root,
                    'cwd': cwd, 'parentSessionId': public_parent or (parent if gui_sid != parent else None),
                    **({'sessionKind':'subagent_child'} if header.get('sessionKind')=='subagent_child' else {}),
                    'createdAt': previous.get('createdAt', header['createdAt']), 'closed': False}
                service._write_descriptor(gui_sid)
            events = actor.adopt(identifier, active, payload, cancel=lambda: actor.request('session/stop', {'sessionId': native_sid}))
            try:
                binding={'nativeSessionId': native_sid, 'requestId': identifier,
                         'queryId': query, 'turnId': event.get('turnId'), 'adopted': True}
                if child_key and parent_call:
                    binding['subagent']={'parentSessionId':child_key[0],'agentId':child_key[2],
                                         'executionId':child_key[3],'parentToolCallId':parent_call}
                receipt=actor.request('natsum/host/adopt',binding)
                if child_key and isinstance(receipt,dict) and receipt.get('subscribeError'):
                    active.zcode_child_key=child_key
                runs.start(identifier, gui_sid, active, payload, events, selection['providerId'], 'chat', {'text': visible})
                self.bindings[key] = identifier
                actor.publish(identifier, {'kind': 'native', 'executor': 'zcode', 'method': 'session/event', 'params': event})
            except Exception:
                events.close()
                bridge.finish(identifier, active)
                with actor.lock:
                    actor.requests.pop(identifier, None)
                raise
        service._changed(gui_sid, 'state')
        return actor.lookup(identifier)
