"""Service-owned native sessions. A completed turn does not own the process lifetime."""
from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import queue
import subprocess
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

from native_admission import registering
from omlx import ModelError
from native_plugin_live import PluginUiFeeds


def identity(bridge, active, payload, *, freeze_route=False):
    """Freeze model routing and authority, including an opaque account digest.

    Credentials participate only in this digest. They are never written to a
    profile, sent to a native kernel, or returned in an event.
    """
    context = active.runtime_context
    model_bridge = getattr(active, "model_bridge", bridge)
    config = {
        "bridge": type(model_bridge).__module__ + "." + type(model_bridge).__name__,
        "endpoint": getattr(active, "service_endpoint", None),
        "headers": getattr(active, "service_headers", None),
        "model": payload.get("model"), "provider": payload.get("provider"),
        "effort": payload.get("reasoning_effort"), "maxTokens": payload.get("max_tokens"),
        "limits": getattr(active, "model_limits", {}),
        "modelApiType": getattr(active, "model_api_type", None),
        "modelConfig": getattr(active, "native_model_config", None),
        "modelOptionValues": getattr(active, "model_option_values", None),
        "instructions": [message.get("content") for message in payload.get("messages", []) if message.get("role") == "system"],
        "hooks": getattr(active, "native_hooks", {}),
        # Owner identity and native storage remain stable across worktrees.
        # The spawned process and its OS write grants belong to the actual cwd.
        "workspace": str(Path(context["workspace"]).resolve()),
        "permission": context.get("permission"), "preset": context.get("preset"),
        "planMode": context.get("planMode"), "teamEnabled":context.get("teamEnabled"),
        # 工作流角色可见的原生工具集和授权与普通会话不同，只复用账本。
        "workflow": bool(context.get("parentWorkflowSession")),
        **({"branch":context["branch"]} if context.get("branch") else {}),
        # 授权交互策略随常驻进程初始化。更改时重建进程，原生账本归属不变。
        "approvalPrompts": bool(context.get("approvalPrompts")),
        "manualApproval": bool(context.get("manualApproval")),
    }
    # All kernels share native ledgers, never a local MCP registry with Pocket.
    config["remoteClient"] = bool(getattr(active, "remote_client", False))
    config["knowledgeDisabled"] = bool(getattr(active, "knowledge_disabled", False))
    config["computerControl"] = bool(getattr(active, "computer_control", False))
    config["browserResearch"] = bool(getattr(active, "browser_research", False))
    config["onionResearch"] = bool(getattr(active, "onion_enabled", False))
    from provider_wire import uses_personal
    if active.executor in ("claude", "codex") and context.get("dataRoot") and not uses_personal(active):
        # cc-switch 改变的是下次发送的目的地。保留原生账本，切换时重建进程；
        # 加入签名的只有目标摘要，不能把密钥放进可见的 runtime 和事件里。
        from cc_switch import route_snapshot
        route = route_snapshot(context["dataRoot"], active.executor)
        config["ccSwitch"] = route[1]
        if freeze_route:
            active.cc_switch_route = route
    signature = hashlib.sha256(json.dumps(config, sort_keys=True, separators=(",", ":"),
                                          ensure_ascii=False).encode()).hexdigest()
    return (str(Path(context.get("ownerWorkspace", context["workspace"])).resolve()), context["sessionId"], active.executor, signature)


def authority(bridge, active):
    """Stable native storage per authority; mutable options never change a ledger."""
    model_bridge = getattr(active, "model_bridge", bridge)
    value = {"bridge": type(model_bridge).__module__ + "." + type(model_bridge).__name__,
             "endpoint": getattr(active, "service_endpoint", None),
             "headers": getattr(active, "service_headers", None)}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class NativeActors:
    def __init__(self, owner, factory):
        self.owner, self.factory = owner, factory
        self.lock = threading.RLock()
        self.actors = {}
        self.closed = False

    def _preset(self, active, *, freeze=False):
        if active.executor != "dsh":
            return
        context = active.runtime_context
        modes = getattr(self.owner, "modes", None)
        if modes is not None:
            method = modes.lock_preset if freeze else modes.check_preset
            method(context.get("parentWorkflowSession") or context["sessionId"], context.get("preset", "standard"))

    def stream(self, bridge, request_id, active, payload):
        try:
            if active.cancelled.is_set():
                yield {"kind": "done", "cancelled": True}
                return
            key = identity(bridge, active, payload, freeze_route=True)
            # A menu can still be opening this session when the user submits.
            # Only wait for its initialize handshake, never another chat turn.
            with registering(self.owner, key[1]), self.lock:
                if self.closed:
                    raise ModelError(503, "native_closed", "原生会话服务正在退出")
                self._preset(active)
                actor = self.actors.get(key)
                if actor is None or actor.dead.is_set():
                    if actor is not None:
                        actor.close()
                    owner_digest = authority(bridge, active)
                    profile = Path(active.runtime_context["profile"]) / active.executor / "native-state" / owner_digest
                    service=vars(self.owner).get('native_services')
                    if active.executor=='zcode' and service is not None:
                        from native_drafts import bind_unbound
                        bind_unbound(service,key[1],profile)
                    for prior_key, prior in list(self.actors.items()):
                        same_store = (prior_key[:3] == key[:3] or active.executor in ('dsh','zcode')
                                      and Path(prior.resources.profile) == profile)
                        if not same_store or getattr(prior, "authority", None) != owner_digest or prior.dead.is_set():
                            continue
                        if active.executor in ('dsh','zcode') and prior_key[3] == key[3]:
                            # A native fork remains in its actual original store
                            # and process. Only the selected native session changes.
                            actor = prior
                            break
                        with prior.lock:
                            busy = (not prior.ready.is_set() or bool((prior.actor_background or {}).get("active"))
                                    or getattr(prior.resources.server, "model_active", 0) > 0
                                    or any(not row["settled"] or row.get("pending") for row in prior.requests.values()))
                        if busy:
                            raise ModelError(409, "native_configuration_busy", "原生会话仍有运行任务；完成或明确停止后才能切换配置")
                        prior.close()
                        for alias, producer in list(self.actors.items()):
                            if producer is prior:self.actors.pop(alias, None)
                    if actor is None or actor.dead.is_set():
                        resources = self.factory(bridge, request_id, active, payload, actor=True, profile=profile)
                        actor = NativeActor(self.owner, resources, on_started=lambda: self._preset(active, freeze=True))
                        actor.authority = owner_digest
                        actor.native_key = key
                    self.actors[key] = actor
                observer = vars(self.owner).get("native_services")
                if observer is None and hasattr(self.owner, "native_services_lock"):
                    from native_services import NativeServices
                    with self.owner.native_services_lock:
                        if self.owner.native_services is None:
                            self.owner.native_services = NativeServices(self.owner)
                        observer = self.owner.native_services
                if observer is not None:
                    observer.attach_actor(actor, key)
                # Pin the dispatch result before leaving the pool. A sibling
                # read or a changed preset may replace a settled actor before
                # the stream consumer can look it up again.
                active.natsum_actor = actor
            if observer is not None and active.executor=='zcode':observer.prepare_original_host(actor,bridge,active)
            yield from actor.stream(request_id, active, payload)
        except ModelError as error:
            yield {"kind": "error", "message": error.message}
        except (OSError, ValueError, KeyError):
            # A failed launch is visible. Never resubmit the user's prompt.
            yield {"kind": "error", "message": "原生会话进程未正常启动或已退出，未自动重发"}
        finally:
            bridge.finish(request_id, active)

    def close(self):
        with self.lock:
            self.closed = True
            actors = list(self.actors.values())
            self.actors.clear()
        if len(actors)<2:
            for actor in actors:actor.close()
            return
        # Independent process groups and relays can all begin their graceful
        # shutdown now. Serial two-second waits left a stale workspace lease
        # when a window had used multiple kernels and was reopened promptly.
        with ThreadPoolExecutor(max_workers=min(8,len(actors)),thread_name_prefix='natsum-actor-close') as pool:
            list(pool.map(lambda actor:actor.close(),actors))


class NativeActor:
    KINDS = {"usage", "text", "reasoning", "done", "error", "tool", "native", "native_session",
             "background", "approval", "approval_end", "question", "question_end"}

    def __init__(self, owner, resources, on_started=lambda: None):
        self.owner, self.resources = owner, resources
        self.lock, self.write_lock, self.turn_lock = threading.RLock(), threading.Lock(), threading.Lock()
        self.ready, self.dead, self.closing = threading.Event(), threading.Event(), threading.Event()
        self.finished_close = threading.Event()
        self.ready.set()  # A newly launched wrapper is waiting for its first input.
        self.requests, self.current_id = {}, None
        self.control_requests = {}
        self.plugin_ui = PluginUiFeeds(self.request)
        self.native_session_id = None
        self.native_snapshots = {}
        self.native_rows = {}
        # 子智能体生命周期事实缓存（zcode subagent.lifecycle 事件携带 childSessionId
        # 与完整任务文本）：子会话在运行期内不进入 ready 态，会话读取被生命周期门
        # 挡住，归属改由此缓存完成。键为 agentId，值为事件 payload 加 parentSessionId。
        self.subagent_facts = {}
        self.listeners = set()
        self.announced = False
        self.actor_background = None
        self.on_started = on_started
        resources.server.actor = self
        if resources.server.kernel is not None:
            resources.server.kernel.actor = self
        self.reader = threading.Thread(target=self._read, name="natsum-native-events", daemon=True)
        self.reader.start()

    def lookup(self, request_id=None):
        with self.lock:
            row = self.requests.get(request_id or self.current_id)
            if row is None:
                raise KeyError("unknown native request")
            return row["active"], row["payload"]

    def file_owner(self):
        """An MCP call has no thread id. Never spend a previous turn's grant."""
        with self.lock:
            rows = [row["active"] for row in self.requests.values() if not row["settled"]]
            return rows[0] if len(rows)==1 and not self.closing.is_set() else None

    def _send(self, message):
        raw = json.dumps(message, ensure_ascii=False).encode() + b"\n"
        with self.write_lock:
            self.resources.process.stdin.write(raw)
            self.resources.process.stdin.flush()

    def subscribe(self, callback):
        with self.lock:
            self.listeners.add(callback)
        def dispose():
            with self.lock:
                self.listeners.discard(callback)
        return dispose

    def _notify(self, event):
        with self.lock:
            listeners = tuple(self.listeners)
        for callback in listeners:
            try:
                # Internal observers enqueue facts only; they do not execute tools.
                callback(event)
            except Exception:
                continue

    def request(self, method, params=None):
        """Invoke the retained kernel's official control API, never an inference loop."""
        request_id = uuid4().hex
        row = {"ready": threading.Event()}
        with self.lock:
            if self.dead.is_set() or self.closing.is_set():
                raise ModelError(503, "native_exited", "原生会话进程已退出")
            self.control_requests[request_id] = row
        try:
            self._send({"kind": "native_request", "id": request_id, "method": method, "params": params or {}})
            while not row["ready"].wait(.1):
                if self.dead.is_set() or self.closing.is_set():
                    raise ModelError(503, "native_exited", "原生会话控制连接已结束，未重发操作")
            if row.get("error"):
                error = ModelError(409, "native_control_error", row["error"].get("message", "原生内核拒绝此操作"))
                error.data = row["error"]
                raise error
            return row.get("result")
        finally:
            with self.lock:
                self.control_requests.pop(request_id, None)

    def _background(self, request_id, event):
        runs = getattr(self.owner, "runs", None)
        if runs is not None:
            runs.publish_background(request_id, event)

    def background_activity(self, event=None):
        with self.lock:
            if self.closing.is_set():
                return
            if event is not None:
                self.actor_background = event
            base = self.actor_background or {"kind": "background", "scope": "actor", "active": False}
            for request_id, row in self.requests.items():
                self.publish(request_id, {**base, "active": bool(base.get("active") or
                             getattr(self.resources.server, "model_active", 0) > 0 or row.get("pending"))})

    def adopt(self, request_id, active, payload, *, cancel):
        """Own an original Gateway turn; do not submit any additional prompt.

        The caller admits the native operation before invoking the Gateway and
        supplies its exact per-session cancel operation. Its returned generator
        is consumed by the existing Runs owner, not a browser subscription.
        """
        if active.executor not in ("dsh","zcode") or not callable(cancel):
            raise ModelError(409, "native_adoption_unavailable", "原生任务认领缺少精确的原生取消接口")
        with self.lock:
            if self.dead.is_set() or self.closing.is_set():
                raise ModelError(503, "native_exited", "原生进程已退出")
            if request_id in self.requests:
                raise ModelError(409, "duplicate_request", "原生任务已被认领，不会重复执行")
            relay = {key: payload[key] for key in ("model", "reasoning_effort", "max_tokens") if key in payload}
            relay.update(nativeRuntime=True, nativeDefaultMaxTokens=active.model_limits.get('maxOutputTokens'))
            self.requests[request_id] = {"active":active,"payload":relay,"queue":queue.Queue(),"settled":False,"adopted":True}
            if not any(not row['settled'] for key,row in self.requests.items() if key != request_id):
                self.current_id=request_id
                self.resources.server.active=active
                self.resources.server.payload=relay
            # The native relay still binds every operation to its frozen Active.
            active.agent = SimpleNamespace(id=request_id, active=active, server=self.owner,
                                           emit=lambda frame:self.publish(request_id,frame))
        def events():
            cancelled = False
            try:
                while True:
                    if active.cancelled.is_set() and not cancelled:
                        cancel();cancelled=True
                    try:event=self.requests[request_id]['queue'].get(timeout=.2)
                    except queue.Empty:
                        if self.dead.is_set():
                            yield {'kind':'error','message':'原生进程已退出，未重发任务'}
                            return
                        yield {'kind':'heartbeat'}
                        continue
                    yield event
                    if event.get('kind') in ('done','error'):return
            finally:
                with self.lock:self.requests[request_id]['settled']=True
        return events()

    def publish(self, request_id, event):
        with self.lock:
            row = self.requests.get(request_id)
            if row is None:
                return
            event = {**event, "requestId": request_id}
            kind = event.get("kind")
            if kind == "tool" and getattr(row.get("active"), "executor", None):
                event["executor"] = row["active"].executor
            if kind == "background":
                signature = tuple(event.get(key) for key in ("active", "count", "unknown", "scope"))
                if row.get("background_signature") == signature:
                    return
                row["background_signature"] = signature
            pending = row.setdefault("pending", set())
            if kind in ("approval", "question"):
                pending.add((kind, event.get("id")))
            elif kind in ("approval_end", "question_end"):
                pending.discard((kind.removesuffix("_end"), event.get("id")))
            target = row["queue"] if not row["settled"] else None
            if event.get("kind") in ("done", "error"):
                row["settled"] = True
            # Queue ownership changes under the same lock as the terminal frame.
            # An event goes through either Runs.consume or publish_background.
            if target is not None:
                target.put(event)
            elif event.get("kind") not in ("done", "error"):
                self._background(request_id, event)
            if kind in ("approval_end", "question_end") and self.actor_background is not None:
                self.publish(request_id, {**self.actor_background, "active": bool(self.actor_background.get("active") or pending or getattr(self.resources.server, "model_active", 0) > 0)})
        self._notify(event)

    def _read(self):
        try:
            for raw in self.resources.process.stdout:
                if len(raw) > 16 * 1024 * 1024:
                    raise ValueError("oversized native event")
                event = json.loads(raw)
                if not isinstance(event, dict):
                    raise ValueError("invalid native event")
                if event.get("kind") == "actor_ready":
                    self.ready.set()
                    if not self.announced:
                        self.announced = True
                        self._notify({"kind": "actor_lifecycle", "state": "available", "processId": self.resources.process.pid})
                    continue
                if event.get("kind") == "native_response":
                    with self.lock:
                        row = self.control_requests.get(event.get("id"))
                    if row is not None:
                        row.update(event)
                        row["ready"].set()
                    continue
                if (event.get('kind')=='native' and event.get('method')=='v4/conversation/frame'
                        and self.plugin_ui.accept(event.get('params',{}))):
                    continue
                if event.get('kind')=='native_mcp_ui_permission':
                    service=vars(self.owner).get('native_services')
                    if service is not None:service._mcp_ui_permission(self,event['packet'])
                    continue
                if event.get('kind')=='native_host_request':
                    service=vars(self.owner).get('native_services')
                    owner=vars(service).get('protocol_owner') if service is not None else None
                    if owner is not None:owner.forward_request(self,event.get('packet',{}))
                    continue
                if event.get("kind") == "native_snapshot":
                    # The original ledger remains canonical. Keep its typed
                    # rich read view private, outside normalized turn events.
                    snapshot = event.get("snapshot")
                    if isinstance(snapshot, dict) and isinstance(event.get("sessionId"), str):
                        with self.lock:
                            self.native_snapshots[event["sessionId"]] = snapshot
                            if isinstance(event.get('conversationRows'),dict):self.native_rows[event['sessionId']]=event['conversationRows']
                            source_request=event.get('requestId') or self.current_id
                            source_row=self.requests.get(source_request,{})
                            covers_turn=getattr(source_row.get('active'),'runtime_context',{}).get('operation') in ('turn','adopt')
                        observer=vars(self.owner).get('native_services')
                        if observer is not None:
                            with observer.lock:
                                targets=[sid for sid,descriptor in observer.sessions.items() if descriptor.get('nativeSessionId')==event['sessionId'] and (descriptor.get('nativeImported') or descriptor.get('nativeWorktree'))]
                            for sid in targets:
                                try:observer.cache_native_snapshot(sid,snapshot,conversation_rows=event.get('conversationRows'),rows_error=event.get('conversationRowsError'),covered_request_id=source_request if covers_turn else None)
                                except (OSError,ValueError,ModelError) as error:
                                    # A read-cache failure cannot terminate the
                                    # canonical native process or its jobs.
                                    with observer.lock:observer.snapshot_errors[sid]=str(error)
                    continue
                if event.get("kind") == "native_session":
                    self.native_session_id = event.get("sessionId")
                    if not self.announced:
                        self.announced = True
                        self._notify({"kind":"actor_lifecycle","state":"available","processId":self.resources.process.pid})
                if event.get("kind") not in self.KINDS:
                    raise ValueError("unexpected native event")
                if event.get("kind") == "background" and event.get("scope") == "actor":
                    self.background_activity(event)
                    continue
                if (event.get("kind") == "native" and event.get("executor") == "dsh"
                    and event.get("method") == "session.event"
                    and event.get("params", {}).get("event", {}).get("type") == "turn/start"):
                    self.on_started()
                # zcode 子智能体生命周期事件：携带 childSessionId 与完整任务文本
                # （prompt），供模型归属在子会话 ready 之前完成身份解析。注意执行
                # 事件的 payload 没有 kind 字段，以 childSessionId+prompt 识别。
                if (event.get("kind") == "native" and event.get("executor") == "zcode"
                        and event.get("method") == "session/event"):
                    payload = event.get("params", {}).get("payload", {})
                    if isinstance(payload, dict) and payload.get("childSessionId") and payload.get("prompt"):
                        with self.lock:
                            self.subagent_facts[payload.get("agentId") or payload.get("childSessionId") or ""] = {
                                **payload, "parentSessionId": event.get("params", {}).get("sessionId")}
                            if len(self.subagent_facts) > 64:
                                for stale in list(self.subagent_facts)[:len(self.subagent_facts) - 64]:
                                    self.subagent_facts.pop(stale, None)
                with self.lock:
                    request_id = event.get("requestId") or self.current_id
                self.publish(request_id, event)
        except ModelError as error:
            self.resources.server.issue = error.message
        except (ValueError, OSError):
            pass
        finally:
            self.dead.set()
            self.ready.set()
            if self.announced:
                self._notify({"kind": "actor_lifecycle", "state": "unavailable", "processId": self.resources.process.pid})
            with self.lock:
                pending = [key for key, row in self.requests.items() if not row["settled"]]
            for request_id in pending:
                self.publish(request_id, {"kind": "error", "message": self.resources.server.issue or "原生内核进程已退出，未自动重发"})
            if not self.closing.is_set():
                threading.Thread(target=self.close, name="natsum-native-cleanup", daemon=True).start()

    def stream(self, request_id, active, payload):
        if not self.turn_lock.acquire(blocking=False):
            raise ModelError(409, "native_busy", "这个原生会话仍在处理上一轮请求")
        events = queue.Queue()
        try:
            deadline = time.monotonic() + 30
            while not self.ready.wait(0.1):
                if active.cancelled.is_set():
                    yield {"kind": "done", "cancelled": True}
                    return
                if time.monotonic() > deadline:
                    raise ModelError(409, "native_busy", "原生内核尚未准备好接收下一轮，请稍后重试")
            # The first request of a cold workflow role may already have
            # stopped while the runtime, private relay and Host were opening.
            # Never clear the ready flag or submit that prompt in this case.
            if active.cancelled.is_set():
                yield {"kind": "done", "cancelled": True}
                return
            if self.dead.is_set() or self.closing.is_set():
                raise ModelError(503, "native_exited", "原生会话进程已退出，未自动重发")
            with self.lock:
                # Relay metadata never retains the user conversation. The native
                # SDK owns history; the relay needs only immutable model policy.
                relay_payload = {key: payload[key] for key in ("model", "reasoning_effort", "max_tokens") if key in payload}
                relay_payload["nativeRuntime"] = True
                relay_payload['nativeDefaultMaxTokens']=active.model_limits.get('maxOutputTokens')
                self.requests[request_id] = {"active": active, "payload": relay_payload,
                                             "queue": events, "settled": False}
                self.current_id = request_id
                server = self.resources.server
                server.active, server.payload = active, relay_payload
                server.started, server.issue, server.usage = False, "", {}
                server.auxiliary_phase,server.auxiliary_failed=False,False
                if server.kernel is not None:
                    server.kernel.active = active
                agent = getattr(active, "agent", None)
                if agent is not None:
                    # Native approvals need only this small interface, not the
                    # host scheduler's complete prompt and tool registry.
                    active.agent = SimpleNamespace(id=request_id, active=active, server=agent.server,
                                                   emit=lambda frame: self.publish(request_id, frame))
                self.ready.clear()
                self._send(self.resources.message(request_id, active, payload))
            cancel_sent, cancelled_at = False, None
            while True:
                if active.cancelled.is_set() and not cancel_sent:
                    self._send({"kind": "cancel", "requestId": request_id})
                    cancel_sent, cancelled_at = True, time.monotonic()
                try:
                    event = events.get(timeout=0.1)
                except queue.Empty:
                    if getattr(active,'auxiliary_failed',False) or (getattr(self.resources.server,'auxiliary_phase',False) and getattr(self.resources.server,'auxiliary_failed',False)):
                        self._send({'kind':'cancel','requestId':request_id})
                        yield {'kind':'error','message':'9B 压缩失败，已保留原会话；没有回落主模型'}
                        return
                    if cancelled_at is not None and time.monotonic() - cancelled_at > 10:
                        yield {"kind": "done", "cancelled": True}
                        return
                    continue
                yield event
                if event.get("kind") in ("done", "error"):
                    return
        finally:
            with self.lock:
                row = self.requests.get(request_id)
                if row is not None:
                    row["queue"] = None
                    row["settled"] = True
            self.turn_lock.release()

    def close(self):
        with self.lock:
            already_closing = self.closing.is_set()
            self.closing.set()
        if already_closing:
            self.finished_close.wait(timeout=10)
            return
        with self.lock:
            for row in self.requests.values():
                row["active"].cancel()
        try:
            self._send({"kind": "shutdown"})
            self.resources.process.wait(timeout=2)
        except (OSError, ValueError, TimeoutError):
            pass
        except subprocess.TimeoutExpired:
            pass
        finally:
            try:
                self.resources.close()
                self.reader.join(timeout=2)
            finally:
                self.finished_close.set()
