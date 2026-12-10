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
        with self.lock:
            if key in self.bindings:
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
                           if query_key(rid) == query and getattr(row['active'], 'session_id', None) == gui_sid]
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
            return self._adopt(actor, native_sid, gui_sid, query, key, event, snapshot)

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
            import sys as _sys
            notes = []
            for candidate in ('sess_subagent_agent_' + native_id, 'subagent_agent_' + native_id):
                try:
                    actor.request('session/read', {'sessionId': candidate})
                except Exception as error:
                    notes.append('%s:%s/%s' % (candidate, getattr(error, 'code', ''), getattr(error, 'message', error)))
                    continue
                known = [candidate]
                break
            try:
                with actor.lock:
                    snapshot_ids = sorted(session_key(key) for key in actor.native_snapshots)
                _sys.stderr.write("ZCODE-ATTRIB subagent-probe native=%s snapshots=%s notes=%s\n" % (
                    native_id, snapshot_ids, notes))
                _sys.stderr.flush()
            except Exception:
                pass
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
            try:
                import sys as _sys
                _sys.stderr.write("ZCODE-ATTRIB base-fallback actor=%s current=%s rows=%s\n" % (
                    id(actor), getattr(actor, 'current_id', None), [rid for rid, _ in rows][-3:]))
                _sys.stderr.flush()
            except Exception:
                pass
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
            'parentSessionId': fact.get('parentSessionId'),
            'createdAt': int(time.time() * 1000),
        }}
        result = self._adopt(actor, native_sid, gui_sid, query, key, event, snapshot)
        try:
            import sys as _sys
            _sys.stderr.write("ZCODE-ATTRIB subagent-adopted child=%s query=%s parent=%s\n" % (
                native_sid, query, fact.get('parentSessionId')))
            _sys.stderr.flush()
        except Exception:
            pass
        return result

    def _started(self, actor, sid, query):
        snapshot = actor.request('session/read', {'sessionId': sid})
        sequence = snapshot.get('runtime', {}).get('eventSeq', 0)
        result = actor.request('session/events', {'sessionId': sid, 'afterSeq': max(0, sequence - 128), 'limit': 128})
        events = []
        for event in result.get('events', []):
            payload = event.get('payload', {})
            identifiers = (payload.get('queryId'), payload.get('inputId'), payload.get('intent', {}).get('sourceCommandId'))
            if event.get('type') == 'turn.started' and any(isinstance(value, str) and query_key(value) == query for value in identifiers):
                events.append(event)
        if not events:
            # 诊断：turn.started 事实缺失时记录会话内实际出现的事实标识，
            # 便于对照运行时侧的 query/input 关联方式。
            try:
                import sys as _sys
                seen = [(event.get('type'), (event.get('payload') or {}).get('queryId'),
                         (event.get('payload') or {}).get('inputId'))
                        for event in result.get('events', [])
                        if event.get('type') in ('turn.started', 'turn.completed', 'message.created')]
                _sys.stderr.write("ZCODE-ATTRIB started-miss session=%s query=%s seq=%s facts=%s\n" % (sid, query, sequence, seen[-6:]))
                _sys.stderr.flush()
            except Exception:
                pass
        if len(events) != 1:
            raise ModelError(409, 'native_turn_fact_unavailable', '缺少唯一的原生 turn.started 事实，未捏造输入或启动新推理')
        return events[0], snapshot

    def _adopt(self, actor, native_sid, gui_sid, query, key, event, snapshot):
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
        selection = copy.deepcopy(service.sessions.get(parent, {}).get('selection', {}))
        protocol=vars(service).get('protocol_owner')
        if not selection and protocol is not None:
            with protocol.lock:selection=copy.deepcopy(protocol.pending_creates.get(parent,{}).get('selection',{}))
        if not selection:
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
            _rid, active, payload, _selection = service._prepare({'selection': selection}, gui_sid, bridge, 'zcode',
                request_id=identifier, operation='adopt', cwd=cwd)
            for field in ('service_endpoint', 'service_headers', 'model_bridge', 'model_api_type', 'native_model_config'):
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
            from runs import Runs
            with server.runs_lock:
                if server.runs is None:
                    server.runs = Runs(server, server.history.filename)
                runs = server.runs
            with service.lock:
                previous = service.sessions.get(gui_sid, {})
                native_parent=header.get('parentSessionId')
                parent_aliases=[sid for sid,descriptor in service.sessions.items() if descriptor.get('nativeSessionId')==native_parent]
                public_parent=parent_aliases[0] if len(parent_aliases)==1 else native_parent
                service.sessions[gui_sid] = {**previous, 'executor': 'zcode', 'selection': selection,
                    'nativeSessionId': native_sid, 'nativeProfileOwner': parent, 'workspacePath': server.workspace.root,
                    'cwd': cwd, 'parentSessionId': public_parent or (parent if gui_sid != parent else None),
                    'createdAt': previous.get('createdAt', header['createdAt']), 'closed': False}
                service._write_descriptor(gui_sid)
            events = actor.adopt(identifier, active, payload, cancel=lambda: actor.request('session/stop', {'sessionId': native_sid}))
            try:
                actor.request('natsum/host/adopt', {'nativeSessionId': native_sid, 'requestId': identifier,
                    'queryId': query, 'turnId': event.get('turnId'), 'adopted': True})
                runs.start(identifier, gui_sid, active, payload, events, selection['providerId'], 'chat', {'text': text})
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
