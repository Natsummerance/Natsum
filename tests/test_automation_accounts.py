"""Real Gloom scheduler/services/SQLite with synthetic accounts and HTTP responses."""
from contextlib import closing
import http.server
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/natsum-service"))
from local_features import LocalFeatures
from omlx import ModelError


def account(user, letter, origin="https://synthetic.invalid"):
    return {"userId": user, "origin": origin, "cookie": "natsum_deeksuck_session=" + letter * 43}


class Peer(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_): pass

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        action = self.path.rsplit("/", 1)[-1]
        cookie = self.headers.get("Cookie")
        self.server.calls.append((action, cookie, payload))
        if action == "models":
            value = {"models": [{"id": "shared-id", "provider": "oMLX", "loaded": self.server.local_loaded, "efforts": [], "defaultEffort": None}]}
            if cookie in self.server.cookies:
                value["models"].append({"id": "shared-id", "provider": "DeekSuck", "loaded": True, "efforts": [], "defaultEffort": None})
        elif action == "modes": value = {"revision": 1}
        elif action == "history": value = {"sessions": [], "turns": []}
        elif action == "chat":
            if payload["provider"] == "DeekSuck" and cookie not in self.server.cookies:
                self.send_response(401); self.end_headers(); return
            self.server.chats.append((cookie, payload))
            raw = b'{"kind":"text","text":"synthetic automation result"}\n{"kind":"done"}\n'
            self.send_response(200); self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("X-Natsum-Executor", "pi"); self.send_header("X-Natsum-Run-Owner", "server")
            self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw); return
        else: value = {}
        raw = json.dumps({"value": value}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)


class AutomationAccounts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="natsum-automation-accounts-")
        self.root = Path(self.temp.name); self.work = self.root / "work"; self.work.mkdir()
        self.a, self.b, self.rotated = account(101, "A"), account(202, "B"), account(101, "C")
        self.current = self.a
        self.peer = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Peer)
        self.peer.calls, self.peer.chats = [], []
        self.peer.local_loaded = True
        self.peer.cookies = {a["cookie"] for a in (self.a, self.b, self.rotated)}
        self.thread = threading.Thread(target=self.peer.serve_forever, daemon=True); self.thread.start()
        self.worker = LocalFeatures(str(self.work), str(self.root / "state"),
                                    f"http://127.0.0.1:{self.peer.server_port}", lambda: self.current)

    def tearDown(self):
        self.worker.close(); self.peer.shutdown(); self.peer.server_close(); self.thread.join()
        self.temp.cleanup()

    def call(self, method, params=None):
        return self.worker.call({"service": "automation", "method": method, "args": [] if params is None else [params]})

    def create(self, title="synthetic account task", selection=True):
        return self.call("createAutomation", {"title": title, "prompt": "Return a synthetic task result.",
                         "cronExpr": "0 0 * * *", "recurring": False, "relativeDelayMinutes": 60,
                         **({"modelSelection": {"providerId": "DeekSuck", "modelId": "shared-id"}} if selection else {})})

    def switch(self, value):
        self.current = value; self.worker.refresh_account()

    def wait_run(self, automation_id, *, trigger="manual", outcome="succeeded", timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            runs = self.call("listAutomationRuns", {"automationId": automation_id})
            row = next((r for r in runs if r["trigger"] == trigger and r.get("outcome") == outcome), None)
            if row: return row
            time.sleep(.05)
        self.fail((trigger, outcome, runs))

    def assert_no_credentials_on_disk(self):
        secrets = [b"natsum_deeksuck_session=", *(a["cookie"].encode() for a in (self.a, self.b, self.rotated))]
        for path in self.root.rglob("*"):
            if path.is_file():
                raw = path.read_bytes()
                self.assertFalse(any(secret in raw for secret in secrets), str(path.relative_to(self.root)))

    def test_actual_return_types_update_and_owner_cookie(self):
        created = self.create(); self.assertIsInstance(created, dict)
        automation_id = created["automationId"]
        listed = self.call("listAutomations"); self.assertIsInstance(listed, list)
        self.assertEqual([x["automationId"] for x in listed], [automation_id])
        updated = self.call("updateAutomation", {"automationId": automation_id, "title": "updated synthetic"})
        self.assertEqual(updated["title"], "updated synthetic")
        self.assertIsNone(self.call("updateAutomation", {"automationId": "missing", "title": "unused"}))
        self.assertEqual(self.call("runAutomationNow", {"automationId": automation_id}), {"status": "queued"})
        self.wait_run(automation_id)
        self.assertEqual(len(self.peer.chats), 1)
        cookie, payload = self.peer.chats[0]
        self.assertEqual(cookie, self.a["cookie"]); self.assertEqual(payload["provider"], "DeekSuck")
        self.assert_no_credentials_on_disk()

    def test_account_switch_logout_and_run_history_cannot_borrow_owner(self):
        created = self.create(); aid = created["automationId"]
        self.call("runAutomationNow", {"automationId": aid}); first_run = self.wait_run(aid)
        self.switch(self.b)
        self.assertEqual(self.call("listAllAutomations"), [])
        for method, params in [
            ("updateAutomation", {"automationId": aid, "title": "cross-account"}),
            ("deleteAutomation", {"automationId": aid}), ("setAutomationEnabled", {"automationId": aid, "enabled": False}),
            ("runAutomationNow", {"automationId": aid}), ("listAutomationRuns", {"automationId": aid}),
            ("deleteAutomationRun", {"runId": first_run["runId"]}),
        ]:
            with self.subTest(method=method), self.assertRaises(ModelError): self.call(method, params)
        other = self.create("second account"); bid = other["automationId"]
        self.call("runAutomationNow", {"automationId": bid}); self.wait_run(bid)
        self.assertEqual([cookie for cookie, _ in self.peer.chats], [self.a["cookie"], self.b["cookie"]])
        self.switch(None)
        self.assertEqual(self.call("listAllAutomations"), [])
        with self.assertRaises(ModelError): self.create("logged out must fail")
        for existing in (aid, bid):
            with self.assertRaises(ModelError): self.call("runAutomationNow", {"automationId": existing})
        self.worker.call({"service": "tasks", "method": "listTaskMetas", "args": []})
        self.assertIsNone(self.peer.calls[-1][1], "logout must clear cookie from subsequent localCall")
        self.assertEqual(len(self.peer.chats), 2)
        self.switch(account(101, "D", "https://other-synthetic.invalid"))
        self.assertEqual(self.call("listAutomations"), [])
        self.switch(self.rotated)
        self.assertEqual([x["automationId"] for x in self.call("listAutomations")], [aid])
        self.call("runAutomationNow", {"automationId": aid}); self.wait_run(aid)
        deadline = time.monotonic() + 3
        while len(self.peer.chats) < 3 and time.monotonic() < deadline: time.sleep(.02)
        self.assertEqual(self.peer.chats[-1][0], self.rotated["cookie"])
        self.assert_no_credentials_on_disk()
        owners = json.loads((self.root / "state/features/automation-accounts.json").read_text())
        self.assertEqual(owners, {aid: "https://synthetic.invalid#101", bid: "https://synthetic.invalid#202"})
        self.switch(None); self.worker.close()
        self.worker = LocalFeatures(str(self.work), str(self.root / "state"),
                                    f"http://127.0.0.1:{self.peer.server_port}", lambda: self.current)
        self.assertEqual(self.call("listAutomations"), [], "worker restart must not restore an account credential")
        self.assert_no_credentials_on_disk()

    def test_default_model_cannot_implicitly_borrow_an_account(self):
        created = self.create("unbound default task", selection=False)
        self.peer.local_loaded = False
        self.call("runAutomationNow", {"automationId": created["automationId"]})
        row = self.wait_run(created["automationId"], outcome="failed")
        self.assertIn("账号归属", row["error"])
        self.assertEqual(self.peer.chats, [])

    def test_original_scheduler_dispatches_due_account_task(self):
        original = self.create("original account due task"); aid = original["automationId"]
        self.switch(self.b)
        created = self.create("current account due task"); bid = created["automationId"]
        databases = list((self.root / "state/features").rglob("tasks-index.sqlite"))
        self.assertEqual(len(databases), 1)
        # Move only this isolated fixture's due time. The unmodified Gloom
        # scheduler performs its normal claim, dispatch and settlement.
        with closing(sqlite3.connect(databases[0])) as database, database:
            database.execute("UPDATE automations SET next_run_at=? WHERE automation_id IN (?,?)", (int(time.time() * 1000) - 1000, aid, bid))
        row = self.wait_run(bid, trigger="schedule", timeout=26)
        self.assertEqual(row["outcome"], "succeeded")
        self.assertEqual(len(self.peer.chats), 1)
        self.assertEqual(self.peer.chats[0][0], self.b["cookie"])
        with closing(sqlite3.connect(databases[0])) as database, database:
            denied = database.execute("SELECT outcome,error FROM automation_runs WHERE automation_id=?", (aid,)).fetchone()
        self.assertEqual(denied[0], "failed")
        self.assertIn("创建此自动化的 DeekSuck 账号", denied[1])
        self.assert_no_credentials_on_disk()


if __name__ == "__main__": unittest.main()
