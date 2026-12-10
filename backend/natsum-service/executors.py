"""Route only to independently available Natsum executors, keeping model I/O in oMLX."""
from __future__ import annotations

import json
import selectors
import subprocess
import sys
import shutil
import threading
from pathlib import Path

from omlx import ModelError
import kernel_install
from routing import task_kind, preference, model_choice
from native import WORKERS, installed

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from design.router import Candidate, Request, select

PI = ROOT / "backend/natsum-pi/dist/main.mjs"


def capabilities(key):
    path=ROOT/"backend"/("natsum-"+key)/"capabilities.json"
    try:return json.loads(path.read_text())
    except (OSError,ValueError):return {}

def catalog():
    return [{"id": "pi", "name": "Pi · Agent Loop", "ready": installed("pi"),"capabilities":capabilities("pi")},
            *[{"id": key, "name": value[0], "ready": installed(key), "installable": kernel_install.available(key),"capabilities":capabilities(key)} for key, value in WORKERS.items() if key != "pi"]]


def route_for(params, model, task, preferences, messages=(), bridge=None, requirements=()):
    original_task = task
    task = task_kind(task,messages)
    selected = params.get("executor","auto")
    manual = selected not in ("auto","model")
    if selected == "auto":
        for wanted in dict.fromkeys((task,original_task)):
            rule = next((r for r in preferences.get("routeRules", [])
                         if (r["provider"],r["model"],r["task"]) == (model["provider"],model["id"],wanted)),None)
            if rule:
                selected=rule["executor"]
                break
    # Old direct-service pins now use the native Pi loop.
    if selected == "natsum": selected = "pi"
    if selected not in ("auto","model") and any(not capabilities(selected).get(key) for key in requirements):
        if manual:
            raise ModelError(409,"unsupported_capability","所选内核尚未适配本次任务需要的功能")
        selected="auto"
    if selected == "model":
        if bridge is None: raise ModelError(409,"routing_unavailable","模型路由服务未连接")
        selected=model_choice(bridge,model,messages,params.get("effort"),[e for e in catalog() if all(e["capabilities"].get(key) for key in requirements)],task)
    order=preference(model,task,preferences.get("routingObjective","quality"))
    return choose({**params,"executor":selected},model,order,requirements)


def choose(params, model, preference,requirements=()):
    executor = params.get("executor", "auto")
    provider = params.get("provider") or model["provider"]
    if not isinstance(executor, str) or not isinstance(provider, str):
        raise ModelError(400, "invalid_route", "执行器或供应商无效")
    if kernel_install.available(executor) and not installed(executor):
        kernel_install.prepare(executor)
    family, key = model["provider"], model["id"]
    candidates = [Candidate(x["id"], frozenset({(family, key)}), frozenset({"text"}),
                            frozenset(), x["ready"], False,
                            frozenset((family, key, e) for e in model["efforts"])) for x in catalog() if all(x["capabilities"].get(key) for key in requirements)]
    request = Request(provider, key, frozenset({"text"}), frozenset(),
                      executor=None if executor == "auto" else executor, effort=params.get("effort"))
    chosen, _ = select(request, candidates, preference)
    if not chosen:
        raise ModelError(409, "route_unavailable", "此模型、档位和执行器组合不可用")
    return chosen


def pi_stream(bridge, request_id, active, payload):
    """Run Pi in a per-turn process. Only the host receives model credentials."""
    if getattr(active, "runtime_context", None) is not None:
        from native import native_stream
        yield from native_stream(bridge, request_id, active, payload)
        return
    if getattr(active, "agent", None) is not None:
        from pi_tools import run_pi_tools
        yield from run_pi_tools(PI, bridge, active, payload)
        return
    proc = None
    feeder = None
    try:
        proc = subprocess.Popen([shutil.which("node") or "node", str(PI)], cwd=PI.parent, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, bufsize=0, env={"LANG": "en_US.UTF-8"})
        def send(value):
            message = memoryview((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))
            while message:
                written = proc.stdin.write(message)
                if not written:
                    raise BrokenPipeError()
                message = message[written:]

        send(payload)
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ)
            if not selector.select(8):
                raise ValueError("Pi startup timeout")
        # A buffered reader is important for large prompts on the JSON-lines pipe.
        from io import BufferedReader
        reader = BufferedReader(proc.stdout)
        first = json.loads(reader.readline(16 * 1024 * 1024))
        if first.get("kind") != "request" or first.get("payload") != payload:
            raise ValueError("Pi request failed validation")

        def feed():
            try:
                for event in bridge.stream(request_id, active, payload):
                    send(event)
            except (ValueError, OSError):
                active.cancel()
            finally:
                proc.stdin.close()

        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
        for raw in reader:
            frame = json.loads(raw)
            if frame.get("kind") not in {"text", "reasoning", "usage", "done", "error"}:
                raise ValueError("Unknown Pi response")
            yield frame
            if frame["kind"] in ("done", "error"):
                return
        raise ValueError("Pi stream closed early")
    except (OSError, TypeError, ValueError, AttributeError):
        yield {"kind": "error", "message": "Pi 原生循环没有正常结束，未重发请求"}
    finally:
        if feeder is not None and feeder.is_alive():
            active.cancel()
            feeder.join(timeout=1)
        if proc:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            proc.stdin.close()
            proc.stdout.close()
