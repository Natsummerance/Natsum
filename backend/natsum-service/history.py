"""Private Natsum history. The HTTP caller never chooses a root or database."""
from __future__ import annotations

import json
import os
import selectors
import subprocess
import sys
import threading
from pathlib import Path
from uuid import uuid4

from omlx import ModelError


class LocalWorker:
    def __init__(self, name, worker, *args, env=None):
        self.name = name
        self.worker = worker
        self.args = args
        self.env = env
        self.lock = threading.Lock()
        self.stopped = False
        self.process = self._spawn()

    def _node_executable(self):
        # The app-owned service inherits launchd's PATH, which has no node; the
        # application bundles node beside its portable python. Prefer an explicit
        # override, then the bundled binary, then PATH for developer launches.
        override = os.environ.get("NATSUM_NODE")
        if override:
            return override
        candidate = Path(sys.executable).resolve().parent.parent.parent / "bin" / "node"
        if candidate.is_file():
            return str(candidate)
        return "node"

    def _spawn(self):
        return subprocess.Popen(
            [self._node_executable(), str(self.worker), *self.args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, encoding="utf-8", bufsize=1, env=self.env)

    def _respawn(self):
        """Restart a dead or wedged worker. All state lives in the store, never here."""
        try:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(timeout=3)
        except Exception:
            pass
        try:
            self.process.stdout.close()
        except Exception:
            pass
        self.process = self._spawn()

    def close(self):
        with self.lock:
            self.stopped = True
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
            for attempt in (0, 1):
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
                    break
                except (OSError, ValueError) as exc:
                    # A wedged or dead worker used to fail every later call forever.
                    # Operations are idempotent per event id, so retry once on a fresh one.
                    if attempt or self.stopped:
                        raise ModelError(503, "worker_unavailable", "本地" + self.name + "进程不可用") from exc
                    self._respawn()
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

    def objectives(self,sid,*,value=None):
        # Internal mode owner only. No unvalidated goal/permission writes by RPC.
        return self.exchange({'op':'sessionObjectives','workspace':self.root,'id':str(uuid4()),
                              'sessionId':sid,**({'value':value} if value is not None else {})})

    def mode_state(self, sid):
        return self.exchange(dict(op='sessionModeState', id=str(uuid4()), workspace=self.root, sessionId=sid))

    def bind_session_permission(self, sid, revision, permission):
        return self.exchange(dict(op='bindSessionPermission', id=str(uuid4()), workspace=self.root,
                                  sessionId=sid, revision=revision, permission=permission))

    def save_mode_state(self, sid, value, changes):
        return self.exchange(dict(op='saveModeState', id=str(uuid4()), workspace=self.root,
                                  sessionId=sid, value=value, changes=changes))

    def exit_plan_read_only(self, sid, activation, value):
        # Session-local only. Persist both changes together, never a global preset.
        return self.exchange(dict(op='exitPlanReadOnly', id=str(uuid4()), workspace=self.root,
                                  sessionId=sid, activation=activation, value=value))

    def fork(self, parent, turn, child):
        return self.exchange({'op':'fork','workspace':self.root,'id':str(uuid4()),
                              'parent':parent,'turnId':turn,'sessionId':child})

    def call(self, params: dict, *, hidden=()):
        allowed = {"purge":{"sessionId","expectedTurnCount","expectedUpdatedAt"},"appUsage":{"range","timeZone","scope"},"usageSnapshot":{"range","timeZone","scope"},"usage":set(), "search": {"query", "limit", "offset"}, "preferences": {"patch", "expectedRevision", "clearFields"}, "list": {"limit", "offset"}, "load": {"sessionId"},
                   "append": {"sessionId", "turn", "expectedTurnCount"}, "title":{"sessionId","title","source","firstTurnId"}, "sessionPreset":{"sessionId","value"}, "sessionPresetLock":{"sessionId","value"}, "sessionTeam": {"sessionId","enabled"},
                   "sessionPermission":{"sessionId","value"}}
        op = params.get("op")
        if not isinstance(op, str) or op not in allowed or set(params) - {"op"} - allowed[op]:
            raise ModelError(400, "invalid_request", "不支持此会话操作或参数")
        key = str(uuid4())
        request = {**params, "workspace": self.root, "id": key}
        if op=='search' and hidden:request['hiddenSessionIds']=list(hidden)
        return self.exchange(request)
