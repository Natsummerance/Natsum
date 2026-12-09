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
            native_sid = self._session(actor, native_id)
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

    def _session(self, actor, native_id):
        with actor.lock:
            candidates = set(actor.native_snapshots)
            if actor.native_session_id:
                candidates.add(actor.native_session_id)
        known = [sid for sid in candidates if session_key(sid) == native_id]
        if not known:
            workspace = self.services.server.workspace.root
            result = actor.request('session/list', {'workspace': {'workspacePath': workspace, 'workspaceKey': workspace}})
            known = [row['sessionId'] for row in result['sessions'] if session_key(row['sessionId']) == native_id]
        if len(known) != 1:
            raise ModelError(409, 'native_identity_unavailable', '没有唯一的官方原生会话身份，未转发模型请求')
        return known[0]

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
        if len(events) != 1:
            raise ModelError(409, 'native_turn_fact_unavailable', '缺少唯一的原生 turn.started 事实，未捏造输入或启动新推理')
        return events[0], snapshot

    def _adopt(self, actor, native_sid, gui_sid, query, key, event, snapshot):
        service, server = self.services, self.services.server
        base, base_payload = actor.lookup()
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
