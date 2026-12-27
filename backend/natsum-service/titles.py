"""Generate first-turn titles through the existing local 9B broker only."""
import http.client
import json
import queue
import socket
import threading

from auxiliary import auxiliary_config, ensure_broker
from local_services import connection


class Titles:
    def __init__(self, server, suggest=None):
        self.server = server
        self.closed = threading.Event()
        self.lock = threading.Lock()
        self.requested = set()
        self.jobs = queue.Queue()
        self.connection = None
        self.suggest = suggest or self._suggest
        self.custom_suggest = suggest is not None
        self.thread = threading.Thread(target=self._work, name="natsum-local-titles", daemon=True)
        self.thread.start()

    def queue(self, session_id, turn, model_bridge=None):
        if self.closed.is_set() or turn.get("state") != "completedSuccess" or not turn.get("text", "").strip(): return
        step = turn.get("workflowStep")
        if isinstance(step,dict) and step.get('name') and (step.get('launch') or step.get('actorId')):return
        native=getattr(self.server,'native_services',None)
        if native is not None:
            if native.has_native_title_owner(session_id):
                # Its original session_title request already uses the same 9B
                # endpoint. Mirror the committed kernel fact, without another
                # model call competing to generate the same title.
                native.mirror_native_title(session_id)
                return
        with self.lock:
            if session_id in self.requested: return
            self.requested.add(session_id)
        # Called only after the run and history transaction has committed.
        # 工作区记忆以 reference 段拼进首条用户消息；标题只应概括用户正文，
        # 故截掉记忆注入块，避免 9B 选中记忆句做标题。
        text = turn["text"][:4096]
        marker = "工作区记忆已启用"
        cut = text.find(marker)
        if cut > 0 and len(text[:cut].strip()) >= 2: text = text[:cut].strip()
        self.jobs.put((session_id, turn["id"], text, model_bridge if turn.get("provider")=="DeekSuck" else None))

    def _suggest(self, text, model_bridge=None):
        if model_bridge is not None and hasattr(model_bridge, "account"):
            row = model_bridge.account._get(model_bridge.token)
            if row is None: return None
            result, _ = model_bridge.account._request("POST", "/api/harness/auxiliary/title", {"text": text}, site_cookie=row["site_cookie"], csrf=row["csrf"])
            title = result.get("title")
            if result.get("model") != auxiliary_config()["model_id"] or not isinstance(title, str) or not 2 <= len(title.strip()) <= 48: return None
            return title.strip()
        cfg = auxiliary_config()
        target = ensure_broker(cfg)
        client = connection(target, timeout=cfg.get("title_timeout_seconds", 60) + 10)
        with self.lock:
            if self.closed.is_set(): return None
            self.connection = client
        try:
            client.request("POST", target["prefix"] + "/v1/auxiliary/title", json.dumps({"text": text}, ensure_ascii=False).encode(), {"Content-Type": "application/json"})
            response = client.getresponse(); raw = response.read(65537)
            if response.status != 200 or len(raw) > 65536: return None
            result = json.loads(raw)
            title = result.get("title")
            if result.get("model") != cfg["model_id"] or not isinstance(title, str) or not 2 <= len(title.strip()) <= 48: return None
            return title.strip()
        finally:
            client.close()
            with self.lock:
                if self.connection is client: self.connection = None

    def _work(self):
        while not self.closed.is_set():
            item = self.jobs.get()
            if item is None: return
            session_id, first_id, text, model_bridge = item
            try:
                prior = self.server.history.call({"op": "load", "sessionId": session_id})["turns"]
                if not prior or prior[0]["id"] != first_id: continue
                title = self.suggest(text) if self.custom_suggest else self._suggest(text, model_bridge)
                if not title or self.closed.is_set(): continue
                result = self.server.history.call({"op": "title", "sessionId": session_id, "title": title, "source": "generated", "firstTurnId": first_id})
                runs = self.server.runs
                if result["updated"] and runs is not None:
                    with runs.lock:
                        runs.history_revision += 1
                        runs.lock.notify_all()
            except Exception:
                # No automatic retry with the chat model and no generated label
                # is written unless the 9B result has actually committed.
                continue

    def close(self):
        self.closed.set(); self.jobs.put(None)
        with self.lock:
            client = self.connection
        if client is not None:
            try:
                if client.sock is not None: client.sock.shutdown(socket.SHUT_RDWR)
            except OSError: pass
            client.close()
        self.thread.join(timeout=1)
