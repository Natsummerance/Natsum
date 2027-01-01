"""One ephemeral MCP endpoint per worker. The selected kernel dispatches its own tools."""
import hmac
import json
import threading
from tool_wire import Round, request_stream
from omlx import ModelError
import codex_responses
import file_approval
import desktop_control
from knowledge import tools as knowledge_tools


def _knowledge_descriptors(active):
    for tool in knowledge_tools.definitions(active,resident=True):
        # ZCode reads the per-tool deadline from tools/list. Its default is
        # 30 s, shorter than a multi-site read. Do not mutate shared schemas
        # or apply this to an independently registered tool with the same name.
        if getattr(active, "executor", None) == "zcode" and tool["name"] in ("web_research", "knowledge_collect"):
            tool = {**tool, "_meta": {**tool.get("_meta", {}), "timeoutMs": 180_000}}
        yield tool


class NativeMcp:
    """Expose activated host MCP servers through native kernels' MCP clients.

    This adapter never changes the kernel's built-in registry or model requests.
    Native permission callbacks remain responsible for admitting each tool call.
    """
    def __init__(self, bridge, active, *, workspace_tools=False):
        self.bridge, self.active = bridge, active
        self.workspace_tools = workspace_tools
        self.desktop = desktop_control.DesktopControls()
        self.actor = None

    def current(self):
        if self.actor is None:
            return self.active
        if self.actor.closing.is_set():
            return None
        if hasattr(self.actor, "file_owner"):
            return self.actor.file_owner()
        try:
            return self.actor.lookup()[0]
        except KeyError:
            return None

    def rpc(self, req):
        if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
            raise ValueError("invalid JSON-RPC")
        if "id" not in req:
            return None
        method, params = req.get("method"), req.get("params") or {}
        response = {"jsonrpc": "2.0", "id": req["id"]}
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", "2025-03-26"),
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "natsum-host", "version": "1.0"}}
        elif method == "tools/list":
            result = {"tools": [] if self.bridge is None else self.bridge.native_tools() if hasattr(self.bridge, "native_tools") else [{"name": f["name"], "description": f.get("description", ""),
                                  "inputSchema": f["parameters"]}
                                 for item in self.bridge.tools() for f in [item["function"]]]}
            result["tools"] = [*result["tools"], *_knowledge_descriptors(self.active),
                               *desktop_control.definitions(self.active)]
            if file_approval.available(self.active):
                result["tools"] = [*result["tools"], file_approval.TOOL]
            if self.workspace_tools:
                result["tools"] = [*result["tools"], *file_approval.workspace_tools(self.active)]
        elif method == "tools/call":
            cancelled = self.actor.closing if self.actor is not None else self.active.cancelled
            if cancelled.is_set():
                raise ValueError("request cancelled")
            name, arguments = params.get("name"), params.get("arguments", {})
            if isinstance(name,str) and name in desktop_control.TOOLS:
                return {**response,"result":self.desktop.rpc(self.current(),name,arguments,self.current)}
            if isinstance(name,str) and name in knowledge_tools.TOOLS:
                return {**response,"result":knowledge_tools.rpc(self.current(),name,arguments,self.current)}
            if name == file_approval.TOOL["name"] or self.workspace_tools and isinstance(name,str) and name in file_approval.WORKSPACE_TOOLS:
                try:
                    if name == file_approval.TOOL["name"]:
                        value = file_approval.request_change(self.current(), arguments, self.current)
                    else:
                        value = file_approval.workspace_call(self.current(), name, arguments, self.current)
                    result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
                except (OSError, ValueError, ModelError) as error:
                    result = {"content": [{"type": "text", "text": str(error)}], "isError": True}
                return {**response, "result": result}
            if self.bridge is None:
                return {**response, "error": {"code": -32602, "message": "当前回合未提供此工具"}}
            try:
                _, binding = self.bridge.binding(name)
                result = self.bridge.call(name, arguments, cancelled=cancelled, approved_worker=binding, native=True)
            except ModelError as error:
                result = {"content":[{"type":"text","text":error.message}],"isError":True}
        elif method == "ping":
            result = {}
        else:
            return {**response, "error": {"code": -32601, "message": "Method not found"}}
        return {**response, "result": result}


class KernelTools:
    def __init__(self, agent):
        self.agent = agent
        self.pending = []
        self.lock = threading.Lock()
        self.model_lock = threading.Lock()
        self.action_lock = threading.Lock()

    def original(self, native):
        if not isinstance(native, str):
            return None
        # Each kernel uses its own namespace for the single configured server.
        for prefix in ("mcp__natsum__", "mcp_natsum_", "natsum__", "natsum_", "natsum.", "natsum:", ""):
            if native.startswith(prefix):
                name = native[len(prefix):]
                if name in self.agent.by_name:
                    return name
        return None

    def definitions(self, items):
        kept = []
        for t in items or []:
            if not isinstance(t, dict):
                continue
            if t.get("type") == "namespace":
                if t.get("name") not in ("mcp__natsum", "mcp__natsum__", "natsum"):
                    continue
                inner = self.definitions(t.get("tools", []))
                if inner:
                    kept.append({**t, "tools": inner})
            elif self.original(t.get("function", t).get("name")):
                kept.append(t)
        return kept

    def forward(self, bridge, path, incoming, active):
        # Only the caller may request another inference. No Python tool loop or followup.
        if not self.model_lock.acquire(blocking=False):
            raise ModelError(409, "overlap", "内核正在等待上一次推理")
        try:
            self.agent.begin_step()
            items = self.definitions(incoming.get("tools"))
            body = dict(incoming)
            if items:
                body["tools"] = items
            else:
                for key in ("tools","tool_choice","parallel_tool_calls"):
                    body.pop(key, None)
            codex = active.executor == "codex" and path == "/v1/responses"
            codex_offered = codex_responses.flatten(body, self.original) if codex else {}
            turn = Round(path)
            for _ in request_stream(bridge, active, body, turn, proxy=True):
                pass
            self.agent.record_usage(turn.usage)
            # Responses can encode built-in effects outside ordinary function calls.
            if path == "/v1/responses":
                for line in turn.raw.splitlines():
                    if not line.startswith(b"data:") or line[5:].strip() == b"[DONE]":
                        continue
                    event=json.loads(line[5:])
                    data=[event.get("item",{}), *(event.get("response") or {}).get("output",[])]
                    for item in data:
                        kind=item.get("type","")
                        if kind.endswith("_call") and kind != "function_call":
                            raise ModelError(403, "unknown_tool", "内核请求了未提供的内置工具")
            calls = []
            offered={leaf.get("function",leaf).get("name") for t in items for leaf in (t["tools"] if t.get("type")=="namespace" else [t])}
            for call in turn.calls():
                name = self.original(call["name"])
                if not name or call["name"] not in offered:
                    raise ModelError(403, "unknown_tool", "模型请求了该会话未开放的工具")
                self.agent.allow_next_tool_step()
                calls.append((name, json.loads(call["arguments"]), call["id"]))
            if codex:
                turn.raw = codex_responses.restore(turn.raw, codex_offered)
            with self.lock:
                self.pending = calls
            return turn
        finally:
            self.model_lock.release()

    def rpc(self, req):
        if not isinstance(req,dict) or req.get("jsonrpc")!="2.0":
            raise ValueError("invalid JSON-RPC")
        method, params = req.get("method"), req.get("params") or {}
        response = {"jsonrpc":"2.0","id":req.get("id")}
        if "id" not in req:
            return None
        if method=="initialize":
            version=params.get("protocolVersion")
            result={"protocolVersion":version if version in ("2024-11-05","2025-03-26","2025-06-18","2025-11-25") else "2025-03-26",
                    "capabilities":{"tools":{}},"serverInfo":{"name":"natsum","version":"1.0"}}
        elif method=="tools/list":
            result={"tools":[{"name":f["name"], "description":f.get("description",""), "inputSchema":f["parameters"]}
                             for f in self.agent.functions]}
        elif method=="tools/call":
            name,args=params.get("name"),params.get("arguments",{})
            with self.lock:
                i=next((i for i,(n,a,_) in enumerate(self.pending) if n==name and a==args),None)
                matched=self.pending.pop(i) if i is not None else None
            if not matched or self.agent.active.cancelled.is_set():
                return {**response,"error":{"code":-32602,"message":"没有待执行的对应模型调用"}}
            with self.action_lock:
                value=self.agent.execute({"id":matched[2], "name":name, "arguments":json.dumps(args,ensure_ascii=False)})
            try:
                parsed=json.loads(value)
            except ValueError:
                parsed=None
            result={"content":[{"type":"text","text":value}], "isError":isinstance(parsed,dict) and bool(parsed.get("error"))}
        elif method=="ping":
            result={}
        else:
            return {**response,"error":{"code":-32601,"message":"Method not found"}}
        return {**response,"result":result}


def serve_rpc(handler, path):
    server=handler.server
    if not path.startswith("/kernel/"):
        return False
    actor = getattr(server, "actor", None)
    cancelled = actor.closing if actor is not None else server.active.cancelled
    if (not server.kernel or not hmac.compare_digest(path.encode(),server.kernel_path.encode()) or
            handler.headers.get("Host")!=server.host or handler.headers.get("Origin") or cancelled.is_set()):
        handler.send_error(403)
        return True
    if handler.command!="POST":
        handler.send_error(405)
        return True
    try:
        size=int(handler.headers.get("Content-Length","-1"))
        if not 0<size<=2*1024*1024 or handler.headers.get("Transfer-Encoding"):
            raise ValueError("invalid body")
        result=server.kernel.rpc(json.loads(handler.rfile.read(size)))
        raw=json.dumps(result,ensure_ascii=False).encode() if result is not None else b""
        handler.send_response(200 if result is not None else 202)
        handler.send_header("Content-Type","application/json")
        handler.send_header("Cache-Control","no-store")
        handler.send_header("Content-Length",str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)
    except (ValueError,TypeError,KeyError,AttributeError):
        handler.send_error(400)
    return True

