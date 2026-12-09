"""Service-owned native sessions. A completed turn does not own the process lifetime."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import queue
import subprocess
import threading
import time
from types import SimpleNamespace

from omlx import ModelError


def identity(bridge, active, payload):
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
        "instructions": [message.get("content") for message in payload.get("messages", []) if message.get("role") == "system"],
        "hooks": getattr(active, "native_hooks", {}),
        "permission": context.get("permission"), "preset": context.get("preset"),
        "planMode": context.get("planMode"),
    }
    signature = hashlib.sha256(json.dumps(config, sort_keys=True, separators=(",", ":"),
                                          ensure_ascii=False).encode()).hexdigest()
    return (str(Path(context["workspace"]).resolve()), context["sessionId"], active.executor, signature)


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
            method(context["sessionId"], context.get("preset", "standard"))

    def stream(self, bridge, request_id, active, payload):
        try:
            key = identity(bridge, active, payload)
            with self.lock:
                if self.closed:
                    raise ModelError(503, "native_closed", "原生会话服务正在退出")
                self._preset(active)
                actor = self.actors.get(key)
                if actor is None or actor.dead.is_set():
                    if actor is not None:
                        actor.close()
                    profile = Path(active.runtime_context["profile"]) / active.executor / "actors" / key[-1]
                    resources = self.factory(bridge, request_id, active, payload, actor=True, profile=profile)
                    actor = NativeActor(self.owner, resources, on_started=lambda: self._preset(active, freeze=True))
                    self.actors[key] = actor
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
        for actor in actors:
            actor.close()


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

    def _send(self, message):
        raw = json.dumps(message, ensure_ascii=False).encode() + b"\n"
        with self.write_lock:
            self.resources.process.stdin.write(raw)
            self.resources.process.stdin.flush()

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

    def publish(self, request_id, event):
        with self.lock:
            row = self.requests.get(request_id)
            if row is None:
                return
            event = {**event, "requestId": request_id}
            kind = event.get("kind")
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
                    continue
                if event.get("kind") not in self.KINDS:
                    raise ValueError("unexpected native event")
                if event.get("kind") == "background" and event.get("scope") == "actor":
                    self.background_activity(event)
                    continue
                if (event.get("kind") == "native" and event.get("executor") == "dsh"
                    and event.get("method") == "session.event"
                    and event.get("params", {}).get("event", {}).get("type") == "turn/start"):
                    self.on_started()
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
