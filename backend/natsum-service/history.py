"""Private Natsum history. The HTTP caller never chooses a root or database."""
from __future__ import annotations

import json
import os
import selectors
import subprocess
import threading
from pathlib import Path
from uuid import uuid4

from omlx import ModelError


class LocalWorker:
    def __init__(self, name, worker, *args, env=None):
        self.name = name
        self.lock = threading.Lock()
        self.process = subprocess.Popen(
            ["node", str(worker), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, encoding="utf-8", bufsize=1, env=env)

    def close(self):
        with self.lock:
            if self.process.stdin:
                self.process.stdin.close()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                self.process.wait(timeout=3)
            self.process.stdout.close()

    def exchange(self, request):
        key = request["id"]
        with self.lock:
            try:
                if self.process.poll() is not None:
                    raise OSError("Natsum worker exited")
                self.process.stdin.write(json.dumps(request, ensure_ascii=True) + "\n")
                self.process.stdin.flush()
                with selectors.DefaultSelector() as selector:
                    selector.register(self.process.stdout, selectors.EVENT_READ)
                    if not selector.select(18):
                        self.process.terminate()
                        raise OSError("Natsum worker timeout")
                result = json.loads(self.process.stdout.readline())
                if not isinstance(result, dict) or result.get("id") != key:
                    raise ValueError("Natsum response mismatch")
            except (OSError, ValueError) as exc:
                raise ModelError(503, "worker_unavailable", "本地" + self.name + "进程不可用") from exc
        if not result.get("ok"):
            code = result.get("error", {}).get("code", "history_error")
            if self.name == "本地功能":
                raise ModelError(400, code, str(result.get("error", {}).get("message", "本地功能未完成"))[:300])
            if self.name == "工作流":
                raise ModelError(409 if "CONFLICT" in code else 400, code, "工作流请求失败 · " + code)
            op = request["op"]
            if "CONFLICT" in code:
                raise ModelError(409, code, "设置已在其它窗口更新，请刷新" if op == "preferences" else "会话已在其它窗口更新，请重新打开")
            raise ModelError(400, code, "会话不存在或数据格式无效")
        return result["value"]


class History(LocalWorker):
    def __init__(self, filename: str, workspace: str, frontend: str | None):
        path = Path(filename).expanduser().resolve()
        for root in (workspace, frontend):
            if root and path.is_relative_to(Path(root)):
                raise ValueError("History database must be outside the workspace and web assets")
        self.root = workspace
        self.filename = str(path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        os.close(descriptor)
        if path.stat().st_mode & 0o077:
            raise ValueError("History database must be private to the current user")
        worker = Path(__file__).resolve().parents[1] / "natsum-core/src/history-jsonl.mjs"
        super().__init__("会话存储", worker, str(path))
        try:
            self.call({"op": "list", "limit": 1})
        except Exception:
            self.close()
            raise

    def call(self, params: dict):
        allowed = {"purge":{"sessionId","expectedTurnCount","expectedUpdatedAt"},"appUsage":{"range","timeZone","scope"},"usage":set(), "search": {"query", "limit", "offset"}, "preferences": {"patch", "expectedRevision", "clearFields"}, "list": {"limit", "offset"}, "load": {"sessionId"},
                   "append": {"sessionId", "turn", "expectedTurnCount"}, "title":{"sessionId","title","source","firstTurnId"}, "sessionPreset":{"sessionId","value"}, "sessionPresetLock":{"sessionId","value"}, "sessionTeam": {"sessionId","enabled"}}
        op = params.get("op")
        if not isinstance(op, str) or op not in allowed or set(params) - {"op"} - allowed[op]:
            raise ModelError(400, "invalid_request", "不支持此会话操作或参数")
        key = str(uuid4())
        request = {**params, "workspace": self.root, "id": key}
        return self.exchange(request)
