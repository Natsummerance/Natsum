"""Provider and capability callbacks for a single upstream Pi agent loop."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from host_platform import node_executable
import subprocess
import host_process
import threading
import time

from omlx import ModelError
from tool_wire import CHAT, Round, request_stream, with_tools

READ_BATCH = frozenset(("read_file", "list_files", "search_files"))
MAX_FRAME = 48 * 1024 * 1024


def run_pi_tools(entry, bridge, active, payload):
    """Pi schedules subsequent model/tool requests. The host enforces the binding for each call."""
    agent = active.agent
    proc = host_process.spawn([node_executable(), str(entry)], cwd=entry.parent,
                            env={"LANG": "en_US.UTF-8"}, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
    stopped = threading.Event()
    write_lock = threading.Lock()
    pool = ThreadPoolExecutor(max_workers=max(1, min(10, agent.prefs.get("maxParallelToolCalls", 10))))
    # Snapshot of the last real model response. Pi cannot supply a tool name/argument pair of its own.
    pending = {}
    completed = False

    def send(value):
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode() + b"\n"
        if len(raw) > MAX_FRAME:
            raise ValueError("Pi 单次数据超过上限")
        with write_lock:
            proc.stdin.write(raw)
            proc.stdin.flush()

    def stop():
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def watch():
        deadline = time.monotonic() + 1800
        while not stopped.wait(0.1):
            if active.cancelled.is_set() or time.monotonic() >= deadline:
                active.cancel()
                stop()
                return

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()

    def execute(rpc_id, call):
        try:
            if active.cancelled.is_set():
                raise ModelError(409, "cancelled", "已取消")
            result = agent.execute(call)
            send({"id": rpc_id, "result": {"text": result}})
        except (ValueError, OSError, ModelError, TypeError):
            active.cancel()

    try:
        send({"kind": "begin_agent", "payload": payload, "tools": agent.functions})
        while not active.cancelled.is_set():
            line = proc.stdout.readline(MAX_FRAME + 1)
            if not line or len(line) > MAX_FRAME:
                raise ValueError("Pi 子进程返回无效数据")
            packet = json.loads(line)
            kind = packet.get("kind")
            if kind == "done":
                if agent.step == 0:
                    raise ValueError("Pi 尚未请求模型")
                completed = True
                yield {"kind": "done"}
                return
            if kind == "error":
                raise ValueError(str(packet.get("message") or "Pi 未完成")[:480])
            rpc_id = packet["id"]
            if not isinstance(rpc_id, int) or rpc_id <= 0:
                raise ValueError("Pi 请求编号无效")
            if kind == "execute":
                call = pending.pop(packet.get("callId"), None)
                if not call or packet.get("name") != call["name"]:
                    raise ValueError("工具请求与上一步模型响应不一致")
                if call["name"] in READ_BATCH:
                    pool.submit(execute, rpc_id, call)
                else:
                    execute(rpc_id, call)
                continue
            if kind != "model":
                raise ValueError("未知的 Pi 请求")
            updates = packet["updates"]
            if (not isinstance(updates, list) or (agent.step == 0 and updates) or
                    any(not isinstance(row, dict) or row.get("role") not in ("assistant", "tool") for row in updates)):
                raise ValueError("Pi 模型上下文无效")

            agent.begin_step()
            wire = with_tools(CHAT, {**payload, "messages": [*payload["messages"], *updates]}, agent.functions)
            turn = Round(CHAT)
            # Relay deltas immediately to the UI; only one provider call is made for this Pi turn.
            yield from request_stream(bridge, active, wire, turn)
            calls = turn.calls()
            agent.record_usage(turn.usage)
            if calls:
                agent.allow_next_tool_step()
            pending = {call["id"]: call for call in calls}
            send({"id": rpc_id, "result": {"text": turn.text, "thinking": turn.thinking,
                  "calls": calls, "usage": turn.usage}})
        raise ModelError(409, "cancelled", "已取消")
    except (ModelError, ValueError, TypeError, KeyError, OSError) as exc:
        yield {"kind": "error", "message": "请求已取消" if active.cancelled.is_set() else str(exc)[:600]}
    finally:
        stopped.set()
        if not completed:
            active.cancel()
        stop()
        proc.stdin.close()
        proc.stdout.close()
        pool.shutdown(wait=True, cancel_futures=True)
        watcher.join(timeout=2)

