import http.client
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from unittest.mock import patch
from omlx import OmlxBridge
from service import Server, Workspace

ORIGIN = "http://127.0.0.1:5188"
MODEL = "Qwen4-fixture"


class FakeOmlx(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def emit(self, value):
        self.wfile.write(("data: " + json.dumps(value, ensure_ascii=False) + "\n\n").encode())
        self.wfile.flush()

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer fixture-secret":
            self.send_error(401)
            return
        if self.path == "/v1/models":
            data = {"data": [{"id": MODEL}, {"id": "not-loaded"}]}
        elif self.path == "/admin/api/models":
            def row(name, loaded):
                return {"id": name, "loaded": loaded, "is_loading": False, "model_context_length": 1024,
                        "reasoning_efforts": ["low", "high", "xhigh"], "source_path": "/fixture/model.gguf",
                        "settings": {"external_engine": "splash", "max_tokens": 256, "max_context_window": 1024}}
            data = {"models": [row(MODEL, True), row("not-loaded", False)]}
        else:
            self.send_error(404)
            return
        data = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path != "/v1/chat/completions" or self.headers.get("Authorization") != "Bearer fixture-secret":
            self.send_error(403)
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(body)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            if body["messages"][-1]["content"] == "wait":
                self.emit({"choices": [{"delta": {"content": "started"}}]})
                self.server.release.wait(5)
            elif body["messages"][-1]["content"] == "interrupted":
                self.emit({"choices": [{"delta": {"content": "partial"}}]})
                return
            else:
                self.emit({"choices": [{"delta": {"reasoning_content": "思考"}}]})
                self.emit({"choices": [{"delta": {"content": "答案"}}]})
                self.emit({"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 2}})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


class OmlxIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="natsum-omlx-test-")
        root = Path(cls.temp.name).resolve()
        cls.workspace = Workspace(str(root))
        cls.fixture = ThreadingHTTPServer(("127.0.0.1", 0), FakeOmlx)
        cls.fixture.requests = []
        cls.fixture.release = threading.Event()
        cls.fixture_thread = threading.Thread(target=cls.fixture.serve_forever, daemon=True)
        cls.fixture_thread.start()
        (root / "settings.json").write_text(json.dumps({"auth": {"api_key": "fixture-secret"}}))
        (root / "catalog.json").write_text(json.dumps({"models": [
            {"service": "omlx", "model_id": MODEL, "title": "Fixture Qwen", "thinking_levels": {"max": "xhigh"}},
            {"service": "omlx", "model_id": "not-loaded", "thinking_levels": {"max": "xhigh"}},
        ]}))
        (root / "policy.json").write_text(json.dumps({"models": [{"id": MODEL, "default_effort": "max"}]}))
        bridge = OmlxBridge(cls.fixture.server_address[1], str(root / "settings.json"), str(root / "catalog.json"), str(root / "policy.json"))
        # Raw model-protocol tests do not depend on the selected native CLI.
        cls.dispatch_patch = patch("service.dispatch", side_effect=lambda selected, rid, active, payload: selected.stream(rid, active, payload))
        cls.dispatch_patch.start()
        cls.server = Server(0, cls.workspace, ORIGIN, omlx=bridge, title_provider=lambda _:None)
        cls.server.data_root = str(root / "owned-service-state")
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.fixture.release.set()
        cls.server.shutdown(); cls.server.server_close(); cls.server_thread.join()
        cls.fixture.shutdown(); cls.fixture.server_close(); cls.fixture_thread.join()
        cls.dispatch_patch.stop()
        cls.workspace.close(); cls.temp.cleanup()

    def request(self, endpoint, body, origin=ORIGIN):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        conn.request("POST", endpoint, json.dumps(body).encode(), {"Origin": origin, "Content-Type": "application/json"})
        response = conn.getresponse()
        return conn, response

    def test_discovery_uses_live_status_and_preserves_real_capability_uncertainty(self):
        conn, response = self.request("/natsum-files/v1/natsum/models", {})
        raw = response.read(); conn.close()
        self.assertEqual(response.status, 200)
        self.assertNotIn(b"fixture-secret", raw)
        models = json.loads(raw)["value"]["models"]
        model = next(m for m in models if m["id"] == MODEL)
        self.assertEqual((model["loaded"], model["defaultEffort"], model["efforts"]), (True, "xhigh", ["low", "high", "xhigh"]))
        self.assertEqual((model["contextWindow"], model["maxOutputTokens"], model["engine"]), (1024, 256, "splash"))
        self.assertEqual((model["tools"], model["toolExecution"]), ("unknown", False))
        self.assertFalse(next(m for m in models if m["id"] == "not-loaded")["loaded"])

    def test_real_http_stream_and_duplicate_protection(self):
        payload = {"requestId": "success-1", "model": MODEL, "effort": "xhigh", "messages": [{"role": "user", "content": "fixture"}], "maxOutputTokens": 128}
        conn, response = self.request("/v1/natsum/chat", payload)
        self.assertEqual(response.status, 200)
        self.assertTrue(response.getheader("Content-Type").startswith("application/x-ndjson"))
        frames = [json.loads(line) for line in response.read().splitlines()]; conn.close()
        self.assertEqual([item["kind"] for item in frames], ["reasoning", "text", "usage", "done"])
        self.assertEqual((frames[0]["text"], frames[1]["text"]), ("思考", "答案"))
        sent = self.fixture.requests[-1]
        self.assertEqual((sent["model"], sent["reasoning_effort"], sent["max_tokens"]), (MODEL, "xhigh", 128))
        conn, duplicate = self.request("/v1/natsum/chat", payload)
        self.assertEqual(duplicate.status, 409); duplicate.read(); conn.close()

    def test_cancel_interrupts_upstream_and_does_not_claim_confirmation(self):
        payload = {"requestId": "cancel-1", "model": MODEL, "effort": "high", "messages": [{"role": "user", "content": "wait"}]}
        conn, response = self.request("/v1/natsum/chat", payload)
        self.assertEqual(json.loads(response.readline())["text"], "started")
        cancel_conn, cancelled = self.request("/v1/natsum/chat/cancel", {"requestId": "cancel-1"})
        result = json.loads(cancelled.read()); cancel_conn.close()
        self.assertEqual(result["value"], {"requestId": "cancel-1", "accepted": True, "confirmed": False})
        frames = [json.loads(line) for line in response.read().splitlines()]; conn.close()
        self.assertTrue(any(item["kind"] == "error" for item in frames))
        self.assertFalse(any(item["kind"] == "done" for item in frames))
        self.fixture.release.set()

    def test_unloaded_unsupported_and_cross_origin_do_not_start_inference(self):
        before = len(self.fixture.requests)
        base = {"requestId": "blocked-1", "model": "not-loaded", "effort": "high", "messages": [{"role": "user", "content": "fixture"}]}
        conn, response = self.request("/v1/natsum/chat", base)
        self.assertEqual(response.status, 409); response.read(); conn.close()
        base["model"] = MODEL; base["effort"] = "none"
        conn, response = self.request("/v1/natsum/chat", base)
        self.assertEqual(response.status, 400); response.read(); conn.close()
        conn, response = self.request("/v1/natsum/chat", base, origin="http://evil.example")
        self.assertEqual(response.status, 403); response.read(); conn.close()
        self.assertEqual(len(self.fixture.requests), before)

    def test_abrupt_upstream_end_is_error_not_done(self):
        payload = {"requestId": "truncated-1", "model": MODEL, "effort": "low", "messages": [{"role": "user", "content": "interrupted"}]}
        conn, response = self.request("/v1/natsum/chat", payload)
        frames = [json.loads(line) for line in response.read().splitlines()]; conn.close()
        self.assertEqual([item["kind"] for item in frames], ["text", "error"])


if __name__ == "__main__":
    unittest.main()
