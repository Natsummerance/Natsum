"""Cross-feature regressions over local HTTP and a temporary SQLite database.

The model server below is an in-process fixture, not the user's oMLX service.
No test loads a model or reads a user workspace, session, or credential.
"""
from __future__ import annotations

from contextlib import ExitStack
import http.client
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from history import History
from omlx import OmlxBridge
from service import Server, Workspace


ORIGIN = "http://127.0.0.1:5188"
MODEL = "synthetic-qwen"


class FixtureModelHandler(BaseHTTPRequestHandler):
    """Minimal oMLX-shaped server with a captured, entirely synthetic payload."""

    def log_message(self, *_args):
        pass

    def _json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=True).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer fixture-only-key":
            self._json(401, {"error": "unauthorized"})
            return
        if self.path == "/v1/models":
            self._json(200, {"data": [{"id": MODEL}]})
        elif self.path == "/admin/api/models":
            self._json(200, {"models": [{
                "id": MODEL, "loaded": True, "is_loading": False,
                "model_context_length": 4096,
                "reasoning_efforts": ["low", "high", "xhigh"],
                "settings": {"external_engine": "splash", "max_context_window": 4096, "max_tokens": 512},
            }]})
        else:
            self._json(404, {"error": "unknown"})

    def do_POST(self):
        if self.path != "/v1/chat/completions" or self.headers.get("Authorization") != "Bearer fixture-only-key":
            self._json(403, {"error": "forbidden"})
            return
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with self.server.capture_lock:
            self.server.requests.append(payload)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b'data: {"choices":[{"delta":{"content":"fixture response"}}]}\n\n')
        self.wfile.write(b'data: [DONE]\n\n')
        self.wfile.flush()


class NatsumIntegratedRegressionTest(unittest.TestCase):
    """Each test gets a new directory, database, model fixture, and HTTP servers."""

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        # These fixtures check host settings/modes and raw protocol, not native kernels.
        self.stack.enter_context(patch("service.dispatch", side_effect=lambda bridge, rid, active, payload: bridge.stream(rid, active, payload)))
        self.stack.enter_context(patch("service.agent_stream", side_effect=lambda server, rid, active, payload, *_args, **_kwargs: server.omlx.stream(rid, active, payload)))
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="natsum-integrated-"))).resolve()
        self.workspace_a = root / "workspace-a"
        self.workspace_b = root / "workspace-b"
        self.workspace_a.mkdir()
        self.workspace_b.mkdir()
        (self.workspace_a / "reference.txt").write_text("synthetic reference from workspace A", encoding="utf-8")
        self.db = root / "private-history.sqlite"

        self.fixture = ThreadingHTTPServer(("127.0.0.1", 0), FixtureModelHandler)
        self.fixture.daemon_threads = True
        self.fixture.requests = []
        self.fixture.capture_lock = threading.Lock()
        self._start(self.fixture)

        settings = root / "synthetic-settings.json"
        catalog = root / "synthetic-catalog.json"
        policy = root / "synthetic-policy.json"
        settings.write_text(json.dumps({"auth": {"api_key": "fixture-only-key"}}), encoding="utf-8")
        catalog.write_text(json.dumps({"models": [{
            "service": "omlx", "model_id": MODEL, "title": "Synthetic model",
            "thinking_levels": {"max": "xhigh"},
        }]}), encoding="utf-8")
        policy.write_text(json.dumps({"models": [{"id": MODEL, "default_effort": "max"}]}), encoding="utf-8")
        self.model_config = (str(settings), str(catalog), str(policy))
        self.server_a = self._make_server(self.workspace_a)
        self.server_b = self._make_server(self.workspace_b)

    def _start(self, server):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.stack.callback(stop)

    def _make_server(self, path):
        workspace = Workspace(str(path))
        self.stack.callback(workspace.close)
        bridge = OmlxBridge(self.fixture.server_address[1], *self.model_config)
        server = Server(0, workspace, ORIGIN, omlx=bridge, title_provider=lambda _:None)
        history = History(str(self.db), workspace.root, None)
        server.history = history
        server.data_root = str(Path(self.db).parent / "owned-native-state")
        self.stack.callback(history.close)
        self._start(server)
        return server

    def post(self, server, endpoint, body, *, origin=ORIGIN):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        connection.request("POST", endpoint, json.dumps(body, ensure_ascii=False).encode(), {
            "Origin": origin, "Content-Type": "application/json",
        })
        response = connection.getresponse()
        raw = response.read()
        status = response.status
        content_type = response.getheader("Content-Type", "")
        connection.close()
        if content_type.startswith("application/x-ndjson"):
            return status, [json.loads(line) for line in raw.splitlines()]
        return status, json.loads(raw)

    def settings(self, server, patch=None, revision=None):
        body = {} if patch is None else {"patch": patch, "expectedRevision": revision}
        return self.post(server, "/v1/natsum/settings", body)

    def mode(self, server, op, session_id, **fields):
        return self.post(server, "/v1/natsum/modes", {"op": op, "sessionId": session_id, **fields})

    @staticmethod
    def turn(turn_id, text="synthetic question", answer="synthetic answer"):
        return {"id": turn_id, "text": text, "answer": answer, "reasoning": "",
                "model": MODEL, "effort": "high", "started": 1000, "ended": 1100,
                "state": "completedSuccess"}

    @staticmethod
    def chat(request_id, session_id, mode_revision, **extra):
        return {"requestId": request_id, "sessionId": session_id, "modeRevision": mode_revision,
                "model": MODEL, "effort": "high", "messages": [{"role": "user", "content": "synthetic input"}], **extra}

    def captured(self):
        with self.fixture.capture_lock:
            return list(self.fixture.requests)

    def test_sqlite_history_workspace_isolation_idempotency_and_conflict(self):
        endpoint = "/v1/natsum/history"
        request = {"op": "append", "sessionId": "shared-id", "turn": self.turn("turn-a"), "expectedTurnCount": 0}
        status, result = self.post(self.server_a, endpoint, request)
        self.assertEqual((status, result["value"]["turnCount"], result["value"]["appended"]), (200, 1, True))
        status, repeat = self.post(self.server_a, endpoint, request)
        self.assertEqual((status, repeat["value"]["appended"]), (200, False))
        status, conflict = self.post(self.server_a, endpoint, {**request, "turn": self.turn("turn-a", answer="different")})
        self.assertEqual(status, 409)
        self.assertIn("CONFLICT", conflict["error"]["code"])
        status, stale = self.post(self.server_a, endpoint, {**request, "turn": self.turn("turn-b")})
        self.assertEqual(status, 409)
        self.assertIn("CONFLICT", stale["error"]["code"])

        status, absent = self.post(self.server_b, endpoint, {"op": "load", "sessionId": "shared-id"})
        self.assertEqual(status, 400)
        self.assertNotIn("synthetic answer", json.dumps(absent))
        status, _ = self.post(self.server_b, endpoint, {**request, "turn": self.turn("turn-b", answer="workspace B only")})
        self.assertEqual(status, 200)
        status_a, loaded_a = self.post(self.server_a, endpoint, {"op": "load", "sessionId": "shared-id"})
        status_b, loaded_b = self.post(self.server_b, endpoint, {"op": "load", "sessionId": "shared-id"})
        self.assertEqual((status_a, status_b), (200, 200))
        self.assertEqual(loaded_a["value"]["turns"][0]["answer"], "synthetic answer")
        self.assertEqual(loaded_b["value"]["turns"][0]["answer"], "workspace B only")
        status, _ = self.post(self.server_a, endpoint, {"op": "list", "workspace": str(self.workspace_b)})
        self.assertEqual(status, 400, "HTTP callers cannot substitute a workspace")

    def test_both_clients_share_plugin_switches_and_version(self):
        key, other = "@dumps/dumps-client-ui-plan", "@dumps/dumps-client-ui-message-feedback"
        status, data = self.settings(self.server_a, {"plugin.ui-plan": False}, 0)
        self.assertEqual(status, 200)
        self.assertEqual(data["value"]["values"]["natsumDumpsDisabledPlugins"], [key])
        status, data = self.settings(self.server_a, {"natsumDumpsDisabledPlugins": [other]}, 1)
        self.assertEqual(status, 200)
        self.assertIs(data["value"]["values"]["plugin.ui-plan"], True)
        status, data = self.settings(self.server_a, {"plugin.ui-goal": False}, 2)
        self.assertCountEqual(data["value"]["values"]["natsumDumpsDisabledPlugins"],
                              [other, "@dumps/dumps-client-ui-goal"])
        self.assertEqual(self.settings(self.server_a, {"natsumDumpsDisabledPlugins": []}, 2)[0], 409)
        self.assertEqual(self.settings(self.server_a, {"plugin.ui-plan": True, "natsumDumpsDisabledPlugins": [key]}, 3)[0], 400)
        self.assertEqual(self.settings(self.server_b)[1]["value"]["values"], {})

    def test_workflow_uses_only_authorized_directory_and_effective_permission(self):
        class Worker:
            class process:
                @staticmethod
                def poll():
                    return None

            @staticmethod
            def exchange(params):
                return params

        self.server_a.workflow = Worker()
        # An explicit read-only choice cannot be raised by the caller.
        self.assertEqual(self.mode(self.server_a,"permission","workflow_qa",value="read-only")[0],200)
        request = {"id": "a", "op": "start", "sessionId": "workflow_qa",
                   "workspaceRoot": "/wrong-directory", "permission": "danger-full-access"}
        status, body = self.post(self.server_a, "/v1/natsum/workflow", request)
        self.assertEqual(status, 200)
        self.assertEqual(body["value"]["permission"], "read-only")
        self.assertNotIn("workspaceRoot", body["value"])
        status, _ = self.post(self.server_a, "/v1/natsum/workflow", {**request, "allowWorkspace": True})
        self.assertEqual(status, 403)

    def test_revisioned_preferences_and_nested_model_validation(self):
        status, initial = self.settings(self.server_a)
        self.assertEqual((status, initial["value"]["revision"], initial["value"]["values"]), (200, 0, {}))
        selected = {"provider": "oMLX", "model": MODEL}
        patch = {"maxDepth": 2, "subagentModelSelectionEnabled": True,
                 "subagentAllowedModels": [selected], "subagentDefaultModel": selected}
        status, saved = self.settings(self.server_a, patch, 0)
        self.assertEqual(status, 200)
        self.assertEqual(saved["value"]["revision"], 1)
        self.assertEqual(saved["value"]["values"]["subagentAllowedModels"], [selected])
        status, conflict = self.settings(self.server_a, {"maxDepth": 3}, 0)
        self.assertEqual(status, 409)
        self.assertIn("CONFLICT", conflict["error"]["code"])
        status, _ = self.settings(self.server_a, {"subagentAllowedModels": [selected, selected]}, 1)
        self.assertEqual(status, 400, "duplicate exact model routes must be rejected")
        status, _ = self.settings(self.server_a, {"subagentDefaultModel": {"provider": "oMLX", "model": "unknown-model"}}, 1)
        self.assertEqual(status, 400, "a route absent from the real catalog must not be accepted")
        status, untouched = self.settings(self.server_b)
        self.assertEqual((status, untouched["value"]["revision"], untouched["value"]["values"]), (200, 0, {}))
        status, cleared = self.settings(self.server_a, {"subagentModelSelectionEnabled": False,
            "subagentAllowedModels": None, "subagentDefaultModel": None}, 1)
        self.assertEqual((status, cleared["value"]["revision"]), (200, 2))
        self.assertNotIn("subagentDefaultModel", cleared["value"]["values"])

    def test_relay_history_before_original_user_not_environment_reminder(self):
        from native import apply_session
        prompt = {"role": "user", "content": [{"type": "text", "text": "last input"}]}
        reminder = {"role": "user", "content": "environment reminder"}
        history = [{"role": "user", "content": "first input"}, {"role": "assistant", "content": "first reply"}]
        req = {"model": MODEL, "messages": history + [{"role": "user", "content": "last input"}],
               "reasoning_effort": "high", "max_tokens": 128}
        for path in ("/v1/responses", "/v1/chat/completions", "/v1/messages"):
            key = "input" if path == "/v1/responses" else "messages"
            result = apply_session(path, {key: [prompt, reminder], "tools": [{}], "max_completion_tokens": 12}, req)
            self.assertEqual(result[key], [*history, prompt, reminder])
            self.assertNotIn("tools", result)
            self.assertNotIn("max_completion_tokens", result)

    def test_model_task_rules_and_chat_display_preferences(self):
        route = {"provider": "oMLX", "model": MODEL, "task": "workflow", "executor": "natsum"}
        patch = {"routeRules": [route], "transcriptView": "verbose", "collapseTiming": "next-input",
                 "foldedReplies": "final", "performanceUsage": "compact"}
        self.assertEqual(self.settings(self.server_a, patch, 0)[0], 200)
        self.assertEqual(self.settings(self.server_a)[1]["value"]["values"], patch)
        for invalid in ({"routeRules": [route, route]}, {"routeRules": [{**route, "model": "unknown"}]},
                        {"routeRules": [{**route, "task": "other"}]}, {"transcriptView": "expanded"}):
            self.assertEqual(self.settings(self.server_a, invalid, 1)[0], 400)
        self.assertEqual(self.settings(self.server_b)[1]["value"]["values"], {})
        self.assertEqual(self.settings(self.server_a, {"routeRules": []}, 1)[0], 200)

    def test_automatic_routes_only_consider_ready_capable_kernels(self):
        from executors import route_for
        from omlx import ModelError
        from routing import model_choice
        model = {"id": MODEL, "provider": "oMLX", "efforts": ["high"]}
        rule = {"provider":"oMLX", "model":MODEL, "task":"plan", "executor":"pi"}
        self.assertEqual(self.settings(self.server_a, {"routeRules":[rule]},0)[0],400)
        rows=[{"id":"pi","ready":True,"capabilities":{"goals":True}},
              {"id":"claude","ready":False,"installable":True,"capabilities":{"goals":True}}]
        stale={**rule,"task":"goal","executor":"claude"}
        with patch('executors.catalog',return_value=rows),patch('executors.installed',side_effect=lambda k:k=='pi'), \
             patch('kernel_install.prepare') as prepare:
            self.assertEqual(self.settings(self.server_a, {"routeRules":[stale]},0)[0],400)
            self.assertEqual(route_for({},model,"goal",{"routeRules":[stale]},requirements=['goals']),"pi")
            with self.assertRaises(ModelError):
                route_for({"executor":"claude"},model,"goal",{})
            with self.assertRaises(ModelError):
                model_choice(None,model,[],None,rows[1:],"goal")
            prepare.assert_not_called()

    def test_explicit_route_beats_saved_task_and_model_rule(self):
        from executors import route_for
        from omlx import ModelError
        model = {"id": MODEL, "provider": "oMLX", "efforts": ["high"]}
        rule = {"provider": "oMLX", "model": MODEL, "task": "file", "executor": "uninstalled"}
        prefs = {"routeRules": [rule]}
        with self.assertRaises(ModelError):
            route_for({}, model, "file", prefs)
        self.assertEqual(route_for({"executor": "natsum"}, model, "file", prefs), "pi")
        self.assertEqual(route_for({}, model, "chat", prefs), "pi")
        self.assertEqual(route_for({}, {**model, "id": "different"}, "file", prefs), "pi")

    def test_disabled_file_plugin_blocks_reference_before_model_request(self):
        session = "files-session"
        status, selected = self.mode(self.server_a, "permission", session, value="read-only")
        self.assertEqual(status, 200)
        revision = selected["value"]["revision"]
        status, _ = self.settings(self.server_a, {"plugin.ui-sidebar-files": False}, 0)
        self.assertEqual(status, 200)
        before = len(self.captured())
        status, denied = self.post(self.server_a, "/v1/natsum/chat", self.chat(
            "disabled-reference", session, revision, selectedFile=str(self.workspace_a / "reference.txt")))
        self.assertEqual(status, 403)
        self.assertEqual(denied["error"]["code"], "file_denied")
        self.assertEqual(len(self.captured()), before, "denied content must never reach the model")

        status, _ = self.settings(self.server_a, {"plugin.ui-sidebar-files": True}, 1)
        self.assertEqual(status, 200)
        status, selected = self.mode(self.server_a, "permission", session, value="read-only")
        self.assertEqual(status, 200)
        status, frames = self.post(self.server_a, "/v1/natsum/chat", self.chat(
            "allowed-reference", session, selected["value"]["revision"], selectedFile=str(self.workspace_a / "reference.txt")))
        self.assertEqual(status, 200)
        self.assertEqual(frames[-1]["kind"], "done")
        self.assertIn("synthetic reference from workspace A", self.captured()[-1]["messages"][-1]["content"])

    def test_plan_applies_and_unsupported_goal_is_not_injected_with_current_revision(self):
        session = "mode-session"
        status, prior = self.mode(self.server_a, "plan", session, active=True)
        self.assertEqual(status, 200)
        self.assertEqual(prior["value"]["permissions"]["currentValue"],"workspace-write")
        status, created = self.mode(self.server_a, "create", session, objective="synthetic goal objective")
        self.assertEqual(status, 200)
        state = created["value"]
        self.assertEqual(state["permissions"], prior["value"]["permissions"], "goal must not change the selected permission")
        self.assertEqual(state["permissions"]["effectiveValue"], "read-only", "plan must cap actual execution")
        status, frames = self.post(self.server_a, "/v1/natsum/chat", self.chat("goal-active", session, state["revision"], executor="codex"))
        self.assertEqual(status, 200)
        self.assertEqual(frames[-1]["kind"], "done")
        system = self.captured()[-1]["messages"][0]
        self.assertEqual(system["role"], "system")
        self.assertIn("计划模式", system["content"])
        self.assertNotIn("synthetic goal objective", system["content"], "unsupported native goals must not be replaced by a system prompt")

        goal = state["goal"]
        status, paused = self.mode(self.server_a, "pause", session, ref={"id": goal["id"], "revision": goal["revision"]})
        self.assertEqual(status, 200)
        before = len(self.captured())
        status, stale = self.post(self.server_a, "/v1/natsum/chat", self.chat("stale-mode", session, state["revision"]))
        self.assertEqual((status, stale["error"]["code"]), (409, "stale_mode"))
        self.assertEqual(len(self.captured()), before)
        status, frames = self.post(self.server_a, "/v1/natsum/chat", self.chat("goal-paused", session, paused["value"]["revision"], executor="codex"))
        self.assertEqual(status, 200)
        self.assertEqual(frames[-1]["kind"], "done")
        paused_system = self.captured()[-1]["messages"][0]["content"]
        self.assertIn("计划模式", paused_system)
        self.assertNotIn("synthetic goal objective", paused_system)


if __name__ == "__main__":
    unittest.main()
