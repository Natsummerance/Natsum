"""Single prompt for each route, against an isolated local QA server only."""
import http.client
import json
from pathlib import Path
import re
import sys
import time
import uuid

HOST = "127.0.0.1"
PORT = 5197
MODEL = "Qwen4-35B-A3B-SC117-UD-Q8_K_XL"
OUT = Path(__file__).resolve().parents[1] / "reports/qwen4-browser/executors.json"
ROUTES = ("zcode", "pi", "loop", "codex", "claude", "dsh", "opencode")


def post(path, params=None):
    conn = http.client.HTTPConnection(HOST, PORT, timeout=95)
    conn.request("POST", "/natsum-files/v1/" + path, json.dumps(params or {}).encode(),
                 {"Origin": f"http://{HOST}:{PORT}", "Content-Type": "application/json"})
    return conn.getresponse()


def check(route):
    started = time.monotonic()
    result = {"ok": False, "model": MODEL, "effort": "xhigh"}
    try:
        with post("natsum/chat", {"model": MODEL, "requestId": str(uuid.uuid4()), "provider": "oMLX",
                  "executor": route, "effort": "xhigh", "maxOutputTokens": 512,
                  "messages": [{"role": "user", "content": "只回复阿拉伯数字。19 + 12 等于多少？"}]}) as response:
            result.update(status=response.status, executor=response.getheader("X-Natsum-Executor"))
            if response.status != 200:
                result["error"] = json.load(response).get("error", {}).get("message")
                return result
            answer = ""
            for line in response:
                frame = json.loads(line)
                if frame["kind"] == "text":
                    answer += frame["text"]
                if frame["kind"] == "usage":
                    result["usage"] = {k:v for k,v in frame["usage"].items() if type(v) in (int,float)}
                if frame["kind"] == "error":
                    result["error"] = frame["message"][:140]
                if frame["kind"] == "done":
                    result["answerCorrect"] = answer.strip() == "31"
                    result["ok"] = result["executor"] == route and result["answerCorrect"] and "error" not in result
    except (ValueError, OSError, http.client.HTTPException) as exc:
        result["error"] = type(exc).__name__
    finally:
        result["elapsedSeconds"] = round(time.monotonic() - started, 3)
    return result


if __name__ == "__main__":
    routes = sys.argv[1:] or ROUTES
    assert all(r in ROUTES for r in routes)
    info = json.load(post("workspace/info"))["value"]
    assert re.search(r"/natsum-e2e\.[a-zA-Z0-9]+$", info["root"])
    models = json.load(post("natsum/models"))["value"]["models"]
    assert [m["id"] for m in models if m["loaded"]] == [MODEL]
    OUT.parent.mkdir(exist_ok=True, parents=True)
    results = json.loads(OUT.read_text()) if OUT.is_file() else {}
    for route in routes:
        results[route] = check(route)
        print(route, results[route], flush=True)
        OUT.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n")
    sys.exit(int(any(not results[k]["ok"] for k in routes)))
