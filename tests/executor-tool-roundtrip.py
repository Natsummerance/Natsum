"""Run installed Natsum executors against temporary, synthetic HTTP services only.

    python3 tests/executor-tool-roundtrip.py [natsum pi zcode loop codex claude dsh opencode]

The real executable for each selected route must be installed. Only the model is
scripted. Natsum's normal route selection, SDK/CLI relay, agent loop, workspace,
approval and streamed response code all run unchanged. No personal config,
live inference endpoint, conversation database or external MCP server is used.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, closing
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/natsum-service"))
from executors import catalog
from native_usage import project_usage
from omlx import OmlxBridge
from service import Server, Workspace
from test_natsum_integrated import FixtureModelHandler, MODEL, ORIGIN
from tool_wire import CHAT, RESPONSES, MESSAGES

ROUTES = ("natsum", "pi", "zcode", "loop", "codex", "claude", "dsh", "opencode")
SOURCE, TARGET = "input.txt", "result.txt"
PROMPT = "Copy input.txt to result.txt, then reply with its content. Fixture REQUEST_3701."
HISTORY = "Prior synthetic context HISTORY_1809."
USAGE = {"input_tokens": 20, "output_tokens": 4, "total_tokens": 24}


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def sse(data, event=None):
    prefix = f"event: {event}\n" if event else ""
    return (prefix + "data: " + (data if isinstance(data, str) else json.dumps(data)) + "\n\n").encode()


def chat_stream(index, name, arguments, text):
    base = {"id": f"chatcmpl-{index}", "object": "chat.completion.chunk", "created": 1700000000, "model": MODEL}

    def frame(delta, finish=None):
        return sse({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})

    yield frame({"role": "assistant", "content": ""})
    if name:
        yield frame({"tool_calls": [{"index": 0, "id": f"call_{index}", "type": "function",
                                      "function": {"name": name, "arguments": arguments[:7]}}]})
        yield frame({"tool_calls": [{"index": 0, "function": {"arguments": arguments[7:]}}]})
    else:
        yield frame({"content": text})
    yield frame({}, "tool_calls" if name else "stop")
    yield sse({**base, "choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 4, "total_tokens": 24}})
    yield sse("[DONE]")


def response_stream(index, name, arguments, text):
    response = {"id": f"resp_{index}", "object": "response", "created_at": 1700000000,
                "model": MODEL, "status": "in_progress", "output": []}
    sequence = 0

    def event(kind, **fields):
        nonlocal sequence
        sequence += 1
        return sse({"type": kind, "sequence_number": sequence, **fields}, kind)

    yield event("response.created", response=response)
    yield event("response.in_progress", response=response)
    item = ({"type": "function_call", "id": f"fc_{index}", "call_id": f"call_{index}",
             "name": name, "arguments": ""} if name else
            {"type": "message", "id": f"msg_{index}", "role": "assistant", "content": []})
    yield event("response.output_item.added", output_index=0, item={**item, "status": "in_progress"})
    part = {"output_index": 0, "item_id": item["id"]}
    if name:
        yield event("response.function_call_arguments.delta", **part, delta=arguments)
        yield event("response.function_call_arguments.done", **part, arguments=arguments, name=name)
        item["arguments"] = arguments
    else:
        part["content_index"] = 0
        block = {"type": "output_text", "text": text, "annotations": [], "logprobs": []}
        yield event("response.content_part.added", **part, part={**block, "text": ""})
        yield event("response.output_text.delta", **part, delta=text, logprobs=[])
        yield event("response.output_text.done", **part, text=text, logprobs=[])
        yield event("response.content_part.done", **part, part=block)
        item["content"] = [block]
    item["status"] = "completed"
    yield event("response.output_item.done", output_index=0, item=item)
    usage = {**USAGE, "input_tokens_details": {"cached_tokens": 0}, "output_tokens_details": {"reasoning_tokens": 0}}
    yield event("response.completed", response={**response, "output": [item], "status": "completed", "usage": usage})


def message_stream(index, name, arguments, text):
    def event(kind, **fields):
        return sse({"type": kind, **fields}, kind)

    yield event("message_start", message={"id": f"msg_{index}", "type": "message", "role": "assistant",
        "model": MODEL, "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 20, "output_tokens": 0}})
    block = ({"type": "tool_use", "id": f"call_{index}", "name": name, "input": {}} if name
             else {"type": "text", "text": ""})
    yield event("content_block_start", index=0, content_block=block)
    if name:
        for part in (arguments[:7], arguments[7:]):
            yield event("content_block_delta", index=0, delta={"type": "input_json_delta", "partial_json": part})
    else:
        yield event("content_block_delta", index=0, delta={"type": "text_delta", "text": text})
    yield event("content_block_stop", index=0)
    yield event("message_delta", delta={"stop_reason": "tool_use" if name else "end_turn", "stop_sequence": None},
                usage={"output_tokens": 4})
    yield event("message_stop")


STREAMS = {CHAT: chat_stream, RESPONSES: response_stream, MESSAGES: message_stream}


def _tool_value(value):
    """Find the synthetic receipt in a native SDK's actual MCP result block."""
    if isinstance(value, str):
        try:
            return _tool_value(json.loads(value))
        except (TypeError, ValueError, KeyError):
            return None
    if isinstance(value, dict):
        if ("path" in value and "created" in value) or ("bytesRead" in value and isinstance(value.get("content"),str)):
            return value
        children = value.values()
    elif isinstance(value,list):
        children = value
    else:
        return None
    return next((v for c in children if (v:=_tool_value(c)) is not None), None)


def followup(path, payload, call_id, *, pi=False):
    items = payload["input" if path == RESPONSES else "messages"]
    if path == RESPONSES:
        call=next(i for i in items if i.get("type")=="function_call" and i.get("call_id")==call_id)
        out=next(i for i in items if i.get("type")=="function_call_output" and i.get("call_id")==call_id)
        return call["name"], _tool_value(out.get("output"))
    if path == MESSAGES:
        blocks=[b for i in items if isinstance(i.get("content"),list) for b in i["content"] if isinstance(b,dict)]
        call=next(i for i in blocks if i.get("type")=="tool_use" and i.get("id")==call_id)
        out=next(i for i in blocks if i.get("type")=="tool_result" and i.get("tool_use_id")==call_id)
        return call["name"], _tool_value(out.get("content"))
    call, = [c for i in items for c in i.get("tool_calls",[]) if c["id"]==call_id]
    out, = [i for i in items if i.get("role")=="tool" and i.get("tool_call_id")==call_id]
    return call["function"]["name"], out["content"] if pi else _tool_value(out["content"])


class ToolFixture(FixtureModelHandler):
    """Never emit a success answer until both real workspace results have arrived."""

    def do_GET(self):
        if self.path == "/admin/api/models":
            return self._json(200, {"models": [{"id": MODEL, "loaded": True, "reasoning_efforts": ["xhigh"],
                "settings": {"max_context_window": 262144, "max_tokens": 65536}}]})
        return super().do_GET()

    def do_POST(self):
        if self.headers.get("Authorization") != "Bearer fixture-only-key":
            return self._json(403, {"error": "unknown fixture"})
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == MESSAGES + "/count_tokens":
            return self._json(200, {"input_tokens": 20})
        try:
            raw = self.model_step(body)
        except Exception as exc:
            self.server.failure = f"{type(exc).__name__}: {str(exc)[:130]}"
            return self._json(400, {"error": "unexpected tool exchange"})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def model_step(self, payload):
        fixture = self.server
        fixture.paths.append(self.path)
        step = len(fixture.paths)
        require(self.path in STREAMS and len(set(fixture.paths)) == 1 and step <= 3, "unexpected request / retry")
        require(payload["model"] == MODEL and payload["stream"] is True, "model/stream")
        effort = payload.get("chat_template_kwargs", {}).get("reasoning_effort", payload.get("reasoning_effort"))
        require(effort == "xhigh", "reasoning effort")
        require(payload.get("max_output_tokens" if self.path == RESPONSES else "max_tokens") == 512, "token limit")
        wire = json.dumps(payload)
        require(wire.count("HISTORY_1809") == 1 and wire.count("REQUEST_3701") == 1, "history replay or missing prompt")
        tools=[leaf for t in payload.get("tools",[]) for leaf in (t.get("tools",[]) if t.get("type")=="namespace" else [t])]
        offered = [tool.get("function",tool).get("name","") for tool in tools]
        names = {base:next((n for n in offered if n==base or n.endswith(("_"+base,":"+base,"."+base))),None)
                 for base in ("read_file","write_file")}
        pi = fixture.route == "pi"
        if pi:
            names = {"read_file": "read", "write_file": "write"}
            require(self.path == CHAT and all(offered.count(name) == 1 for name in names.values()), "Pi built-in tools missing")
        require(all(names.values()), "required native tool definitions missing: " + str(offered)[:100])
        if step == 1:
            require(fixture.marker not in wire, "fixture contents exposed before read")
            name, args = "read_file", {"path": SOURCE}
        elif step == 2:
            tool, result = followup(self.path, payload, "call_1", pi=pi)
            content = result if pi else result and result["content"]
            require(tool == names["read_file"] and content == fixture.marker, "read did not reach model")
            name, args = "write_file", {"path": TARGET, "content": content}
        else:
            tool, result = followup(self.path, payload, "call_2", pi=pi)
            valid = result == f"Successfully wrote to {TARGET}" if pi else result and result["created"] and result["path"] == TARGET
            require(tool == names["write_file"] and valid, "write receipt")
            require(fixture.target.read_text() == fixture.marker, "file not committed")
            name, args = None, {}
        return b"".join(STREAMS[self.path](step, names.get(name), json.dumps(args), fixture.marker))


def serve(stack, service):
    worker = threading.Thread(target=service.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    worker.start()
    stack.callback(worker.join, 2)
    stack.callback(service.server_close)
    stack.callback(service.shutdown)
    return service


def post(server, endpoint, payload):
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=45)
    conn.request("POST", "/v1/natsum/" + endpoint, json.dumps(payload).encode(),
                 {"Origin": ORIGIN, "Content-Type": "application/json", "X-Natsum-Intent": "1",
                  "Sec-Fetch-Site": "same-origin"})
    response = conn.getresponse()
    if response.status != 200:
        raise AssertionError(f"{endpoint} returned HTTP {response.status}: {response.read(256)!r}")
    return response


def check(route, report):
    ready = {item["id"] for item in catalog() if item["ready"]}
    require(route in ready, "independent executor is not installed")
    with ExitStack() as stack:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="natsum-executor-"))).resolve()
        root = tmp / "workspace"
        root.mkdir()
        fixture = ThreadingHTTPServer(("127.0.0.1", 0), ToolFixture)
        fixture.route = route
        fixture.marker = "fixture-" + secrets.token_hex(8)
        fixture.target = root / TARGET
        (root / SOURCE).write_text(fixture.marker)
        fixture.paths = report["requests"] = []
        fixture.failure = ""
        serve(stack, fixture)
        config = tmp / "config.json"
        config.write_text(json.dumps({"auth": {"api_key": "fixture-only-key"},
                                      "models": [{"service": "omlx", "model_id": MODEL}]}))
        bridge = OmlxBridge(fixture.server_port, config, config, config)
        workspace = stack.enter_context(closing(Workspace(str(root))))
        server = serve(stack, Server(0, workspace, ORIGIN, omlx=bridge))
        server.data_root = str(tmp / "data")
        tools = ["read", "write"] if route == "pi" else ["read_file", "write_file"]
        report["nativeCalls"] = []
        session = secrets.token_hex(10)
        with post(server, "modes", {"op": "permission", "sessionId": session, "value": "workspace-write"}) as response:
            revision = json.load(response)["value"]["revision"]
        request = {"sessionId": session, "requestId": session, "modeRevision": revision, "executor": route,
                   "model": MODEL, "provider": "oMLX", "effort": "xhigh", "maxOutputTokens": 512,
                   "messages": [{"role": "user", "content": HISTORY}, {"role": "assistant", "content": "Noted."},
                                {"role": "user", "content": PROMPT}]}

        def interrupt():
            with bridge.lock:
                active = bridge.active.get(session)
            if active:
                active.cancel()

        timer = threading.Timer(38, interrupt)
        timer.daemon = True
        timer.start()
        stack.callback(timer.cancel)
        stack.callback(interrupt)
        states, answer, approvals, usage, done = [], "", 0, {}, 0
        row = {"turn": {}}
        with post(server, "chat", request) as response:
            require(response.getheader("X-Natsum-Executor") == route, "route silently changed")
            for line in response:
                event = json.loads(line)
                kind = event["kind"]
                if kind == "error":
                    raise AssertionError(fixture.failure or event["message"])
                if kind == "approval":
                    require(event["requestId"] == session and event["name"] == tools[1] and
                            event["summary"] == TARGET and fixture.marker in event["preview"] and
                            not fixture.target.exists() and approvals == 0, "unrecognized or late approval")
                    if route == "pi":
                        require(event["callId"] == "call_2" and json.loads(event["preview"]) ==
                                {"path": TARGET, "content": fixture.marker}, "Pi preview differs from its write")
                    with post(server, "approval", {"requestId": session, "id": event["id"], "allow": True}) as ack:
                        require(json.load(ack)["value"]["accepted"], "approval failed")
                    approvals += 1
                if kind == "tool":
                    require(event["executor"] == route, "tool executed on a different route")
                    states.append((event["name"], event["state"]))
                    if event["state"] == "running":
                        report["nativeCalls"].append((event["id"], event["name"]))
                if kind == "text":
                    answer += event["text"]
                if kind == "usage":
                    if route == "pi":
                        # 原生 Pi 每次请求分别报告 usage。与桌面端复用同一投影，
                        # 防止将私有中转和 Pi 各自上报的同一次消耗累计两遍。
                        project_usage(row, event)
                        usage = row["turn"]["usage"]
                    else:
                        usage = event["usage"]
                if kind == "done":
                    done += 1
        require(not fixture.failure and len(fixture.paths) == 3, fixture.failure or "wrong number of model calls")
        expected = [(name, state) for name in tools for state in ("running", "succeeded")]
        require(states == expected and approvals == 1, f"tool lifecycle: {states}, approvals={approvals}")
        if route == "pi":
            calls = row["_usage_state"]
            require(len(calls["relay"]) == len(calls["native"]) == 3 and usage.get("modelErrorCount") == 0,
                    "missing successful model call receipts")
            require(report["nativeCalls"] == [("call_1", "read"), ("call_2", "write")], "unexpected native call IDs")
        steps = usage.get("modelRequestCount" if route == "pi" else "model_steps")
        require(steps == 3 and usage.get("prompt_tokens") == 60 and
                usage.get("completion_tokens") == 12 and usage.get("total_tokens") == 72,
                "usage missing, stale or double-counted")
        require(done == 1 and answer.strip() == fixture.marker, "final streamed result missing or duplicated")
        require(fixture.target.read_text() == fixture.marker, "incorrect final file")
        report.update(approvals=approvals, tools=tools, model_steps=steps,
                      total_tokens=usage["total_tokens"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("routes", nargs="*", metavar="ROUTE", help=", ".join(ROUTES))
    selected = parser.parse_args().routes or ROUTES
    if set(selected) - set(ROUTES):
        parser.error("Unknown route")
    failed = False
    for route in selected:
        start = time.monotonic()
        report = {"route": route, "model": "synthetic", "ok": False}
        try:
            check(route, report)
            report["ok"] = True
        except Exception as exc:
            report["error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
            failed = True
        report["elapsedSeconds"] = round(time.monotonic() - start, 3)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    sys.exit(int(failed))
