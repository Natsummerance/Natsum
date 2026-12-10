"""Real HTTP and original project SQLite, with only synthetic workspace data."""
import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/natsum-service"))
from history import History
from omlx import ActiveRequest
from service import Server, Workspace


class FinishOnlyBridge:
    """No begin/stream method: a model request would fail this fixture."""
    def __init__(self):
        self.lock = threading.Lock()
        self.active = {}
        self.finished = []

    def models(self):
        return []

    def finish(self, request_id, active):
        self.finished.append(request_id)


class WorkspaceContextIntegration(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="natsum-workspace-context-")
        self.root = Path(self.temporary.name).resolve()
        self.a, self.b, self.unregistered = (self.root / name for name in ("project A", "项目 B", "unregistered"))
        for path in (self.a, self.b, self.unregistered):
            path.mkdir()
        (self.a / "marker.txt").write_text("A fixture", encoding="utf-8")
        (self.b / "marker.txt").write_text("B fixture", encoding="utf-8")
        self.workspace = Workspace(str(self.a))
        self.bridge = FinishOnlyBridge()
        self.server = Server(0, self.workspace, "http://127.0.0.1:5188",
                             omlx=self.bridge, title_provider=lambda _: None)
        self.server.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.server.data_root = str(self.root / "private")
        self.server.history = History(str(self.root / "private/history.sqlite"), str(self.a), None)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.cleanup)
        self.project_b = self.value("/v1/natsum/gloom", {
            "service": "project", "method": "saveProject", "args": [{"roots": [str(self.b)]}],
        })

    def cleanup(self):
        self.server.shutdown()
        self.thread.join(timeout=3)
        # A failing assertion must still release this fixture's synthetic jobs.
        for context in [self.server, *(self.server.workspace_contexts.contexts.values() if self.server.workspace_contexts else [])]:
            if context.runs is not None:
                for request_id in list(context.runs.rows):
                    context.runs.publish_background(request_id, {"kind": "background", "active": False, "count": 0, "scope": "actor"})
        self.server.server_close()
        if self.server.local_features is not None:
            self.server.local_features.close()
        self.server.history.close()
        self.workspace.close()
        self.temporary.cleanup()

    def post(self, path, body, workspace=None, *, encoded=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=8)
        headers = {"Content-Type": "application/json", "Origin": self.server.origin, "X-Natsum-Intent": "1"}
        if workspace is not None or encoded is not None:
            headers["X-Natsum-Workspace"] = encoded if encoded is not None else quote(str(workspace), safe="")
        try:
            connection.request("POST", path, json.dumps(body), headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def value(self, path, body, workspace=None):
        status, response = self.post(path, body, workspace)
        self.assertEqual(status, 200, response)
        return response["value"]

    def append(self, workspace, marker, session_id="same-session"):
        turn = {"id": "same-turn", "text": marker + " request", "answer": marker + " answer", "reasoning": "",
                "model": "synthetic", "started": 100, "ended": 200, "state": "completedSuccess"}
        self.value("/v1/natsum/history", {"op": "append", "sessionId": session_id, "expectedTurnCount": 0, "turn": turn}, workspace)

    def test_scopes_isolate_info_files_history_settings_and_switch_back(self):
        for workspace, marker in ((self.a, "A"), (self.b, "B")):
            with self.subTest(workspace=workspace):
                self.assertEqual(self.value("/v1/workspace/info", {}, workspace)["root"], str(workspace))
                self.assertEqual(self.value("/v1/files/read-text", {"path": "marker.txt"}, workspace)["content"], marker + " fixture")
                other = self.b if workspace == self.a else self.a
                self.assertEqual(self.post("/v1/files/read-text", {"path": str(other / "marker.txt")}, workspace)[0], 403)
                self.append(workspace, marker)
                prior = self.value("/v1/natsum/settings", {}, workspace)
                self.assertEqual(prior["revision"], 0)
                self.value("/v1/natsum/settings", {"expectedRevision": 0, "patch": {"userInstructions": marker + " settings"}}, workspace)
        context_b = self.server.workspace_contexts.contexts[str(self.b)]
        for workspace, marker in ((self.a, "A"), (self.b, "B"), (self.a, "A")):
            self.assertEqual(self.value("/v1/workspace/info", {}, workspace)["root"], str(workspace))
            loaded = self.value("/v1/natsum/history", {"op": "load", "sessionId": "same-session"}, workspace)
            self.assertEqual([row["answer"] for row in loaded["turns"]], [marker + " answer"])
            self.assertEqual(self.value("/v1/natsum/settings", {}, workspace)["values"]["userInstructions"], marker + " settings")
        self.assertIs(self.server.workspace_contexts.contexts[str(self.b)], context_b)
        self.assertIs(self.server.workspace, self.workspace)

    def test_scoped_gloom_task_sync_uses_its_own_history(self):
        self.append(self.a, "A", "A-session")
        self.append(self.b, "B", "B-session")
        for workspace, marker in ((self.a, "A"), (self.b, "B")):
            rows = self.value("/v1/natsum/gloom", {"service": "tasks", "method": "listTaskMetas", "args": []}, workspace)
            self.assertEqual({row["taskId"] for row in rows}, {marker + "-session"})
            row = rows[0]
            self.assertEqual(row["workspacePath"], str(workspace))
            self.assertEqual(row["title"], marker + " request")

    def test_original_settings_schema_retains_structured_fields_and_rejects_unknowns(self):
        patch = {'gloom.shortcutBindings': {'synthetic-command': ['Control+Shift+F']},
                 'gloom.settingsSyncFirstRunPromptHandled': True}
        saved = self.value('/v1/natsum/settings', {'expectedRevision': 0, 'patch': patch}, self.b)
        self.assertTrue(patch.items() <= saved['values'].items())
        self.assertEqual(self.value('/v1/natsum/settings', {}, self.a)['values'], {})
        status, _ = self.post('/v1/natsum/settings', {'expectedRevision': saved['revision'], 'patch': {'gloom.syntheticUnknownSetting': True}}, self.b)
        self.assertEqual(status, 400)

    def test_remove_blocks_new_scope_requests_without_resetting_resident_runs(self):
        self.value("/v1/natsum/runs", {}, self.b)
        context = self.server.workspace_contexts.contexts[str(self.b)]
        runs = context.runs
        self.assertEqual(runs.workspace, str(self.b))
        active = ActiveRequest()
        active.executor = "pi"
        def stream():
            yield {"kind": "text", "text": "synthetic background turn"}
            yield {"kind": "background", "active": True, "count": 1, "scope": "actor"}
            yield {"kind": "done"}
        runs.start("fixture-background", "background-session", active,
                   {"model": "fixture", "messages": [{"role": "user", "content": "Synthetic background request"}]},
                   stream(), "oMLX", "chat")
        with runs.lock:
            self.assertTrue(runs.lock.wait_for(lambda: runs.rows["fixture-background"]["done"], timeout=3))
        self.assertTrue(runs.has_active("background-session"))
        self.assertEqual(self.value("/v1/natsum/runs", {}, self.a)["runs"], [])
        self.value("/v1/workspace/info", {}, self.a)
        self.assertIs(context.runs, runs)
        self.value("/v1/natsum/gloom", {"service": "project", "method": "deleteProject", "args": [self.project_b["id"]]}, self.b)
        status, response = self.post("/v1/workspace/info", {}, self.b)
        self.assertEqual((status, response["error"]["code"]), (403, "workspace_not_registered"))
        self.assertIs(self.server.workspace_contexts.contexts[str(self.b)], context)
        self.assertIs(context.runs, runs)
        self.assertFalse(runs.closed)
        self.assertTrue(runs.has_active("background-session"))
        runs.publish_background("fixture-background", {"kind": "tool", "id": "fixture-tool", "name": "synthetic", "phase": "end", "result": "background completed"})
        runs.publish_background("fixture-background", {"kind": "background", "active": False, "count": 0, "scope": "actor"})
        self.assertFalse(runs.has_active("background-session"))
        loaded = context.history.call({"op": "load", "sessionId": "background-session"})
        self.assertEqual(loaded["turns"][0]["tools"][0]["result"], "background completed")
        self.assertEqual((self.b / "marker.txt").read_text(encoding="utf-8"), "B fixture")

    def test_unregistered_and_malformed_scope_rejected(self):
        self.assertEqual(self.post("/v1/workspace/info", {}, self.unregistered)[0], 403)
        for encoded in ("%GG", "%FF", "relative"):
            with self.subTest(encoded=encoded):
                self.assertEqual(self.post("/v1/workspace/info", {}, encoded=encoded)[0], 400)

    def test_project_automation_prepares_target_project_not_worker_root(self):
        automation = self.value("/v1/natsum/gloom", {
            "service": "automation", "method": "createAutomation", "args": [{
                "title": "Synthetic project automation", "prompt": "Synthetic future task",
                "cronExpr": "0 0 * * *", "recurring": False, "relativeDelayMinutes": 60,
                "projectId": self.project_b["id"],
            }],
        }, self.a)
        self.assertEqual(automation["workspacePath"], str(self.b))
        self.assertEqual(automation["projectId"], self.project_b["id"])
        self.assertEqual(automation["hostId"], "local")
        self.assertEqual(automation["additionalDirectories"], [])
        list_request = {"service": "automation", "method": "listAutomations", "args": []}
        self.assertEqual(self.value("/v1/natsum/gloom", list_request, self.a), [])
        self.assertEqual([row["automationId"] for row in self.value("/v1/natsum/gloom", list_request, self.b)], [automation["automationId"]])


if __name__ == "__main__":
    unittest.main()
