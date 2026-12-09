"""A private, one-turn inference endpoint for independently installed harnesses."""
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
from urllib.parse import urlsplit
from omlx import ModelError
from tool_wire import Round
from kernel_mcp import KernelTools, serve_rpc

ROOT = Path(__file__).resolve().parents[2]
from kernel_install import PLATFORM
CODEX_TRIPLE = "aarch64-apple-darwin" if sys.platform == "darwin" else "x86_64-unknown-linux-musl"
LOOP_TRIPLE = "aarch64-apple-darwin" if sys.platform == "darwin" else "x86_64-unknown-linux-gnu"
WORKERS = {
    "zcode": ("ZCode", "runner.mjs", "machine.mjs"),
    "dsh": ("DSH", "runner.mjs", "../../runtime/deps/dsh/node_modules/@deepseek-ai/dsh/lib/bin.js"),
    "opencode": ("OpenCode", "runner.mjs", "../../runtime/deps/opencode/opencode"),
    "loop": ("Loop", "main.py", f"../../runtime/deps/loop/loop-{LOOP_TRIPLE}/loop"),
    "codex": ("Codex CLI", "run.mjs", f"node_modules/@openai/codex-{PLATFORM}/vendor/{CODEX_TRIPLE}/bin/codex"),
    "claude": ("Claude Code · SDK", "run.mjs", f"node_modules/@anthropic-ai/claude-agent-sdk-{PLATFORM}/claude"),
}
ROUTES = {"/v1/responses", "/v1/messages", "/v1/messages/count_tokens", "/v1/chat/completions"}


def installed(executor):
    directory = ROOT / "backend" / ("natsum-" + executor)
    _, script, dependency = WORKERS[executor]
    if executor == "dsh" and (directory / "node_modules/@deepseek-ai/dsh/lib/bin.js").is_file():
        return (directory / script).is_file()
    if executor == "zcode" and not (directory / "adapter.mjs").is_file():
        return False
    return (directory / script).is_file() and (directory / dependency).is_file()


def apply_session(path, incoming, request, kernel=False):
    # The native harness receives only the last prompt. Insert the history once,
    # without replaying the model's private reasoning or past reference files.
    message = dict(incoming)
    message["model"] = request["model"]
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

    def do_GET(self):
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
        if serve_rpc(self, path):
            return
        if not self.authorize() or path not in ROUTES:
            self.server.issue = "拒绝未授权的本机中继请求"
            self.send_error(403)
            return
        active = self.server.active
        connection = None
        try:
            size = int(self.headers.get("Content-Length", "-1"))
            if size < 1 or size > 16 * 1024 * 1024 or self.headers.get("Transfer-Encoding"):
                raise ValueError("invalid size")
            incoming = json.loads(self.rfile.read(size))
            if not isinstance(incoming, dict):
                raise ValueError("invalid message")
            payload = apply_session(path, incoming, self.server.payload, kernel=self.server.kernel is not None)
            if path != "/v1/messages/count_tokens":
                with self.server.lock:
                    if (self.server.started and not self.server.kernel) or active.cancelled.is_set():
                        self.send_error(409)
                        return
                    self.server.started = True
            bridge = getattr(self.server.active,"model_bridge",self.server.bridge)
            if self.server.kernel and path != "/v1/messages/count_tokens":
                turn = self.server.kernel.forward(bridge, path, payload, active)
                self.server.usage = turn.usage
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(turn.raw)))
                self.end_headers()
                self.wfile.write(turn.raw)
                return
            connection = bridge.connection(timeout=180,active=self.server.active)
            connection.connect()
            active.bind(connection)
            connection.request("POST", bridge.request_path(path,self.server.active), body=json.dumps(payload, ensure_ascii=False).encode(), headers=bridge._headers(self.server.active))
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


def native_stream(bridge, request_id, active, payload):
    name, script, _ = WORKERS[active.executor]
    folder = ROOT / "backend" / ("natsum-" + active.executor)
    command = [sys.executable if script.endswith(".py") else shutil.which("node") or "node", str(folder / script)]
    server = ThreadingHTTPServer(("127.0.0.1", 0), InferenceHandler)
    server.token = secrets.token_hex(32)
    server.host = f"127.0.0.1:{server.server_port}"
    server.bridge, server.active, server.payload = bridge, active, payload
    server.started, server.issue, server.lock = False, "", threading.Lock()
    agent = getattr(active, "agent", None)
    server.kernel = KernelTools(agent) if agent is not None else None
    server.kernel_path = "/kernel/" + secrets.token_urlsafe(32)
    server.usage = {}
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    scratch = ROOT / "runtime" / "runs"
    scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        with tempfile.TemporaryDirectory(prefix=active.executor + "-", dir=scratch) as temp:
            work = Path(temp) / "work"
            work.mkdir()
            env = {"HOME": temp, "TMPDIR": temp, "PATH": os.pathsep.join([str(Path(shutil.which("node") or "/usr/bin/node").parent),
                    "/usr/bin", "/bin", "/usr/sbin", "/sbin"]), "LANG": "en_US.UTF-8", "TERM": "dumb", "NO_COLOR": "1",
                   "XDG_CONFIG_HOME": temp + "/config", "XDG_DATA_HOME": temp + "/data", "XDG_CACHE_HOME": temp + "/cache",
                   "XDG_STATE_HOME": temp + "/state", "NO_PROXY": "127.0.0.1,localhost",
                   "NATSUM_OPENAI_BASE_URL": "http://" + server.host + "/v1", "NATSUM_OPENAI_API_KEY": server.token}
            if server.kernel:
                env["NATSUM_KERNEL_MCP_URL"] = "http://" + server.host + server.kernel_path
            if sys.platform == "darwin":
                env["NATSUM_PARENT_SANDBOX"] = "1"
            proc = subprocess.Popen(sandbox(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    cwd=work, env=env, start_new_session=True)
            stopped = threading.Event()

            def terminate():
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass

            def watch():
                while not stopped.wait(0.1):
                    if active.cancelled.is_set():
                        terminate()
                        return
            threading.Thread(target=watch, daemon=True).start()
            timer = threading.Timer(1800 if getattr(active, "agent", None) else 300, terminate)
            timer.daemon = True
            timer.start()
            try:
                proc.stdin.write(json.dumps({**payload, **({"planMode":bool(active.agent.prefs.get("planMode")),"nativeHooks":getattr(active,"native_hooks",{})} if executor=="claude" and getattr(active,"agent",None) else {}), "limits": active.model_limits, "messages": payload["messages"][-1:]}, ensure_ascii=False).encode() + b"\n")
                proc.stdin.close()
                for raw in proc.stdout:
                    event = json.loads(raw)
                    if not isinstance(event, dict) or event.get("kind") not in ("usage", "text", "reasoning", "done", "error"):
                        raise ValueError("unexpected worker event")
                    if event["kind"] == "usage" and server.usage:
                        event["usage"] = {**event.get("usage", {}), **server.usage}
                    if event["kind"] == "error":
                        yield {"kind": "error", "message": server.issue or str(event.get("message") or name + " 未能完成请求")[:240]}
                        return
                    if event["kind"] == "done":
                        if not server.started:
                            raise ValueError("missing backend call")
                        yield event
                        return
                    yield event
                raise ValueError("worker closed")
            finally:
                stopped.set()
                timer.cancel()
                try:
                    proc.wait(timeout=0.4)
                except subprocess.TimeoutExpired:
                    terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait()
                proc.stdout.close()
    except (ValueError, OSError):
        yield {"kind": "error", "message": server.issue or name + " 进程未正常完成，未自动重发"}
    finally:
        server.shutdown()
        server.server_close()
        bridge.finish(request_id, active)
