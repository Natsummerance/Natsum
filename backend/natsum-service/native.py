"""Private inference relays and Natsum-owned native harness processes."""
from __future__ import annotations
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import hashlib
from uuid import uuid4
from urllib.parse import urlsplit
from omlx import ModelError
from tool_wire import Round
from kernel_mcp import KernelTools, NativeMcp, serve_rpc

ROOT = Path(__file__).resolve().parents[2]
from kernel_install import PLATFORM
CODEX_TRIPLE = "aarch64-apple-darwin" if sys.platform == "darwin" else "x86_64-unknown-linux-musl"
LOOP_TRIPLE = "aarch64-apple-darwin" if sys.platform == "darwin" else "x86_64-unknown-linux-gnu"
WORKERS = {
    "pi": ("Pi", "native-runner.mjs", "native-runner.mjs"),
    "zcode": ("ZCode", "runner.mjs", "../../runtime/deps/zcode/zcode.cjs"),
    "dsh": ("DSH", "runner.mjs", "../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js"),
    "opencode": ("OpenCode", "runner.mjs", "../../runtime/deps/opencode/opencode"),
    "loop": ("Loop", "main.py", f"../../runtime/deps/loop/loop-{LOOP_TRIPLE}/loop"),
    "codex": ("Codex CLI", "run.mjs", f"node_modules/@openai/codex-{PLATFORM}/vendor/{CODEX_TRIPLE}/bin/codex"),
    "claude": ("Claude Code · SDK", "run.mjs", f"node_modules/@anthropic-ai/claude-agent-sdk-{PLATFORM}/claude"),
}
ROUTES = {"/v1/responses", "/v1/responses/compact", "/v1/messages", "/v1/messages/count_tokens", "/v1/chat/completions"}


def installed(executor):
    directory = ROOT / "backend" / ("natsum-" + executor)
    _, script, dependency = WORKERS[executor]
    if executor == "pi":
        candidates = [os.environ.get("NATSUM_PI_CLI"), directory / "node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js", directory / "node_modules/@earendil-works/pi-coding-agent/dist/cli.js",
                      ROOT.parents[1] / "toolchains/node-tools/pi/node_modules/@earendil-works/pi-coding-agent/dist/cli.js"]
        return (directory / script).is_file() and any(p and Path(p).is_file() for p in candidates)
    if executor == "dsh" and (directory / "node_modules/@deepseek-ai/dsh/lib/bin.js").is_file():
        return (directory / script).is_file()
    return (directory / script).is_file() and (directory / dependency).is_file()


def apply_session(path, incoming, request, kernel=False):
    # The native harness receives only the last prompt. Insert the history once,
    # without replaying the model's private reasoning or past reference files.
    message = dict(incoming)
    message["model"] = request["model"]
    if request.get("nativeRuntime"):
        # Native sessions own their tools, instructions, history and compaction.
        if request.get("reasoning_effort") is not None:
            if path == "/v1/responses":
                reasoning = message.get("reasoning")
                if not isinstance(reasoning, dict) or "effort" not in reasoning:
                    message["reasoning"] = {**(reasoning if isinstance(reasoning, dict) else {}), "effort": request["reasoning_effort"]}
            elif path == "/v1/chat/completions" and "reasoning_effort" not in message and "reasoning_effort" not in (message.get("chat_template_kwargs") or {}):
                message["reasoning_effort"] = request["reasoning_effort"]
        ceiling = request.get("max_tokens",request.get('nativeDefaultMaxTokens'))
        if type(ceiling) is int and ceiling > 0:
            fields = [key for key in ("max_output_tokens", "max_completion_tokens", "max_tokens") if key in message]
            for key in fields:
                if type(message[key]) is int and message[key] > 0:
                    message[key] = min(message[key], ceiling)
            if not fields and path not in ("/v1/messages/count_tokens", "/v1/responses/compact"):
                message["max_output_tokens" if path == "/v1/responses" else "max_tokens"] = ceiling
        return message
    prior = request["messages"][:-1]
    system = "\n".join(m["content"] for m in prior if m["role"] == "system")
    history = [m for m in prior if m["role"] != "system"]
    effort = request.get("reasoning_effort")
    for name in ("tools", "tool_choice", "functions", "function_call", "parallel_tool_calls",
                 "previous_response_id", "conversation", "background", "service_tier"):
        if not kernel or name not in ("tools", "tool_choice", "parallel_tool_calls"):
            message.pop(name, None)
    if effort is not None:
        message["chat_template_kwargs"] = {"reasoning_effort":effort,"enable_thinking":True}
    else:
        message.pop("chat_template_kwargs",None)
        message.pop("reasoning_effort",None)
        message.pop("reasoning",None)
    if path == "/v1/responses":
        message["store"] = False
        if effort is not None:message["reasoning"] = {"effort": effort}
        if system:
            message["instructions"] = (message.get("instructions") or "") + "\n" + system
        items = message.get("input", [])
        if isinstance(items, str):
            items = [{"role": "user", "content": items}]
        field = "input"
    else:
        items = message.get("messages", [])
        field = "messages"
        if path.startswith("/v1/messages"):
            message.pop("thinking", None)
            if system:
                old = message.get("system", "")
                message["system"] = ([*old, {"type": "text", "text": system}] if isinstance(old, list)
                                     else (old or "") + "\n" + system)
        else:
            if system:
                history = [{"role": "system", "content": system}, *history]
            if effort is not None:message["reasoning_effort"] = effort
    if not isinstance(items, list) or not items:
        raise ValueError("invalid native prompt")
    last = next((i for i in reversed(range(len(items))) if isinstance(items[i], dict)
                 and items[i].get("role") == "user"), None)
    if last is None:
        raise ValueError("missing native user prompt")
    # DSH and some SDKs append user-role environment reminders after the real user text.
    # In all three wire formats, history belongs immediately before the user's input.
    prompt = request["messages"][-1]["content"]
    for index in range(last, -1, -1):
        item = items[index]
        if not isinstance(item, dict) or item.get("role") != "user":
            continue
        content = item.get("content")
        if isinstance(content, list):
            content = "".join(c["text"] for c in content if isinstance(c, dict) and isinstance(c.get("text"), str))
        if content == prompt:
            last = index
            break
    message[field] = [*items[:last], *history, *items[last:]]
    if "max_tokens" in request:
        message.pop("max_completion_tokens", None)
        message["max_output_tokens" if path == "/v1/responses" else "max_tokens"] = request["max_tokens"]
    return message


class InferenceHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def authorize(self):
        supplied = self.headers.get("Authorization", "").removeprefix("Bearer ") or self.headers.get("x-api-key", "")
        return (self.headers.get("Host") == self.server.host and not self.headers.get("Origin")
                and hmac.compare_digest(supplied.encode(), self.server.token.encode()))

    def request_context(self, request_id=None):
        actor = getattr(self.server, "actor", None)
        if actor is not None:
            return actor.lookup(request_id)
        return self.server.active, self.server.payload

    def do_GET(self):
        if self.path == "/native/status" and self.authorize():
            raw = json.dumps({"modelActive": self.server.model_active,"auxiliaryFailed":bool(getattr(self.server,'auxiliary_failed',False))}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if serve_rpc(self, urlsplit(self.path).path):
            return
        if not self.authorize() or self.path != "/v1/models":
            self.send_error(403)
            return
        data = json.dumps({"object": "list", "data": [{"object": "model", "id": self.server.payload["model"]}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path=='/native/auxiliary-phase':
            if not self.authorize():self.send_error(403);return
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=1024:raise ValueError('Invalid auxiliary phase')
                value=json.loads(self.rfile.read(size))
                if set(value)!={'active'} or type(value['active']) is not bool:raise ValueError('Invalid auxiliary phase')
                self.server.auxiliary_phase=value['active']
                if value['active']:self.server.auxiliary_failed=False
                raw=b'{"ok":true}';self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            except (TypeError,ValueError):self.send_error(400)
            return
        if path == "/native/question":
            if not self.authorize():
                self.send_error(403)
                return
            try:
                size = int(self.headers.get("Content-Length", "-1"))
                if not 0 < size <= 512 * 1024:
                    raise ValueError("invalid native question")
                request = json.loads(self.rfile.read(size))
                active, _ = self.request_context(request.get("requestId"))
                agent = getattr(active, "agent", None)
                result = agent.server.questions.wait(agent, request) if agent else {"answers": {}, "cancelled": True}
                raw = json.dumps(result).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except (ValueError, TypeError, KeyError):
                self.send_error(400)
            return
        if path == "/native/approval":
            if not self.authorize():
                self.send_error(403)
                return
            try:
                size = int(self.headers.get("Content-Length", "-1"))
                if not 0 < size <= 512 * 1024:
                    raise ValueError("invalid approval")
                question = json.loads(self.rfile.read(size))
                active, _ = self.request_context(question.get("requestId"))
                agent = getattr(active, "agent", None)
                allow = False
                if agent and not active.cancelled.is_set():
                    event = {"id": str(question.get("id") or uuid4().hex),
                             "name": str(question.get("name") or "native_tool")[:200],
                             "summary": str(question.get("summary") or "原生内核请求确认")[:1000]}
                    allow = agent.server.approvals.wait(agent, event, str(question.get("preview") or "")[:200000])
                raw = json.dumps({"allow": allow}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except (ValueError, TypeError, KeyError):
                self.send_error(400)
            return
        if serve_rpc(self, path):
            return
        if not self.authorize() or path not in ROUTES:
            self.server.issue = "拒绝未授权的本机中继请求"
            self.send_error(403)
            return
        connection = None
        counted = False
        try:
            active, request_payload = self.request_context(self.headers.get("X-Natsum-Request-Id"))
            size = int(self.headers.get("Content-Length", "-1"))
            if size < 1 or size > 16 * 1024 * 1024 or self.headers.get("Transfer-Encoding"):
                raise ValueError("invalid size")
            incoming = json.loads(self.rfile.read(size))
            if not isinstance(incoming, dict):
                raise ValueError("invalid message")
            if getattr(active,'auxiliary_failed',False) or (getattr(self.server,'auxiliary_phase',False) and getattr(self.server,'auxiliary_failed',False)):
                raise ModelError(503,'auxiliary_failed','9B 压缩失败，已保留原会话；没有回落主模型')
            from auxiliary import is_compaction,forward_summary
            auxiliary=is_compaction(path,incoming,self.headers,active,self.server)
            payload = incoming if auxiliary else apply_session(path, incoming, request_payload, kernel=self.server.kernel is not None)
            if path != "/v1/messages/count_tokens":
                with self.server.lock:
                    if active.cancelled.is_set():
                        self.send_error(409)
                        return
                    self.server.started = True
                    self.server.model_active += 1
                    counted = True
                actor = getattr(self.server, "actor", None)
                if actor is not None:
                    actor.background_activity()
            bridge = getattr(active,"model_bridge",self.server.bridge)
            if auxiliary:
                forward_summary(self,path,payload,active)
                return
            if self.server.kernel and not self.server.native_mcp and path != "/v1/messages/count_tokens":
                turn = self.server.kernel.forward(bridge, path, payload, active)
                self.server.usage = turn.usage
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(turn.raw)))
                self.end_headers()
                self.wfile.write(turn.raw)
                return
            connection = bridge.connection(timeout=180,active=active)
            connection.connect()
            active.bind(connection)
            connection.request("POST", bridge.request_path(path,active), body=json.dumps(payload, ensure_ascii=False).encode(), headers=bridge._headers(active))
            response = connection.getresponse()
            if response.status != 200:
                self.server.issue = f"oMLX 的 {path} 返回 HTTP {response.status}"
                self.send_error(502)
                return
            self.send_response(200)
            self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            snapshot = Round(path)
            pending = b""
            while not active.cancelled.is_set():
                data = response.read1(65536)
                if not data:
                    break
                self.wfile.write(data)
                self.wfile.flush()
                if path != "/v1/messages/count_tokens":
                    pending += data
                    lines = pending.split(b"\n")
                    pending = lines.pop()[:4 * 1024 * 1024]
                    for line in lines:
                        if line.startswith(b"data:") and b'"usage"' in line:
                            try:
                                list(snapshot.capture(json.loads(line[5:])))
                                self.server.usage = snapshot.usage
                            except (ValueError, TypeError, KeyError, ModelError):
                                pass
        except ModelError as exc:
            self.server.issue = exc.message
            self.send_error(502)
        except (ValueError, TypeError, KeyError, OSError, http.client.HTTPException):
            self.server.issue = "执行器与本机模型的连接中断"
        finally:
            if counted:
                with self.server.lock:
                    self.server.model_active -= 1
                actor = getattr(self.server, "actor", None)
                if actor is not None:
                    actor.background_activity()
            if connection:
                connection.close()


def sandbox(command):
    if sys.platform != "darwin":
        return command
    # The child has no reason to contact a hosted provider or read other agents' state.
    profile = ['(version 1)', '(allow default)', '(deny network-outbound)',
               '(allow network-outbound (remote tcp "localhost:*"))']
    for folder in (".codex", ".claude", ".config/opencode", ".pi", ".dsh", ".loop", ".ssh", "Library/Keychains"):
        location = json.dumps(str(Path.home() / folder))
        profile.append(f"(deny file-read* file-write* (subpath {location}))")
    return ["/usr/bin/sandbox-exec", "-p", "\n".join(profile), *command]


def runtime_context(server, session_id, permission, *, preset="standard", plan=False):
    """Persistent Natsum-owned profiles; never read standalone CLI histories."""
    workspace = str(server.workspace.root)
    identity = hashlib.sha256(workspace.encode()).hexdigest()[:24]
    safe_id = session_id if session_id and all(c.isalnum() or c in "_-" for c in session_id) else uuid4().hex
    profile = Path(server.data_root or ROOT / "runtime") / "native-sessions" / identity / safe_id
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    return {"sessionId": safe_id, "workspace": workspace, "profile": str(profile),
            "permission": permission, "preset": preset, "planMode": plan}


def start_native(bridge, request_id, active, payload, *, actor=False, profile=None):
    name, script, _ = WORKERS[active.executor]
    folder = ROOT / "backend" / ("natsum-" + active.executor)
    command = [sys.executable if script.endswith(".py") else shutil.which("node") or "node", str(folder / script)]
    server = ThreadingHTTPServer(("127.0.0.1", 0), InferenceHandler)
    server.daemon_threads = True
    server.token = secrets.token_hex(32)
    server.host = f"127.0.0.1:{server.server_port}"
    context = getattr(active, "runtime_context", None)
    server.bridge, server.active, server.payload = bridge, active, {**payload, **({"nativeRuntime": True} if context else {})}
    if context:server.payload['nativeDefaultMaxTokens']=active.model_limits.get('maxOutputTokens')
    server.started, server.issue, server.lock = False, "", threading.Lock()
    server.model_active = 0
    agent = getattr(active, "agent", None)
    # Native kernels retain their complete tool registry and permission scheduler.
    mcp = getattr(getattr(agent, "server", None), "mcp", None)
    server.native_mcp = bool(context)
    server.kernel = NativeMcp(mcp, active) if context and mcp else None if context else KernelTools(agent) if agent is not None else None
    server.kernel_path = "/kernel/" + secrets.token_urlsafe(32)
    server.usage = {}
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    web_process = None
    try:
        if context:
            web_script = ROOT / "backend/natsum-mcp/pi-web/native-server.mjs"
            web_process = subprocess.Popen([shutil.which("node") or "node", str(web_script)], stdin=subprocess.DEVNULL,
                                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                           env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": context["profile"]})
            import selectors
            with selectors.DefaultSelector() as selector:
                selector.register(web_process.stdout, selectors.EVENT_READ)
                if not selector.select(10):
                    raise OSError("Native web MCP startup timed out")
            web_endpoint = json.loads(web_process.stdout.readline())["url"]
            endpoint = urlsplit(web_endpoint)
            if endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or not endpoint.port:
                raise ValueError("Invalid native MCP endpoint")
        scratch = Path(profile) if profile else Path(context["profile"]) / active.executor if context else ROOT / "runtime" / "runs" / request_id
        scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
        from contextlib import nullcontext
        with nullcontext(str(scratch)) as temp:
            work = Path(context["workspace"]) if context else Path(temp) / "work"
            work.mkdir(parents=True, exist_ok=True)
            env = {"HOME": temp, "TMPDIR": temp, "PATH": os.pathsep.join([str(Path(shutil.which("node") or "/usr/bin/node").parent),
                    str(ROOT / "runtime/deps/file-tools" / PLATFORM), str(ROOT / "runtime/deps/file-tools"),
                    str(ROOT / "backend/natsum-codex/node_modules" / ("@openai/codex-" + PLATFORM) / "vendor" / CODEX_TRIPLE / "codex-path"),
                    "/usr/bin", "/bin", "/usr/sbin", "/sbin", os.environ.get("PATH", "")]), "LANG": "en_US.UTF-8", "TERM": "dumb", "NO_COLOR": "1",
                   "XDG_CONFIG_HOME": temp + "/config", "XDG_DATA_HOME": temp + "/data", "XDG_CACHE_HOME": temp + "/cache",
                   "XDG_STATE_HOME": temp + "/state", "NO_PROXY": "127.0.0.1,localhost",
                   "NATSUM_OPENAI_BASE_URL": "http://" + server.host + "/v1", "NATSUM_OPENAI_API_KEY": server.token}
            for key in ("NATSUM_PI_CLI", "NATSUM_DSH_CLI", "NATSUM_CODEX_BINARY", "NATSUM_OPENCODE_BINARY", "NATSUM_ZCODE_CLI", "NATSUM_NATIVE_DEBUG"):
                if os.environ.get(key):
                    env[key] = os.environ[key]
            env["NATSUM_NATIVE_PROFILE"] = temp
            if actor:
                env["NATSUM_NATIVE_ACTOR"] = "1"
            from auxiliary import auxiliary_config
            auxiliary=auxiliary_config()
            env.update(NATSUM_AUX_MODEL=auxiliary['model_id'],NATSUM_AUX_MAX_TOKENS=str(auxiliary['max_output_tokens']),
                       NATSUM_AUX_CONTEXT_TOKENS=str(auxiliary['pipeline_context_tokens']),NATSUM_AUX_TITLE_MODEL=auxiliary['model_id']+'-title')
            if web_process:
                env["NATSUM_WEB_MCP_URL"] = web_endpoint
            if server.kernel:
                env["NATSUM_KERNEL_MCP_URL"] = "http://" + server.host + server.kernel_path
            if sys.platform == "darwin":
                env["NATSUM_PARENT_SANDBOX"] = "1"
            proc = subprocess.Popen(command if context else sandbox(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    cwd=work, env=env, start_new_session=True)
            return NativeResources(proc, server, web_process, temp, context)
    except BaseException:
        if web_process:
            web_process.terminate()
            try: web_process.wait(timeout=3)
            except subprocess.TimeoutExpired: web_process.kill(); web_process.wait()
            web_process.stdout.close()
        server.shutdown()
        server.server_close()
        raise


class NativeResources:
    def __init__(self, process, server, web_process, profile, context):
        self.process, self.server, self.web_process = process, server, web_process
        self.profile, self.context = profile, context
        self.close_lock = threading.Lock()
        self.closed = False

    def message(self, request_id, active, payload):
        return {**payload, "requestId": request_id, "limits": active.model_limits,
                "nativeHooks": getattr(active, "native_hooks", {}),
                "runtime": {**self.context, "profile": self.profile} if self.context else None}

    def close(self):
        with self.close_lock:
            if self.closed:
                return
            self.closed = True
        proc = self.process
        # Every owned CLI is launched in its own group. Its detached native jobs
        # live until this explicit owner teardown, never a turn's finally block.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try: os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            proc.wait()
        if proc.stdin:
            try: proc.stdin.close()
            except OSError: pass
        if proc.stdout:
            proc.stdout.close()
        if self.web_process:
            self.web_process.terminate()
            try: self.web_process.wait(timeout=3)
            except subprocess.TimeoutExpired: self.web_process.kill(); self.web_process.wait()
            self.web_process.stdout.close()
        self.server.shutdown()
        self.server.server_close()


_ACTORS_LOCK = threading.Lock()


def native_stream(bridge, request_id, active, payload):
    owner = getattr(active, "native_owner", None)
    if owner is not None and getattr(active, "runtime_context", None):
        from native_actors import NativeActors
        with _ACTORS_LOCK:
            if getattr(owner, "native_actors", None) is None:
                owner.native_actors = NativeActors(owner, start_native)
            pool = owner.native_actors
        yield from pool.stream(bridge, request_id, active, payload)
        return
    # Standalone protocol tests and legacy callers have no service owner. Keep
    # their explicit short lifetime, with exactly the same launch environment.
    resources = None
    stopped = threading.Event()
    name = WORKERS[active.executor][0]
    try:
        resources = start_native(bridge, request_id, active, payload)
        proc, server = resources.process, resources.server
        def watch():
            if not stopped.wait(300) and not resources.context:
                resources.close()
        def cancel_watch():
            while not stopped.wait(0.1):
                if active.cancelled.is_set():
                    resources.close()
                    return
        threading.Thread(target=watch, daemon=True).start()
        threading.Thread(target=cancel_watch, daemon=True).start()
        proc.stdin.write(json.dumps(resources.message(request_id, active, payload), ensure_ascii=False).encode() + b"\n")
        proc.stdin.close()
        for raw in proc.stdout:
            event = json.loads(raw)
            if isinstance(event, dict) and event.get("kind") == "actor_ready":
                continue
            if not isinstance(event, dict) or event.get("kind") not in ("usage", "text", "reasoning", "done", "error", "tool", "native", "native_session", "background"):
                raise ValueError("unexpected worker event")
            if event["kind"] == "usage" and server.usage:
                event["usage"] = {**event.get("usage", {}), **server.usage}
            if event["kind"] == "error":
                yield {**event, "message": server.issue or str(event.get("message") or name + " 未能完成请求")[:240]}
                return
            if event["kind"] == "done":
                if not server.started and not resources.context:
                    raise ValueError("missing backend call")
                yield event
                return
            yield event
        raise ValueError("worker closed")
    except (ValueError, KeyError, OSError):
        yield {"kind": "error", "message": (resources.server.issue if resources else "") or name + " 进程未正常完成，未自动重发"}
    finally:
        stopped.set()
        if resources:
            resources.close()
        bridge.finish(request_id, active)
