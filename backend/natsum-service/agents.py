"""One tool runtime for direct oMLX, Pi and the independent native protocol relays."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import queue
import secrets
import threading
import time
from uuid import uuid4

from omlx import ModelError
from tool_wire import Round, request_stream, with_tools
from workspace_tools import READ_TOOLS, WRITE_TOOLS, WRITE, func, string, read, prepare, commit

from modes import TOOL_MODES
from model_services import models_for
MAX_DEPTH = 4
MAX_AGENTS = 12
MAX_STEPS = 20
MAX_TOTAL_STEPS = 48
DELEGATE = func("delegate_tasks", "Delegate independent tasks to a team of separate, read-only agents. "
                "They run concurrently and return findings to you. Provide all required context in each task.",
                {"tasks": {"type": "array", "minItems": 1, "maxItems": 8, "items": {"type": "object",
                 "properties": {"role": string("Specialist role"), "task": string("Self-contained task and scope"),
                                "model": string("Optional allowed model ID"),
                                "executor": {"type": "string", "enum": ["pi", "codex", "dsh", "loop", "claude", "zcode", "opencode"]}},
                 "required": ["task"], "additionalProperties": False}}}, ["tasks"])


def now():
    return time.time_ns() // 1000000


def compact(value, limit=60000):
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= limit:
        return text
    return json.dumps({"truncated": True, "partial": text[:limit]}, ensure_ascii=False)


def bound_input(args):
    """Keep tool frames renderable: Gloom cards show arguments, never a 100 KiB blob."""
    def cap(value):
        if isinstance(value, str):
            return value if len(value) <= 4000 else value[:4000] + "…"
        if isinstance(value, dict):
            return {key: cap(item) for key, item in value.items()}
        if isinstance(value, list):
            return [cap(item) for item in value[:40]]
        return value
    try:
        return cap(args)
    except Exception:
        return {}


def validate(fn, args):
    schema = fn["parameters"]
    if not isinstance(args, dict) or set(schema.get("required", [])) - set(args):
        raise ValueError("缺少工具参数")
    if schema.get("additionalProperties") is False and set(args) - set(schema.get("properties", {})):
        raise ValueError("不支持的工具参数")
    for k, val in args.items():
        prop = schema.get("properties", {}).get(k) or {}
        kind = prop.get("type")
        if ((kind == "string" and not isinstance(val, str)) or (kind == "integer" and type(val) is not int)
                or (kind == "array" and not isinstance(val, list)) or (kind == "boolean" and type(val) is not bool)):
            raise ValueError("工具参数类型错误")
        if isinstance(val, int) and val < prop.get("minimum", val):
            raise ValueError("工具参数小于允许值")


class Approvals:
    def __init__(self):
        self.lock = threading.Lock()
        self.pending = {}

    def respond(self, params):
        # feedback 为原生 PermissionDialog 的拒绝反馈（可选）；只透传给模型，不参与裁决。
        if (set(params) - {"requestId", "id", "allow", "feedback"} or type(params["allow"]) is not bool
                or ("feedback" in params and (not isinstance(params["feedback"], str) or len(params["feedback"]) > 4096))):
            raise ModelError(400, "invalid_approval", "确认参数有误")
        with self.lock:
            item = self.pending.get(params["id"]) if isinstance(params["id"], str) else None
            if not item or item["requestId"] != params["requestId"] or item["done"].is_set() or item["cancel"].is_set():
                raise ModelError(409, "expired_approval", "请求已处理或过期")
            item["allow"] = params["allow"]
            item["feedback"] = params.get("feedback") or None
            item["done"].set()
        return {"accepted": True}

    def wait(self, run, event, preview, detail=None):
        """阻塞等待确认。detail 是原生权限弹窗的结构化预览载荷（工具名/入参/差异），
        缺席时旧前端仍按 preview 纯文本渲染。返回 {"allow", "feedback"} 裁决。"""
        key = secrets.token_urlsafe(20)
        entry = {"requestId": run.id, "cancel": run.active.cancelled, "done": threading.Event(),
                 "allow": False, "feedback": None}
        with self.lock:
            self.pending[key] = entry
        try:
            run.emit({"kind": "approval", "id": key, "requestId": run.id, "callId": event["id"],
                      "name": event["name"], "summary": event["summary"], "preview": preview,
                      **({"detail": detail} if detail is not None else {})})
            deadline = time.monotonic() + 150
            while not entry["done"].wait(0.1):
                if time.monotonic() >= deadline or entry["cancel"].is_set():
                    return {"allow": False, "feedback": None}
            return {"allow": entry["allow"] and not entry["cancel"].is_set(), "feedback": entry["feedback"]}
        finally:
            with self.lock:
                self.pending.pop(key, None)
            run.emit({"kind": "approval_end", "id": key})


def approval_denial(label, decision):
    """拒绝文案带上用户反馈，让模型知道用户想改做什么，而不是盲目重试。"""
    feedback = (decision.get("feedback") or "").strip()
    if feedback:
        return f"用户拒绝{label}并反馈：{feedback[:2048]}；禁止原样重试"
    return "用户拒绝或确认已过期，禁止重试"


def write_approval_detail(name, args, change):
    """写操作确认窗的结构化 detail：input 走入参预览，content/changes 走原生 edit 差异块。
    形状对齐 GloomPermissionRequest.raw 的读取方（readRawToolCallInput / collectFileChanges /
    readStructuredDiffBlock），原生 PermissionDialog 无需 Natsum 专用分支。"""
    detail = {"toolName": name, "input": {**args, "path": change["path"]}}
    if change.get("directory"):
        detail["changes"] = {change["path"]: {"type": "add"}}
        return detail
    old = change.get("old") or ""
    detail["content"] = [{"type": "diff", "path": change["path"], "oldText": old, "newText": change["content"]}]
    detail["changes"] = {change["path"]: {"type": "update" if old else "add"}}
    return detail


class Budget:
    def __init__(self, prefs):
        self.lock = threading.Lock()
        self.remaining = MAX_TOTAL_STEPS
        self.spawned = 0
        self.slots = threading.BoundedSemaphore(min(prefs.get("maxActiveSubagents", 8), MAX_AGENTS))
        self.metrics = {"model_steps": 0, "tool_duration": 0}
        self.durations_complete = True
        self.missing = set()

    def record(self, usage, primary):
        with self.lock:
            sums = self.metrics
            sums["model_steps"] += 1
            if primary:
                for key in ("prompt_tokens", "completion_tokens"):
                    sums.pop("last_" + key, None)
                    if key in usage:
                        sums["last_" + key] = usage[key]
            for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens", "generation_duration",
                        "prompt_eval_duration", "total_time"):
                if isinstance(usage.get(key), (float, int)):
                    sums[key] = sums.get(key, 0) + usage[key]
                else:
                    self.missing.add(key)
            if "time_to_first_token" in usage:
                sums["ttft_steps"] = sums.get("ttft_steps", 0) + 1
                sums["time_to_first_token"] = sums.get("time_to_first_token", 0) + usage["time_to_first_token"]
            if sums["model_steps"] == 1:
                for key in ("time_to_first_visible_token", "generation_tokens_per_second"):
                    if key in usage:
                        sums[key] = usage[key]
            if not usage.get("generation_duration") or "completion_tokens" not in usage:
                self.durations_complete = False
            if self.durations_complete:
                sums["generation_tokens_per_second"] = round(sums["completion_tokens"] / sums["generation_duration"], 2)
            elif sums["model_steps"] > 1:
                sums.pop("generation_tokens_per_second", None)
                sums.pop("generation_duration", None)
            return self.snapshot()

    def snapshot(self):
        values = dict(self.metrics)
        if "cached_tokens" in self.missing:
            values.pop("cached_tokens", None)
        if self.missing.intersection({"prompt_tokens", "completion_tokens"}):
            values["partial"] = True
            values.pop("total_tokens", None)
        return values


class Agent:
    def __init__(self, server, active, request_id, payload, mode, prefs, emit, *, parent=None, parent_call=None, team_enabled=True, team_guard=None):
        self.server = server
        self.active, self.id, self.payload = active, request_id, payload
        self.mode, self.prefs, self.emit = mode, prefs, emit
        self.depth = parent.depth + 1 if parent else 0
        self.team_enabled = parent.team_enabled if parent is not None else team_enabled
        self.team_guard = parent.team_guard if parent else team_guard
        self.parent_call = parent_call
        self.budget = parent.budget if parent else Budget(prefs)
        self.step = 0
        self.denied = set()
        self.functions = list(READ_TOOLS)
        context = getattr(active, "runtime_context", None) or {}
        self.manual = (mode == "read-only" and context.get("manualApproval") is True and parent is None
                       and not prefs.get("planMode") and not context.get("planMode") and not context.get("parentWorkflowSession"))
        if mode in ("workspace-write", "danger-full-access") or self.manual:
            self.functions.extend(WRITE_TOOLS)
            if server.mcp:
                self.functions.extend(item["function"] for item in server.mcp.tools())
        if self.team_enabled and self.depth < min(prefs.get("maxDepth", 1), MAX_DEPTH):
            self.functions.append(DELEGATE)
        if prefs.get("sessionPreset") == "minimal":
            self.functions = [f for f in self.functions if f["name"] in ("read_file","inspect_shell")]
        if prefs.get("sessionPreset") == "cordis":
            self.functions.append(func("read_plugin_guide","Read the Cordis plugin authoring tutorial and host integration example.",{}))
        self.by_name = {f["name"]: f for f in self.functions}
        active.agent = self

    def begin_step(self):
        if self.team_guard and "delegate_tasks" in self.by_name and not self.team_guard():
            self.functions.remove(self.by_name.pop("delegate_tasks"))
        if self.active.cancelled.is_set():
            raise ModelError(409, "cancelled", "已取消")
        with self.budget.lock:
            if self.step >= MAX_STEPS or self.budget.remaining <= 0:
                raise ModelError(409, "agent_limit", "工具或协作任务达到总步骤上限")
            self.budget.remaining -= 1
        self.step += 1

    def allow_next_tool_step(self):
        if self.step >= MAX_STEPS:
            raise ModelError(409, "agent_limit", "达到工具循环上限，未执行最后一批调用")

    def record_usage(self, usage):
        metrics = self.budget.record(usage, self.depth == 0)
        # scope 'turn': the whole-tool-loop budget is this request's settled usage,
        # so project_usage keeps model_steps/tool_duration even without a relay call.
        self.emit({"kind": "usage", "scope": "turn", "usage": metrics})

    def rounds(self, path, payload, proxy=False):
        data = with_tools(path, payload, self.functions)
        for _ in range(MAX_STEPS):
            self.begin_step()
            data["tools"] = [tool for tool in data["tools"] if tool.get("function", tool).get("name") in self.by_name]
            current = Round(path)
            yield from request_stream(self.server.omlx, self.active, data, current, proxy)
            calls = current.calls()
            self.record_usage(current.usage)
            if not calls:
                yield {"kind": "wire", "raw": current.raw} if proxy else {"kind": "done"}
                return
            self.allow_next_tool_step()
            results = self.run_batch(calls)
            data = current.followup(data, calls, results)
        raise ModelError(409, "agent_limit", "本次工具循环已结束")

    def run_batch(self, calls):
        results = []
        # A write or approval is a barrier. Independent reads on either side can run together.
        index = 0
        while index < len(calls):
            if self.active.cancelled.is_set():
                raise ModelError(409, "cancelled", "已取消")
            end = index
            while end < len(calls) and calls[end]["name"] in ("read_file", "list_files", "search_files"):
                end += 1
            if end - index > 1:
                limit = min(end - index, 10, self.prefs.get("maxParallelToolCalls", 10))
                with ThreadPoolExecutor(max_workers=limit) as pool:
                    results.extend(pool.map(self.execute, calls[index:end]))
                index = end
            else:
                results.append(self.execute(calls[index]))
                index += 1
        return results

    def execute(self, c):
        name = c["name"]
        event = {"kind": "tool", "step": self.step, "id": uuid4().hex, "name": name, "started": now(), "depth": self.depth,
                 "parent": self.parent_call, "state": "running", "summary": name, "executor": self.active.executor}
        started = time.monotonic()
        try:
            fn = self.by_name.get(name)
            if not fn or (name == "delegate_tasks" and self.team_guard and not self.team_guard()):
                raise ValueError("当前权限未开放该工具")
            args = json.loads(c["arguments"])
            validate(fn, args)
            summary = args.get("path") or args.get("command") or args.get("query") or name
            if name == "delegate_tasks":
                summary = f"分配 {len(args['tasks'])} 项任务"
            event["summary"] = str(summary)[:320]
            event["input"] = bound_input(args)
            self.emit(dict(event))
            if self.active.cancelled.is_set():
                raise ValueError("请求已取消")
            if name in WRITE or name.startswith("mcp__"):
                action = (name, json.dumps(args, ensure_ascii=False, sort_keys=True))
                if action in self.denied:
                    raise PermissionError("本轮用户已拒绝此操作，禁止重试")
            # 逐次确认由本轮生效权限决定。工作区内的修改仍要通过 prepare 和
            # commit 的路径、父目录及文件版本检查。第三方 MCP 不属于工作区文件。
            if name in WRITE:
                change = prepare(self.server.workspace, name, args)
                if self.manual:
                    decision = self.server.approvals.wait(self, event, change["preview"],
                                                          detail=write_approval_detail(name, args, change))
                    if not decision["allow"]:
                        self.denied.add(action)
                        raise PermissionError(approval_denial("写入操作", decision))
                result = commit(self.server.workspace, change, self.active.cancelled)
            elif name.startswith("mcp__"):
                _, binding = self.server.mcp.binding(name)
                if self.mode != "danger-full-access":
                    # MCP 确认窗按原生 mcp 块渲染工具名与 reason；入参 JSON 放进 reason 供用户判断。
                    decision = self.server.approvals.wait(self, event, json.dumps(args, ensure_ascii=False, indent=2),
                                                          detail={"toolName": name, "input": args,
                                                                  "reason": json.dumps(args, ensure_ascii=False)[:2000]})
                    if not decision["allow"]:
                        self.denied.add(action)
                        raise PermissionError(approval_denial("MCP 调用", decision))
                result = self.server.mcp.call(name, args, cancelled=self.active.cancelled, approved_worker=binding)
                if result.get("isError"):
                    event["state"] = "failed"
            elif name == "read_plugin_guide":
                from pathlib import Path
                result = (Path(__file__).parent/"cordis-plugin-guide.md").read_text()
            elif name == "delegate_tasks":
                result = self.delegate(args["tasks"], event["id"])
                if any("error" in part for part in result):
                    event["state"] = "failed"
            else:
                if self.manual and name == "inspect_shell":
                    decision = self.server.approvals.wait(self, event, args["command"],
                                                          detail={"toolName": name, "input": args})
                    if not decision["allow"]:
                        raise PermissionError(approval_denial("命令", decision))
                result = read(self.server.workspace, name, args, self.active.cancelled, self.prefs)
            if event["state"] == "running":
                event["state"] = "succeeded"
            content = compact(result)
        except Exception as exc:
            event["state"] = ("cancelled" if self.active.cancelled.is_set() else
                              "denied" if isinstance(exc, PermissionError) else "failed")
            message = (exc.message if isinstance(exc, ModelError) else str(exc) if isinstance(exc, (ValueError, PermissionError))
                       else "工具执行失败 · " + type(exc).__name__)
            content = compact({"error": message[:480]})
        event["ended"] = now()
        event["result"] = content[:2200] if name not in ("read_file", "search_files", "list_files") else (
            "已读取工作区数据" if event["state"] == "succeeded" else content[:500])
        if not self.depth:
            with self.budget.lock:
                self.budget.metrics["tool_duration"] += time.monotonic() - started
        self.emit(event)
        return content

    def delegate(self, tasks, call_id):
        if not 1 <= len(tasks) <= 8:
            raise ValueError("每组允许 1 到 8 项子任务")
        for task in tasks:
            if (not isinstance(task, dict) or not isinstance(task.get("task"), str)
                    or not 1 <= len(task["task"].strip()) <= 16000 or set(task) - {"role", "task", "model", "executor"}):
                raise ValueError("子任务参数无效")
        with self.budget.lock:
            if self.budget.spawned + len(tasks) > MAX_AGENTS:
                raise ValueError("本次任务的子代理数量已达上限")
            self.budget.spawned += len(tasks)
        limit = min(len(tasks), self.prefs.get("maxActiveSubagents", 8), self.prefs.get("maxParallelToolCalls", 10))
        with ThreadPoolExecutor(max_workers=limit) as pool:
            return list(pool.map(lambda t: self.child(t, call_id), tasks))

    def child(self, task, parent_call):
        from executors import choose
        acquired = self.budget.slots.acquire(blocking=False)
        child_id = uuid4().hex
        role = str(task.get("role") or "助理")[:100]
        event = {"kind": "tool", "step": self.step, "id": child_id, "parent": parent_call, "depth": self.depth + 1,
                 "name": "subagent", "role": role, "task": task["task"][:2000],
                 "summary": role + " · " + task["task"][:220], "started": now(), "state": "running"}
        child = None
        try:
            if not acquired:
                raise ValueError("并发子代理已满")
            bridge = getattr(self.active, "catalog_bridge", self.server.omlx)
            model = self.payload["model"]
            provider = getattr(self.active, "provider", None)
            if self.prefs.get("subagentModelSelectionEnabled"):
                routes = self.prefs.get("subagentAllowedModels") or []
                default = self.prefs.get("subagentDefaultModel") or routes[0]
                model = task.get("model") or default["model"]
                approved = next((m for m in routes if m["model"] == model), None)
                if not approved:
                    raise ValueError("未获准使用该子代理模型")
                provider = approved["provider"]
            elif task.get("model") and task["model"] != model:
                raise ValueError("子代理独立选模未开启")
            executor = task.get("executor", self.active.executor)
            selected = next((m for m in models_for(bridge,provider,model) if m["id"] == model and m["loaded"] and (not provider or m["provider"] == provider)), None)
            if not selected:
                raise ValueError("子代理模型未驻留")
            effort = self.payload.get("reasoning_effort")
            if effort not in selected["efforts"]:
                effort = selected.get("defaultEffort")
            params = {"requestId": child_id, "model": model, "effort": effort, "messages": [
                {"role": "system", "content": "You are an independent read-only specialist. Return concise findings and evidence to the parent. Role: " + role},
                {"role": "user", "content": task["task"]}]}
            if "max_tokens" in self.payload:
                params["maxOutputTokens"] = min(self.payload["max_tokens"], selected.get("maxOutputTokens", 65536))
            child, payload = bridge.begin(params, route=lambda m: choose(
                {"executor": executor, "provider": selected["provider"], "effort": effort}, m, [self.active.executor,"pi"]),
                **({"provider": selected["provider"]} if hasattr(bridge, "for_account") else {}))
            child.catalog_bridge = bridge
            if getattr(self.active, "runtime_context", None):
                from native import runtime_context
                child.runtime_context = runtime_context(self.server, child_id, "read-only")
            self.active.add_child(child)
            event.update(executor=child.executor, model=model)
            self.emit(dict(event))
            Agent(self.server, child, child_id, payload, "read-only", self.prefs, self.emit, parent=self, parent_call=child_id)
            answer = []
            completed = False
            for frame in dispatch(self.server.omlx, child_id, child, payload):
                if frame["kind"] == "text":
                    answer.append(frame["text"])
                elif frame["kind"] == "error":
                    raise ValueError(frame["message"])
                elif frame["kind"] == "done":
                    completed = True
            if not completed or not answer:
                raise ValueError("子代理未完成")
            result = {"role": role, "answer": "".join(answer)[:12000]}
            event["state"] = "succeeded"
        except Exception as exc:
            event["state"] = "cancelled" if self.active.cancelled.is_set() else "failed"
            result = {"role": role, "error": exc.message if isinstance(exc, ModelError) else
                      str(exc)[:300] if isinstance(exc, ValueError) else "子代理未完成"}
        finally:
            if child:
                self.server.omlx.finish(child_id, child)
                self.active.remove_child(child)
            if acquired:
                self.budget.slots.release()
        event.update(ended=now(), result=compact(result, 2400))
        self.emit(event)
        return result


def dispatch(bridge, request_id, active, payload):
    from executors import pi_stream
    from native import native_stream
    runner = {"natsum": None, "pi": pi_stream}.get(active.executor, native_stream)
    if runner:
        return runner(bridge, request_id, active, payload)
    return bridge.stream(request_id, active, payload)


def agent_stream(server, request_id, active, payload, mode, prefs, *, team_enabled=True, team_guard=None):
    events = queue.Queue()

    def run():
        folder=None
        try:
            from native_attachments import materialize
            request,folder=materialize(active,payload)
            agent = Agent(server, active, request_id, request, mode, prefs, events.put, team_enabled=team_enabled, team_guard=team_guard)
            for event in dispatch(server.omlx, request_id, active, request):
                native_runtime = bool(getattr(active, "runtime_context", None))
                if event["kind"] == "usage" and not native_runtime:
                    continue  # Host-scheduled loops already recorded this operation.
                if event["kind"] == "done" and not native_runtime:
                    events.put({"kind": "usage", "scope": "turn", "usage": agent.budget.snapshot()})
                events.put(event)
        except Exception as exc:
            # 记录实际异常类别与堆栈；不能让适配错误只剩一个无法排查的“未完成”。
            import logging
            logging.getLogger("natsum.tools").exception("Kernel dispatch failed")
            events.put({"kind": "error", "message": exc.message if isinstance(exc, ModelError) else "工具任务未完成"})
        finally:
            try:
                if folder:folder.cleanup()
            finally:events.put(None)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    completed = False
    try:
        while True:
            try:
                event = events.get(timeout=3)
            except queue.Empty:
                yield {"kind": "heartbeat"}
                continue
            if event is None:
                break
            if event["kind"] in ("done", "error"):
                completed = True
            yield event
    finally:
        if not completed:
            active.cancel()
        worker.join(timeout=2)
        server.omlx.finish(request_id, active)
