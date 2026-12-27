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
from kernel_modes import permission_modes
from routing import KERNELS, task_kind, task_requirements, requests_team, preference, model_choice
from native import WORKERS, installed

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from design.router import Candidate, Request, select

PI = ROOT / "backend/natsum-pi/dist/main.mjs"


def capabilities(key):
    if key=="natsum": key="pi"
    if key not in KERNELS:return {}
    path=ROOT/"backend"/("natsum-"+key)/"capabilities.json"
    try:return json.loads(path.read_text())
    except (OSError,ValueError):return {}

def catalog():
    return [{"id": "pi", "name": "Pi · Agent Loop", "ready": installed("pi"),"capabilities":capabilities("pi")},
            *[{"id": key, "name": value[0], "ready": installed(key), "installable": kernel_install.available(key),"capabilities":capabilities(key)} for key, value in WORKERS.items() if key != "pi"]]


def preset_capabilities(caps, preset):
    return {**caps, **caps.get("presetCapabilities",{}).get(preset,{})}


def _eligible(caps, preset, requirements):
    active = preset_capabilities(caps, preset)
    # 能力布尔值不能代替原生模式绑定。个人规则、模型决定和最终分派共用此过滤器。
    bindings = permission_modes(active)
    if "nativePlan" in requirements and "plan" not in bindings:
        return False
    return all((key.removeprefix("permission:") in bindings if key.startswith("permission:") else active.get(key) is True)
               for key in requirements)


def route_task(params, model, task, preferences, messages, bridge, *, modes=None):
    # Resolve the saved DSH preset only after the task has a real executor.
    # It constrains the DSH candidate without forcing every auto turn onto DSH.
    preset = task.get("routingPreset", task.get("preset", "standard"))
    requirements = list(task.get("requirements", ()))
    if task.get("planActive"):requirements.append("nativePlan")
    if task.get("permission") is not None:
        requirements.append("permission:" + task["permission"])
    if (params.get("executor", "auto") in ("auto", "model") and task.get("teamEnabled")
            and not task.get("controlOnly") and requests_team(messages)):
        requirements.append("teams")
    selected = route_for(params, model, task["kind"], preferences, messages, bridge,
                         requirements, preset=preset, control_only=task.get("controlOnly") is True)
    # Do not start a session with stale authority if a second window narrowed
    # permissions or switched plans while the selector was thinking.
    if modes is not None and task.get("sessionId") and "modeRevision" in task:
        modes.queue_plan(task["sessionId"],expected_revision=task["modeRevision"])
    if "routingPreset" in task:
        task["preset"] = preset if selected=="dsh" else "standard"
    if task.get("teamEnabled") and params.get("executor","auto") in ("auto","model"):
        # The menu can list team-capable candidates while this individual
        # turn lands on Pi or a DSH preset without native teams.
        caps=preset_capabilities(capabilities(selected),task.get("preset","standard"))
        task["teamEnabled"]=caps.get("teams") is True
    return selected


def route_for(params, model, task, preferences, messages=(), bridge=None, requirements=(), *,
              preset="standard", control_only=False):
    original_task = task
    task = task_kind(task,messages)
    requirements = task_requirements(task,requirements)
    selected = params.get("executor","auto")
    if selected not in (*KERNELS,"model","auto","natsum"):
        raise ModelError(400,"invalid_route","执行器无效")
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
    rows=catalog()
    # A previously installed optional CLI can disappear. Only the user's
    # explicit kernel preparation request may acquire it, never a route.
    if selected in KERNELS:
        row=next((row for row in rows if row["id"]==selected),None)
        if not row or not row["ready"]:
            if manual:raise ModelError(409,"route_unavailable","所选内核尚未就绪")
            selected="auto"
        elif not _eligible(row["capabilities"],preset,requirements):
            if manual:
                raise ModelError(409,"unsupported_capability","所选内核尚未适配本次任务需要的功能")
            selected="auto"
    if control_only and selected=="model":selected="auto"
    objective=preferences.get("routingObjective","quality")
    order=preference(model,task,objective)
    if selected == "model":
        # Verify model, effort and all capabilities *before* sending user text.
        choose({**params,"executor":"auto"},model,order,requirements,preset=preset,rows=rows)
        candidates=[{**e,"capabilities":preset_capabilities(e["capabilities"],preset)}
                    for e in rows if e["ready"] and _eligible(e["capabilities"],preset,requirements)]
        if bridge is None: raise ModelError(409,"routing_unavailable","模型路由服务未连接")
        effort=params.get("effort")
        peer=bridge.route_bridge(model,effort) if hasattr(bridge,"route_bridge") else bridge
        selected=model_choice(peer,model,messages,effort,candidates,task,objective=objective)
        # A model decision can take time. Recheck readiness before committing it.
        rows=catalog()
    return choose({**params,"executor":selected},model,order,requirements,preset=preset,rows=rows)


def choose(params, model, preference,requirements=(), *, preset="standard",rows=None):
    executor = params.get("executor", "auto")
    provider = params.get("provider",model["provider"])
    if not isinstance(executor, str) or not executor or not isinstance(provider, str) or not provider:
        raise ModelError(400, "invalid_route", "执行器或供应商无效")
    family, key = model["provider"], model["id"]
    if rows is None:rows=catalog()
    candidates = [Candidate(x["id"], frozenset({(family, key)}), frozenset({"text"}),
                            frozenset(), x["ready"], False,
                            frozenset((family, key, e) for e in model["efforts"])) for x in rows if _eligible(x["capabilities"],preset,requirements)]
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
