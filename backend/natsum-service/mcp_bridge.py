"""Local MCP registry: opaque selection by ID + reviewed digest, no browser-supplied program."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import os
import host_fs as fs
from pathlib import Path
import re
import select
import shlex
from host_platform import node_executable
import signal
import stat
import subprocess
import host_process
import tempfile
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from native import sandbox
from omlx import ModelError

ROOT = Path(__file__).resolve().parents[2]
MCP = ROOT / "backend/natsum-mcp"
NODE = node_executable()
DEMO = "natsum-demo"
MAX_FRAME = 2 * 1024 * 1024
MAX_CONFIG = 128 * 1024
MAX_INPUT = 256 * 1024
# Keep a server's Gloom name prefix unique even after its underscore normalization.
SERVER_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}\Z")
ERRORS = {
    "invalid": (400, "MCP 操作或字段无效"),
    "stale": (409, "MCP 配置已更改，刷新并重新确认后再启用"),
    "disabled": (409, "MCP 服务尚未启用或已断开"),
    "missing": (404, "此工具不在已启用的 MCP 目录中"),
    "arguments": (400, "MCP 工具参数不符合声明的输入格式"),
    "unsupported": (409, "此 MCP 服务没有声明 tools 能力"),
    "duplicate": (409, "MCP 工具名归一化后重复"),
    "timeout": (504, "MCP 请求超时，未自动重试"),
    "cancelled": (409, "已取消 MCP 请求，工具的远端执行状态未确认"),
    "busy": (409, "MCP 服务正在处理另一项操作"),
    "size": (413, "MCP 输入、输出或目录超过本地大小上限"),
    "transport": (502, "MCP 连接或调用失败，未自动重试"),
}


def failure(code):
    code = code if code in ERRORS else "transport"
    status, detail = ERRORS[code]
    return ModelError(status, "mcp_" + code, detail)


def unique_object(pairs):
    result = dict(pairs)
    if len(pairs) != len(result):
        raise ValueError("duplicate JSON key")
    return result


def read_config(path):
    # Walk from the filesystem root. No links or special files, including .natsum itself.
    fd = fs.open(path.anchor or "/", os.O_RDONLY | fs.O_DIRECTORY | fs.O_CLOEXEC)
    try:
        for directory in path.parts[1:-1]:
            nxt = fs.open(directory, os.O_RDONLY | fs.O_NOFOLLOW | fs.O_DIRECTORY | fs.O_CLOEXEC, dir_fd=fd)
            fs.close(fd)
            fd = nxt
        raw = fs.open(path.name, os.O_RDONLY | fs.O_NOFOLLOW | fs.O_NONBLOCK | fs.O_CLOEXEC, dir_fd=fd)
        with os.fdopen(raw, "rb") as file:
            if not stat.S_ISREG(fs.fstat(raw).st_mode):
                raise ValueError("not regular")
            data = file.read(MAX_CONFIG + 1)
    finally:
        fs.close(fd)
    if len(data) > MAX_CONFIG:
        raise ValueError("config too large")
    source = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(source, dict) or set(source) != {"mcpServers"}:
        raise ValueError("invalid MCP document")
    servers = source["mcpServers"]
    if not isinstance(servers, dict) or len(servers) > 32:
        raise ValueError("invalid server list")
    return servers


def definition(name, entry):
    if not SERVER_ID.fullmatch(name) or "__" in name or not isinstance(entry, dict):
        raise ValueError("invalid name")
    mode = entry.get("type", "http" if "url" in entry else "stdio")
    timeout = entry.get("timeoutMs", 30000)
    allow = entry.get("tools")
    if type(timeout) is not int or not 1000 <= timeout <= 300000:
        raise ValueError("invalid timeout")
    if allow is not None and (not isinstance(allow, list) or len(allow) > 256 or
                              not all(isinstance(t, str) and 0 < len(t) <= 256 for t in allow)):
        raise ValueError("invalid allowlist")
    fields = {"type", "timeoutMs", "tools"}
    config = {"id": name, "timeoutMs": timeout, "transport": mode, "tools": allow}
    if mode == "stdio":
        command, args = entry.get("command"), entry.get("args", [])
        if (set(entry) - fields - {"command", "args"} or not isinstance(command, str)
                or not os.path.isabs(command) or not isinstance(args, list) or len(args) > 128
                or not all(isinstance(s, str) and len(s) <= 4096 and s.isprintable()
                           for s in [command, *args])):
            raise ValueError("invalid stdio config")
        config.update(command=command, args=args)
        display = shlex.join([command, *args])
    elif mode in ("http", "streamable-http"):
        url = entry.get("url")
        if set(entry) - fields - {"url"} or not isinstance(url, str) or not url.isascii() or not url.isprintable():
            raise ValueError("invalid HTTP config")
        parts = urlsplit(url)
        if (parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost", "::1") or not parts.port
                or parts.username is not None or parts.password is not None or parts.query or parts.fragment
                or "\\" in url or " " in url):
            raise ValueError("non-loopback HTTP")
        host = "[::1]" if parts.hostname == "::1" else "127.0.0.1"
        display = f"http://{host}:{parts.port}{parts.path or '/'}"
        config.update(transport="http", url=display)
    else:
        raise ValueError("unknown transport")
    digest = sha256(json.dumps(config, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"id": name, "transport": config["transport"], "digest": digest, "display": display,
            "timeoutMs": timeout, "allowedTools": allow, "_config": config}


class Worker:
    """Single approved MCP connection. Reads and writes are interruptible, including incomplete frames."""
    def __init__(self, workspace, item):
        self.digest = item["digest"]
        self.timeout = item["timeoutMs"] / 1000
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.catalog = []
        scratch = ROOT / "runtime/runs"
        scratch.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="mcp-", dir=scratch)
        home = self.temp.name
        env = {"HOME": home, "TMPDIR": home, "XDG_CONFIG_HOME": home+"/config", "XDG_CACHE_HOME": home+"/cache",
               "XDG_STATE_HOME": home+"/state", "XDG_DATA_HOME": home+"/data", "LANG": "en_US.UTF-8",
               "PATH": os.pathsep.join([str(Path(NODE).parent), "/usr/bin", "/bin", "/usr/sbin", "/sbin"]),
               "NO_PROXY": "127.0.0.1,localhost,::1"}
        try:
            self.proc = host_process.spawn(sandbox([NODE, "--max-old-space-size=256", str(MCP / "client.mjs")]),
                cwd=workspace, env=env, start_new_session=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, bufsize=0)
            for pipe in (self.proc.stdin, self.proc.stdout):
                os.set_blocking(pipe.fileno(), False)
        except OSError:
            self.temp.cleanup()
            raise failure("transport") from None
        self.cleaned = False

    def close(self):
        self.stopped.set()
        with self.lock:
            if self.cleaned:
                return
            self.cleaned = True
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                pass
            # The adapter owns this new process group and its stdio descendants only.
            try:
                host_process.stop_group(self.proc)
                time.sleep(0.08)
                host_process.stop_group(self.proc, force=True)
            except ProcessLookupError:
                pass
            self.proc.wait()
            self.proc.stdout.close()
            self.temp.cleanup()

    def exchange(self, op, cancelled=None, **args):
        def interrupted():
            return self.stopped.is_set() or (cancelled is not None and cancelled.is_set())

        until = time.monotonic() + (self.timeout if op == "call" else min(12, self.timeout)) + 1.5
        req_id = uuid4().hex
        try:
            request = memoryview(json.dumps({"id":req_id, "op":op, **args}, allow_nan=False).encode() + b"\n")
        except (ValueError, TypeError, RecursionError):
            raise failure("arguments") from None
        if len(request) > MAX_INPUT:
            raise failure("size")
        while not self.lock.acquire(timeout=0.05):
            if interrupted():
                raise failure("cancelled")
            if time.monotonic() >= until:
                raise failure("busy")
        try:
            if interrupted():
                raise failure("cancelled")
            if self.proc.poll() is not None:
                raise failure("disabled")
            output = bytearray()
            writer, reader = self.proc.stdin.fileno(), self.proc.stdout.fileno()
            while True:
                if interrupted() or time.monotonic() >= until:
                    if not request:
                        try:
                            os.write(writer, (json.dumps({"op":"cancel","id":req_id}) + "\n").encode())
                        except OSError:
                            pass
                    self.stopped.set()
                    raise failure("cancelled" if cancelled is not None and cancelled.is_set() else "timeout")
                if request:
                    if fs.WINDOWS or select.select([], [writer], [], 0.05)[1]:
                        try:
                            written = os.write(writer, request[:4096] if fs.WINDOWS else request)
                            request = request[written:]
                            if not written:
                                time.sleep(0.01)
                        except BlockingIOError:
                            time.sleep(0.01)
                    continue
                if not host_process.readable(reader, 0.05):
                    continue
                block = os.read(reader, 65536)
                if not block:
                    raise failure("transport")
                output.extend(block)
                if len(output) > MAX_FRAME + 1:
                    raise failure("size")
                if b"\n" in block:
                    break
            result = json.loads(output)
            if result.get("id") != req_id:
                raise failure("transport")
            if result.get("error"):
                raise failure(result["error"])
            if op != "call":
                self.catalog = result["value"]
            return result["value"]
        except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError):
            raise failure("transport") from None
        finally:
            self.lock.release()


class McpBridge:
    """Runtime-only grants. Reloading an edited config never launches the new definition."""
    def __init__(self, workspace, config_path=None):
        self.workspace = str(Path(workspace).resolve(strict=True))
        self.path = (Path(os.path.abspath(Path(config_path).expanduser())) if config_path is not None
                     else Path(self.workspace) / ".natsum/mcp.json")
        self.explicit = config_path is not None
        self.workers = {}
        self.lock = threading.Lock()
        self.closed = False

    def _definitions(self):
        items = {DEMO: definition(DEMO, {"command":NODE, "args":[str(MCP / "demo.mjs")]})}
        issue = None
        try:
            servers = read_config(self.path)
            if DEMO in servers:
                raise ValueError("reserved demo id")
            items.update({name:definition(name, entry) for name, entry in servers.items()})
        except FileNotFoundError:
            if self.explicit:
                issue = "指定的 MCP 配置不存在"
        except (OSError, ValueError, TypeError, RecursionError, UnicodeError):
            issue = "MCP 配置无效，请检查格式、服务名、参数和本机地址"
        stale = []
        with self.lock:
            for name, worker in list(self.workers.items()):
                if (name not in items or worker.digest != items[name]["digest"]
                        or worker.proc.poll() is not None or worker.stopped.is_set()):
                    stale.append(self.workers.pop(name))
        for worker in stale:
            worker.close()
        return items, issue

    def _drop(self, name, worker):
        with self.lock:
            if self.workers.get(name) is worker:
                self.workers.pop(name)
        worker.close()

    def _status(self):
        items, issue = self._definitions()
        servers = []
        with self.lock:
            for name, item in items.items():
                worker = self.workers.get(name)
                live = worker is not None and worker.digest == item["digest"] and not worker.stopped.is_set()
                public = {k:v for k,v in item.items() if k != "_config"}
                servers.append({**public, "enabled":live, "tools":deepcopy(worker.catalog) if live else []})
        return {"servers":servers, **({"configError":issue} if issue else {})}

    def open_config(self):
        # 由系统文本编辑器打开宿主既定的文件。浏览器不能指定程序、命令或文件路径。
        import sys
        try:
            if not self.explicit:
                self.path.parent.mkdir(mode=0o700,exist_ok=True)
            if self.path.parent.resolve()!=self.path.parent or self.path.is_symlink():
                raise ValueError('invalid path')
            if not self.path.exists() and not self.explicit:
                with os.fdopen(fs.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|fs.O_NOFOLLOW,0o600),'w') as f:
                    json.dump({'mcpServers':{}},f,indent=2)
            if not self.path.is_file():raise ValueError('missing config')
            if sys.platform=='darwin':
                subprocess.run(['/usr/bin/open','-t',str(self.path)],check=True,timeout=10)
            elif fs.WINDOWS:
                os.startfile(str(self.path.parent))
            else:
                subprocess.run(['xdg-open',str(self.path.parent)],check=True,timeout=10)
        except (ValueError,OSError,subprocess.SubprocessError) as exc:
            raise ModelError(409,'config_not_opened','无法打开 MCP 配置，请检查本机文件位置和权限') from exc
        return {'opened':True}

    def manage(self, params):
        if not isinstance(params, dict):
            raise failure("invalid")
        if params == {"op":"status"}:
            return self._status()
        op, name = params.get("op"), params.get("server")
        if (set(params) != {"op", "server", "digest"} or op not in ("enable", "disable", "refresh")
                or not isinstance(name, str) or not isinstance(params["digest"], str)):
            raise failure("invalid")
        item = self._definitions()[0].get(name)
        if item is None or params["digest"] != item["digest"]:
            raise failure("stale")
        with self.lock:
            if self.closed:
                raise failure("disabled")
            worker = self.workers.get(name)
            if op == "enable" and worker is None:
                worker = Worker(self.workspace, item)
                self.workers[name] = worker
                start = True
            else:
                start = False
        if op == "disable":
            if worker:
                self._drop(name, worker)
        elif op == "refresh" and worker is None:
            raise failure("disabled")
        elif start or op == "refresh":
            try:
                if start:
                    worker.exchange("start", config=item["_config"])
                else:
                    worker.exchange("list")
            except ModelError:
                self._drop(name, worker)
                raise
            current = self._definitions()[0].get(name)
            if current is None or current["digest"] != worker.digest:
                raise failure("stale")
        return self._status()

    def tools(self):
        return [{"type":"function", "function":{
            "name":t["name"], "description":t["description"], "parameters":t["inputSchema"]}}
            for server in self._status()["servers"] if server["enabled"] for t in server["tools"]]

    def native_tools(self):
        return [deepcopy(t.get("nativeDescriptor") or {
            "name": t["name"], "description": t["description"],
            "inputSchema": t["inputSchema"], **({"annotations": t["annotations"]} if t.get("annotations") else {})})
            for server in self._status()["servers"] if server["enabled"] for t in server["tools"]]

    def binding(self, name):
        if not isinstance(name, str):
            raise failure("arguments")
        self._definitions()
        with self.lock:
            matches = [(sid,w) for sid,w in self.workers.items() if any(t["name"] == name for t in w.catalog)]
        if len(matches) != 1:
            raise failure("duplicate" if matches else "missing")
        return matches[0]

    def call(self, name, arguments, cancelled=None, *, approved_worker=None, native=False):
        if not isinstance(arguments, dict):
            raise failure("arguments")
        sid, worker = self.binding(name)
        if approved_worker is not None and approved_worker is not worker:
            raise failure("stale")
        try:
            return worker.exchange("call", cancelled=cancelled, name=name, arguments=arguments, native=native)
        except ModelError as exc:
            if worker.stopped.is_set() or exc.code in ("mcp_transport", "mcp_timeout", "mcp_disabled"):
                self._drop(sid, worker)
            raise

    def close(self):
        with self.lock:
            self.closed = True
            workers, self.workers = self.workers, {}
        for worker in workers.values():
            worker.stopped.set()
        for worker in workers.values():
            worker.close()
